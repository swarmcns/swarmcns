"""Tests for SwarmCNS v2.17.0 Dashboard UI, API routes, 14-locale i18n, RTL CSS & $0 Chat Assistant."""

from __future__ import annotations

import http.client
import io
import json
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
ASSETS_DIR = FRAMEWORK / "site_assets"
I18N_DIR = ASSETS_DIR / "i18n"

if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_control  # noqa: E402
import cns_finops  # noqa: E402
import cns_site  # noqa: E402
import cns_topology  # noqa: E402
import epic  # noqa: E402
import streams  # noqa: E402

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

NEW_PREFIXES = ("micro_swarm.", "topology.", "replica_pool.")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _init_repo(repo: Path, *, repo_id: str = "v217-ui-test") -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Tester")
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "cns_repo_config.yaml").write_text(
        f"repo_id: {repo_id}\n"
        "approval_authority: Owner\n"
        "worktree:\n  enabled: false\n"
        "validate:\n  worktree_check: false\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text(f"# {repo_id}\n", encoding="utf-8")
    epic.init_epic(repo / "specs" / "EPIC_001_TST", "EPIC_001_TST", "Test Epic", light=True)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    return repo


def _invoke_handler_in_memory(
    srv: Any,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    """Dispatch an HTTP request directly through the handler class with zero TCP sockets."""
    hdrs = dict(headers or {})
    hdrs.setdefault("Host", "127.0.0.1:8765")
    if body:
        hdrs.setdefault("Content-Length", str(len(body)))
        hdrs.setdefault("Content-Type", "application/json")
    raw_req = f"{method} {path} HTTP/1.1\r\n".encode("ascii")
    for k, v in hdrs.items():
        raw_req += f"{k}: {v}\r\n".encode("latin-1")
    raw_req += b"\r\n" + body

    rfile = io.BytesIO(raw_req)
    wfile = io.BytesIO()

    class _FakeSock:
        def makefile(self, mode: str, *_a: Any, **_kw: Any) -> io.BytesIO:
            return rfile if "r" in mode else wfile

        def sendall(self, data: bytes) -> None:
            wfile.write(data)

        def close(self) -> None:
            pass

    srv.RequestHandlerClass(_FakeSock(), ("127.0.0.1", 54321), srv)
    raw_resp = wfile.getvalue()
    head_bytes, resp_body = raw_resp.split(b"\r\n\r\n", 1)
    lines = head_bytes.decode("latin-1").split("\r\n")
    status_code = int(lines[0].split(" ", 2)[1])
    resp_headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            resp_headers[k.strip().lower()] = v.strip()
    return status_code, resp_headers, resp_body


def _make_server(repo: Path, *, writable: bool) -> Any:
    return cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=writable, epic_mod=epic)


# ---------------------------------------------------------------------------
# 1. HTTP API Routes (ETag/304, viewer isolation, PRIV-06, CSRF/writable, static)
# ---------------------------------------------------------------------------


def test_api_routes_tier0_get_etag_304_and_viewer_isolation(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "srv_get")
    srv = _make_server(repo, writable=False)
    try:
        for route in ("/api/micro-swarms", "/api/topology", "/api/models/replicas"):
            status, hdrs, body = _invoke_handler_in_memory(srv, "GET", route)
            assert status == 200, f"{route} returned {status}: {body!r}"
            etag = hdrs.get("etag", "")
            assert etag, f"Missing ETag on {route}"
            assert hdrs.get("cache-control") == "no-store"
            data = json.loads(body.decode("utf-8"))
            assert data["ok"] is True

            # Conditional GET returns 304 Not Modified
            st304, _, body304 = _invoke_handler_in_memory(
                srv, "GET", route, headers={"If-None-Match": etag}
            )
            assert st304 == 304, f"{route} expected 304, got {st304}"
            assert body304 == b""

            # Public-only viewer gets a distinct clearance-bound ETag
            st_pub, hdrs_pub, body_pub = _invoke_handler_in_memory(
                srv, "GET", f"{route}?exclude_private=1"
            )
            assert st_pub == 200
            pub_etag = hdrs_pub.get("etag", "")
            assert pub_etag and pub_etag != etag
            pub_data = json.loads(body_pub.decode("utf-8"))
            assert "local_private" not in pub_data.get("visible_scopes", [])
    finally:
        srv.server_close()


def test_api_priv06_redacts_private_topology_and_lan_replicas(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "srv_priv")
    # Write a valid topology with a local_private channel + denial row
    topo_path = repo / "cns" / "topology.yaml"
    topo_path.write_text(
        "schema_version: 1\n"
        "preset: custom\n"
        "roles:\n"
        "  worker:\n"
        "    direct: []\n"
        "    read: [public_room, secret_room]\n"
        "    post: [public_room]\n"
        "    max_sends: 5\n"
        "    max_chars: 500\n"
        "channels:\n"
        "  public_room:\n"
        "    max_scope: public\n"
        "  secret_room:\n"
        "    max_scope: local_private\n",
        encoding="utf-8",
    )
    cns_topology.record_denial_audit(
        repo,
        cns_topology.build_denial_audit_row(
            reason="channel_disallowed",
            decision="deny_channel",
            agent_id="agent-secret",
            role="worker",
            channel="secret_room",
            topology_epoch=1,
        ),
    )
    cns_topology.record_denial_audit(
        repo,
        cns_topology.build_denial_audit_row(
            reason="send_budget_exhausted",
            decision="deny_budget",
            agent_id="agent-pub",
            role="worker",
            channel="public_room",
            topology_epoch=1,
        ),
    )
    # Write a private LAN replica pin with a secret query string in base_url
    local_dir = repo / ".cns-local"
    local_dir.mkdir(exist_ok=True)
    models_file = local_dir / "models.json"
    models_file.write_text(
        json.dumps(
            {
                "allow_private_lan_replicas": True,
                "allowed_lan_cidrs": ["10.0.0.0/8"],
                "replicas": [
                    {
                        "replica_id": "lan-gpu-1",
                        "provider": "vllm",
                        "model": "qwen-7b",
                        "base_url": "http://admin:BASICPASS@10.0.0.5:8000/v1?api_key=TOPSECRET",
                        "allow_insecure_lan_http": True,
                        "max_slots": 4,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    models_file.chmod(0o600)

    cns_finops.record_replica_telemetry(
        repo,
        replica_id="lan-gpu-1",
        prompt_tokens=1000,
        cached_tokens=750,
        affinity_hit=True,
        failover=False,
        cost_usd=0.0,
    )

    srv = _make_server(repo, writable=False)
    try:
        # Public-only viewer must NOT see secret_room in channels, roles, or denials, NOR agent-secret
        st_t, _, body_t = _invoke_handler_in_memory(srv, "GET", "/api/topology?exclude_private=1")
        assert st_t == 200
        t_text = body_t.decode("utf-8")
        assert "secret_room" not in t_text
        assert "agent-secret" not in t_text
        t_data = json.loads(t_text)
        assert t_data["configured"] is True
        assert "public_room" in t_data["channels"]
        assert "secret_room" not in t_data["roles"]["worker"]["read"]
        assert "secret_room" not in t_data["roles"]["worker"]["post"]
        assert t_data["denial_count"] == 1

        # Public-only viewer gets empty non-oracle replica list & zeroed telemetry (P0 #1)
        st_r, _, body_r = _invoke_handler_in_memory(srv, "GET", "/api/models/replicas?exclude_private=1")
        assert st_r == 200
        r_text = body_r.decode("utf-8")
        assert "TOPSECRET" not in r_text
        assert "BASICPASS" not in r_text
        assert "10.0.0.5" not in r_text
        assert "10.0.0.0/8" not in r_text
        assert "lan-gpu-1" not in r_text
        r_data = json.loads(r_text)
        assert r_data["allow_private_lan_replicas"] is False
        assert r_data["replica_count"] == 0
        assert r_data["replicas"] == []
        assert r_data["telemetry"]["total_calls"] == 0
        assert r_data["telemetry"]["prefix_cache_hit_pct"] is None
        assert r_data["telemetry"]["affinity_stickiness_pct"] is None
        assert r_data["telemetry"]["estimated_prompt_tokens_saved"] == 0
        assert r_data["telemetry"]["by_replica"] == {}

        # Full local viewer sees scrubbed URL (ZERO query string secret AND ZERO Basic-Auth userinfo!)
        st_rf, _, body_rf = _invoke_handler_in_memory(srv, "GET", "/api/models/replicas")
        assert st_rf == 200
        rf_text = body_rf.decode("utf-8")
        assert "TOPSECRET" not in rf_text
        assert "BASICPASS" not in rf_text
        rf_data = json.loads(rf_text)
        assert rf_data["replica_count"] == 1
        assert rf_data["replicas"][0]["base_url"].startswith("http://10.0.0.5:8000/v1")
        assert rf_data["telemetry"]["prefix_cache_hit_pct"] == 75.0
        assert rf_data["telemetry"]["affinity_stickiness_pct"] == 100.0
        assert rf_data["telemetry"]["estimated_prompt_tokens_saved"] == 750
    finally:
        srv.server_close()


def test_api_dry_run_post_enforces_writable_csrf_and_bounds(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "srv_post")
    payload = json.dumps({"primitive": "triage", "item_count": 5}).encode("utf-8")

    # 1. Read-only server rejects POST
    ro_srv = _make_server(repo, writable=False)
    try:
        st_ro, _, _ = _invoke_handler_in_memory(ro_srv, "POST", "/api/micro-swarms/dry-run", body=payload)
        assert st_ro in (403, 405)
    finally:
        ro_srv.server_close()

    # 2. Writable server enforces CSRF, validates primitive/rate/MAX_POST_BYTES, and runs $0 dry-run
    rw_srv = _make_server(repo, writable=True)
    try:
        csrf_tok = next(iter(rw_srv.repo_contexts.values())).csrf_token if hasattr(rw_srv, "repo_contexts") else ""
        if not csrf_tok:
            st_html, _, html_bytes = _invoke_handler_in_memory(rw_srv, "GET", "/")
            assert st_html == 200
            m = re.search(r'"csrf_token"\s*:\s*"([^"]+)"', html_bytes.decode("utf-8"))
            assert m is not None
            csrf_tok = m.group(1)

        # Missing CSRF rejected
        st_nc, _, _ = _invoke_handler_in_memory(rw_srv, "POST", "/api/micro-swarms/dry-run", body=payload)
        assert st_nc == 403

        # Oversized body rejected (413)
        big_body = b'{"primitive":"triage","prompt_sample":"' + (b"x" * (cns_site.MAX_POST_BYTES + 128)) + b'"}'
        st_big, _, _ = _invoke_handler_in_memory(
            rw_srv,
            "POST",
            "/api/micro-swarms/dry-run",
            headers={"X-SwarmCNS-CSRF": csrf_tok},
            body=big_body,
        )
        assert st_big == 413

        # Invalid primitive rejected (400)
        st_badp, _, _ = _invoke_handler_in_memory(
            rw_srv,
            "POST",
            "/api/micro-swarms/dry-run",
            headers={"X-SwarmCNS-CSRF": csrf_tok},
            body=b'{"primitive":"shell_exec","item_count":1}',
        )
        assert st_badp == 400

        # Valid dry-run returns $0, 0 network calls
        st_ok, _, body_ok = _invoke_handler_in_memory(
            rw_srv,
            "POST",
            "/api/micro-swarms/dry-run",
            headers={"X-SwarmCNS-CSRF": csrf_tok},
            body=payload,
        )
        assert st_ok == 200
        res = json.loads(body_ok.decode("utf-8"))
        assert res["ok"] is True
        assert res["dry_run"] is True
        assert res["network_calls"] == 0
        assert res["estimate"]["item_count"] == 5
        assert res["estimate"]["estimated_cost_usd"] == 0.0

        # P1 #6: reject NaN/Infinity rates, item_count <= 0, bool item_count, invalid bool strings
        for bad_body in (
            b'{"primitive":"triage","item_count":0}',
            b'{"primitive":"triage","item_count":-2}',
            b'{"primitive":"triage","item_count":true}',
            b'{"primitive":"triage","item_count":2,"is_paid":"maybe"}',
            b'{"primitive":"triage","item_count":2,"is_paid":true,"cost_per_1k_input_usd":"nan"}',
            b'{"primitive":"triage","item_count":2,"is_paid":true,"cost_per_1k_input_usd":"inf"}',
            b'{"primitive":"triage","item_count":2,"is_paid":true,"cost_per_1k_output_usd":"-inf"}',
            b'{"primitive":"triage","item_count":2,"is_paid":true,"cost_per_1k_input_usd":true}',
        ):
            st_bad, _, body_bad = _invoke_handler_in_memory(
                rw_srv,
                "POST",
                "/api/micro-swarms/dry-run",
                headers={"X-SwarmCNS-CSRF": csrf_tok},
                body=bad_body,
            )
            assert st_bad == 400, f"Expected 400 for {bad_body!r}, got {st_bad}: {body_bad!r}"

        # String "false" parses strictly to False (never bool("false") -> True!)
        st_fp, _, body_fp = _invoke_handler_in_memory(
            rw_srv,
            "POST",
            "/api/micro-swarms/dry-run",
            headers={"X-SwarmCNS-CSRF": csrf_tok},
            body=b'{"primitive":"triage","item_count":3,"is_paid":"false","cost_per_1k_input_usd":1.5}',
        )
        assert st_fp == 200
        fp_res = json.loads(body_fp.decode("utf-8"))
        assert fp_res["estimate"]["estimated_cost_usd"] == 0.0
    finally:
        rw_srv.server_close()


def test_static_export_disables_all_four_new_api_routes(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "static_repo")
    out_dir = tmp_path / "static_out"
    res = cns_site.build_site(repo, out_dir, epic_mod=epic, exclude_private=True)
    html_text = Path(res["index_path"]).read_text(encoding="utf-8")
    for key in ("micro_swarms_api", "micro_swarms_dry_run_api", "topology_api", "models_replicas_api"):
        assert re.search(rf'"{key}"\s*:\s*null', html_text), f"Static export must disable {key}"


# ---------------------------------------------------------------------------
# 2. Pure-DOM Zero-HTML-Sink Audit, Zero New Tabs, RTL CSS & 14-Locale Parity
# ---------------------------------------------------------------------------


def test_zero_new_top_level_tabs_and_pure_dom_zero_html_sinks() -> None:
    html_text = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    tab_ids = re.findall(r'class="tab-btn"[^>]*id="(tab-[^"]+)"', html_text)
    assert tab_ids == [
        "tab-overview",
        "tab-mission",
        "tab-kanban",
        "tab-epics",
        "tab-graphs",
        "tab-audit",
        "tab-chronology",
    ]
    js_text = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    marker = "// --- v2.17.0: Micro-Swarms, Communication Topologies & Replica Cache Affinity"
    assert marker in js_text
    section = js_text.split(marker, 1)[1].split("if (typeof module !== \"undefined\"", 1)[0]
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in section, f"Forbidden DOM HTML sink {sink!r} in v2.17.0 JS block"
    assert not re.search(r"\bon(?:click|change|input|submit|load|error)\s*=", section), (
        "Inline event handler attribute found in v2.17.0 JS block"
    )


def test_rtl_logical_css_and_mobile_card_collapse() -> None:
    css_text = (ASSETS_DIR / "styles.css").read_text(encoding="utf-8")
    marker = "/* --- v2.17.0: Micro-Swarms, Communication Topologies & Replica Cache Affinity"
    assert marker in css_text
    section = css_text.split(marker, 1)[1]
    for physical in ("margin-left:", "margin-right:", "padding-left:", "padding-right:", "border-left:", "border-right:"):
        assert physical not in section, f"Non-logical physical CSS {physical!r} in v2.17.0 styles"
    assert "@media (max-width: 560px)" in section
    assert "attr(data-label)" in section
    assert ".ltr-iso" in css_text


def test_14_locale_v2170_keys_native_and_parity() -> None:
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    new_keys = sorted(k for k in en_cat if k.startswith(NEW_PREFIXES))
    assert len(new_keys) == 51, f"Expected 51 micro_swarm/topology/replica keys (50 v2.17.0 + 1 v2.19.1), got {len(new_keys)}"
    for code in EXPECTED_LOCALES:
        cat = json.loads((I18N_DIR / f"{code}.json").read_text(encoding="utf-8"))
        assert sorted(k for k in cat if k.startswith(NEW_PREFIXES)) == new_keys
        if code != "en":
            same = sum(1 for k in new_keys if cat[k] == en_cat[k])
            assert same <= 4, f"{code}.json left {same}/{len(new_keys)} new keys untranslated"


def test_node_pure_dom_tier0_hidden_and_populated_render() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed")
    script = r'''
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const localesMeta = JSON.parse(fs.readFileSync("framework/site_assets/i18n/locales.json", "utf8"));
const enCatalog = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));
function makeEl(tag) {
  const node = {
    tagName: String(tag).toUpperCase(),
    className: "",
    id: "",
    hidden: false,
    open: false,
    textContent: "",
    value: "",
    disabled: false,
    attrs: {},
    children: [],
    classList: {
      add(c) { node.className = (node.className ? node.className + " " : "") + c; },
      remove() {},
      toggle() {},
      contains(c) { return node.className.split(/\s+/).includes(c); },
    },
    get firstChild() { return node.children[0] || null; },
    appendChild(ch) { node.children.push(ch); return ch; },
    insertBefore(ch) { node.children.push(ch); return ch; },
    remove() {},
    removeChild(ch) { const i = node.children.indexOf(ch); if (i >= 0) node.children.splice(i, 1); },
    closest() { return null; },
    getBoundingClientRect() { return { left: 0, top: 0, right: 800, bottom: 600 }; },
    setAttribute(k, v) { node.attrs[k] = String(v); if (k === "id") node.id = String(v); },
    getAttribute(k) { return k in node.attrs ? node.attrs[k] : null; },
    addEventListener() {},
    showModal() { node.open = true; },
    close() { node.open = false; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
  return node;
}
const root = makeEl("html");
const body = makeEl("body");
const win = {
  location: { hash: "#overview", search: "", pathname: "/", href: "http://127.0.0.1:8765/" },
  history: { replaceState() {} },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  __EOS_SNAPSHOT__: { meta: { repo_id: "t0", counts: {} }, streams: [], epics: [], items: [], decisions: [], owner_inbox: [], dag: { nodes: [], edges: [] }, knowledge: { nodes: [], edges: [] }, audit: {} },
  __EOS_RUNTIME__: { live_api: null, writable: false, settings_api: false },
  __EOS_I18N_META__: localesMeta,
  __EOS_I18N_EN__: enCatalog,
  addEventListener() {},
};
const byId = new Map();
const doc = {
  body,
  documentElement: root,
  title: "",
  hidden: false,
  getElementById: (id) => {
    if (!byId.has(id)) byId.set(id, makeEl(id.includes("Dialog") || id === "cmdPalette" ? "dialog" : "div"));
    return byId.get(id);
  },
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  querySelector: () => makeEl("div"),
  querySelectorAll: () => [],
  addEventListener() {},
};
const sandbox = {
  window: win, document: doc, navigator: { languages: ["en-US"], language: "en-US" },
  localStorage: win.localStorage, history: win.history,
  HTMLDialogElement: function () {}, AbortController,
  ResizeObserver: class { observe() {} disconnect() {} },
  URL, Blob, URLSearchParams, Intl, Map, Set, Array, Object, Number, String, Boolean, Math, Date, RegExp, JSON, Promise, Error,
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval: () => {},
  requestAnimationFrame: () => 1, cancelAnimationFrame: () => {}, console,
  module: { exports: {} },
};
sandbox.HTMLDialogElement.prototype = { closedBy: "any" };
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), sandbox);
const app = sandbox.module.exports;

// Tier-0 empty defaults MUST stay hidden
const h1 = makeEl("section"), h2 = makeEl("section"), h3 = makeEl("section"), h4 = makeEl("section"), h5 = makeEl("section");
app.renderOverviewMicroSwarmStripDom(h1, { configured: false, total_runs: 0, recent_runs: [] });
app.renderBoardTopologyPanelDom(h2, { configured: false, denial_count: 0, denials: [] });
app.renderFinopsReplicaCachePanelDom(h3, { replica_count: 0, telemetry: { total_calls: 0 } });
app.renderFinopsMicroSwarmPanelDom(h4, { configured: false, total_runs: 0, recent_runs: [] });
app.renderAuditTopologySummaryDom(h5, { configured: false, denial_count: 0, denials: [] });
assert.strictEqual(h1.hidden, true);
assert.strictEqual(h2.hidden, true);
assert.strictEqual(h3.hidden, true);
assert.strictEqual(h4.hidden, true);
assert.strictEqual(h5.hidden, true);

// Populated states reveal hosts cleanly and strip URL queries + honor subscription mode
app.renderOverviewMicroSwarmStripDom(h1, {
  configured: true, locked: false, total_runs: 2, is_subscription_mode: true,
  recent_runs: [{ burst_id: "ms-1", primitive: "triage", scope_id: "public", network_calls: 10, total_cost_usd: 0.25 }],
  totals: { network_calls: 10, total_cost_usd: 0.25 },
});
assert.strictEqual(h1.hidden, false);

app.renderBoardTopologyPanelDom(h2, {
  configured: true, preset: "debate", epoch: 3, denial_count: 1,
  roles: { lead: { direct: ["reviewer"], read: ["main"], post: ["main"], max_sends: 5, max_chars: 1000, model: "local" } },
  denials: [{ reason: "send_budget_exhausted", role: "lead", channel: "main", ts: "2026-12-30T00:00:00Z" }],
});
assert.strictEqual(h2.hidden, false);

app.renderFinopsReplicaCachePanelDom(h3, {
  replica_count: 1,
  telemetry: { total_calls: 8, prefix_cache_hit_pct: 62.5, affinity_stickiness_pct: 87.5, estimated_prompt_tokens_saved: 4200, failover_count: 1 },
});
assert.strictEqual(h3.hidden, false);

app.renderFinopsMicroSwarmPanelDom(h4, {
  configured: true, total_runs: 1, is_subscription_mode: true,
  totals: { network_calls: 4, total_cost_usd: 0.08 },
});
assert.strictEqual(h4.hidden, false);

app.renderAuditTopologySummaryDom(h5, { configured: true, preset: "debate", denial_count: 1, denials: [] });
assert.strictEqual(h5.hidden, false);

const h6 = makeEl("div");
app.renderSettingsTopologyAndReplicasDom(h6, { configured: true, preset: "relay", epoch: 1 }, {
  replicas: [{ replica_id: "r1", base_url: "http://127.0.0.1:8000/v1?secret=xyz", health: "healthy", pin_source: "local_lan_pin" }],
});
const flat = JSON.stringify(h6);
assert(!flat.includes("secret=xyz"), "URL query string must be stripped in Settings UI");
assert(flat.includes("ltr-iso"), "URLs/IDs must carry .ltr-iso");

// P0 #1: _mswStripUrlQuery strips user:pass@ Basic-Auth credentials + query + fragment
assert.strictEqual(
  app._mswStripUrlQuery("https://admin:supersecret@gpu.internal:8000/v1?api_key=sk-123#frag"),
  "https://gpu.internal:8000/v1"
);

// P1 #4: newest-first runs ordering (no double-reversal)
const orderedRuns = [
  { burst_id: "b-8", primitive: "duel_par", scope_id: "public", network_calls: 8, item_count: 8, total_cost_usd: 0.08 },
  { burst_id: "b-7", primitive: "red_team", scope_id: "public", network_calls: 7, item_count: 7, total_cost_usd: 0.07 },
  { burst_id: "b-6", primitive: "screen", scope_id: "public", network_calls: 6, item_count: 6, total_cost_usd: 0.06 },
  { burst_id: "b-5", primitive: "ensemble", scope_id: "public", network_calls: 5, item_count: 5, total_cost_usd: 0.05 },
  { burst_id: "b-4", primitive: "rubric_judge", scope_id: "public", network_calls: 4, item_count: 4, total_cost_usd: 0.04 },
  { burst_id: "b-3", primitive: "triage", scope_id: "public", network_calls: 3, item_count: 3, total_cost_usd: 0.03 },
  { burst_id: "b-2", primitive: "triage", scope_id: "public", network_calls: 2, item_count: 2, total_cost_usd: 0.02 },
  { burst_id: "b-1", primitive: "triage", scope_id: "public", network_calls: 1, item_count: 1, total_cost_usd: 0.01 },
];
const hOrd = makeEl("section");
app.renderOverviewMicroSwarmStripDom(hOrd, { configured: true, locked: false, total_runs: 8, recent_runs: orderedRuns, totals: { network_calls: 36, total_cost_usd: 0.36 } });
const hOrdJson = JSON.stringify(hOrd);
assert(hOrdJson.includes("duel_par"), "Latest pill must show newest primitive duel_par");
assert(hOrdJson.indexOf("b-8") < hOrdJson.indexOf("b-3"), "Burst list must render newest-first");
assert(!hOrdJson.includes("b-2") && !hOrdJson.includes("b-1"), "Burst list top-6 must drop oldest entries");

// P1 #5a: max_sends: 0 / max_chars: 0 renders "0 / 0", never "∞ / ∞"
const hZero = makeEl("section");
app.renderBoardTopologyPanelDom(hZero, {
  configured: true, preset: "debate", epoch: 1, denial_count: 0,
  roles: { observer: { direct: [], read: ["public"], post: [], max_sends: 0, max_chars: 0, model: "zero" } },
  denials: [],
});
const hZeroJson = JSON.stringify(hZero);
assert(hZeroJson.includes("0 / 0"), "Read-only role with max_sends=0,max_chars=0 must render 0 / 0");
assert(!hZeroJson.includes("∞ / ∞"), "Read-only role must never render ∞ / ∞");

// P1 #9: FinOps Avg Cost / Vote uses totalUsd / totalItems, distinct from Avg Cost / Call (totalUsd / calls)
const hCost = makeEl("section");
app.renderFinopsMicroSwarmPanelDom(hCost, {
  configured: true, total_runs: 1, is_subscription_mode: false,
  recent_runs: [{ burst_id: "c1", primitive: "triage", item_count: 20, network_calls: 2, total_cost_usd: 0.40 }],
  totals: { network_calls: 2, total_items: 20, total_cost_usd: 0.40 },
});
const hCostJson = JSON.stringify(hCost);
assert(hCostJson.includes("$0.20"), "Avg Cost / Call must be $0.40 / 2 = $0.20");
assert(hCostJson.includes("$0.02"), "Avg Cost / Vote must be $0.40 / 20 = $0.02");

console.log("NODE_V2170_PURE_DOM_OK");
'''
    proc = subprocess.run([node_bin, "-"], input=script, cwd=str(ROOT), capture_output=True, text=True)
    assert proc.returncode == 0, f"Node failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "NODE_V2170_PURE_DOM_OK" in proc.stdout


# ---------------------------------------------------------------------------
# 3. $0 Chat Assistant Offline Answers & Knowledge Base Sync
# ---------------------------------------------------------------------------


def test_offline_chat_assistant_v2170_topics_and_knowledge_sync(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "chat_repo")
    snap = streams.collect_repo_snapshot(repo, epic_mod=epic)

    cases = [
        ("How do micro-swarms work?", ("cns_micro_swarm.py", "untrusted_micro_swarm", "duel_par", "51/51/2/7/14/20/93/96")),
        ("Explain communication topology presets and denied sends", ("cns_topology.py", "peer_to_peer_groups", "send_budget_exhausted", "51/51/2/7/14/20/93/96")),
        ("How does replica prefix-cache affinity work?", ("cns_replica_router.py", "cns models pool", "cns replica", ".cns-local/models.json")),
        ("What's new in this version?", ("51/51/2/7/14/20/93/96", "127", "28", "59", "Herdr v2")),
    ]
    for prompt, expected_tokens in cases:
        res = cns_control.handle_chat_message(repo, snap, prompt, writable=False)
        assert res["provider"] == "local"
        for tok in expected_tokens:
            assert tok in res["reply"], f"Reply for {prompt!r} missing {tok!r}: {res['reply']}"

    kb = (FRAMEWORK / "CNS_ASSISTANT_KNOWLEDGE.md").read_text(encoding="utf-8")
    for needle in (
        "framework/cns_micro_swarm.py",
        "framework/cns_topology.py",
        "framework/cns_replica_router.py",
        "51/51/2/7/14/20/93/96",
        "127` Lean 4 modules",
        "28` TLA+ models",
        "59` operational handbooks",
        "Herdr v2",
        "--agent owner --override-skeptic",
        "allowed_profiles",
    ):
        assert needle in kb, f"CNS_ASSISTANT_KNOWLEDGE.md missing {needle!r}"


def test_v2170_remediation_priv_and_docs_regressions(tmp_path: Path) -> None:
    # P0 #2 + P1 #3: enclave channel filtering & micro-swarm non-oracle + totals recomputation
    repo = _init_repo(tmp_path / "srv_enclave")
    topo_path = repo / "cns" / "topology.yaml"
    topo_path.write_text(
        "schema_version: 1\n"
        "preset: custom\n"
        "roles:\n"
        "  worker:\n"
        "    direct: []\n"
        "    read: [public_room, repo_room, local_room]\n"
        "    post: [public_room, repo_room]\n"
        "    max_sends: 0\n"
        "    max_chars: 0\n"
        "channels:\n"
        "  public_room:\n"
        "    max_scope: public\n"
        "  repo_room:\n"
        "    max_scope: repo_private\n"
        "  local_room:\n"
        "    max_scope: local_private\n",
        encoding="utf-8",
    )
    cns_topology.record_denial_audit(
        repo,
        cns_topology.build_denial_audit_row(
            reason="channel_disallowed",
            decision="deny_channel",
            agent_id="a1",
            role="worker",
            channel="repo_room",
            topology_epoch=1,
        ),
    )

    ms_dir = repo / ".cns-local" / "micro_swarms"
    ms_dir.mkdir(parents=True, exist_ok=True)
    runs_file = ms_dir / "runs.jsonl"

    # First check public_only with ABSENT runs.jsonl
    srv = _make_server(repo, writable=False)
    try:
        st_abs, _, b_abs = _invoke_handler_in_memory(srv, "GET", "/api/micro-swarms?exclude_private=1")
        assert st_abs == 200
        d_abs = json.loads(b_abs.decode("utf-8"))
        assert d_abs["locked"] is False
        assert d_abs["configured"] is False
        assert d_abs["total_runs"] == 0

        # Now populate runs.jsonl with one public run and one tenant:secret run
        runs_file.write_text(
            json.dumps({"burst_id": "r-pub", "primitive": "triage", "scope_id": "public", "item_count": 10, "network_calls": 2, "total_cost_usd": 0.20})
            + "\n"
            + json.dumps({"burst_id": "r-sec", "primitive": "red_team", "scope_id": "tenant:secret", "item_count": 50, "network_calls": 10, "total_cost_usd": 5.00})
            + "\n",
            encoding="utf-8",
        )
        # Public-only viewer must STILL see locked=False (no existence oracle!)
        st_pres, _, b_pres = _invoke_handler_in_memory(srv, "GET", "/api/micro-swarms?exclude_private=1")
        assert st_pres == 200
        d_pres = json.loads(b_pres.decode("utf-8"))
        assert d_pres["locked"] is False
        assert d_pres["configured"] is False
        assert d_pres["total_runs"] == 0
        assert d_pres["recent_runs"] == []

        # Viewer with local_private but WITHOUT tenant:secret sees only r-pub and recomputed totals
        st_lp, _, b_lp = _invoke_handler_in_memory(srv, "GET", "/api/micro-swarms?scopes=public,local_private")
        assert st_lp == 200
        d_lp = json.loads(b_lp.decode("utf-8"))
        assert [r["burst_id"] for r in d_lp["recent_runs"]] == ["r-pub"]
        assert d_lp["total_runs"] == 1
        assert d_lp["totals"]["network_calls"] == 2
        assert d_lp["totals"]["total_items"] == 10
        assert d_lp["totals"]["total_cost_usd"] == 0.2

        # Public-only viewer must NOT see repo_room or local_room anywhere (channels, roles, denials)
        st_tp_pub, _, b_tp_pub = _invoke_handler_in_memory(srv, "GET", "/api/topology?scopes=public")
        assert st_tp_pub == 200
        tp_pub_text = b_tp_pub.decode("utf-8")
        assert "repo_room" not in tp_pub_text
        assert "local_room" not in tp_pub_text
        tp_pub = json.loads(tp_pub_text)
        assert list(tp_pub["channels"].keys()) == ["public_room"]
        assert tp_pub["roles"]["worker"]["read"] == ["public_room"]
        assert tp_pub["roles"]["worker"]["post"] == ["public_room"]
        assert tp_pub["denial_count"] == 0

        # Viewer with local_private but WITHOUT repo_private must NOT see repo_room in /api/topology
        st_tp, _, b_tp = _invoke_handler_in_memory(srv, "GET", "/api/topology?scopes=public,local_private")
        assert st_tp == 200
        tp_text = b_tp.decode("utf-8")
        assert "repo_room" not in tp_text
        tp_data = json.loads(tp_text)
        assert "public_room" in tp_data["channels"]
        assert "local_room" in tp_data["channels"]
        assert "repo_room" not in tp_data["roles"]["worker"]["read"]
        assert "repo_room" not in tp_data["roles"]["worker"]["post"]
        assert tp_data["denial_count"] == 0

        # Full viewer (public + repo_private + local_private) sees all three channels and denial
        st_tp_all, _, b_tp_all = _invoke_handler_in_memory(srv, "GET", "/api/topology?scopes=public,repo_private,local_private")
        assert st_tp_all == 200
        tp_all = json.loads(b_tp_all.decode("utf-8"))
        assert set(tp_all["channels"].keys()) == {"public_room", "repo_room", "local_room"}
        assert tp_all["denial_count"] == 1
    finally:
        srv.server_close()

    # AGENTS.md < 3000 chars
    agents_md = (ROOT / "plugins" / "antigravity-swarmcns" / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert len(agents_md) < 3000, f"AGENTS.md must be < 3000 chars, got {len(agents_md)}"

    # VERIFICATION.md exact TLA+ invariants & Lean parity counts
    ver_md = (ROOT / "docs" / "VERIFICATION.md").read_text(encoding="utf-8")
    for tok in (
        "InvSemaphoreBounded",
        "InvNoSemaphoreLeakWhenIdle",
        "InvBudgetNeverOvershoots",
        "InvExactSlotAccounting",
        "InvExactReserveAccounting",
        "PropEventuallyDrained",
        "128/128",
        "127/128",
    ):
        assert tok in ver_md, f"docs/VERIFICATION.md missing {tok!r}"

    # CLI flag alignment & MCP handbook primitives list
    for doc_rel in ("docs/CLI_REFERENCE.md", "docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md"):
        doc_txt = (ROOT / doc_rel).read_text(encoding="utf-8")
        assert "--max-usd 0.50" not in doc_txt
        assert "--max-usd-per-burst 0.50" in doc_txt

    mcp_hb = (ROOT / "docs" / "handbooks" / "CHIEF_OF_STAFF_MCP_HANDBOOK.md").read_text(encoding="utf-8")
    assert "51/51/2/7/14/20/93/96" in mcp_hb
    assert "register_dashboard_lenses" not in mcp_hb
    for prim_tool in (
        "cns_claim",
        "cns_release",
        "cns_frontier_status",
        "cns_recall_related",
        "cns_check_pr_proof",
        "cns_request_human_permission",
        "cns_usage_record",
    ):
        assert prim_tool in mcp_hb

    # nl.json translations
    nl_cat = json.loads((I18N_DIR / "nl.json").read_text(encoding="utf-8"))
    assert nl_cat["micro_swarm.dry_run_items_label"] == "Onderdelen"
    assert nl_cat["micro_swarm.runs_badge"] == "{count} reeksen"
