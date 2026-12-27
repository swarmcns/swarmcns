/* SwarmCNS Built-In Mission Lenses: Frontier Strip & Lean Proof Tree (lens_lean.js)
 * Zero-dependency, zero-DOM-sink renderer registering with window.CnsMissionLenses.
 *
 * Lenses registered:
 *   1. "frontier"   — Universal Live Frontier Strip (problem_solving & delivery modes)
 *   2. "lean-proof" — Lean Proof & Verification Tree (Macro depth scrubber, HiDPI
 *                     2D Canvas w/ spatial-hash hit-testing, Inspector Drawer)
 *
 * Security invariants:
 *   - DOM creation APIs only (zero HTML string injection sinks, zero eval).
 *   - Zero external/CDN URLs.
 *   - Strict safeUrl() allowlist for all click-through links.
 *   - All user-facing strings flow through t(key, vars) with safe fallbacks.
 *   - RTL-safe CSS logical properties & BiDi-isolated monospace identifiers.
 */
(function (rootScope) {
  "use strict";

  var VERSION = "1.0.0";
  var SVG_NS = "http://www.w3.org/2000/svg";
  var STYLE_ATTR = "data-cns-lean-lens-styles";
  var SPATIAL_CELL_SIZE = 32;
  var DEFAULT_MAX_EDGES_FULL = 1200;
  var DEFAULT_ACCESSIBLE_LIST_CAP = 60;
  var DEFAULT_LENS_FETCH_LIMIT = 2000;
  var TWO_PI = Math.PI * 2;

  var STATE_ORDER = Object.freeze([
    "solved",
    "testing",
    "ready",
    "stuck",
    "backtracked",
    "blocked",
    "not_loaded"
  ]);

  var STATE_COLORS = Object.freeze({
    solved: "#16a34a",
    testing: "#2563eb",
    ready: "#0ea5e9",
    stuck: "#d97706",
    backtracked: "#dc2626",
    blocked: "#64748b",
    not_loaded: "#94a3b8"
  });

  var STATE_SORT_PRIORITY = Object.freeze({
    stuck: 0,
    backtracked: 1,
    testing: 2,
    ready: 3,
    blocked: 4,
    solved: 5,
    not_loaded: 6
  });

  var EPISTEMIC_STAMPS = Object.freeze({
    kernel: { glyph: "\u26D3", label: "kernel", key: "mission.lean.epistemic_kernel" },
    roundtrip: { glyph: "\u2713", label: "roundtrip", key: "mission.lean.epistemic_roundtrip" },
    agreement: { glyph: "\u2248", label: "agreement", key: "mission.lean.epistemic_agreement" },
    claim: { glyph: "claim", label: "claim", key: "mission.lean.epistemic_claim" }
  });

  var DEFAULT_I18N = Object.freeze({
    /* Existing S2-01 keys reused */
    "mission.kpi_solved": "Solved",
    "mission.kpi_testing": "Testing / Racing",
    "mission.kpi_stuck": "Stuck (Gap Ledger)",
    "mission.kpi_backtracked": "Backtracked",
    "mission.kpi_attempt_honesty": "Attempt Honesty",
    "mission.gaps_title": "Gap Ledger",
    "mission.gaps_empty": "No escalated gaps \u2014 all active branches are progressing.",
    "mission.gaps_promote": "Promote Gap to Card",
    "mission.sparkline_empty": "No frontier history yet",
    "mission.sparkline_best": "Last new best",
    "mission.depth_title": "Import-Depth Scrubber",
    "mission.tree_title": "Proof-Search & Dependency Tree",
    "mission.open_link": "Open",
    "mission.loading": "Loading mission frontier\u2026",
    "mission.load_error": "Unable to load mission frontier: {err}",
    "mission.promote_gap_soon": "Gap promotion requested for {title}.",

    /* New Frontier Strip keys (mission.frontier.*) */
    "mission.frontier.tab_label": "Frontier Overview",
    "mission.frontier.mode_problem_solving": "Problem-Solving Frontier",
    "mission.frontier.mode_delivery": "Verified Delivery Frontier",
    "mission.frontier.kpi_completed": "Completed",
    "mission.frontier.kpi_testing_delivery": "In Progress / Racing",
    "mission.frontier.kpi_stuck_delivery": "Stuck (Rewind Gap)",
    "mission.frontier.kpi_backtracked_dead_end": "Backtracked (DEAD_END)",
    "mission.frontier.kpi_backtracked_rewound": "Rewound",
    "mission.frontier.attempt_honesty_sub": "{passed} passed / {total} total ({rate}%)",
    "mission.frontier.attempt_honesty_empty": "No recorded attempts yet",
    "mission.frontier.tracks_title": "Track Frontier Sparklines",
    "mission.frontier.track_proved_label": "{pct}% proved",
    "mission.frontier.track_completed_label": "{pct}% verified",
    "mission.frontier.track_resolved_label": "{solved} / {total} resolved",
    "mission.frontier.track_best_metric": "Best: {val}",
    "mission.frontier.track_receipt_link": "Winning receipt",
    "mission.frontier.track_card_link": "Open card",
    "mission.frontier.open_gaps_count": "{count} escalated",

    /* New Lean Proof Tree keys (mission.lean.*) */
    "mission.lean.tab_label": "Lean Proof Tree",
    "mission.lean.subtitle": "Import-depth histogram, HiDPI dependency tree, and declaration inspector.",
    "mission.lean.loading": "Loading Lean proof frontier\u2026",
    "mission.lean.empty": "No Lean proof nodes available yet.",
    "mission.lean.depth_hint": "Use Left/Right/Home/End keys or drag to scrub from leaves to Main.",
    "mission.lean.depth_aria": "Lean import-depth scrubber histogram",
    "mission.lean.depth_range": "Depth {depth} ({count} nodes)",
    "mission.lean.depth_all": "All depths",
    "mission.lean.leaves_label": "Leaves (0)",
    "mission.lean.main_label": "Main ({depth})",
    "mission.lean.state_solved": "Solved",
    "mission.lean.state_testing": "Testing / Racing",
    "mission.lean.state_ready": "Ready",
    "mission.lean.state_stuck": "Stuck (Gap)",
    "mission.lean.state_backtracked": "DEAD_END",
    "mission.lean.state_blocked": "Blocked",
    "mission.lean.state_not_loaded": "Not loaded",
    "mission.lean.tree_aria": "Interactive Lean proof-search and dependency tree",
    "mission.lean.tree_hint": "Scroll to zoom, drag to pan, click a node to inspect.",
    "mission.lean.tree_canvas_fallback": "Canvas unavailable \u2014 showing accessible node list.",
    "mission.lean.tree_showing_slice": "Showing {shown} of {total} nodes at depth {depth}",
    "mission.lean.tree_showing_all": "Showing {shown} of {total} nodes",
    "mission.lean.zoom_in": "Zoom in",
    "mission.lean.zoom_out": "Zoom out",
    "mission.lean.zoom_reset": "Reset view",
    "mission.lean.inspector_title": "Declaration Inspector",
    "mission.lean.inspector_empty": "Select a Lean node to inspect its signature, imports, races, and failure notes.",
    "mission.lean.inspector_close": "Close inspector",
    "mission.lean.inspector_signature": "Lean Signature",
    "mission.lean.inspector_summary": "Plain-English Summary",
    "mission.lean.inspector_dual_reading": "Independent Reading #{idx}",
    "mission.lean.inspector_imports": "Imports",
    "mission.lean.inspector_used_by": "Used by",
    "mission.lean.inspector_none": "None",
    "mission.lean.inspector_epistemic": "Verification Tier",
    "mission.lean.inspector_races": "Competing Races",
    "mission.lean.inspector_race_badge": "race:{count}",
    "mission.lean.inspector_negative_memory": "Negative Memory",
    "mission.lean.inspector_error_sig": "Latest Failure",
    "mission.lean.inspector_models": "Models Tried",
    "mission.lean.inspector_promote_gap": "Promote Gap to Card",
    "mission.lean.inspector_file": "File",
    "mission.lean.inspector_card": "Linked Card",
    "mission.lean.epistemic_kernel": "kernel",
    "mission.lean.epistemic_roundtrip": "roundtrip",
    "mission.lean.epistemic_agreement": "agreement",
    "mission.lean.epistemic_claim": "claim",
    "mission.lean.race_active": "{count} active parallel attempt(s)"
  });

  var NEW_I18N_KEYS = Object.freeze(
    Object.keys(DEFAULT_I18N).filter(function (k) {
      return k.indexOf("mission.frontier.") === 0 || k.indexOf("mission.lean.") === 0;
    })
  );

  var STYLE_TEXT = [
    ".cns-ml-root{display:flex;flex-direction:column;gap:14px;color:var(--text-primary,#0f172a);font-family:inherit;font-size:13px;line-height:1.45;}",
    ".cns-ml-root[dir='rtl']{direction:rtl;}",
    ".cns-ml-ltr{direction:ltr;unicode-bidi:isolate;}",
    ".cns-ml-mono{font-family:var(--font-mono,ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace);direction:ltr;unicode-bidi:isolate;font-size:11.5px;}",
    ".cns-ml-panel{background:var(--bg-surface,#ffffff);border:1px solid var(--border,#dce3ee);border-radius:var(--radius-md,10px);padding:12px 14px;}",
    ".cns-ml-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;}",
    ".cns-ml-title{margin:0;font-size:14px;font-weight:650;color:var(--text-primary,#0f172a);}",
    ".cns-ml-sub{margin:0;font-size:12px;color:var(--text-secondary,#475569);}",
    ".cns-ml-muted{font-size:11.5px;color:var(--text-muted,#64748b);}",
    ".cns-ml-badge{display:inline-flex;align-items:center;gap:4px;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:600;background:var(--bg-subtle,#eef2f7);color:var(--text-primary,#0f172a);border:1px solid var(--border,#dce3ee);}",
    ".cns-ml-badge-mode-ps{background:var(--accent-soft,#e8f0fe);color:var(--accent,#2563eb);border-color:transparent;}",
    ".cns-ml-badge-mode-del{background:#dcfce7;color:#14532d;border-color:transparent;}",
    ".cns-ml-badge-kernel{background:#dcfce7;color:#14532d;border-color:transparent;}",
    ".cns-ml-badge-roundtrip{background:#dbeafe;color:#1e3a8a;border-color:transparent;}",
    ".cns-ml-badge-agreement{background:#ede9fe;color:#4c1d95;border-color:transparent;}",
    ".cns-ml-badge-claim{background:var(--bg-subtle,#eef2f7);color:var(--text-secondary,#475569);border-color:transparent;}",
    ".cns-ml-badge-race{background:#dbeafe;color:#1d4ed8;border-color:#93c5fd;}",
    ".cns-ml-badge-stuck{background:#fef3c7;color:#92400e;border-color:#fcd34d;}",
    ".cns-ml-badge-dead{background:#fee2e2;color:#991b1b;border-color:#fca5a5;}",
    ".cns-ml-kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;}",
    ".cns-ml-kpi{background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-radius:8px;padding:10px 12px;display:flex;flex-direction:column;gap:3px;min-width:0;}",
    ".cns-ml-kpi-lbl{font-size:11px;font-weight:600;color:var(--text-secondary,#475569);text-transform:uppercase;letter-spacing:0.03em;}",
    ".cns-ml-kpi-val{font-size:21px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--text-primary,#0f172a);}",
    ".cns-ml-kpi-sub{font-size:11px;color:var(--text-secondary,#475569);}",
    ".cns-ml-kpi-solved .cns-ml-kpi-val{color:var(--ok,#059669);}",
    ".cns-ml-kpi-testing .cns-ml-kpi-val{color:var(--accent,#2563eb);}",
    ".cns-ml-kpi-stuck .cns-ml-kpi-val{color:var(--warn,#d97706);}",
    ".cns-ml-kpi-backtracked .cns-ml-kpi-val{color:var(--danger,#dc2626);}",
    ".cns-ml-spark-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(235px,1fr));gap:10px;margin-top:10px;}",
    ".cns-ml-spark-card{background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-radius:8px;padding:10px 12px;display:flex;flex-direction:column;gap:6px;min-width:0;}",
    ".cns-ml-spark-top{display:flex;align-items:baseline;justify-content:space-between;gap:8px;}",
    ".cns-ml-spark-val{font-size:14px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--text-primary,#0f172a);}",
    ".cns-ml-spark-svg{width:100%;height:42px;display:block;overflow:visible;}",
    ".cns-ml-spark-meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px;font-size:11px;color:var(--text-secondary,#475569);}",
    ".cns-ml-link{color:var(--accent,#2563eb);text-decoration:none;font-weight:600;background:transparent;border:none;padding:0;cursor:pointer;font-size:inherit;}",
    ".cns-ml-link:hover{text-decoration:underline;}",
    ".cns-ml-btn{border:1px solid var(--border-strong,#cbd5e1);background:var(--bg-surface,#ffffff);color:var(--text-primary,#0f172a);border-radius:6px;padding:4px 9px;font-size:11.5px;font-weight:600;cursor:pointer;}",
    ".cns-ml-btn:hover,.cns-ml-btn:focus-visible{border-color:var(--accent,#2563eb);outline:none;}",
    ".cns-ml-btn[aria-pressed='true']{background:var(--accent,#2563eb);border-color:var(--accent,#2563eb);color:#ffffff;}",
    ".cns-ml-btn-promote{border-color:var(--warn,#d97706);color:var(--warn,#d97706);background:var(--bg-surface,#ffffff);}",
    ".cns-ml-btn-promote:hover{background:#fef3c7;}",
    ".cns-ml-scrubber-ends{display:flex;justify-content:space-between;font-size:11px;color:var(--text-muted,#64748b);margin-bottom:4px;}",
    ".cns-ml-hist{display:flex;align-items:flex-end;gap:3px;min-height:132px;padding:6px 4px 2px;overflow-x:auto;touch-action:none;user-select:none;}",
    ".cns-ml-hist-col{display:flex;flex-direction:column;align-items:center;gap:3px;min-width:18px;flex:1 0 18px;border:1px solid transparent;border-radius:5px;padding:2px 1px;background:transparent;color:inherit;cursor:pointer;}",
    ".cns-ml-hist-col:focus-visible,.cns-ml-hist-col.is-active{border-color:var(--accent,#2563eb);background:var(--bg-elevated,#f8fafc);outline:none;}",
    ".cns-ml-hist-stack{display:flex;flex-direction:column-reverse;width:100%;min-height:96px;border-radius:3px;overflow:hidden;background:var(--bg-subtle,#eef2f7);}",
    ".cns-ml-hist-seg{width:100%;display:block;}",
    ".cns-ml-hist-lbl{font-size:10px;color:var(--text-secondary,#475569);font-variant-numeric:tabular-nums;}",
    ".cns-ml-legend{display:flex;flex-wrap:wrap;gap:10px;font-size:11px;color:var(--text-secondary,#475569);margin-top:8px;}",
    ".cns-ml-legend-item{display:inline-flex;align-items:center;gap:4px;}",
    ".cns-ml-dot{width:8px;height:8px;border-radius:50%;display:inline-block;flex-shrink:0;}",
    ".cns-ml-workspace{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:12px;align-items:start;}",
    ".cns-ml-workspace.no-drawer{grid-template-columns:minmax(0,1fr);}",
    "@media (max-width:960px){.cns-ml-workspace{grid-template-columns:minmax(0,1fr);}}",
    ".cns-ml-canvas-toolbar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;}",
    ".cns-ml-toolbar-group{display:flex;flex-wrap:wrap;align-items:center;gap:6px;}",
    ".cns-ml-canvas{width:100%;height:420px;display:block;border:1px solid var(--border,#dce3ee);border-radius:8px;background:var(--bg-elevated,#f8fafc);cursor:grab;touch-action:none;}",
    ".cns-ml-canvas:active{cursor:grabbing;}",
    ".cns-ml-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:6px;margin-top:10px;}",
    ".cns-ml-node-btn{display:flex;flex-direction:column;align-items:flex-start;gap:3px;text-align:start;background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-radius:7px;padding:7px 9px;color:inherit;cursor:pointer;font-size:12px;}",
    ".cns-ml-node-btn:hover,.cns-ml-node-btn:focus-visible,.cns-ml-node-btn.is-selected{border-color:var(--accent,#2563eb);background:var(--accent-soft,#e8f0fe);outline:none;}",
    ".cns-ml-drawer{background:var(--bg-surface,#ffffff);border:1px solid var(--border,#dce3ee);border-inline-start:3px solid var(--accent,#2563eb);border-radius:var(--radius-md,10px);padding:12px 14px;display:flex;flex-direction:column;gap:10px;position:sticky;top:12px;max-height:78vh;overflow-y:auto;}",
    ".cns-ml-drawer-head{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;}",
    ".cns-ml-drawer-sec{display:flex;flex-direction:column;gap:4px;border-top:1px solid var(--border,#dce3ee);padding-top:8px;}",
    ".cns-ml-drawer-lbl{font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:0.04em;color:var(--text-muted,#64748b);}",
    ".cns-ml-code{background:var(--bg-subtle,#eef2f7);border:1px solid var(--border,#dce3ee);border-radius:6px;padding:7px 9px;margin:0;white-space:pre-wrap;word-break:break-word;font-family:var(--font-mono,ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace);font-size:11.5px;direction:ltr;unicode-bidi:isolate;color:var(--text-primary,#0f172a);}",
    ".cns-ml-rel-list{display:flex;flex-wrap:wrap;gap:5px;}",
    ".cns-ml-rel-btn{border:1px solid var(--border,#dce3ee);background:var(--bg-elevated,#f8fafc);color:var(--accent,#2563eb);border-radius:6px;padding:2px 7px;font-size:11px;cursor:pointer;font-family:var(--font-mono,ui-monospace,monospace);direction:ltr;unicode-bidi:isolate;}",
    ".cns-ml-rel-btn:hover{border-color:var(--accent,#2563eb);}",
    ".cns-ml-neg-list{margin:0;padding-inline-start:16px;display:flex;flex-direction:column;gap:3px;font-size:12px;color:var(--text-secondary,#475569);}",
    ".cns-ml-gap-list{display:flex;flex-direction:column;gap:8px;margin-top:8px;}",
    ".cns-ml-gap-row{background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-inline-start:3px solid var(--warn,#d97706);border-radius:8px;padding:8px 10px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;}",
    ".cns-ml-empty{color:var(--text-secondary,#475569);font-size:12px;padding:8px 2px;}",
    "@media (prefers-color-scheme:dark){",
    ".cns-ml-badge-mode-del,.cns-ml-badge-kernel{background:#14532d66;color:#bbf7d0;}",
    ".cns-ml-badge-roundtrip{background:#1e3a8a66;color:#bfdbfe;}",
    ".cns-ml-badge-agreement{background:#4c1d9566;color:#ddd6fe;}",
    ".cns-ml-badge-race{background:#1e3a8a66;color:#bfdbfe;border-color:#3b82f688;}",
    ".cns-ml-badge-stuck{background:#78350f66;color:#fde68a;border-color:#f59e0b88;}",
    ".cns-ml-badge-dead{background:#7f1d1d66;color:#fecaca;border-color:#f8717188;}",
    ".cns-ml-btn-promote:hover{background:#78350f44;}",
    "}",
    ":root[data-theme='dark'] .cns-ml-badge-mode-del,:root[data-theme='dark'] .cns-ml-badge-kernel{background:#14532d66;color:#bbf7d0;}",
    ":root[data-theme='dark'] .cns-ml-badge-roundtrip{background:#1e3a8a66;color:#bfdbfe;}",
    ":root[data-theme='dark'] .cns-ml-badge-agreement{background:#4c1d9566;color:#ddd6fe;}",
    ":root[data-theme='dark'] .cns-ml-badge-race{background:#1e3a8a66;color:#bfdbfe;border-color:#3b82f688;}",
    ":root[data-theme='dark'] .cns-ml-badge-stuck{background:#78350f66;color:#fde68a;border-color:#f59e0b88;}",
    ":root[data-theme='dark'] .cns-ml-badge-dead{background:#7f1d1d66;color:#fecaca;border-color:#f8717188;}"
  ].join("\n");

  function sanitizeText(value) {
    if (value === null || value === undefined) return "";
    return String(value);
  }

  function safeUrl(raw) {
    var widget = rootScope && rootScope.CnsLensWidget;
    if (widget && typeof widget.safeUrl === "function") {
      return widget.safeUrl(raw);
    }
    if (typeof raw !== "string") return "";
    var s = raw.trim();
    if (!s || s.indexOf("\x00") !== -1 || /[\r\n\t]/.test(s)) return "";
    if (s.charAt(0) === "#" || s.charAt(0) === "/") {
      return s.indexOf("//") === 0 ? "" : s;
    }
    if (s.indexOf("./") === 0 || s.indexOf("../") === 0) return s;
    if (/^https?:\/\//i.test(s)) return s;
    return "";
  }

  function num(val, fallback) {
    var n = Number(val);
    return Number.isFinite(n) ? n : (fallback === undefined ? 0 : fallback);
  }

  function interpolate(template, vars) {
    var s = sanitizeText(template);
    if (!vars || typeof vars !== "object") return s;
    var keys = Object.keys(vars);
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      s = s.split("{" + k + "}").join(sanitizeText(vars[k]));
    }
    return s;
  }

  function makeTranslator(tFn) {
    return function tr(key, varsOrFallback) {
      var isVars = varsOrFallback && typeof varsOrFallback === "object" && !Array.isArray(varsOrFallback);
      var vars = isVars ? varsOrFallback : null;
      var explicitFallback = typeof varsOrFallback === "string" ? varsOrFallback : null;
      if (typeof tFn === "function") {
        var resolved = tFn(key, vars || undefined);
        if (typeof resolved === "string" && resolved && resolved !== key) {
          return vars ? interpolate(resolved, vars) : resolved;
        }
      }
      var fallback = explicitFallback !== null
        ? explicitFallback
        : (Object.prototype.hasOwnProperty.call(DEFAULT_I18N, key) ? DEFAULT_I18N[key] : key);
      return interpolate(fallback, vars);
    };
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
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function ensureStyles(doc) {
    if (!doc || !doc.head || typeof doc.createElement !== "function") return;
    if (doc.querySelector && doc.querySelector("style[" + STYLE_ATTR + "]")) return;
    var styleNode = doc.createElement("style");
    styleNode.setAttribute(STYLE_ATTR, VERSION);
    styleNode.textContent = STYLE_TEXT;
    doc.head.appendChild(styleNode);
  }

  function formatEpistemicBadge(doc, mark, tr) {
    var key = sanitizeText(mark || "claim").trim().toLowerCase();
    var info = EPISTEMIC_STAMPS[key] || EPISTEMIC_STAMPS.claim;
    var badge = el(doc, "span", "cns-ml-badge cns-ml-badge-" + info.label);
    var labelText = tr(info.key);
    badge.setAttribute("title", labelText);
    badge.textContent = info.label === "claim" ? labelText : info.glyph + " " + labelText;
    return badge;
  }

  function stateLabel(state, tr) {
    var st = normalizeState(state);
    return tr("mission.lean.state_" + st);
  }

  function normalizeState(raw) {
    var s = sanitizeText(raw || "ready").trim().toLowerCase();
    if (Object.prototype.hasOwnProperty.call(STATE_COLORS, s)) return s;
    return "ready";
  }

  function makeSafeLinkOrBtn(doc, href, text, onClickCb) {
    var safe = safeUrl(href);
    if (safe) {
      var a = el(doc, "a", "cns-ml-link", text);
      a.setAttribute("href", safe);
      if (/^https?:\/\//i.test(safe)) {
        a.setAttribute("target", "_blank");
        a.setAttribute("rel", "noopener noreferrer");
      }
      if (typeof onClickCb === "function") {
        a.addEventListener("click", function (ev) { onClickCb(ev, safe); });
      }
      return a;
    }
    if (typeof onClickCb === "function") {
      var btn = el(doc, "button", "cns-ml-link", text);
      btn.type = "button";
      btn.addEventListener("click", function (ev) { onClickCb(ev, ""); });
      return btn;
    }
    return null;
  }

  function buildSparklineSvg(doc, values, opts) {
    var width = 220;
    var height = 40;
    var pad = 4;
    var svg = svgEl(doc, "svg", {
      viewBox: "0 0 " + width + " " + height,
      preserveAspectRatio: "none",
      "class": "cns-ml-spark-svg cns-ml-ltr",
      role: "img",
      "aria-label": sanitizeText((opts && opts.title) || "Sparkline")
    });
    if (!values.length) return svg;
    var minV = values[0];
    var maxV = values[0];
    for (var i = 1; i < values.length; i++) {
      if (values[i] < minV) minV = values[i];
      if (values[i] > maxV) maxV = values[i];
    }
    var span = maxV - minV || 1;
    var pts = [];
    for (var j = 0; j < values.length; j++) {
      var x = values.length === 1 ? width / 2 : pad + (j / (values.length - 1)) * (width - pad * 2);
      var y = height - pad - ((values[j] - minV) / span) * (height - pad * 2);
      pts.push(x.toFixed(1) + "," + y.toFixed(1));
    }
    var color = (opts && opts.color) || "var(--accent,#2563eb)";
    if (values.length >= 2) {
      var areaPts = pts.slice();
      areaPts.push((width - pad).toFixed(1) + "," + (height - pad).toFixed(1));
      areaPts.push(pad.toFixed(1) + "," + (height - pad).toFixed(1));
      svg.appendChild(svgEl(doc, "polygon", {
        points: areaPts.join(" "),
        fill: color,
        "fill-opacity": "0.14"
      }));
      svg.appendChild(svgEl(doc, "polyline", {
        points: pts.join(" "),
        fill: "none",
        stroke: color,
        "stroke-width": "2",
        "stroke-linecap": "round",
        "stroke-linejoin": "round"
      }));
    }
    var lastPair = pts[pts.length - 1].split(",");
    svg.appendChild(svgEl(doc, "circle", {
      cx: lastPair[0],
      cy: lastPair[1],
      r: "3",
      fill: color
    }));
    return svg;
  }

  function extractSparklineValues(rawPoints) {
    var vals = [];
    if (!Array.isArray(rawPoints)) return vals;
    for (var i = 0; i < rawPoints.length; i++) {
      var pt = rawPoints[i];
      if (typeof pt === "number" && Number.isFinite(pt)) {
        vals.push(pt);
      } else if (pt && typeof pt === "object") {
        var v = pt.value !== undefined ? pt.value : (pt.solved !== undefined ? pt.solved : pt.y);
        vals.push(num(v, 0));
      }
    }
    return vals;
  }

  function resolveGapHref(gap) {
    if (!gap || typeof gap !== "object") return "";
    if (gap.href) return safeUrl(gap.href);
    if (gap.receipt_href) return safeUrl(gap.receipt_href);
    if (gap.card_href) return safeUrl(gap.card_href);
    if (gap.epic && gap.card_id) return "#card/" + encodeURIComponent(gap.epic) + "/" + encodeURIComponent(gap.card_id);
    return "";
  }

  function buildFrontierTracks(frontier, tr, isDelivery) {
    if (Array.isArray(frontier.tracks) && frontier.tracks.length) {
      return frontier.tracks;
    }
    var basePoints = Array.isArray(frontier.sparkline) ? frontier.sparkline : [];
    var lenses = Array.isArray(frontier.lenses) ? frontier.lenses : [];
    if (!lenses.length) {
      var overallCounts = frontier.counts || {};
      var tot = num(overallCounts.total, 0);
      var sol = num(overallCounts.solved, 0);
      var pct = tot > 0 ? Math.round((sol / tot) * 100) : 0;
      return [{
        track_id: isDelivery ? "delivery" : "frontier",
        label: isDelivery ? tr("mission.frontier.mode_delivery") : tr("mission.frontier.mode_problem_solving"),
        headline: isDelivery
          ? tr("mission.frontier.track_completed_label", { pct: pct })
          : tr("mission.frontier.track_resolved_label", { solved: sol, total: tot }),
        points: basePoints,
        epistemic_mark: num((frontier.epistemic_counts || {}).kernel, 0) > 0 ? "kernel"
          : (num((frontier.epistemic_counts || {}).roundtrip, 0) > 0 ? "roundtrip"
            : (num((frontier.epistemic_counts || {}).agreement, 0) > 0 ? "agreement" : "claim")),
        href: frontier.winning_receipt_url || frontier.winning_card_url || "",
        attribution: frontier.last_new_best || ""
      }];
    }
    var out = [];
    for (var i = 0; i < lenses.length; i++) {
      var lens = lenses[i] || {};
      var lid = sanitizeText(lens.lens_id || "track");
      var lc = lens.counts || {};
      var lec = lens.epistemic_counts || {};
      var lTot = num(lc.total, 0);
      var lSol = num(lc.solved, 0);
      var lPct = lTot > 0 ? Math.round((lSol / lTot) * 100) : 0;
      var headline;
      if (lens.best_metric !== undefined && lens.best_metric !== null && lens.best_metric !== "") {
        headline = tr("mission.frontier.track_best_metric", { val: lens.best_metric });
      } else if (lid === "lean-proof") {
        headline = tr("mission.frontier.track_proved_label", { pct: lPct });
      } else if (lid === "delivery" || isDelivery) {
        headline = tr("mission.frontier.track_completed_label", { pct: lPct });
      } else {
        headline = tr("mission.frontier.track_resolved_label", { solved: lSol, total: lTot });
      }
      var topMark = num(lec.kernel, 0) > 0 ? "kernel"
        : (num(lec.roundtrip, 0) > 0 ? "roundtrip"
          : (num(lec.agreement, 0) > 0 ? "agreement" : "claim"));
      out.push({
        track_id: lid,
        label: lens.label || lid,
        headline: headline,
        points: Array.isArray(lens.sparkline) && lens.sparkline.length ? lens.sparkline : basePoints,
        epistemic_mark: lens.epistemic_mark || topMark,
        attribution: lens.attribution || lens.last_new_best || "",
        href: lens.winning_receipt_url || lens.receipt_href || lens.card_href || lens.href || "",
        color: lid === "lean-proof" ? "#16a34a" : (lid === "experiments-search" ? "#2563eb" : (lid === "reasoning-dialectic" ? "#7c3aed" : "#0ea5e9"))
      });
    }
    return out;
  }

  /* -------------------------------------------------------------------------
   * 1. Universal Live Frontier Strip Renderer (problem_solving & delivery)
   * ------------------------------------------------------------------------- */

  function renderFrontierStrip(container, ctx) {
    if (!container) return null;
    var doc = container.ownerDocument || (rootScope && rootScope.document);
    if (!doc) return null;
    ensureStyles(doc);
    clearNode(container);

    var opts = ctx || {};
    var tr = makeTranslator(opts.t);
    var frontier = opts.frontier && typeof opts.frontier === "object" ? opts.frontier : {};
    var mode = sanitizeText(frontier.frontier_mode || "delivery").toLowerCase();
    var isDelivery = mode === "delivery";
    var counts = frontier.counts || {};
    var honesty = frontier.attempt_honesty || {};
    var passed = num(honesty.passed_attempts !== undefined ? honesty.passed_attempts : honesty.passed, 0);
    var totalAttempts = num(honesty.total_attempts !== undefined ? honesty.total_attempts : honesty.total, 0);
    var ratePct = totalAttempts > 0 ? Math.round((passed / totalAttempts) * 100) : 0;
    var activeRaces = num(honesty.active_races, 0);
    var testingCount = num(counts.testing, 0);
    var gaps = Array.isArray(frontier.gap_ledger) ? frontier.gap_ledger : [];

    var root = el(doc, "section", "cns-ml-root");
    root.setAttribute("data-cns-frontier-mode", isDelivery ? "delivery" : "problem_solving");
    if (opts.dir === "rtl" || opts.dir === "ltr") root.setAttribute("dir", opts.dir);

    var panel = el(doc, "div", "cns-ml-panel");
    var head = el(doc, "div", "cns-ml-head");
    var modeBadge = el(
      doc,
      "span",
      "cns-ml-badge " + (isDelivery ? "cns-ml-badge-mode-del" : "cns-ml-badge-mode-ps"),
      isDelivery ? tr("mission.frontier.mode_delivery") : tr("mission.frontier.mode_problem_solving")
    );
    head.appendChild(modeBadge);
    if (gaps.length > 0) {
      head.appendChild(el(doc, "span", "cns-ml-badge cns-ml-badge-stuck", tr("mission.frontier.open_gaps_count", { count: gaps.length })));
    }
    panel.appendChild(head);

    var kpiItems = [
      {
        tone: "solved",
        label: isDelivery ? tr("mission.frontier.kpi_completed") : tr("mission.kpi_solved"),
        value: String(num(counts.solved, 0)),
        sub: ""
      },
      {
        tone: "testing",
        label: isDelivery ? tr("mission.frontier.kpi_testing_delivery") : tr("mission.kpi_testing"),
        value: activeRaces > 0 ? (testingCount + " / " + activeRaces) : String(testingCount),
        sub: activeRaces > 0 ? tr("mission.lean.race_active", { count: activeRaces }) : ""
      },
      {
        tone: "stuck",
        label: isDelivery ? tr("mission.frontier.kpi_stuck_delivery") : tr("mission.kpi_stuck"),
        value: String(Math.max(num(counts.stuck, 0), gaps.length)),
        sub: ""
      },
      {
        tone: "backtracked",
        label: isDelivery ? tr("mission.frontier.kpi_backtracked_rewound") : tr("mission.frontier.kpi_backtracked_dead_end"),
        value: String(num(counts.backtracked, 0)),
        sub: ""
      },
      {
        tone: "neutral",
        label: tr("mission.kpi_attempt_honesty"),
        value: totalAttempts > 0 ? (passed + " / " + totalAttempts) : "0 / 0",
        sub: totalAttempts > 0
          ? tr("mission.frontier.attempt_honesty_sub", { passed: passed, total: totalAttempts, rate: ratePct })
          : tr("mission.frontier.attempt_honesty_empty")
      }
    ];

    var grid = el(doc, "div", "cns-ml-kpi-grid");
    for (var i = 0; i < kpiItems.length; i++) {
      var item = kpiItems[i];
      var card = el(doc, "div", "cns-ml-kpi cns-ml-kpi-" + item.tone);
      card.setAttribute("data-kpi-tone", item.tone);
      card.appendChild(el(doc, "div", "cns-ml-kpi-lbl", item.label));
      var valEl = el(doc, "div", "cns-ml-kpi-val cns-ml-ltr", item.value);
      card.appendChild(valEl);
      if (item.sub) card.appendChild(el(doc, "div", "cns-ml-kpi-sub", item.sub));
      grid.appendChild(card);
    }
    panel.appendChild(grid);

    // Track frontier sparklines
    var tracks = buildFrontierTracks(frontier, tr, isDelivery);
    var sparkHead = el(doc, "div", "cns-ml-head");
    sparkHead.style.marginTop = "12px";
    sparkHead.style.marginBottom = "4px";
    sparkHead.appendChild(el(doc, "h3", "cns-ml-title", tr("mission.frontier.tracks_title")));
    panel.appendChild(sparkHead);

    var sparkGrid = el(doc, "div", "cns-ml-spark-grid");
    for (var tIdx = 0; tIdx < tracks.length; tIdx++) {
      (function (trItem) {
        var sc = el(doc, "div", "cns-ml-spark-card");
        var top = el(doc, "div", "cns-ml-spark-top");
        top.appendChild(el(doc, "strong", "", trItem.label || trItem.track_id || "Track"));
        top.appendChild(el(doc, "span", "cns-ml-spark-val", trItem.headline || ""));
        sc.appendChild(top);

        var vals = extractSparklineValues(trItem.points || trItem.series);
        if (vals.length) {
          sc.appendChild(buildSparklineSvg(doc, vals, { title: trItem.label || "Sparkline", color: trItem.color }));
        } else {
          sc.appendChild(el(doc, "div", "cns-ml-empty", tr("mission.sparkline_empty")));
        }

        var meta = el(doc, "div", "cns-ml-spark-meta");
        if (trItem.epistemic_mark) {
          meta.appendChild(formatEpistemicBadge(doc, trItem.epistemic_mark, tr));
        }
        if (trItem.attribution) {
          meta.appendChild(el(doc, "span", "", tr("mission.sparkline_best") + ": " + sanitizeText(trItem.attribution)));
        }
        var winHref = safeUrl(trItem.href || trItem.winning_receipt_url || trItem.receipt_href || trItem.card_href || "");
        if (winHref) {
          var linkLabel = isDelivery ? tr("mission.frontier.track_card_link") : tr("mission.frontier.track_receipt_link");
          var lnk = makeSafeLinkOrBtn(doc, winHref, linkLabel, typeof opts.onSelectCard === "function"
            ? function (_ev, url) { opts.onSelectCard(url, trItem); }
            : null);
          if (lnk) meta.appendChild(lnk);
        }
        if (meta.childNodes.length) sc.appendChild(meta);
        sparkGrid.appendChild(sc);
      })(tracks[tIdx] || {});
    }
    panel.appendChild(sparkGrid);

    // Inline Gap Ledger summary (with 1-click Promote Gap when writable)
    if (gaps.length > 0) {
      var gapHead = el(doc, "div", "cns-ml-head");
      gapHead.style.marginTop = "12px";
      gapHead.style.marginBottom = "4px";
      gapHead.appendChild(el(doc, "h3", "cns-ml-title", tr("mission.gaps_title")));
      panel.appendChild(gapHead);
      var gapList = el(doc, "div", "cns-ml-gap-list");
      for (var g = 0; g < gaps.length; g++) {
        (function (gap) {
          var row = el(doc, "div", "cns-ml-gap-row");
          var info = el(doc, "div", "");
          info.appendChild(el(doc, "strong", "", gap.title || gap.node_id || "Gap"));
          if (gap.error_signature) {
            info.appendChild(el(doc, "div", "cns-ml-muted", gap.error_signature));
          }
          row.appendChild(info);
          var actions = el(doc, "div", "cns-ml-toolbar-group");
          var gHref = resolveGapHref(gap);
          if (gHref) {
            var gl = makeSafeLinkOrBtn(doc, gHref, tr("mission.open_link"), typeof opts.onSelectCard === "function"
              ? function (_ev, url) { opts.onSelectCard(url, gap); }
              : null);
            if (gl) actions.appendChild(gl);
          }
          if (opts.writable && typeof opts.onPromoteGap === "function") {
            var pb = el(doc, "button", "cns-ml-btn cns-ml-btn-promote", tr("mission.gaps_promote"));
            pb.type = "button";
            pb.addEventListener("click", function () { opts.onPromoteGap(gap); });
            actions.appendChild(pb);
          }
          if (actions.childNodes.length) row.appendChild(actions);
          gapList.appendChild(row);
        })(gaps[g] || {});
      }
      panel.appendChild(gapList);
    }

    root.appendChild(panel);
    container.appendChild(root);
    return root;
  }

  /* -------------------------------------------------------------------------
   * 2. Lean Proof & Verification Tree Data Index, Layout & Spatial Hash
   * ------------------------------------------------------------------------- */

  function extractNodeImports(node) {
    var out = [];
    var seen = {};
    function pushId(id) {
      var s = sanitizeText(id).trim();
      if (!s || seen[s]) return;
      seen[s] = true;
      out.push(s);
    }
    var parents = Array.isArray(node.parents) ? node.parents : [];
    for (var i = 0; i < parents.length; i++) pushId(parents[i]);
    var rels = Array.isArray(node.relations) ? node.relations : [];
    for (var j = 0; j < rels.length; j++) {
      var r = rels[j];
      if (!r || typeof r !== "object") continue;
      var rt = sanitizeText(r.type || r.rel || "").toLowerCase();
      if (rt === "imports" || rt === "uses_decl" || rt === "depends_on" || rt === "derives_from") {
        pushId(r.target || r.to);
      }
    }
    var explicit = node.imports || (node.meta && node.meta.imports);
    if (Array.isArray(explicit)) {
      for (var k = 0; k < explicit.length; k++) pushId(explicit[k]);
    }
    return out;
  }

  function buildLeanIndex(payload) {
    var data = payload && typeof payload === "object" ? payload : {};
    var nodes = Array.isArray(data.nodes) ? data.nodes : [];
    var edges = Array.isArray(data.edges) ? data.edges : [];
    var nodeById = new Map();
    var importsById = new Map();
    var usedById = new Map();
    var binMap = new Map();
    var maxDepth = 0;

    function ensureBin(d) {
      if (!binMap.has(d)) {
        binMap.set(d, {
          depth: d,
          solved: 0,
          testing: 0,
          ready: 0,
          stuck: 0,
          backtracked: 0,
          blocked: 0,
          not_loaded: 0,
          total: 0,
          nodes: []
        });
      }
      return binMap.get(d);
    }

    // Seed optional backend-aggregated bins (supports 175K+ unloaded modules)
    var rawBins = Array.isArray(data.depth_bins) ? data.depth_bins : [];
    for (var rb = 0; rb < rawBins.length; rb++) {
      var b = rawBins[rb];
      if (!b || typeof b !== "object") continue;
      var bd = Math.max(0, Math.floor(num(b.depth, rb)));
      if (bd > maxDepth) maxDepth = bd;
      var target = ensureBin(bd);
      for (var s = 0; s < STATE_ORDER.length; s++) {
        var sk = STATE_ORDER[s];
        target[sk] += Math.max(0, Math.floor(num(b[sk], 0)));
      }
      target.total = Math.max(
        num(b.total, 0),
        target.solved + target.testing + target.ready + target.stuck + target.backtracked + target.blocked + target.not_loaded
      );
    }

    var seedBinsPresent = rawBins.length > 0;
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n || typeof n !== "object") continue;
      var nid = sanitizeText(n.node_id || n.id || ("lean:" + i));
      var d = Math.max(0, Math.floor(num(n.depth, 0)));
      if (d > maxDepth) maxDepth = d;
      var st = n.loaded === false ? "not_loaded" : normalizeState(n.state);
      nodeById.set(nid, n);
      if (!importsById.has(nid)) importsById.set(nid, []);
      if (!usedById.has(nid)) usedById.set(nid, []);
      var bin = ensureBin(d);
      bin.nodes.push(n);
      if (!seedBinsPresent) {
        bin[st] += 1;
        bin.total += 1;
      }
      var imps = extractNodeImports(n);
      var impArr = importsById.get(nid);
      for (var m = 0; m < imps.length; m++) {
        var impId = imps[m];
        if (impArr.indexOf(impId) === -1) impArr.push(impId);
        if (!usedById.has(impId)) usedById.set(impId, []);
        var ub = usedById.get(impId);
        if (ub.indexOf(nid) === -1) ub.push(nid);
      }
    }

    // Merge explicit edges into imports/used_by maps
    for (var e = 0; e < edges.length; e++) {
      var ed = edges[e];
      if (!ed || typeof ed !== "object") continue;
      var fromId = sanitizeText(ed.from || ed.source || "");
      var toId = sanitizeText(ed.to || ed.target || "");
      if (!fromId || !toId || fromId === toId) continue;
      if (!importsById.has(fromId)) importsById.set(fromId, []);
      var fImps = importsById.get(fromId);
      if (fImps.indexOf(toId) === -1) fImps.push(toId);
      if (!usedById.has(toId)) usedById.set(toId, []);
      var tUsed = usedById.get(toId);
      if (tUsed.indexOf(fromId) === -1) tUsed.push(fromId);
    }

    // Allow explicit node.used_by arrays
    for (var u = 0; u < nodes.length; u++) {
      var un = nodes[u];
      if (!un || typeof un !== "object") continue;
      var unid = sanitizeText(un.node_id || un.id || ("lean:" + u));
      var explicitUb = un.used_by || (un.meta && un.meta.used_by);
      if (Array.isArray(explicitUb)) {
        var destUb = usedById.get(unid);
        for (var uk = 0; uk < explicitUb.length; uk++) {
          var uid = sanitizeText(explicitUb[uk]).trim();
          if (uid && destUb.indexOf(uid) === -1) destUb.push(uid);
        }
      }
    }

    var depthBins = Array.from(binMap.values()).sort(function (a, b) { return a.depth - b.depth; });
    var gapIds = new Set();
    var gaps = Array.isArray(data.gap_ledger) ? data.gap_ledger : [];
    for (var gi = 0; gi < gaps.length; gi++) {
      if (gaps[gi] && gaps[gi].node_id) gapIds.add(sanitizeText(gaps[gi].node_id));
    }

    return {
      nodes: nodes,
      edges: edges,
      nodeById: nodeById,
      importsById: importsById,
      usedById: usedById,
      depthBins: depthBins,
      binByDepth: binMap,
      maxDepth: maxDepth,
      gapIds: gapIds,
      gapLedger: gaps
    };
  }

  function cellKey(cx, cy) {
    return (cx + 32768) * 65536 + (cy + 32768);
  }

  function computeTreeLayout(nodes, opts) {
    var count = nodes.length;
    var cfg = opts || {};
    var cellSize = num(cfg.cellSize, SPATIAL_CELL_SIZE);
    var colGap = num(cfg.colGap, count > 2000 ? 64 : 112);
    var rowGap = num(cfg.rowGap, count > 2000 ? 12 : 24);
    var padX = 48;
    var padY = 36;

    var xs = new Float32Array(count);
    var ys = new Float32Array(count);
    var radii = new Float32Array(count);
    var states = new Array(count);
    var idToIdx = new Map();
    var depthBuckets = new Map();

    for (var i = 0; i < count; i++) {
      var n = nodes[i] || {};
      var d = Math.max(0, Math.floor(num(n.depth, 0)));
      if (!depthBuckets.has(d)) depthBuckets.set(d, []);
      depthBuckets.get(d).push(i);
      states[i] = n.loaded === false ? "not_loaded" : normalizeState(n.state);
      idToIdx.set(sanitizeText(n.node_id || n.id || ("lean:" + i)), i);
    }

    var sortedDepths = Array.from(depthBuckets.keys()).sort(function (a, b) { return a - b; });
    var maxColCount = 1;
    for (var c = 0; c < sortedDepths.length; c++) {
      var bucket = depthBuckets.get(sortedDepths[c]);
      if (bucket.length > maxColCount) maxColCount = bucket.length;
    }

    // For very large single-depth columns, wrap into sub-columns so aspect ratio stays balanced.
    var maxRowsPerCol = count > 2000 ? Math.max(40, Math.ceil(Math.sqrt(count))) : Math.max(24, maxColCount);
    var curX = padX;
    var minX = Infinity;
    var maxX = -Infinity;
    var minY = Infinity;
    var maxY = -Infinity;
    var spatial = new Map();

    for (var col = 0; col < sortedDepths.length; col++) {
      var arr = depthBuckets.get(sortedDepths[col]);
      // Lightweight single-pass priority ordering for small/medium columns
      if (arr.length <= 2000) {
        arr.sort(function (ia, ib) {
          var pa = STATE_SORT_PRIORITY[states[ia]];
          var pb = STATE_SORT_PRIORITY[states[ib]];
          if (pa !== pb) return pa - pb;
          return ia - ib;
        });
      }
      var subCols = Math.max(1, Math.ceil(arr.length / maxRowsPerCol));
      var rowsInSub = Math.ceil(arr.length / subCols);
      for (var r = 0; r < arr.length; r++) {
        var idx = arr[r];
        var sc = Math.floor(r / rowsInSub);
        var sr = r % rowsInSub;
        var x = curX + sc * (count > 2000 ? 14 : 26);
        var y = padY + sr * rowGap;
        xs[idx] = x;
        ys[idx] = y;
        var st = states[idx];
        var rad = count > 4000 ? 3.2 : (count > 800 ? 4.5 : 7);
        if (st === "stuck" || st === "backtracked") rad += 1.2;
        radii[idx] = rad;
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
        var hKey = cellKey(Math.floor(x / cellSize), Math.floor(y / cellSize));
        var bucketArr = spatial.get(hKey);
        if (bucketArr) bucketArr.push(idx);
        else spatial.set(hKey, [idx]);
      }
      curX += subCols * (count > 2000 ? 14 : 26) + colGap;
    }

    if (!Number.isFinite(minX)) {
      minX = 0; maxX = 100; minY = 0; maxY = 100;
    }
    return {
      nodes: nodes,
      count: count,
      xs: xs,
      ys: ys,
      radii: radii,
      states: states,
      idToIdx: idToIdx,
      spatial: spatial,
      cellSize: cellSize,
      bounds: { minX: minX, maxX: maxX, minY: minY, maxY: maxY }
    };
  }

  function hitTestSpatialHash(layout, worldX, worldY, hitRadius) {
    if (!layout || !layout.count) return -1;
    var r = Math.max(4, num(hitRadius, 12));
    var cs = layout.cellSize;
    var minCx = Math.floor((worldX - r) / cs);
    var maxCx = Math.floor((worldX + r) / cs);
    var minCy = Math.floor((worldY - r) / cs);
    var maxCy = Math.floor((worldY + r) / cs);
    var bestIdx = -1;
    var bestD2 = r * r;
    for (var cx = minCx; cx <= maxCx; cx++) {
      for (var cy = minCy; cy <= maxCy; cy++) {
        var bucket = layout.spatial.get(cellKey(cx, cy));
        if (!bucket) continue;
        for (var i = 0; i < bucket.length; i++) {
          var idx = bucket[i];
          var dx = layout.xs[idx] - worldX;
          var dy = layout.ys[idx] - worldY;
          var d2 = dx * dx + dy * dy;
          var effR = Math.max(r, layout.radii[idx] + 4);
          if (d2 <= effR * effR && d2 < bestD2) {
            bestD2 = d2;
            bestIdx = idx;
          }
        }
      }
    }
    return bestIdx;
  }

  function renderTreeToCanvas(ctx, layout, edges, view, selectedId, hoveredId) {
    var width = view.width;
    var height = view.height;
    var zoom = view.zoom;
    var panX = view.panX;
    var panY = view.panY;

    ctx.save();
    ctx.clearRect(0, 0, width, height);
    ctx.translate(panX, panY);
    ctx.scale(zoom, zoom);

    var visMinX = (-panX) / zoom - 20;
    var visMaxX = (width - panX) / zoom + 20;
    var visMinY = (-panY) / zoom - 20;
    var visMaxY = (height - panY) / zoom + 20;

    // 1. Draw edges (capped cleanly for 10K+ frame budget; selected node edges always drawn)
    var selIdx = selectedId ? layout.idToIdx.get(selectedId) : -1;
    var edgeCap = layout.count > 1500 ? 600 : DEFAULT_MAX_EDGES_FULL;
    ctx.lineWidth = Math.max(0.6, 1.1 / Math.max(zoom, 0.5));
    var drawnEdges = 0;
    ctx.strokeStyle = "rgba(100,116,139,0.28)";
    ctx.beginPath();
    for (var e = 0; e < edges.length && drawnEdges < edgeCap; e++) {
      var ed = edges[e];
      if (!ed) continue;
      var ai = layout.idToIdx.get(sanitizeText(ed.from || ed.source));
      var bi = layout.idToIdx.get(sanitizeText(ed.to || ed.target));
      if (ai === undefined || bi === undefined) continue;
      var ax = layout.xs[ai]; var ay = layout.ys[ai];
      var bx = layout.xs[bi]; var by = layout.ys[bi];
      if ((ax < visMinX && bx < visMinX) || (ax > visMaxX && bx > visMaxX)) continue;
      if ((ay < visMinY && by < visMinY) || (ay > visMaxY && by > visMaxY)) continue;
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, by);
      drawnEdges += 1;
    }
    ctx.stroke();

    // Highlight incident edges for selected node
    if (selIdx !== undefined && selIdx >= 0) {
      ctx.strokeStyle = "#2563eb";
      ctx.lineWidth = Math.max(1.2, 2.0 / Math.max(zoom, 0.5));
      ctx.beginPath();
      for (var se = 0; se < edges.length; se++) {
        var sed = edges[se];
        if (!sed) continue;
        var sai = layout.idToIdx.get(sanitizeText(sed.from || sed.source));
        var sbi = layout.idToIdx.get(sanitizeText(sed.to || sed.target));
        if (sai !== selIdx && sbi !== selIdx) continue;
        if (sai === undefined || sbi === undefined) continue;
        ctx.moveTo(layout.xs[sai], layout.ys[sai]);
        ctx.lineTo(layout.xs[sbi], layout.ys[sbi]);
      }
      ctx.stroke();
    }

    // 2. Batch node fills per state color for fast 10K+ rendering
    var batches = {};
    for (var st = 0; st < STATE_ORDER.length; st++) batches[STATE_ORDER[st]] = [];
    var raceIndices = [];
    for (var i = 0; i < layout.count; i++) {
      var x = layout.xs[i];
      var y = layout.ys[i];
      if (x < visMinX || x > visMaxX || y < visMinY || y > visMaxY) continue;
      var sKey = layout.states[i] || "ready";
      if (batches[sKey]) batches[sKey].push(i);
      else batches.ready.push(i);
      var nodeObj = layout.nodes[i];
      if (nodeObj && nodeObj.attempts && num(nodeObj.attempts.active_races, 0) > 0) {
        raceIndices.push(i);
      }
    }

    var useSquares = layout.count > 2500 && zoom < 1.25;
    for (var b = 0; b < STATE_ORDER.length; b++) {
      var key = STATE_ORDER[b];
      var list = batches[key];
      if (!list.length) continue;
      ctx.fillStyle = STATE_COLORS[key];
      ctx.beginPath();
      for (var k = 0; k < list.length; k++) {
        var ni = list[k];
        var nx = layout.xs[ni];
        var ny = layout.ys[ni];
        var nr = layout.radii[ni];
        if (useSquares) {
          ctx.rect(nx - nr, ny - nr, nr * 2, nr * 2);
        } else {
          ctx.moveTo(nx + nr, ny);
          ctx.arc(nx, ny, nr, 0, TWO_PI);
        }
      }
      ctx.fill();
    }

    // 3. Outer halo for active parallel races
    if (raceIndices.length) {
      ctx.strokeStyle = "#1d4ed8";
      ctx.lineWidth = Math.max(1, 1.8 / Math.max(zoom, 0.5));
      ctx.beginPath();
      for (var ri = 0; ri < raceIndices.length; ri++) {
        var rIdx = raceIndices[ri];
        var rx = layout.xs[rIdx]; var ry = layout.ys[rIdx]; var rr = layout.radii[rIdx] + 3;
        ctx.moveTo(rx + rr, ry);
        ctx.arc(rx, ry, rr, 0, TWO_PI);
      }
      ctx.stroke();
    }

    // 4. Crisp labels when zoomed in or node count is compact
    if (layout.count <= 45 || zoom >= 1.55) {
      ctx.fillStyle = view.labelColor || "#334155";
      ctx.font = "11px sans-serif";
      ctx.textBaseline = "middle";
      var labelsDrawn = 0;
      for (var li = 0; li < layout.count && labelsDrawn < 120; li++) {
        var lx = layout.xs[li];
        var ly = layout.ys[li];
        if (lx < visMinX || lx > visMaxX || ly < visMinY || ly > visMaxY) continue;
        var lNode = layout.nodes[li];
        var title = sanitizeText((lNode && (lNode.title || lNode.node_id)) || "").slice(0, 26);
        if (title) {
          ctx.fillText(title, lx + layout.radii[li] + 4, ly);
          labelsDrawn += 1;
        }
      }
    }

    // 5. Selection & hover rings
    var hiIds = [
      { id: hoveredId, color: "#64748b", width: 1.5 },
      { id: selectedId, color: "#0f172a", width: 2.5 }
    ];
    for (var h = 0; h < hiIds.length; h++) {
      if (!hiIds[h].id) continue;
      var hi = layout.idToIdx.get(hiIds[h].id);
      if (hi === undefined) continue;
      ctx.strokeStyle = hiIds[h].color;
      ctx.lineWidth = Math.max(1.2, hiIds[h].width / Math.max(zoom, 0.5));
      ctx.beginPath();
      ctx.arc(layout.xs[hi], layout.ys[hi], layout.radii[hi] + 4, 0, TWO_PI);
      ctx.stroke();
    }

    ctx.restore();
    return drawnEdges;
  }

  /* -------------------------------------------------------------------------
   * 3. Lean Inspector Drawer Builder
   * ------------------------------------------------------------------------- */

  function buildGapPayloadFromNode(node) {
    var attempts = node.attempts || {};
    return {
      node_id: sanitizeText(node.node_id || node.id || ""),
      lens_id: sanitizeText(node.lens_id || "lean-proof"),
      domain: sanitizeText(node.domain || "lean"),
      title: sanitizeText(node.title || node.node_id || ""),
      depth: num(node.depth, 0),
      failed_attempts: num(attempts.failed, 0),
      total_attempts: num(attempts.total, 0),
      models_tried: Array.isArray(node.models_tried) ? node.models_tried.slice() : [],
      error_signature: sanitizeText(node.error_signature || ""),
      negative_memory: Array.isArray(node.negative_memory) ? node.negative_memory.slice() : [],
      scope_id: sanitizeText(node.scope_id || "public"),
      promotable_to_card: true
    };
  }

  function renderInspectorDrawer(doc, drawerEl, node, index, opts, tr, callbacks) {
    clearNode(drawerEl);
    drawerEl.setAttribute("role", "region");
    drawerEl.setAttribute("aria-label", tr("mission.lean.inspector_title"));

    var head = el(doc, "div", "cns-ml-drawer-head");
    var headLeft = el(doc, "div", "");
    headLeft.appendChild(el(doc, "div", "cns-ml-drawer-lbl", tr("mission.lean.inspector_title")));
    if (!node) {
      head.appendChild(headLeft);
      drawerEl.appendChild(head);
      drawerEl.appendChild(el(doc, "div", "cns-ml-empty", tr("mission.lean.inspector_empty")));
      return;
    }

    var nid = sanitizeText(node.node_id || node.id || "");
    headLeft.appendChild(el(doc, "h3", "cns-ml-title cns-ml-ltr", node.title || nid));
    head.appendChild(headLeft);
    var closeBtn = el(doc, "button", "cns-ml-btn", "\u00D7");
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", tr("mission.lean.inspector_close"));
    closeBtn.addEventListener("click", function () { callbacks.onClose(); });
    head.appendChild(closeBtn);
    drawerEl.appendChild(head);

    // Status + Epistemic Badge + Race badge
    var badgeRow = el(doc, "div", "cns-ml-toolbar-group");
    var st = node.loaded === false ? "not_loaded" : normalizeState(node.state);
    var stBadge = el(doc, "span", "cns-ml-badge");
    var stDot = el(doc, "span", "cns-ml-dot");
    stDot.style.backgroundColor = STATE_COLORS[st];
    stBadge.appendChild(stDot);
    stBadge.appendChild(el(doc, "span", "", stateLabel(st, tr)));
    badgeRow.appendChild(stBadge);
    badgeRow.appendChild(formatEpistemicBadge(doc, node.epistemic_mark || "claim", tr));
    var racesCount = num(node.attempts && node.attempts.active_races, 0);
    if (racesCount > 0) {
      badgeRow.appendChild(el(doc, "span", "cns-ml-badge cns-ml-badge-race", tr("mission.lean.inspector_race_badge", { count: racesCount })));
    }
    drawerEl.appendChild(badgeRow);

    // Lean declaration signature
    var meta = node.meta && typeof node.meta === "object" ? node.meta : {};
    var sig = node.signature || meta.signature || meta.declaration || node.declaration || "";
    var sigSec = el(doc, "div", "cns-ml-drawer-sec");
    sigSec.appendChild(el(doc, "div", "cns-ml-drawer-lbl", tr("mission.lean.inspector_signature")));
    sigSec.appendChild(el(doc, "pre", "cns-ml-code", sig || (sanitizeText(meta.kind || "theorem") + " " + sanitizeText(node.title || nid))));
    drawerEl.appendChild(sigSec);

    // Plain-English summary + optional dual independent readings
    var summary = node.summary || meta.summary || meta.plain_summary || "";
    var dualReadings = Array.isArray(node.dual_readings) ? node.dual_readings
      : (Array.isArray(meta.dual_readings) ? meta.dual_readings : []);
    if (summary || dualReadings.length) {
      var sumSec = el(doc, "div", "cns-ml-drawer-sec");
      sumSec.appendChild(el(doc, "div", "cns-ml-drawer-lbl", tr("mission.lean.inspector_summary")));
      if (summary) sumSec.appendChild(el(doc, "div", "", summary));
      for (var dr = 0; dr < dualReadings.length; dr++) {
        sumSec.appendChild(el(doc, "div", "cns-ml-muted", tr("mission.lean.inspector_dual_reading", { idx: dr + 1 }) + ": " + sanitizeText(dualReadings[dr])));
      }
      drawerEl.appendChild(sumSec);
    }

    // File / Linked Card
    if (meta.file || (node.epic && node.card_id)) {
      var refSec = el(doc, "div", "cns-ml-drawer-sec");
      if (meta.file) {
        refSec.appendChild(el(doc, "div", "cns-ml-drawer-lbl", tr("mission.lean.inspector_file")));
        refSec.appendChild(el(doc, "div", "cns-ml-mono", meta.file));
      }
      if (node.epic && node.card_id) {
        refSec.appendChild(el(doc, "div", "cns-ml-drawer-lbl", tr("mission.lean.inspector_card")));
        var cHref = "#card/" + encodeURIComponent(node.epic) + "/" + encodeURIComponent(node.card_id);
        var cLnk = makeSafeLinkOrBtn(doc, cHref, node.epic + "/" + node.card_id, typeof opts.onSelectCard === "function"
          ? function (_ev, url) { opts.onSelectCard(url, node); }
          : null);
        if (cLnk) refSec.appendChild(cLnk);
      }
      drawerEl.appendChild(refSec);
    }

    // Imports & Used by clickable relation jumps
    function appendRelSection(labelKey, ids) {
      var sec = el(doc, "div", "cns-ml-drawer-sec");
      sec.appendChild(el(doc, "div", "cns-ml-drawer-lbl", tr(labelKey)));
      if (!ids || !ids.length) {
        sec.appendChild(el(doc, "span", "cns-ml-muted", tr("mission.lean.inspector_none")));
      } else {
        var wrap = el(doc, "div", "cns-ml-rel-list");
        for (var i = 0; i < Math.min(ids.length, 40); i++) {
          (function (relId) {
            var targetNode = index.nodeById.get(relId);
            var btn = el(doc, "button", "cns-ml-rel-btn", targetNode ? (targetNode.title || relId) : relId);
            btn.type = "button";
            btn.addEventListener("click", function () { callbacks.onJumpNode(relId); });
            wrap.appendChild(btn);
          })(ids[i]);
        }
        sec.appendChild(wrap);
      }
      drawerEl.appendChild(sec);
    }
    appendRelSection("mission.lean.inspector_imports", index.importsById.get(nid) || []);
    appendRelSection("mission.lean.inspector_used_by", index.usedById.get(nid) || []);

    // Competing races
    var raceDetails = Array.isArray(node.races) ? node.races
      : (Array.isArray(meta.races) ? meta.races
        : (Array.isArray(node.competing_attempts) ? node.competing_attempts : []));
    if (racesCount > 0 || raceDetails.length) {
      var raceSec = el(doc, "div", "cns-ml-drawer-sec");
      raceSec.appendChild(el(doc, "div", "cns-ml-drawer-lbl", tr("mission.lean.inspector_races")));
      if (racesCount > 0) {
        raceSec.appendChild(el(doc, "div", "cns-ml-sub", tr("mission.lean.race_active", { count: racesCount })));
      }
      if (raceDetails.length) {
        var rUl = el(doc, "ul", "cns-ml-neg-list");
        for (var rc = 0; rc < raceDetails.length; rc++) {
          var rd = raceDetails[rc];
          var txt = typeof rd === "string"
            ? rd
            : [rd.model || rd.agent || rd.id, rd.status || rd.outcome, rd.summary].filter(Boolean).join(" \u2014 ");
          rUl.appendChild(el(doc, "li", "", txt));
        }
        raceSec.appendChild(rUl);
      }
      drawerEl.appendChild(raceSec);
    }

    // Negative Memory trail
    var negMem = Array.isArray(node.negative_memory) ? node.negative_memory : [];
    var modelsTried = Array.isArray(node.models_tried) ? node.models_tried : [];
    if (node.error_signature || negMem.length || modelsTried.length) {
      var nmSec = el(doc, "div", "cns-ml-drawer-sec");
      nmSec.appendChild(el(doc, "div", "cns-ml-drawer-lbl", tr("mission.lean.inspector_negative_memory")));
      if (modelsTried.length) {
        nmSec.appendChild(el(doc, "div", "cns-ml-muted", tr("mission.lean.inspector_models") + ": " + modelsTried.join(", ")));
      }
      if (node.error_signature) {
        nmSec.appendChild(el(doc, "div", "cns-ml-badge cns-ml-badge-dead", tr("mission.lean.inspector_error_sig") + ": " + node.error_signature));
      }
      if (negMem.length) {
        var ul = el(doc, "ul", "cns-ml-neg-list");
        for (var nm = 0; nm < negMem.length; nm++) {
          ul.appendChild(el(doc, "li", "", negMem[nm]));
        }
        nmSec.appendChild(ul);
      }
      drawerEl.appendChild(nmSec);
    }

    // 1-click Promote Gap to Card (writable mode only)
    var isPromotable = st === "stuck" || st === "backtracked" || index.gapIds.has(nid) || Boolean(node.promotable_to_card);
    if (opts.writable && isPromotable) {
      var pSec = el(doc, "div", "cns-ml-drawer-sec");
      var pBtn = el(doc, "button", "cns-ml-btn cns-ml-btn-promote", tr("mission.lean.inspector_promote_gap"));
      pBtn.type = "button";
      pBtn.addEventListener("click", function () {
        var gapPayload = buildGapPayloadFromNode(node);
        if (typeof opts.onPromoteGap === "function") {
          opts.onPromoteGap(gapPayload);
        } else if (rootScope && typeof rootScope.showToast === "function") {
          rootScope.showToast(tr("mission.promote_gap_soon", { title: gapPayload.title }), "info");
        }
      });
      pSec.appendChild(pBtn);
      drawerEl.appendChild(pSec);
    }
  }

  /* -------------------------------------------------------------------------
   * 4. Lean Proof & Verification Tree Lens Renderer
   * ------------------------------------------------------------------------- */

  function renderLeanPayload(container, payload, ctx) {
    var doc = container.ownerDocument || (rootScope && rootScope.document);
    ensureStyles(doc);
    clearNode(container);

    var opts = ctx || {};
    var tr = makeTranslator(opts.t);
    var index = buildLeanIndex(payload);

    var root = el(doc, "section", "cns-ml-root");
    root.setAttribute("data-cns-lens", "lean-proof");
    if (opts.dir === "rtl" || opts.dir === "ltr") root.setAttribute("dir", opts.dir);

    if (!index.nodes.length && !index.depthBins.length) {
      var emptyPanel = el(doc, "div", "cns-ml-panel");
      emptyPanel.appendChild(el(doc, "div", "cns-ml-empty", tr("mission.lean.empty")));
      root.appendChild(emptyPanel);
      container.appendChild(root);
      return { root: root, index: index };
    }

    // Active UI state
    var uiState = {
      selectedDepth: null, // null = all depths
      selectedNodeId: null,
      hoveredNodeId: null,
      zoom: 1,
      panX: 0,
      panY: 0,
      dragging: false,
      movedDuringDrag: false,
      dragStartX: 0,
      dragStartY: 0,
      panStartX: 0,
      panStartY: 0,
      scrubberIdx: index.depthBins.length ? index.depthBins.length - 1 : 0,
      scrubbing: false
    };

    // --- Macro Import-Depth Scrubber Panel ---
    var scrubPanel = el(doc, "div", "cns-ml-panel");
    var scrubHead = el(doc, "div", "cns-ml-head");
    var scrubHeadLeft = el(doc, "div", "");
    scrubHeadLeft.appendChild(el(doc, "h3", "cns-ml-title", tr("mission.depth_title")));
    scrubHeadLeft.appendChild(el(doc, "p", "cns-ml-sub", tr("mission.lean.subtitle")));
    scrubHead.appendChild(scrubHeadLeft);

    var allBtn = el(doc, "button", "cns-ml-btn", tr("mission.lean.depth_all"));
    allBtn.type = "button";
    allBtn.setAttribute("aria-pressed", "true");
    scrubHead.appendChild(allBtn);
    scrubPanel.appendChild(scrubHead);

    var ends = el(doc, "div", "cns-ml-scrubber-ends");
    ends.appendChild(el(doc, "span", "", tr("mission.lean.leaves_label")));
    ends.appendChild(el(doc, "span", "", tr("mission.lean.main_label", { depth: index.maxDepth })));
    scrubPanel.appendChild(ends);

    var hist = el(doc, "div", "cns-ml-hist");
    hist.setAttribute("role", "listbox");
    hist.setAttribute("aria-label", tr("mission.lean.depth_aria"));

    var maxTotal = 1;
    for (var bi = 0; bi < index.depthBins.length; bi++) {
      if (index.depthBins[bi].total > maxTotal) maxTotal = index.depthBins[bi].total;
    }
    var sqrtMax = Math.sqrt(maxTotal);
    var colBtns = [];
    var depthReadout = el(doc, "div", "cns-ml-muted");

    // --- Meso/Micro Workspace (Canvas + List + Inspector Drawer) ---
    var workspace = el(doc, "div", "cns-ml-workspace");
    var treePanel = el(doc, "div", "cns-ml-panel");
    var toolbar = el(doc, "div", "cns-ml-canvas-toolbar");
    var tbLeft = el(doc, "div", "cns-ml-toolbar-group");
    tbLeft.appendChild(el(doc, "h3", "cns-ml-title", tr("mission.tree_title")));
    var sliceBadge = el(doc, "span", "cns-ml-badge", "");
    tbLeft.appendChild(sliceBadge);
    toolbar.appendChild(tbLeft);

    var tbRight = el(doc, "div", "cns-ml-toolbar-group");
    var zInBtn = el(doc, "button", "cns-ml-btn", "+");
    zInBtn.type = "button";
    zInBtn.setAttribute("aria-label", tr("mission.lean.zoom_in"));
    var zOutBtn = el(doc, "button", "cns-ml-btn", "\u2212");
    zOutBtn.type = "button";
    zOutBtn.setAttribute("aria-label", tr("mission.lean.zoom_out"));
    var zResetBtn = el(doc, "button", "cns-ml-btn", tr("mission.lean.zoom_reset"));
    zResetBtn.type = "button";
    tbRight.appendChild(zOutBtn);
    tbRight.appendChild(zResetBtn);
    tbRight.appendChild(zInBtn);
    toolbar.appendChild(tbRight);
    treePanel.appendChild(toolbar);

    var canvas = el(doc, "canvas", "cns-ml-canvas");
    canvas.setAttribute("aria-label", tr("mission.lean.tree_aria"));
    var ctx2d = null;
    try {
      ctx2d = typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
    } catch (_err) {
      ctx2d = null;
    }
    var cssW = 760;
    var cssH = 420;
    var activeLayout = null;

    if (ctx2d) {
      treePanel.appendChild(canvas);
      treePanel.appendChild(el(doc, "div", "cns-ml-muted", tr("mission.lean.tree_hint")));
    } else {
      treePanel.appendChild(el(doc, "div", "cns-ml-muted", tr("mission.lean.tree_canvas_fallback")));
    }

    var accList = el(doc, "div", "cns-ml-list");
    treePanel.appendChild(accList);

    var drawerEl = el(doc, "aside", "cns-ml-drawer");
    workspace.appendChild(treePanel);
    workspace.appendChild(drawerEl);

    function currentVisibleNodes() {
      if (uiState.selectedDepth === null) return index.nodes;
      var bin = index.binByDepth.get(uiState.selectedDepth);
      return bin ? bin.nodes : [];
    }

    function fitViewToLayout() {
      if (!activeLayout || !activeLayout.count) return;
      var b = activeLayout.bounds;
      var bw = Math.max(80, b.maxX - b.minX + 60);
      var bh = Math.max(80, b.maxY - b.minY + 60);
      var sx = cssW / bw;
      var sy = cssH / bh;
      uiState.zoom = Math.max(0.18, Math.min(2.0, Math.min(sx, sy)));
      uiState.panX = (cssW - (b.minX + b.maxX) * uiState.zoom) / 2;
      uiState.panY = (cssH - (b.minY + b.maxY) * uiState.zoom) / 2;
    }

    function repaintCanvas() {
      if (!ctx2d || !activeLayout) return;
      var dpr = Math.max(1, Math.min((rootScope && num(rootScope.devicePixelRatio, 1)) || 1, 3));
      var targetW = Math.round(cssW * dpr);
      var targetH = Math.round(cssH * dpr);
      if (canvas.width !== targetW) canvas.width = targetW;
      if (canvas.height !== targetH) canvas.height = targetH;
      if (typeof ctx2d.setTransform === "function") {
        ctx2d.setTransform(dpr, 0, 0, dpr, 0, 0);
      } else if (typeof ctx2d.scale === "function") {
        ctx2d.scale(dpr, dpr);
      }
      renderTreeToCanvas(
        ctx2d,
        activeLayout,
        index.edges,
        { width: cssW, height: cssH, zoom: uiState.zoom, panX: uiState.panX, panY: uiState.panY },
        uiState.selectedNodeId,
        uiState.hoveredNodeId
      );
    }

    function renderAccessibleList(visNodes) {
      clearNode(accList);
      var cap = Math.min(visNodes.length, DEFAULT_ACCESSIBLE_LIST_CAP);
      for (var i = 0; i < cap; i++) {
        (function (node) {
          var nid = sanitizeText(node.node_id || node.id || "");
          var btn = el(doc, "button", "cns-ml-node-btn" + (nid === uiState.selectedNodeId ? " is-selected" : ""));
          btn.type = "button";
          btn.setAttribute("data-node-id", nid);
          var top = el(doc, "div", "cns-ml-toolbar-group");
          var dot = el(doc, "span", "cns-ml-dot");
          dot.style.backgroundColor = STATE_COLORS[node.loaded === false ? "not_loaded" : normalizeState(node.state)];
          top.appendChild(dot);
          top.appendChild(el(doc, "strong", "cns-ml-ltr", node.title || nid));
          btn.appendChild(top);
          var meta = el(doc, "div", "cns-ml-toolbar-group");
          meta.appendChild(formatEpistemicBadge(doc, node.epistemic_mark || "claim", tr));
          var rc = num(node.attempts && node.attempts.active_races, 0);
          if (rc > 0) meta.appendChild(el(doc, "span", "cns-ml-badge cns-ml-badge-race", tr("mission.lean.inspector_race_badge", { count: rc })));
          btn.appendChild(meta);
          btn.addEventListener("click", function () { selectNodeById(nid); });
          accList.appendChild(btn);
        })(visNodes[i]);
      }
    }

    function updateDrawer() {
      var selNode = uiState.selectedNodeId ? (index.nodeById.get(uiState.selectedNodeId) || null) : null;
      renderInspectorDrawer(doc, drawerEl, selNode, index, opts, tr, {
        onClose: function () {
          uiState.selectedNodeId = null;
          updateDrawer();
          repaintCanvas();
        },
        onJumpNode: function (targetId) {
          if (index.nodeById.has(targetId)) {
            var tgt = index.nodeById.get(targetId);
            if (uiState.selectedDepth !== null && num(tgt.depth, 0) !== uiState.selectedDepth) {
              uiState.selectedDepth = null;
              rebuildSlice(true);
            }
            selectNodeById(targetId);
          }
        }
      });
    }

    function selectNodeById(nid) {
      uiState.selectedNodeId = nid;
      updateDrawer();
      repaintCanvas();
      var buttons = accList.querySelectorAll ? accList.querySelectorAll(".cns-ml-node-btn") : [];
      for (var i = 0; i < buttons.length; i++) {
        var bId = buttons[i].getAttribute ? buttons[i].getAttribute("data-node-id") : "";
        if (bId === nid) buttons[i].classList.add("is-selected");
        else buttons[i].classList.remove("is-selected");
      }
    }

    function rebuildSlice(fit) {
      var vis = currentVisibleNodes();
      activeLayout = computeTreeLayout(vis);
      if (fit) fitViewToLayout();
      allBtn.setAttribute("aria-pressed", uiState.selectedDepth === null ? "true" : "false");
      sliceBadge.textContent = uiState.selectedDepth === null
        ? tr("mission.lean.tree_showing_all", { shown: vis.length, total: index.nodes.length })
        : tr("mission.lean.tree_showing_slice", { shown: vis.length, total: index.nodes.length, depth: uiState.selectedDepth });
      repaintCanvas();
      renderAccessibleList(vis);
    }

    function setScrubberIdx(idx, filterToDepth, focusCol) {
      if (!index.depthBins.length) return;
      var clamped = Math.max(0, Math.min(index.depthBins.length - 1, idx));
      uiState.scrubberIdx = clamped;
      var curBin = index.depthBins[clamped];
      for (var c = 0; c < colBtns.length; c++) {
        var active = c === clamped;
        colBtns[c].classList.toggle("is-active", active);
        colBtns[c].setAttribute("aria-selected", active ? "true" : "false");
        colBtns[c].setAttribute("tabindex", active ? "0" : "-1");
      }
      depthReadout.textContent = tr("mission.lean.depth_range", { depth: curBin.depth, count: curBin.total });
      if (focusCol && colBtns[clamped] && typeof colBtns[clamped].focus === "function") {
        colBtns[clamped].focus();
      }
      if (filterToDepth) {
        uiState.selectedDepth = curBin.depth;
        rebuildSlice(true);
      }
    }

    // Build square-root stacked histogram bars
    for (var j = 0; j < index.depthBins.length; j++) {
      (function (bIdx) {
        var bin = index.depthBins[bIdx];
        var colBtn = el(doc, "button", "cns-ml-hist-col");
        colBtn.type = "button";
        colBtn.setAttribute("role", "option");
        colBtn.setAttribute("data-depth", String(bin.depth));
        var stack = el(doc, "div", "cns-ml-hist-stack");
        var scaledPx = bin.total > 0 ? Math.max(6, Math.round((Math.sqrt(bin.total) / sqrtMax) * 96)) : 0;
        for (var m = 0; m < STATE_ORDER.length; m++) {
          var sk = STATE_ORDER[m];
          var cnt = bin[sk];
          if (cnt > 0 && bin.total > 0) {
            var seg = el(doc, "span", "cns-ml-hist-seg");
            seg.style.height = Math.max(2, Math.round((cnt / bin.total) * scaledPx)) + "px";
            seg.style.backgroundColor = STATE_COLORS[sk];
            seg.setAttribute("title", stateLabel(sk, tr) + ": " + cnt);
            stack.appendChild(seg);
          }
        }
        colBtn.appendChild(stack);
        colBtn.appendChild(el(doc, "span", "cns-ml-hist-lbl", String(bin.depth)));
        colBtn.setAttribute("aria-label", tr("mission.lean.depth_range", { depth: bin.depth, count: bin.total }));
        colBtn.addEventListener("click", function () { setScrubberIdx(bIdx, true, false); });
        colBtn.addEventListener("keydown", function (ev) {
          var key = ev.key;
          var isRtl = opts.dir === "rtl";
          if (key === "ArrowLeft" || key === "ArrowRight" || key === "Home" || key === "End") {
            if (typeof ev.preventDefault === "function") ev.preventDefault();
            var next = uiState.scrubberIdx;
            if (key === "Home") next = 0;
            else if (key === "End") next = index.depthBins.length - 1;
            else if (key === "ArrowLeft") next = uiState.scrubberIdx + (isRtl ? 1 : -1);
            else if (key === "ArrowRight") next = uiState.scrubberIdx + (isRtl ? -1 : 1);
            setScrubberIdx(next, true, true);
          }
        });
        colBtns.push(colBtn);
        hist.appendChild(colBtn);
      })(j);
    }

    // Pointer scrub across histogram
    function scrubAtPointer(ev) {
      if (!index.depthBins.length || typeof hist.getBoundingClientRect !== "function") return;
      var rect = hist.getBoundingClientRect();
      var w = rect.width || 1;
      var rel = Math.max(0, Math.min(1, (ev.clientX - rect.left) / w));
      if (opts.dir === "rtl") rel = 1 - rel;
      var idx = Math.min(index.depthBins.length - 1, Math.floor(rel * index.depthBins.length));
      setScrubberIdx(idx, true, false);
    }
    hist.addEventListener("pointerdown", function (ev) {
      uiState.scrubbing = true;
      scrubAtPointer(ev);
    });
    hist.addEventListener("pointermove", function (ev) {
      if (uiState.scrubbing) scrubAtPointer(ev);
    });
    hist.addEventListener("pointerup", function () { uiState.scrubbing = false; });
    hist.addEventListener("pointerleave", function () { uiState.scrubbing = false; });

    allBtn.addEventListener("click", function () {
      uiState.selectedDepth = null;
      rebuildSlice(true);
    });

    // Canvas zoom / pan / spatial-hash hit-testing
    function pointerToWorld(ev) {
      var rect = typeof canvas.getBoundingClientRect === "function"
        ? canvas.getBoundingClientRect()
        : { left: 0, top: 0, width: cssW, height: cssH };
      var sx = (ev.clientX - rect.left) * (cssW / (rect.width || cssW));
      var sy = (ev.clientY - rect.top) * (cssH / (rect.height || cssH));
      return {
        sx: sx,
        sy: sy,
        wx: (sx - uiState.panX) / uiState.zoom,
        wy: (sy - uiState.panY) / uiState.zoom
      };
    }

    function zoomBy(factor) {
      var nextZoom = Math.max(0.12, Math.min(4.0, uiState.zoom * factor));
      var cx = cssW / 2;
      var cy = cssH / 2;
      var wx = (cx - uiState.panX) / uiState.zoom;
      var wy = (cy - uiState.panY) / uiState.zoom;
      uiState.zoom = nextZoom;
      uiState.panX = cx - wx * nextZoom;
      uiState.panY = cy - wy * nextZoom;
      repaintCanvas();
    }

    zInBtn.addEventListener("click", function () { zoomBy(1.25); });
    zOutBtn.addEventListener("click", function () { zoomBy(0.8); });
    zResetBtn.addEventListener("click", function () { fitViewToLayout(); repaintCanvas(); });

    canvas.addEventListener("wheel", function (ev) {
      if (typeof ev.preventDefault === "function") ev.preventDefault();
      zoomBy(ev.deltaY < 0 ? 1.15 : 0.87);
    });
    canvas.addEventListener("pointerdown", function (ev) {
      uiState.dragging = true;
      uiState.movedDuringDrag = false;
      uiState.dragStartX = ev.clientX;
      uiState.dragStartY = ev.clientY;
      uiState.panStartX = uiState.panX;
      uiState.panStartY = uiState.panY;
    });
    canvas.addEventListener("pointermove", function (ev) {
      if (uiState.dragging) {
        var dx = ev.clientX - uiState.dragStartX;
        var dy = ev.clientY - uiState.dragStartY;
        if (Math.abs(dx) + Math.abs(dy) > 4) uiState.movedDuringDrag = true;
        uiState.panX = uiState.panStartX + dx;
        uiState.panY = uiState.panStartY + dy;
        repaintCanvas();
        return;
      }
      if (!activeLayout) return;
      var pt = pointerToWorld(ev);
      var hit = hitTestSpatialHash(activeLayout, pt.wx, pt.wy, 12 / uiState.zoom);
      var nextHover = hit >= 0 ? sanitizeText(activeLayout.nodes[hit].node_id || activeLayout.nodes[hit].id || "") : null;
      if (nextHover !== uiState.hoveredNodeId) {
        uiState.hoveredNodeId = nextHover;
        repaintCanvas();
      }
    });
    canvas.addEventListener("pointerup", function () { uiState.dragging = false; });
    canvas.addEventListener("click", function (ev) {
      if (uiState.movedDuringDrag || !activeLayout) return;
      var pt = pointerToWorld(ev);
      var hit = hitTestSpatialHash(activeLayout, pt.wx, pt.wy, 14 / uiState.zoom);
      if (hit >= 0) {
        var node = activeLayout.nodes[hit];
        selectNodeById(sanitizeText(node.node_id || node.id || ""));
      }
    });

    // Assemble legend & panel
    var legend = el(doc, "div", "cns-ml-legend");
    for (var l = 0; l < STATE_ORDER.length; l++) {
      var lk = STATE_ORDER[l];
      var li = el(doc, "span", "cns-ml-legend-item");
      var ldot = el(doc, "span", "cns-ml-dot");
      ldot.style.backgroundColor = STATE_COLORS[lk];
      li.appendChild(ldot);
      li.appendChild(el(doc, "span", "", stateLabel(lk, tr)));
      legend.appendChild(li);
    }

    scrubPanel.appendChild(hist);
    scrubPanel.appendChild(depthReadout);
    scrubPanel.appendChild(legend);
    scrubPanel.appendChild(el(doc, "div", "cns-ml-muted", tr("mission.lean.depth_hint")));

    root.appendChild(scrubPanel);
    root.appendChild(workspace);
    container.appendChild(root);

    setScrubberIdx(uiState.scrubberIdx, false, false);
    rebuildSlice(true);
    updateDrawer();

    return {
      root: root,
      index: index,
      getState: function () { return Object.assign({}, uiState); },
      selectDepth: function (d) {
        var foundIdx = -1;
        for (var i = 0; i < index.depthBins.length; i++) {
          if (index.depthBins[i].depth === d) { foundIdx = i; break; }
        }
        if (foundIdx >= 0) setScrubberIdx(foundIdx, true, false);
      },
      selectNode: selectNodeById
    };
  }

  var _lensPayloadCache = {};

  function renderLeanLens(container, ctx) {
    if (!container) return null;
    var doc = container.ownerDocument || (rootScope && rootScope.document);
    if (!doc) return null;
    ensureStyles(doc);
    var opts = ctx || {};
    var tr = makeTranslator(opts.t);

    if (opts.lensData && typeof opts.lensData === "object") {
      return renderLeanPayload(container, opts.lensData, opts);
    }
    if (opts.nodes && Array.isArray(opts.nodes)) {
      return renderLeanPayload(container, opts, opts);
    }
    if (_lensPayloadCache["lean-proof"] && !opts.forceReload) {
      return renderLeanPayload(container, _lensPayloadCache["lean-proof"], opts);
    }

    var loader = typeof opts.fetchLens === "function" ? opts.fetchLens : null;
    var lensApi = opts.lensApi || "/api/lens";
    if (!loader && typeof fetch !== "function") {
      return renderLeanPayload(container, { nodes: [], edges: [] }, opts);
    }

    clearNode(container);
    var loadEl = el(doc, "div", "cns-ml-panel");
    loadEl.appendChild(el(doc, "div", "cns-ml-muted", tr("mission.lean.loading")));
    container.appendChild(loadEl);

    var req = loader
      ? Promise.resolve(loader("lean-proof"))
      : fetch(lensApi + "/lean-proof?limit=" + DEFAULT_LENS_FETCH_LIMIT, { credentials: "same-origin" })
          .then(function (res) {
            if (!res.ok) throw new Error("HTTP " + res.status);
            return res.json();
          });

    req.then(function (payload) {
      _lensPayloadCache["lean-proof"] = payload;
      renderLeanPayload(container, payload, opts);
    }).catch(function (err) {
      clearNode(container);
      var errEl = el(doc, "div", "cns-ml-panel");
      errEl.appendChild(el(doc, "div", "cns-ml-badge cns-ml-badge-dead", tr("mission.load_error", { err: err && err.message ? String(err.message) : "error" })));
      container.appendChild(errEl);
    });
    return null;
  }

  var api = {
    VERSION: VERSION,
    STATE_ORDER: STATE_ORDER,
    NEW_I18N_KEYS: NEW_I18N_KEYS,
    DEFAULT_I18N: DEFAULT_I18N,
    safeUrl: safeUrl,
    ensureStyles: ensureStyles,
    buildLeanIndex: buildLeanIndex,
    computeTreeLayout: computeTreeLayout,
    hitTestSpatialHash: hitTestSpatialHash,
    renderTreeToCanvas: renderTreeToCanvas,
    renderFrontierStrip: renderFrontierStrip,
    renderLeanPayload: renderLeanPayload,
    renderLeanLens: renderLeanLens,
    clearCache: function () { _lensPayloadCache = {}; }
  };

  if (rootScope) {
    rootScope.CnsMissionLeanLens = api;
    var registry = rootScope.CnsMissionLenses;
    if (registry && typeof registry.register === "function") {
      registry.register({
        id: "frontier",
        label: DEFAULT_I18N["mission.frontier.tab_label"],
        labelKey: "mission.frontier.tab_label",
        order: 10,
        render: renderFrontierStrip
      });
      registry.register({
        id: "lean-proof",
        label: DEFAULT_I18N["mission.lean.tab_label"],
        labelKey: "mission.lean.tab_label",
        order: 20,
        render: renderLeanLens
      });
    }
  }

  if (typeof module === "object" && module && module.exports) {
    module.exports = api;
  }
})(typeof window !== "undefined" ? window : (typeof globalThis !== "undefined" ? globalThis : this));
