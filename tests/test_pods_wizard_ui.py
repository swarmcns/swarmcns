"""Sandbox-safe verification tests for EPIC_069_A2A/S3-06-01:
14-locale RTL Dashboard Settings -> General -> Scaling & Hyperscale Pods panel.

- Zero DOM HTML sinks (createElement / textContent only)
- CSRF POST via apiPostJson helper to /api/pods/bootstrap
- Live Tier 0 / Tier 1 / Tier 2 plan preview and epic-to-pod partition cards
- Pod doctor health badges (healthy and unhealthy with warnings)
- Read-only and offline/static mode CLI fallbacks with copyable <code dir="ltr">
- All 14 locales translated, sorted, BiDi-safe, and placeholder-matched
- RTL logical CSS + <bdi dir="ltr"> / <code dir="ltr"> isolation

Strictly avoids binding loopback TCP sockets so it runs safely inside sandboxes.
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
APP_JS = ASSETS_DIR / "app.js"
STYLES_CSS = ASSETS_DIR / "styles.css"

EXPECTED_LOCALES = (
    "en", "es", "fr", "de", "pt", "ja", "zh", "zh-TW", "ar", "ko", "hi", "it", "nl", "he",
)
PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")
BIDI_TROJAN_CODEPOINTS = frozenset(range(0x202A, 0x202F)) | frozenset(range(0x2066, 0x206A))
DOM_HTML_SINK_RE = re.compile(
    r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write(?:ln)?|dangerouslySetInnerHTML)\b"
)


def _extract_pods_wizard_js_block() -> str:
    text = APP_JS.read_text(encoding="utf-8")
    start = text.index("// --- Settings: Hyperscale Pods ---")
    end = text.index("// --- /Settings: Hyperscale Pods ---")
    return text[start:end]


def test_pods_wizard_zero_html_sinks_and_wiring() -> None:
    block = _extract_pods_wizard_js_block()
    assert not DOM_HTML_SINK_RE.search(block), "Hyperscale Pods UI must not use DOM HTML sinks"
    assert "apiPostJson(" in block, "Bootstrap Pods must reuse apiPostJson CSRF helper"
    assert 'getPodsApiEndpoint("bootstrap")' in block
    assert 'getPodsApiEndpoint("plan")' in block
    assert 'getPodsApiEndpoint("doctor")' in block
    assert "function fetchPodsPlan(" in block
    assert "function fetchPodsDoctor(" in block
    assert "function renderPodsWizardPanel(" in block
    assert "function mountPodsWizardPanel(" in block
    assert "cns pod plan --agents " in block
    assert "cns pod bootstrap --agents " in block
    assert "cns pod doctor" in block
    assert "cns pod drain " in block

    full_js = APP_JS.read_text(encoding="utf-8")
    rp_idx = full_js.index('id="settingsRepoPurposeMount"')
    pw_idx = full_js.index('id="settingsPodsWizardMount"')
    assert pw_idx > rp_idx, "#settingsPodsWizardMount must be mounted below #settingsRepoPurposeMount"
    assert (pw_idx - rp_idx) < 120, "#settingsPodsWizardMount must sit right below #settingsRepoPurposeMount"
    assert "mountPodsWizardPanel(podsWizardHost)" in full_js

    css = STYLES_CSS.read_text(encoding="utf-8")
    for selector in (
        ".pods-wizard-card",
        ".pods-tier-badge",
        ".pods-partition-grid",
        ".pods-code-block",
        '[dir="rtl"] .pods-wizard-card',
        '[dir="rtl"] .pods-code-block',
        "border-inline-start",
        "unicode-bidi: isolate;",
    ):
        assert selector in css, f"Missing CSS selector/property: {selector}"


def test_pods_wizard_14_locale_catalog_completeness() -> None:
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    keys = sorted(k for k in en_cat if k.startswith("pods_wizard."))
    assert len(keys) == 47

    js_block = _extract_pods_wizard_js_block()
    used_in_block = set(re.findall(r't\("(pods_wizard\.[^"]+)"', js_block))
    assert used_in_block == set(keys), f"Key mismatch: {used_in_block ^ set(keys)}"

    for code in EXPECTED_LOCALES:
        raw = (I18N_DIR / f"{code}.json").read_text(encoding="utf-8")
        assert not any(ord(ch) in BIDI_TROJAN_CODEPOINTS for ch in raw), f"BiDi trojan char in {code}.json"
        cat = json.loads(raw)
        cat_keys = list(cat.keys())
        assert cat_keys == sorted(cat_keys), f"{code}.json keys must remain sorted"
        for k in keys:
            assert k in cat and isinstance(cat[k], str) and cat[k].strip(), f"Missing {k} in {code}.json"
            assert sorted(PLACEHOLDER_RE.findall(cat[k])) == sorted(PLACEHOLDER_RE.findall(en_cat[k])), (
                f"Placeholder mismatch for {k} in {code}.json"
            )
            if code != "en":
                assert cat[k] != en_cat[k], f"{code}.json did not translate {k}"

    zh_cat = json.loads((I18N_DIR / "zh.json").read_text(encoding="utf-8"))
    zh_tw_cat = json.loads((I18N_DIR / "zh-TW.json").read_text(encoding="utf-8"))
    assert zh_cat["pods_wizard.heading"] != zh_tw_cat["pods_wizard.heading"]


def test_node_mock_dom_pods_wizard_flows() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed")

    block = _extract_pods_wizard_js_block()
    harness = r"""
