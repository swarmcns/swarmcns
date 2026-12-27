/* SwarmCNS Declarative Mission Lens Widget (cns-lens-widget.js)
 * Zero-dependency, zero-DOM-sink shared renderer for SwarmCNS Core & Hub.
 *
 * Security invariants:
 *   - Uses DOM creation APIs only (no HTML string injection sinks).
 *   - Zero external CDN/network URLs (only SVG namespace URI).
 *   - Strict safeUrl() allowlist for click-through links (relative, http://, https://).
 *   - All text inserted via textContent / createTextNode.
 *
 * Mirrors verbatim into swarmcns-hub/public/cns-lens-widget.js.
 */
(function (rootScope) {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var VERSION = "1.0.0";

  var PRIMITIVE_TYPES = Object.freeze([
    "kpi_strip",
    "frontier_sparkline",
    "depth_histogram",
    "solution_tree",
    "trajectory_plot",
    "epistemic_feed",
    "gap_ledger",
    "key_value_table"
  ]);

  var EPISTEMIC_STAMPS = Object.freeze({
    kernel: { glyph: "\u26D3", label: "kernel", tone: "solved" },
    roundtrip: { glyph: "\u2713", label: "roundtrip", tone: "roundtrip" },
    agreement: { glyph: "\u2248", label: "agreement", tone: "agreement" },
    claim: { glyph: "claim", label: "claim", tone: "claim" }
  });

  var STATE_ORDER = Object.freeze([
    "solved",
    "testing",
    "ready",
    "stuck",
    "backtracked",
    "blocked"
  ]);

  var STATE_COLORS = Object.freeze({
    solved: "#16a34a",
    testing: "#2563eb",
    ready: "#0ea5e9",
    stuck: "#d97706",
    backtracked: "#dc2626",
    blocked: "#64748b",
    keep: "#16a34a",
    beam_keep: "#0284c7",
    discard: "#94a3b8"
  });

  var DEFAULT_LABELS = Object.freeze({
    kpi_solved: "Solved",
    kpi_testing: "Testing / Racing",
    kpi_stuck: "Stuck (Gap Ledger)",
    kpi_backtracked: "Backtracked",
    kpi_attempt_honesty: "Attempt Honesty",
    sparkline_empty: "No frontier history yet",
    sparkline_best: "Last new best",
    depth_title: "Import-Depth Scrubber",
    depth_empty: "No depth data available",
    depth_label: "Depth",
    depth_hint: "Use Left/Right arrows or click a bar to inspect a depth layer.",
    tree_title: "Proof-Search & Dependency Tree",
    tree_empty: "No nodes to display",
    tree_fallback_note: "Interactive node list (Canvas unavailable)",
    trajectory_title: "Optimization Trajectory",
    trajectory_empty: "No trajectory points yet",
    trajectory_par: "Baseline / Par",
    feed_title: "Epistemic Reasoning Feed",
    feed_empty: "No reasoning entries match the active filter",
    feed_filter_all: "All",
    feed_sort_newest: "Newest",
    feed_sort_cited: "Most Cited",
    feed_cites: "Cites",
    gaps_title: "Gap Ledger",
    gaps_empty: "No escalated gaps — all active branches are progressing.",
    gaps_promote: "Promote Gap to Card",
    gaps_attempts: "attempts",
    gaps_models: "models",
    table_empty: "No rows",
    table_key: "Key",
    table_value: "Value",
    unknown_primitive: "Unsupported declarative lens primitive",
    no_blocks: "No lens content available yet.",
    state_solved: "Solved",
    state_testing: "Testing",
    state_ready: "Ready",
    state_stuck: "Stuck",
    state_backtracked: "Backtracked",
    state_blocked: "Blocked",
    race_prefix: "race",
    open_link: "Open"
  });

  var STYLE_TEXT = [
    ".cns-lens-root{display:flex;flex-direction:column;gap:14px;color:var(--text-primary,#142033);font-family:inherit;font-size:13px;line-height:1.45;}",
    ".cns-lens-root[dir='rtl']{direction:rtl;}",
    ".cns-lens-header{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:8px;}",
    ".cns-lens-title{margin:0;font-size:16px;font-weight:650;}",
    ".cns-lens-subtitle{margin:0;font-size:12px;color:var(--text-secondary,#52627a);}",
    ".cns-lens-block{background:var(--bg-panel,#ffffff);border:1px solid var(--border,#d8e0eb);border-radius:10px;padding:12px 14px;}",
    ".cns-lens-block-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;}",
    ".cns-lens-block-title{margin:0;font-size:13px;font-weight:650;}",
    ".cns-lens-empty{color:var(--text-secondary,#52627a);font-size:12px;padding:10px 2px;}",
    ".cns-lens-kpi-strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;}",
    ".cns-lens-kpi{background:var(--bg-subtle,#f6f8fb);border:1px solid var(--border,#d8e0eb);border-radius:8px;padding:10px 12px;display:flex;flex-direction:column;gap:3px;min-width:0;}",
    ".cns-lens-kpi-label{font-size:11px;color:var(--text-secondary,#52627a);font-weight:600;text-transform:uppercase;letter-spacing:0.03em;}",
    ".cns-lens-kpi-val{font-size:20px;font-weight:700;font-variant-numeric:tabular-nums;}",
    ".cns-lens-kpi-sub{font-size:11px;color:var(--text-secondary,#52627a);}",
    ".cns-lens-kpi-solved .cns-lens-kpi-val{color:#15803d;}",
    ".cns-lens-kpi-testing .cns-lens-kpi-val{color:#1d4ed8;}",
    ".cns-lens-kpi-stuck .cns-lens-kpi-val{color:#b45309;}",
    ".cns-lens-kpi-backtracked .cns-lens-kpi-val{color:#b91c1c;}",
    ".cns-lens-spark-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px;}",
    ".cns-lens-spark-card{background:var(--bg-subtle,#f6f8fb);border:1px solid var(--border,#d8e0eb);border-radius:8px;padding:10px 12px;display:flex;flex-direction:column;gap:6px;}",
    ".cns-lens-spark-top{display:flex;align-items:baseline;justify-content:space-between;gap:8px;}",
    ".cns-lens-spark-val{font-size:15px;font-weight:700;font-variant-numeric:tabular-nums;}",
    ".cns-lens-spark-svg{width:100%;height:42px;display:block;overflow:visible;}",
    ".cns-lens-spark-meta{font-size:11px;color:var(--text-secondary,#52627a);display:flex;flex-wrap:wrap;gap:6px;align-items:center;}",
    ".cns-lens-hist-wrap{display:flex;align-items:flex-end;gap:4px;min-height:140px;padding:8px 4px 2px;overflow-x:auto;}",
    ".cns-lens-hist-col{display:flex;flex-direction:column;align-items:center;gap:4px;min-width:22px;flex:1 0 22px;background:transparent;border:1px solid transparent;border-radius:6px;padding:3px 2px;cursor:pointer;color:inherit;}",
    ".cns-lens-hist-col:focus-visible,.cns-lens-hist-col.is-active{border-color:var(--accent,#e2553f);background:var(--bg-subtle,#f6f8fb);outline:none;}",
    ".cns-lens-hist-stack{display:flex;flex-direction:column-reverse;width:100%;min-height:96px;justify-content:flex-start;border-radius:3px;overflow:hidden;background:var(--bg-muted,#edf1f7);}",
    ".cns-lens-hist-seg{width:100%;display:block;}",
    ".cns-lens-hist-lbl{font-size:10px;color:var(--text-secondary,#52627a);font-variant-numeric:tabular-nums;}",
    ".cns-lens-hist-readout{margin-top:8px;font-size:12px;color:var(--text-secondary,#52627a);display:flex;flex-wrap:wrap;gap:10px;align-items:center;}",
    ".cns-lens-legend{display:flex;flex-wrap:wrap;gap:10px;font-size:11px;color:var(--text-secondary,#52627a);margin-top:6px;}",
    ".cns-lens-legend-item{display:inline-flex;align-items:center;gap:4px;}",
    ".cns-lens-dot{width:8px;height:8px;border-radius:50%;display:inline-block;flex-shrink:0;}",
    ".cns-lens-tree-canvas{width:100%;height:320px;display:block;border:1px solid var(--border,#d8e0eb);border-radius:8px;background:var(--bg-subtle,#f6f8fb);cursor:pointer;}",
    ".cns-lens-tree-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:8px;margin-top:8px;}",
    ".cns-lens-node-btn{display:flex;flex-direction:column;align-items:flex-start;gap:3px;text-align:start;background:var(--bg-subtle,#f6f8fb);border:1px solid var(--border,#d8e0eb);border-radius:7px;padding:8px 10px;color:inherit;cursor:pointer;font-size:12px;}",
    ".cns-lens-node-btn:hover,.cns-lens-node-btn:focus-visible{border-color:var(--accent,#e2553f);outline:none;}",
    ".cns-lens-traj-svg{width:100%;height:220px;display:block;background:var(--bg-subtle,#f6f8fb);border:1px solid var(--border,#d8e0eb);border-radius:8px;}",
    ".cns-lens-feed-controls{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:10px;}",
    ".cns-lens-chip{border:1px solid var(--border,#d8e0eb);background:var(--bg-subtle,#f6f8fb);color:inherit;border-radius:999px;padding:3px 10px;font-size:11px;font-weight:600;cursor:pointer;}",
    ".cns-lens-chip[aria-pressed='true']{background:var(--accent,#e2553f);border-color:var(--accent,#e2553f);color:#fff;}",
    ".cns-lens-feed-list{display:flex;flex-direction:column;gap:8px;}",
    ".cns-lens-feed-card{background:var(--bg-subtle,#f6f8fb);border:1px solid var(--border,#d8e0eb);border-radius:8px;padding:10px 12px;display:flex;flex-direction:column;gap:5px;}",
    ".cns-lens-feed-meta{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:11px;color:var(--text-secondary,#52627a);}",
    ".cns-lens-badge{display:inline-flex;align-items:center;gap:4px;border-radius:999px;padding:1px 8px;font-size:11px;font-weight:600;background:var(--bg-muted,#e6ecf5);color:inherit;}",
    ".cns-lens-badge-kernel{background:#dcfce7;color:#14532d;}",
    ".cns-lens-badge-roundtrip{background:#dbeafe;color:#1e3a8a;}",
    ".cns-lens-badge-agreement{background:#ede9fe;color:#4c1d95;}",
    ".cns-lens-badge-claim{background:#f1f5f9;color:#334155;}",
    ".cns-lens-badge-supports{background:#dcfce7;color:#14532d;}",
    ".cns-lens-badge-disputes{background:#fee2e2;color:#7f1d1d;}",
    ".cns-lens-gap-list{display:flex;flex-direction:column;gap:8px;}",
    ".cns-lens-gap-card{background:var(--bg-subtle,#f6f8fb);border:1px solid #f59e0b66;border-inline-start:3px solid #d97706;border-radius:8px;padding:10px 12px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;}",
    ".cns-lens-gap-main{display:flex;flex-direction:column;gap:3px;min-width:180px;flex:1;}",
    ".cns-lens-table-wrap{overflow-x:auto;}",
    ".cns-lens-table{width:100%;border-collapse:collapse;font-size:12px;}",
    ".cns-lens-table th,.cns-lens-table td{padding:7px 9px;border-bottom:1px solid var(--border,#d8e0eb);text-align:start;vertical-align:top;}",
    ".cns-lens-table th{font-size:11px;text-transform:uppercase;letter-spacing:0.03em;color:var(--text-secondary,#52627a);font-weight:650;}",
    ".cns-lens-mono{font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;direction:ltr;unicode-bidi:isolate;font-size:11.5px;}",
    ".cns-lens-link{color:var(--accent,#e2553f);text-decoration:none;font-weight:600;}",
    ".cns-lens-link:hover{text-decoration:underline;}",
    ".cns-lens-btn{border:1px solid var(--border,#d8e0eb);background:var(--bg-panel,#fff);color:inherit;border-radius:6px;padding:4px 10px;font-size:11.5px;font-weight:600;cursor:pointer;}",
    ".cns-lens-btn:hover{border-color:var(--accent,#e2553f);}",
    "@media (prefers-color-scheme:dark){",
    ".cns-lens-badge-kernel{background:#14532d66;color:#bbf7d0;}",
    ".cns-lens-badge-roundtrip{background:#1e3a8a66;color:#bfdbfe;}",
    ".cns-lens-badge-agreement{background:#4c1d9566;color:#ddd6fe;}",
    ".cns-lens-badge-claim{background:#33415588;color:#e2e8f0;}",
    ".cns-lens-badge-supports{background:#14532d66;color:#bbf7d0;}",
    ".cns-lens-badge-disputes{background:#7f1d1d66;color:#fecaca;}",
    "}"
  ].join("\n");

  function sanitizeText(value) {
    if (value === null || value === undefined) return "";
    return String(value);
  }

  function safeUrl(raw) {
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

  function formatEpistemicStamp(mark) {
    var key = sanitizeText(mark || "claim").trim().toLowerCase();
    return EPISTEMIC_STAMPS[key] || EPISTEMIC_STAMPS.claim;
  }

  function lbl(opts, key) {
    if (opts && opts.labels && Object.prototype.hasOwnProperty.call(opts.labels, key)) {
      return sanitizeText(opts.labels[key]);
    }
    return Object.prototype.hasOwnProperty.call(DEFAULT_LABELS, key) ? DEFAULT_LABELS[key] : key;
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
    if (doc.querySelector && doc.querySelector("style[data-cns-lens-styles]")) return;
    var styleNode = doc.createElement("style");
    styleNode.setAttribute("data-cns-lens-styles", VERSION);
    styleNode.textContent = STYLE_TEXT;
    doc.head.appendChild(styleNode);
  }

  function makeLink(doc, href, text, className) {
    var safe = safeUrl(href);
    if (!safe) return null;
    var a = el(doc, "a", className || "cns-lens-link", text);
    a.setAttribute("href", safe);
    if (/^https?:\/\//i.test(safe)) {
      a.setAttribute("target", "_blank");
      a.setAttribute("rel", "noopener noreferrer");
    }
    return a;
  }

  function makeEpistemicBadge(doc, mark) {
    var st = formatEpistemicStamp(mark);
    var span = el(doc, "span", "cns-lens-badge cns-lens-badge-" + st.label);
    span.setAttribute("title", st.label);
    span.textContent = st.label === "claim" ? "claim" : st.glyph + " " + st.label;
    return span;
  }

  function num(val, fallback) {
    var n = Number(val);
    return Number.isFinite(n) ? n : (fallback === undefined ? 0 : fallback);
  }

  function renderBlockShell(doc, block, defaultTitle) {
    var wrap = el(doc, "section", "cns-lens-block");
    wrap.setAttribute("data-lens-primitive", sanitizeText(block.type || ""));
    var titleText = sanitizeText(block.title || defaultTitle || "");
    if (titleText || block.subtitle) {
      var head = el(doc, "div", "cns-lens-block-head");
      if (titleText) head.appendChild(el(doc, "h3", "cns-lens-block-title", titleText));
      if (block.subtitle) head.appendChild(el(doc, "span", "cns-lens-subtitle", block.subtitle));
      wrap.appendChild(head);
    }
    return wrap;
  }

  function renderKpiStrip(doc, block, opts) {
    var wrap = renderBlockShell(doc, block, "");
    var items = Array.isArray(block.items) ? block.items : [];
    var grid = el(doc, "div", "cns-lens-kpi-strip");
    for (var i = 0; i < items.length; i++) {
      var item = items[i] || {};
      var tone = sanitizeText(item.tone || "neutral").replace(/[^a-z0-9_-]/gi, "");
      var card = el(doc, "div", "cns-lens-kpi cns-lens-kpi-" + tone);
      card.appendChild(el(doc, "div", "cns-lens-kpi-label", item.label || ""));
      card.appendChild(el(doc, "div", "cns-lens-kpi-val", item.value === undefined ? "0" : item.value));
      if (item.sub) {
        var subRow = el(doc, "div", "cns-lens-kpi-sub", item.sub);
        card.appendChild(subRow);
      }
      var lnk = makeLink(doc, item.href, item.link_label || lbl(opts, "open_link"));
      if (lnk) card.appendChild(lnk);
      grid.appendChild(card);
    }
    if (!items.length) {
      wrap.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "no_blocks")));
    } else {
      wrap.appendChild(grid);
    }
    return wrap;
  }

  function buildSparklineSvg(doc, values, opts) {
    var width = 220;
    var height = 40;
    var pad = 4;
    var svg = svgEl(doc, "svg", {
      viewBox: "0 0 " + width + " " + height,
      preserveAspectRatio: "none",
      "class": "cns-lens-spark-svg",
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
    var color = (opts && opts.color) || "#e2553f";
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

  function renderFrontierSparkline(doc, block, opts) {
    var wrap = renderBlockShell(doc, block, "");
    var tracks = Array.isArray(block.tracks) ? block.tracks : (Array.isArray(block.points) ? [block] : []);
    if (!tracks.length) {
      wrap.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "sparkline_empty")));
      return wrap;
    }
    var grid = el(doc, "div", "cns-lens-spark-grid");
    for (var i = 0; i < tracks.length; i++) {
      var tr = tracks[i] || {};
      var card = el(doc, "div", "cns-lens-spark-card");
      var top = el(doc, "div", "cns-lens-spark-top");
      top.appendChild(el(doc, "strong", "", tr.label || tr.title || tr.track || "Track"));
      top.appendChild(el(doc, "span", "cns-lens-spark-val", tr.headline !== undefined ? tr.headline : (tr.value !== undefined ? tr.value : "")));
      card.appendChild(top);
      var rawPts = Array.isArray(tr.points) ? tr.points : (Array.isArray(tr.series) ? tr.series : []);
      var vals = [];
      for (var j = 0; j < rawPts.length; j++) {
        var pt = rawPts[j];
        if (typeof pt === "number") vals.push(pt);
        else if (pt && typeof pt === "object") vals.push(num(pt.value !== undefined ? pt.value : (pt.solved !== undefined ? pt.solved : pt.y), 0));
      }
      if (vals.length) {
        card.appendChild(buildSparklineSvg(doc, vals, { title: tr.label || tr.title || "Sparkline", color: tr.color }));
      } else {
        card.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "sparkline_empty")));
      }
      var meta = el(doc, "div", "cns-lens-spark-meta");
      if (tr.attribution) {
        meta.appendChild(el(doc, "span", "", lbl(opts, "sparkline_best") + ": " + sanitizeText(tr.attribution)));
      }
      if (tr.epistemic_mark) meta.appendChild(makeEpistemicBadge(doc, tr.epistemic_mark));
      var lnk = makeLink(doc, tr.href, tr.link_label || lbl(opts, "open_link"));
      if (lnk) meta.appendChild(lnk);
      if (meta.childNodes.length) card.appendChild(meta);
      grid.appendChild(card);
    }
    wrap.appendChild(grid);
    return wrap;
  }

  function renderDepthHistogram(doc, block, opts) {
    var wrap = renderBlockShell(doc, block, lbl(opts, "depth_title"));
    var bins = Array.isArray(block.bins) ? block.bins : [];
    if (!bins.length) {
      wrap.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "depth_empty")));
      return wrap;
    }
    var maxTotal = 1;
    for (var i = 0; i < bins.length; i++) {
      var b = bins[i] || {};
      var tot = 0;
      for (var s = 0; s < STATE_ORDER.length; s++) tot += Math.max(0, num(b[STATE_ORDER[s]], 0));
      if (tot > maxTotal) maxTotal = tot;
    }
    var sqrtMax = Math.sqrt(maxTotal);
    var activeIdx = bins.length - 1;
    var histWrap = el(doc, "div", "cns-lens-hist-wrap");
    histWrap.setAttribute("role", "listbox");
    histWrap.setAttribute("aria-label", sanitizeText(block.title || lbl(opts, "depth_title")));
    var readout = el(doc, "div", "cns-lens-hist-readout");
    var cols = [];

    function updateActive(idx, notify) {
      if (idx < 0) idx = 0;
      if (idx >= bins.length) idx = bins.length - 1;
      activeIdx = idx;
      for (var c = 0; c < cols.length; c++) {
        var isSel = c === activeIdx;
        cols[c].classList.toggle("is-active", isSel);
        cols[c].setAttribute("aria-selected", isSel ? "true" : "false");
        cols[c].setAttribute("tabindex", isSel ? "0" : "-1");
      }
      var cur = bins[activeIdx] || {};
      clearNode(readout);
      readout.appendChild(el(doc, "strong", "", lbl(opts, "depth_label") + " " + sanitizeText(cur.depth !== undefined ? cur.depth : activeIdx)));
      for (var stIdx = 0; stIdx < STATE_ORDER.length; stIdx++) {
        var sk = STATE_ORDER[stIdx];
        var sv = Math.max(0, num(cur[sk], 0));
        if (sv > 0) {
          var badge = el(doc, "span", "cns-lens-legend-item");
          var dot = el(doc, "span", "cns-lens-dot");
          dot.style.backgroundColor = STATE_COLORS[sk];
          badge.appendChild(dot);
          badge.appendChild(el(doc, "span", "", lbl(opts, "state_" + sk) + ": " + sv));
          readout.appendChild(badge);
        }
      }
      if (notify && opts && typeof opts.onDepthSelect === "function") {
        opts.onDepthSelect(cur, activeIdx);
      }
    }

    for (var j = 0; j < bins.length; j++) {
      (function (idx) {
        var bin = bins[idx] || {};
        var colBtn = el(doc, "button", "cns-lens-hist-col");
        colBtn.type = "button";
        colBtn.setAttribute("role", "option");
        var stack = el(doc, "div", "cns-lens-hist-stack");
        var totalBin = 0;
        for (var k = 0; k < STATE_ORDER.length; k++) totalBin += Math.max(0, num(bin[STATE_ORDER[k]], 0));
        var scaledPx = totalBin > 0 ? Math.max(6, Math.round((Math.sqrt(totalBin) / sqrtMax) * 96)) : 0;
        for (var m = 0; m < STATE_ORDER.length; m++) {
          var stateKey = STATE_ORDER[m];
          var cnt = Math.max(0, num(bin[stateKey], 0));
          if (cnt > 0 && totalBin > 0) {
            var seg = el(doc, "span", "cns-lens-hist-seg");
            var segH = Math.max(2, Math.round((cnt / totalBin) * scaledPx));
            seg.style.height = segH + "px";
            seg.style.backgroundColor = STATE_COLORS[stateKey];
            seg.setAttribute("title", lbl(opts, "state_" + stateKey) + ": " + cnt);
            stack.appendChild(seg);
          }
        }
        colBtn.appendChild(stack);
        colBtn.appendChild(el(doc, "span", "cns-lens-hist-lbl", bin.depth !== undefined ? bin.depth : idx));
        colBtn.setAttribute("aria-label", lbl(opts, "depth_label") + " " + sanitizeText(bin.depth !== undefined ? bin.depth : idx) + " (" + totalBin + ")");
        colBtn.addEventListener("click", function () { updateActive(idx, true); });
        colBtn.addEventListener("keydown", function (ev) {
          var key = ev.key;
          if (key === "ArrowLeft" || key === "ArrowRight" || key === "Home" || key === "End") {
            ev.preventDefault();
            var next = activeIdx;
            if (key === "ArrowLeft") next = Math.max(0, activeIdx - 1);
            else if (key === "ArrowRight") next = Math.min(bins.length - 1, activeIdx + 1);
            else if (key === "Home") next = 0;
            else if (key === "End") next = bins.length - 1;
            updateActive(next, true);
            if (cols[next] && typeof cols[next].focus === "function") cols[next].focus();
          }
        });
        cols.push(colBtn);
        histWrap.appendChild(colBtn);
      })(j);
    }
    wrap.appendChild(histWrap);
    wrap.appendChild(readout);
    var legend = el(doc, "div", "cns-lens-legend");
    for (var l = 0; l < STATE_ORDER.length; l++) {
      var lk = STATE_ORDER[l];
      var li = el(doc, "span", "cns-lens-legend-item");
      var ldot = el(doc, "span", "cns-lens-dot");
      ldot.style.backgroundColor = STATE_COLORS[lk];
      li.appendChild(ldot);
      li.appendChild(el(doc, "span", "", lbl(opts, "state_" + lk)));
      legend.appendChild(li);
    }
    wrap.appendChild(legend);
    wrap.appendChild(el(doc, "div", "cns-lens-subtitle", lbl(opts, "depth_hint")));
    updateActive(activeIdx, false);
    return wrap;
  }

  function layoutTreeNodes(nodes, width, height) {
    var byDepth = {};
    var maxDepth = 0;
    for (var i = 0; i < nodes.length; i++) {
      var d = Math.max(0, Math.floor(num(nodes[i].depth, 0)));
      if (!byDepth[d]) byDepth[d] = [];
      byDepth[d].push(nodes[i]);
      if (d > maxDepth) maxDepth = d;
    }
    var positions = {};
    var depthKeys = Object.keys(byDepth).map(Number).sort(function (a, b) { return a - b; });
    var cols = Math.max(1, depthKeys.length);
    var padLeft = 48;
    var padRight = shownLabelReserve(nodes.length);
    var padY = 38;
    var usableW = Math.max(120, width - padLeft - padRight);
    for (var c = 0; c < depthKeys.length; c++) {
      var group = byDepth[depthKeys[c]];
      var x = cols === 1 ? padLeft + usableW * 0.25 : padLeft + (c / (cols - 1)) * usableW;
      for (var r = 0; r < group.length; r++) {
        var y = group.length === 1 ? height / 2 : padY + (r / (group.length - 1)) * (height - padY * 2);
        var nid = sanitizeText(group[r].node_id || group[r].id || (depthKeys[c] + "-" + r));
        positions[nid] = { x: x, y: y, node: group[r] };
      }
    }
    return positions;
  }

  function shownLabelReserve(count) {
    return count <= 36 ? 185 : 56;
  }

  function renderSolutionTree(doc, block, opts) {
    var wrap = renderBlockShell(doc, block, lbl(opts, "tree_title"));
    var nodes = Array.isArray(block.nodes) ? block.nodes : [];
    var edges = Array.isArray(block.edges) ? block.edges : [];
    if (!nodes.length) {
      wrap.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "tree_empty")));
      return wrap;
    }
    var maxRender = Math.min(nodes.length, 240);
    var shownNodes = nodes.slice(0, maxRender);
    // Derive fallback edges from node.parents when explicit edges are absent
    var effectiveEdges = edges.slice();
    if (!effectiveEdges.length) {
      for (var ni = 0; ni < shownNodes.length; ni++) {
        var nd = shownNodes[ni] || {};
        var childId = sanitizeText(nd.node_id || nd.id || "");
        var parents = Array.isArray(nd.parents) ? nd.parents : [];
        for (var pi = 0; pi < parents.length; pi++) {
          effectiveEdges.push({ from: sanitizeText(parents[pi]), to: childId, rel: "depends_on" });
        }
      }
    }
    var canvas = el(doc, "canvas", "cns-lens-tree-canvas");
    var ctx = null;
    try {
      ctx = typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
    } catch (_err) {
      ctx = null;
    }
    var cssW = 860;
    var cssH = 340;
    var positions = layoutTreeNodes(shownNodes, cssW, cssH);

    if (ctx) {
      var dpr = (rootScope && Number(rootScope.devicePixelRatio)) || 1;
      dpr = Math.max(1, Math.min(dpr, 3));
      canvas.width = Math.round(cssW * dpr);
      canvas.height = Math.round(cssH * dpr);
      if (typeof ctx.scale === "function") ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, cssW, cssH);

      var isDark = false;
      try {
        var de = doc && doc.documentElement;
        isDark = Boolean(de && (de.getAttribute("data-theme") === "dark" || (de.classList && de.classList.contains("dark"))));
      } catch (_tErr) {
        isDark = false;
      }

      // Draw edges (curved Bezier + subtle direction)
      ctx.lineWidth = 1.5;
      for (var e = 0; e < effectiveEdges.length; e++) {
        var ed = effectiveEdges[e] || {};
        var fromId = sanitizeText(ed.from || ed.source || "");
        var toId = sanitizeText(ed.to || ed.target || "");
        var fromPos = positions[fromId];
        var toPos = positions[toId];
        if (!fromPos || !toPos) continue;
        var rel = sanitizeText(ed.rel || ed.type || "");
        ctx.strokeStyle = (rel === "refutes" || rel === "contradicts")
          ? "rgba(220, 38, 38, 0.7)"
          : (isDark ? "rgba(148, 163, 184, 0.55)" : "rgba(100, 116, 139, 0.5)");
        ctx.beginPath();
        var midX = (fromPos.x + toPos.x) / 2;
        ctx.moveTo(fromPos.x, fromPos.y);
        if (typeof ctx.bezierCurveTo === "function") {
          ctx.bezierCurveTo(midX, fromPos.y, midX, toPos.y, toPos.x, toPos.y);
        } else {
          ctx.lineTo(toPos.x, toPos.y);
        }
        ctx.stroke();
      }

      // Draw nodes
      var nodeRadius = shownNodes.length > 60 ? 5 : 8;
      var posKeys = Object.keys(positions);
      for (var p = 0; p < posKeys.length; p++) {
        var item = positions[posKeys[p]];
        var nState = sanitizeText(item.node.state || "ready");
        ctx.fillStyle = STATE_COLORS[nState] || "#64748b";
        ctx.beginPath();
        ctx.arc(item.x, item.y, nodeRadius, 0, Math.PI * 2);
        ctx.fill();
        if (shownNodes.length <= 36) {
          ctx.fillStyle = isDark ? "#e2e8f0" : "#334155";
          ctx.font = "11px sans-serif";
          ctx.textBaseline = "middle";
          var shortLbl = sanitizeText(item.node.title || posKeys[p]).slice(0, 26);
          ctx.fillText(shortLbl, item.x + nodeRadius + 6, item.y);
        }
      }

      canvas.addEventListener("click", function (ev) {
        if (!opts || typeof opts.onNodeClick !== "function") return;
        var rect = canvas.getBoundingClientRect ? canvas.getBoundingClientRect() : { left: 0, top: 0, width: cssW, height: cssH };
        var sx = (ev.clientX - rect.left) * (cssW / (rect.width || cssW));
        var sy = (ev.clientY - rect.top) * (cssH / (rect.height || cssH));
        var best = null;
        var bestDist = 18;
        var keys = Object.keys(positions);
        for (var k = 0; k < keys.length; k++) {
          var cand = positions[keys[k]];
          var dx = cand.x - sx;
          var dy = cand.y - sy;
          var dist = Math.sqrt(dx * dx + dy * dy);
          if (dist < bestDist) {
            bestDist = dist;
            best = cand.node;
          }
        }
        if (best) opts.onNodeClick(best);
      });
      wrap.appendChild(canvas);
    } else {
      wrap.appendChild(el(doc, "div", "cns-lens-subtitle", lbl(opts, "tree_fallback_note")));
    }

    // Always include a compact color legend directly on the Proof-Search & Dependency Tree card
    var treeLegend = el(doc, "div", "cns-lens-legend");
    var treeLegendStates = ["solved", "testing", "ready", "stuck", "backtracked", "blocked"];
    for (var tl = 0; tl < treeLegendStates.length; tl++) {
      var tlk = treeLegendStates[tl];
      var tli = el(doc, "span", "cns-lens-legend-item");
      var tdot = el(doc, "span", "cns-lens-dot");
      tdot.style.backgroundColor = STATE_COLORS[tlk];
      tli.appendChild(tdot);
      tli.appendChild(el(doc, "span", "", lbl(opts, "state_" + tlk)));
      treeLegend.appendChild(tli);
    }
    wrap.appendChild(treeLegend);

    // Accessible clickable node summary strip (also powers keyboard users & inspector click-through)
    var list = el(doc, "div", "cns-lens-tree-list");
    var listCap = Math.min(shownNodes.length, 48);
    for (var i = 0; i < listCap; i++) {
      (function (node) {
        var btn = el(doc, "button", "cns-lens-node-btn");
        btn.type = "button";
        var topRow = el(doc, "div", "cns-lens-feed-meta");
        var dot = el(doc, "span", "cns-lens-dot");
        dot.style.backgroundColor = STATE_COLORS[sanitizeText(node.state || "ready")] || "#64748b";
        topRow.appendChild(dot);
        topRow.appendChild(el(doc, "strong", "", node.title || node.node_id || "node"));
        if (node.race_count && num(node.race_count, 0) > 1) {
          topRow.appendChild(el(doc, "span", "cns-lens-badge", lbl(opts, "race_prefix") + ":" + num(node.race_count, 0)));
        }
        btn.appendChild(topRow);
        var metaRow = el(doc, "div", "cns-lens-feed-meta");
        metaRow.appendChild(makeEpistemicBadge(doc, node.epistemic_mark || "claim"));
        metaRow.appendChild(el(doc, "span", "", lbl(opts, "depth_label") + " " + num(node.depth, 0)));
        btn.appendChild(metaRow);
        btn.addEventListener("click", function () {
          if (opts && typeof opts.onNodeClick === "function") opts.onNodeClick(node);
        });
        list.appendChild(btn);
      })(shownNodes[i]);
    }
    wrap.appendChild(list);
    return wrap;
  }

  function renderTrajectoryPlot(doc, block, opts) {
    var wrap = renderBlockShell(doc, block, lbl(opts, "trajectory_title"));
    var points = Array.isArray(block.points) ? block.points : [];
    if (!points.length) {
      wrap.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "trajectory_empty")));
      return wrap;
    }
    var width = 760;
    var height = 220;
    var padL = 46;
    var padR = 20;
    var padT = 18;
    var padB = 30;
    var vals = [];
    for (var i = 0; i < points.length; i++) vals.push(num(points[i].value !== undefined ? points[i].value : points[i].y, 0));
    var hasPar = block.baseline !== undefined && block.baseline !== null && Number.isFinite(Number(block.baseline));
    if (hasPar) vals.push(Number(block.baseline));
    var minV = Math.min.apply(null, vals);
    var maxV = Math.max.apply(null, vals);
    var span = maxV - minV || 1;
    var lowerIsBetter = Boolean(block.lower_is_better);

    function mapX(idx) {
      return points.length === 1 ? width / 2 : padL + (idx / (points.length - 1)) * (width - padL - padR);
    }
    function mapY(v) {
      return height - padB - ((v - minV) / span) * (height - padT - padB);
    }

    var svg = svgEl(doc, "svg", {
      viewBox: "0 0 " + width + " " + height,
      "class": "cns-lens-traj-svg",
      role: "img",
      "aria-label": sanitizeText(block.title || lbl(opts, "trajectory_title"))
    });
    // Baseline / Par line
    if (hasPar) {
      var py = mapY(Number(block.baseline));
      svg.appendChild(svgEl(doc, "line", {
        x1: padL,
        y1: py.toFixed(1),
        x2: width - padR,
        y2: py.toFixed(1),
        stroke: "#94a3b8",
        "stroke-dasharray": "5,4",
        "stroke-width": "1.25"
      }));
    }
    // Best-so-far frontier curve
    var bestSoFar = num(points[0].value !== undefined ? points[0].value : points[0].y, 0);
    var frontierPts = [];
    for (var j = 0; j < points.length; j++) {
      var v = num(points[j].value !== undefined ? points[j].value : points[j].y, 0);
      if (lowerIsBetter ? v < bestSoFar : v > bestSoFar) bestSoFar = v;
      frontierPts.push(mapX(j).toFixed(1) + "," + mapY(bestSoFar).toFixed(1));
    }
    svg.appendChild(svgEl(doc, "polyline", {
      points: frontierPts.join(" "),
      fill: "none",
      stroke: "#e2553f",
      "stroke-width": "2.2",
      "stroke-linejoin": "round"
    }));
    // Individual candidate markers
    for (var k = 0; k < points.length; k++) {
      (function (pt, idx) {
        var pv = num(pt.value !== undefined ? pt.value : pt.y, 0);
        var status = sanitizeText(pt.status || "keep");
        var fill = STATE_COLORS[status] || "#2563eb";
        var circ = svgEl(doc, "circle", {
          cx: mapX(idx).toFixed(1),
          cy: mapY(pv).toFixed(1),
          r: status === "keep" ? "4.5" : "3.5",
          fill: fill,
          stroke: "#fff",
          "stroke-width": "1"
        });
        var titleNode = svgEl(doc, "title", {});
        titleNode.textContent = sanitizeText((pt.label || ("#" + (idx + 1))) + ": " + pv + " (" + status + ")");
        circ.appendChild(titleNode);
        circ.addEventListener("click", function () {
          if (opts && typeof opts.onNodeClick === "function") opts.onNodeClick(pt);
        });
        svg.appendChild(circ);
      })(points[k], k);
    }
    wrap.appendChild(svg);
    var legend = el(doc, "div", "cns-lens-legend");
    if (hasPar) {
      legend.appendChild(el(doc, "span", "", lbl(opts, "trajectory_par") + ": " + sanitizeText(block.baseline)));
    }
    var stKeys = ["keep", "beam_keep", "discard", "backtracked"];
    for (var s = 0; s < stKeys.length; s++) {
      var si = el(doc, "span", "cns-lens-legend-item");
      var sdot = el(doc, "span", "cns-lens-dot");
      sdot.style.backgroundColor = STATE_COLORS[stKeys[s]];
      si.appendChild(sdot);
      si.appendChild(el(doc, "span", "", stKeys[s]));
      legend.appendChild(si);
    }
    wrap.appendChild(legend);
    return wrap;
  }

  function renderEpistemicFeed(doc, block, opts) {
    var wrap = renderBlockShell(doc, block, lbl(opts, "feed_title"));
    var entries = Array.isArray(block.entries) ? block.entries : [];
    if (!entries.length) {
      wrap.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "feed_empty")));
      return wrap;
    }
    var activeAct = "all";
    var activeSort = "newest";
    var actSet = { all: true };
    for (var i = 0; i < entries.length; i++) {
      var act = sanitizeText(entries[i].act || entries[i].kind || "finding").toLowerCase();
      actSet[act] = true;
    }
    var controls = el(doc, "div", "cns-lens-feed-controls");
    var listEl = el(doc, "div", "cns-lens-feed-list");
    var filterBtns = [];

    function drawList() {
      clearNode(listEl);
      var rows = entries.filter(function (entry) {
        if (activeAct === "all") return true;
        return sanitizeText(entry.act || entry.kind || "finding").toLowerCase() === activeAct;
      });
      if (activeSort === "most_cited") {
        rows = rows.slice().sort(function (a, b) {
          return num(b.cited_by_count || (Array.isArray(b.cites) ? b.cites.length : 0), 0) -
            num(a.cited_by_count || (Array.isArray(a.cites) ? a.cites.length : 0), 0);
        });
      }
      if (!rows.length) {
        listEl.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "feed_empty")));
        return;
      }
      for (var r = 0; r < rows.length; r++) {
        var entry = rows[r] || {};
        var card = el(doc, "article", "cns-lens-feed-card");
        var meta = el(doc, "div", "cns-lens-feed-meta");
        meta.appendChild(el(doc, "span", "cns-lens-badge", sanitizeText(entry.act || entry.kind || "finding")));
        meta.appendChild(makeEpistemicBadge(doc, entry.epistemic_mark || "claim"));
        if (entry.stance) {
          var stNorm = sanitizeText(entry.stance).toLowerCase();
          meta.appendChild(el(doc, "span", "cns-lens-badge cns-lens-badge-" + (stNorm === "disputes" ? "disputes" : "supports"), stNorm));
        }
        if (entry.author) meta.appendChild(el(doc, "span", "", sanitizeText(entry.author)));
        if (entry.created_at) meta.appendChild(el(doc, "span", "cns-lens-mono", sanitizeText(entry.created_at)));
        card.appendChild(meta);
        if (entry.title) card.appendChild(el(doc, "strong", "", entry.title));
        if (entry.body || entry.summary) card.appendChild(el(doc, "div", "", entry.body || entry.summary));
        var foot = el(doc, "div", "cns-lens-feed-meta");
        if (Array.isArray(entry.cites) && entry.cites.length) {
          foot.appendChild(el(doc, "span", "cns-lens-mono", lbl(opts, "feed_cites") + ": " + entry.cites.map(sanitizeText).join(", ")));
        }
        var lnk = makeLink(doc, entry.href, entry.link_label || lbl(opts, "open_link"));
        if (lnk) foot.appendChild(lnk);
        if (foot.childNodes.length) card.appendChild(foot);
        listEl.appendChild(card);
      }
    }

    var acts = Object.keys(actSet);
    for (var a = 0; a < acts.length; a++) {
      (function (actName) {
        var btn = el(doc, "button", "cns-lens-chip", actName === "all" ? lbl(opts, "feed_filter_all") : actName);
        btn.type = "button";
        btn.setAttribute("aria-pressed", actName === activeAct ? "true" : "false");
        btn.addEventListener("click", function () {
          activeAct = actName;
          for (var x = 0; x < filterBtns.length; x++) {
            filterBtns[x].btn.setAttribute("aria-pressed", filterBtns[x].act === activeAct ? "true" : "false");
          }
          drawList();
        });
        filterBtns.push({ act: actName, btn: btn });
        controls.appendChild(btn);
      })(acts[a]);
    }
    var sortBtn = el(doc, "button", "cns-lens-btn", lbl(opts, "feed_sort_newest"));
    sortBtn.type = "button";
    sortBtn.addEventListener("click", function () {
      activeSort = activeSort === "newest" ? "most_cited" : "newest";
      sortBtn.textContent = activeSort === "newest" ? lbl(opts, "feed_sort_newest") : lbl(opts, "feed_sort_cited");
      drawList();
    });
    controls.appendChild(sortBtn);
    wrap.appendChild(controls);
    wrap.appendChild(listEl);
    drawList();
    return wrap;
  }

  function renderGapLedger(doc, block, opts) {
    var wrap = renderBlockShell(doc, block, lbl(opts, "gaps_title"));
    var gaps = Array.isArray(block.gaps) ? block.gaps : (Array.isArray(block.items) ? block.items : []);
    if (!gaps.length) {
      wrap.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "gaps_empty")));
      return wrap;
    }
    var list = el(doc, "div", "cns-lens-gap-list");
    for (var i = 0; i < gaps.length; i++) {
      (function (gap) {
        var card = el(doc, "div", "cns-lens-gap-card");
        var main = el(doc, "div", "cns-lens-gap-main");
        var top = el(doc, "div", "cns-lens-feed-meta");
        top.appendChild(el(doc, "strong", "", gap.title || gap.node_id || "Gap"));
        if (gap.lens_id) top.appendChild(el(doc, "span", "cns-lens-badge cns-lens-mono", gap.lens_id));
        top.appendChild(makeEpistemicBadge(doc, gap.epistemic_mark || "claim"));
        main.appendChild(top);
        var details = [];
        if (gap.attempt_count !== undefined) details.push(num(gap.attempt_count, 0) + " " + lbl(opts, "gaps_attempts"));
        if (gap.distinct_models !== undefined) details.push(num(gap.distinct_models, 0) + " " + lbl(opts, "gaps_models"));
        if (gap.error_signature) details.push(sanitizeText(gap.error_signature));
        if (details.length) main.appendChild(el(doc, "div", "cns-lens-subtitle", details.join(" \u00B7 ")));
        card.appendChild(main);

        var actions = el(doc, "div", "cns-lens-feed-meta");
        var lnk = makeLink(doc, gap.href, lbl(opts, "open_link"));
        if (lnk) actions.appendChild(lnk);
        if (opts && opts.writable && typeof opts.onPromoteGap === "function") {
          var pBtn = el(doc, "button", "cns-lens-btn", lbl(opts, "gaps_promote"));
          pBtn.type = "button";
          pBtn.addEventListener("click", function () { opts.onPromoteGap(gap); });
          actions.appendChild(pBtn);
        }
        if (actions.childNodes.length) card.appendChild(actions);
        list.appendChild(card);
      })(gaps[i] || {});
    }
    wrap.appendChild(list);
    return wrap;
  }

  function renderKeyValueTable(doc, block, opts) {
    var wrap = renderBlockShell(doc, block, "");
    var rows = Array.isArray(block.rows) ? block.rows : [];
    var cols = Array.isArray(block.columns) && block.columns.length
      ? block.columns
      : [lbl(opts, "table_key"), lbl(opts, "table_value")];
    if (!rows.length) {
      wrap.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "table_empty")));
      return wrap;
    }
    var tw = el(doc, "div", "cns-lens-table-wrap");
    var table = el(doc, "table", "cns-lens-table");
    var thead = doc.createElement("thead");
    var hr = doc.createElement("tr");
    for (var c = 0; c < cols.length; c++) {
      hr.appendChild(el(doc, "th", "", cols[c]));
    }
    thead.appendChild(hr);
    table.appendChild(thead);
    var tbody = doc.createElement("tbody");
    for (var r = 0; r < rows.length; r++) {
      var row = rows[r];
      var tr = doc.createElement("tr");
      if (Array.isArray(row)) {
        for (var j = 0; j < row.length; j++) {
          tr.appendChild(el(doc, "td", j === 0 ? "cns-lens-mono" : "", row[j]));
        }
      } else if (row && typeof row === "object") {
        var keyTd = el(doc, "td", "cns-lens-mono", row.key || "");
        var valTd = el(doc, "td", "");
        if (row.href) {
          var lnk = makeLink(doc, row.href, row.value !== undefined ? row.value : row.href);
          valTd.appendChild(lnk || doc.createTextNode(sanitizeText(row.value)));
        } else {
          valTd.textContent = sanitizeText(row.value);
        }
        tr.appendChild(keyTd);
        tr.appendChild(valTd);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    tw.appendChild(table);
    wrap.appendChild(tw);
    return wrap;
  }

  function renderPrimitive(container, block, options) {
    if (!container || !block || typeof block !== "object") return null;
    var doc = container.ownerDocument || (rootScope && rootScope.document);
    if (!doc) return null;
    ensureStyles(doc);
    var opts = options || {};
    var type = sanitizeText(block.type || "").trim().toLowerCase();
    var node = null;
    if (type === "kpi_strip") node = renderKpiStrip(doc, block, opts);
    else if (type === "frontier_sparkline") node = renderFrontierSparkline(doc, block, opts);
    else if (type === "depth_histogram") node = renderDepthHistogram(doc, block, opts);
    else if (type === "solution_tree") node = renderSolutionTree(doc, block, opts);
    else if (type === "trajectory_plot") node = renderTrajectoryPlot(doc, block, opts);
    else if (type === "epistemic_feed") node = renderEpistemicFeed(doc, block, opts);
    else if (type === "gap_ledger") node = renderGapLedger(doc, block, opts);
    else if (type === "key_value_table") node = renderKeyValueTable(doc, block, opts);
    else {
      node = renderBlockShell(doc, block, "");
      node.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "unknown_primitive") + ": " + type));
    }
    if (node) container.appendChild(node);
    return node;
  }

  function renderDeclarativeLens(container, spec, options) {
    if (!container) return null;
    var doc = container.ownerDocument || (rootScope && rootScope.document);
    if (!doc) return null;
    ensureStyles(doc);
    clearNode(container);
    var opts = options || {};
    var root = el(doc, "div", "cns-lens-root");
    if (opts.dir === "rtl" || opts.dir === "ltr") root.setAttribute("dir", opts.dir);
    var blocks = [];
    var title = "";
    var subtitle = "";
    if (Array.isArray(spec)) {
      blocks = spec;
    } else if (spec && typeof spec === "object") {
      blocks = Array.isArray(spec.blocks) ? spec.blocks : [];
      title = sanitizeText(spec.title || "");
      subtitle = sanitizeText(spec.subtitle || "");
    }
    if (title || subtitle) {
      var head = el(doc, "div", "cns-lens-header");
      if (title) head.appendChild(el(doc, "h2", "cns-lens-title", title));
      if (subtitle) head.appendChild(el(doc, "p", "cns-lens-subtitle", subtitle));
      root.appendChild(head);
    }
    if (!blocks.length) {
      root.appendChild(el(doc, "div", "cns-lens-empty", lbl(opts, "no_blocks")));
    } else {
      for (var i = 0; i < blocks.length; i++) {
        renderPrimitive(root, blocks[i], opts);
      }
    }
    container.appendChild(root);
    return root;
  }

  function renderFrontierOverview(container, frontier, options) {
    var opts = options || {};
    var data = frontier && typeof frontier === "object" ? frontier : {};
    var counts = data.counts || {};
    var honesty = data.attempt_honesty || {};
    var passed = num(honesty.passed, 0);
    var total = num(honesty.total, 0);
    var honestyText = total > 0 ? (passed + " / " + total) : "0 / 0";
    var blocks = [
      {
        type: "kpi_strip",
        items: [
          { label: lbl(opts, "kpi_solved"), value: num(counts.solved, 0), tone: "solved" },
          { label: lbl(opts, "kpi_testing"), value: num(counts.testing, 0), tone: "testing" },
          { label: lbl(opts, "kpi_stuck"), value: num(counts.stuck, 0), tone: "stuck" },
          { label: lbl(opts, "kpi_backtracked"), value: num(counts.backtracked, 0), tone: "backtracked" },
          { label: lbl(opts, "kpi_attempt_honesty"), value: honestyText, tone: "neutral" }
        ]
      }
    ];
    if (Array.isArray(data.sparkline) && data.sparkline.length) {
      blocks.push({
        type: "frontier_sparkline",
        tracks: [
          {
            label: sanitizeText(data.lens_filter || data.frontier_mode || "Frontier"),
            headline: num(counts.solved, 0) + " " + lbl(opts, "state_solved"),
            points: data.sparkline
          }
        ]
      });
    }
    blocks.push({
      type: "gap_ledger",
      gaps: Array.isArray(data.gap_ledger) ? data.gap_ledger : []
    });
    return renderDeclarativeLens(container, { blocks: blocks }, opts);
  }

  var api = {
    VERSION: VERSION,
    PRIMITIVE_TYPES: PRIMITIVE_TYPES,
    EPISTEMIC_STAMPS: EPISTEMIC_STAMPS,
    sanitizeText: sanitizeText,
    safeUrl: safeUrl,
    formatEpistemicStamp: formatEpistemicStamp,
    ensureStyles: ensureStyles,
    renderPrimitive: renderPrimitive,
    renderDeclarativeLens: renderDeclarativeLens,
    renderFrontierOverview: renderFrontierOverview
  };

  if (rootScope) {
    rootScope.CnsLensWidget = api;
  }
  if (typeof module === "object" && module && module.exports) {
    module.exports = api;
  }
})(typeof window !== "undefined" ? window : (typeof globalThis !== "undefined" ? globalThis : this));
