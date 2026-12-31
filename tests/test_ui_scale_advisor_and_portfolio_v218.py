"""Tests for EPIC_076_MSA S2-02: 14-Locale RTL Dashboard UI
- Progressive Scale & Workload Advisor Banner (`#scaleAdvisorBanner`)
- Portfolio `scope="portfolio"` Extension Tabs & Runtime/Extension Diagnostics
- Strict CSRF domain separation (`portfolio_csrf_token` vs repo `RUNTIME.csrf_token`)
- Pure DOM safety (zero innerHTML/outerHTML/insertAdjacentHTML/inline handlers)
- Tier-0 hidden default, RTL `dir="ltr"` command/path isolation, and mobile CSS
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

NEW_SCALE_ADVISOR_KEYS = (
    "scale_advisor.active_count",
    "scale_advisor.cat_micro_swarm",
    "scale_advisor.cat_replica_pool",
    "scale_advisor.cat_topology",
    "scale_advisor.copied_btn",
    "scale_advisor.copied_toast",
    "scale_advisor.copy_btn",
    "scale_advisor.copy_failed_toast",
    "scale_advisor.dismiss_btn",
    "scale_advisor.dismiss_failed_toast",
    "scale_advisor.dismissed_session_toast",
    "scale_advisor.dismissed_toast",
    "scale_advisor.heading",
    "scale_advisor.metric_badge",
    "scale_advisor.micro_swarm_summary",
    "scale_advisor.micro_swarm_title",
    "scale_advisor.replica_pool_summary",
    "scale_advisor.replica_pool_title",
    "scale_advisor.subtitle",
    "scale_advisor.topology_summary",
    "scale_advisor.topology_title",
)

NEW_PORTFOLIO_KEYS = (
    "portfolio.diag_api_version_badge",
    "portfolio.diag_errored_count",
    "portfolio.diag_errors_badge",
    "portfolio.diag_errors_heading",
    "portfolio.diag_heading",
    "portfolio.diag_loaded_badge",
    "portfolio.diag_no_errors",
    "portfolio.diag_python_badge",
    "portfolio.diag_python_unknown",
    "portfolio.diag_runtime_label",
    "portfolio.diag_skipped_count",
    "portfolio.diag_source_badge",
    "portfolio.ext_action_btn",
    "portfolio.ext_action_failed",
    "portfolio.ext_empty_payload",
    "portfolio.ext_invalid_endpoint",
    "portfolio.ext_load_error",
    "portfolio.ext_loading",
    "portfolio.ext_refresh_btn",
    "portfolio.ext_tabs_aria",
    "portfolio.ext_tabs_heading",
    "portfolio.ext_unavailable_csrf",
    "portfolio.ext_unknown_error",
)

ALL_NEW_KEYS = NEW_SCALE_ADVISOR_KEYS + NEW_PORTFOLIO_KEYS
PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")
BIDI_TROJAN_CODEPOINTS = frozenset(range(0x202A, 0x202F)) | frozenset(range(0x2066, 0x206A))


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
    assert proc.returncode == 0, f"Node failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return proc.stdout


def test_new_i18n_keys_present_and_translated_across_all_14_locales() -> None:
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    for k in ALL_NEW_KEYS:
        assert k in en_cat, f"Missing {k} in en.json"
        assert en_cat[k].strip()

    for code in EXPECTED_LOCALES:
        raw = (I18N_DIR / f"{code}.json").read_text(encoding="utf-8")
        assert not any(ord(ch) in BIDI_TROJAN_CODEPOINTS for ch in raw), f"BiDi trojan char in {code}.json"
        cat = json.loads(raw)
        assert list(cat.keys()) == sorted(cat.keys()), f"{code}.json keys must stay sorted"
        for k in ALL_NEW_KEYS:
            assert k in cat, f"Missing {k} in {code}.json"
            assert isinstance(cat[k], str) and cat[k].strip()
            assert sorted(PLACEHOLDER_RE.findall(cat[k])) == sorted(PLACEHOLDER_RE.findall(en_cat[k])), (
                f"Placeholder mismatch in {code}.json[{k!r}]"
            )
        if code != "en":
            translated = sum(1 for k in ALL_NEW_KEYS if cat[k] != en_cat[k])
            assert translated >= len(ALL_NEW_KEYS) - 4, (
                f"{code}.json translated only {translated}/{len(ALL_NEW_KEYS)} new keys"
            )

    zh_cat = json.loads((I18N_DIR / "zh.json").read_text(encoding="utf-8"))
    zhtw_cat = json.loads((I18N_DIR / "zh-TW.json").read_text(encoding="utf-8"))
    diff = sum(1 for k in ALL_NEW_KEYS if zh_cat[k] != zhtw_cat[k])
    assert diff >= 25, f"zh vs zh-TW differ on only {diff}/{len(ALL_NEW_KEYS)} new keys"


def test_static_html_hidden_defaults_and_zero_inline_handlers() -> None:
    html = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="scaleAdvisorBanner" class="scale-advisor-banner" hidden' in html
    assert 'id="portfolioExtTabsHost" class="portfolio-ext-host" hidden' in html
    assert 'id="portfolioDiagnosticsHost" class="portfolio-diag-host" hidden' in html
    assert 'id="portfolioReposHost"' in html

    # Ensure zero inline event handlers (`on*=`) anywhere in index.html
    assert not re.search(r"\son[a-z]+\s*=", html, flags=re.IGNORECASE)

    # Exactly the 8 pre-existing script tags (1 head bootstrap + 7 footer placeholders; no new inline scripts added)
    assert len(re.findall(r"<script\b", html, flags=re.IGNORECASE)) == 8


def test_new_app_js_blocks_are_strictly_pure_dom() -> None:
    js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")

    # Portfolio drawer and extension/diagnostic functions
    pf_start = js.index("function setPortfolioCsrfToken(")
    pf_end = js.index("function updateHeader()")
    pf_block = js[pf_start:pf_end]

    # Scale advisor functions
    sa_start = js.index("function _scaleAdvisorApiUrls()")
    sa_end = js.index("function renderOverviewStorageSpiStrip(")
    sa_block = js[sa_start:sa_end]

    for label, block in (("portfolio", pf_block), ("scale_advisor", sa_block)):
        assert "innerHTML" not in block, f"Forbidden innerHTML in {label}"
        assert "outerHTML" not in block, f"Forbidden outerHTML in {label}"
        assert "insertAdjacentHTML" not in block, f"Forbidden insertAdjacentHTML in {label}"
        assert "document.write" not in block, f"Forbidden document.write in {label}"
        assert "<script" not in block.lower(), f"Forbidden <script in {label}"
        assert not re.search(r"\.on[a-z]+\s*=", block), f"Forbidden inline handler assignment in {label}"


def test_css_rtl_ltr_isolation_and_mobile_rules() -> None:
    css = (ASSETS_DIR / "styles.css").read_text(encoding="utf-8")
    for sel in (
        ".scale-advisor-panel",
        ".scale-advisor-cmd",
        ".portfolio-ext-section",
        ".portfolio-diag-disclosure",
        ".portfolio-diag-path",
        '[dir="rtl"] .scale-advisor-panel',
        '[dir="rtl"] .portfolio-diag-disclosure',
        "@media (max-width: 520px)",
    ):
        assert sel in css, f"Missing CSS selector/rule: {sel}"

    cmd_match = re.search(r"\.scale-advisor-cmd\s*\{([^}]*)\}", css)
    assert cmd_match is not None
    cmd_body = cmd_match.group(1)
    assert "direction: ltr" in cmd_body
    assert "unicode-bidi: isolate" in cmd_body
    assert "overflow-x: auto" in cmd_body

    path_match = re.search(r"\.portfolio-diag-path\s*\{([^}]*)\}", css)
    assert path_match is not None
    path_body = path_match.group(1)
    assert "direction: ltr" in path_body
    assert "unicode-bidi: isolate" in path_body
    assert "overflow-x: auto" in path_body


def test_node_scale_advisor_and_portfolio_runtime_behavior() -> None:
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const path = require("path");

const appCode = fs.readFileSync(path.join("framework", "site_assets", "app.js"), "utf8");
const enCat = JSON.parse(fs.readFileSync(path.join("framework", "site_assets", "i18n", "en.json"), "utf8"));
const arCat = JSON.parse(fs.readFileSync(path.join("framework", "site_assets", "i18n", "ar.json"), "utf8"));
const heCat = JSON.parse(fs.readFileSync(path.join("framework", "site_assets", "i18n", "he.json"), "utf8"));

function makeEl(tag) {
  const listeners = new Map();
  const attrs = new Map();
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    id: "",
    className: "",
    textContent: "",
    hidden: false,
    open: false,
    type: "",
    value: "",
    style: {},
    dataset: {},
    children: [],
    parentNode: null,
    get firstChild() {
      return el.children.length ? el.children[0] : null;
    },
    appendChild(child) {
      if (!child) return child;
      child.parentNode = el;
      el.children.push(child);
      return child;
    },
    removeChild(child) {
      el.children = el.children.filter((c) => c !== child);
      return child;
    },
    remove() {
      if (el.parentNode && Array.isArray(el.parentNode.children)) {
        el.parentNode.children = el.parentNode.children.filter((c) => c !== el);
      }
    },
    querySelector(sel) {
      if (typeof sel === "string" && sel.includes("toast")) return makeEl("button");
      return null;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") el.id = String(v);
      if (k === "open") el.open = true;
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    hasAttribute(k) {
      return attrs.has(k);
    },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    dispatch(ev, eventObj) {
      const fns = listeners.get(ev) || [];
      for (const fn of fns) fn(eventObj || { preventDefault() {}, stopPropagation() {} });
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const ch of n.children || []) {
          if (sel === "[data-scale-dismiss]" && ch.getAttribute && ch.getAttribute("data-scale-dismiss")) out.push(ch);
          if (sel === "[data-scale-copy]" && ch.getAttribute && ch.getAttribute("data-scale-copy")) out.push(ch);
          if (sel === "code" && ch.tagName === "CODE") out.push(ch);
          if (sel === "button" && ch.tagName === "BUTTON") out.push(ch);
          if (sel === "details" && ch.tagName === "DETAILS") out.push(ch);
          if (sel === "[role=tab]" && ch.getAttribute && ch.getAttribute("role") === "tab") out.push(ch);
          walk(ch);
        }
      };
      walk(el);
      return out;
    },
    showModal() { el.open = true; },
    close() { el.open = false; },
    select() {},
    classList: {
      add() {},
      remove() {},
      toggle() {},
      contains() { return false; },
    },
  };
  let _inner = "";
  Object.defineProperty(el, "innerHTML", {
    get() { return _inner; },
    set(v) {
      _inner = String(v);
      el.children = [];
    },
  });
  return el;
}

const byId = new Map();
for (const id of [
  "scaleAdvisorBanner",
  "portfolioDialog",
  "portfolioDialogBadges",
  "portfolioDialogBody",
  "portfolioReposHost",
  "portfolioExtTabsHost",
  "portfolioDiagnosticsHost",
  "toastContainer",
]) {
  const node = makeEl(id === "portfolioDialog" ? "dialog" : "div");
  node.id = id;
  byId.set(id, node);
}

const fetchCalls = [];
let mockFetchHandler = async () => ({ ok: true, status: 200, headers: { get() { return null; } }, json: async () => ({}) });

const runtime = {
  live_api: "/api/snapshot.json",
  state_api: "/api/state",
  api_base: "",
  portfolio_api: "/api/portfolio",
  writable: true,
  csrf_token: "repo-csrf-AAA",
  repo_id: "demo-repo",
  portfolio: [{ repo_id: "demo-repo", repo_name: "Demo", writable: true, trust_status: "verified" }],
};

const fallbackEls = new Map();
const doc = {
  documentElement: { lang: "en-US", dir: "ltr" },
  body: makeEl("body"),
  getElementById(id) {
    if (byId.has(id)) return byId.get(id);
    if (!fallbackEls.has(id)) {
      const f = makeEl("div");
      f.id = id;
      fallbackEls.set(id, f);
    }
    return fallbackEls.get(id);
  },
  createElement(tag) { return makeEl(tag); },
  createTextNode(txt) { return { nodeType: 3, textContent: String(txt), children: [] }; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
  removeEventListener() {},
  execCommand() { return true; },
};

const modObj = { exports: {} };
const sandbox = {
  console,
  setTimeout,
  clearTimeout,
  Promise,
  Set,
  Map,
  URL,
  URLSearchParams,
  module: modObj,
  exports: modObj.exports,
  fetch: async (url, opts) => {
    fetchCalls.push({ url: String(url), opts: opts || {} });
    return mockFetchHandler(String(url), opts || {});
  },
  navigator: { clipboard: { writeText: async () => {} } },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  location: { href: "http://127.0.0.1:8765/", search: "", pathname: "/", origin: "http://127.0.0.1:8765" },
  document: doc,
  __EOS_LIVE_API__: "/api/snapshot.json",
  __EOS_RUNTIME__: runtime,
  __EOS_SNAPSHOT__: { meta: { repo_id: "demo-repo", repo_name: "Demo", counts: {} }, streams: [], epics: [], items: [], decisions: [] },
  __EOS_I18N_EN__: enCat,
  __EOS_I18N_BUNDLES__: { en: enCat, ar: arCat, he: heCat },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
sandbox.self = sandbox;

// Avoid running full init() side effects on boot
const patched = appCode.replace("if (_HAS_DOCUMENT) {\n    init();\n  }", "");
vm.runInNewContext(patched, sandbox, { filename: "app.js" });

const api = modObj.exports;
assert.ok(api && typeof api.renderScaleAdvisorBannerDom === "function", "module.exports API must be exported");

(async () => {
  const bannerHost = byId.get("scaleAdvisorBanner");

  // 1. Tier-0 empty state => completely hidden with zero visual chrome
  api.renderScaleAdvisorBannerDom(bannerHost, []);
  assert.strictEqual(bannerHost.hidden, true, "Tier-0 empty advisories must hide banner");
  assert.strictEqual(bannerHost.children.length, 0, "Tier-0 banner must render zero child nodes");

  // 2. Active advisories render with LTR command isolation and localized text
  const advisories = [
    {
      hint_id: "scale_advisor_topology",
      category: "topology",
      observed: 10,
      threshold: 8,
      recommended_preset: "hierarchical",
      command: "cns topology plan --preset hierarchical --json",
    },
    {
      hint_id: "scale_advisor_micro_swarm",
      category: "micro_swarm",
      observed: 25,
      threshold: 20,
      recommended_primitive: "triage",
      command: "cns micro-swarm run --primitive triage --items-file items.json --json",
    },
    {
      hint_id: "scale_advisor_replica_pool",
      category: "replica_pool",
      observed: 3,
      threshold: 2,
      command: "cns models pool status --json",
    },
  ];
  api.renderScaleAdvisorBannerDom(bannerHost, advisories);
  assert.strictEqual(bannerHost.hidden, false, "Active advisories must show banner");
  const codes = bannerHost.querySelectorAll("code");
  assert.strictEqual(codes.length, 3, "Each advisory must render its CLI command");
  for (const c of codes) {
    assert.strictEqual(c.getAttribute("dir"), "ltr", "CLI command must be LTR-isolated");
  }

  // 3. Dismiss on writable repo uses repo-scoped CSRF token (NOT portfolio token)
  api.setPortfolioCsrfToken("portfolio-csrf-ZZZ");
  assert.strictEqual(runtime.csrf_token, "repo-csrf-AAA", "setPortfolioCsrfToken must never overwrite repo CSRF");
  fetchCalls.length = 0;
  mockFetchHandler = async () => ({
    ok: true,
    status: 200,
    headers: { get() { return null; } },
    json: async () => ({ ok: true, hint_id: "scale_advisor_topology", dismissed: ["scale_advisor_topology"] }),
  });
  const dRes = await api.dismissScaleAdvisorHint("scale_advisor_topology", bannerHost);
  assert.strictEqual(dRes.ok, true);
  assert.strictEqual(dRes.mode, "server");
  assert.strictEqual(fetchCalls.length, 1);
  assert.strictEqual(fetchCalls[0].url, "/api/hints/dismiss");
  assert.strictEqual(fetchCalls[0].opts.headers["X-SwarmCNS-CSRF"], "repo-csrf-AAA");

  // 4. Portfolio CSRF domain separation & endpoint allowlist
  assert.strictEqual(api.isSafePortfolioPluginEndpoint("/api/portfolio/ext/demo/data"), true);
  assert.strictEqual(api.isSafePortfolioPluginEndpoint("/api/ext/demo/data"), false);
  assert.strictEqual(api.isSafePortfolioPluginEndpoint("/api/portfolio/ext/../secret"), false);
  assert.strictEqual(api.isSafePortfolioPluginEndpoint("https://evil.example/x"), false);

  fetchCalls.length = 0;
  const badUrlRes = await api.apiPostPortfolioJson("/api/ext/demo/act", { a: 1 });
  assert.strictEqual(badUrlRes.res.ok, false);
  assert.strictEqual(badUrlRes.data.error, "invalid_portfolio_endpoint");
  assert.strictEqual(fetchCalls.length, 0, "Invalid portfolio URL must not call fetch");

  const goodPfRes = await api.apiPostPortfolioJson("/api/portfolio/ext/demo/act", { a: 1 });
  assert.strictEqual(goodPfRes.res.ok, true);
  assert.strictEqual(fetchCalls.length, 1);
  assert.strictEqual(fetchCalls[0].opts.headers["X-SwarmCNS-CSRF"], "portfolio-csrf-ZZZ");

  // Clearing portfolio CSRF must NOT fall back to repo CSRF
  api.setPortfolioCsrfToken(null);
  fetchCalls.length = 0;
  const missingTokRes = await api.apiPostPortfolioJson("/api/portfolio/ext/demo/act", { a: 1 });
  assert.strictEqual(missingTokRes.res.ok, false);
  assert.strictEqual(missingTokRes.data.error, "missing_portfolio_csrf");
  assert.strictEqual(fetchCalls.length, 0, "Missing portfolio CSRF must refuse without falling back to repo CSRF");

  // 5. Portfolio extension tabs hidden when empty; pure-DOM safe when non-empty
  const extHost = byId.get("portfolioExtTabsHost");
  api.renderPortfolioExtTabsDom(extHost, []);
  assert.strictEqual(extHost.hidden, true, "Empty portfolio_tabs must stay hidden");
  assert.strictEqual(extHost.children.length, 0);

  fetchCalls.length = 0;
  mockFetchHandler = async () => ({
    ok: true,
    status: 200,
    headers: { get() { return null; } },
    json: async () => ({
      title: "Fleet Summary",
      items: [{ label: "Probe", value: "<img src=x onerror=alert(1)>" }],
    }),
  });
  api.renderPortfolioExtTabsDom(extHost, [
    { id: "fleet", label: "Fleet", data_url: "/api/portfolio/ext/demo/fleet" },
  ]);
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(extHost.hidden, false);
  assert.strictEqual(extHost.querySelectorAll("[role=tab]").length, 1);
  // Ensure malicious payload string stayed pure textContent (zero <img> tags)
  const dumpText = (n) => [n.textContent || ""].concat((n.children || []).map(dumpText)).join(" ");
  assert.ok(dumpText(extHost).includes("<img src=x onerror=alert(1)>"), "Payload must be preserved as literal text");

  // 6. Portfolio diagnostics: collapsed when 0 errors, expanded+highlighted when errors exist
  const diagHost = byId.get("portfolioDiagnosticsHost");
  api.renderPortfolioDiagnosticsDom(
    diagHost,
    {
      api_version: "1.4",
      runtime_python: "/opt/homebrew/bin/python3.12",
      python_version: "3.12.7",
      runtime_source: "runtime_pin",
      loaded_count: 2,
      skipped_count: 0,
      errored_count: 0,
      errors: [],
    },
    "/opt/homebrew/bin/python3.12",
    "3.12.7"
  );
  assert.strictEqual(diagHost.hidden, false);
  const detOk = diagHost.querySelectorAll("details")[0];
  assert.strictEqual(detOk.open, false, "Diagnostics must be collapsed when 0 errors");
  assert.ok(!detOk.className.includes("is-has-errors"));
  assert.strictEqual(diagHost.querySelectorAll("code")[0].getAttribute("dir"), "ltr");

  api.renderPortfolioDiagnosticsDom(
    diagHost,
    {
      api_version: "1.4",
      runtime_python: "/opt/homebrew/bin/python3.12",
      python_version: "3.12.7",
      loaded_count: 1,
      skipped_count: 0,
      errored_count: 1,
      errors: [{ name: "broken_plugin", hook: "register_dashboard_tabs", reason: "<script>bad()</script> redacted" }],
    },
    "/opt/homebrew/bin/python3.12",
    "3.12.7"
  );
  const detErr = diagHost.querySelectorAll("details")[0];
  assert.strictEqual(detErr.open, true, "Diagnostics must auto-open when errors > 0");
  assert.ok(detErr.className.includes("is-has-errors"));
  assert.ok(dumpText(diagHost).includes("<script>bad()</script> redacted"));

  // 7. Read-only Scale Advisor dismissal skips POST and session-hides cleanly
  runtime.writable = false;
  fetchCalls.length = 0;
  const roDismiss = await api.dismissScaleAdvisorHint("scale_advisor_micro_swarm", bannerHost);
  assert.strictEqual(roDismiss.ok, true);
  assert.strictEqual(roDismiss.mode, "session");
  assert.strictEqual(fetchCalls.length, 0, "Read-only dismiss must not POST");

  // 8. RTL Arabic & Hebrew localization + dir="ltr" isolation preserved on CLI commands
  if (typeof api.setLocale === "function") {
    await api.setLocale("ar");
    api.renderScaleAdvisorBannerDom(bannerHost, [advisories[2]]);
    assert.strictEqual(doc.documentElement.dir, "rtl");
    assert.ok(dumpText(bannerHost).includes(arCat["scale_advisor.heading"]), "Arabic heading must render");
    assert.strictEqual(bannerHost.querySelectorAll("code")[0].getAttribute("dir"), "ltr");

    await api.setLocale("he");
    api.renderScaleAdvisorBannerDom(bannerHost, [advisories[2]]);
    assert.strictEqual(doc.documentElement.dir, "rtl");
    assert.ok(dumpText(bannerHost).includes(heCat["scale_advisor.heading"]), "Hebrew heading must render");
    assert.strictEqual(bannerHost.querySelectorAll("code")[0].getAttribute("dir"), "ltr");
    await api.setLocale("en");
  }

  // 9. openPortfolioDrawer stores portfolio_csrf_token separately from RUNTIME.csrf_token
  fetchCalls.length = 0;
  mockFetchHandler = async (url) => {
    if (url === "/api/portfolio") {
      return {
        ok: true,
        status: 200,
        headers: { get() { return null; } },
        json: async () => ({
          ok: true,
          repos: [{ repo_id: "demo-repo", repo_name: "Demo", writable: true, trust_status: "verified" }],
          portfolio_tabs: [],
          portfolio_csrf_token: "live-pf-token-999",
          runtime_python: "/opt/homebrew/bin/python3.12",
          python_version: "3.12.7",
          extension_diagnostics: { api_version: "1.4", loaded_count: 1, skipped_count: 0, errored_count: 0, errored: [] },
        }),
      };
    }
    return { ok: true, status: 200, headers: { get() { return null; } }, json: async () => ({}) };
  };
  await api.openPortfolioDrawer();
  assert.strictEqual(api.getPortfolioCsrfToken(), "live-pf-token-999");
  assert.strictEqual(runtime.csrf_token, "repo-csrf-AAA", "openPortfolioDrawer must not mutate repo CSRF");
  assert.strictEqual(byId.get("portfolioExtTabsHost").hidden, true, "Empty portfolio_tabs stays hidden in drawer");
  assert.strictEqual(byId.get("portfolioDiagnosticsHost").hidden, false);
  assert.strictEqual(byId.get("portfolioDiagnosticsHost").querySelectorAll("details")[0].open, false);

  console.log("ALL_UI_CHECKS_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    out = _run_node(script)
    assert "ALL_UI_CHECKS_PASSED" in out
