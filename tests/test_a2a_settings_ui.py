"""Sandbox-safe verification tests for EPIC_069_A2A/S3-01:
- 14-locale RTL Dashboard A2A Bridge & Model Composition Settings UI
  (zero DOM HTML sinks, CSRF POST via apiPostJson, read-only CLI fallback)
- Action Approvals subtitle RTL <bdi dir="ltr"> isolation
- Handbook #55 (A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md), handbooks index,
  COMPARISON_MATRIX.md refresh, and CNS_ASSISTANT_KNOWLEDGE.md sync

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
HANDBOOK_PATH = ROOT / "docs" / "handbooks" / "A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md"
HANDBOOKS_README = ROOT / "docs" / "handbooks" / "README.md"
COMPARISON_PATH = ROOT / "docs" / "COMPARISON_MATRIX.md"
KNOWLEDGE_PATH = ROOT / "framework" / "CNS_ASSISTANT_KNOWLEDGE.md"

EXPECTED_LOCALES = (
    "en", "es", "fr", "de", "pt", "ja", "zh", "zh-TW", "ar", "ko", "hi", "it", "nl", "he",
)
PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")
BIDI_TROJAN_CODEPOINTS = frozenset(range(0x202A, 0x202F)) | frozenset(range(0x2066, 0x206A))
DOM_HTML_SINK_RE = re.compile(
    r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write(?:ln)?|dangerouslySetInnerHTML)\b"
)


def _extract_a2a_composition_js_block() -> str:
    text = APP_JS.read_text(encoding="utf-8")
    start = text.index("// --- Settings: A2A Bridge & Model Composition ---")
    end = text.index("// --- /Settings: A2A Bridge & Model Composition ---")
    return text[start:end]


def test_a2a_composition_zero_html_sinks_and_wiring() -> None:
    block = _extract_a2a_composition_js_block()
    assert not DOM_HTML_SINK_RE.search(block), "A2A Composition UI must not use DOM HTML sinks"
    assert "apiPostJson(" in block, "Preset apply must reuse apiPostJson CSRF helper"
    assert "/a2a-composition" in block
    assert "/models/composition-preset" in block
    assert "cns a2a serve --profile readonly" in block
    assert "cns models preset apply " in block

    full_js = APP_JS.read_text(encoding="utf-8")
    assert 'id="settingsA2aCompositionMount"' in full_js
    assert 'makePrivacyEl("bdi", "action-approval-mono", aaPolicyToken)' in full_js
    assert 'aaBdi.setAttribute("dir", "ltr")' in full_js

    css = STYLES_CSS.read_text(encoding="utf-8")
    assert ".a2a-composition-card" in css
    assert "border-inline-start" in css
    assert '[dir="rtl"] .a2a-composition-card' in css
    assert '[dir="rtl"] .a2a-comp-code' in css
    assert "unicode-bidi: isolate;" in css


def test_a2a_composition_14_locale_catalog_completeness() -> None:
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    keys = sorted(k for k in en_cat if k.startswith("a2a_composition."))
    assert len(keys) >= 40

    for code in EXPECTED_LOCALES:
        raw = (I18N_DIR / f"{code}.json").read_text(encoding="utf-8")
        assert not any(ord(ch) in BIDI_TROJAN_CODEPOINTS for ch in raw), f"BiDi trojan char in {code}.json"
        cat = json.loads(raw)
        for k in keys:
            assert k in cat and isinstance(cat[k], str) and cat[k].strip(), f"Missing {k} in {code}.json"
            assert sorted(PLACEHOLDER_RE.findall(cat[k])) == sorted(PLACEHOLDER_RE.findall(en_cat[k])), (
                f"Placeholder mismatch for {k} in {code}.json"
            )
            if code != "en" and k in (
                "a2a_composition.heading",
                "a2a_composition.a2a_heading",
                "a2a_composition.comp_heading",
                "a2a_composition.apply_btn",
                "a2a_composition.refresh_btn",
            ):
                assert cat[k] != en_cat[k], f"{code}.json did not translate {k}"


def test_node_mock_dom_a2a_composition_flows() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed")

    block = _extract_a2a_composition_js_block()
    harness = r"""
