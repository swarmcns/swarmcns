"""Tests for EPIC_067_LNS/S2-02:
- Built-in Mission Lenses: Universal Frontier Strip & Lean Proof/Verification Tree
  (`framework/site_assets/lens_lean.js`)
- Zero DOM HTML sinks, zero CDN URLs, RTL/Light/Dark hygiene, safeUrl allowlist
- Both `problem_solving` and `delivery` Frontier Strip modes via Node mock DOM
- Lean Import-Depth Scrubber (sqrt scaling, stacked states incl. not_loaded, keyboard + pointer)
- 10,000-node synthetic Lean layout, spatial-hash hit-testing & HiDPI Canvas frame budget (<100ms)
- Inspector Drawer (signature, summary, dual readings, Imports/Used by jump, epistemic badge,
  competing races, Negative Memory, XSS-safe text, writable Promote Gap to Card callback)
- Auto-registration with `window.CnsMissionLenses` & async fetchLens lifecycle
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LENS_JS = ROOT / "framework" / "site_assets" / "lens_lean.js"

_MOCK_DOM_PREAMBLE = r"""
function makeClassList(node) {
  const set = new Set();
  return {
    add(...cls) { cls.forEach((c) => { if (c) set.add(c); }); sync(); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); sync(); },
    toggle(c, force) {
      if (force === true) set.add(c);
      else if (force === false) set.delete(c);
      else if (set.has(c)) set.delete(c);
      else set.add(c);
      sync();
    },
    contains(c) { return set.has(c); },
    _set: set,
  };
  function sync() { node._className = Array.from(set).join(" "); }
}

function makeMockCanvasCtx() {
  const stats = { clears: 0, arcs: 0, rects: 0, fills: 0, strokes: 0, texts: 0, transforms: 0 };
  return {
    _stats: stats,
    lineWidth: 1,
    strokeStyle: "",
    fillStyle: "",
    font: "",
    textBaseline: "",
    save() {},
    restore() {},
    clearRect() { stats.clears += 1; },
    translate() {},
    scale() {},
    setTransform() { stats.transforms += 1; },
    beginPath() {},
    moveTo() {},
    lineTo() {},
    arc() { stats.arcs += 1; },
    rect() { stats.rects += 1; },
    fill() { stats.fills += 1; },
    stroke() { stats.strokes += 1; },
    fillText() { stats.texts += 1; },
  };
}

