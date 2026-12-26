"""Node-powered unit tests for EPIC_064_WTR (S1-06) Hebbian Canvas UX polish:
1. P0 CSS light-dark() / nested var() resolution & live theme/system redraw
2. P1 Macro Cross-epic only filter, Edge limit priority cap & aligned KPIs
3. P1 Pop-open mode-aware Key / Legend popover (closed by default, Esc/click-outside)
4. P2 Macro super-node collision separation (>= rA + rB + 26px) & isolated outer halo ring
"""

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


def _run_node(script: str) -> str:
    node = _require_node()
    proc = subprocess.run(
        [node, "-"],
        input=script,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return proc.stdout


def test_app_js_syntax_and_legend_css() -> None:
    node = _require_node()
    chk = subprocess.run([node, "--check", str(APP_JS)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, f"node --check failed:\n{chk.stderr}"

    css = STYLES_CSS.read_text(encoding="utf-8")
    assert ".hebbian-legend-popover" in css
    assert ".hebbian-legend-popover[hidden]" in css
    assert "inset-inline-end:" in css
    assert '[dir="rtl"] .hebbian-leg-line.is-live' in css


def test_p0_light_dark_resolution_and_theme_redraw() -> None:
    js = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

function makeFakeElement(tag = "div") {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  const children = [];
  const el = {
    tagName: String(tag).toUpperCase(),
    id: "",
    innerHTML: "",
    textContent: "",
    value: "",
    content: "",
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
      (listeners.get(ev.type) || []).forEach((fn) => fn(ev));
    },
    getBoundingClientRect() { return { left: 0, top: 0, width: 960, height: 560 }; },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    appendChild(c) { children.push(c); return c; },
    insertBefore(c) { children.unshift(c); return c; },
    remove() {},
    cloneNode() { return makeFakeElement(tag); },
    contains(t) { return t === el; },
    focus() {},
    setPointerCapture() {},
    releasePointerCapture() {},
    getContext() { return null; },
    toBlob(cb, mime) { cb({ type: mime || "image/png", size: 64 }); },
    get attributes() {
      return Array.from(attrs.entries()).map(([name, value]) => ({
        name,
        get value() { return attrs.get(name); },
        set value(v) { attrs.set(name, String(v)); },
      }));
    },
    nodeType: 1,
    firstChild: null,
    nextSibling: null,
  };
  return el;
}

const cssProps = {
  "--bg-page-light": "#f4f6fa",
  "--bg-page-dark": "#0b101b",
  "--bg-surface-light": "#ffffff",
  "--bg-surface-dark": "#121928",
  "--bg-elevated-light": "#f8fafc",
  "--bg-elevated-dark": "#182235",
  "--bg-subtle-light": "#eef2f7",
  "--bg-subtle-dark": "#1f2b42",
  "--text-primary-light": "#0f172a",
  "--text-primary-dark": "#f1f5f9",
  "--text-secondary-light": "#475569",
  "--text-secondary-dark": "#94a3b8",
  "--text-muted-light": "#64748b",
  "--text-muted-dark": "#7c8ea6",
  "--border-light": "#dce3ee",
  "--border-dark": "#25334d",
  "--border-strong-light": "#cbd5e1",
  "--border-strong-dark": "#36496b",
  "--accent-light": "#2563eb",
  "--accent-dark": "#60a5fa",
  "--bg-page": "light-dark(var(--bg-page-light), var(--bg-page-dark))",
  "--bg-surface": "light-dark(var(--bg-surface-light), var(--bg-surface-dark))",
  "--bg-elevated": "light-dark(var(--bg-elevated-light), var(--bg-elevated-dark))",
  "--bg-subtle": "light-dark(var(--bg-subtle-light), var(--bg-subtle-dark))",
  "--text-primary": "light-dark(var(--text-primary-light), var(--text-primary-dark))",
  "--text-secondary": "light-dark(var(--text-secondary-light), var(--text-secondary-dark))",
  "--text-muted": "light-dark(var(--text-muted-light), var(--text-muted-dark))",
  "--border": "light-dark(var(--border-light), var(--border-dark))",
  "--border-strong": "light-dark(rgba(15, 23, 42, 0.25), rgba(241, 245, 249, 0.30))",
  "--accent": "light-dark( #2563eb , #60a5fa )",
  "--ok": "light-dark(var(--broken-self), var(--broken-self))",
  "--broken-self": "var(--broken-self)",
};

let systemDark = true;
let mqlListeners = [];
const metaEl = makeFakeElement("meta");
metaEl.content = "light dark";
const themeBtns = [
  Object.assign(makeFakeElement("button"), { dataset: { theme: "light" } }),
  Object.assign(makeFakeElement("button"), { dataset: { theme: "dark" } }),
  Object.assign(makeFakeElement("button"), { dataset: { theme: "system" } }),
];

const ctxLog = { fills: [], strokes: [], strokeTexts: [], fillRects: [], drawCount: 0, shadowBlurMax: 0 };
function makeCtx() {
  let _fs = "", _ss = "", _sb = 0;
  return {
    get fillStyle() { return _fs; },
    set fillStyle(v) {
      const s = String(v);
      assert.ok(!/light-dark\(|var\(/i.test(s), `Unparsed fillStyle leaked to Canvas 2D: ${s}`);
      _fs = s;
      ctxLog.fills.push(s);
    },
    get strokeStyle() { return _ss; },
    set strokeStyle(v) {
      const s = String(v);
      assert.ok(!/light-dark\(|var\(/i.test(s), `Unparsed strokeStyle leaked to Canvas 2D: ${s}`);
      _ss = s;
      ctxLog.strokes.push(s);
    },
    get shadowBlur() { return _sb; },
    set shadowBlur(v) { _sb = Number(v) || 0; ctxLog.shadowBlurMax = Math.max(ctxLog.shadowBlurMax, _sb); },
    lineWidth: 1, globalAlpha: 1, lineCap: "butt", font: "", textAlign: "left", textBaseline: "alphabetic",
    clearRect() { ctxLog.drawCount += 1; },
    fillRect() { ctxLog.fillRects.push(_fs); },
    drawImage() {},
    save() {}, restore() {}, translate() {}, scale() {}, rotate() {}, setTransform() {}, setLineDash() {},
    beginPath() {}, closePath() {}, moveTo() {}, lineTo() {}, quadraticCurveTo() {}, arc() {},
    stroke() {}, fill() {},
    measureText(s) { return { width: String(s || "").length * 6 }; },
    strokeText(txt) { ctxLog.strokeTexts.push({ txt, stroke: _ss }); },
    fillText() {},
  };
}

const byId = new Map();
const docAttrs = new Map();
const docClasses = new Set();
const windowObj = {
  __EOS_SNAPSHOT__: {
    meta: { repo_name: "TestRepo", repo_id: "test-repo", counts: {} },
    streams: [], epics: [], items: [], decisions: [], owner_inbox: [],
    dag: { nodes: [], edges: [] }, knowledge: { nodes: [], edges: [] },
    audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
  },
  __EOS_RUNTIME__: { live_api: "/api/live", recall_api: "/api/recall", recall_graph_api: "/api/recall/graph", writable: false },
  devicePixelRatio: 1,
  location: { hash: "", search: "", pathname: "/", href: "http://127.0.0.1/" },
  history: { replaceState() {}, pushState() {} },
  requestAnimationFrame(fn) { fn(); return 1; },
  cancelAnimationFrame() {},
  addEventListener() {},
  removeEventListener() {},
  matchMedia(query) {
    return {
      media: query,
      get matches() { return systemDark; },
      addEventListener(type, fn) { if (type === "change") mqlListeners.push(fn); },
      removeEventListener(type, fn) { mqlListeners = mqlListeners.filter((f) => f !== fn); },
    };
  },
  getComputedStyle() {
    return {
      colorScheme: metaEl.content === "dark" ? "dark" : metaEl.content === "light" ? "light" : "light dark",
      getPropertyValue(k) { return cssProps[k] || ""; },
    };
  },
};

const documentObj = {
  documentElement: {
    getAttribute(k) { return docAttrs.has(k) ? docAttrs.get(k) : null; },
    setAttribute(k, v) { docAttrs.set(k, String(v)); },
    removeAttribute(k) { docAttrs.delete(k); },
    classList: { contains(c) { return docClasses.has(c); } },
  },
  head: makeFakeElement("head"),
  body: makeFakeElement("body"),
  getElementById(id) {
    if (!byId.has(id)) byId.set(id, makeFakeElement(id === "hebbianCanvas" ? "canvas" : "div"));
    return byId.get(id);
  },
  querySelector(sel) { return sel === 'meta[name="color-scheme"]' ? metaEl : null; },
  querySelectorAll(sel) { return sel === "[data-theme]" ? themeBtns : []; },
  createElement(tag) {
    const el = makeFakeElement(tag);
    if (String(tag).toLowerCase() === "canvas") el.getContext = () => makeCtx();
    return el;
  },
  createElementNS(_ns, tag) { return makeFakeElement(tag); },
  createTextNode(txt) { return { textContent: String(txt || "") }; },
  addEventListener() {},
  removeEventListener() {},
};

const ls = new Map();
const sandbox = {
  module: { exports: {} },
  window: windowObj,
  document: documentObj,
  navigator: { languages: ["en-US"], language: "en-US" },
  HTMLDialogElement: { prototype: { closedBy: "any" } },
  fetch: async () => ({ ok: true, json: async () => ({}) }),
  localStorage: {
    getItem(k) { return ls.has(k) ? ls.get(k) : null; },
    setItem(k, v) { ls.set(k, String(v)); },
    removeItem(k) { ls.delete(k); },
  },
  sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  getComputedStyle: windowObj.getComputedStyle,
  console, setTimeout, clearTimeout, setInterval() { return 1; }, clearInterval() {},
  URL, URLSearchParams, Intl, Date, Math, JSON, Object, Array, String, Number, Boolean, Set, Map, RegExp, Promise, Error,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), sandbox);
const api = sandbox.module.exports;

// 1. Direct light-dark() parser edge cases
assert.strictEqual(api.resolveCssLightDark("light-dark(#fff, #000)", false, {}), "#fff");
assert.strictEqual(api.resolveCssLightDark("light-dark(#fff, #000)", true, {}), "#000");
assert.strictEqual(
  api.resolveCssLightDark("light-dark( rgba(15, 23, 42, 0.12) , rgba(241, 245, 249, 0.28) )", false, {}),
  "rgba(15, 23, 42, 0.12)"
);
assert.strictEqual(
  api.resolveCssLightDark("light-dark( rgba(15, 23, 42, 0.12) , rgba(241, 245, 249, 0.28) )", true, {}),
  "rgba(241, 245, 249, 0.28)"
);
assert.strictEqual(
  api.resolveCssLightDark("light-dark(var(--a, light-dark(#111, #222)), var(--b, #eee))", false, {}),
  "#111"
);
assert.strictEqual(
  api.resolveCssLightDark("light-dark(var(--a, light-dark(#111, #222)), var(--b, #eee))", true, {}),
  "#eee"
);
assert.strictEqual(
  api.resolveCssColorMix("color-mix(in srgb, light-dark(#ffffff, #102030) 50%, #000000)", {}, { isDark: false }),
  "rgb(128, 128, 128)"
);
assert.strictEqual(
  api.resolveCssColorMix("color-mix(in srgb, light-dark(#ffffff, #102030) 50%, #000000)", {}, { isDark: true }),
  "rgb(8, 16, 24)"
);

// 2. Active theme detection precedence (data-theme, classList, meta, matchMedia)
metaEl.content = "light dark";
systemDark = true;
assert.strictEqual(api.detectActiveThemeIsDark(), true);
systemDark = false;
assert.strictEqual(api.detectActiveThemeIsDark(), false);
metaEl.content = "dark";
assert.strictEqual(api.detectActiveThemeIsDark(), true);
metaEl.content = "light";
systemDark = true;
assert.strictEqual(api.detectActiveThemeIsDark(), false);
docAttrs.set("data-theme", "dark");
assert.strictEqual(api.detectActiveThemeIsDark(), true);
docAttrs.delete("data-theme");
docClasses.add("dark");
assert.strictEqual(api.detectActiveThemeIsDark(), true);
docClasses.clear();

// 3. resolveThemeVarsMap resolves every token cleanly + fails safe on circular var
metaEl.content = "dark";
const darkVars = api.resolveThemeVarsMap();
assert.strictEqual(darkVars["--bg-surface"], "#121928");
assert.strictEqual(darkVars["--bg-elevated"], "#182235");
assert.strictEqual(darkVars["--text-primary"], "#f1f5f9");
assert.strictEqual(darkVars["--border-strong"], "rgba(241, 245, 249, 0.30)");
assert.strictEqual(darkVars["--accent"], "#60a5fa");
assert.strictEqual(darkVars["--ok"], "#34d399", "circular unresolved token must fall back to concrete dark default");
Object.values(darkVars).forEach((v) => {
  assert.ok(!/light-dark\(/i.test(v), `darkVars leaked light-dark(): ${v}`);
});

metaEl.content = "light";
const lightVars = api.resolveThemeVarsMap();
assert.strictEqual(lightVars["--bg-surface"], "#ffffff");
assert.strictEqual(lightVars["--bg-elevated"], "#f8fafc");
assert.strictEqual(lightVars["--text-primary"], "#0f172a");
assert.strictEqual(lightVars["--border-strong"], "rgba(15, 23, 42, 0.25)");
assert.strictEqual(lightVars["--accent"], "#2563eb");
assert.strictEqual(lightVars["--ok"], "#059669");

// 4. resolveSvgCssVars eliminates light-dark() inside SVG attributes
const svgNode = makeFakeElement("svg");
svgNode.setAttribute("viewBox", "0 0 400 200");
svgNode.setAttribute("data-bg", "light-dark(#f4f6fa, #0b101b)");
svgNode.cloneNode = function () {
  const c = makeFakeElement("svg");
  c.setAttribute("viewBox", "0 0 400 200");
  c.setAttribute("data-bg", "light-dark(#f4f6fa, #0b101b)");
  return c;
};
metaEl.content = "dark";
const resolvedSvg = api.resolveSvgCssVars(svgNode, {});
assert.strictEqual(resolvedSvg.getAttribute("data-bg"), "#0b101b");

// 5. Render Hebbian Macro Canvas in Dark, Light, System + live redraw on applyTheme & MediaQueryList change
const host = makeFakeElement("div");
const canvasEl = makeFakeElement("canvas");
canvasEl.getContext = () => makeCtx();
const stageEl = makeFakeElement("div");
byId.set("hebbianCanvas", canvasEl);
byId.set("hebbianStage", stageEl);

const st = api.getHebbianState();
st.tab = "graphs";
st.graphsMode = "hebbian";
st.hebbianRepo = "test-repo";
st.hebbianViewMode = "macro";
st.hebbianLens = "semantic";
st.hebbianData = {
  ok: true,
  nodes: [
    { id: "card:EPIC_001_ALP/S1-01", kind: "card", epic_id: "EPIC_001_ALP", card_id: "S1-01", title: "A", status: "done", degree: 2, max_boost: 1.5 },
    { id: "card:EPIC_002_BET/S1-01", kind: "card", epic_id: "EPIC_002_BET", card_id: "S1-01", title: "B", status: "open", degree: 2, max_boost: 1.0 },
  ],
  edges: [
    { from: "card:EPIC_001_ALP/S1-01", to: "card:EPIC_002_BET/S1-01", rel: "depends_on", base_weight: 0.7, effective_weight: 1.0, hebbian_boost: 1.5, reinforced: true, source: "recall", organic_hits: 2, is_live_recall: true, cross_epic: true, symmetric: false },
  ],
  stats: { total_nodes: 2, total_edges: 1, epics: ["EPIC_001_ALP", "EPIC_002_BET"], reinforced_edges: 1, live_reinforced_edges: 1, backfill_reinforced_edges: 0, top_shared_paths: [] },
};

api.initTheme();
assert.ok(mqlListeners.length >= 1, "initTheme must subscribe to prefers-color-scheme change events");

// System (dark)
ctxLog.fills.length = 0; ctxLog.strokeTexts.length = 0; ctxLog.drawCount = 0;
systemDark = true;
api.applyTheme("system", false, { broadcast: false });
api.renderHebbianGraph(host, { skipFetch: true });
assert.ok(ctxLog.fills.includes("#182235"), "Macro super-node fill must use resolved dark --bg-elevated");
assert.ok(!ctxLog.fills.includes("#000000"), "Macro super-node must never fall back to black");
assert.ok(ctxLog.strokeTexts.length > 0 && ctxLog.strokeTexts.every((x) => x.stroke === "#121928"), "Slug halo must use resolved dark --bg-surface (no green bleed)");
assert.strictEqual(ctxLog.shadowBlurMax, 0);

// Switch to Light via applyTheme -> redraws immediately without renderHebbianGraph
const drawsBeforeLight = ctxLog.drawCount;
ctxLog.fills.length = 0; ctxLog.strokeTexts.length = 0;
api.applyTheme("light", false, { broadcast: false });
assert.ok(ctxLog.drawCount > drawsBeforeLight, "applyTheme('light') must trigger immediate canvas redraw");
assert.ok(ctxLog.fills.includes("#f8fafc"), "Light redraw must use resolved light --bg-elevated");
assert.ok(ctxLog.strokeTexts.every((x) => x.stroke === "#ffffff"), "Light slug halo must use resolved #ffffff");

// System media change should NOT redraw when explicit light mode is pinned
const drawsExplicitLight = ctxLog.drawCount;
systemDark = true;
mqlListeners.forEach((fn) => fn({ matches: true }));
assert.strictEqual(ctxLog.drawCount, drawsExplicitLight, "Explicit light theme must ignore OS scheme changes");

// Switch to System mode, then simulate OS toggle Dark -> Light -> redraws immediately
api.applyTheme("system", false, { broadcast: false });
const drawsBeforeOsChange = ctxLog.drawCount;
ctxLog.fills.length = 0;
systemDark = false;
mqlListeners.forEach((fn) => fn({ matches: false }));
assert.ok(ctxLog.drawCount > drawsBeforeOsChange, "System mode must redraw on OS prefers-color-scheme change");
assert.ok(ctxLog.fills.includes("#f8fafc"));

// captureActiveTabPngBlob uses resolved theme surface fill
(async () => {
  systemDark = true;
  api.applyTheme("dark", false, { broadcast: false });
  ctxLog.fillRects.length = 0;
  await api.captureActiveTabPngBlob({ fullGraph: false });
  assert.strictEqual(ctxLog.fillRects[0], "#121928");

  api.applyTheme("light", false, { broadcast: false });
  ctxLog.fillRects.length = 0;
  await api.captureActiveTabPngBlob({ fullGraph: false });
  assert.strictEqual(ctxLog.fillRects[0], "#ffffff");
  console.log("P0_THEME_PASS");
})().catch((err) => { console.error(err); process.exit(1); });
"""
    out = _run_node(js)
    assert "P0_THEME_PASS" in out


def test_p1_macro_controls_kpis_and_popopen_legend() -> None:
    js = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

function makeFakeElement(tag = "div") {
  const listeners = new Map();
  const attrs = new Map();
  const el = {
    tagName: String(tag).toUpperCase(),
    id: "",
    innerHTML: "",
    textContent: "",
    hidden: false,
    focused: false,
    dataset: {},
    style: {},
    classList: { add() {}, remove() {}, contains() { return false; }, toggle() { return false; } },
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
      (listeners.get(ev.type) || []).forEach((fn) => fn(ev));
    },
    getBoundingClientRect() { return { left: 0, top: 0, width: 960, height: 560 }; },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    contains(t) { return t === el; },
    appendChild(c) { return c; },
    remove() {},
    focus() { el.focused = true; },
    getContext() { return null; },
  };
  return el;
}

const byId = new Map();
const docListeners = new Map();
const windowObj = {
  __EOS_SNAPSHOT__: {
    meta: { repo_name: "TestRepo", repo_id: "test-repo", counts: {} },
    streams: [], epics: [], items: [], decisions: [], owner_inbox: [],
    dag: { nodes: [], edges: [] }, knowledge: { nodes: [], edges: [] },
    audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
  },
  __EOS_RUNTIME__: { live_api: "/api/live", recall_api: "/api/recall", recall_graph_api: "/api/recall/graph", writable: false },
  devicePixelRatio: 1,
  location: { hash: "", search: "", pathname: "/", href: "http://127.0.0.1/" },
  history: { replaceState() {}, pushState() {} },
  requestAnimationFrame(fn) { fn(); return 1; },
  cancelAnimationFrame() {},
  addEventListener() {}, removeEventListener() {},
  getComputedStyle() { return { getPropertyValue() { return ""; } }; },
};
const documentObj = {
  documentElement: { getAttribute() { return null; }, setAttribute() {}, removeAttribute() {} },
  head: makeFakeElement("head"),
  body: makeFakeElement("body"),
  getElementById(id) {
    if (!byId.has(id)) byId.set(id, makeFakeElement(id === "hebbianCanvas" ? "canvas" : "div"));
    return byId.get(id);
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return makeFakeElement(tag); },
  createTextNode(txt) { return { textContent: String(txt || "") }; },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  removeEventListener(type, fn) {
    if (!docListeners.has(type)) return;
    docListeners.set(type, docListeners.get(type).filter((f) => f !== fn));
  },
  dispatchEvent(ev) {
    (docListeners.get(ev.type) || []).forEach((fn) => fn(ev));
  },
};

const sandbox = {
  module: { exports: {} },
  window: windowObj, document: documentObj,
  navigator: { languages: ["en-US"], language: "en-US" },
  HTMLDialogElement: { prototype: { closedBy: "any" } },
  fetch: async () => ({ ok: true, json: async () => ({}) }),
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  getComputedStyle: windowObj.getComputedStyle,
  console, setTimeout, clearTimeout, setInterval() { return 1; }, clearInterval() {},
  URL, URLSearchParams, Intl, Date, Math, JSON, Object, Array, String, Number, Boolean, Set, Map, RegExp, Promise, Error,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), sandbox);
const api = sandbox.module.exports;
const st = api.getHebbianState();

// Build synthetic graph with 18 epics (16 connected across >130 lanes in full mode, 2 isolated incl GLOBAL)
const nodes = [];
const epics = [];
for (let i = 1; i <= 18; i += 1) {
  const eid = `EPIC_${String(i).padStart(3, "0")}_TST`;
  epics.push(eid);
  nodes.push({ id: `card:${eid}/S1-01`, kind: "card", epic_id: eid, card_id: "S1-01", title: `Card ${i}`, status: i % 2 === 0 ? "done" : "open", degree: 4, max_boost: 1.0 });
}
nodes.push({ id: "decision:global/D-GLB", kind: "decision", epic_id: "", card_id: "D-GLB", title: "Isolated Global", status: "done", degree: 0, max_boost: 1.0 });

const edges = [];
// Connect epics 1..17 densely with owns_paths (136 pairs!) + 1 live recall + 1 backfill
for (let i = 0; i < 17; i += 1) {
  for (let j = i + 1; j < 17; j += 1) {
    const isLive = i === 0 && j === 1;
    const isBackfill = i === 2 && j === 3;
    edges.push({
      from: nodes[i].id, to: nodes[j].id,
      rel: isLive ? "depends_on" : isBackfill ? "spec" : "owns_paths",
      base_weight: 0.6,
      effective_weight: isLive ? 1.1 : isBackfill ? 0.9 : (0.4 + ((i + j) % 5) * 0.1),
      hebbian_boost: isLive ? 1.6 : isBackfill ? 1.25 : 1.0,
      reinforced: isLive || isBackfill,
      source: isLive ? "recall" : isBackfill ? "backfill" : "organic",
      organic_hits: isLive ? 3 : 0,
      is_live_recall: isLive,
      cross_epic: true,
      symmetric: !isLive && !isBackfill,
    });
  }
}

const data = {
  ok: true, nodes, edges,
  stats: { total_nodes: nodes.length, total_edges: edges.length, epics, reinforced_edges: 2, live_reinforced_edges: 1, backfill_reinforced_edges: 1, top_shared_paths: [] },
};

// 1. Default Full + Code Overlap cap = 120, priority = live > reinforced > weight
st.hebbianRepo = "test-repo";
st.hebbianData = data;
st.hebbianViewMode = "macro";
st.hebbianLens = "full";
st.hebbianEdgeLimit = 500;
st.hebbianEdgeLimitUserSet = false;
st.hebbianCrossEpicOnly = false;
const mDefault = api.computeHebbianMacroGraph(data);
assert.strictEqual(mDefault.totalHighways, 136);
assert.strictEqual(mDefault.highways.length, 120, "Full + Code Overlap default Macro cap must be 120");
assert.strictEqual(mDefault.capped, true);
assert.ok(mDefault.highways[0].liveCount > 0, "Live recall highway must rank #1");
assert.ok(mDefault.highways[1].backfillCount > 0, "Reinforced backfill highway must rank #2");
assert.ok(mDefault.nodes.some((n) => n.id === "__global__"), "GLOBAL kept when Cross-epic only is false");
assert.ok(mDefault.nodes.some((n) => n.id === "EPIC_018_TST"), "Isolated epic kept when Cross-epic only is false");

// 2. Cross-epic only filters out degree-0 isolated epics including GLOBAL
st.hebbianCrossEpicOnly = true;
const mCross = api.computeHebbianMacroGraph(data);
assert.ok(!mCross.nodes.some((n) => n.id === "__global__"), "Isolated GLOBAL must be hidden under Cross-epic only");
assert.ok(!mCross.nodes.some((n) => n.id === "EPIC_018_TST"), "Isolated EPIC_018 must be hidden under Cross-epic only");
assert.ok(mCross.nodes.every((n) => n.crossEpicDegree > 0));
assert.strictEqual(mCross.filteredIsolatedCount, 2);

// 3. Explicit edgeLimit=0 disables cap; edgeLimit=250 with userSet honors 250
st.hebbianEdgeLimit = 0;
st.hebbianEdgeLimitUserSet = true;
const mAll = api.computeHebbianMacroGraph(data);
assert.strictEqual(mAll.highways.length, 136);
assert.strictEqual(mAll.capped, false);

// Small explicit cap priority verification
st.hebbianEdgeLimit = 5;
const mTop5 = api.computeHebbianMacroGraph(data);
assert.strictEqual(mTop5.highways.length, 5);
assert.strictEqual(mTop5.visibleReinforcedHighways, 2);
assert.strictEqual(mTop5.visibleCrossEdges, 5);
assert.strictEqual(mTop5.nodes.length <= 10, true, "Cross-epic only + cap 5 must hide epics without visible highways");

// 4. Macro KPI alignment + top N of M chip + closed-by-default Legend popover
st.hebbianEdgeLimit = 500;
st.hebbianEdgeLimitUserSet = false;
st.hebbianCrossEpicOnly = false;
st.hebbianLegendOpen = false;
const host = makeFakeElement("div");
const toggleBtn = makeFakeElement("button");
const popover = makeFakeElement("div");
const closeBtn = makeFakeElement("button");
const stageEl = makeFakeElement("div");
const canvasEl = makeFakeElement("canvas");
popover.hidden = true;
byId.set("hebLegendToggle", toggleBtn);
byId.set("hebLegendPopover", popover);
byId.set("hebLegendClose", closeBtn);
byId.set("hebbianStage", stageEl);
byId.set("hebbianCanvas", canvasEl);

api.renderHebbianGraph(host, { skipFetch: true });
assert.ok(host.innerHTML.includes("Visible Epics"));
assert.ok(host.innerHTML.includes("Visible Highways"));
assert.ok(host.innerHTML.includes("Reinforced Trails"));
assert.ok(host.innerHTML.includes("Cross-Epic Edges"));
assert.ok(host.innerHTML.includes("Top 120 of 136 lanes"));
assert.ok(host.innerHTML.includes('id="hebLegendToggle" aria-expanded="false"'), "Legend must default closed");
assert.ok(host.innerHTML.includes('id="hebLegendPopover" role="dialog" aria-label="Key — Macro View" hidden'), "Macro legend must be hidden by default");
assert.ok(host.innerHTML.includes("GLB (GLOBAL)"));
assert.ok(host.innerHTML.includes("Dashed amber halo"));

// Open via toggle button
toggleBtn.dispatchEvent({ type: "click", stopPropagation() {} });
assert.strictEqual(st.hebbianLegendOpen, true);
assert.strictEqual(popover.hidden, false);
assert.strictEqual(toggleBtn.getAttribute("aria-expanded"), "true");

// Dismiss via Escape (without clearing selected macro epic)
st.hebbianSelectedMacroEpic = "EPIC_001_TST";
documentObj.dispatchEvent({ type: "keydown", key: "Escape", preventDefault() {} });
assert.strictEqual(st.hebbianLegendOpen, false);
assert.strictEqual(popover.hidden, true);
assert.strictEqual(toggleBtn.focused, true);
assert.strictEqual(st.hebbianSelectedMacroEpic, "EPIC_001_TST", "Esc closing legend must preserve selection");

// Open again, dismiss via click-outside
toggleBtn.dispatchEvent({ type: "click", stopPropagation() {} });
assert.strictEqual(st.hebbianLegendOpen, true);
documentObj.dispatchEvent({ type: "pointerdown", target: makeFakeElement("div") });
assert.strictEqual(st.hebbianLegendOpen, false);
assert.strictEqual(popover.hidden, true);

// Open again, dismiss via close button
toggleBtn.dispatchEvent({ type: "click", stopPropagation() {} });
closeBtn.dispatchEvent({ type: "click" });
assert.strictEqual(st.hebbianLegendOpen, false);

// Detail View legend adapts to Detail View encodings
st.hebbianViewMode = "detail";
st.hebbianLegendOpen = true;
api.renderHebbianGraph(host, { skipFetch: true });
assert.ok(host.innerHTML.includes("Key — Detail View"));
assert.ok(host.innerHTML.includes("Diamond — Decision"));
assert.ok(host.innerHTML.includes("Triangle — Ledger"));
assert.ok(host.innerHTML.includes("Square — Spec"));
assert.ok(host.innerHTML.includes("Circle — Card"));
assert.ok(host.innerHTML.includes("hebbian-heat-bar"));

// _tHebbian prefers i18n catalog when key exists and falls back cleanly when missing
windowObj.__EOS_I18N_EN__ = { "hebbian.legend.toggle_label": "Clé / Légende" };
assert.strictEqual(api.tHebbian("hebbian.legend.toggle_label", "Key / Legend"), "Clé / Légende");
assert.strictEqual(api.tHebbian("hebbian.legend.nonexistent_key", "Top {n} lanes", { n: 7 }), "Top 7 lanes");

console.log("P1_MACRO_LEGEND_PASS");
"""
    out = _run_node(js)
    assert "P1_MACRO_LEGEND_PASS" in out


def test_p2_macro_collision_separation_69_epics_and_outer_halo_ring() -> None:
    js = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const sandbox = {
  module: { exports: {} },
  window: {
    __EOS_SNAPSHOT__: { meta: {}, streams: [], epics: [], items: [], decisions: [], owner_inbox: [], dag: { nodes: [], edges: [] }, knowledge: { nodes: [], edges: [] }, audit: {} },
    __EOS_RUNTIME__: {},
    location: { hash: "", search: "", pathname: "/", href: "http://127.0.0.1/" },
  },
  document: undefined,
  navigator: { languages: ["en-US"], language: "en-US" },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  console, setTimeout, clearTimeout, setInterval() { return 1; }, clearInterval() {},
  URL, URLSearchParams, Intl, Date, Math, JSON, Object, Array, String, Number, Boolean, Set, Map, RegExp, Promise, Error,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), sandbox);
const api = sandbox.module.exports;
const st = api.getHebbianState();

// 69 epics: 61 densely connected + 8 isolated (including __global__)
const macroNodes = [];
for (let i = 1; i <= 68; i += 1) {
  const eid = `EPIC_${String(i).padStart(3, "0")}_TST`;
  const totalNodes = 10 + (i % 9) * 14;
  macroNodes.push({
    id: eid, epic_id: eid, tag: `E${String(i).padStart(3, "0")}`, slug: `epic-${i}`,
    totalNodes, doneCount: Math.floor(totalNodes / 2), openCount: Math.ceil(totalNodes / 2),
    radius: Math.max(18, Math.min(44, 18 + Math.sqrt(totalNodes) * 2.2)),
    crossEpicDegree: i <= 61 ? 10 : 0,
  });
}
macroNodes.push({
  id: "__global__", epic_id: "__global__", tag: "GLB", slug: "global",
  totalNodes: 15, doneCount: 15, openCount: 0, radius: 26.5, crossEpicDegree: 0,
});

const highways = [];
for (let i = 0; i < 61; i += 1) {
  for (let off = 1; off <= 3; off += 1) {
    const j = (i + off * 3) % 61;
    highways.push({
      key: `${macroNodes[i].id}|${macroNodes[j].id}|code_overlap`,
      from: macroNodes[i].id, to: macroNodes[j].id,
      lane: "code_overlap", laneIndex: 1, count: 4 + (i % 5),
      liveCount: i % 7 === 0 ? 1 : 0, backfillCount: i % 5 === 0 ? 2 : 0,
      tensionCount: 0, maxBoost: 1.2, totalEffective: 3.0, width: 3.2,
    });
  }
}

st.hebbianLayoutCache = null;
const layout1 = api.layoutHebbianGraph(macroNodes, highways, "p2-69-epics-a", { macro: true });
assert.ok(layout1.macroMeta, "Macro layout must populate macroMeta");
assert.strictEqual(layout1.macroMeta.connectedCount, 61);
assert.strictEqual(layout1.macroMeta.isolatedCount, 8);
assert.ok(layout1.macroMeta.haloRingRadius > 0);

// Verify EVERY pair of the 69 super-nodes meets >= rA + rB + 26px
let minClearance = Infinity;
for (let i = 0; i < macroNodes.length; i += 1) {
  const na = macroNodes[i];
  const pa = layout1.pos.get(na.id);
  for (let j = i + 1; j < macroNodes.length; j += 1) {
    const nb = macroNodes[j];
    const pb = layout1.pos.get(nb.id);
    const dist = Math.hypot(pb.x - pa.x, pb.y - pa.y);
    const clearance = dist - (na.radius + nb.radius);
    if (clearance < minClearance) minClearance = clearance;
    assert.ok(
      clearance >= 26 - 1e-6,
      `Collision between ${na.id} and ${nb.id}: clearance=${clearance.toFixed(2)}px (< 26px)`
    );
  }
}

// Verify all 8 isolated epics sit cleanly on outer halo ring outside connected cluster
const isoSet = new Set(layout1.macroMeta.isolatedIds);
assert.ok(isoSet.has("__global__"));
const cx = layout1.macroMeta.center.x;
const cy = layout1.macroMeta.center.y;
let maxConnectedDist = 0;
let minIsolatedDist = Infinity;
macroNodes.forEach((n) => {
  const p = layout1.pos.get(n.id);
  const d = Math.hypot(p.x - cx, p.y - cy);
  if (isoSet.has(n.id)) {
    minIsolatedDist = Math.min(minIsolatedDist, d);
    assert.ok(
      Math.abs(d - layout1.macroMeta.haloRingRadius) < 120,
      `Isolated node ${n.id} drifted far from halo ring (${d.toFixed(1)} vs ${layout1.macroMeta.haloRingRadius.toFixed(1)})`
    );
  } else {
    maxConnectedDist = Math.max(maxConnectedDist, d + n.radius);
  }
});
assert.ok(minIsolatedDist > maxConnectedDist, `Isolated halo ring (${minIsolatedDist.toFixed(1)}) must clear connected cluster (${maxConnectedDist.toFixed(1)})`);

// Verify determinism
st.hebbianLayoutCache = null;
const layout2 = api.layoutHebbianGraph(macroNodes, highways, "p2-69-epics-b", { macro: true });
macroNodes.forEach((n) => {
  const p1 = layout1.pos.get(n.id);
  const p2 = layout2.pos.get(n.id);
  assert.strictEqual(p1.x, p2.x, `Non-deterministic X for ${n.id}`);
  assert.strictEqual(p1.y, p2.y, `Non-deterministic Y for ${n.id}`);
});

console.log(`P2_COLLISION_PASS minClearance=${minClearance.toFixed(2)} haloR=${layout1.macroMeta.haloRingRadius.toFixed(1)}`);
"""
    out = _run_node(js)
    assert "P2_COLLISION_PASS" in out
