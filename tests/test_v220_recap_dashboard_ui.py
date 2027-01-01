"""Automated UI & behavioral tests for EPIC_080_RCP S2-02:
- Pure-DOM Recap Drawer (#recapDrawer), topbar toggle, Cmd+K, Escape-to-close
- Anti-YOLO Decision Briefs inside #attentionDrawer + custom 3rd-option reply
- Overview Active Workstreams strip (capped 5-10) + FTS5 Cross-Session Finder
- Graphs Tab All-Epics view-mode stability (DAG, Knowledge, Hebbian)
- Kanban fast /api/kanban.json progressive hydration & lifecycle dedup
- 14-locale key parity, RTL-safe CSS, and gitleaks hygiene
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ASSETS_DIR = ROOT / "framework" / "site_assets"
I18N_DIR = ASSETS_DIR / "i18n"

EXPECTED_LOCALES = (
    "en",
    "es",
    "fr",
    "de",
    "pt",
    "ja",
    "zh",
    "zh-TW",
    "ar",
    "ko",
    "hi",
    "it",
    "nl",
    "he",
)

NEW_I18N_KEYS = (
    "attention.brief_flags_label",
    "attention.brief_rec_label",
    "attention.brief_recommended_badge",
    "attention.custom_option_aria",
    "attention.custom_option_placeholder",
    "attention.custom_option_required",
    "attention.custom_option_submit",
    "attention.risk_critical",
    "attention.risk_high",
    "attention.risk_low",
    "attention.risk_medium",
    "graphs.optin_canvas_btn",
    "graphs.optin_canvas_hint",
    "graphs.optin_macro_btn",
    "graphs.optin_macro_hint",
    "progressive.kanban_fast_badge",
    "recap.close_aria",
    "recap.compact_view",
    "recap.copied_toast",
    "recap.copy_failed_toast",
    "recap.copy_md",
    "recap.drawer_aria",
    "recap.drilldown_label",
    "recap.empty_section",
    "recap.expand_full",
    "recap.line_count_badge",
    "recap.load_error",
    "recap.loading",
    "recap.not_found",
    "recap.open_attention",
    "recap.open_board",
    "recap.open_card",
    "recap.open_decision",
    "recap.open_spec",
    "recap.scope_aria",
    "recap.scope_epic_prefix",
    "recap.scope_repo",
    "recap.scope_session_prefix",
    "recap.scope_workstream_prefix",
    "recap.section_artifacts",
    "recap.section_decisions",
    "recap.section_frontier",
    "recap.section_goal",
    "recap.section_risks",
    "recap.subtitle",
    "recap.title",
    "topbar.recap",
    "topbar.recap_title",
    "workstreams.count_badge",
    "workstreams.empty",
    "workstreams.finder_aria",
    "workstreams.finder_clear",
    "workstreams.finder_empty",
    "workstreams.finder_error",
    "workstreams.finder_loading",
    "workstreams.finder_placeholder",
    "workstreams.heading",
    "workstreams.recap_btn",
)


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
    assert proc.returncode == 0, f"Node exited {proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return proc.stdout


def test_html_recap_drawer_and_pure_dom_invariants() -> None:
    html = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="recapToggleBtn"' in html
    assert 'aria-controls="recapDrawer"' in html
    assert 'id="recapDrawer"' in html
    assert 'id="recapScopeSelect"' in html
    assert 'id="recapExpandBtn"' in html
    assert 'id="recapCopyBtn"' in html
    assert 'id="recapRefreshBtn"' in html
    assert 'id="recapCloseBtn"' in html
    assert 'id="recapBody"' in html
    assert 'id="recapFooterLinks"' in html
    # Zero inline on*= handlers anywhere in the new recap drawer block
    m = re.search(r'<aside id="recapDrawer"[\s\S]*?</aside>', html)
    assert m is not None
    recap_block = m.group(0)
    assert not re.search(r"\bon[a-z]+\s*=", recap_block, re.IGNORECASE)

    # Pure-DOM audit on new JS helper functions in app.js
    js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    marker_start = js.index("function _renderAttentionBriefDom(")
    marker_end = js.index("function getActiveChatViewContext(")
    new_block = js[marker_start:marker_end]
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "dangerouslySetInnerHTML"):
        assert forbidden not in new_block, f"Forbidden DOM sink {forbidden!r} in new S2-02 UI code"
    assert not re.search(r'\.setAttribute\(\s*["\']on[a-z]+', new_block, re.IGNORECASE)

    # Escape-to-close and Cmd+K entry wired
    assert 'ev.key === "Escape" && state.recapDrawerOpen' in js
    assert 't("recap.title")' in js
    assert "openRecapDrawer" in js


def test_css_rtl_safe_logical_properties_for_new_components() -> None:
    css = (ASSETS_DIR / "styles.css").read_text(encoding="utf-8")
    marker = "/* --- EPIC_080_RCP:"
    idx = css.index(marker)
    section = css[idx:]
    assert ".recap-drawer" in section
    assert ".attention-brief" in section
    assert ".overview-workstreams-strip" in section
    assert ".ws-finder-results" in section
    assert ".graph-optin-chip" in section
    assert "inline-size" in section
    assert "border-inline-start" in section
    assert "margin-inline-start" in section
    # Avoid hard left/right directional borders/paddings in new block
    assert "border-left" not in section
    assert "border-right" not in section
    assert "padding-left" not in section
    assert "padding-right" not in section


def test_14_locale_s202_keys_and_gitleaks_hygiene() -> None:
    for code in EXPECTED_LOCALES:
        cat_path = I18N_DIR / f"{code}.json"
        assert cat_path.is_file()
        data = json.loads(cat_path.read_text(encoding="utf-8"))
        for k in NEW_I18N_KEYS:
            assert k in data, f"{code}.json missing {k}"
            val = data[k]
            assert isinstance(val, str) and val.strip(), f"{code}.json empty value for {k}"
            if k.lower().endswith("key"):
                assert "2" not in val, f"Avoid digit 2 in key-named value {code}.{k}"


def test_node_recap_drawer_attention_brief_workstreams_graphs_and_kanban() -> None:
    node_script = r'''
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const localesMeta = JSON.parse(fs.readFileSync("framework/site_assets/i18n/locales.json", "utf8"));
const enCatalog = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));

function createSandbox(opts = {}) {
  const byId = new Map();
  const listeners = new Map();
  const fetchCalls = [];
  const fetchImpl = opts.fetchImpl || (async () => ({ ok: true, status: 200, headers: { get: () => "" }, json: async () => ({}) }));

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
    const evs = new Map();
    const el = {
      tagName: String(tag).toUpperCase(),
      id: props.id || "",
      className: props.className || "",
      hidden: Boolean(props.hidden),
      disabled: false,
      open: false,
      value: "",
      checked: false,
      textContent: "",
      title: "",
      placeholder: "",
      type: "",
      children: [],
      attrs: {},
      dataset: props.dataset || {},
      style: {},
      scrollTop: 0,
      firstChild: null,
      parentNode: null,
      get innerHTML() { return htmlBuf; },
      set innerHTML(val) {
        htmlBuf = String(val == null ? "" : val);
        const idMatches = htmlBuf.matchAll(/\bid="([^"]+)"/g);
        for (const m of idMatches) {
          if (!byId.has(m[1])) makeEl("div", { id: m[1] });
        }
      },
      setAttribute(k, v) {
        this.attrs[k] = String(v);
        if (k === "id") { this.id = String(v); byId.set(this.id, this); }
      },
      getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
      appendChild(c) {
        c.parentNode = this;
        this.children.push(c);
        this.firstChild = this.children[0] || null;
        if (c.id) byId.set(c.id, c);
        return c;
      },
      removeChild(c) {
        const i = this.children.indexOf(c);
        if (i >= 0) this.children.splice(i, 1);
        this.firstChild = this.children[0] || null;
        return c;
      },
      remove() { if (this.id) byId.delete(this.id); },
      insertBefore(c) { return this.appendChild(c); },
      addEventListener(name, fn) {
        if (!evs.has(name)) evs.set(name, []);
        evs.get(name).push(fn);
      },
      dispatch(name, ev = {}) {
        const list = evs.get(name) || [];
        list.forEach((fn) => fn(Object.assign({ preventDefault() {}, stopPropagation() {}, target: this }, ev)));
      },
      showModal() { this.open = true; },
      close() { this.open = false; },
      focus() {},
      scrollIntoView() {},
      closest() { return null; },
      querySelectorAll(sel) {
        const hits = [];
        const walk = (n) => {
          for (const ch of (n.children || [])) {
            if (sel.startsWith(".") && String(ch.className || "").split(/\s+/).includes(sel.slice(1))) hits.push(ch);
            if (sel.startsWith("#") && ch.id === sel.slice(1)) hits.push(ch);
            walk(ch);
          }
        };
        walk(this);
        return hits;
      },
      querySelector(sel) {
        if (typeof sel === "string" && sel.startsWith("#")) return byId.get(sel.slice(1)) || null;
        const found = this.querySelectorAll(sel)[0] || null;
        if (found) return found;
        if (typeof sel === "string" && sel.startsWith(".") && this.innerHTML.includes(sel.slice(1))) {
          return makeEl("button", { className: sel.slice(1) });
        }
        return null;
      },
      getBoundingClientRect() { return { left: 0, top: 0, right: 900, bottom: 600 }; },
      select() {},
    };
    Object.assign(el, props);
    el.classList = makeClassList(el);
    if (el.id) byId.set(el.id, el);
    return el;
  };

  const root = makeEl("html", { lang: "en-US", dir: "ltr" });
  const body = makeEl("body");
  root.appendChild(body);
  const metaTheme = makeEl("meta", { name: "color-scheme", content: "system" });
  const mainEl = makeEl("main", { className: "main" });
  for (const p of ["overview", "kanban", "epics", "graphs", "audit", "chronology", "board"]) {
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
    "recapDrawer", "recapToggleBtn", "recapScopeSelect", "recapExpandBtn", "recapCopyBtn",
    "recapRefreshBtn", "recapCloseBtn", "recapBody", "recapFooterLinks", "recapLineBadge",
    "overviewWorkstreamsStrip"
  ]) {
    if (!byId.has(id)) body.appendChild(makeEl(id.includes("Dialog") || id === "cmdPalette" ? "dialog" : "div", { id }));
  }
  byId.get("recapDrawer").hidden = true;
  byId.get("attentionDrawer").hidden = true;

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
    __EOS_SNAPSHOT__: opts.snapshot || {
      meta: { repo_id: "demo", repo_name: "Demo", counts: {}, enabled_modules: [] },
      streams: [],
      epics: [{ id: "EPIC_080_RCP", title: "Recap UX", status: "active", health: "active" }],
      items: [],
      decisions: [],
      owner_inbox: [],
      dag: { nodes: [], edges: [] },
      knowledge: { nodes: [], edges: [] },
      audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
    },
    __EOS_RUNTIME__: Object.assign({
      live_api: "/api/snapshot.json",
      writable: true,
      csrf_token: "tok-test",
      recap_api: "/api/recap",
      workstreams_api: "/api/workstreams",
      session_find_api: "/api/sessions/find",
      kanban_api: "/api/kanban.json",
      attention_api: "/api/attention",
      attention_resolve_api: "/api/attention/resolve",
    }, opts.runtime || {}),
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
    querySelector: (sel) => (sel === 'meta[name="color-scheme"]' ? metaTheme : byId.get(sel.replace(/^#/, "")) || null),
    querySelectorAll: () => [],
    addEventListener(name, fn) {
      if (!listeners.has(name)) listeners.set(name, []);
      listeners.get(name).push(fn);
    },
  };
  const sandbox = {
    window: win,
    document: doc,
    navigator: { languages: ["en-US"], language: "en-US" },
    localStorage: win.localStorage,
    history: win.history,
    fetch: (url, init) => {
      fetchCalls.push({ url: String(url), init: init || {} });
      return fetchImpl(String(url), init || {});
    },
    HTMLDialogElement: function () {},
    AbortController,
    ResizeObserver: class { observe() {} disconnect() {} },
    URL,
    Blob,
    URLSearchParams,
    Intl,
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
    Promise,
    Error,
    setTimeout: (fn) => { fn(); return 1; },
    clearTimeout: () => {},
    setInterval: () => 1,
    clearInterval: () => {},
    requestAnimationFrame: () => 1,
    cancelAnimationFrame: () => {},
    console,
    module: { exports: {} },
  };
  sandbox.HTMLDialogElement.prototype = { closedBy: "any" };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), sandbox);
  return { app: sandbox.module.exports, byId, win, doc, fetchCalls };
}

function collectText(el) {
  let out = String(el.textContent || "");
  for (const ch of (el.children || [])) out += " " + collectText(ch);
  return out;
}

async function main() {
  // 1. Recap Drawer pure-DOM test
  const env1 = createSandbox({
    fetchImpl: async (url) => {
      if (url.includes("/api/recap")) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => "" },
          json: async () => ({
            ok: true,
            found: true,
            title: "EPIC_080_RCP Summary",
            line_count: 14,
            markdown: "# EPIC_080_RCP Summary\n...",
            sections: {
              goal: { title: "Goal", items: ["Reload human context in 15 seconds."] },
              key_decisions_and_settled_battles: { title: "Key Decisions", items: ["[ADOPTED] DEC-1: Pure DOM only"] },
              open_questions_and_risks: { title: "Risks", items: ["[decisions] DEC-2: Prod rollout"] },
              artifacts_and_code_touched: { title: "Artifacts", items: ["framework/site_assets/app.js"] },
              current_frontier_and_next_move: { title: "Frontier", items: ["In progress: S2-02"] },
            },
            drilldown_links: [
              { kind: "card", label: "S2-02", target: "specs/EPIC_080_RCP/_cns/work/S2-02.md" },
              { kind: "attention", label: "Owner Attention", target: "cns attention" },
              { kind: "board", label: "Board", target: "board" },
            ],
          }),
        };
      }
      return { ok: true, status: 200, headers: { get: () => "" }, json: async () => ({}) };
    },
  });
  await env1.app.openRecapDrawer({ epic: "EPIC_080_RCP", full: false });
  assert.strictEqual(env1.byId.get("recapDrawer").hidden, false);
  const recapCall = env1.fetchCalls.find((c) => c.url.includes("/api/recap"));
  assert(recapCall && recapCall.url.includes("epic=EPIC_080_RCP") && recapCall.url.includes("full=0"));
  const recapText = collectText(env1.byId.get("recapBody"));
  assert(recapText.includes("Reload human context in 15 seconds."));
  assert(recapText.includes("DEC-1: Pure DOM only"));
  assert(recapText.includes("DEC-2: Prod rollout"));
  assert(recapText.includes("framework/site_assets/app.js"));
  assert(recapText.includes("In progress: S2-02"));
  assert.strictEqual(env1.byId.get("recapLineBadge").textContent, "14 lines");
  assert.strictEqual(env1.byId.get("recapFooterLinks").hidden, false);
  env1.app.closeRecapDrawer();
  assert.strictEqual(env1.byId.get("recapDrawer").hidden, true);

  // Local fallback recap
  const fallbackRecap = env1.app.buildLocalRecapFallback({ epic: "EPIC_080_RCP" });
  assert.strictEqual(fallbackRecap.found, true);
  assert(fallbackRecap.markdown.includes("EPIC_080_RCP"));

  // 2. Anti-YOLO Attention Brief UI & custom 3rd-option validation/POST
  const env2 = createSandbox({
    fetchImpl: async (url, init) => {
      if (url.includes("/api/attention/resolve")) {
        return { ok: true, status: 200, headers: { get: () => "" }, json: async () => ({ ok: true }) };
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => "" },
        json: async () => ({
          total_count: 1,
          primary_category: "decisions",
          counts: { decisions: 1, direct_mentions: 0, action_approvals: 0, owner_inbox: 0, awaiting_owner: 0 },
          categories: {
            decisions: [{
              id: "DEC-PROD-1",
              category: "decisions",
              epic: "EPIC_080_RCP",
              title: "Deploy prod secrets rotation",
              brief: {
                risk_level: "critical",
                blast_radius_flags: [{ id: "prod_deploy", severity: "critical", label: "Production Deploy", reason: "touches prod" }],
                context_lines: ["Origin: EPIC_080_RCP", "Why you: critical blast radius"],
                recommendation: "Hold / defer — review prod secrets first.",
                options: [
                  { id: "accept", label: "Accept", summary: "Proceed", recommended: false },
                  { id: "defer", label: "Defer", summary: "Wait", recommended: true },
                  { id: "custom", label: "Custom 3rd option", summary: "Own rule", recommended: false },
                ],
              },
            }],
          },
        }),
      };
    },
  });
  env2.app.getHebbianState().attentionDrawerOpen = true;
  env2.app.getHebbianState().attentionActiveCategory = "decisions";
  await env2.app.refreshAttentionDrawer();
  const attText = collectText(env2.byId.get("attentionBody"));
  assert(attText.includes("Critical Risk"));
  assert(attText.includes("Production Deploy"));
  assert(attText.includes("Origin: EPIC_080_RCP"));
  assert(attText.includes("Hold / defer"));
  assert(attText.includes("Send 3rd Option"));
  // Empty custom note must NOT POST
  const emptyRes = await env2.app.resolveAttentionItem({ id: "DEC-PROD-1", category: "decisions" }, "custom", "   ");
  assert.strictEqual(emptyRes, false);
  assert(!env2.fetchCalls.some((c) => c.url.includes("/api/attention/resolve")));
  // Valid custom 3rd option POSTs action: "custom" + note + CSRF
  const okRes = await env2.app.resolveAttentionItem({ id: "DEC-PROD-1", category: "decisions" }, "custom", "Limit to staging first");
  assert.strictEqual(okRes, true);
  const resolveCall = env2.fetchCalls.find((c) => c.url.includes("/api/attention/resolve"));
  assert(resolveCall);
  const parsedBody = JSON.parse(resolveCall.init.body);
  assert.strictEqual(parsedBody.action, "custom");
  assert.strictEqual(parsedBody.note, "Limit to staging first");
  assert.strictEqual(resolveCall.init.headers["X-SwarmCNS-CSRF"], "tok-test");

  // 3. Active Workstreams strip (capped at 10) + Cross-Session Finder (exact S2-01 keys: label, matches)
  const wsList = Array.from({ length: 14 }, (_, i) => ({
    id: `ws-${i}`,
    label: `Workstream ${i}`,
    kind: "workstream",
    epic: "EPIC_080_RCP",
    status: i % 2 === 0 ? "active" : "blocked",
    preview: `Preview ${i}`,
  }));
  const env3 = createSandbox({
    snapshot: {
      meta: { repo_id: "demo", repo_name: "Demo", counts: {}, enabled_modules: [] },
      active_workstreams: wsList,
      streams: [], epics: [], items: [], decisions: [], owner_inbox: [],
      dag: { nodes: [], edges: [] }, knowledge: { nodes: [], edges: [] },
      audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
    },
    fetchImpl: async (url) => {
      if (url.includes("/api/sessions/find")) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => "" },
          json: async () => ({
            matches: [{
              session_id: "sess-abc",
              title: "Recap UX chat",
              epic_id: "EPIC_080_RCP",
              agent: "worker-ui",
              tool: "antigravity",
              matched_snippet: "implemented recap drawer",
            }],
          }),
        };
      }
      return { ok: true, status: 200, headers: { get: () => "" }, json: async () => ({ workstreams: wsList }) };
    },
  });
  const wsHost = env3.byId.get("overviewWorkstreamsStrip");
  env3.app.renderOverviewWorkstreamsStripDom(wsHost);
  assert.strictEqual(wsHost.querySelectorAll(".ws-chip").length, 10, "Must cap strip to 10 workstreams");
  assert(collectText(wsHost).includes("Workstream 0"), "Must render S2-01 workstream `label` field");
  const hits = await env3.app.fetchSessionFinderResults("recap drawer");
  assert.strictEqual(hits.length, 1);
  assert(env3.fetchCalls.some((c) => c.url.includes("/api/sessions/find?q=recap%20drawer")));
  const finderText = collectText(env3.byId.get("sessionFinderResults"));
  assert(finderText.includes("Recap UX chat"));

  // 4. Graphs All-Epics view-mode stability (Hebbian, DAG & Knowledge)
  const env4 = createSandbox({
    snapshot: {
      meta: { repo_id: "demo", repo_name: "Demo", counts: {}, enabled_modules: [] },
      streams: [{ id: "core", title: "Core", color: "#0066cc", item_count: 260 }],
      epics: [{ id: "EPIC_080_RCP", title: "Recap UX", status: "active", health: "active" }],
      items: [], decisions: [], owner_inbox: [],
      dag: {
        nodes: Array.from({ length: 260 }, (_, i) => ({
          uid: `EPIC_080_RCP/C${i}`, id: `C${i}`, title: `Card ${i}`, epic_id: "EPIC_080_RCP", status: "todo", effective_status: "ready", depth: i % 4,
        })),
        edges: [],
      },
      knowledge: {
        nodes: Array.from({ length: 260 }, (_, i) => ({
          id: `K${i}`, label: `Node ${i}`, kind: "card", stream_id: "core", status: "todo", summary: "", tags: [],
        })),
        edges: [],
      },
      audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
    },
  });
  const st4 = env4.app.getHebbianState();
  const bigData = { nodes: Array.from({ length: 150 }, (_, i) => ({ id: `n${i}` })), stats: { total_nodes: 150 } };
  st4.hebbianViewMode = "";
  st4.hebbianEpic = "all";
  st4.hebbianUserPickedScope = false;
  assert.strictEqual(env4.app.resolveHebbianViewMode(bigData), "macro", "Untouched cold load may auto-macro");
  st4.hebbianUserPickedScope = true;
  assert.strictEqual(env4.app.resolveHebbianViewMode(bigData), "detail", "User-picked scope preserves detail mode");
  st4.kgUserPickedScope = true;
  st4.hscKgZoomCanvas = null;
  env4.app.renderKnowledge(env4.byId.get("panel-graphs"));
  assert(env4.byId.get("panel-graphs").innerHTML.includes("kgSuggestCanvasBtn"), "KG must stay in standard view with opt-in Canvas chip");
  st4.dagEpic = "all";
  st4.dagUserPickedScope = true;
  st4.hscDagZoomCanvas = null;
  assert.strictEqual(
    fs.readFileSync("framework/site_assets/app.js", "utf8").includes("!state.dagUserPickedScope && dagOverThreshold"),
    true,
    "DAG must guard auto-Canvas on untouched initial cold load only"
  );

  // 4b. Read-only Attention drawer disables custom 3rd-option input & submit
  const envRo = createSandbox({
    runtime: { writable: false, attention_resolve_api: null },
    fetchImpl: async () => ({
      ok: true, status: 200, headers: { get: () => "" },
      json: async () => ({
        total_count: 1, primary_category: "decisions",
        counts: { decisions: 1, direct_mentions: 0, action_approvals: 0, owner_inbox: 0, awaiting_owner: 0 },
        categories: {
          decisions: [{
            id: "DEC-RO-1", category: "decisions", title: "Read-only decision",
            brief: { risk_level: "low", blast_radius_flags: [], context_lines: ["Origin: demo"], recommendation: "Accept", options: [] },
          }],
        },
      }),
    }),
  });
  envRo.app.getHebbianState().attentionDrawerOpen = true;
  envRo.app.getHebbianState().attentionActiveCategory = "decisions";
  await envRo.app.refreshAttentionDrawer();
  const roInput = envRo.byId.get("attentionBody").querySelector(".attention-custom-reply-input");
  assert(roInput && roInput.disabled === true, "Read-only mode must disable custom 3rd-option input");

  // 5. Fast Kanban /api/kanban.json progressive tier
  const env5 = createSandbox({
    fetchImpl: async (url) => {
      if (url.includes("/api/kanban.json")) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => "" },
          json: async () => ({
            progressive_tier: "kanban",
            meta: { repo_id: "demo", repo_name: "Demo", counts: { cards: 1 } },
            streams: [{ id: "core", title: "Core", color: "#0066cc", item_count: 1 }],
            epics: [{ id: "EPIC_080_RCP", title: "Recap UX", status: "active", health: "active" }],
            items: [{ uid: "EPIC_080_RCP/S2-02", id: "S2-02", epic_id: "EPIC_080_RCP", stream_id: "core", item_kind: "card", status: "in_progress", effective_status: "claimed", title: "UI", tags: [] }],
            board: { queue_revs: { core: "rev-1" } },
          }),
        };
      }
      return { ok: true, status: 200, headers: { get: () => "" }, json: async () => ({ meta: { repo_id: "demo" }, streams: [], epics: [], items: [] }) };
    },
  });
  const st5 = env5.app.getHebbianState();
  st5.progressiveTier = "overview";
  st5.tab = "kanban";
  await env5.app.hydrateKanbanSnapshot();
  assert.strictEqual(st5.progressiveTier, "kanban");
  assert(env5.fetchCalls.some((c) => c.url.includes("/api/kanban.json")));
  // Full tier must never be downgraded by a stale kanban payload
  st5.progressiveTier = "full";
  env5.app.mergeHydratedSnapshot({ tier: "kanban", items: [] }, "kanban", {});
  assert.strictEqual(st5.progressiveTier, "full");

  console.log("S2_02_NODE_UI_TESTS_OK");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
'''
    out = _run_node(node_script)
    assert "S2_02_NODE_UI_TESTS_OK" in out


def test_epic080_cross_seam_ui_and_hydration_regressions() -> None:
    node_script = r'''
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

function makeEl(tag, doc) {
  const attrs = new Map();
  const listeners = new Map();
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    id: "",
    className: "",
    type: "",
    value: "",
    title: "",
    name: "",
    placeholder: "",
    hidden: false,
    disabled: false,
    open: false,
    checked: false,
    focused: false,
    style: { setProperty() {}, removeProperty() {} },
    dataset: {},
    children: [],
    parentNode: null,
    _text: "",
    _innerHTML: "",
    classList: {
      add(...cs) {
        const s = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
        cs.forEach((c) => { if (c) s.add(c); });
        el.className = Array.from(s).join(" ");
      },
      remove(...cs) {
        const s = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
        cs.forEach((c) => s.delete(c));
        el.className = Array.from(s).join(" ");
      },
      toggle(c, force) {
        const has = el.classList.contains(c);
        const want = force === undefined ? !has : Boolean(force);
        if (want) el.classList.add(c);
        else el.classList.remove(c);
        return want;
      },
      contains(c) { return String(el.className || "").split(/\s+/).filter(Boolean).includes(c); },
    },
    get textContent() {
      if (this.children.length > 0) return this.children.map((c) => c.textContent || "").join("");
      return this._text;
    },
    set textContent(v) { this.children = []; this._text = String(v == null ? "" : v); },
    get innerHTML() { return this._innerHTML; },
    set innerHTML(v) { this._innerHTML = String(v == null ? "" : v); this.children = []; },
    get firstChild() { return this.children[0] || null; },
    appendChild(child) {
      if (!child) return child;
      child.parentNode = this;
      this.children.push(child);
      if (child.id && doc) doc._byId.set(child.id, child);
      return child;
    },
    insertBefore(child, ref) {
      if (!child) return child;
      child.parentNode = this;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, child);
      else this.children.push(child);
      if (child.id && doc) doc._byId.set(child.id, child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) this.children.splice(idx, 1);
      child.parentNode = null;
      return child;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") { this.id = String(v); if (doc) doc._byId.set(this.id, this); }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    dispatchEvent(evObj) {
      const list = listeners.get(evObj.type) || [];
      list.forEach((fn) => fn(evObj));
    },
    click() {
      this.dispatchEvent({ type: "click", preventDefault() {}, stopPropagation() {}, target: this });
    },
    showModal() { this.open = true; },
    close() { this.open = false; },
    remove() { if (this.parentNode) this.parentNode.removeChild(this); },
    focus() {
      this.focused = true;
      if (doc) doc.activeElement = this;
    },
    blur() {
      this.focused = false;
      if (doc && doc.activeElement === this) doc.activeElement = null;
    },
    contains(other) {
      let cur = other;
      while (cur) { if (cur === this) return true; cur = cur.parentNode; }
      return false;
    },
    querySelector(sel) {
      const hit = this.querySelectorAll(sel)[0] || null;
      if (hit) return hit;
      if (sel === ".toast-close-btn") return makeEl("button", doc);
      return null;
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (node) => {
        for (const ch of (node.children || [])) {
          let match = false;
          if (sel.startsWith("#")) match = ch.id === sel.slice(1);
          else if (sel.startsWith(".")) match = ch.classList && ch.classList.contains(sel.slice(1));
          else if (sel === "[data-progressive-retry]") match = ch.dataset.progressiveRetry !== undefined || (ch._innerHTML || "").includes("data-progressive-retry");
          else if (sel === "[data-ws-count]") match = ch.dataset.wsCount !== undefined;
          else if (sel.startsWith("[data-brief-option=")) {
            const val = sel.match(/="([^"]+)"/)?.[1];
            match = ch.dataset.briefOption === val;
          } else if (sel.startsWith("[data-recap-drill-kind=")) {
            const val = sel.match(/="([^"]+)"/)?.[1];
            match = ch.dataset.recapDrillKind === val;
          }
          if (match) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    },
    closest() { return null; },
    getBoundingClientRect() { return { left: 0, top: 0, right: 900, bottom: 600 }; },
  };
  return el;
}

function collectText(el) {
  if (!el) return "";
  const parts = [];
  if (el._text) parts.push(el._text);
  for (const ch of (el.children || [])) parts.push(collectText(ch));
  return parts.join(" ");
}

function createSandbox(opts) {
  const byId = new Map();
  const doc = {
    _byId: byId,
    documentElement: makeEl("html"),
    head: makeEl("head"),
    body: makeEl("body"),
    activeElement: null,
    hidden: false,
    createElement(tag) { return makeEl(tag, doc); },
    createTextNode(t) { const el = makeEl("#text", doc); el._text = String(t || ""); return el; },
    getElementById(id) {
      if (byId.has(id)) return byId.get(id);
      if (id && (id.startsWith("k") || id.startsWith("overview"))) {
        const d = makeEl("div", doc);
        d.id = id;
        return d;
      }
      return null;
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    addEventListener() {},
    removeEventListener() {},
    execCommand() { return true; },
  };
  doc.documentElement.dir = "ltr";
  doc.documentElement.lang = "en";
  doc.documentElement.dataset.theme = "light";
  [
    "repoTitle", "repoMeta", "count-kanban", "count-epics", "count-graphs", "count-audit", "count-chronology",
    "globalSearch", "globalSearchClear", "globalSearchKbd", "refreshBtn", "autoRefreshWrap", "autoRefreshChk",
    "quickAddBtn", "alertsToggleBtn", "settingsBtn", "chatToggleBtn", "chatCloseBtn", "chatForm", "chatInput",
    "chatFabWrap", "chatFabBtn", "chatFabHideBtn", "inspectorDialog", "inspectorTitle", "inspectorBadges",
    "inspectorBody", "cmdPalette", "cmdPaletteInput", "cmdPaletteList", "cmdPaletteBtn", "exportMenuWrap",
    "exportMenuBtn", "exportDropdown", "toastStack", "topInboxBtn", "topInboxUnreadBadge",
    "portfolioControlsWrap", "portfolioRepoSelect", "portfolioDrawerBtn", "portfolioCountBadge",
    "globalTrustAlertBanner", "serverReloadBtn", "serverRestartBanner",
    "attentionDrawer", "attentionCategoryTabs", "attentionBody", "attentionCloseBtn", "attentionRefreshBtn",
    "recapDrawer", "recapToggleBtn", "recapScopeSelect", "recapExpandBtn", "recapCopyBtn",
    "recapRefreshBtn", "recapCloseBtn", "recapBody", "recapFooterLinks", "recapLineBadge",
    "overviewWorkstreamsStrip", "panel-overview", "panel-kanban", "panel-graphs",
    "panel-audit", "panel-epics", "panel-board", "toastWrap", "streamManagerDialog",
  ].forEach((id) => {
    const el = makeEl(id === "recapScopeSelect" ? "select" : (id.includes("Dialog") || id === "cmdPalette" ? "dialog" : "div"), doc);
    el.id = id;
    byId.set(id, el);
  });
  byId.get("recapDrawer").hidden = true;
  byId.get("attentionDrawer").hidden = true;

  const fetchCalls = [];
  const win = {
    location: { hash: "", search: "", pathname: "/", origin: "http://127.0.0.1:8765", assign() {} },
    history: { replaceState() {} },
    scrollX: 0, scrollY: 0, scrollTo() {},
    localStorage: { _m: new Map(), getItem(k) { return this._m.get(k) || null; }, setItem(k, v) { this._m.set(k, String(v)); }, removeItem(k) { this._m.delete(k); } },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    addEventListener() {}, removeEventListener() {},
    requestAnimationFrame(fn) { return fn(); },
    setTimeout, clearTimeout, setInterval, clearInterval,
    devicePixelRatio: 1,
    __EOS_SNAPSHOT__: opts.snapshot || {
      meta: { repo_id: "demo", repo_name: "Demo", counts: { epics: 2, cards: 5 }, enabled_modules: [] },
      streams: [{ id: "core", title: "Core", color: "#0066cc" }],
      epics: [
        { id: "EPIC_DONE_1", title: "Done Epic", status: "complete", health: "complete", status_summary: { total: 3, done: 3 } },
        { id: "EPIC_080_RCP", title: "Recap UX", status: "active", health: "active", status_summary: { total: 2, done: 0 } },
      ],
      items: [
        { uid: "EPIC_080_RCP/S2-02", id: "S2-02", epic_id: "EPIC_080_RCP", stream_id: "core", item_kind: "card", status: "in_progress", effective_status: "claimed", title: "Dashboard UI", tags: [] },
      ],
      decisions: [],
      owner_inbox: [],
      dag: { nodes: [], edges: [] },
      knowledge: { nodes: [], edges: [] },
      audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
      board: { queue_revs: {} },
    },
    __EOS_RUNTIME__: Object.assign({
      writable: true, csrf_token: "tok-test",
      snapshot_api: "/api/snapshot.json",
      kanban_api: "/api/kanban.json",
      recap_api: "/api/recap",
      workstreams_api: "/api/workstreams",
      session_find_api: "/api/sessions/find",
      attention_api: "/api/attention",
      attention_resolve_api: "/api/attention/resolve",
    }, opts.runtime || {}),
  };
  win.__EOS_I18N_META__ = { default_locale: "en", locales: [{ code: "en", dir: "ltr", bcp47: "en-US" }] };
  win.__EOS_I18N_EN__ = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));
  win.__EOS_I18N_BUNDLES__ = { en: win.__EOS_I18N_EN__ };
  win.document = doc;
  const ctx = {
    window: win, document: doc, localStorage: win.localStorage,
    history: win.history,
    navigator: { languages: ["en-US"], language: "en-US", clipboard: { writeText: async () => {} }, userAgent: "node-test" },
    console, Math, Date, JSON, Object, Array, String, Number, Boolean, RegExp, Error, Promise,
    Set, Map, WeakMap, URL, Blob, URLSearchParams, Intl, encodeURIComponent, decodeURIComponent,
    HTMLDialogElement: function () {},
    ResizeObserver: class { observe() {} disconnect() {} },
    setTimeout, clearTimeout, setInterval, clearInterval,
    requestAnimationFrame: () => 1,
    cancelAnimationFrame: () => {},
    AbortController: globalThis.AbortController,
    module: { exports: {} },
    fetch: async (url, init) => {
      fetchCalls.push({ url: String(url), init: init || {} });
      if (opts.fetchImpl) return opts.fetchImpl(String(url), init || {});
      return { ok: true, status: 200, headers: { get: () => "" }, json: async () => ({}) };
    },
  };
  ctx.HTMLDialogElement.prototype = { closedBy: "any" };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), ctx, { filename: "app.js" });
  return { app: ctx.module.exports, byId, doc, fetchCalls, win };
}

async function main() {
  // 1. P0 #1 / P1-1: answer/custom focus customInput (never POST opt.summary), custom disabled when RO, defer sends empty note
  const envBrief = createSandbox({
    fetchImpl: async (url) => {
      if (url.includes("/api/attention/resolve")) {
        return { ok: true, status: 200, headers: { get: () => "" }, json: async () => ({ ok: true }) };
      }
      return {
        ok: true, status: 200, headers: { get: () => "" },
        json: async () => ({
          total_count: 1, primary_category: "decisions",
          counts: { decisions: 1, direct_mentions: 0, action_approvals: 0, owner_inbox: 0, awaiting_owner: 0 },
          categories: {
            decisions: [{
              id: "DEC-B1", category: "decisions", title: "Risky choice",
              brief: {
                risk_level: "high", blast_radius_flags: [], context_lines: ["Ctx"], recommendation: "Check",
                options: [
                  { id: "answer", label: "Reply", summary: "TOOLTIP PLACEHOLDER", recommended: false },
                  { id: "custom", label: "Custom", summary: "CUSTOM PLACEHOLDER", recommended: false },
                  { id: "defer", label: "Defer", summary: "DEFER TOOLTIP", recommended: true },
                ],
              },
            }],
          },
        }),
      };
    },
  });
  envBrief.app.getHebbianState().attentionDrawerOpen = true;
  envBrief.app.getHebbianState().attentionActiveCategory = "decisions";
  await envBrief.app.refreshAttentionDrawer();
  const body = envBrief.byId.get("attentionBody");
  const customInput = body.querySelector(".attention-custom-reply-input");
  const answerBtn = body.querySelector('[data-brief-option="answer"]');
  const customBtn = body.querySelector('[data-brief-option="custom"]');
  const deferBtn = body.querySelector('[data-brief-option="defer"]');
  assert(answerBtn && customBtn && deferBtn && customInput);
  answerBtn.click();
  assert.strictEqual(envBrief.doc.activeElement, customInput, "answer option must focus customInput");
  customInput.blur();
  customBtn.click();
  assert.strictEqual(envBrief.doc.activeElement, customInput, "custom option must focus customInput");
  assert.strictEqual(envBrief.fetchCalls.filter((c) => c.url.includes("/resolve")).length, 0, "answer/custom must NOT auto-POST");
  deferBtn.click();
  await new Promise((r) => setTimeout(r, 10));
  const deferPost = envBrief.fetchCalls.find((c) => c.url.includes("/api/attention/resolve"));
  assert(deferPost, "defer option must POST");
  assert.strictEqual(JSON.parse(deferPost.init.body).note, "", "defer option must send empty note");

  const envBriefRo = createSandbox({
    runtime: { writable: false, attention_resolve_api: null },
    fetchImpl: async () => ({
      ok: true, status: 200, headers: { get: () => "" },
      json: async () => ({
        total_count: 1, primary_category: "decisions",
        counts: { decisions: 1, direct_mentions: 0, action_approvals: 0, owner_inbox: 0, awaiting_owner: 0 },
        categories: {
          decisions: [{
            id: "DEC-RO", category: "decisions", title: "RO choice",
            brief: { risk_level: "low", blast_radius_flags: [], context_lines: [], recommendation: "", options: [{ id: "custom", label: "Custom", summary: "" }] },
          }],
        },
      }),
    }),
  });
  envBriefRo.app.getHebbianState().attentionDrawerOpen = true;
  envBriefRo.app.getHebbianState().attentionActiveCategory = "decisions";
  await envBriefRo.app.refreshAttentionDrawer();
  assert.strictEqual(envBriefRo.byId.get("attentionBody").querySelector('[data-brief-option="custom"]').disabled, true, "custom btn must be disabled when !canResolve");

  // 2. P1-3: Kanban-after-Overview merge preserves completed epics & overview counts when active_only=true; no (undefined) stream counts
  const envKb = createSandbox({});
  const stKb = envKb.app.getHebbianState();
  stKb.progressiveTier = "overview";
  stKb.tab = "kanban";
  envKb.app.mergeHydratedSnapshot({
    active_only: true,
    meta: { repo_id: "demo", repo_name: "Demo", counts: { epics: 1, cards: 2 } },
    streams: [{ id: "core", title: "Core", color: "#0066cc" }],
    epics: [{ id: "EPIC_080_RCP", title: "Recap UX", status: "active", health: "active" }],
    items: [],
    board: {},
  }, "kanban", {});
  assert.strictEqual(envKb.byId.get("panel-kanban").innerHTML.includes("(undefined)"), false, "Kanban dropdown must never render (undefined)");
  assert(envKb.byId.get("panel-kanban").innerHTML.includes("(0)"), "Kanban dropdown must render (0) when counts omitted");
  stKb.tab = "overview";
  envKb.app.renderOverview();
  const ovHtml = envKb.byId.get("panel-overview").innerHTML;
  assert.strictEqual(ovHtml.includes(">undefined<"), false, "Overview streams must never render undefined");
  assert(ovHtml.includes("2 epics"), `Overview meta counts preserved, got: ${ovHtml.slice(0, 600)}`);
  const fbDone = envKb.app.buildLocalRecapFallback({ epic: "EPIC_DONE_1" });
  assert(fbDone.title.includes("EPIC_DONE_1"), "Completed epic must be preserved across Kanban-after-Overview merge");

  // 3. P1-4: recapFetchEpoch discards stale responses + error banner rendered even with fallback data
  let resolveFirst;
  let callNum = 0;
  const envRace = createSandbox({
    fetchImpl: async (url) => {
      if (url.includes("/api/recap")) {
        callNum += 1;
        if (callNum === 1) {
          return new Promise((res) => { resolveFirst = res; });
        }
        return {
          ok: true, status: 200, headers: { get: () => "" },
          json: async () => ({
            ok: true, found: true, title: "FRESH_SCOPE_TITLE", line_count: 5, markdown: "# FRESH",
            sections: { goal: { items: ["fresh goal"] } }, drilldown_links: [],
          }),
        };
      }
      return { ok: true, status: 200, headers: { get: () => "" }, json: async () => ({}) };
    },
  });
  const p1 = envRace.app.openRecapDrawer({ epic: "EPIC_OLD" });
  const p2 = envRace.app.openRecapDrawer({ epic: "EPIC_NEW" });
  await p2;
  resolveFirst({
    ok: true, status: 200, headers: { get: () => "" },
    json: async () => ({
      ok: true, found: true, title: "STALE_SCOPE_TITLE", line_count: 5, markdown: "# STALE",
      sections: { goal: { items: ["stale goal"] } }, drilldown_links: [],
    }),
  });
  await p1;
  assert(collectText(envRace.byId.get("recapBody")).includes("FRESH_SCOPE_TITLE"), "Fresh response must win");
  assert(!collectText(envRace.byId.get("recapBody")).includes("STALE_SCOPE_TITLE"), "Stale response must be discarded");

  const envErr = createSandbox({
    fetchImpl: async () => { throw new Error("boom"); },
  });
  await envErr.app.openRecapDrawer({ epic: "EPIC_080_RCP" });
  assert(envErr.byId.get("recapBody").children.some((c) => c.className.includes("dirty-diff-banner")), "Recap error banner must render even with fallback data");

  // 3b. Attention error banner renders even when fallback data exists
  envErr.app.getHebbianState().attentionDrawerOpen = true;
  await envErr.app.refreshAttentionDrawer();
  assert(envErr.byId.get("attentionBody").children.some((c) => c.className.includes("dirty-diff-banner")), "Attention error banner must render even with fallback data");

  // 3c. _bindProgressiveRetry clears both fullHydrationError and kanbanHydrationError and retries kanban when on kanban tab
  const appSrc = fs.readFileSync("framework/site_assets/app.js", "utf8");
  const retryIdx = appSrc.indexOf("function _bindProgressiveRetry(");
  assert(retryIdx >= 0);
  const retryBlock = appSrc.slice(retryIdx, retryIdx + 500);
  assert(retryBlock.includes('state.fullHydrationError = "";'));
  assert(retryBlock.includes('state.kanbanHydrationError = "";'));
  assert(retryBlock.includes('if (state.tab === "kanban")') && retryBlock.includes("hydrateKanbanSnapshot()"));

  // 4. P1-5: ws.recap_query direct routing + offline Session Finder label + #sessionFinderInput preserved across strip refresh
  const envWs = createSandbox({
    runtime: { session_find_api: "" },
    snapshot: {
      meta: { repo_id: "demo", repo_name: "Demo", counts: {}, enabled_modules: [] },
      active_workstreams: [
        { id: "ws-thread-1", label: "Thread Workstream", kind: "thread", epic: "EPIC_080_RCP", session_id: "s-1", recap_query: { workstream: "ws-thread-1" }, status: "active" },
      ],
      streams: [], epics: [], items: [], decisions: [], owner_inbox: [],
      dag: { nodes: [], edges: [] }, knowledge: { nodes: [], edges: [] },
      audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
    },
  });
  const wsHost = envWs.byId.get("overviewWorkstreamsStrip");
  envWs.app.renderOverviewWorkstreamsStripDom(wsHost);
  const inputBefore = wsHost.querySelector("#sessionFinderInput");
  envWs.app.renderOverviewWorkstreamsStripDom(wsHost);
  const inputAfter = wsHost.querySelector("#sessionFinderInput");
  assert.strictEqual(inputBefore, inputAfter, "#sessionFinderInput DOM element must be preserved across strip refreshes");
  const wsRecapBtn = wsHost.querySelector(".ws-chip").children[1];
  wsRecapBtn.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepStrictEqual(
    JSON.parse(JSON.stringify(envWs.app.getHebbianState().recapTarget)),
    { epic: "", session: "", workstream: "ws-thread-1" },
    "Workstream click must consume ws.recap_query directly with single narrowest scope"
  );
  const offlineHits = await envWs.app.fetchSessionFinderResults("Thread");
  assert.strictEqual(offlineHits[0].title, "Thread Workstream", "Offline finder must use label fallback");
  assert(!String(offlineHits[0].title).includes("undefined"));

  // 5. P2-2: resetRepoFocusState clears all EPIC_080 & graph scope state
  const stReset = envWs.app.getHebbianState();
  stReset.workstreamsData = [{ id: "x" }];
  stReset.workstreamsRepo = "demo";
  stReset.recapData = { ok: true };
  stReset.sessionFindResults = [{ session_id: "1" }];
  stReset.dagUserPickedScope = true;
  stReset.kgUserPickedScope = true;
  stReset.hebbianUserPickedScope = true;
  stReset.kanbanHydrationError = "err";
  envWs.app.resetRepoFocusState();
  assert.strictEqual(stReset.workstreamsData, null);
  assert.strictEqual(stReset.workstreamsRepo, "");
  assert.strictEqual(stReset.recapData, null);
  assert.strictEqual(stReset.sessionFindResults.length, 0);
  assert.strictEqual(stReset.dagUserPickedScope, false);
  assert.strictEqual(stReset.kgUserPickedScope, false);
  assert.strictEqual(stReset.hebbianUserPickedScope, false);
  assert.strictEqual(stReset.kanbanHydrationError, "");

  // 6. P2 #10: Recap drilldown stem matching opens inspector for specs/.../S2-02.md
  const envDrill = createSandbox({
    fetchImpl: async () => ({
      ok: true, status: 200, headers: { get: () => "" },
      json: async () => ({
        ok: true, found: true, title: "Drilldown", line_count: 3, markdown: "# D",
        sections: { goal: { items: ["g"] } },
        drilldown_links: [{ kind: "card", label: "Open S2-02", target: "specs/EPIC_080_RCP/_cns/work/S2-02.md" }],
      }),
    }),
  });
  await envDrill.app.openRecapDrawer({ epic: "EPIC_080_RCP" });
  const cardBtn = envDrill.byId.get("recapFooterLinks").querySelector('[data-recap-drill-kind="card"]');
  assert(cardBtn, "Drilldown card button must exist");
  cardBtn.click();
  assert.strictEqual(envDrill.app.getHebbianState().activeInspectorUid, "EPIC_080_RCP/S2-02", "Stem match must open card inspector");

  // 7. P2 #3: Two epics both having S1-01 must open the EXACT recapped epic's S1-01 (via lnk.epic AND path inference)
  const twoEpicsSnap = {
    meta: { repo_id: "multi-demo", repo_name: "Multi Demo", counts: { epics: 2, cards: 2 }, enabled_modules: [] },
    streams: [{ id: "core", title: "Core", color: "#0066cc" }],
    epics: [
      { id: "EPIC_AAA", title: "Alpha Epic", status: "active", health: "active", status_summary: { total: 1, done: 0 }, updated: "2026-12-31T00:00:00Z" },
      { id: "EPIC_ZZZ", title: "Zeta Epic", status: "active", health: "active", status_summary: { total: 1, done: 0 }, updated: "2026-12-30T00:00:00Z" },
    ],
    items: [
      { uid: "EPIC_AAA/S1-01", id: "S1-01", epic_id: "EPIC_AAA", stream_id: "core", item_kind: "card", title: "Alpha S1-01", status: "in_progress", tags: [], rel_path: "specs/EPIC_AAA/_cns/work/S1-01.md" },
      { uid: "EPIC_ZZZ/S1-01", id: "S1-01", epic_id: "EPIC_ZZZ", stream_id: "core", item_kind: "card", title: "Zeta S1-01", status: "in_progress", tags: [], rel_path: "specs/EPIC_ZZZ/_cns/work/S1-01.md" },
    ],
    decisions: [],
    owner_inbox: [],
    dag: { nodes: [], edges: [] },
    knowledge: { nodes: [], edges: [] },
    audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
    board: { queue_revs: {} },
  };
  const envExactPath = createSandbox({
    snapshot: twoEpicsSnap,
    fetchImpl: async () => ({
      ok: true, status: 200, headers: { get: () => "" },
      json: async () => ({
        ok: true, found: true, title: "Zeta Recap", line_count: 3, markdown: "# Z",
        sections: { goal: { items: ["g"] } },
        drilldown_links: [{ kind: "card", label: "Card S1-01", target: "specs/EPIC_ZZZ/_cns/work/S1-01.md" }],
      }),
    }),
  });
  await envExactPath.app.openRecapDrawer({ epic: "EPIC_ZZZ" });
  const zBtn = envExactPath.byId.get("recapFooterLinks").querySelector('[data-recap-drill-kind="card"]');
  assert(zBtn, "Zeta card drilldown button must exist");
  zBtn.click();
  assert.strictEqual(
    envExactPath.app.getHebbianState().activeInspectorUid,
    "EPIC_ZZZ/S1-01",
    "Path-inferred epic must open EPIC_ZZZ/S1-01 rather than EPIC_AAA/S1-01"
  );

  // Also test lnk.epic override when rel_path differs from target string
  const envExactMeta = createSandbox({
    snapshot: {
      ...twoEpicsSnap,
      items: [
        { uid: "EPIC_AAA/S1-01", id: "S1-01", epic_id: "EPIC_AAA", stream_id: "core", item_kind: "card", title: "Alpha S1-01", status: "in_progress", tags: [] },
        { uid: "EPIC_ZZZ/S1-01", id: "S1-01", epic_id: "EPIC_ZZZ", stream_id: "core", item_kind: "card", title: "Zeta S1-01", status: "in_progress", tags: [] },
      ],
    },
    fetchImpl: async () => ({
      ok: true, status: 200, headers: { get: () => "" },
      json: async () => ({
        ok: true, found: true, title: "Zeta Recap", line_count: 3, markdown: "# Z",
        sections: { goal: { items: ["g"] } },
        drilldown_links: [{ kind: "card", label: "Card S1-01", target: "alt/path/S1-01.md", epic: "EPIC_ZZZ" }],
      }),
    }),
  });
  await envExactMeta.app.openRecapDrawer({ epic: "EPIC_ZZZ" });
  envExactMeta.byId.get("recapFooterLinks").querySelector('[data-recap-drill-kind="card"]').click();
  assert.strictEqual(
    envExactMeta.app.getHebbianState().activeInspectorUid,
    "EPIC_ZZZ/S1-01",
    "lnk.epic must gate stem fallback to EPIC_ZZZ/S1-01"
  );

  // 8. P2 #3: #recapScopeSelect with 45 epics preserves epic #45
  const manyEpics = Array.from({ length: 45 }, (_, idx) => {
    const n = String(idx + 1).padStart(3, "0");
    const day = String(45 - idx).padStart(2, "0");
    return { id: `EPIC_${n}_M`, title: `Epic ${n}`, status: "active", updated: `2026-11-${day}T00:00:00Z` };
  });
  const env45 = createSandbox({
    snapshot: {
      meta: { repo_id: "many-demo", repo_name: "Many Demo", counts: { epics: 45, cards: 0 }, enabled_modules: [] },
      streams: [{ id: "core", title: "Core", color: "#0066cc" }],
      epics: manyEpics,
      items: [],
      decisions: [],
      owner_inbox: [],
      dag: { nodes: [], edges: [] },
      knowledge: { nodes: [], edges: [] },
      audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
      board: { queue_revs: {} },
    },
    fetchImpl: async () => ({
      ok: true, status: 200, headers: { get: () => "" },
      json: async () => ({
        ok: true, found: true, title: "Epic 045", line_count: 3, markdown: "# 45",
        sections: { goal: { items: ["g"] } },
        drilldown_links: [],
      }),
    }),
  });
  await env45.app.openRecapDrawer({ epic: "EPIC_045_M" });
  const sel45 = env45.byId.get("recapScopeSelect");
  assert.strictEqual(sel45.value, "epic:EPIC_045_M", "#recapScopeSelect must preserve epic #45");
  const opt45 = Array.from(sel45.children).find((el) => el.value === "epic:EPIC_045_M");
  assert(opt45, "#recapScopeSelect must append an <option> for epic #45 outside the top 40");

  console.log("EPIC080_CROSS_SEAM_REGRESSIONS_OK");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
'''
    out = _run_node(node_script)
    assert "EPIC080_CROSS_SEAM_REGRESSIONS_OK" in out
