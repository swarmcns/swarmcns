"""Sandbox-safe verification tests for EPIC_068_VER/S2-03:
- 14-locale RTL Dashboard Pending Action Approvals UI (zero HTML sinks, zero persistent token storage, CSRF POST)
- Handbook #54 (BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) & handbooks index
- CNS_ASSISTANT_KNOWLEDGE.md sync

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
INDEX_HTML = ASSETS_DIR / "index.html"
STYLES_CSS = ASSETS_DIR / "styles.css"
HANDBOOK_PATH = ROOT / "docs" / "handbooks" / "BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md"
HANDBOOKS_README = ROOT / "docs" / "handbooks" / "README.md"
KNOWLEDGE_PATH = ROOT / "framework" / "CNS_ASSISTANT_KNOWLEDGE.md"

EXPECTED_LOCALES = (
    "en", "es", "fr", "de", "pt", "ja", "zh", "zh-TW", "ar", "ko", "hi", "it", "nl", "he",
)
PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")
BIDI_TROJAN_CODEPOINTS = frozenset(range(0x202A, 0x202F)) | frozenset(range(0x2066, 0x206A))
DOM_HTML_SINK_RE = re.compile(r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write(?:ln)?|dangerouslySetInnerHTML)\b")
STORAGE_CALL_RE = re.compile(r"\b(?:localStorage|sessionStorage)\b")


def _extract_action_approvals_js_block() -> str:
    text = APP_JS.read_text(encoding="utf-8")
    start = text.index("// --- Pending Action Approvals Panel")
    end = text.index("// --- Tab 7: Unified Chronology Timeline")
    return text[start:end]


def test_action_approvals_panel_zero_html_sinks_and_no_token_storage() -> None:
    block = _extract_action_approvals_js_block()
    assert not DOM_HTML_SINK_RE.search(block), "Pending Action Approvals panel must not use DOM HTML sinks"
    # Comments may mention localStorage/sessionStorage in a "NEVER" warning; strip comments first.
    code_only = re.sub(r"//[^\n]*", "", block)
    code_only = re.sub(r"/\*.*?\*/", "", code_only, flags=re.S)
    assert not STORAGE_CALL_RE.search(code_only), (
        "One-time approval tokens must never touch localStorage or sessionStorage"
    )
    assert "apiPostJson(" in code_only, "Approve/Deny must reuse apiPostJson CSRF helper"
    assert "/approve" in code_only and "/deny" in code_only
    assert "cns approve-action " in code_only, "Read-only mode must display CLI approve command"


def test_index_html_and_styles_rtl_action_approvals() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="pendingApprovalsBtn"' in html
    assert 'id="pendingApprovalsBadge"' in html
    assert 'data-i18n="action_approvals.topbar_label"' in html
    assert 'data-i18n-title="action_approvals.topbar_title"' in html

    css = STYLES_CSS.read_text(encoding="utf-8")
    assert ".action-approvals-panel" in css
    assert ".action-approval-token-banner" in css
    assert "border-inline-start" in css
    assert '[dir="rtl"] .action-approval-card' in css
    assert '[dir="rtl"] .action-approval-mono' in css
    assert "unicode-bidi: isolate;" in css


def test_action_approvals_14_locale_catalog_completeness() -> None:
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    aa_keys = sorted(k for k in en_cat if k.startswith("action_approvals."))
    assert len(aa_keys) >= 45

    for code in EXPECTED_LOCALES:
        raw = (I18N_DIR / f"{code}.json").read_text(encoding="utf-8")
        assert not any(ord(ch) in BIDI_TROJAN_CODEPOINTS for ch in raw), f"BiDi trojan char in {code}.json"
        cat = json.loads(raw)
        for k in aa_keys:
            assert k in cat and isinstance(cat[k], str) and cat[k].strip(), f"Missing {k} in {code}.json"
            assert sorted(PLACEHOLDER_RE.findall(cat[k])) == sorted(PLACEHOLDER_RE.findall(en_cat[k])), (
                f"Placeholder mismatch for {k} in {code}.json"
            )
            if code != "en" and k not in ("action_approvals.meta_actor",):
                # Spot check that localized entries are actually translated on UI headings & buttons
                if k in (
                    "action_approvals.heading",
                    "action_approvals.approve_btn",
                    "action_approvals.deny_btn",
                    "action_approvals.copy_btn",
                    "action_approvals.token_heading",
                ):
                    assert cat[k] != en_cat[k], f"{code}.json did not translate {k}"


def test_node_mock_dom_action_approvals_flows() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed")

    block = _extract_action_approvals_js_block()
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
    this.placeholder = "";
    this.title = "";
  }
  get firstChild() { return this.children[0] || null; }
  appendChild(ch) { this.children.push(ch); return ch; }
  removeChild(ch) { this.children = this.children.filter((x) => x !== ch); }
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
host.id = "auditActionApprovalsHost";
const topBtn = new FakeEl("button");
topBtn.id = "pendingApprovalsBtn";
topBtn.hidden = true;
const badge = new FakeEl("span");
badge.id = "pendingApprovalsBadge";
const countAudit = new FakeEl("span");
countAudit.id = "count-audit";
byId.set(host.id, host);
byId.set(topBtn.id, topBtn);
byId.set(badge.id, badge);
byId.set(countAudit.id, countAudit);

const _HAS_DOCUMENT = true;
const document = {
  createElement: (tag) => new FakeEl(tag),
  getElementById: (id) => byId.get(id) || null,
};
const makePrivacyEl = (tag, cls, txt) => {
  const el = new FakeEl(tag);
  if (cls) el.className = cls;
  if (txt !== undefined && txt !== null) el.textContent = String(txt);
  return el;
};

let toasts = [];
let postCalls = [];
let fetchCalls = [];
let mockFetchImpl = null;
let mockPostImpl = null;

const RUNTIME = { writable: true, csrf_token: "csrf-test-123" };
const SNAP = { counts: { decisions: 2, stale_evidence: 0, awaiting_owner: 0, owner_inbox_pending: 0 } };
const state = {
  tab: "audit",
  governanceData: null,
  actionApprovalsData: null,
  actionApprovalsLoading: false,
  actionApprovalsError: "",
  actionApprovalsErrorCode: "",
  actionApprovalsRepo: null,
  actionApprovalsFilter: "all",
  actionApprovalsActingId: "",
  actionApprovalsNoteDrafts: {},
  actionApprovalOneTimeToken: null,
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
  const sampleReq = {
    request_id: "apr-001",
    status: "pending",
    is_expired: false,
    actor: "worker-1",
    profile: "engineer",
    tool: "openapi:tracker.update",
    effect_class: "write",
    target_resource: "https://api.example.com/items/1",
    scope_id: "repo_private",
    args_sha256: "abcdef0123456789deadbeefcafebabe",
    args_preview: { status: "closed" },
    rule_ids: ["ask-write-ops"],
    ttl_seconds: 300,
    request_expires_at: "2026-12-27T19:00:00Z",
  };

  // 1. Writable fetch + live pending badge + approve mints ephemeral one-time token
  mockFetchImpl = async () => ({
    ok: true,
    status: 200,
    json: async () => ({ ok: true, writable: true, policy_exists: true, count: 1, pending_count: 1, requests: [sampleReq] }),
  });
  await fetchActionApprovals(true);
  assert.equal(fetchCalls[0].url, "/api/action-approvals?all=1");
  assert.equal(topBtn.hidden, false);
  assert.equal(badge.textContent, "1");
  assert.equal(countAudit.textContent, "3"); // 2 decisions + 1 pending approval
  assert.equal(host.allText().includes("abcdef0123456789"), true);
  assert.equal(host.allText().includes("openapi:tracker.update"), true);

  // Trigger Approve click
  const approveBtns = host.findAll((el) => el.getAttribute("data-approve-action") === "apr-001");
  assert.equal(approveBtns.length, 1);
  mockPostImpl = async () => ({
    res: { ok: true, status: 200 },
    data: { ok: true, action: "approved", request_id: "apr-001", tool: sampleReq.tool, approval_token: "cnsapr_ONE_TIME_SECRET" },
  });
  mockFetchImpl = async () => ({
    ok: true,
    status: 200,
    json: async () => ({ ok: true, writable: true, policy_exists: true, count: 1, pending_count: 0, requests: [{ ...sampleReq, status: "approved" }] }),
  });
  await submitActionApprovalDecision("approve", "apr-001");
  assert.equal(postCalls[0].url, "/api/action-approvals/approve");
  assert.equal(postCalls[0].payload.request_id, "apr-001");
  assert.equal(host.allText().includes("cnsapr_ONE_TIME_SECRET"), true);
  assert.equal(topBtn.hidden, true);

  // Dismiss clears one-time token from memory and DOM
  const dismissBtn = host.findAll((el) => el.id === "actionApprovalDismissTokenBtn")[0];
  assert.ok(dismissBtn);
  dismissBtn.listeners.click[0]();
  assert.equal(state.actionApprovalOneTimeToken, null);
  assert.equal(host.allText().includes("cnsapr_ONE_TIME_SECRET"), false);

  // 2. Read-only mode hides Approve/Deny and displays CLI command
  RUNTIME.writable = false;
  mockFetchImpl = async () => ({
    ok: true,
    status: 200,
    json: async () => ({ ok: true, writable: false, policy_exists: true, count: 1, pending_count: 1, requests: [sampleReq] }),
  });
  await fetchActionApprovals(true);
  assert.equal(host.findAll((el) => el.getAttribute("data-approve-action") === "apr-001").length, 0);
  assert.equal(host.allText().includes("cns approve-action apr-001"), true);

  // 3. Arabic RTL locale renders Arabic headings and keeps LTR isolation on preview
  currentCatalog = ar;
  mountActionApprovalsPanel(host);
  assert.equal(host.allText().includes(ar["action_approvals.heading"]), true);
  const pres = host.findAll((el) => el.tagName === "PRE");
  assert.equal(pres[0].getAttribute("dir"), "ltr");

  // 4. HTTP 403 privacy_denied renders localized owner-clearance error
  mockFetchImpl = async () => ({ ok: false, status: 403, json: async () => ({ ok: false, error: "privacy_denied" }) });
  await fetchActionApprovals(true);
  assert.equal(host.allText().includes(ar["action_approvals.privacy_denied"]), true);

  console.log("NODE_ACTION_APPROVALS_OK");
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
    assert "NODE_ACTION_APPROVALS_OK" in proc.stdout


def test_handbook_54_and_knowledge_sync() -> None:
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
        assert required_section in hb_text, f"Missing {required_section!r} in Handbook #54"

    for required_term in (
        "cns review-packet",
        "--blind",
        "cns verify-roundtrip",
        "cns/action_policy.yaml",
        "cns approve-action",
        "cns openapi proxy",
        "cns lane-check",
        "~/.cns/volunteer_limits.yaml",
    ):
        assert required_term in hb_text, f"Missing {required_term!r} in Handbook #54"

    # Zero internal epic/card IDs or legacy EOS brand tokens
    assert not re.search(r"\bEPIC_\d{3}_[A-Z0-9]{3}\b", hb_text)
    assert not re.search(r"\bEOS\b", hb_text)
    assert "AGPL-3.0" not in hb_text

    # Verify Handbook #54 is indexed cleanly in docs/handbooks/README.md
    readme_text = HANDBOOKS_README.read_text(encoding="utf-8")
    hb_m = re.search(r"All (\d+) Handbooks by Domain", readme_text)
    assert hb_m is not None and int(hb_m.group(1)) >= 54
    assert "BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md" in readme_text

    # Verify Assistant Knowledge mentions all five capabilities and Handbook #54
    kb_text = KNOWLEDGE_PATH.read_text(encoding="utf-8")
    for term in (
        "BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md",
        "cns review-packet",
        "cns verify-roundtrip",
        "cns/action_policy.yaml",
        "cns approve-action",
        "cns openapi proxy",
        "cns lane-check",
        "volunteer_limits.yaml",
        "/api/action-approvals",
    ):
        assert term in kb_text, f"Missing {term!r} in CNS_ASSISTANT_KNOWLEDGE.md"
