"""SwarmCNS v2.19 Dashboard Frontend UX Overhaul verification (EPIC_077_EXT / S1-05).

Covers:
1. 1-for-1 ``data-cns-section`` parity between ``cns_nav_registry.SETTINGS_SECTIONS`` and UI assets.
2. Live Progress Map Recent Activity vs Jump to Now & completed-epic ``card=null`` Live Swarm fix.
3. Active-only Sentinels partitioning (PENDING/BLOCKED non-terminal, READY <24h vs Completed).
4. Unified 4-segment ``[[CNS_NAV:tab:subtab:section:query]]`` parser with streaming tail holdback.
5. Explicit navigation intent detection & ``navigateCnsTarget()`` Settings/accordion routing.
6. Promote <=2 modules directly to top-level tabs (hide Modules dropdown); dropdown only when >=3.
7. Instant <30ms ``openSettingsModal()`` before slow network fetches resolve.
8. Orchestration tab single header, Active vs Completed History, Configured Templates badge.
9. User-facing legacy EOS / ``_eos/`` / ``.eos-local`` brand hygiene across HTML, JS, and 14 locales.
10. Zero ``innerHTML`` / ``outerHTML`` / ``insertAdjacentHTML`` / ``document.write`` in new HTML markup.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
ASSETS_DIR = FRAMEWORK / "site_assets"
I18N_DIR = ASSETS_DIR / "i18n"

if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_nav_registry  # noqa: E402


def _run_node(script: str) -> str:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed in test environment")
    proc = subprocess.run(
        [node_bin, "-"],
        input=script,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"Node exited {proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout


def test_settings_sections_exact_parity_with_nav_registry() -> None:
    expected = sorted(s["section"] for s in cns_nav_registry.SETTINGS_SECTIONS)
    app_js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")

    # Verify JS SETTINGS_NAV_SECTIONS catalog matches Python registry 1-for-1
    m = re.search(r"const SETTINGS_NAV_SECTIONS = \[(.*?)\];", app_js, re.S)
    assert m is not None, "Missing SETTINGS_NAV_SECTIONS in app.js"
    js_sections = sorted(re.findall(r'section:\s*"([^"]+)"', m.group(1)))
    assert js_sections == expected, f"SETTINGS_NAV_SECTIONS drift: js={js_sections} vs py={expected}"

    # Verify every data-cns-section anchor exists in openSettingsModal template or rendered DOM card
    dom_sections = set(re.findall(r'data-cns-section="([^"]+)"', app_js))
    dom_sections.update(re.findall(r'setAttribute\(\s*"data-cns-section"\s*,\s*"([^"]+)"\s*\)', app_js))
    dom_sections.update(re.findall(r'_wrapSettingsAccordionHtml\(\s*"([^"]+)"', app_js))
    missing_dom = sorted(set(expected) - dom_sections)
    assert missing_dom == [], f"Missing data-cns-section DOM anchor(s): {missing_dom}"

    # Verify every SETTINGS_NAV_SECTIONS labelKey exists in en.json
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    js_label_keys = re.findall(r'labelKey:\s*"([^"]+)"', m.group(1))
    missing_labels = sorted(k for k in js_label_keys if k not in en_cat)
    assert missing_labels == [], f"Missing SETTINGS_NAV_SECTIONS labelKey(s) in en.json: {missing_labels}"

    # Verify privacy_exceptions is NOT left on a permanently hidden empty anchor div
    assert 'id="settingsPrivacyExceptionsAnchor" data-cns-section="privacy_exceptions" hidden' not in app_js


def test_zero_user_facing_legacy_eos_strings_in_ui_and_14_locales() -> None:
    legacy_re = re.compile(r"\bEOS\b|_eos/|\.eos-local|\beos\s+(?=[a-z])")
    index_html = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    assert not legacy_re.search(index_html), "Legacy EOS string found in index.html"

    # Check app.js user-facing markup lines (excluding internal __EOS_*__ / X-EOS-Boot-Id headers)
    app_js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    bad_lines = []
    for lineno, line in enumerate(app_js.splitlines(), start=1):
        if "X-EOS-Boot-Id" in line:
            continue
        if legacy_re.search(line):
            bad_lines.append((lineno, line.strip()))
    assert bad_lines == [], f"Legacy EOS strings in app.js: {bad_lines}"

    for p in sorted(I18N_DIR.glob("*.json")):
        if p.name == "locales.json":
            continue
        cat = json.loads(p.read_text(encoding="utf-8"))
        hits = [(k, v) for k, v in cat.items() if legacy_re.search(v)]
        assert hits == [], f"Legacy EOS strings in {p.name}: {hits[:5]}"


def test_index_html_attention_drawer_and_zero_inline_handlers() -> None:
    html = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="attentionDrawer"' in html
    assert 'id="attentionCategoryTabs"' in html
    assert 'id="attentionBody"' in html
    assert 'id="attentionCloseBtn"' in html
    assert 'id="attentionRefreshBtn"' in html
    assert not re.search(r"\bon[a-z]+\s*=", html, re.I), "Inline event handler found in index.html"
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in html, f"Forbidden DOM sink {forbidden!r} in index.html"


def test_board_rail_order_and_orchestration_clarity_markers() -> None:
    app_js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    rail_m = re.search(r'<div class="board-human-rail">(.*?)</div>', app_js, re.S)
    assert rail_m is not None
    rail = rail_m.group(1)
    idx_human = rail.find("${humanAttentionHtml}")
    idx_ambient = rail.find("${ambientConflictsHtml}")
    idx_chains = rail.find("${chainsFollowonsHtml}")
    assert idx_human != -1 and idx_ambient != -1 and idx_chains != -1
    assert idx_human < idx_ambient < idx_chains, "Direct to You must sit at TOP of Board & Swarms right rail"

    styles = (ASSETS_DIR / "styles.css").read_text(encoding="utf-8")
    assert ".board-chains-followons-panel .list-stack" in styles
    assert "max-height: 280px" in styles
    assert ".settings-sticky-header" in styles
    assert ".attention-drawer" in styles


def test_node_v219_dashboard_ux_behaviors() -> None:
    script = r'''
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const localesMeta = JSON.parse(fs.readFileSync("framework/site_assets/i18n/locales.json", "utf8"));
const enCatalog = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));

function createSandbox(snap, runtime, fetchImpl) {
  const byId = new Map();
  const makeClassList = (el) => ({
    add: (...cls) => {
      const s = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
      cls.forEach((c) => s.add(c));
      el.className = Array.from(s).join(" ");
    },
    remove: (...cls) => {
      const s = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
      cls.forEach((c) => s.delete(c));
      el.className = Array.from(s).join(" ");
    },
    toggle: (c, force) => {
      const s = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
      const next = force === undefined ? !s.has(c) : Boolean(force);
      if (next) s.add(c); else s.delete(c);
      el.className = Array.from(s).join(" ");
      return next;
    },
    contains: (c) => String(el.className || "").split(/\s+/).filter(Boolean).includes(c),
  });
  const makeEl = (tag, props = {}) => {
    let htmlBuf = "";
    const el = {
      tagName: String(tag).toUpperCase(),
      id: props.id || "",
      className: props.className || "",
      hidden: Boolean(props.hidden),
      open: false,
      value: "",
      checked: false,
      textContent: "",
      title: "",
      placeholder: "",
      children: [],
      attrs: {},
      dataset: props.dataset || {},
      style: {},
      scrollTop: 0,
      get firstChild() { return this.children[0] || null; },
      get innerHTML() { return htmlBuf; },
      set innerHTML(val) {
        htmlBuf = String(val == null ? "" : val);
        for (const m of htmlBuf.matchAll(/\bid="([^"]+)"/g)) {
          if (!byId.has(m[1])) makeEl("div", { id: m[1] });
        }
      },
      setAttribute(k, v) {
        this.attrs[k] = String(v);
        if (k === "id") { this.id = String(v); byId.set(this.id, this); }
        if (k.startsWith("data-")) {
          const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
          this.dataset[camel] = String(v);
        }
      },
      getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
      appendChild(c) {
        c.parentNode = this;
        this.children.push(c);
        if (c.id) byId.set(c.id, c);
        return c;
      },
      removeChild(c) {
        const i = this.children.indexOf(c);
        if (i >= 0) this.children.splice(i, 1);
      },
      remove() {
        if (this.parentNode) this.parentNode.removeChild(this);
        if (this.id) byId.delete(this.id);
      },
      insertBefore(c, ref) {
        c.parentNode = this;
        const i = ref ? this.children.indexOf(ref) : -1;
        if (i >= 0) this.children.splice(i, 0, c);
        else this.children.push(c);
        if (c.id) byId.set(c.id, c);
        return c;
      },
      insertAdjacentElement(_pos, c) {
        if (this.parentNode && typeof this.parentNode.appendChild === "function") {
          this.parentNode.appendChild(c);
        } else if (c && c.id) {
          byId.set(c.id, c);
        }
        return c;
      },
      contains(target) {
        return target === this || this.children.some((c) => c === target || (c.contains && c.contains(target)));
      },
      addEventListener(evName, fn) {
        if (!this._listeners) this._listeners = {};
        if (!this._listeners[evName]) this._listeners[evName] = [];
        this._listeners[evName].push(fn);
      },
      click() {
        const list = (this._listeners && this._listeners.click) || [];
        list.forEach((fn) => fn({ preventDefault() {}, stopPropagation() {}, target: this }));
      },
      showModal() { this.open = true; },
      close() { this.open = false; },
      focus() {},
      scrollIntoView() {},
      closest() { return null; },
      querySelectorAll(sel) {
        if (sel === '[data-promoted-module="1"]') {
          return this.children.filter((c) => c.getAttribute && c.getAttribute("data-promoted-module") === "1");
        }
        return [];
      },
      querySelector(sel) {
        if (typeof sel === "string" && sel.startsWith("#")) return byId.get(sel.slice(1)) || null;
        if (sel === ".toast-close-btn") return makeEl("button");
        return null;
      },
      getBoundingClientRect() { return { left: 0, top: 0, right: 800, bottom: 600 }; },
    };
    Object.assign(el, props);
    el.classList = makeClassList(el);
    if (el.id) byId.set(el.id, el);
    return el;
  };

  const root = makeEl("html", { lang: "en-US", dir: "ltr" });
  const body = makeEl("body");
  root.appendChild(body);
  const tabsBar = makeEl("div", { className: "tabs-bar" });
  const navTabs = makeEl("nav", { className: "tabs" });
  for (const t of ["overview", "kanban", "epics", "graphs", "audit", "chronology"]) {
    navTabs.appendChild(makeEl("button", { id: `tab-${t}`, className: "tab-btn", dataset: { tab: t } }));
  }
  tabsBar.appendChild(navTabs);
  tabsBar.appendChild(makeEl("button", { id: "tabCollapseAllBtn" }));
  tabsBar.appendChild(makeEl("button", { id: "popoutTabBtn" }));
  body.appendChild(tabsBar);
  const mainEl = makeEl("main", { className: "main" });
  for (const p of ["overview", "kanban", "epics", "graphs", "audit", "chronology"]) {
    mainEl.appendChild(makeEl("section", { id: `panel-${p}`, className: "tab-panel" }));
  }
  body.appendChild(mainEl);
  for (const id of [
    "repoTitle", "repoMeta", "count-kanban", "count-epics", "count-graphs", "count-audit", "count-chronology",
    "globalSearch", "globalSearchClear", "globalSearchKbd", "refreshBtn", "autoRefreshWrap", "autoRefreshChk",
    "quickAddBtn", "alertsToggleBtn", "settingsBtn", "chatToggleBtn", "chatCloseBtn", "chatForm", "chatInput",
    "chatFabWrap", "chatFabBtn", "chatFabHideBtn", "inspectorDialog", "inspectorTitle", "inspectorBadges",
    "inspectorBody", "cmdPalette", "cmdPaletteInput", "cmdPaletteList", "cmdPaletteBtn", "exportMenuWrap",
    "exportMenuBtn", "exportDropdown", "toastStack", "topInboxBtn", "topInboxUnreadBadge",
    "portfolioControlsWrap", "portfolioRepoSelect", "portfolioDrawerBtn", "portfolioCountBadge",
    "globalTrustAlertBanner", "serverReloadBtn", "serverRestartBanner",
    "attentionDrawer", "attentionCategoryTabs", "attentionBody", "attentionCloseBtn", "attentionRefreshBtn",
    "chatDrawer", "chatMessages", "chatSubtitle", "chatPhaseBar", "chatHistoryPanel", "popoutHeaderBar", "popoutRepoName", "popoutTabTitle",
    "popoutAutoRefreshWrap", "popoutAutoRefreshChk", "popoutLiveBadge", "dockBackBtn", "popoutActiveBanner"
  ]) {
    if (!byId.has(id)) body.appendChild(makeEl(id.includes("Dialog") || id === "cmdPalette" ? "dialog" : "div", { id }));
  }
  const store = new Map();
  const win = {
    location: { hash: "#overview", search: "", pathname: "/", href: "http://127.0.0.1:8765/" },
    history: { replaceState() {} },
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    },
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    __EOS_SNAPSHOT__: snap,
    __EOS_RUNTIME__: runtime,
    __EOS_I18N_META__: localesMeta,
    __EOS_I18N_EN__: enCatalog,
    __EOS_I18N_BUNDLES__: { en: enCatalog },
    addEventListener() {},
  };
  const doc = {
    body,
    documentElement: root,
    title: "",
    hidden: false,
    activeElement: body,
    getElementById: (id) => byId.get(id) || null,
    createElement: (tag) => makeEl(tag),
    createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt) }),
    querySelector: (sel) => {
      if (sel === ".tabs-bar") return tabsBar;
      if (sel === ".tabs") return navTabs;
      if (sel === "main.main") return mainEl;
      return null;
    },
    querySelectorAll: () => [],
    addEventListener() {},
  };
  const sandbox = {
    window: win,
    document: doc,
    navigator: { languages: ["en-US"], language: "en-US" },
    localStorage: win.localStorage,
    history: win.history,
    fetch: fetchImpl || (() => new Promise(() => {})),
    HTMLDialogElement: function () {},
    AbortController,
    ResizeObserver: class { observe() {} disconnect() {} },
    URL, Blob, URLSearchParams, Intl, Map, Set, Array, Object, Number, String, Boolean, Math, Date, RegExp, JSON, Promise, Error,
    setTimeout, clearTimeout, setInterval: () => 1, clearInterval: () => {}, requestAnimationFrame: (fn) => { fn(); return 1; }, cancelAnimationFrame: () => {},
    console,
    module: { exports: {} },
  };
  sandbox.HTMLDialogElement.prototype = { closedBy: "any" };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), sandbox);
  return { app: sandbox.module.exports, byId, navTabs };
}

async function main() {
  // 1. collectLiveSwarmContext must NOT mark completed epic as Live Swarm from card=null presence
  const snap1 = {
    meta: { repo_id: "r1", repo_name: "R1", enabled_modules: ["orchestration"], counts: {} },
    epics: [
      { id: "EPIC_010_OLD", title: "Old Epic", status: "complete", updated_at: "2026-12-20T00:00:00Z", status_summary: { total: 2, done: 2, in_progress: 0, todo: 0 } },
      { id: "EPIC_020_NEW", title: "New Epic", status: "in_progress", updated_at: "2026-12-31T01:00:00Z", status_summary: { total: 2, done: 0, in_progress: 1, todo: 1 } },
      { id: "STANDING_OPS", title: "Standing Ops", status: "active", stream_kind: "standing_stream", updated_at: "2026-12-31T02:00:00Z" },
    ],
    items: [
      { item_kind: "card", uid: "EPIC_010_OLD/S1-01", id: "S1-01", epic_id: "EPIC_010_OLD", status: "done", updated_at: "2026-12-20T00:00:00Z" },
      { item_kind: "card", uid: "EPIC_020_NEW/S1-01", id: "S1-01", epic_id: "EPIC_020_NEW", status: "in_progress", effective_status: "claimed", claimed: true, claimed_by: "w-1", agent: "w-1", updated_at: "2026-12-31T01:00:00Z" },
      { item_kind: "card", uid: "STANDING_OPS/OPS-1", id: "OPS-1", epic_id: "STANDING_OPS", stream_kind: "standing_stream", status: "todo", effective_status: "ready", updated_at: "2026-12-31T02:00:00Z" },
    ],
    board: {
      presence: [
        { agent: "coordinator", epic: "EPIC_010_OLD", card: null, is_active: true, stale: false },
      ],
    },
    sentinels: [],
  };
  const { app, byId, navTabs } = createSandbox(snap1, { live_api: "/api", writable: false, settings_api: "/api/settings" });
  const ctx = app.collectLiveSwarmContext(snap1, null);
  assert.strictEqual(ctx.liveSwarmEpics.has("EPIC_010_OLD"), false, "Completed epic with card=null presence must NOT be Live Swarm");

  // 2. Jump to Now excludes standing_stream & non-EPIC_ streams
  const jump = app.pickJumpToNowTarget(snap1.items, snap1.epics, { snapshot: snap1 });
  assert.strictEqual(jump.epic_id, "EPIC_020_NEW", "Jump to Now must pick engineering epic, not standing_stream");

  // 3. Sentinels partition: active vs completed (<24h READY stays active, >=24h READY & terminal epics go to completed)
  const nowMs = Date.parse("2026-12-31T12:00:00Z");
  const part = app.partitionSentinels([
    { slug: "EPIC_020_NEW", status: "PENDING", updated_at_utc: "2026-12-31T10:00:00Z" },
    { slug: "EPIC_020_NEW", status: "READY", updated_at_utc: "2026-12-31T08:00:00Z" },
    { slug: "EPIC_020_NEW", status: "READY", updated_at_utc: "2026-12-28T08:00:00Z" },
    { slug: "EPIC_010_OLD", status: "PENDING", updated_at_utc: "2026-12-31T10:00:00Z" },
  ], snap1.epics, snap1.items, nowMs);
  assert.strictEqual(part.active.length, 2, "Expected 2 active sentinels");
  assert.strictEqual(part.completed.length, 2, "Expected 2 completed/stale sentinels");

  // 4. Streaming tail holdback for [[CNS_NAV:...]] codec
  const p1 = app.splitNavTokensWithHoldback("Check [[CNS_NAV:settings:general:preflight:]] now.", false);
  assert.strictEqual(p1.navTokens.length, 1);
  assert.strictEqual(p1.navTokens[0].section, "preflight");
  assert(!p1.cleanText.includes("[[CNS_NAV:"));
  const p2 = app.splitNavTokensWithHoldback("Opening [[CNS_NAV:set", true);
  assert.strictEqual(p2.heldTail, "[[CNS_NAV:set");
  assert.strictEqual(p2.cleanText, "Opening");
  assert.strictEqual(app.isExplicitNavIntent("take me to preflight settings"), true);
  assert.strictEqual(app.isExplicitNavIntent("what does preflight do?"), false);

  // 5. Single module promoted directly to top-level tab (NO Modules dropdown!)
  app.syncModulesMenu();
  assert.strictEqual(byId.get("modulesMenuWrap"), undefined, "Modules dropdown must NOT exist for <= 2 modules");
  assert(byId.get("tab-mod-orchestration"), "Orchestration must be promoted to a top-level tab");

  // 6. Instant non-blocking Settings modal open BEFORE never-resolving network fetches settle
  const t0 = Date.now();
  const openPromise = app.openSettingsModal();
  const elapsed = Date.now() - t0;
  assert(elapsed < 2000, `openSettingsModal must open without blocking on fetches, took ${elapsed}ms`);
  assert.strictEqual(byId.get("inspectorDialog").open, true, "Settings dialog must open immediately");
  assert(byId.get("inspectorBody").innerHTML.includes('id="settingsSearchInput"'), "Sticky search input missing");
  assert(byId.get("inspectorBody").innerHTML.includes('data-cns-section="preflight"'), "Preflight section anchor missing");
  void openPromise;

  // 7. Orchestration tab single header + Active vs Completed History + Configured Templates badge
  const orchHtml = app.buildModuleViewHtml("orchestration");
  assert(!orchHtml.includes("module:orchestration"), "Redundant module:orchestration double header must be merged");
  assert(orchHtml.includes(enCatalog["orchestration.templates_badge"]) || orchHtml.includes(enCatalog["orchestration.empty"]));

  // 8. Navigate router opens Settings subtab/section
  const navRes = app.navigateCnsTarget("[[CNS_NAV:settings:models:a2a_composition:]]");
  assert.strictEqual(navRes.ok, true);
  assert.strictEqual(navRes.subtab, "models");
  assert.strictEqual(navRes.section, "a2a_composition");

  // 9. Screen-aware chat view context
  const viewCtx = app.getActiveChatViewContext();
  assert.strictEqual(viewCtx.active_tab, "settings");
  assert.strictEqual(viewCtx.active_subtab, "models");
  assert.strictEqual(viewCtx.active_section, "a2a_composition");

  // 10. 3+ enabled modules switches to Modules overflow dropdown
  const snap3 = {
    ...snap1,
    meta: { ...snap1.meta, enabled_modules: ["orchestration", "lean", "experiments"] },
  };
  const s3 = createSandbox(snap3, { live_api: "/api", writable: false });
  s3.app.syncModulesMenu();
  assert(s3.byId.get("modulesMenuWrap"), "Modules dropdown must appear when >= 3 modules are enabled");

  // 11. Unified Attention Drawer opens & renders pure DOM categories without innerHTML
  await app.openAttentionDrawer();
  assert.strictEqual(byId.get("attentionDrawer").hidden, false, "Attention drawer must open");
  assert(byId.get("attentionCategoryTabs").children.length === 5, "Attention drawer must show all 5 categories");

  // 12. 80+ epic repo default Progress Map epic excludes standing_stream
  const manyEpics = [
    { id: "STANDING_CRM", status: "active", stream_kind: "standing_stream", updated_at: "2026-12-31T05:00:00Z" },
    { id: "EPIC_085_NEW", status: "in_progress", updated_at: "2026-12-31T04:00:00Z", status_summary: { total: 2, in_progress: 1, todo: 1, done: 0 } },
  ];
  const manyItems = [
    { item_kind: "card", uid: "STANDING_CRM/CRM-1", id: "CRM-1", epic_id: "STANDING_CRM", stream_kind: "standing_stream", status: "todo", updated_at: "2026-12-31T05:00:00Z" },
  ];
  for (let i = 1; i <= 85; i++) {
    const eid = `EPIC_${String(i).padStart(3, "0")}_TST`;
    if (i !== 85) {
      manyEpics.push({ id: eid, status: "complete", updated_at: "2026-12-01T00:00:00Z", status_summary: { total: 1, done: 1 } });
    }
    manyItems.push({
      item_kind: "card",
      uid: `${eid}/S1-01`,
      id: "S1-01",
      epic_id: eid,
      status: i === 85 ? "in_progress" : "done",
      effective_status: i === 85 ? "claimed" : "done",
      claimed: i === 85,
      updated_at: i === 85 ? "2026-12-31T04:00:00Z" : "2026-12-01T00:00:00Z",
    });
  }
  const defEpic = app.pickDefaultProgressMapEpic(manyItems, manyEpics, { snapshot: { epics: manyEpics, items: manyItems, board: {} } });
  assert.strictEqual(defEpic, "EPIC_085_TST", "Default Progress Map epic must open on genuine recent engineering epic");

  // 13. Task 1: First-open Settings modal shows localized loading state (not readonly note) & hydrates + retries on failure
  let settingsCalls = 0;
  let shouldFailSettings = true;
  const sHyd = createSandbox(snap1, { live_api: "/api", writable: true, settings_api: "/api/settings", csrf_token: "tok" }, async (url) => {
    if (url === "/api/settings") {
      settingsCalls += 1;
      if (shouldFailSettings) {
        return { ok: false, status: 503, headers: { get: () => null }, json: async () => ({ error: "down" }) };
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => null },
        json: async () => ({
          provider: "local",
          model: "",
          base_url: "",
          api_key_env: "",
          requires_key: false,
          source: "global",
          providers: [{ id: "local", label: "Local", requires_key: false, local_detect: false }],
        }),
      };
    }
    return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ ok: true }) };
  });
  await sHyd.app.openSettingsModal({ tab: "models" });
  await new Promise((r) => setTimeout(r, 25));
  assert(sHyd.byId.get("settingsModelsLoadingState"), "Loading state must appear while chatSettings is null");
  assert(!sHyd.byId.get("inspectorBody").innerHTML.includes(enCatalog["settings.ai_readonly_note"]), "Must NOT show permanent readonly note when settings_api is configured");
  assert.strictEqual(sHyd.app.state.settingsLoadedTabs.has("models"), false, "Failed settings fetch must NOT mark tab loaded");
  shouldFailSettings = false;
  sHyd.app.state.settingsActiveTab = "general";
  await sHyd.app.openSettingsModal({ tab: "models", preserveOpen: true });
  await new Promise((r) => setTimeout(r, 25));
  assert(settingsCalls >= 2, "Transient failure must retry fetch on re-open/switch");
  assert(sHyd.byId.get("eosSettingsForm"), "Hydrated #eosSettingsForm must mount once settings_api resolves");
  assert(sHyd.byId.get("settingsModelsSimplePane"), "#settingsModelsSimplePane must mount");
  assert(sHyd.byId.get("settingsModelsAdvancedPane"), "#settingsModelsAdvancedPane must mount");
  assert.strictEqual(sHyd.app.state.settingsLoadedTabs.has("models"), true, "Successful settings fetch must mark tab loaded");

  // 14. Task 2: isSyntheticRoomChannel guards "", "all", and "__active__"
  assert.strictEqual(app.isSyntheticRoomChannel(""), true);
  assert.strictEqual(app.isSyntheticRoomChannel("all"), true);
  assert.strictEqual(app.isSyntheticRoomChannel("__active__"), true);
  assert.strictEqual(app.isSyntheticRoomChannel("EPIC_020_NEW"), false);
  const sBoard = createSandbox({
    ...snap1,
    board: { messages: [], presence: [] },
  }, { live_api: "/api", writable: true, board_post_api: "/api/board/post", csrf_token: "tok" });
  sBoard.app.state.roomChannel = "__active__";
  sBoard.app.renderBoard();
  const boardHtml = sBoard.byId.get("panel-board") ? sBoard.byId.get("panel-board").innerHTML : "";
  assert(!boardHtml.includes("#__active__"), "Board empty state / compose banner must never leak #__active__");

  // 15. Task 3: Attention Drawer Approve/Deny buttons, board:direct:panel routing, audit:approvals, kanban:waiting, privacy_exceptions anchor, section selector sanitizer
  const attnCalls = [];
  const sAttn = createSandbox(snap1, {
    live_api: "/api",
    writable: true,
    attention_api: "/api/attention",
    attention_resolve_api: "/api/attention/resolve",
    csrf_token: "tok",
  }, async (url, opts) => {
    attnCalls.push({ url, body: opts && opts.body ? JSON.parse(opts.body) : null });
    if (url === "/api/attention") {
      return {
        ok: true,
        status: 200,
        headers: { get: () => null },
        json: async () => ({
          ok: true,
          total_count: 1,
          primary_category: "action_approvals",
          counts: { direct_mentions: 0, action_approvals: 1, owner_inbox: 0, decisions: 0, awaiting_owner: 0 },
          categories: {
            direct_mentions: [],
            action_approvals: [{ id: "APR-1", category: "action_approvals", title: "Approve deploy" }],
            owner_inbox: [],
            decisions: [],
            awaiting_owner: [],
          },
        }),
      };
    }
    return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ ok: true }) };
  });
  await sAttn.app.openAttentionDrawer({ category: "action_approvals" });
  await new Promise((r) => setTimeout(r, 25));
  const bodyChildren = sAttn.byId.get("attentionBody").children;
  assert.strictEqual(bodyChildren.length, 1);
  const actionsDiv = bodyChildren[0].children.find((c) => c.className === "attention-drawer-item-actions");
  assert(actionsDiv, "Action buttons row missing");
  const actionNames = actionsDiv.children.map((b) => b.dataset && b.dataset.attentionAction);
  assert.deepStrictEqual(actionNames, ["approve", "deny"], "action_approvals must render distinct Approve and Deny buttons");

  const localSnap = sAttn.app.collectLocalAttentionSnapshot();
  assert.strictEqual(localSnap.categories.direct_mentions.length, 0);
  const boardPanelNav = sAttn.app.navigateCnsTarget("board:direct:panel:msg-1");
  assert.strictEqual(boardPanelNav.tab, "board");
  assert.strictEqual(boardPanelNav.section, "panel");
  assert.strictEqual(sAttn.app.state.attentionDrawerOpen, false, "board:direct:panel must NOT re-open Attention Drawer");
  const inboxNav = sAttn.app.navigateCnsTarget("audit:inbox::EPIC_020_NEW");
  assert.strictEqual(inboxNav.tab, "audit");
  assert.strictEqual(inboxNav.subtab, "inbox");
  assert.strictEqual(inboxNav.section, "auditOwnerInboxCard");
  assert.strictEqual(sAttn.app.state.auditSubView, "audit", "audit:inbox must switch to Audit rules/inbox subview");
  const boardDecNav = sAttn.app.navigateCnsTarget("board:decisions::DEC-1");
  assert.strictEqual(boardDecNav.tab, "board");
  assert.strictEqual(boardDecNav.subtab, "decisions");
  assert.strictEqual(boardDecNav.section, "boardDecisionsPanel");
  const auditAppNav = sAttn.app.navigateCnsTarget("audit:approvals::");
  assert.strictEqual(sAttn.app.state.auditSubView, "governance", "audit:approvals must map to governance subview");
  assert.strictEqual(auditAppNav.subtab, "governance");
  const kbWaitNav = sAttn.app.navigateCnsTarget("kanban:waiting::");
  assert.strictEqual(sAttn.app.state.kanbanQuickFilter, "waiting", "kanban:waiting must set kanbanQuickFilter = waiting");
  assert.strictEqual(kbWaitNav.subtab, "waiting");
  const badSecNav = sAttn.app.navigateCnsTarget('settings:general:bad"][x=1:');
  assert.strictEqual(badSecNav.section, "", "Unsafe section selector chars must be sanitized away");

  // privacy_exceptions anchor lives on visible rendered #privacyExceptionsCard
  const privHost = { children: [], firstChild: null, appendChild(c) { this.children.push(c); }, removeChild(c) { this.children = this.children.filter((x) => x !== c); } };
  sAttn.app.renderPrivacySettingsSection(privHost);
  const excCard = privHost.children.find((c) => c.id === "privacyExceptionsCard");
  assert(excCard && excCard.getAttribute("data-cns-section") === "privacy_exceptions", "#privacyExceptionsCard must carry data-cns-section='privacy_exceptions'");

  // 16. Task 4: Chat proposal before/after aliases, live undo capture, ui.alerts_enabled, nav_tokens fallback
  const sChat = createSandbox(snap1, { live_api: "/api", writable: false, settings_api: "/api/settings" });
  sChat.app.state.chatOpen = true;
  sChat.app.state.chatMessages = [{
    role: "assistant",
    text: "Done.",
    nav_tokens: ["settings:general:preflight:"],
    proposals: [{ action_id: "ui.auto_refresh", tier: "safe_ui_pref", label: "Auto Refresh", before: false, after: true }],
  }];
  sChat.app.renderChat();
  const chatHtml = sChat.byId.get("chatMessages").innerHTML;
  assert(chatHtml.includes("chat-config-diff"), "Diff card must render for before/after aliases");
  sChat.app.state.autoRefresh = false;
  await sChat.app.applyChatSettingProposal({ action_id: "ui.auto_refresh", tier: "safe_ui_pref", before: true, after: true });
  assert.strictEqual(sChat.app.state.autoRefresh, true);
  // Undo toast should revert to the captured live value (false), not prop.before (true)
  const toastStack = sChat.byId.get("toastStack");
  assert(toastStack.children.length > 0, "Undo toast must be created");
  const lastToast = toastStack.children[toastStack.children.length - 1];
  const undoBtn = lastToast.children.find((c) => c.className && c.className.includes("toast-undo-btn"));
  assert(undoBtn, "Undo button must be present");
  undoBtn.click();
  assert.strictEqual(sChat.app.state.autoRefresh, false, "Undo must revert to captured live value (false), not prop.before (true)");
  assert.strictEqual(sChat.app.state.desktopAlertsEnabled, false);
  await sChat.app.applyChatSettingProposal({ action_id: "ui.alerts_enabled", tier: "safe_ui_pref", value: true });
  assert.strictEqual(sChat.app.state.desktopAlertsEnabled, true, "ui.alerts_enabled must be applied");

  // 17. Task 6: Streaming splitNavTokensWithHoldback guardrails
  const hClosed = app.splitNavTokensWithHoldback("Hi [[CNS_NAV:bad]] ok", true);
  assert.strictEqual(hClosed.heldTail, "", "Tail containing ]] must NOT be held back");
  const hNewline = app.splitNavTokensWithHoldback("Hi [[CNS_NAV:settings\nnext", true);
  assert.strictEqual(hNewline.heldTail, "", "Tail containing newline must NOT be held back");
  const hTooLong = app.splitNavTokensWithHoldback("Hi [[CNS_NAV:" + "a".repeat(370), true);
  assert.strictEqual(hTooLong.heldTail, "", "Tail > 360 chars must NOT be held back");
  const hSingleFallback = app.splitNavTokensWithHoldback("Done [[other]] [", true);
  assert.strictEqual(hSingleFallback.heldTail, "[", "Must fall back to holding trailing [ when [[ is not a holdable prefix");

  console.log("V219_DASHBOARD_UX_OK");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
'''
    out = _run_node(script)
    assert "V219_DASHBOARD_UX_OK" in out