function makeElement(tag, ownerDoc, isSvg) {
  const attrs = {};
  const listeners = {};
  const node = {
    tagName: String(tag).toUpperCase(),
    isSvg: Boolean(isSvg),
    ownerDocument: ownerDoc,
    childNodes: [],
    parentNode: null,
    style: {},
    type: "",
    width: 0,
    height: 0,
    _text: "",
    _className: "",
    _focused: false,
    _canvasCtx: null,
    get className() { return this._className; },
    set className(v) {
      this._className = String(v || "");
      this.classList._set.clear();
      this._className.split(/\s+/).filter(Boolean).forEach((c) => this.classList._set.add(c));
    },
    get textContent() {
      if (this.childNodes.length) {
        return this.childNodes.map((c) => c.textContent).join("");
      }
      return this._text;
    },
    set textContent(v) {
      this.childNodes = [];
      this._text = String(v === null || v === undefined ? "" : v);
    },
    get firstChild() { return this.childNodes[0] || null; },
    appendChild(child) {
      if (!child) return child;
      child.parentNode = this;
      this.childNodes.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.childNodes.indexOf(child);
      if (idx >= 0) this.childNodes.splice(idx, 1);
      if (child) child.parentNode = null;
      return child;
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    addEventListener(type, fn) {
      if (!listeners[type]) listeners[type] = [];
      listeners[type].push(fn);
    },
    dispatchEvent(ev) {
      const e = Object.assign({ preventDefault() { this.defaultPrevented = true; }, defaultPrevented: false }, ev);
      (listeners[e.type] || []).forEach((fn) => fn(e));
      return e;
    },
    click() { return this.dispatchEvent({ type: "click", clientX: 0, clientY: 0 }); },
    focus() { this._focused = true; },
    getBoundingClientRect() { return this._rect || { left: 0, top: 0, width: 760, height: 140 }; },
    getContext(kind) {
      if (kind === "2d") {
        if (!this._canvasCtx) this._canvasCtx = makeMockCanvasCtx();
        return this._canvasCtx;
      }
      return null;
    },
    querySelectorAll(sel) {
      const out = [];
      const clsMatch = sel.startsWith(".") ? sel.slice(1) : null;
      (function walk(cur) {
        for (const ch of cur.childNodes) {
          if (clsMatch && ch.classList && ch.classList.contains(clsMatch)) out.push(ch);
          else if (!clsMatch && ch.tagName && ch.tagName.toLowerCase() === sel.toLowerCase()) out.push(ch);
          walk(ch);
        }
      })(this);
      return out;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    _attrs: attrs,
  };
  node.classList = makeClassList(node);
  return node;
}

function makeMockDocument() {
  const doc = {
    createElement(tag) { return makeElement(tag, doc, false); },
    createElementNS(_ns, tag) { return makeElement(tag, doc, true); },
    createTextNode(txt) {
      return {
        nodeType: 3,
        textContent: String(txt || ""),
        childNodes: [],
      };
    },
    querySelector(sel) {
      const m = /^style\[(.+)\]$/.exec(sel);
      if (m) {
        return doc.head.childNodes.find((n) => n.tagName === "STYLE" && n.getAttribute(m[1]) !== null) || null;
      }
      return doc.body.querySelector(sel);
    },
  };
  doc.head = makeElement("head", doc, false);
  doc.body = makeElement("body", doc, false);
  return doc;
}

function collectText(node) {
  if (!node) return "";
  if (node.nodeType === 3) return node.textContent;
  if (node.childNodes && node.childNodes.length) {
    return node.childNodes.map(collectText).join(" ");
  }
  return node._text || "";
}
"""


def _run_node(js_body: str) -> dict:
    node_bin = shutil.which("node")
    assert node_bin, "node binary is required to run lens_lean.js tests"
    wrapped = _MOCK_DOM_PREAMBLE + "\n" + js_body
    res = subprocess.run([node_bin, "-e", wrapped], capture_output=True, text=True, check=True)
    return json.loads(res.stdout.strip())


def test_syntax_zero_dom_sinks_and_security_invariants() -> None:
    assert LENS_JS.is_file()
    node_bin = shutil.which("node")
    assert node_bin, "node binary is required"
    subprocess.run([node_bin, "--check", str(LENS_JS)], check=True, capture_output=True, text=True)

    src = LENS_JS.read_text(encoding="utf-8")
    # Zero DOM HTML injection sinks / dynamic eval
    assert not re.search(r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write(?:ln)?)\b", src)
    assert not re.search(r"\beval\s*\(|new\s+Function\s*\(", src)
    assert not re.search(r"</script\b", src, re.IGNORECASE)
    assert not re.search(r"\bon(?:click|load|error|mouseover|pointerdown)\s*=", src, re.IGNORECASE)
    # Zero external / CDN URLs (only standard W3C SVG namespace URI is permitted)
    urls = re.findall(r"https?://[^\s'\"`)]+", src, re.IGNORECASE)
    assert all(u == "http://www.w3.org/2000/svg" for u in urls), f"Unexpected URLs in lens_lean.js: {urls}"
    # Required architectural markers
    assert "window.CnsMissionLenses" in src or "rootScope.CnsMissionLenses" in src
    assert "not_loaded" in src
    assert "border-inline-start" in src
    assert "padding-inline-start" in src

    # Validate safeUrl and key namespacing via Node
    out = _run_node(
        f"""
const api = require({json.dumps(str(LENS_JS))});
const blocked = [
  api.safeUrl("javascript:alert(1)"),
  api.safeUrl("data:text/html,<script>x</script>"),
  api.safeUrl("file:///etc/passwd"),
  api.safeUrl("//evil.example/a"),
  api.safeUrl("/ok\\nnewline"),
];
const allowed = [
  api.safeUrl("/api/lens/lean-proof"),
  api.safeUrl("#card/EPIC_067/S2-02"),
  api.safeUrl("https://hub.swarmcns.ai/s/demo"),
  api.safeUrl("./local/receipt.json"),
];
const badKeys = api.NEW_I18N_KEYS.filter(
  (k) => !(k.startsWith("mission.frontier.") || k.startsWith("mission.lean."))
);
console.log(JSON.stringify({{
  blocked,
  allowed,
  badKeys,
  keyCount: api.NEW_I18N_KEYS.length,
  states: api.STATE_ORDER,
}}));
"""
    )
    assert out["blocked"] == ["", "", "", "", ""]
    assert out["allowed"] == [
        "/api/lens/lean-proof",
        "#card/EPIC_067/S2-02",
        "https://hub.swarmcns.ai/s/demo",
        "./local/receipt.json",
    ]
    assert out["badKeys"] == []
    assert out["keyCount"] >= 45
    assert "not_loaded" in out["states"]


def test_frontier_strip_problem_solving_and_delivery_modes() -> None:
    out = _run_node(
        f"""
const api = require({json.dumps(str(LENS_JS))});
const doc = makeMockDocument();
const usedKeys = new Set();
const t = (k, vars) => {{
  usedKeys.add(k);
  if (k === "mission.frontier.mode_delivery") return "TRANSLATED_DELIVERY_MODE";
  return k;
}};

// 1. Problem-solving mode
const psHost = doc.createElement("div");
const promoted = [];
const clickedCards = [];
api.renderFrontierStrip(psHost, {{
  t,
  dir: "ltr",
  writable: true,
  onPromoteGap: (g) => promoted.push(g.node_id),
  onSelectCard: (url) => clickedCards.push(url),
  frontier: {{
    frontier_mode: "problem_solving",
    counts: {{ total: 20, solved: 10, testing: 3, ready: 3, stuck: 2, backtracked: 2, blocked: 0 }},
    epistemic_counts: {{ kernel: 8, roundtrip: 1, agreement: 1, claim: 10 }},
    attempt_honesty: {{ total_attempts: 25, passed_attempts: 10, failed_attempts: 11, discarded_attempts: 4, active_races: 4 }},
    sparkline: [{{ solved: 1 }}, {{ solved: 4 }}, {{ solved: 7 }}, {{ solved: 10 }}],
    lenses: [
      {{
        lens_id: "lean-proof",
        counts: {{ total: 12, solved: 8 }},
        epistemic_counts: {{ kernel: 8, roundtrip: 0, agreement: 0, claim: 4 }},
        attribution: "gemini-4-neon",
        winning_receipt_url: "https://hub.swarmcns.ai/r/win1",
      }},
      {{
        lens_id: "experiments-search",
        counts: {{ total: 8, solved: 2 }},
        best_metric: "0.941 F1",
        epistemic_counts: {{ kernel: 0, roundtrip: 1, agreement: 1, claim: 6 }},
        href: "/api/lens/experiments-search",
      }},
    ],
    gap_ledger: [
      {{ node_id: "lean:HardLemma", title: "HardLemma", error_signature: "simp timeout", epic: "E1", card_id: "C1" }},
    ],
  }},
}});

const promoteBtns = psHost.querySelectorAll(".cns-ml-btn-promote");
promoteBtns[0].click();
const psLinks = psHost.querySelectorAll("a");
psLinks[0].click();

// 2. Delivery mode (read-only, RTL)
const delHost = doc.createElement("div");
api.renderFrontierStrip(delHost, {{
  t,
  dir: "rtl",
  writable: false,
  frontier: {{
    frontier_mode: "delivery",
    counts: {{ total: 10, solved: 7, testing: 2, ready: 1, stuck: 0, backtracked: 0, blocked: 0 }},
    epistemic_counts: {{ kernel: 6, roundtrip: 1, agreement: 0, claim: 3 }},
    attempt_honesty: {{ total_attempts: 9, passed_attempts: 7, active_races: 0 }},
    sparkline: [{{ solved: 2 }}, {{ solved: 5 }}, {{ solved: 7 }}],
    lenses: [
      {{
        lens_id: "delivery",
        counts: {{ total: 10, solved: 7 }},
        epistemic_counts: {{ kernel: 6, roundtrip: 1, agreement: 0, claim: 3 }},
        href: "#card/EPIC_067/S2-01",
      }},
    ],
    gap_ledger: [{{ node_id: "delivery:E1/C9", title: "Blocked card" }}],
  }},
}});

console.log(JSON.stringify({{
  psMode: psHost.querySelector("section").getAttribute("data-cns-frontier-mode"),
  psText: collectText(psHost),
  psKpiCount: psHost.querySelectorAll(".cns-ml-kpi").length,
  psPolylines: psHost.querySelectorAll("polyline").length,
  psLinkHref: psLinks[0].getAttribute("href"),
  promoted,
  clickedCards,
  delMode: delHost.querySelector("section").getAttribute("data-cns-frontier-mode"),
  delDir: delHost.querySelector("section").getAttribute("dir"),
  delText: collectText(delHost),
  delPromoteBtns: delHost.querySelectorAll(".cns-ml-btn-promote").length,
  usedKeysCount: usedKeys.size,
  hasStyleTag: Boolean(doc.querySelector("style[data-cns-lean-lens-styles]")),
}}));
"""
    )
    assert out["psMode"] == "problem_solving"
    assert out["psKpiCount"] == 5
    assert out["psPolylines"] == 2
    assert "10 / 25" in out["psText"]
    assert "3 / 4" in out["psText"]
    assert "67% proved" in out["psText"]
    assert "Best: 0.941 F1" in out["psText"]
    assert "Backtracked (DEAD_END)" in out["psText"]
    assert out["psLinkHref"] == "https://hub.swarmcns.ai/r/win1"
    assert out["promoted"] == ["lean:HardLemma"]
    assert out["clickedCards"] == ["https://hub.swarmcns.ai/r/win1"]
    assert out["delMode"] == "delivery"
    assert out["delDir"] == "rtl"
    assert "TRANSLATED_DELIVERY_MODE" in out["delText"]
    assert "Completed" in out["delText"]
    assert "Rewound" in out["delText"]
    assert "70% verified" in out["delText"]
    assert out["delPromoteBtns"] == 0  # read-only hides Promote Gap
    assert out["usedKeysCount"] >= 15
    assert out["hasStyleTag"] is True


def test_lean_depth_scrubber_sqrt_scaling_keyboard_and_pointer() -> None:
    out = _run_node(
        f"""
const api = require({json.dumps(str(LENS_JS))});
const doc = makeMockDocument();
const host = doc.createElement("div");

// Build depth 0 (100 nodes), depth 1 (4 nodes), depth 2 (1 node) + pre-seeded not_loaded
const nodes = [];
for (let i = 0; i < 100; i++) {{
  nodes.push({{ node_id: "d0_" + i, title: "Leaf" + i, depth: 0, state: i < 80 ? "solved" : (i < 95 ? "ready" : "not_loaded"), epistemic_mark: "kernel" }});
}}
for (let j = 0; j < 4; j++) {{
  nodes.push({{ node_id: "d1_" + j, title: "Mid" + j, depth: 1, state: j === 0 ? "stuck" : "testing", epistemic_mark: "claim" }});
}}
nodes.push({{ node_id: "d2_main", title: "MainTheorem", depth: 2, state: "backtracked", epistemic_mark: "claim" }});

const handle = api.renderLeanPayload(host, {{ nodes, edges: [] }}, {{ dir: "ltr" }});
const cols = host.querySelectorAll(".cns-ml-hist-col");
const barHeights = cols.map((c) => {{
  const segs = c.querySelectorAll(".cns-ml-hist-seg");
  return segs.reduce((acc, s) => acc + parseInt(s.style.height || "0", 10), 0);
}});

// Keyboard navigation: Home -> depth 0, ArrowRight -> depth 1, End -> depth 2, ArrowLeft -> depth 1
cols[2].dispatchEvent({{ type: "keydown", key: "Home" }});
const afterHome = handle.getState().selectedDepth;
cols[0].dispatchEvent({{ type: "keydown", key: "ArrowRight" }});
const afterRight = handle.getState().selectedDepth;
cols[1].dispatchEvent({{ type: "keydown", key: "End" }});
const afterEnd = handle.getState().selectedDepth;
cols[2].dispatchEvent({{ type: "keydown", key: "ArrowLeft" }});
const afterLeft = handle.getState().selectedDepth;

// Pointer scrub to left edge (depth 0)
const hist = host.querySelector(".cns-ml-hist");
hist._rect = {{ left: 0, top: 0, width: 300, height: 120 }};
hist.dispatchEvent({{ type: "pointerdown", clientX: 10, clientY: 50 }});
const afterPtrDown = handle.getState().selectedDepth;
hist.dispatchEvent({{ type: "pointermove", clientX: 290, clientY: 50 }});
const afterPtrMove = handle.getState().selectedDepth;
hist.dispatchEvent({{ type: "pointerup", clientX: 290, clientY: 50 }});

// Reset to all depths
const allBtn = host.querySelectorAll(".cns-ml-btn")[0];
allBtn.click();
const afterAll = handle.getState().selectedDepth;

// Verify RTL arrow reversal
const rtlHost = doc.createElement("div");
const rtlHandle = api.renderLeanPayload(rtlHost, {{ nodes, edges: [] }}, {{ dir: "rtl" }});
const rtlCols = rtlHost.querySelectorAll(".cns-ml-hist-col");
rtlCols[2].dispatchEvent({{ type: "keydown", key: "ArrowLeft" }});
const rtlAfterLeft = rtlHandle.getState().selectedDepth; // clamped at max=2 in RTL
rtlCols[2].dispatchEvent({{ type: "keydown", key: "ArrowRight" }});
const rtlAfterRight = rtlHandle.getState().selectedDepth; // moves toward depth 1 in RTL

console.log(JSON.stringify({{
  colCount: cols.length,
  barHeights,
  afterHome,
  afterRight,
  afterEnd,
  afterLeft,
  afterPtrDown,
  afterPtrMove,
  afterAll,
  rtlAfterLeft,
  rtlAfterRight,
  hasNotLoadedLegend: collectText(host).includes("Not loaded"),
}}));
"""
    )
    assert out["colCount"] == 3
    h0, h1, h2 = out["barHeights"]
    # sqrt(100) / sqrt(1) = 10x, NOT 100x — mid bar (sqrt(4)=2) is ~20% of depth 0 bar!
    assert h0 >= 90
    assert 15 <= h1 <= 26
    assert 6 <= h2 <= 14
    assert out["afterHome"] == 0
    assert out["afterRight"] == 1
    assert out["afterEnd"] == 2
    assert out["afterLeft"] == 1
    assert out["afterPtrDown"] == 0
    assert out["afterPtrMove"] == 2
    assert out["afterAll"] is None
    assert out["rtlAfterLeft"] == 2
    assert out["rtlAfterRight"] == 1
    assert out["hasNotLoadedLegend"] is True


def test_lean_10k_nodes_layout_render_and_spatial_hash_under_100ms() -> None:
    out = _run_node(
        f"""
const api = require({json.dumps(str(LENS_JS))});
const N = 10000;
const DEPTHS = 25;
const nodes = new Array(N);
const edges = [];
const states = ["solved", "testing", "ready", "stuck", "backtracked", "blocked", "not_loaded"];
for (let i = 0; i < N; i++) {{
  const d = i % DEPTHS;
  const st = states[i % states.length];
  nodes[i] = {{
    node_id: "lean:M" + d + ".thm_" + i,
    title: "thm_" + i,
    depth: d,
    state: st,
    epistemic_mark: st === "solved" ? "kernel" : "claim",
    attempts: {{ active_races: i % 50 === 0 ? 2 : 0 }},
  }};
  if (d > 0 && i >= DEPTHS) {{
    edges.push({{ from: nodes[i].node_id, to: nodes[i - 1].node_id, rel: "imports" }});
  }}
}}

const t0 = performance.now();
const idx = api.buildLeanIndex({{ nodes, edges }});
const t1 = performance.now();
const layout = api.computeTreeLayout(idx.nodes);
const t2 = performance.now();
const ctx = makeMockCanvasCtx();
const view = {{ width: 960, height: 540, zoom: 0.45, panX: 40, panY: 20 }};
const drawnEdges = api.renderTreeToCanvas(ctx, layout, idx.edges, view, nodes[500].node_id, null);
const t3 = performance.now();

// 100 spatial hash hit-tests across real coordinates
let hits = 0;
for (let q = 0; q < 100; q++) {{
  const target = q * 97;
  const got = api.hitTestSpatialHash(layout, layout.xs[target], layout.ys[target], 10);
  if (got === target) hits += 1;
}}
const miss = api.hitTestSpatialHash(layout, -9999, -9999, 10);
const t4 = performance.now();

console.log(JSON.stringify({{
  nodeCount: idx.nodes.length,
  edgeCount: idx.edges.length,
  binCount: idx.depthBins.length,
  indexMs: +(t1 - t0).toFixed(2),
  layoutMs: +(t2 - t1).toFixed(2),
  renderMs: +(t3 - t2).toFixed(2),
  hitTest100Ms: +(t4 - t3).toFixed(2),
  drawnEdges,
  fillCalls: ctx._stats.fills,
  hits,
  miss,
}}));
"""
    )
    assert out["nodeCount"] == 10000
    assert out["binCount"] == 25
    assert out["renderMs"] < 100.0, f"10K canvas render exceeded 100ms frame budget: {out['renderMs']}ms"
    assert out["layoutMs"] < 500.0, f"10K layout unexpectedly slow: {out['layoutMs']}ms"
    assert out["fillCalls"] <= 8  # Batched per state color, NOT 10,000 individual fill() calls!
    assert out["hits"] == 100
    assert out["miss"] == -1


def test_lean_inspector_drawer_races_negative_memory_xss_and_promote_gap() -> None:
    out = _run_node(
        f"""
const api = require({json.dumps(str(LENS_JS))});
const doc = makeMockDocument();
const host = doc.createElement("div");
const promoted = [];
const payload = {{
  nodes: [
    {{
      node_id: "lean:Base.Helper",
      title: "Base.Helper",
      depth: 0,
      state: "solved",
      epistemic_mark: "kernel",
      meta: {{ signature: "theorem Base.Helper : True", file: "Base.lean" }},
    }},
    {{
      node_id: "lean:Target.Hard",
      title: "Target.Hard",
      depth: 1,
      state: "stuck",
      epistemic_mark: "roundtrip",
      epic: "EPIC_067",
      card_id: "S2-02",
      parents: ["lean:Base.Helper"],
      relations: [{{ type: "imports", target: "lean:Base.Helper" }}],
      attempts: {{ total: 5, passed: 0, failed: 4, discarded: 1, active_races: 2 }},
      models_tried: ["gemini-4-neon", "claude-opus"],
      error_signature: "<script>alert(1)</script> tactic timeout",
      negative_memory: ["linarith failed on nonlinear goal", "omega out of scope"],
      meta: {{
        signature: "theorem Target.Hard (n : Nat) : n = n",
        summary: "Plain English summary for Target.Hard",
        dual_readings: ["Reading A", "Reading B"],
        file: "Target.lean",
        races: [{{ model: "gemini-4-neon", status: "running", summary: "Trying induction" }}],
      }},
    }},
    {{
      node_id: "lean:Main.Top",
      title: "Main.Top",
      depth: 2,
      state: "ready",
      epistemic_mark: "claim",
      parents: ["lean:Target.Hard"],
    }},
  ],
  edges: [
    {{ from: "lean:Target.Hard", to: "lean:Base.Helper", rel: "imports" }},
    {{ from: "lean:Main.Top", to: "lean:Target.Hard", rel: "imports" }},
  ],
  gap_ledger: [{{ node_id: "lean:Target.Hard" }}],
}};

const handle = api.renderLeanPayload(host, payload, {{
  writable: true,
  onPromoteGap: (g) => promoted.push(g),
}});
handle.selectNode("lean:Target.Hard");
const drawer = host.querySelector(".cns-ml-drawer");
const drawerText = collectText(drawer);
const scriptTags = drawer.querySelectorAll("script").length;

// Click Promote Gap to Card
const promoteBtn = drawer.querySelector(".cns-ml-btn-promote");
promoteBtn.click();

// Click Imports jump button ("Base.Helper")
const relBtns = drawer.querySelectorAll(".cns-ml-rel-btn");
relBtns[0].click();
const jumpedTo = handle.getState().selectedNodeId;

// Read-only mode must NOT render Promote Gap button
const roHost = doc.createElement("div");
const roHandle = api.renderLeanPayload(roHost, payload, {{ writable: false }});
roHandle.selectNode("lean:Target.Hard");
const roPromoteCount = roHost.querySelectorAll(".cns-ml-btn-promote").length;

console.log(JSON.stringify({{
  drawerText,
  scriptTags,
  promoted,
  jumpedTo,
  roPromoteCount,
  relBtnLabels: relBtns.map((b) => b.textContent),
}}));
"""
    )
    txt = out["drawerText"]
    assert "theorem Target.Hard (n : Nat) : n = n" in txt
    assert "Plain English summary for Target.Hard" in txt
    assert "Reading A" in txt and "Reading B" in txt
    assert "roundtrip" in txt and "\u2713" in txt
    assert "race:2" in txt
    assert "Trying induction" in txt
    assert "linarith failed on nonlinear goal" in txt
    assert "omega out of scope" in txt
    assert "gemini-4-neon, claude-opus" in txt
    assert "<script>alert(1)</script> tactic timeout" in txt  # escaped as plain text
    assert out["scriptTags"] == 0  # zero DOM injection!
    assert out["relBtnLabels"] == ["Base.Helper", "Main.Top"]
    assert out["jumpedTo"] == "lean:Base.Helper"
    assert len(out["promoted"]) == 1
    assert out["promoted"][0]["node_id"] == "lean:Target.Hard"
    assert out["promoted"][0]["failed_attempts"] == 4
    assert out["promoted"][0]["promotable_to_card"] is True
    assert out["roPromoteCount"] == 0


def test_auto_registration_and_async_fetch_lifecycle() -> None:
    out = _run_node(
        f"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync({json.dumps(str(LENS_JS))}, "utf8");
const registered = [];
const sandbox = {{
  window: {{
    CnsMissionLenses: {{
      register(spec) {{ registered.push({{ id: spec.id, labelKey: spec.labelKey, order: spec.order, hasRender: typeof spec.render === "function" }}); return true; }},
    }},
  }},
  console,
  Promise,
}};
sandbox.globalThis = sandbox.window;
vm.runInNewContext(code, sandbox);

// Async fetchLens path + error path
const doc = makeMockDocument();
const host = doc.createElement("div");
const api = sandbox.window.CnsMissionLeanLens;
api.renderLeanLens(host, {{
  fetchLens: () => Promise.resolve({{ nodes: [{{ node_id: "lean:A", title: "LemmaA", depth: 0, state: "solved", epistemic_mark: "kernel" }}], edges: [] }}),
}});

setTimeout(() => {{
  const loadedText = collectText(host);
  api.clearCache();
  const errHost = doc.createElement("div");
  api.renderLeanLens(errHost, {{
    fetchLens: () => Promise.reject(new Error("boom-503")),
  }});
  setTimeout(() => {{
    console.log(JSON.stringify({{
      registered,
      loadedText,
      errText: collectText(errHost),
    }}));
  }}, 10);
}}, 10);
"""
    )
    assert out["registered"] == [
        {"id": "frontier", "labelKey": "mission.frontier.tab_label", "order": 10, "hasRender": True},
        {"id": "lean-proof", "labelKey": "mission.lean.tab_label", "order": 20, "hasRender": True},
    ]
    assert "LemmaA" in out["loadedText"]
    assert "boom-503" in out["errText"]


def test_multirepo_lens_api_scoped_cache_and_live_pulsing() -> None:
    out = _run_node(
        f"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync({json.dumps(str(LENS_JS))}, "utf8");
const fetchedUrls = [];
const sandbox = {{
  window: {{
    __EOS_RUNTIME__: {{ lens_api: "/r/repo-a/api/lens" }},
  }},
  fetch: (url) => {{
    fetchedUrls.push(url);
    const label = url.includes("repo-b") ? "LemmaRepoB" : "LemmaRepoA";
    return Promise.resolve({{
      ok: true,
      json: () => Promise.resolve({{
        nodes: [
          {{ node_id: "lean:L1", title: label, depth: 0, state: "testing", epistemic_mark: "claim" }},
          {{ node_id: "lean:L2", title: label + "Race", depth: 1, state: "ready", epistemic_mark: "claim", attempts: {{ active_races: 2 }} }},
        ],
        edges: [],
        namespace_clusters: [
          {{ cluster_id: "NS.Active", label: "NS.Active", total: 2, solved: 0, testing: 1, ready: 1, stuck: 0, backtracked: 0, blocked: 0, depth_min: 0, depth_max: 1 }},
          {{ cluster_id: "NS.Idle", label: "NS.Idle", total: 1, solved: 1, testing: 0, ready: 0, stuck: 0, backtracked: 0, blocked: 0, depth_min: 0, depth_max: 0 }},
        ],
      }}),
    }});
  }},
  console,
  Promise,
}};
sandbox.globalThis = sandbox.window;
sandbox.fetch = sandbox.fetch;
vm.runInNewContext(code, sandbox);

const api = sandbox.window.CnsMissionLeanLens;
const doc = makeMockDocument();
const hostA = doc.createElement("div");
api.renderLeanLens(hostA, {{}});

setTimeout(() => {{
  const textA = collectText(hostA);
  // Switch repo prefix — must NOT serve cached repo-a payload
  const hostB = doc.createElement("div");
  api.renderLeanLens(hostB, {{ lensApi: "/r/repo-b/api/lens" }});
  setTimeout(() => {{
    const textB = collectText(hostB);
    const liveClusterCount = hostB.querySelectorAll(".cns-ml-cluster-card").filter((e) => e.getAttribute("data-live-active") === "true").length;
    const liveHistCount = hostB.querySelectorAll(".cns-ml-hist-col").filter((e) => e.getAttribute("data-live-active") === "true").length;
    const liveNodeCount = hostB.querySelectorAll(".cns-ml-node-btn").filter((e) => e.getAttribute("data-live-active") === "true").length;

    // Verify renderTreeToCanvas emits pulse ring stroke when pulsePhase is provided
    const strokeCalls = [];
    const mockCtx = {{
      clearRect() {{}}, save() {{}}, restore() {{}}, translate() {{}}, scale() {{}},
      beginPath() {{}}, moveTo() {{}}, arc() {{}}, rect() {{}}, fill() {{}},
      stroke() {{ strokeCalls.push(this.strokeStyle); }},
      fillText() {{}}, closePath() {{}}, bezierCurveTo() {{}}, lineTo() {{}}, setTransform() {{}},
      measureText(t) {{ return {{ width: String(t).length * 7 }}; }},
    }};
    const layout = api.computeTreeLayout([
      {{ node_id: "n1", title: "T1", depth: 0, state: "testing" }},
      {{ node_id: "n2", title: "T2", depth: 1, state: "ready", attempts: {{ active_races: 1 }} }},
    ]);
    api.renderTreeToCanvas(mockCtx, layout, [], {{ width: 400, height: 300, zoom: 1, panX: 0, panY: 0, pulsePhase: 0.25 }}, null, null);
    console.log(JSON.stringify({{
      fetchedUrls,
      hasRepoA: textA.includes("LemmaRepoA"),
      hasRepoB: textB.includes("LemmaRepoB"),
      hasStaleAInB: textB.includes("LemmaRepoA"),
      liveClusterCount,
      liveHistCount,
      liveNodeCount,
      strokeCallCount: strokeCalls.length,
    }}));
  }}, 15);
}}, 15);
"""
    )
    assert out["fetchedUrls"] == [
        "/r/repo-a/api/lens/lean-proof?limit=2000",
        "/r/repo-b/api/lens/lean-proof?limit=2000",
    ]
    assert out["hasRepoA"] is True
    assert out["hasRepoB"] is True
    assert out["hasStaleAInB"] is False
    assert out["liveClusterCount"] == 1
    assert out["liveHistCount"] == 1
    assert out["liveNodeCount"] == 2
    assert out["strokeCallCount"] >= 2