const assert = require("node:assert/strict");
const en = require("./framework/site_assets/i18n/en.json");
const ar = require("./framework/site_assets/i18n/ar.json");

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
    this.style = {};
    this.hidden = false;
    this.disabled = false;
    this.id = "";
    this.type = "";
    this.value = "";
    this.selected = false;
    this.title = "";
  }
  get firstChild() { return this.children[0] || null; }
  appendChild(ch) { this.children.push(ch); return ch; }
  removeChild(ch) { this.children = this.children.filter((x) => x !== ch); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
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
host.id = "settingsA2aCompositionMount";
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

const toasts = [];
const fetchCalls = [];
const postCalls = [];
let mockFetchImpl = null;
let mockPostImpl = null;

const RUNTIME = { writable: true, untrusted_forced_readonly: false, csrf_token: "csrf-a2a" };
const state = {
  a2aCompositionData: null,
  a2aCompositionLoading: false,
  a2aCompositionError: "",
  a2aCompositionErrorCode: "",
  a2aCompositionRepo: null,
  a2aCompositionActingPreset: "",
  a2aCompositionSelectedPreset: "",
  a2aCompositionStatusMsg: "",
  a2aCompositionStatusKind: "",
};
const isLivePrivacyApiAvailable = () => true;
const getPrivacyApiPrefix = () => "/api";
const getActiveRepoId = () => "demo-repo";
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
""" + "\n" + block + r"""

(async () => {
  const samplePayload = {
    ok: true,
    writable: true,
    a2a: {
      available: true,
      agent_card: {
        protocolVersion: "0.2.5",
        supportedProfileCeiling: "readonly",
        skills: [
          { id: "triage_ready_cards", name: "Triage", description: "List ready cards" },
          { id: "read_frontier", name: "Frontier", description: "Read frontier" },
        ],
      },
      // Simulate dict-shaped list_a2a_tokens() return where outer token_count may equal dict key count
      token_count: 4,
      tokens: { ok: true, token_store_valid: true, tokens: [{ label: "auditor" }, { label: "worker" }] },
    },
    composition: {
      available: true,
      scope_id: "public",
      error: null,
      presets: {
        balanced_multi_lab: {},
        budget_guarded: {},
        high_assurance_cross_lab: {},
      },
      plan: {
        preset: "balanced_multi_lab",
        configured: false,
        egress_policy: "zdr_only",
        implement_lab: "anthropic",
        blind_verify_lab: "google",
        cross_lab_verified: true,
        steps: {
          triage_and_format: { provider: "gemini", model: "gemini-2.5-flash", lab: "google", cost_tier: "low" },
          plan_and_architect: { provider: "anthropic", model: "claude-sonnet-4-6", lab: "anthropic", cost_tier: "standard" },
          implement: { provider: "anthropic", model: "claude-sonnet-4-6", lab: "anthropic", cost_tier: "standard" },
          blind_verify: { provider: "gemini", model: "gemini-2.5-pro", lab: "google", cost_tier: "frontier" },
        },
      },
    },
  };

  // 1. Writable fetch renders card, skills, real token count (2, not dict key count 4), 4 steps, cross-lab badge
  mockFetchImpl = async () => ({ ok: true, status: 200, json: async () => samplePayload });
  await fetchA2aComposition(true);
  assert.equal(fetchCalls[0].url, "/api/a2a-composition");
  const txt = host.allText();
  assert.equal(txt.includes("0.2.5"), true);
  assert.equal(txt.includes("triage_ready_cards"), true);
  assert.equal(txt.includes("read_frontier"), true);
  assert.equal(txt.includes("cns a2a serve --profile readonly"), true);
  assert.equal(txt.includes("Local tokens: 2"), true);
  assert.equal(txt.includes("anthropic ≠ google"), true);
  assert.equal(txt.includes("zdr_only"), true);
  assert.equal(txt.includes("gemini-2.5-pro"), true);

  // 2. Apply preset calls POST /api/models/composition-preset via apiPostJson
  mockPostImpl = async () => ({ res: { ok: true, status: 200 }, data: { ok: true, preset: "high_assurance_cross_lab" } });
  await applyA2aCompositionPreset("high_assurance_cross_lab");
  assert.equal(postCalls[0].url, "/api/models/composition-preset");
  assert.equal(postCalls[0].payload.preset, "high_assurance_cross_lab");
  assert.equal(state.a2aCompositionSelectedPreset, "high_assurance_cross_lab");

  // 3. Read-only mode disables controls and shows CLI fallback + hides token count when null
  RUNTIME.writable = false;
  const roPayload = JSON.parse(JSON.stringify(samplePayload));
  roPayload.writable = false;
  roPayload.a2a.tokens = null;
  roPayload.a2a.token_count = null;
  mockFetchImpl = async () => ({ ok: true, status: 200, json: async () => roPayload });
  await fetchA2aComposition(true);
  const sel = host.findAll((el) => el.id === "a2aCompositionPresetSelect")[0];
  const btn = host.findAll((el) => el.id === "a2aCompositionApplyPresetBtn")[0];
  assert.equal(sel.disabled, true);
  assert.equal(btn.disabled, true);
  assert.equal(host.findAll((el) => el.id === "a2aTokenCountPill").length, 0);
  assert.equal(host.allText().includes("cns models preset apply high_assurance_cross_lab"), true);

  // 4. Arabic RTL renders Arabic heading and keeps dir="ltr" on code elements
  currentCatalog = ar;
  renderA2aCompositionSettingsSection(host);
  assert.equal(host.allText().includes(ar["a2a_composition.heading"]), true);
  const codes = host.findAll((el) => el.tagName === "CODE");
  assert.equal(codes.length >= 2, true);
  for (const c of codes) assert.equal(c.getAttribute("dir"), "ltr");

  // 5. HTTP 403 privacy_denied renders localized error
  mockFetchImpl = async () => ({ ok: false, status: 403, json: async () => ({ ok: false, error: "privacy_denied" }) });
  await fetchA2aComposition(true);
  assert.equal(host.allText().includes(ar["a2a_composition.privacy_denied"]), true);

  console.log("NODE_A2A_COMPOSITION_OK");
})();
"""
    proc = subprocess.run(
        [node_bin, "-"],
        input=harness,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "NODE_A2A_COMPOSITION_OK" in proc.stdout


def test_handbook_55_comparison_and_knowledge_sync() -> None:
    assert HANDBOOK_PATH.is_file()
    hb_text = HANDBOOK_PATH.read_text(encoding="utf-8")
    for required_section in (
        "## Table of Contents",
        "## 1. Executive Summary",
        "## 2. Real-World Use Cases",
        "## 3. Concrete High-Level Worked Example",
        "## 4. Step-by-Step Setup & Implementation Guide",
        "## 5. Full Technical Specification & Reference Details",
        "## Related Documentation",
    ):
        assert required_section in hb_text, f"Missing {required_section!r} in Handbook #55"

    for term in (
        "cns a2a serve",
        "cns a2a card",
        "cns a2a token",
        "cns models --compose",
        "cns models preset apply",
        "cns usage leaderboard --by-step-class",
        "cns recall --consolidate",
        "examples/integrations/agent-frameworks/",
        "langgraph",
        "crewai",
        "google_adk",
        "openai_agents",
        "agno",
        "mastra",
        "aws_strands",
        "microsoft_agent_framework",
        "swarms_and_dify",
    ):
        assert term in hb_text, f"Missing {term!r} in Handbook #55"

    # Zero internal epic/card IDs or legacy EOS brand tokens
    assert not re.search(r"\bEPIC_\d{3}_[A-Z0-9]{3}\b", hb_text)
    assert not re.search(r"\bEOS\b", hb_text)
    assert "AGPL-3.0" not in hb_text

    # Handbooks index bumped to >= 55
    readme_text = HANDBOOKS_README.read_text(encoding="utf-8")
    m_hb = re.search(r"All (\d+) Handbooks by Domain", readme_text)
    assert m_hb is not None and int(m_hb.group(1)) >= 55
    assert "A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md" in readme_text

    # Comparison matrix refreshed
    cmp_text = COMPARISON_PATH.read_text(encoding="utf-8")
    for term in (
        "Mission Lenses",
        "Blind Review",
        "Action Policy Gate",
        "Single-Use Approvals",
        "Zero-Secret Loopback Gateway",
        "A2A Protocol Bridge",
        "Multi-Lab Model Composition",
        "Observational Memory Consolidation",
        "9 zero-core-dep starter adapters",
        "All 62 Handbooks",
    ):
        assert term in cmp_text, f"Missing {term!r} in COMPARISON_MATRIX.md"

    # Assistant knowledge synced
    kb_text = KNOWLEDGE_PATH.read_text(encoding="utf-8")
    for term in (
        "61` step-by-step operational handbooks",
        "A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md",
        "cns a2a serve|card|token",
        "cns models --compose",
        "cns models preset list|apply",
        "cns usage leaderboard --by-step-class",
        "cns recall --consolidate",
        "/api/a2a-composition",
        "/api/models/composition-preset",
        "9 zero-core-dep adapters",
    ):
        assert term in kb_text, f"Missing {term!r} in CNS_ASSISTANT_KNOWLEDGE.md"
