"""Sandbox-safe verification tests for EPIC_069_A2A/S3-05:
14-locale RTL Dashboard Settings -> General -> Repository Purpose 4-checkbox panel.

- Zero DOM HTML sinks (createElement / textContent only)
- CSRF POST via apiPostJson helper
- Live preview parity (modules, Mission Lens mode, blind review, ops posture)
- Optional default-deny action_policy.yaml checkbox only when ops checked and absent
- Read-only CLI fallback (`cns init --purpose <selected>`)
- All 14 locales translated, BiDi-safe, and placeholder-matched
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


def _extract_repo_purpose_js_block() -> str:
    text = APP_JS.read_text(encoding="utf-8")
    start = text.index("// --- Settings: Repository Purpose ---")
    end = text.index("// --- /Settings: Repository Purpose ---")
    return text[start:end]


def test_repo_purpose_zero_html_sinks_and_wiring() -> None:
    block = _extract_repo_purpose_js_block()
    assert not DOM_HTML_SINK_RE.search(block), "Repo Purpose UI must not use DOM HTML sinks"
    assert "apiPostJson(" in block, "Save Repo Purpose must reuse apiPostJson CSRF helper"
    assert "/repo-purpose" in block
    assert "cns/cns_repo_config.yaml" in block
    assert "cns/action_policy.yaml" in block
    assert "cns init --purpose " in block
    assert "function mountRepoPurposePanel(" in block

    full_js = APP_JS.read_text(encoding="utf-8")
    assert 'id="settingsRepoPurposeMount"' in full_js
    assert "mountRepoPurposePanel(repoPurposeHost)" in full_js

    css = STYLES_CSS.read_text(encoding="utf-8")
    assert ".repo-purpose-card" in css
    assert "border-inline-start" in css
    assert '[dir="rtl"] .repo-purpose-card' in css
    assert '[dir="rtl"] .repo-purpose-code' in css
    assert "unicode-bidi: isolate;" in css


def test_repo_purpose_14_locale_catalog_completeness() -> None:
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    keys = sorted(k for k in en_cat if k.startswith("repo_purpose."))
    assert len(keys) == 37

    js_block = _extract_repo_purpose_js_block()
    used_in_block = set(re.findall(r't\("(repo_purpose\.[^"]+)"', js_block))
    assert used_in_block == set(keys), f"Key mismatch: {used_in_block ^ set(keys)}"

    for code in EXPECTED_LOCALES:
        raw = (I18N_DIR / f"{code}.json").read_text(encoding="utf-8")
        assert not any(ord(ch) in BIDI_TROJAN_CODEPOINTS for ch in raw), f"BiDi trojan char in {code}.json"
        cat = json.loads(raw)
        for k in keys:
            assert k in cat and isinstance(cat[k], str) and cat[k].strip(), f"Missing {k} in {code}.json"
            assert sorted(PLACEHOLDER_RE.findall(cat[k])) == sorted(PLACEHOLDER_RE.findall(en_cat[k])), (
                f"Placeholder mismatch for {k} in {code}.json"
            )
            if code != "en":
                assert cat[k] != en_cat[k], f"{code}.json did not translate {k}"

    zh_cat = json.loads((I18N_DIR / "zh.json").read_text(encoding="utf-8"))
    zh_tw_cat = json.loads((I18N_DIR / "zh-TW.json").read_text(encoding="utf-8"))
    assert zh_cat["repo_purpose.heading"] != zh_tw_cat["repo_purpose.heading"]


def test_node_mock_dom_repo_purpose_flows() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed")

    block = _extract_repo_purpose_js_block()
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
host.id = "settingsRepoPurposeMount";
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

const RUNTIME = { writable: true, untrusted_forced_readonly: false, csrf_token: "csrf-rp" };
const state = {
  repoPurposeData: null,
  repoPurposeLoading: false,
  repoPurposeError: "",
  repoPurposeRepo: null,
  repoPurposeSelected: null,
  repoPurposeScaffoldPolicy: false,
  repoPurposeSaving: false,
  repoPurposeStatusMsg: "",
  repoPurposeStatusKind: "",
};

const getPrivacyApiPrefix = () => "/api";
const isLivePrivacyApiAvailable = () => true;
const getActiveRepoId = () => "repo-demo";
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

(async () => {
  // 1. Initial GET with X-Ray auto-detected coding purpose
  mockFetchImpl = async () => ({
    ok: true,
    status: 200,
    json: async () => ({
      ok: true,
      writable: true,
      can_edit: true,
      configured: false,
      purposes: ["coding"],
      detected_purposes: ["coding"],
      valid_purposes: ["coding", "lean", "research", "ops"],
      plan: {
        purposes: ["coding"],
        modules: ["github_bridge"],
        frontier: { mode: "delivery", auto_show_mission_tab: false },
        review: null,
        suggested_posture: null,
        scaffold_action_policy: false,
      },
      action_policy_exists: false,
    }),
  });

  await fetchRepoPurpose(true);
  assert.equal(fetchCalls[0].url, "/api/repo-purpose");
  assert.equal(host.findById("repoPurposeSourceBadge").textContent, en["repo_purpose.xray_badge"]);
  assert.equal(host.findById("repoPurposeChk_coding").checked, true);
  assert.equal(host.findById("repoPurposeChk_lean").checked, false);
  assert.equal(host.findById("repoPurposeFrontierMode").textContent, "delivery");
  assert.equal(host.findById("repoPurposeBlindReviewBadge").textContent, en["repo_purpose.preview_blind_review_off"]);
  assert.equal(host.findById("repoPurposeScaffoldWrap"), null);

  // Non-destructive note isolates config path in <code dir="ltr">
  const noteCodes = host.findById("repoPurposeNonDestructiveNote").findAll((n) => n.tagName === "CODE");
  assert.equal(noteCodes.length, 1);
  assert.equal(noteCodes[0].textContent, "cns/cns_repo_config.yaml");
  assert.equal(noteCodes[0].getAttribute("dir"), "ltr");

  // 2. Toggle lean + ops -> problem_solving, blind review ON, optional action_policy checkbox shown
  const leanChk = host.findById("repoPurposeChk_lean");
  leanChk.checked = true;
  await leanChk.trigger("change");
  assert.equal(host.findById("repoPurposeFrontierMode").textContent, "problem_solving");
  assert.equal(host.findById("repoPurposeBlindReviewBadge").textContent, en["repo_purpose.preview_blind_review_on"]);

  const opsChk = host.findById("repoPurposeChk_ops");
  opsChk.checked = true;
  await opsChk.trigger("change");
  const scafChk = host.findById("repoPurposeScaffoldPolicyChk");
  assert.ok(scafChk, "action_policy scaffold checkbox should appear when ops checked and policy missing");
  scafChk.checked = true;
  await scafChk.trigger("change");

  // 3. Save calls apiPostJson with purposes + scaffold_action_policy and updates state
  mockPostImpl = async (_url, payload) => ({
    res: { ok: true, status: 200 },
    data: {
      ok: true,
      purposes: payload.purposes,
      purpose_plan: { purposes: payload.purposes },
      action_policy_exists: true,
    },
  });
  await host.findById("repoPurposeSaveBtn").trigger("click");
  await new Promise((r) => setImmediate(r));
  assert.equal(postCalls.length, 1);
  assert.equal(postCalls[0].url, "/api/repo-purpose");
  assert.deepEqual(postCalls[0].payload, {
    purposes: ["coding", "lean", "ops"],
    scaffold_action_policy: true,
  });
  assert.equal(host.findById("repoPurposeSourceBadge").textContent, en["repo_purpose.configured_badge"]);
  assert.equal(host.findById("repoPurposeScaffoldWrap"), null);
  assert.equal(toasts[toasts.length - 1].kind, "ok");

  // 4. Unchecking all 4 disables Save and shows min-one warning
  for (const pid of ["coding", "lean", "ops"]) {
    const chk = host.findById(`repoPurposeChk_${pid}`);
    chk.checked = false;
    await chk.trigger("change");
  }
  assert.equal(host.findById("repoPurposeSaveBtn").disabled, true);
  assert.equal(host.findById("repoPurposeMinOneWarning").textContent, en["repo_purpose.min_one_warning"]);

  // 5. Read-only mode (can_edit: false) shows exact copyable CLI command
  state.repoPurposeData = {
    ok: true,
    writable: true,
    can_edit: false,
    configured: true,
    purposes: ["coding", "lean"],
    detected_purposes: ["coding"],
    valid_purposes: ["coding", "lean", "research", "ops"],
    action_policy_exists: true,
  };
  state.repoPurposeSelected = ["coding", "lean"];
  mountRepoPurposePanel(host);
  assert.equal(host.findById("repoPurposeSaveBtn"), null);
  assert.equal(host.findById("repoPurposeChk_coding").disabled, true);
  assert.equal(host.findById("repoPurposeCliCmd").textContent, "cns init --purpose coding,lean");
  assert.equal(host.findById("repoPurposeCliCmd").getAttribute("dir"), "ltr");
  assert.equal(host.findById("repoPurposeCopyCliBtn").dataset.copyText, "cns init --purpose coding,lean");

  // 6. RTL Arabic & Hebrew rendering preserves translated labels and LTR code isolation
  for (const [locName, cat] of [["ar", ar], ["he", he]]) {
    currentCatalog = cat;
    mountRepoPurposePanel(host);
    assert.equal(host.findById("repoPurposeCliCmd").getAttribute("dir"), "ltr", locName);
    const hdr = host.allText();
    assert.ok(hdr.includes(cat["repo_purpose.heading"]), `missing heading for ${locName}`);
    assert.ok(hdr.includes("cns/cns_repo_config.yaml"), `missing config path for ${locName}`);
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