const assert = require("node:assert/strict");
const en = require("./framework/site_assets/i18n/en.json");
const ar = require("./framework/site_assets/i18n/ar.json");
const he = require("./framework/site_assets/i18n/he.json");

let currentCatalog = en;
const t = (key, vars) => {
  let s = currentCatalog[key] || en[key] || key;
  if (vars) {
    for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, String(v));
  }
  return s;
};

class FakeEl {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.textContent = "";
    this.children = [];
    this.attrs = {};
    this.listeners = {};
    this.dataset = {};
    this.style = {};
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.id = "";
    this.type = "";
    this.value = "";
    this.placeholder = "";
    this.min = "";
    this.max = "";
  }
  get firstChild() { return this.children[0] || null; }
  appendChild(ch) { this.children.push(ch); return ch; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  async trigger(ev) {
    const fns = this.listeners[ev] || [];
    for (const fn of fns) await fn({ target: this, currentTarget: this });
  }
  findById(id) {
    if (this.id === id) return this;
    for (const c of this.children) {
      const hit = c.findById(id);
      if (hit) return hit;
    }
    return null;
  }
  findAll(pred, out = []) {
    if (pred(this)) out.push(this);
    for (const c of this.children) c.findAll(pred, out);
    return out;
  }
  allText() {
    return this.textContent + this.children.map((c) => c.allText()).join(" ");
  }
}

const byId = new Map();
const host = new FakeEl("div");
host.id = "settingsPodsWizardMount";
byId.set(host.id, host);

const _HAS_DOCUMENT = true;
const document = {
  createElement: (tag) => new FakeEl(tag),
  getElementById: (id) => byId.get(id) || null,
};
const clearDomNode = (el) => { el.children = []; el.textContent = ""; };
const makePrivacyEl = (tag, cls, txt) => {
  const el = new FakeEl(tag);
  if (cls) el.className = cls;
  if (txt !== undefined && txt !== null) el.textContent = String(txt);
  return el;
};

let liveApiFlag = true;
const toasts = [];
const fetchCalls = [];
const postCalls = [];
let mockFetchImpl = null;
let mockPostImpl = null;

const RUNTIME = { writable: true, untrusted_forced_readonly: false, csrf_token: "csrf-pods" };
const state = {
  podsPlanData: null,
  podsPlanLoading: false,
  podsPlanError: "",
  podsPlanRepo: null,
  podsPlanAgents: 25,
  podsPlanPodsOverride: "",
  podsPlanRelocateEpics: true,
  podsPlanSeq: 0,
  podsDoctorData: null,
  podsDoctorLoading: false,
  podsDoctorError: "",
  podsDoctorRepo: null,
  podsBootstrapping: false,
  podsStatusMsg: "",
  podsStatusKind: "",
};

const getPrivacyApiPrefix = () => "/api";
const isLivePrivacyApiAvailable = () => liveApiFlag;
const getActiveRepoId = () => "repo-pods";
const checkResponseBootAndCsrf = () => {};
const showToast = (msg, kind) => { toasts.push({ msg, kind }); };
const fetch = async (url, opts) => {
  fetchCalls.push({ url, opts });
  return mockFetchImpl(url, opts);
};
const apiPostJson = async (url, payload, opts) => {
  postCalls.push({ url, payload, opts });
  return mockPostImpl(url, payload, opts);
};

__BLOCK__

const flush = () => new Promise((r) => setImmediate(r));

