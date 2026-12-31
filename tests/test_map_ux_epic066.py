"""Regression tests for EPIC_066_HSC Live Progress Map UX: BUG-04, BUG-05, and S5-05."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
I18N_DIR = ROOT / "framework" / "site_assets" / "i18n"


def _run_node(script: str) -> str:
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(ROOT),
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout


def test_bug04_excludes_inbox_and_fixes_first_selection() -> None:
    """BUG-04: INBOX/triage streams never win default/Recent Activity/Jump-to-Now; dropdown works on first change."""
    script = r'''
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

function makeMockEl(tag, id) {
  const attrs = {};
  const listeners = {};
  const classes = new Set();
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    id: id || "",
    hidden: false,
    innerHTML: "",
    textContent: "",
    value: "",
    dataset: {},
    attrs,
    children: [],
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => { attrs[k] = String(v); },
    getAttribute: (k) => (Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null),
    appendChild: (ch) => { el.children.push(ch); return ch; },
    addEventListener: (ev, fn) => {
      if (!listeners[ev]) listeners[ev] = [];
      listeners[ev].push(fn);
    },
    dispatchEvent: (evObj) => {
      const fns = listeners[evObj.type] || [];
      fns.forEach((fn) => fn(evObj));
    },
    contains: (other) => other === el || Boolean(el._byId && Object.values(el._byId).includes(other)),
    querySelector: (sel) => (el._byId && sel.startsWith("#") ? el._byId[sel.slice(1)] || null : null),
    querySelectorAll: (sel) => (el._bySel && el._bySel[sel] ? el._bySel[sel] : []),
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 800, height: 400 }),
    scrollTo: () => {},
  };
  return el;
}

const host = makeMockEl("section", "overviewProgressMapHost");
const byId = { overviewProgressMapHost: host };
const docListeners = {};
const doc = {
  body: makeMockEl("body", ""),
  activeElement: null,
  documentElement: makeMockEl("html", ""),
  getElementById: (id) => byId[id] || null,
  createElement: (tag) => makeMockEl(tag, ""),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: (ev, fn) => {
    if (!docListeners[ev]) docListeners[ev] = [];
    docListeners[ev].push(fn);
  },
  _dispatch: (evObj) => {
    (docListeners[evObj.type] || []).forEach((fn) => fn(evObj));
  },
};

const appSrc = fs.readFileSync("framework/site_assets/app.js", "utf8").replace(
  /\n  if \(_HAS_DOCUMENT\) \{\n    init\(\);\n  \}\n/,
  "\n  // init() skipped in unit VM\n"
);
const enCat = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));
const sandbox = {
  window: {
    __EOS_I18N_EN__: enCat,
    innerWidth: 1440,
    innerHeight: 900,
    matchMedia: () => ({ matches: false }),
    addEventListener: () => {},
  },
  document: doc,
  localStorage: { getItem: () => null, setItem: () => {} },
  HTMLDialogElement: { prototype: { closedBy: "any" } },
  navigator: { language: "en-US", languages: ["en-US"] },
  location: { hash: "", search: "", pathname: "/", origin: "http://127.0.0.1" },
  Intl,
  URLSearchParams,
  Map,
  Set,
  Array,
  Object,
  Number,
  String,
  Boolean,
  Math,
  Date,
  RegExp,
  JSON,
  Error,
  setTimeout: () => 0,
  clearTimeout: () => {},
  requestAnimationFrame: (cb) => cb(),
  module: { exports: {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appSrc, sandbox);
const app = sandbox.module.exports;

const nowMs = Date.parse("2026-12-27T04:00:00Z");
assert.strictEqual(app.isNonEpicTriageStream("INBOX", [], null), true);
assert.strictEqual(app.isNonEpicTriageStream("EPIC_000_INB", [], { id: "EPIC_000_INB", stream_id: "inbox" }), true);
assert.strictEqual(app.isNonEpicTriageStream("CUSTOM_Q", [{ id: "INB-01", stage: "INB", stream_id: "inbox", quarantine: true }], null), true);
assert.strictEqual(app.isNonEpicTriageStream("CUSTOM_TRIAGE", [], { id: "CUSTOM_TRIAGE", kind: "triage_inbox" }), true);
assert.strictEqual(app.isNonEpicTriageStream("EPIC_066_HSC", [{ id: "S5-05", stage: "S5", stream_id: "epics" }], { id: "EPIC_066_HSC", stream_id: "epics" }), false);

// Snapshot with >80 engineering cards plus a newer INBOX drop
const epics = [
  { id: "INBOX", epic_num: 0, title: "Inbox Triage", stream_id: "inbox", kind: "triage_inbox", updated_at: "2026-12-27T03:59:00Z" },
  { id: "EPIC_000_INB", epic_num: 0, title: "Quarantine Inbox", stream_id: "inbox", updated_at: "2026-12-27T03:58:00Z" },
  { id: "EPIC_065_OLD", epic_num: 65, title: "Older Open Epic", stream_id: "epics", status: "active", updated_at: "2026-12-26T10:00:00Z" },
  { id: "EPIC_066_HSC", epic_num: 66, title: "Live Swarm Epic", stream_id: "epics", status: "active", updated_at: "2026-12-27T03:50:00Z" },
];
const items = [
  { uid: "INBOX/INB-99", id: "INB-99", epic_id: "INBOX", item_kind: "card", stage: "INB", stream_id: "inbox", quarantine: true, title: "External Email", status: "in_progress", effective_status: "claimed", claimed: true, claimed_by: "grokbot", updated_at: "2026-12-27T03:59:00Z" },
  { uid: "EPIC_000_INB/INB-100", id: "INB-100", epic_id: "EPIC_000_INB", item_kind: "card", stage: "INB", stream_id: "inbox", quarantine: true, title: "Intake Drop", status: "todo", effective_status: "ready", updated_at: "2026-12-27T03:58:00Z" },
  { uid: "EPIC_066_HSC/S5-05", id: "S5-05", epic_id: "EPIC_066_HSC", item_kind: "card", stage: "S5", stream_id: "epics", title: "Map UX", status: "in_progress", effective_status: "claimed", claimed: true, claimed_by: "map-ux", updated_at: "2026-12-27T03:55:00Z" },
  { uid: "EPIC_065_OLD/S1-01", id: "S1-01", epic_id: "EPIC_065_OLD", item_kind: "card", stage: "S1", stream_id: "epics", title: "Open Card", status: "todo", effective_status: "ready", updated_at: "2026-12-26T10:00:00Z" },
];
for (let i = 0; i < 85; i += 1) {
  items.push({
    uid: `EPIC_065_OLD/D-${i}`,
    id: `D-${i}`,
    epic_id: "EPIC_065_OLD",
    item_kind: "card",
    stage: "S1",
    stream_id: "epics",
    title: `Done ${i}`,
    status: "done",
    effective_status: "done",
    updated_at: "2026-12-25T10:00:00Z",
  });
}
const snap = {
  meta: { repo_id: "demo" },
  epics,
  items,
  board: { presence: [{ agent: "map-ux", epic: "EPIC_066_HSC", card: "S5-05", is_active: true }] },
  progress_map: { nodes: items, edges: [] },
};

const pm = app.buildProgressMapData(snap);
const present = app.pickPresentEpic(pm.nodes, epics, { requireCards: true, snapshot: snap, nowMs });
assert.strictEqual(present.epicId, "EPIC_066_HSC", "pickPresentEpic must skip INBOX and pick live engineering epic");
assert.strictEqual(app.pickLatestActiveEpicId(pm.nodes, epics, { requireCards: true, snapshot: snap, nowMs }), "EPIC_066_HSC");
const jumpTarget = app.pickJumpToNowTarget(pm.nodes, epics, { snapshot: snap, nowMs });
assert.strictEqual(jumpTarget.epic_id, "EPIC_066_HSC", "Jump to Now must never jump to INBOX");
assert.strictEqual(app.pickDefaultProgressMapEpic(pm.nodes, epics), "EPIC_066_HSC", "Default >80 cards must skip INBOX and pick live engineering epic");

// Wire mock DOM element references so renderProgressMap can attach listeners
function wireHost(h) {
  h._byId = {};
  h._bySel = {};
  const old = h.innerHTML;
  const ids = ["pmEpicSel", "pmQuickLatest", "pmQuickOpen", "pmQuickHighest", "pmBackToOverviewBtn", "pmJumpNowBtn", "pmCanvasWrap", "pmSvg"];
  for (const id of ids) {
    if (old.includes(`id="${id}"`)) {
      h._byId[id] = makeMockEl("div", id);
    }
  }
  return h;
}

// Intercept innerHTML setter to auto-wire querySelector targets across re-renders
let innerHtmlBuf = "";
Object.defineProperty(host, "innerHTML", {
  get: () => innerHtmlBuf,
  set: (v) => {
    innerHtmlBuf = String(v);
    wireHost(host);
  },
});

const renderFn = sandbox.window.__EOS_RENDER_PROGRESS_MAP__;
assert.strictEqual(typeof renderFn, "function");

// 1. Initial load picks EPIC_066_HSC (NOT INBOX) and saves state.progressMapEpic
app.state.progressMapEpic = null;
app.state.progressMapAutoFollow = true;
renderFn(host, snap, {});
assert.strictEqual(app.state.progressMapEpic, "EPIC_066_HSC");
assert(!host.innerHTML.includes('value="INBOX" selected'), "INBOX must not be selected by default");
assert(!host.innerHTML.includes('value="EPIC_000_INB" selected'), "EPIC_000_INB must not be selected by default");
assert(host.innerHTML.includes('id="pmQuickOpen"'), "Open Epics quick button must render");
assert(host.innerHTML.includes('id="pmQuickLatest"'), "Recent Activity quick button must render");
assert(host.innerHTML.includes("Recent Activity"), "Recent Activity label must render");
assert(host.innerHTML.includes("Open Epics ("), "Dropdown option must say Open Epics");
assert(!host.innerHTML.includes("Active Epics ("), "Dropdown option must NOT say Active Epics");

// 2. First selection of '__active__' (Open Epics) in dropdown works immediately (no double-select!)
host.querySelector("#pmEpicSel").dispatchEvent({ type: "change", target: { value: "__active__" } });
assert.strictEqual(app.state.progressMapEpic, "__active__", "First dropdown change to Open Epics must stick immediately");
assert.strictEqual(app.state.progressMapAutoFollow, false);
assert(host.innerHTML.includes('id="pmQuickOpen" aria-pressed="true"'), "Open Epics quick button must sync aria-pressed=true");
assert(host.innerHTML.includes('data-pm-epic="EPIC_066_HSC"'));
assert(host.innerHTML.includes('data-pm-epic="EPIC_065_OLD"'));
assert(!host.innerHTML.includes('data-pm-epic="INBOX"'), "Open Epics view must exclude INBOX");

// 3. Silent background refresh while #pmEpicSel has focus must NOT clobber host.innerHTML
doc.activeElement = host.querySelector("#pmEpicSel");
const beforeSilent = host.innerHTML;
app.state.progressMapEpic = "EPIC_065_OLD";
renderFn(host, snap, { silent: true });
assert.strictEqual(host.innerHTML, beforeSilent, "Silent refresh must skip overwriting focused #pmEpicSel");
doc.activeElement = null;

// 4. Clicking Recent Activity focuses live EPIC_066_HSC without being overwritten by progressMapAutoFollow
renderFn(host, snap, {});
host.querySelector("#pmQuickLatest").dispatchEvent({ type: "click" });
assert.strictEqual(app.state.progressMapEpic, "EPIC_066_HSC");
assert(host.innerHTML.includes('id="pmQuickLatest" aria-pressed="true"'));

// 5. Clicking Open Epics quick button switches to __active__, and click-to-zoom focuses a single epic with Back button + Escape
host.querySelector("#pmQuickOpen").dispatchEvent({ type: "click" });
assert.strictEqual(app.state.progressMapEpic, "__active__");
assert(host.innerHTML.includes('data-pm-zoom-epic="EPIC_065_OLD"'), "Multi-epic lanes must expose data-pm-zoom-epic");

const fakeLaneTarget = {
  closest: (sel) => (sel === "[data-pm-zoom-epic]" ? { getAttribute: () => "EPIC_065_OLD" } : null),
};
host.querySelector("#pmCanvasWrap").dispatchEvent({ type: "click", target: fakeLaneTarget });
assert.strictEqual(app.state.progressMapEpic, "EPIC_065_OLD");
assert.strictEqual(app.state.progressMapPrevScope, "__active__");
assert(host.innerHTML.includes('id="pmBackToOverviewBtn"'), "Back / Zoom Out button must appear when zoomed into single epic");
assert(host.innerHTML.includes("Back to Open Epics"));

// Clicking Back zooms cleanly back out to __active__
host.querySelector("#pmBackToOverviewBtn").dispatchEvent({ type: "click" });
assert.strictEqual(app.state.progressMapEpic, "__active__");
assert.strictEqual(app.state.progressMapPrevScope, null);

// Keyboard zoom-in + Escape zoom-out
host.querySelector("#pmCanvasWrap").dispatchEvent({
  type: "keydown",
  key: "Enter",
  preventDefault: () => {},
  target: fakeLaneTarget,
});
assert.strictEqual(app.state.progressMapEpic, "EPIC_065_OLD");
host.querySelector("#pmCanvasWrap").dispatchEvent({
  type: "keydown",
  key: "Escape",
  preventDefault: () => {},
});
assert.strictEqual(app.state.progressMapEpic, "__active__");

console.log("BUG04_S505_OK");
'''
    out = _run_node(script)
    assert "BUG04_S505_OK" in out


def test_bug05_live_pulsing_all_views_and_color_modes() -> None:
    """BUG-05: Unmistakable pulsing markers on live nodes & lanes across Subway, Grid, Gantt in Status & Agent modes."""
    css = (ROOT / "framework" / "site_assets" / "styles.css").read_text(encoding="utf-8")
    for token in (
        "@keyframes pmLivePulse",
        "@keyframes pmLiveRipple",
        "@keyframes pmInflightPulse",
        "@keyframes pmLiveLanePulse",
        "@keyframes pmLiveBadgePulse",
        ".pm-live-ripple",
        ".pm-lane-band[data-pm-live-swarm=\"true\"]",
        ".pm-grid-lane[data-pm-live-swarm=\"true\"]",
        ".pm-gantt-row[data-pm-live-swarm=\"true\"]",
        ".pm-live-swarm-badge",
        ".pm-lane-zoomable",
        "[dir=\"rtl\"] .pm-back-arrow",
    ):
        assert token in css, f"Missing CSS rule {token!r} in styles.css"

    reduced_blocks = []
    pos = 0
    marker = "@media (prefers-reduced-motion: reduce)"
    while True:
        idx = css.find(marker, pos)
        if idx == -1:
            break
        depth = 0
        end = len(css)
        for i in range(idx, len(css)):
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        reduced_blocks.append(css[idx:end])
        pos = end
    reduced_combined = "\n".join(reduced_blocks)
    for cls in (".pm-live-halo", ".pm-live-tile", ".pm-live-ripple", ".pm-gantt-inflight", ".pm-live-swarm-badge"):
        assert cls in reduced_combined, f"{cls} must be disabled under prefers-reduced-motion: reduce"

    script = r'''
const assert = require("assert");
const app = require("./framework/site_assets/app.js");

const nowMs = Date.parse("2026-12-27T04:00:00Z");
const epics = [
  { id: "EPIC_066_HSC", epic_num: 66, title: "Live Epic", stream_id: "epics", updated_at: "2026-12-27T03:55:00Z" },
  { id: "EPIC_065_IDLE", epic_num: 65, title: "Idle Epic", stream_id: "epics", updated_at: "2026-12-26T03:55:00Z" },
];
const items = [
  { uid: "EPIC_066_HSC/S5-05", id: "S5-05", epic_id: "EPIC_066_HSC", item_kind: "card", stage: "S5", title: "Live Task", status: "in_progress", effective_status: "claimed", claimed: true, claimed_by: "map-ux", started_at: "2026-12-27T03:40:00Z", updated_at: "2026-12-27T03:55:00Z" },
  { uid: "EPIC_066_HSC/HLD-1", id: "HLD-1", epic_id: "EPIC_066_HSC", item_kind: "card", stage: "S5", title: "Held Task", status: "in_progress", hold: true, effective_status: "held", updated_at: "2026-12-27T03:50:00Z" },
  { uid: "EPIC_065_IDLE/S1-01", id: "S1-01", epic_id: "EPIC_065_IDLE", item_kind: "card", stage: "S1", title: "Idle Task", status: "todo", effective_status: "ready", updated_at: "2026-12-26T03:55:00Z" },
];
const snap = {
  board: { presence: [{ agent: "map-ux", epic: "EPIC_066_HSC", card: "S5-05", is_active: true }] },
  epics,
  items,
  progress_map: { nodes: items, edges: [] },
};
const pm = app.buildProgressMapData(snap);

for (const colorMode of ["status", "actor"]) {
  const subway = app.buildSubwayMapSvgString(pm.nodes, pm.edges, { epics, snapshot: snap, nowMs, colorMode, allowEpicZoom: true });
  const grid = app.buildCompletionGridSvgString(pm.nodes, epics, { snapshot: snap, nowMs, colorMode, allowEpicZoom: true });
  const gantt = app.buildGanttTimelineSvgString(pm.nodes, pm.edges, { epics, snapshot: snap, nowMs, colorMode, allowEpicZoom: true });

  for (const [label, svg, cls] of [["Subway", subway, "pm-live-halo"], ["Grid", grid, "pm-live-tile"], ["Gantt", gantt, "pm-gantt-inflight"]]) {
    assert.strictEqual((svg.match(new RegExp(cls, "g")) || []).length, 1, `${label}/${colorMode} must have exactly 1 ${cls}`);
    assert.strictEqual((svg.match(/pm-live-ripple/g) || []).length, 1, `${label}/${colorMode} must have 1 pm-live-ripple`);
    assert(svg.includes('data-pm-live-swarm="true"'), `${label}/${colorMode} must mark active live-swarm lane/row`);
    assert(svg.includes('data-pm-zoom-epic="EPIC_066_HSC"'), `${label}/${colorMode} must enable click-to-zoom on multi-epic lane`);
    const heldIdx = svg.indexOf('data-pm-uid="EPIC_066_HSC/HLD-1"');
    const heldChunk = svg.slice(heldIdx, svg.indexOf("</g>", heldIdx));
    assert(!heldChunk.includes(cls) && !heldChunk.includes("pm-live-ripple"), `${label}/${colorMode} held card must stay calm`);
  }
  // In Gantt, held card row must NOT carry data-pm-live-swarm="true"
  const ganttRows = gantt.match(/<rect[^>]*class="pm-gantt-row[^"]*"[^>]*>/g) || [];
  assert.strictEqual(ganttRows.filter((r) => r.includes('data-pm-live-swarm="true"')).length, 1, `Gantt/${colorMode} must pulse only the live card row`);
}

console.log("BUG05_ALL_VIEWS_OK");
'''
    out = _run_node(script)
    assert "BUG05_ALL_VIEWS_OK" in out


def test_s505_i18n_14_locales_open_epics_and_rtl() -> None:
    """S5-05: All 14 locales define native Open Epics / Recent Activity / Back keys with matching placeholders."""
    locales = json.loads((I18N_DIR / "locales.json").read_text(encoding="utf-8"))
    assert len(locales) == 14
    required_keys = {
        "progress_map.active_epics_option": ["{count}"],
        "progress_map.back_to_overview": ["{scope}"],
        "progress_map.back_to_overview_title": [],
        "progress_map.focus_epic_hint": ["{epic}"],
        "progress_map.legend_hint_multi": [],
        "progress_map.legend_hint_single": [],
        "progress_map.open_epics_btn": [],
        "progress_map.open_epics_btn_title": ["{count}"],
        "progress_map.recent_activity": [],
        "progress_map.recent_activity_title": ["{epic}"],
        "progress_map.scope_all_label": [],
        "progress_map.scope_open_label": [],
    }
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    assert en_cat["progress_map.active_epics_option"] == "Open Epics ({count} cards)"
    assert en_cat["progress_map.open_epics_btn"] == "Open Epics"
    assert en_cat["progress_map.recent_activity"] == "Recent Activity"
    assert "←" not in en_cat["progress_map.back_to_overview"], "Use RTL-flipped CSS arrow instead of hardcoded glyph"

    for meta in locales:
        code = meta["code"]
        cat = json.loads((I18N_DIR / f"{code}.json").read_text(encoding="utf-8"))
        for key, placeholders in required_keys.items():
            val = cat.get(key)
            assert isinstance(val, str) and val.strip(), f"Missing {key} in {code}.json"
            assert "←" not in val and "→" not in val, f"Hardcoded directional arrow in {code}.json[{key}]"
            for ph in placeholders:
                assert ph in val, f"Missing placeholder {ph} in {code}.json[{key}]"
            if code != "en":
                assert val != en_cat[key], f"Untranslated English fallback in {code}.json[{key}]"


def test_wave4a_progress_map_autofollow_gantt_stream_kind_and_guards() -> None:
    """Wave 4a P1 #6 / #22 P1.3, P2.5, P2.6, P2.7: autoFollow, Gantt parity, stream_kind, dropdown & Escape guards."""
    script = r'''
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

function makeMockEl(tag, id) {
  const attrs = {};
  const listeners = {};
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    id: id || "",
    hidden: false,
    textContent: "",
    value: "",
    attrs,
    children: [],
    setAttribute: (k, v) => { attrs[k] = String(v); },
    getAttribute: (k) => (Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null),
    appendChild: (ch) => { el.children.push(ch); return ch; },
    addEventListener: (ev, fn) => {
      if (!listeners[ev]) listeners[ev] = [];
      listeners[ev].push(fn);
    },
    dispatchEvent: (evObj) => {
      (listeners[evObj.type] || []).forEach((fn) => fn(evObj));
    },
    contains: (other) => other === el || Boolean(el._byId && Object.values(el._byId).includes(other)),
    querySelector: (sel) => (el._byId && sel.startsWith("#") ? el._byId[sel.slice(1)] || null : null),
    querySelectorAll: () => [],
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 800, height: 400 }),
    scrollTo: () => {},
  };
  let htmlBuf = "";
  Object.defineProperty(el, "innerHTML", {
    get: () => htmlBuf,
    set: (v) => {
      htmlBuf = String(v);
      el._byId = {};
      for (const cid of ["pmEpicSel", "pmQuickLatest", "pmQuickOpen", "pmQuickHighest", "pmBackToOverviewBtn", "pmJumpNowBtn", "pmCanvasWrap", "pmSvg"]) {
        if (htmlBuf.includes(`id="${cid}"`)) el._byId[cid] = makeMockEl("div", cid);
      }
    },
  });
  return el;
}

const host = makeMockEl("section", "overviewProgressMapHost");
const byId = { overviewProgressMapHost: host };
const docListeners = {};
let openOverlay = false;
const doc = {
  body: makeMockEl("body", ""),
  activeElement: null,
  documentElement: makeMockEl("html", ""),
  getElementById: (id) => byId[id] || null,
  createElement: (tag) => makeMockEl(tag, ""),
  querySelector: (sel) => (openOverlay && sel.includes("#modulesDropdown") ? makeMockEl("div", "modulesDropdown") : null),
  querySelectorAll: () => [],
  addEventListener: (ev, fn) => {
    if (!docListeners[ev]) docListeners[ev] = [];
    docListeners[ev].push(fn);
  },
  _dispatch: (evObj) => {
    (docListeners[evObj.type] || []).forEach((fn) => fn(evObj));
  },
};

const appSrc = fs.readFileSync("framework/site_assets/app.js", "utf8").replace(
  /\n  if \(_HAS_DOCUMENT\) \{\n    init\(\);\n  \}\n/,
  "\n  // init() skipped in unit VM\n"
);
const enCat = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));
const sandbox = {
  window: {
    __EOS_I18N_EN__: enCat,
    innerWidth: 1440,
    innerHeight: 900,
    matchMedia: () => ({ matches: false }),
    addEventListener: () => {},
  },
  document: doc,
  localStorage: { getItem: () => null, setItem: () => {} },
  HTMLDialogElement: { prototype: { closedBy: "any" } },
  navigator: { language: "en-US", languages: ["en-US"] },
  location: { hash: "", search: "", pathname: "/", origin: "http://127.0.0.1" },
  Intl, URLSearchParams, Map, Set, Array, Object, Number, String, Boolean, Math, Date, RegExp, JSON, Error,
  setTimeout: () => 0, clearTimeout: () => {}, requestAnimationFrame: (cb) => cb(),
  module: { exports: {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appSrc, sandbox);
const app = sandbox.module.exports;
const renderFn = sandbox.window.__EOS_RENDER_PROGRESS_MAP__;

// 1. Node-level stream_kind === "triage_inbox" recognized by isNonEpicTriageStream
assert.strictEqual(
  app.isNonEpicTriageStream("CUSTOM_STREAM_X", [{ id: "C-1", stage: "S1", stream_id: "custom", stream_kind: "triage_inbox" }], null),
  true
);

// 2. Progressive hydration: small initial overview (<=80) -> large full snapshot (>80) auto-focuses live epic (NOT "all")
const epics = [
  { id: "EPIC_010_OLD", epic_num: 10, title: "Old", status: "active", updated_at: "2026-12-20T00:00:00Z" },
  { id: "EPIC_020_LIVE", epic_num: 20, title: "Live", status: "active", updated_at: "2026-12-27T03:00:00Z" },
];
const smallItems = [
  { uid: "EPIC_010_OLD/A-1", id: "A-1", epic_id: "EPIC_010_OLD", item_kind: "card", stage: "S1", title: "A1", status: "todo", effective_status: "ready", updated_at: "2026-12-20T00:00:00Z" },
];
const smallSnap = { meta: { repo_id: "big" }, epics, items: smallItems, board: { presence: [] }, progress_map: { nodes: smallItems, edges: [] } };
app.state.progressMapEpic = null;
app.state.progressMapAutoFollow = true;
app.state.tab = "overview";
renderFn(host, smallSnap, {});
assert.strictEqual(app.state.progressMapEpic, "EPIC_010_OLD", "Even <=80-card repos must auto-focus the open/active epic instead of dumping All Epics");

// 2b. Small repo (23 cards) with higher-numbered 100%-complete epics + lower-numbered open epic defaults to the open epic
const atcEpics = [
  { id: "EPIC_004_PRD", epic_num: 4, title: "Prod", status: "complete", updated_at: "2026-12-31T08:00:00Z" },
  { id: "EPIC_003_HYG", epic_num: 3, title: "Hyg", status: "complete", updated_at: "2026-12-31T07:00:00Z" },
  { id: "EPIC_002_OPS", epic_num: 2, title: "Ops", status: "active", updated_at: "2026-12-31T09:00:00Z" },
];
const atcItems = [
  { uid: "EPIC_004_PRD/S1-01", id: "S1-01", epic_id: "EPIC_004_PRD", item_kind: "card", stage: "S1", title: "Done 1", status: "done", effective_status: "done", updated_at: "2026-12-31T08:00:00Z" },
  { uid: "EPIC_003_HYG/S1-01", id: "S1-01", epic_id: "EPIC_003_HYG", item_kind: "card", stage: "S1", title: "Done 2", status: "done", effective_status: "done", updated_at: "2026-12-31T07:00:00Z" },
  { uid: "EPIC_002_OPS/S2-04", id: "S2-04", epic_id: "EPIC_002_OPS", item_kind: "card", stage: "S2", title: "Ready", status: "todo", effective_status: "ready", updated_at: "2026-12-31T09:00:00Z" },
];
assert.strictEqual(
  app.pickDefaultProgressMapEpic(atcItems, atcEpics, { snapshot: { epics: atcEpics, items: atcItems, board: { presence: [] } } }),
  "EPIC_002_OPS",
  "Small repo must focus open EPIC_002_OPS instead of All Epics or completed EPIC_004_PRD"
);
app.state.progressMapEpic = "EPIC_010_OLD";
app.state.progressMapAutoFollow = true;

const bigItems = [
  ...smallItems,
  { uid: "EPIC_020_LIVE/L-1", id: "L-1", epic_id: "EPIC_020_LIVE", item_kind: "card", stage: "S1", title: "Live Card", status: "in_progress", effective_status: "claimed", claimed: true, claimed_by: "worker-1", started_at: "2026-12-27T03:00:00Z", updated_at: "2026-12-27T03:55:00Z" },
];
for (let i = 0; i < 90; i += 1) {
  bigItems.push({ uid: `EPIC_010_OLD/D-${i}`, id: `D-${i}`, epic_id: "EPIC_010_OLD", item_kind: "card", stage: "S1", title: `D${i}`, status: "done", effective_status: "done", updated_at: "2026-12-19T00:00:00Z" });
}
const bigSnap = {
  meta: { repo_id: "big" },
  epics,
  items: bigItems,
  board: { presence: [{ agent: "worker-1", epic: "EPIC_020_LIVE", card: "L-1", is_active: true }] },
  progress_map: { nodes: bigItems, edges: [] },
};
renderFn(host, bigSnap, {});
assert.strictEqual(app.state.progressMapEpic, "EPIC_020_LIVE", "Hydration to >80 cards must auto-switch from 'all' to live epic");

// 3. Gantt pulsing parity: live-swarm badge, stationary .pm-live-dot underneath hollow .pm-live-halo, unscheduled active pulse
const unschedLive = {
  uid: "EPIC_020_LIVE/U-1", id: "U-1", epic_id: "EPIC_020_LIVE", item_kind: "card", stage: "S1",
  title: "Unsched Live", status: "in_progress", effective_status: "claimed", claimed: true, claimed_by: "worker-1",
};
const ganttSnap = {
  meta: { repo_id: "big" },
  epics,
  items: [bigItems[1], unschedLive],
  board: { presence: [{ agent: "worker-1", epic: "EPIC_020_LIVE", card: "L-1", is_active: true }, { agent: "worker-1", epic: "EPIC_020_LIVE", card: "U-1", is_active: true }] },
  progress_map: { nodes: [bigItems[1], unschedLive], edges: [] },
};
const ganttSvg = app.buildGanttTimelineSvgString(app.buildProgressMapData(ganttSnap).nodes, [], { epics, snapshot: ganttSnap, nowMs: Date.parse("2026-12-27T04:00:00Z"), allowEpicZoom: false });
assert(ganttSvg.includes('data-pm-live-swarm-badge="true"'), "Gantt must render .pm-live-swarm-badge for live-swarm epic");
assert(ganttSvg.includes('class="pm-live-halo"') && ganttSvg.includes('fill="none"'), "Gantt .pm-live-halo must be a hollow ring");
assert(ganttSvg.includes('class="pm-live-dot"'), "Gantt must render stationary solid .pm-live-dot underneath pulsing halo");
assert(ganttSvg.includes('pm-unscheduled-chip pm-node-live'), "Gantt unscheduled active card must carry pm-node-live class");

// 4. Escape guard: visible #modulesDropdown blocks Progress Map zoom-out
app.state.progressMapPrevScope = "__active__";
app.state.progressMapEpic = "EPIC_020_LIVE";
openOverlay = true;
doc._dispatch({ type: "keydown", key: "Escape", preventDefault: () => {} });
assert.strictEqual(app.state.progressMapEpic, "EPIC_020_LIVE", "Escape must NOT zoom out Progress Map when #modulesDropdown is open");
openOverlay = false;
doc._dispatch({ type: "keydown", key: "Escape", preventDefault: () => {} });
assert.strictEqual(app.state.progressMapEpic, "__active__", "Escape must zoom out when no overlay is open");

// 5. All 4 background refresh paths guard #pmEpicSel dropdown focus
for (const marker of [
  'else if (state.tab === "overview" && !isProgressMapDropdownFocused()) renderOverview();',
  "if (!force && state.tab === \"overview\" && isProgressMapDropdownFocused())",
  "dlgOpen || typingSearch || isProgressMapDropdownFocused()",
  'if (state.doctorNoticeData && state.tab === "overview" && !isProgressMapDropdownFocused())',
]) {
  assert(appSrc.includes(marker), `Missing background dropdown guard: ${marker}`);
}

console.log("WAVE4A_MAP_UX_OK");
'''
    out = _run_node(script)
    assert "WAVE4A_MAP_UX_OK" in out
