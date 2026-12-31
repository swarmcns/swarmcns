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
                        "base_url": "http://10.0.0.5:8000/v1?api_key=TOPSECRET",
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
        # Public-only viewer must NOT see secret_room, agent-secret, private LAN URL/CIDR, or query secrets
        st_t, _, body_t = _invoke_handler_in_memory(srv, "GET", "/api/topology?exclude_private=1")
        assert st_t == 200
        t_data = json.loads(body_t.decode("utf-8"))
        assert t_data["configured"] is True
        assert "public_room" in t_data["channels"]
        assert "secret_room" not in t_data["channels"]
        assert "agent-secret" not in body_t.decode("utf-8")
        assert t_data["denial_count"] == 1

        st_r, _, body_r = _invoke_handler_in_memory(srv, "GET", "/api/models/replicas?exclude_private=1")
        assert st_r == 200
        r_text = body_r.decode("utf-8")
        assert "TOPSECRET" not in r_text
        assert "10.0.0.5" not in r_text
        assert "10.0.0.0/8" not in r_text
        r_data = json.loads(r_text)
        assert r_data["allow_private_lan_replicas"] is False
        assert r_data["telemetry"]["prefix_cache_hit_pct"] == 75.0
        assert r_data["telemetry"]["affinity_stickiness_pct"] == 100.0
        assert r_data["telemetry"]["estimated_prompt_tokens_saved"] == 750

        # Full local viewer sees scrubbed URL (still ZERO query string secret!)
        st_rf, _, body_rf = _invoke_handler_in_memory(srv, "GET", "/api/models/replicas")
        assert st_rf == 200
        assert "TOPSECRET" not in body_rf.decode("utf-8")
        rf_data = json.loads(body_rf.decode("utf-8"))
        assert rf_data["replica_count"] == 1
        assert rf_data["replicas"][0]["base_url"].startswith("http://10.0.0.5:8000/v1")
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
    assert len(new_keys) == 50, f"Expected 50 new keys, got {len(new_keys)}"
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
        ("How do micro-swarms work?", ("cns_micro_swarm.py", "untrusted_micro_swarm", "duel_par", "50/50/2/7/14/20/92/95")),
        ("Explain communication topology presets and denied sends", ("cns_topology.py", "peer_to_peer_groups", "send_budget_exhausted", "50/50/2/7/14/20/92/95")),
        ("How does replica prefix-cache affinity work?", ("cns_replica_router.py", "cns models pool", "cns replica", ".cns-local/models.json")),
        ("What's new in this version?", ("50/50/2/7/14/20/92/95", "119", "25", "58", "Herdr v2")),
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
        "50/50/2/7/14/20/92/95",
        "119` Lean 4 modules",
        "25` TLA+ models",
        "58` operational handbooks",
        "Herdr v2",
        "--agent owner --override-skeptic",
        "allowed_profiles",
    ):
        assert needle in kb, f"CNS_ASSISTANT_KNOWLEDGE.md missing {needle!r}"
