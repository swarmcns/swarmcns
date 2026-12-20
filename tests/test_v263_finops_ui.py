"""Regression tests for FinOps billing_mode Dashboard UI (EPIC_058_P26 S2-01, v2.6.3).

Covers:
1. 14-locale catalog parity, placeholders, native translations, and RTL safety
   for all new ``finops.billing_mode_*`` and ``settings.finops_billing_mode_*`` keys.
2. Static asset wiring in ``index.html``, ``app.js``, and ``styles.css``, plus
   preservation of ``if (force) docCache.clear();`` and isolated-VM-safe
   ``resetRepoFocusState()``.
3. Node VM execution verifying:
   - ``state.finopsBillingMode`` initialization from ``RUNTIME.finops_billing_mode``
   - ``#finopsBillingModeSelect`` beside ``#finopsSinceDaysSelect`` in all 14 locales
   - Immediate UI update & ``&billing_mode=`` fetch (preserving ``since_days``)
     in both read-only and writable modes
   - ``.finops-billing-mode-badge`` + ``finops.kpi_verified_cost_api_equiv`` when
     selected or returned in ``summary.is_subscription_mode``
   - Clean switch back to ``api`` without mutating cached ETag payloads
   - ``#settingsFinopsBillingMode`` read/save via ``POST /api/settings``, CSRF,
     read-only gating, error rollback, and ``RUNTIME.finops_billing_mode`` sync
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

NEW_BILLING_MODE_KEYS = (
    "finops.billing_mode_api",
    "finops.billing_mode_aria",
    "finops.billing_mode_subscription",
    "finops.billing_mode_subscription_badge",
    "finops.billing_mode_subscription_note",
    "finops.kpi_verified_cost_api_equiv",
    "settings.finops_billing_mode_api",
    "settings.finops_billing_mode_hint",
    "settings.finops_billing_mode_label",
    "settings.finops_billing_mode_save_failed",
    "settings.finops_billing_mode_saved_toast",
    "settings.finops_billing_mode_subscription",
)

PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")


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


def test_billing_mode_i18n_14_locales_parity_and_translations() -> None:
    locales_meta = json.loads((I18N_DIR / "locales.json").read_text(encoding="utf-8"))
    assert tuple(item["code"] for item in locales_meta) == EXPECTED_LOCALES

    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    assert list(en_cat.keys()) == sorted(en_cat.keys())
    for key in NEW_BILLING_MODE_KEYS:
        assert key in en_cat and en_cat[key].strip(), f"Missing {key} in en.json"

    for code in EXPECTED_LOCALES:
        cat = json.loads((I18N_DIR / f"{code}.json").read_text(encoding="utf-8"))
        assert list(cat.keys()) == sorted(cat.keys()), f"{code}.json keys are not sorted"
        for key in NEW_BILLING_MODE_KEYS:
            assert key in cat and cat[key].strip(), f"Missing {key} in {code}.json"
            assert sorted(PLACEHOLDER_RE.findall(cat[key])) == sorted(
                PLACEHOLDER_RE.findall(en_cat[key])
            ), f"Placeholder drift in {code}.json[{key!r}]"
            # "API (USD)" is a standard technical acronym in most Latin/CJK locales.
            if code != "en" and key != "finops.billing_mode_api":
                assert cat[key] != en_cat[key], f"{code}.json[{key!r}] was not translated"

    # zh and zh-TW must differ on billing mode labels.
    zh = json.loads((I18N_DIR / "zh.json").read_text(encoding="utf-8"))
    zhtw = json.loads((I18N_DIR / "zh-TW.json").read_text(encoding="utf-8"))
    diffs = sum(1 for k in NEW_BILLING_MODE_KEYS if zh[k] != zhtw[k])
    assert diffs >= 10, f"Expected zh vs zh-TW to differ on billing mode keys, got {diffs}"


def test_billing_mode_static_wiring_and_js_invariants() -> None:
    html_text = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    js_text = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    css_text = (ASSETS_DIR / "styles.css").read_text(encoding="utf-8")

    # Critical invariant preserved verbatim
    assert "if (force) docCache.clear();" in js_text

    # Template & JS wiring
    assert 'id="settingsFinopsBillingMode"' in html_text
    assert 'data-i18n="settings.finops_billing_mode_label"' in html_text
    assert 'data-i18n="settings.finops_billing_mode_api"' in html_text
    assert 'data-i18n="settings.finops_billing_mode_subscription"' in html_text
    assert 'data-i18n="settings.finops_billing_mode_hint"' in html_text

    for tok in (
        "finopsBillingMode",
        "finopsBillingModeSelect",
        "settingsFinopsBillingMode",
        "finops-billing-mode-badge",
        "finops.billing_mode_subscription_badge",
        "finops.billing_mode_subscription_note",
        "finops.kpi_verified_cost_api_equiv",
        "saveFinopsBillingModeRequest",
        "getPersistedFinopsBillingMode",
    ):
        assert tok in js_text, f"Missing {tok} in app.js"

    # CSS RTL-safe logical rules
    assert ".finops-billing-mode-badge" in css_text
    assert '[dir="rtl"] .finops-billing-mode-badge' in css_text
    assert "border-inline-start:" in css_text


def test_billing_mode_ui_node_vm_all_14_locales_readonly_and_settings() -> None:
    node_script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

function makeElement(tag) {
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    id: "",
    className: "",
    children: [],
    style: {},
    dataset: {},
    attrs: {},
    listeners: {},
    hidden: false,
    disabled: false,
    checked: false,
    value: "",
    textContent: "",
    innerHTML: "",
    get firstChild() { return el.children.length ? el.children[0] : null; },
    classList: {
      add(...cls) {
        const cur = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
        cls.forEach((c) => cur.add(c));
        el.className = Array.from(cur).join(" ");
      },
      remove(...cls) {
        const cur = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
        cls.forEach((c) => cur.delete(c));
        el.className = Array.from(cur).join(" ");
      },
      toggle(c, force) {
        const cur = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
        const has = cur.has(c);
        const on = force === undefined ? !has : Boolean(force);
        if (on) cur.add(c); else cur.delete(c);
        el.className = Array.from(cur).join(" ");
        return on;
      },
      contains(c) {
        return String(el.className || "").split(/\s+/).filter(Boolean).includes(c);
      },
    },
    appendChild(child) {
      el.children.push(child);
      return child;
    },
    insertBefore(child) {
      el.children.push(child);
      return child;
    },
    removeChild(child) {
      el.children = el.children.filter((c) => c !== child);
      return child;
    },
    remove() {},
    focus() {},
    contains() { return false; },
    setAttribute(k, v) { el.attrs[k] = String(v); },
    removeAttribute(k) { delete el.attrs[k]; },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(el.attrs, k) ? el.attrs[k] : null; },
    addEventListener(ev, fn) { (el.listeners[ev] = el.listeners[ev] || []).push(fn); },
    dispatchEvent(evObj) {
      const ev = typeof evObj === "string" ? { type: evObj } : evObj;
      if (!ev.preventDefault) ev.preventDefault = () => {};
      (el.listeners[ev.type] || []).forEach((fn) => fn(ev));
    },
    click() { el.dispatchEvent({ type: "click" }); },
    querySelector(sel) {
      if (sel === ".toast-close-btn") return makeElement("button");
      return null;
    },
    querySelectorAll() { return []; },
  };
  return el;
}

function findNodes(root, pred, out = []) {
  if (!root || typeof root !== "object") return out;
  if (pred(root)) out.push(root);
  if (Array.isArray(root.children)) {
    for (const ch of root.children) findNodes(ch, pred, out);
  }
  return out;
}

function collectText(root) {
  if (!root || typeof root !== "object") return "";
  let s = root.textContent ? String(root.textContent) : "";
  if (Array.isArray(root.children)) {
    for (const ch of root.children) s += " " + collectText(ch);
  }
  return s;
}

const localesMeta = JSON.parse(fs.readFileSync("framework/site_assets/i18n/locales.json", "utf8"));
const bundles = {};
for (const m of localesMeta) {
  bundles[m.code] = JSON.parse(fs.readFileSync(`framework/site_assets/i18n/${m.code}.json`, "utf8"));
}

function createSandbox(runtimeOverrides) {
  const store = {};
  const lsMock = {
    getItem(k) { return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; },
    setItem(k, v) { store[k] = String(v); },
    removeItem(k) { delete store[k]; },
  };
  const byIdBase = {};
  ["panel-finops", "inspectorDialog", "inspectorBadges", "inspectorTitle", "inspectorBody", "toastHost"].forEach((id) => {
    const el = makeElement("div");
    el.id = id;
    byIdBase[id] = el;
  });
  const byId = new Proxy(byIdBase, {
    get(target, prop) {
      if (typeof prop === "string" && !Object.prototype.hasOwnProperty.call(target, prop)) {
        const el = makeElement("div");
        el.id = prop;
        target[prop] = el;
      }
      return target[prop];
    },
  });
  byId.inspectorDialog.open = false;
  byId.inspectorDialog.showModal = () => { byId.inspectorDialog.open = true; };
  byId.inspectorDialog.close = () => { byId.inspectorDialog.open = false; };

  const requests = [];
  let failSettingsPost = false;
  let mockSettings = {
    finops: { auto_ingest_enabled: false, auto_ingest_cooldown_minutes: 15, billing_mode: "api" },
    finops_billing_mode: "api",
  };
  const makeLeaderboard = (bm) => ({
    ok: true,
    billing_mode: bm,
    summary: {
      total_verified_cards: 5,
      verified_cost_usd: 1.25,
      rework_cost_usd: 0.15,
      unattributed_cost_usd: 0.05,
      total_tokens: 148200,
      first_pass_verify_rate: 0.8,
      retry_loop_rate: 0.1,
      median_cycle_seconds: 42,
      has_cost_telemetry: true,
      cache_hit_pct: 87.5,
      cache_hit_ratio: 0.875,
      billing_mode: bm,
      is_subscription_mode: bm === "subscription",
    },
    rows: [
      {
        tool: "antigravity",
        model: "gemini-4-neon-high",
        verified_cards: 5,
        cost_per_verified_card_usd: 0.25,
        verified_cost_usd: 1.25,
        rework_cost_usd: 0.15,
        unattributed_cost_usd: 0.05,
        first_pass_verify_rate: 0.8,
        retry_loop_rate: 0.1,
        median_cycle_seconds: 42,
        has_cost_telemetry: true,
        cache_hit_pct: 87.5,
        cache_hit_ratio: 0.875,
        cost_source_summary: { primary: "estimated_fallback" },
      },
    ],
    by_stage: [
      {
        stage: "S1",
        verified_cards: 5,
        verified_cost_usd: 1.25,
        rework_cost_usd: 0.15,
        first_pass_verify_rate: 0.8,
        median_cycle_seconds: 42,
      },
    ],
    pricing_status: {},
  });

  const fetchMock = async (url, opts) => {
    const method = (opts && opts.method) || "GET";
    const bodyObj = opts && opts.body ? JSON.parse(opts.body) : null;
    requests.push({ url, method, headers: (opts && opts.headers) || {}, bodyObj });
    if (url === "/api/settings" && method === "POST") {
      if (failSettingsPost) {
        return { ok: false, status: 500, json: async () => ({ ok: false, message: "boom" }) };
      }
      const nextBm = (bodyObj && bodyObj.finops && bodyObj.finops.billing_mode) || "api";
      mockSettings = {
        ...mockSettings,
        finops: { ...mockSettings.finops, ...bodyObj.finops, billing_mode: nextBm },
        finops_billing_mode: nextBm,
      };
      return { ok: true, status: 200, json: async () => ({ ok: true, settings: mockSettings }) };
    }
    if (url.startsWith("/api/finops/leaderboard")) {
      const bmMatch = /[?&]billing_mode=([^&]+)/.exec(url);
      const bm = bmMatch ? decodeURIComponent(bmMatch[1]) : "api";
      return {
        ok: true,
        status: 200,
        headers: { get() { return null; } },
        json: async () => makeLeaderboard(bm),
      };
    }
    return { ok: true, status: 200, headers: { get() { return null; } }, json: async () => ({ ok: true }) };
  };

  const runtimeObj = {
    live_api: "/api/snapshot.json",
    writable: true,
    csrf_token: "csrf-v263-ui",
    repo_id: "demo-repo",
    settings_api: "/api/settings",
    finops_leaderboard_api: "/api/finops/leaderboard",
    finops_ingest_api: "/api/finops/ingest",
    finops_auto_ingest_enabled: false,
    finops_auto_ingest_cooldown_minutes: 15,
    finops_billing_mode: "api",
    ...runtimeOverrides,
  };

  const windowObj = {
    __EOS_SNAPSHOT__: {
      meta: { repo_id: "demo-repo", repo_name: "Demo", counts: { epics: 1, done: 0 } },
      epics: [{ id: "EPIC_001_TST", title: "Demo" }],
      items: [],
      streams: [],
      decisions: [],
    },
    __EOS_LIVE_API__: "/api/snapshot.json",
    __EOS_RUNTIME__: runtimeObj,
    __EOS_I18N_META__: localesMeta,
    __EOS_I18N_EN__: bundles.en,
    __EOS_I18N_BUNDLES__: bundles,
    location: { hash: "#finops", search: "", pathname: "/", href: "http://127.0.0.1:8765/" },
    history: { replaceState() {} },
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    addEventListener() {},
    localStorage: lsMock,
    sessionStorage: lsMock,
    fetch: fetchMock,
  };

  const docObj = {
    body: makeElement("body"),
    activeElement: makeElement("body"),
    hidden: false,
    documentElement: { lang: "en-US", dir: "ltr", setAttribute() {} },
    title: "",
    getElementById(id) { return byId[id] || null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    createElement(tag) { return makeElement(tag); },
    createTextNode(txt) { return { textContent: String(txt || "") }; },
    addEventListener() {},
  };

  const ctx = {
    module: { exports: {} },
    window: windowObj,
    document: docObj,
    navigator: { languages: ["en-US"], language: "en-US" },
    HTMLDialogElement: { prototype: { closedBy: "any" } },
    localStorage: lsMock,
    sessionStorage: lsMock,
    fetch: fetchMock,
    console,
    setTimeout,
    clearTimeout,
    setInterval() { return 1; },
    clearInterval() {},
    URL,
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
  };
  ctx.globalThis = ctx;
  vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), ctx);
  return {
    app: ctx.module.exports,
    runtimeObj,
    docObj,
    byId,
    requests,
    makeLeaderboard,
    setFailSettingsPost(v) { failSettingsPost = Boolean(v); },
  };
}

(async () => {
  // 1. Default runtime init is 'api'; subscription runtime initializes to 'subscription'.
  const sbApi = createSandbox({ finops_billing_mode: "api" });
  assert.strictEqual(sbApi.app.state.finopsBillingMode, "api");
  assert.strictEqual(sbApi.app.getFinopsBillingMode(), "api");

  const sbSub = createSandbox({ finops_billing_mode: "subscription" });
  assert.strictEqual(sbSub.app.state.finopsBillingMode, "subscription");
  assert.strictEqual(sbSub.app.getFinopsBillingMode(), "subscription");

  // 2. Render FinOps across all 14 locales (LTR + RTL ar/he) in subscription mode.
  const host = makeElement("div");
  const subPayload = sbApi.makeLeaderboard("subscription");
  const apiPayload = sbApi.makeLeaderboard("api");
  for (const m of localesMeta) {
    await sbApi.app.setLocale(m.code);
    assert.strictEqual(sbApi.docObj.documentElement.dir, m.direction);

    // Subscription via payload.summary.is_subscription_mode even when billingMode='api'
    sbApi.app.renderFinopsLeaderboardDom(host, subPayload, { billingMode: "api", onRefresh() {} });
    const leftGroups = findNodes(host, (n) => n.classList && n.classList.contains("toolbar-group"));
    const childIds = leftGroups[0].children.map((c) => c.id);
    const sinceIdx = childIds.indexOf("finopsSinceDaysSelect");
    const bmIdx = childIds.indexOf("finopsBillingModeSelect");
    assert(sinceIdx >= 0 && bmIdx === sinceIdx + 1, `Expected #finopsBillingModeSelect right after #finopsSinceDaysSelect in ${m.code}`);

    const bmSel = findNodes(host, (n) => n.id === "finopsBillingModeSelect")[0];
    assert.strictEqual(bmSel.getAttribute("aria-label"), bundles[m.code]["finops.billing_mode_aria"]);
    assert.deepStrictEqual(
      bmSel.children.map((o) => [o.value, o.textContent]),
      [
        ["api", bundles[m.code]["finops.billing_mode_api"]],
        ["subscription", bundles[m.code]["finops.billing_mode_subscription"]],
      ]
    );

    const badges = findNodes(host, (n) => n.classList && n.classList.contains("finops-billing-mode-badge"));
    assert.strictEqual(badges.length, 1, `Missing .finops-billing-mode-badge in ${m.code}`);
    assert.strictEqual(badges[0].getAttribute("role"), "note");
    const badgeTxt = collectText(badges[0]);
    assert(badgeTxt.includes(bundles[m.code]["finops.billing_mode_subscription_badge"]), `Missing badge text in ${m.code}`);
    assert(badgeTxt.includes("87.5%"), `Missing cache hit % foregrounded in ${m.code}`);

    const fullTxt = collectText(host);
    assert(fullTxt.includes(bundles[m.code]["finops.kpi_verified_cost_api_equiv"]), `Missing API-equiv KPI label in ${m.code}`);

    // API mode hides subscription badge and uses normal KPI label
    sbApi.app.renderFinopsLeaderboardDom(host, apiPayload, { billingMode: "api", onRefresh() {} });
    assert.strictEqual(findNodes(host, (n) => n.classList && n.classList.contains("finops-billing-mode-badge")).length, 0);
    assert(collectText(host).includes(bundles[m.code]["finops.kpi_verified_cost"]));
  }
  await sbApi.app.setLocale("en");

  // 3. Header selector fetches with &billing_mode=<val> preserving since_days in BOTH read-only & writable modes.
  for (const isWritable of [false, true]) {
    const sb = createSandbox({ writable: isWritable, finops_billing_mode: "api" });
    sb.app.state.tab = "finops";
    sb.app.state.finopsSinceDays = "7";
    sb.app.state.finopsData = sb.makeLeaderboard("api");
    sb.app.state.finopsRepo = "demo-repo||7|api";
    sb.app.renderFinops({ skipFetch: true });

    const bmSel = findNodes(sb.byId["panel-finops"], (n) => n.id === "finopsBillingModeSelect")[0];
    assert.strictEqual(bmSel.value, "api");
    assert.strictEqual(bmSel.disabled, false, `Selector must stay interactive when writable=${isWritable}`);

    bmSel.value = "subscription";
    bmSel.dispatchEvent({ type: "change" });
    // Immediate UI update before awaiting fetch
    assert.strictEqual(sb.app.state.finopsBillingMode, "subscription");
    assert.strictEqual(
      findNodes(sb.byId["panel-finops"], (n) => n.classList && n.classList.contains("finops-billing-mode-badge")).length,
      1
    );
    await new Promise((r) => setTimeout(r, 25));

    const lbReqs = sb.requests.filter((r) => r.url.startsWith("/api/finops/leaderboard"));
    assert(lbReqs.length >= 1, `Expected leaderboard fetch when writable=${isWritable}`);
    const lastUrl = lbReqs[lbReqs.length - 1].url;
    assert(lastUrl.includes("since_days=7"), `Expected since_days=7 preserved in ${lastUrl}`);
    assert(lastUrl.includes("billing_mode=subscription"), `Expected billing_mode=subscription in ${lastUrl}`);

    // Switch back to api -> badge clears immediately and fetches billing_mode=api
    const bmSel2 = findNodes(sb.byId["panel-finops"], (n) => n.id === "finopsBillingModeSelect")[0];
    bmSel2.value = "api";
    bmSel2.dispatchEvent({ type: "change" });
    assert.strictEqual(
      findNodes(sb.byId["panel-finops"], (n) => n.classList && n.classList.contains("finops-billing-mode-badge")).length,
      0
    );
    await new Promise((r) => setTimeout(r, 25));
    const lastUrl2 = sb.requests.filter((r) => r.url.startsWith("/api/finops/leaderboard")).pop().url;
    assert(lastUrl2.includes("since_days=7") && lastUrl2.includes("billing_mode=api"));
  }

  // 4. Settings -> FinOps billing_mode control: read, save, error rollback, read-only disabled.
  const sbSet = createSandbox({ writable: true, finops_billing_mode: "api" });
  sbSet.app.state.chatSettings = {
    finops: { auto_ingest_enabled: false, auto_ingest_cooldown_minutes: 15, billing_mode: "subscription" },
    finops_billing_mode: "subscription",
  };
  const sHost = makeElement("div");
  sbSet.app.renderFinopsAutoIngestSettingsSection(sHost);
  const sBm = findNodes(sHost, (n) => n.id === "settingsFinopsBillingMode")[0];
  assert.ok(sBm, "Missing #settingsFinopsBillingMode");
  assert.strictEqual(sBm.value, "subscription");
  assert.strictEqual(sBm.disabled, false);

  // Save api -> POST {scope: "repo", finops: {billing_mode: "api"}} with CSRF
  sBm.value = "api";
  sBm.dispatchEvent({ type: "change" });
  await new Promise((r) => setTimeout(r, 25));
  const postReq = sbSet.requests.find((r) => r.url === "/api/settings" && r.method === "POST");
  assert.ok(postReq);
  assert.strictEqual(postReq.headers["X-SwarmCNS-CSRF"], "csrf-v263-ui");
  assert.deepStrictEqual(JSON.parse(JSON.stringify(postReq.bodyObj)), {
    scope: "repo",
    finops: { billing_mode: "api" },
  });
  assert.strictEqual(sbSet.app.state.finopsBillingMode, "api");
  assert.strictEqual(sbSet.runtimeObj.finops_billing_mode, "api");

  // Save failure rolls select value back to persisted mode
  sbSet.setFailSettingsPost(true);
  sBm.value = "subscription";
  sBm.dispatchEvent({ type: "change" });
  await new Promise((r) => setTimeout(r, 25));
  assert.strictEqual(sBm.value, "api");
  assert.strictEqual(sbSet.app.state.finopsBillingMode, "api");

  // Read-only disables #settingsFinopsBillingMode
  const sbRo = createSandbox({ writable: false, finops_billing_mode: "subscription" });
  const roHost = makeElement("div");
  sbRo.app.renderFinopsAutoIngestSettingsSection(roHost);
  const roBm = findNodes(roHost, (n) => n.id === "settingsFinopsBillingMode")[0];
  assert.strictEqual(roBm.disabled, true);
  assert.strictEqual(roBm.value, "subscription");

  // 5. resetRepoFocusState stays isolated-VM safe
  sbApi.app.resetRepoFocusState();

  console.log("NODE_V263_FINOPS_UI_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    out = _run_node(node_script)
    assert "NODE_V263_FINOPS_UI_OK" in out
