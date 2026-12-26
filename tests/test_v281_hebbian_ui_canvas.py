"""Node-powered unit tests for EPIC_063_HEB (S1-03) Hebbian Memory Graph Canvas UX overhaul."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / "framework" / "site_assets" / "app.js"
STYLES_CSS = ROOT / "framework" / "site_assets" / "styles.css"


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node binary not available")
    return node


def test_app_js_syntax_and_rtl_canvas_css() -> None:
    node = _require_node()
    chk = subprocess.run([node, "--check", str(APP_JS)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, f"node --check failed:\n{chk.stderr}"

    css = STYLES_CSS.read_text(encoding="utf-8")
    assert '[dir="rtl"] canvas.hebbian-canvas' in css
    assert "direction: ltr;" in css
    assert ".sr-only {" in css
    assert "hebbianSvg" not in APP_JS.read_text(encoding="utf-8")


def test_hebbian_canvas_lenses_macro_insights_xss_and_export() -> None:
    node = _require_node()
    js_script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

function makeFakeElement(tag = "div") {
  const listeners = new Map();
  const children = [];
  const attrs = new Map();
  const classes = new Set();
  const el = {
    tagName: String(tag).toUpperCase(),
    id: "",
    innerHTML: "",
    textContent: "",
    value: "",
    hidden: false,
    width: 960,
    height: 560,
    clientWidth: 960,
    clientHeight: 560,
    style: {},
    dataset: {},
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        if (force === true) { classes.add(c); return true; }
        if (force === false) { classes.delete(c); return false; }
        if (classes.has(c)) { classes.delete(c); return false; }
        classes.add(c); return true;
      },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    removeAttribute(k) { attrs.delete(k); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    },
    dispatchEvent(ev) {
      const list = listeners.get(ev.type) || [];
      list.forEach((fn) => fn(ev));
    },
    getBoundingClientRect() {
      return { left: 0, top: 0, width: 960, height: 560 };
    },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    appendChild(c) { children.push(c); return c; },
    remove() {},
    children,
    setPointerCapture() {},
    releasePointerCapture() {},
    getContext() { return null; },
    toBlob(cb, mime) { cb({ type: mime || "image/png", size: 128 }); },
  };
  return el;
}

const byId = new Map();
const offscreenCreated = [];
const canvasOps = { shadowBlurMax: 0, strokeCalls: 0, fillRects: [], drawImages: 0 };

function makeMockCanvasCtx() {
  let _shadowBlur = 0;
  const ctx = {
    fillStyle: "",
    strokeStyle: "",
    lineWidth: 1,
    globalAlpha: 1,
    lineCap: "butt",
    font: "",
    textAlign: "left",
    textBaseline: "alphabetic",
    set shadowBlur(v) {
      _shadowBlur = Number(v) || 0;
      if (_shadowBlur > canvasOps.shadowBlurMax) canvasOps.shadowBlurMax = _shadowBlur;
    },
    get shadowBlur() { return _shadowBlur; },
    clearRect() {},
    fillRect(x, y, w, h) { canvasOps.fillRects.push({ x, y, w, h, fill: ctx.fillStyle }); },
    drawImage() { canvasOps.drawImages += 1; },
    save() {},
    restore() {},
    translate() {},
    scale() {},
    rotate() {},
    setTransform() {},
    setLineDash() {},
    beginPath() {},
    closePath() {},
    moveTo() {},
    lineTo() {},
    quadraticCurveTo() {},
    arc() {},
    stroke() { canvasOps.strokeCalls += 1; },
    fill() {},
    measureText(s) { return { width: String(s || "").length * 6 }; },
    strokeText() {},
    fillText() {},
  };
  return ctx;
}

let lsThrow = false;
const lsStore = new Map();
const localStorageMock = {
  getItem(k) {
    if (lsThrow) throw new Error("storage blocked");
    return lsStore.has(k) ? lsStore.get(k) : null;
  },
  setItem(k, v) {
    if (lsThrow) throw new Error("storage blocked");
    lsStore.set(k, String(v));
  },
  removeItem(k) {
    if (lsThrow) throw new Error("storage blocked");
    lsStore.delete(k);
  },
};

const windowObj = {
  __EOS_SNAPSHOT__: {
    meta: { repo_name: "TestRepo", repo_id: "test-repo", counts: {} },
    streams: [],
    epics: [],
    items: [],
    decisions: [],
    owner_inbox: [],
    dag: { nodes: [], edges: [] },
    knowledge: { nodes: [], edges: [] },
    audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
  },
  __EOS_RUNTIME__: {
    live_api: "/api/live",
    recall_api: "/api/recall",
    recall_graph_api: "/api/recall/graph",
    writable: false,
  },
  devicePixelRatio: 2,
  location: { hash: "", search: "", pathname: "/", href: "http://127.0.0.1/" },
  history: { replaceState() {}, pushState() {} },
  requestAnimationFrame(fn) { fn(); return 1; },
  cancelAnimationFrame() {},
  addEventListener() {},
  removeEventListener() {},
  getComputedStyle() {
    return { getPropertyValue(k) { return k === "--bg-surface" ? "#111827" : ""; } };
  },
};

const documentObj = {
  documentElement: { setAttribute() {}, removeAttribute() {}, getAttribute() { return null; } },
  head: makeFakeElement("head"),
  body: makeFakeElement("body"),
  getElementById(id) {
    if (!byId.has(id)) {
      byId.set(id, makeFakeElement(id === "hebbianCanvas" ? "canvas" : "div"));
    }
    return byId.get(id);
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) {
    const el = makeFakeElement(tag);
    if (String(tag).toLowerCase() === "canvas") {
      el.getContext = () => makeMockCanvasCtx();
      offscreenCreated.push(el);
    }
    return el;
  },
  createTextNode(txt) { return { textContent: String(txt || "") }; },
  addEventListener() {},
};

const sandbox = {
  module: { exports: {} },
  window: windowObj,
  document: documentObj,
  navigator: { languages: ["en-US"], language: "en-US" },
  HTMLDialogElement: { prototype: { closedBy: "any" } },
  fetch: async () => ({ ok: true, json: async () => ({}) }),
  localStorage: localStorageMock,
  sessionStorage: localStorageMock,
  getComputedStyle: windowObj.getComputedStyle,
  console,
  setTimeout,
  clearTimeout,
  setInterval() { return 1; },
  clearInterval() {},
  URL,
  URLSearchParams,
  Intl,
  Date,
  Math,
  JSON,
  Object,
  Array,
  String,
  Number,
  Boolean,
  Set,
  Map,
  RegExp,
  Promise,
  Error,
};
sandbox.globalThis = sandbox;

vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), sandbox);
const api = sandbox.module.exports;
const st = api.getHebbianState();

// --- 1. localStorage allowlist clamping & zero eos-* keys ---
assert.strictEqual(api.normalizeHebbianEdgeLimit(250), 250);
assert.strictEqual(api.normalizeHebbianEdgeLimit("1000"), 1000);
assert.strictEqual(api.normalizeHebbianEdgeLimit("0"), 0);
assert.strictEqual(api.normalizeHebbianEdgeLimit("99999"), 500);
assert.strictEqual(api.normalizeHebbianEdgeLimit("-5"), 500);
assert.strictEqual(api.normalizeHebbianEdgeLimit("500.5"), 500);
assert.strictEqual(api.normalizeHebbianEdgeLimit("NaN"), 500);
assert.strictEqual(api.normalizeHebbianEdgeLimit("alert(1)"), 500);
assert.strictEqual(api.normalizeHebbianEdgeLimit(null), 500);

api.writeHebbianEdgeLimit(2000);
assert.strictEqual(lsStore.get("cns_hebbian_edge_limit"), "2000");
assert.strictEqual(api.readHebbianEdgeLimit(), 2000);
lsStore.set("cns_hebbian_edge_limit", "evil");
assert.strictEqual(api.readHebbianEdgeLimit(), 500);

api.writeHebbianViewMode("macro");
assert.strictEqual(lsStore.get("cns_hebbian_view_mode"), "macro");
assert.strictEqual(api.readHebbianViewMode(), "macro");
lsStore.set("cns_hebbian_view_mode", "invalid");
assert.strictEqual(api.readHebbianViewMode(), null);

for (const k of lsStore.keys()) {
  assert.ok(!k.startsWith("eos-") && !k.startsWith("eos_"), `Forbidden legacy key written: ${k}`);
}

lsThrow = true;
assert.strictEqual(api.readHebbianEdgeLimit(), 500);
assert.strictEqual(api.writeHebbianEdgeLimit(1000), 1000);
assert.strictEqual(api.readHebbianViewMode(), null);
assert.strictEqual(api.writeHebbianViewMode("detail"), "detail");
lsThrow = false;

// --- 2. Build rich synthetic graph with 700+ edges across 6 epics ---
const epics = [
  "EPIC_061_ALP",
  "EPIC_062_BET",
  "EPIC_063_GAM",
  "EPIC_064_DEL",
  "EPIC_065_EPS",
  "EPIC_066_ZET",
];
const nodes = [];
for (let ei = 0; ei < epics.length; ei += 1) {
  const eid = epics[ei];
  for (let ni = 1; ni <= 22; ni += 1) {
    const kind = ni === 1 ? "decision" : ni === 2 ? "spec" : "card";
    const cid = ni === 1 ? `D-0${ei + 1}` : ni === 2 ? `SP-${ei + 1}` : `S1-${String(ni).padStart(2, "0")}`;
    nodes.push({
      id: `${kind}:${eid}/${cid}`,
      kind,
      epic_id: eid,
      card_id: cid,
      title: `${eid} Item ${cid}`,
      status: ni % 2 === 0 ? "done" : "open",
      provenance_tier: ni % 3 === 0 ? "verified_by_receipt" : "unverified",
      rel_path: kind === "spec" ? `specs/${eid}/00${ei}_SPEC_ALPHA.md` : "",
      degree: 4,
      max_boost: 1.0,
    });
  }
}
// Unscoped node for __global__ check
nodes.push({ id: "decision:global/D-GLB", kind: "decision", epic_id: "", card_id: "D-GLB", title: "Global Decision", status: "done", degree: 6, max_boost: 1.2 });

const edges = [];
// Heavy intra-epic backfill in EPIC_061_ALP (190 unique pairs; should be capped in semantic lens)
let addedAlp = 0;
for (let i = 0; i < 22 && addedAlp < 190; i += 1) {
  for (let j = i + 1; j < 22 && addedAlp < 190; j += 1) {
    edges.push({
      from: nodes[i].id, to: nodes[j].id, rel: "depends_on",
      base_weight: 0.7, effective_weight: 0.85, hebbian_boost: 1.22,
      reinforced: true, source: "backfill", organic_hits: 0, is_live_recall: false,
      cross_epic: false, symmetric: false, last_traversed_epoch: 1700000000 + addedAlp,
    });
    addedAlp += 1;
  }
}
// Intra-epic semantic edges in the other 5 epics so soft-cap can fill from sibling epics
for (let ei = 1; ei < epics.length; ei += 1) {
  let addedSib = 0;
  for (let i = 0; i < 12 && addedSib < 40; i += 1) {
    for (let j = i + 1; j < 12 && addedSib < 40; j += 1) {
      edges.push({
        from: nodes[ei * 22 + i].id, to: nodes[ei * 22 + j].id, rel: "depends_on",
        base_weight: 0.65, effective_weight: 0.65, hebbian_boost: 1.0,
        reinforced: false, source: "organic", organic_hits: 0, is_live_recall: false,
        cross_epic: false, symmetric: false, last_traversed_epoch: 0,
      });
      addedSib += 1;
    }
  }
}
// Cross-epic semantic edges (unique pairs targeting decisions & specs heavily)
const semRels = ["depends_on", "decisions", "spec", "promoted_from"];
let addedCross = 0;
for (let ea = 0; ea < epics.length && addedCross < 160; ea += 1) {
  for (let offset = 1; offset < epics.length && addedCross < 160; offset += 1) {
    const eb = (ea + offset) % epics.length;
    for (let mi = 0; mi < 6 && addedCross < 160; mi += 1) {
      const na = nodes[ea * 22 + mi];
      const nb = nodes[eb * 22 + (mi % 2)]; // target decisions & specs heavily
      edges.push({
        from: na.id, to: nb.id, rel: semRels[addedCross % semRels.length],
        base_weight: 0.65, effective_weight: 0.65, hebbian_boost: 1.0,
        reinforced: false, source: "organic", organic_hits: 0, is_live_recall: false,
        cross_epic: true, symmetric: false, last_traversed_epoch: 0,
      });
      addedCross += 1;
    }
  }
}
// One contradicts edge for macro tension count
edges.push({
  from: nodes[3].id, to: nodes[25].id, rel: "contradicts",
  base_weight: 0.6, effective_weight: 0.6, hebbian_boost: 1.0,
  reinforced: false, source: "organic", organic_hits: 0, is_live_recall: false,
  cross_epic: true, symmetric: true, last_traversed_epoch: 0,
});
// Unreinforced owns_paths (360 unique cross-epic and intra-epic pairs)
let addedOwns = 0;
for (let ea = 0; ea < epics.length && addedOwns < 360; ea += 1) {
  for (let mi = 2; mi < 17 && addedOwns < 360; mi += 1) {
    for (let mj = 2; mj < 17 && addedOwns < 360; mj += 1) {
      const eb = (addedOwns % 2 === 0) ? (ea + 2) % epics.length : ea;
      const na = nodes[ea * 22 + mi];
      const nb = nodes[eb * 22 + mj];
      if (na.id === nb.id) continue;
      edges.push({
        from: na.id, to: nb.id, rel: "owns_paths",
        base_weight: 0.55, effective_weight: 0.55 + (addedOwns % 4) * 0.05, hebbian_boost: 1.0,
        reinforced: false, source: "organic", organic_hits: 0, is_live_recall: false,
        cross_epic: ea !== eb, symmetric: true, last_traversed_epoch: 0,
      });
      addedOwns += 1;
    }
  }
}
// 12 live organic recall edges (including one below minWeight=0.35!)
for (let i = 0; i < 12; i += 1) {
  const na = nodes[i * 5];
  const nb = nodes[(i * 5 + 23) % (nodes.length - 1)];
  edges.push({
    from: na.id, to: nb.id, rel: "depends_on",
    base_weight: i === 0 ? 0.2 : 0.6,
    effective_weight: i === 0 ? 0.22 : 1.1,
    hebbian_boost: 1.55 + i * 0.02,
    reinforced: true, source: "recall", organic_hits: 1 + i, is_live_recall: true,
    cross_epic: na.epic_id !== nb.epic_id, symmetric: false, last_traversed_epoch: 1730000000 + i * 100,
  });
}

const sampleData = {
  ok: true,
  nodes,
  edges,
  stats: {
    total_nodes: nodes.length,
    total_edges: edges.length,
    epics,
    reinforced_edges: edges.filter((e) => e.reinforced).length,
    live_reinforced_edges: 12,
    backfill_reinforced_edges: edges.filter((e) => e.reinforced && !e.is_live_recall).length,
    top_shared_paths: [
      {
        path: "framework/cns_recall.py",
        epic_count: 3,
        card_count: 7,
        epics: ["EPIC_061_ALP", "EPIC_062_BET", "EPIC_063_GAM"],
        sample_node_ids: [nodes[3].id, nodes[25].id, nodes[47].id],
      },
    ],
  },
};

// --- 3. Disambiguated labels ---
assert.strictEqual(api.hebbianEpicTag("EPIC_062_BET"), "E062");
assert.strictEqual(api.hebbianEpicTag(""), "GLB");
assert.strictEqual(api.hebbianDisambiguatedLabel(nodes[2], 24), "E061/S1-03");
assert.strictEqual(
  api.hebbianDisambiguatedLabel(nodes[2], 24, { omitPrefixForEpic: "EPIC_061_ALP" }),
  "S1-03"
);
assert.strictEqual(
  api.hebbianDisambiguatedLabel(nodes[24], 24, { omitPrefixForEpic: "EPIC_061_ALP" }),
  "E062/S1-03"
);

// --- 4. Stratified Distinct Lenses ---
st.hebbianEpic = "all";
st.hebbianMinWeight = 0.35;
st.hebbianEdgeLimit = 250;
st.hebbianCrossEpicOnly = false;
st.hebbianRelFilters = { depends_on: true, decisions: true, spec: true, promoted_from: true, owns_paths: true };
st.hebbianQueryResult = null;

// Semantic lens
st.hebbianLens = "semantic";
const subSem = api.computeHebbianSubgraph(sampleData);
assert.strictEqual(subSem.edges.length, 250);
assert.ok(subSem.edges.every((e) => !(e.rel === "owns_paths" && !e.reinforced)), "semantic must exclude unreinforced owns_paths");
const semCross = subSem.edges.filter((e) => e.cross_epic && e.rel !== "owns_paths").length;
assert.ok(semCross >= Math.ceil(250 * 0.35), `semantic must reserve >=35% cross-epic semantic, got ${semCross}`);
assert.ok(subSem.adjByNode instanceof Map);

// Soft per-epic cap <= 25% when epic === "all" on intra-epic semantic fill
const intraAlp = subSem.edges.filter((e) => {
  if (e.cross_epic) return false;
  return e.from.includes("EPIC_061_ALP") && e.to.includes("EPIC_061_ALP");
}).length;
assert.ok(intraAlp <= Math.ceil(250 * 0.25), `intra-epic ALP should be soft-capped <=25%, got ${intraAlp}`);

// Hot Trails lens: live edges first & bypass minWeight floor for live edges
st.hebbianLens = "hot";
st.hebbianHotSource = "all";
const subHot = api.computeHebbianSubgraph(sampleData);
assert.ok(subHot.edges.every((e) => e.reinforced));
assert.strictEqual(subHot.edges.slice(0, 12).every((e) => e.is_live_recall), true, "live recall edges must lead hot trails");
assert.ok(subHot.edges.some((e) => e.effective_weight < 0.35 && e.is_live_recall), "live recall must bypass minWeight floor");

st.hebbianHotSource = "live";
const subHotLive = api.computeHebbianSubgraph(sampleData);
assert.strictEqual(subHotLive.edges.length, 12);
assert.ok(subHotLive.edges.every((e) => e.is_live_recall));

// Full + Code Overlap lens: >=40% owns_paths (cross-epic first), >=25% cross-epic semantic
st.hebbianLens = "full";
const subFull = api.computeHebbianSubgraph(sampleData);
assert.strictEqual(subFull.edges.length, 250);
const fullOwns = subFull.edges.filter((e) => e.rel === "owns_paths").length;
const fullCrossSem = subFull.edges.filter((e) => e.cross_epic && e.rel !== "owns_paths").length;
assert.ok(fullOwns >= Math.ceil(250 * 0.40), `full must reserve >=40% owns_paths, got ${fullOwns}`);
assert.ok(fullCrossSem >= Math.ceil(250 * 0.25), `full must reserve >=25% cross-epic semantic, got ${fullCrossSem}`);

// Distinctness across all 3 lenses
const keySet = (s) => s.edges.map((e) => `${e.from}|${e.to}|${e.rel}`).sort().join(",");
assert.notStrictEqual(keySet(subSem), keySet(subHot));
assert.notStrictEqual(keySet(subSem), keySet(subFull));
assert.notStrictEqual(keySet(subHot), keySet(subFull));

// Query edge exemption
st.hebbianLens = "hot";
st.hebbianHotSource = "live";
st.hebbianRelFilters = { depends_on: false, decisions: false, spec: false, promoted_from: false, owns_paths: false };
st.hebbianQueryResult = { anchors: [{ doc_id: nodes[3].id }], bridges: [{ doc_id: nodes[25].id }] };
const subQuery = api.computeHebbianSubgraph(sampleData);
assert.ok(subQuery.edges.some((e) => e.from === nodes[3].id && e.to === nodes[25].id), "query edges must be exempt from trimming");
st.hebbianQueryResult = null;
st.hebbianRelFilters = { depends_on: true, decisions: true, spec: true, promoted_from: true, owns_paths: true };

// Relation filter pills
st.hebbianLens = "full";
st.hebbianRelFilters.owns_paths = false;
const subNoOwns = api.computeHebbianSubgraph(sampleData);
assert.ok(subNoOwns.edges.every((e) => e.rel !== "owns_paths"));
st.hebbianRelFilters.owns_paths = true;

// --- 5. Edge Limit = All (0) ---
st.hebbianEdgeLimit = 0;
const subAll = api.computeHebbianSubgraph(sampleData);
assert.strictEqual(subAll.capped, false);
assert.ok(subAll.edges.length > 500);
st.hebbianEdgeLimit = 500;

// --- 6. Macro View aggregation ---
st.hebbianViewMode = null;
assert.strictEqual(api.resolveHebbianViewMode(sampleData), "macro", "must auto-default to macro when >120 nodes and epic=all");
st.hebbianViewMode = "detail";
assert.strictEqual(api.resolveHebbianViewMode(sampleData), "detail");
st.hebbianViewMode = null;

st.hebbianLens = "full";
const macro = api.computeHebbianMacroGraph(sampleData);
assert.ok(macro.nodes.some((n) => n.id === "__global__"));
assert.ok(macro.nodes.length === epics.length + 1);
const lanesSeen = new Set(macro.highways.map((h) => h.lane));
assert.ok(lanesSeen.has("lineage") && lanesSeen.has("governance") && lanesSeen.has("code_overlap"));
assert.ok(macro.highways.some((h) => h.tensionCount > 0));
assert.ok(macro.nodes[0].radius > 18);

// --- 7. 3 Operator Insights panels ---
const insights = api.computeHebbianInsights(sampleData);
assert.strictEqual(insights.loadBearing.length, 8);
assert.ok(insights.loadBearing[0].epicCount >= insights.loadBearing[7].epicCount);
assert.strictEqual(insights.hotspots.length, 1);
assert.strictEqual(insights.hotspots[0].path, "framework/cns_recall.py");
assert.strictEqual(insights.recallHeat.liveCount, 12);
assert.strictEqual(insights.recallHeat.topLiveEdges.length, 8);
assert.ok(insights.recallHeat.topLiveEdges[0].organic_hits >= insights.recallHeat.topLiveEdges[7].organic_hits);

// Honest empty state when 0 live edges
const noLiveData = {
  ...sampleData,
  edges: sampleData.edges.map((e) => ({ ...e, is_live_recall: false, organic_hits: 0, source: e.reinforced ? "backfill" : "organic" })),
  stats: { ...sampleData.stats, live_reinforced_edges: 0, backfill_reinforced_edges: 50 },
};
const noLiveInsights = api.computeHebbianInsights(noLiveData);
assert.strictEqual(noLiveInsights.recallHeat.liveCount, 0);
assert.strictEqual(noLiveInsights.recallHeat.topLiveEdges.length, 0);

// --- 8. Layout iteration scaling & Spatial hash edge picking ---
const smallLayout = api.layoutHebbianGraph(nodes.slice(0, 10), edges.slice(0, 10), "k-small");
assert.strictEqual(smallLayout.iterations, 68);
const bigNodes = nodes.slice(0, 100);
const bigEdges = [];
for (let i = 0; i < 3100; i += 1) {
  bigEdges.push({ from: bigNodes[i % bigNodes.length].id, to: bigNodes[(i * 7 + 1) % bigNodes.length].id, effective_weight: 0.6, cross_epic: false, reinforced: false });
}
const bigLayout = api.layoutHebbianGraph(bigNodes, bigEdges, "k-big");
assert.strictEqual(bigLayout.iterations, 24);
assert.strictEqual(api.layoutHebbianGraph(bigNodes.slice(0, 50), bigEdges.slice(0, 1205), "k-med").iterations, 32);

const pickPos = new Map([["a", { x: 0, y: 0 }], ["b", { x: 100, y: 0 }], ["c", { x: 0, y: 120 }]]);
const pickEdges = [{ from: "a", to: "b" }, { from: "a", to: "c" }];
const grid = api.buildHebbianEdgeSpatialGrid(pickEdges, pickPos, 64);
assert.strictEqual(api.pickHebbianEdgeAt(50, 3, 8, pickEdges, pickPos, grid, 64), 0);
assert.strictEqual(api.pickHebbianEdgeAt(2, 60, 8, pickEdges, pickPos, grid, 64), 1);
assert.strictEqual(api.pickHebbianEdgeAt(200, 200, 8, pickEdges, pickPos, grid, 64), -1);

// --- 9. XSS escaping + Canvas DOM render (Detail + Macro) + Zero shadowBlur ---
const xssPayload = "<img src=x onerror=alert(1)>";
const xssData = {
  ok: true,
  nodes: [
    { id: "card:EPIC_099_XSS/S1-01", kind: "decision", epic_id: "EPIC_099_XSS", card_id: xssPayload, title: "<script>alert(1)</script>", status: "open", degree: 2, max_boost: 1.8 },
    { id: "card:EPIC_100_XSS/S1-02", kind: "card", epic_id: "EPIC_100_XSS", card_id: "S1-02", title: "\"><svg/onload=alert(1)>", status: "done", degree: 2, max_boost: 1.0 },
  ],
  edges: [
    { from: "card:EPIC_099_XSS/S1-01", to: "card:EPIC_100_XSS/S1-02", rel: "decisions", base_weight: 0.7, effective_weight: 1.2, hebbian_boost: 1.8, reinforced: true, source: "recall", organic_hits: 3, is_live_recall: true, cross_epic: true, symmetric: false },
  ],
  stats: {
    total_nodes: 2,
    total_edges: 1,
    epics: ["EPIC_099_XSS", "EPIC_100_XSS"],
    reinforced_edges: 1,
    live_reinforced_edges: 1,
    backfill_reinforced_edges: 0,
    top_shared_paths: [
      { path: "src/<script>bad.py", epic_count: 2, card_count: 2, epics: ["EPIC_099_XSS", "EPIC_100_XSS"], sample_node_ids: ["card:EPIC_099_XSS/S1-01"] },
    ],
  },
};

const host = makeFakeElement("div");
const canvasEl = makeFakeElement("canvas");
canvasEl.getContext = () => makeMockCanvasCtx();
const stageEl = makeFakeElement("div");
const liveEl = makeFakeElement("div");
byId.set("hebbianCanvas", canvasEl);
byId.set("hebbianStage", stageEl);
byId.set("hebbianA11yLive", liveEl);

st.hebbianData = xssData;
st.hebbianRepo = "test-repo";
st.hebbianLoading = false;
st.hebbianError = "";
st.hebbianViewMode = "detail";
st.hebbianLens = "semantic";
st.hebbianEpic = "all";
api.renderHebbianGraph(host, { skipFetch: true });

assert.ok(host.innerHTML.includes('id="hebbianCanvas"'), "must render canvas");
assert.ok(!host.innerHTML.includes('id="hebbianSvg"'), "must not render legacy SVG");
assert.ok(host.innerHTML.includes('id="hebbianA11yLive"'), "must render aria-live region");
assert.ok(host.innerHTML.includes('tabindex="0"'), "stage must be keyboard-focusable");
assert.ok(host.innerHTML.includes('class="pill pill-mono bidi-iso" dir="ltr"'), "sidebar IDs must have RTL bidi isolation");
assert.ok(!host.innerHTML.includes("<script>alert(1)</script>"), "raw script tag leaked");
assert.ok(!host.innerHTML.includes("<img src=x onerror=alert(1)>"), "raw img tag leaked");
assert.ok(!host.innerHTML.includes("<svg/onload=alert(1)>"), "raw svg tag leaked");
assert.ok(!host.innerHTML.includes("src/<script>bad.py"), "raw path script leaked");
assert.ok(host.innerHTML.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
assert.ok(host.innerHTML.includes("&lt;img src=x"));
assert.ok(host.innerHTML.includes("src/&lt;script&gt;bad.py"));
assert.strictEqual(canvasOps.shadowBlurMax, 0, "canvas must not use shadowBlur");

// Macro view canvas render
st.hebbianData = sampleData;
st.hebbianViewMode = "macro";
api.renderHebbianGraph(host, { skipFetch: true });
assert.ok(host.innerHTML.includes('data-heb-view="macro" aria-pressed="true"'));
assert.ok(canvasOps.strokeCalls > 0);

// Large detail view (>500 edges) keeps shadowBlur == 0
canvasOps.shadowBlurMax = 0;
st.hebbianViewMode = "detail";
st.hebbianLens = "full";
st.hebbianEdgeLimit = 0;
api.renderHebbianGraph(host, { skipFetch: true });
assert.strictEqual(canvasOps.shadowBlurMax, 0, "shadowBlur must stay 0 on >500 edges");

// Keyboard navigation: ], Enter, Backspace, Escape
stageEl.dispatchEvent({ type: "keydown", key: "]", preventDefault() {} });
assert.strictEqual(st.hebbianFocusedIndex, 0);
stageEl.dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} });
assert.ok(st.hebbianSelectedNodeId, "Enter must select focused node");
st.hebbianEpic = "EPIC_061_ALP";
st.hebbianFromMacro = true;
stageEl.dispatchEvent({ type: "keydown", key: "Backspace", preventDefault() {} });
assert.strictEqual(st.hebbianEpic, "all");
assert.strictEqual(st.hebbianViewMode, "macro");

// --- 10. captureActiveTabPngBlob composites #hebbianCanvas over --bg-surface ---
(async () => {
  st.tab = "graphs";
  st.graphsMode = "hebbian";
  canvasOps.fillRects.length = 0;
  canvasOps.drawImages = 0;
  const blob = await api.captureActiveTabPngBlob({ fullGraph: false });
  assert.strictEqual(blob.type, "image/png");
  assert.strictEqual(canvasOps.fillRects.length, 1);
  assert.strictEqual(canvasOps.fillRects[0].fill, "#111827");
  assert.strictEqual(canvasOps.drawImages, 1);
  console.log("ALL_HEBBIAN_UI_CANVAS_TESTS_PASS");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-"],
        input=js_script,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "ALL_HEBBIAN_UI_CANVAS_TESTS_PASS" in proc.stdout