(async () => {
  // 1. Live API: Tier 0 -> Tier 1 -> Tier 2 plans + partition cards + healthy/unhealthy doctor
  mockFetchImpl = async (url) => {
    if (url.startsWith("/api/pods/doctor")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          healthy: false,
          mode: "multi_pod",
          summary: "1 pod healthy, 1 pod warning",
          pods: [
            { pod_id: "pod-1", state: "healthy", healthy: true, ref_format: "reftable", epic_count: 2, warnings: [] },
            { pod_id: "pod-2", state: "degraded", healthy: false, ref_format: "files", epic_count: 1, warnings: ["Upgrade Git >= 2.45 for reftable"] },
          ],
        }),
      };
    }
    const u = new URL("http://example.invalid" + url);
    const agents = Number(u.searchParams.get("agents") || "25");
    if (agents <= 20) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          writable: true,
          can_edit: true,
          current_mode: "single_repo",
          configured_pods: [],
          plan: {
            target_agents: agents,
            recommended_tier: 0,
            recommended_mode: "single_repo",
            recommended_pods: 1,
            max_agents_per_pod: 20,
            escalation_depth: 1,
            tiers: [],
            assignments: [],
            cli_commands: {
              plan: `cns pod plan --agents ${agents}`,
              bootstrap: `cns pod bootstrap --agents ${agents} --apply`,
              doctor: "cns pod doctor",
              drain: "cns pod drain pod-1 --to-pod default --apply",
              undo: "cns pod drain pod-1 --to-pod default --apply",
            },
            summary: "Single repository fits this team size.",
          },
        }),
      };
    }
    if (agents <= 1000) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          writable: true,
          can_edit: true,
          current_mode: "single_repo",
          configured_pods: [],
          plan: {
            target_agents: agents,
            recommended_tier: 1,
            recommended_mode: "single_repo_sharded",
            recommended_pods: 1,
            max_agents_per_pod: 1000,
            escalation_depth: 2,
            tiers: [],
            assignments: [{ pod_id: "default", epics: ["EPIC_001_APP"], card_count: 14, scope_hint: "src/" }],
            cli_commands: {
              plan: `cns pod plan --agents ${agents}`,
              bootstrap: `cns pod bootstrap --agents ${agents} --apply`,
              doctor: "cns pod doctor",
              drain: "cns pod drain default --to-pod default --apply",
              undo: "cns pod drain default --to-pod default --apply",
            },
            summary: "Sharded single repo recommended.",
          },
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        writable: true,
        can_edit: true,
        current_mode: "single_repo",
        configured_pods: [],
        plan: {
          target_agents: agents,
          recommended_tier: 2,
          recommended_mode: "multi_pod",
          recommended_pods: 5,
          max_agents_per_pod: 500,
          escalation_depth: 4,
          tiers: [],
          assignments: [
            { pod_id: "pod-1", epics: ["EPIC_001_API", "EPIC_002_AUTH"], card_count: 42, scope_hint: "src/api/" },
            { pod_id: "pod-2", epics: ["EPIC_003_UI"], card_count: 18, scope_hint: "web/" },
          ],
          cli_commands: {
            plan: `cns pod plan --agents ${agents}`,
            bootstrap: `cns pod bootstrap --agents ${agents} --apply`,
            doctor: "cns pod doctor",
            drain: "cns pod drain pod-1 --to-pod default --apply",
            undo: "cns pod drain pod-1 --to-pod default --apply",
          },
          summary: "5 pods isolate mirror contention.",
        },
      }),
    };
  };

  // Mount initial live view (25 agents -> Tier 1)
  mountPodsWizardPanel(host);
  await flush();
  await flush();
  assert.equal(host.findById("podsWizardTierBadge").textContent, en["pods_wizard.tier_1_badge"]);
  assert.equal(host.findById("podsWizardModeVal").textContent, "single_repo_sharded");
  assert.equal(host.findById("podsWizardDoctorBadge").textContent, en["pods_wizard.doctor_unhealthy_badge"]);
  assert.ok(host.findById("podsDoctorRow_pod-2").allText().includes("Upgrade Git >= 2.45 for reftable"));

  // Switch preset to Tier 0 (10 agents)
  await host.findById("podsWizardPreset_10").trigger("click");
  await flush();
  assert.equal(host.findById("podsWizardTierBadge").textContent, en["pods_wizard.tier_0_badge"]);
  assert.equal(host.findById("podsWizardModeVal").textContent, "single_repo");
  assert.ok(host.findById("podsWizardPartitionEmpty"), "Tier 0 empty partition notice missing");

  // Switch preset to Tier 2 (2500 agents) -> partition cards shown
  await host.findById("podsWizardPreset_2500").trigger("click");
  await flush();
  assert.equal(host.findById("podsWizardTierBadge").textContent, en["pods_wizard.tier_2_badge"]);
  assert.equal(host.findById("podsWizardModeVal").textContent, "multi_pod");
  assert.equal(host.findById("podsWizardPodsVal").textContent, "5");
  assert.equal(host.findById("podsWizardDepthVal").textContent, "4");
  const card1 = host.findById("podsPartitionCard_pod-1");
  assert.ok(card1, "pod-1 partition card missing");
  assert.ok(card1.allText().includes("EPIC_001_API"));
  assert.ok(card1.allText().includes("src/api/"));
  const pod1Bdis = card1.findAll((el) => el.tagName === "BDI");
  assert.ok(pod1Bdis.every((el) => el.getAttribute("dir") === "ltr"));

  // 2. Writable CSRF POST /api/pods/bootstrap
  mockPostImpl = async (_url, payload) => {
    assert.deepEqual(payload, {
      target_agents: 2500,
      pods: 5,
      relocate_epics: true,
      apply: true,
    });
    return {
      res: { ok: true, status: 200 },
      data: {
        ok: true,
        applied: true,
        pods_created: ["pod-1", "pod-2", "pod-3", "pod-4", "pod-5"],
        relocated_epics: ["EPIC_001_API", "EPIC_002_AUTH", "EPIC_003_UI"],
        doctor: {
          ok: true,
          healthy: true,
          mode: "multi_pod",
          pods: [{ pod_id: "pod-1", state: "healthy", healthy: true, ref_format: "reftable", epic_count: 2, warnings: [] }],
          summary: "All pods healthy.",
        },
      },
    };
  };

  await host.findById("podsWizardBootstrapBtn").trigger("click");
  await flush();
  await flush();
  assert.equal(postCalls.length, 1);
  assert.equal(postCalls[0].url, "/api/pods/bootstrap");
  assert.equal(host.findById("podsWizardDoctorBadge").textContent, en["pods_wizard.doctor_healthy_badge"]);
  assert.equal(toasts[toasts.length - 1].kind, "ok");

  // 3. Read-only mode (can_edit: false) hides Bootstrap button and shows CLI fallback
  state.podsPlanData = Object.assign({}, state.podsPlanData, { can_edit: false });
  renderPodsWizardPanel(host);
  assert.equal(host.findById("podsWizardBootstrapBtn"), null);
  assert.equal(host.findById("podsWizardCliHeading").textContent, en["pods_wizard.readonly_cli_hint"]);
  assert.equal(host.findById("podsCliCmdPlan").getAttribute("dir"), "ltr");
  assert.equal(host.findById("podsCliCmdBootstrap").textContent, "cns pod bootstrap --agents 2500 --apply");
  assert.equal(host.findById("podsCopyBtnDrain").dataset.copyText, "cns pod drain pod-1 --to-pod default --apply");

  // 4. Offline/static mode computes client-side Tier 0 / 1 / 2 preview and CLI fallback
  liveApiFlag = false;
  state.podsPlanAgents = 12;
  state.podsPlanPodsOverride = "";
  renderPodsWizardPanel(host);
  assert.equal(host.findById("podsWizardOfflineBadge").textContent, en["pods_wizard.offline_badge"]);
  assert.equal(host.findById("podsWizardTierBadge").textContent, en["pods_wizard.tier_0_badge"]);
  assert.equal(host.findById("podsWizardBootstrapBtn"), null);
  assert.equal(host.findById("podsWizardDoctorSection"), null);
  assert.equal(host.findById("podsCliCmdPlan").textContent, "cns pod plan --agents 12");

  state.podsPlanAgents = 250;
  renderPodsWizardPanel(host);
  assert.equal(host.findById("podsWizardTierBadge").textContent, en["pods_wizard.tier_1_badge"]);
  assert.equal(host.findById("podsCliCmdBootstrap").textContent, "cns pod bootstrap --agents 250 --apply");

  state.podsPlanAgents = 3200;
  renderPodsWizardPanel(host);
  assert.equal(host.findById("podsWizardTierBadge").textContent, en["pods_wizard.tier_2_badge"]);
  assert.equal(host.findById("podsWizardPodsVal").textContent, "7");
  assert.equal(host.findById("podsCliCmdDoctor").textContent, "cns pod doctor");
  assert.equal(host.findById("podsCliCmdDrain").textContent, "cns pod drain pod-1 --to-pod default --apply");

  // 5. RTL Arabic & Hebrew rendering preserves translated labels and LTR code isolation
  for (const [locName, cat] of [["ar", ar], ["he", he]]) {
    currentCatalog = cat;
    renderPodsWizardPanel(host);
    assert.equal(host.findById("podsCliCmdPlan").getAttribute("dir"), "ltr", locName);
    assert.equal(host.findById("podsCliCmdBootstrap").getAttribute("dir"), "ltr", locName);
    const txt = host.allText();
    assert.ok(txt.includes(cat["pods_wizard.heading"]), `missing heading for ${locName}`);
    assert.ok(txt.includes(cat["pods_wizard.tier_2_badge"]), `missing tier 2 badge for ${locName}`);
  }

  console.log("OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
""".replace("__BLOCK__", block)

    proc = subprocess.run(
        [node_bin, "-"],
        input=harness,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "OK" in proc.stdout
