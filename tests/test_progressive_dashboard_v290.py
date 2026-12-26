# Copyright (c) 2026 SwarmCNS Contributors
# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for EPIC_064_WTR S1-07: Progressive Overview-first Dashboard App Shell,
immutable content-hashed static assets, viewer-isolated /api/overview.json tier,
startup daemon pre-warm, and Node-verified progressive hydration & skeletons.
"""

from __future__ import annotations

import gzip
import hashlib
import http.client
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "framework") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "framework"))

import cns_site  # noqa: E402
import epic  # noqa: E402


def _make_progressive_repo(tmp_path: Path) -> tuple[Path, Path]:
    """Create a synthetic repo containing public + private epics, done + active cards, and decisions."""
    repo = tmp_path / "prog_repo"
    pub_ep = repo / "epics" / "EPIC_001_PUB"
    priv_ep = repo / "epics" / "EPIC_002_PRIV"

    for ep_dir, ep_id, ep_title, visibility, ep_status in (
        (pub_ep, "EPIC_001_PUB", "Public Active Epic", "public", "active"),
        (priv_ep, "EPIC_002_PRIV", "Private Secret Epic", "local_private", "active"),
    ):
        (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
        (ep_dir / "_cns" / "EPIC.md").write_text(
            f"---\nid: {ep_id}\ntitle: \"{ep_title}\"\nstatus: {ep_status}\nvisibility: {visibility}\n---\n\n# {ep_title}\n",
            encoding="utf-8",
        )

    # Public active card with heavy fields that Overview should omit
    (pub_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        "title: \"Active Public Card\"\n"
        "status: in_progress\n"
        "visibility: public\n"
        "agent: worker-a\n"
        "depends_on: []\n"
        "---\n\n"
        "# Active Public Card\n\n"
        + ("Detailed body text for excerpt trimming. " * 25)
        + "\n",
        encoding="utf-8",
    )
    # Public completed card that Overview should omit from items[]
    (pub_ep / "_cns" / "work" / "S1-02.md").write_text(
        "---\n"
        "id: S1-02\n"
        "title: \"Completed Public Card\"\n"
        "status: done\n"
        "visibility: public\n"
        "---\n\n"
        "# Completed Public Card\n\nDone history.\n",
        encoding="utf-8",
    )
    # Private active card with secret token for viewer isolation testing
    (priv_ep / "_cns" / "work" / "S2-01.md").write_text(
        "---\n"
        "id: S2-01\n"
        "title: \"PRIVATE_OVERVIEW_SECRET_CARD\"\n"
        "status: todo\n"
        "visibility: local_private\n"
        "---\n\n"
        "# PRIVATE_OVERVIEW_SECRET_CARD\n\nSecret body.\n",
        encoding="utf-8",
    )
    # Decision with bulky markdown text
    (pub_ep / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## D-20261220-01 — Public Architecture Decision\n"
        "- **Date:** 2026-12-20\n"
        "- **Status:** active\n"
        "- **Standing:** true\n"
        "- **Decision:** "
        + ("Full rationale markdown paragraph. " * 30)
        + "\n",
        encoding="utf-8",
    )
    # Completed historical epic
    done_ep = repo / "epics" / "EPIC_003_DONE"
    (done_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (done_ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_003_DONE\ntitle: \"Historical Done Epic\"\nstatus: complete\nvisibility: public\n---\n\n# Done\n",
        encoding="utf-8",
    )
    (done_ep / "_cns" / "work" / "D1-01.md").write_text(
        "---\nid: D1-01\ntitle: \"Historical Done Card\"\nstatus: done\nvisibility: public\n---\n\n# Historical\n",
        encoding="utf-8",
    )

    cfg_dir = repo / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = cfg_dir / "cns_repo_config.yaml"
    cfg_path.write_text(
        "repo_id: prog-test\n"
        "repo_name: \"Progressive Test Repo\"\n"
        "streams:\n"
        "  - id: epics\n"
        "    title: Epics\n"
        "    kind: epics_dir\n"
        "    category: epics\n"
        "    path: epics\n"
        "    visibility: public\n",
        encoding="utf-8",
    )
    return repo, cfg_path


def _http_get(
    port: int,
    path: str,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, body
    finally:
        conn.close()


def _invoke_handler_direct(
    server: Any,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Invoke the HTTP handler directly in-memory (works even when sandbox blocks localhost sockets)."""
    req_lines = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{server.server_address[1]}"]
    for k, v in (headers or {}).items():
        req_lines.append(f"{k}: {v}")
    raw_req = ("\r\n".join(req_lines) + "\r\n\r\n").encode("iso-8859-1")

    class _FakeSock:
        def __init__(self, data: bytes) -> None:
            self._r = io.BytesIO(data)
            self._w = io.BytesIO()

        def makefile(self, mode: str, *_args: Any, **_kwargs: Any) -> io.BytesIO:
            return self._r if "r" in mode else self._w

        def sendall(self, data: bytes) -> None:
            self._w.write(data)

        def close(self) -> None:
            return None

    sock = _FakeSock(raw_req)
    server.RequestHandlerClass(sock, ("127.0.0.1", 50000), server)
    raw_resp = sock._w.getvalue()
    head_bytes, _, body = raw_resp.partition(b"\r\n\r\n")
    head_lines = head_bytes.decode("iso-8859-1").split("\r\n")
    status = int(head_lines[0].split(" ", 2)[1])
    hdrs: dict[str, str] = {}
    for line in head_lines[1:]:
        if ":" in line:
            hk, hv = line.split(":", 1)
            hdrs[hk.strip().lower()] = hv.strip()
    return status, hdrs, body


def test_app_shell_ttfb_and_does_not_block_on_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, cfg_path = _make_progressive_repo(tmp_path)

    def _boom_snapshot(*_a: Any, **_kw: Any) -> dict[str, Any]:
        raise AssertionError("GET / App Shell must NOT invoke site_snapshot()")

    monkeypatch.setattr(cns_site, "site_snapshot", _boom_snapshot)
    srv = cns_site.create_live_server(
        repo, host="127.0.0.1", port=0, config_path=cfg_path, epic_mod=epic, prewarm=False
    )
    try:
        t0 = time.perf_counter()
        status, hdrs, body = _invoke_handler_direct(srv, "GET", "/")
        dt_cold_ms = (time.perf_counter() - t0) * 1000.0
        assert status == 200
        assert dt_cold_ms < 1500.0, f"Cold App Shell TTFB too slow: {dt_cold_ms:.1f}ms"
        t1 = time.perf_counter()
        st_warm, _, _ = _invoke_handler_direct(srv, "GET", "/")
        dt_warm_ms = (time.perf_counter() - t1) * 1000.0
        assert st_warm == 200
        assert dt_warm_ms < 100.0, f"Warm App Shell TTFB too slow: {dt_warm_ms:.1f}ms"
        assert "text/html" in hdrs.get("content-type", "")
        assert "authorization" in hdrs.get("vary", "").lower()
        assert "x-cns-scopes" in hdrs.get("vary", "").lower()
        assert hdrs.get("x-content-type-options") == "nosniff"
        assert hdrs.get("x-frame-options") == "DENY"

        html_text = body.decode("utf-8")
        assert re.search(r'<link rel="stylesheet" href="/assets/styles\.css\?v=[0-9a-f]{12}">', html_text)
        assert re.search(r'<script src="/assets/app\.js\?v=[0-9a-f]{12}" defer></script>', html_text)
        assert "window.__CNS_APP_SHELL__ = true;" in html_text
        assert 'window.__EOS_LIVE_API__ = "/api/snapshot.json"' in html_text
        assert "window.__EOS_I18N_META__ =" in html_text
        assert "window.__EOS_I18N_EN__ =" in html_text

        rt_m = re.search(r"window\.__EOS_RUNTIME__\s*=\s*(\{.*?\});", html_text)
        assert rt_m is not None
        rt = json.loads(rt_m.group(1))
        assert rt["app_shell"] is True
        assert rt["overview_api"] == "/api/overview.json"
        assert isinstance(rt["i18n_asset_urls"], dict)
        assert re.match(r"^/assets/i18n/es\.json\?v=[0-9a-f]{12}$", rt["i18n_asset_urls"]["es"])

        # Warm App Shell 304 check
        etag = hdrs.get("etag", "")
        assert etag.startswith('W/"html-shell-')
        st_304, _, body_304 = _invoke_handler_direct(srv, "GET", "/", headers={"If-None-Match": etag})
        assert st_304 == 304
        assert body_304 == b""
    finally:
        srv.server_close()


def test_static_assets_immutable_cache_etag_gzip_and_traversal_refusal(tmp_path: Path) -> None:
    repo, cfg_path = _make_progressive_repo(tmp_path)
    srv = cns_site.create_live_server(
        repo, host="127.0.0.1", port=0, config_path=cfg_path, epic_mod=epic, prewarm=False
    )
    try:
        app_entry = cns_site._load_static_asset_entry("app.js")
        css_entry = cns_site._load_static_asset_entry("styles.css")
        assert app_entry is not None and css_entry is not None
        app_sha = app_entry["sha12"]
        css_sha = css_entry["sha12"]

        # Content-hashed immutable caching + ETag/304 + gzip
        for asset_path, sha, expected_ct in (
            (f"/assets/app.js?v={app_sha}", app_sha, "javascript"),
            (f"/assets/styles.css?v={css_sha}", css_sha, "text/css"),
        ):
            st, hdrs, body = _invoke_handler_direct(
                srv, "GET", asset_path, headers={"Accept-Encoding": "gzip"}
            )
            assert st == 200
            assert expected_ct in hdrs.get("content-type", "")
            assert hdrs.get("cache-control") == "public, max-age=31536000, immutable"
            assert hdrs.get("content-encoding") == "gzip"
            assert len(gzip.decompress(body)) > 100_000
            etag = hdrs.get("etag", "")
            assert etag
            st_304, hdrs_304, body_304 = _invoke_handler_direct(
                srv, "GET", asset_path, headers={"If-None-Match": etag}
            )
            assert st_304 == 304
            assert hdrs_304.get("cache-control") == "public, max-age=31536000, immutable"
            assert body_304 == b""

        # Missing or mismatched ?v= must NOT set immutable
        st_unver, hdrs_unver, _ = _invoke_handler_direct(srv, "GET", "/assets/styles.css")
        assert st_unver == 200
        assert hdrs_unver.get("cache-control") == "no-cache"
        st_stale, hdrs_stale, _ = _invoke_handler_direct(srv, "GET", "/assets/styles.css?v=000000000000")
        assert st_stale == 200
        assert hdrs_stale.get("cache-control") == "no-cache"

        # Allowlisted i18n assets (incl. zh-TW and RTL ar/he)
        for code in ("en", "es", "zh-TW", "ar", "he"):
            entry = cns_site._load_static_asset_entry(f"i18n/{code}.json")
            assert entry is not None
            st_i, hdrs_i, body_i = _invoke_handler_direct(srv, "GET", f"/assets/i18n/{code}.json?v={entry['sha12']}")
            assert st_i == 200
            assert hdrs_i.get("cache-control") == "public, max-age=31536000, immutable"
            parsed = json.loads(body_i.decode("utf-8"))
            assert isinstance(parsed, dict) and len(parsed) > 100

        # Path traversal & non-allowlisted filenames MUST return 404
        for bad_path in (
            "/assets/../cns_site.py",
            "/assets/..%2fcns_site.py",
            "/assets/%2e%2e/cns_site.py",
            "/assets/i18n/../index.html",
            "/assets/i18n/..%2findex.html",
            "/assets/i18n/locales.json",
            "/assets/i18n/xx.json",
            "/assets/i18n/EN.json",
            "/assets/index.html",
            "/assets/cns-widget.js",
            "/assets/unknown.js",
            "/assets/app.js%00.png",
            "/assets/..\\styles.css",
        ):
            st_bad, _, _ = _invoke_handler_direct(srv, "GET", bad_path)
            assert st_bad == 404, f"Expected 404 for {bad_path!r}, got {st_bad}"
    finally:
        srv.server_close()


def test_overview_endpoint_projection_viewer_isolation_and_etag_304(tmp_path: Path) -> None:
    repo, cfg_path = _make_progressive_repo(tmp_path)
    srv = cns_site.create_live_server(
        repo, host="127.0.0.1", port=0, config_path=cfg_path, epic_mod=epic, prewarm=False
    )
    try:
        # Local full viewer
        st_loc, h_loc, b_loc = _invoke_handler_direct(srv, "GET", "/api/overview.json")
        assert st_loc == 200
        ov_loc = json.loads(b_loc.decode("utf-8"))
        assert ov_loc["progressive_tier"] == "overview"
        assert "kanban" in ov_loc["progressive_incomplete_tabs"]
        assert ov_loc["knowledge"] == {"nodes": [], "edges": []}
        assert ov_loc["dag"] == {"nodes": [], "edges": []}
        assert "progress_map" not in ov_loc

        # Active items kept without heavy fields; completed items omitted
        item_ids = {it["id"] for it in ov_loc["items"]}
        assert "S1-01" in item_ids
        assert "S1-02" not in item_ids
        assert "D1-01" not in item_ids
        s101 = next(it for it in ov_loc["items"] if it["id"] == "S1-01")
        for omitted in ("excerpt", "comments", "evidence", "specs", "path", "rel_path", "telemetry", "depends_on"):
            assert omitted not in s101

        # Epics omit heavy docs; decisions omit full markdown/summary
        for ep in ov_loc["epics"]:
            for omitted in ("specs", "master_doc", "scope", "path", "rel_path"):
                assert omitted not in ep
        assert len(ov_loc["decisions"]) >= 1
        for dec in ov_loc["decisions"]:
            for omitted in ("markdown", "summary", "path", "rel_path", "cited_by"):
                assert omitted not in dec

        # Historical completed epic stripped from proof_readiness
        pr = ov_loc.get("proof_readiness") or {}
        if isinstance(pr.get("epics"), dict):
            assert "EPIC_003_DONE" not in pr["epics"]

        etag_loc = h_loc["etag"]
        assert etag_loc.startswith('"ov-')

        # Same-viewer If-None-Match -> 304
        st_304, _, b_304 = _invoke_handler_direct(
            srv, "GET", "/api/overview.json", headers={"If-None-Match": etag_loc}
        )
        assert st_304 == 304 and b_304 == b""

        # /api/snapshot.json?tier=overview matches the overview contract
        st_tier, h_tier, b_tier = _invoke_handler_direct(srv, "GET", "/api/snapshot.json?tier=overview")
        assert st_tier == 200
        assert h_tier["etag"] == etag_loc
        assert json.loads(b_tier.decode("utf-8"))["progressive_tier"] == "overview"

        # Public viewer MUST NOT see private card or reuse local ETag
        st_pub, h_pub, b_pub = _invoke_handler_direct(
            srv,
            "GET",
            "/api/overview.json",
            headers={"X-CNS-Scopes": "public", "If-None-Match": etag_loc},
        )
        assert st_pub == 200
        assert b"PRIVATE_OVERVIEW_SECRET_CARD" not in b_pub
        assert h_pub["etag"] != etag_loc

        # Query-param if_none_match works for matching viewer
        st_q, _, b_q = _invoke_handler_direct(
            srv,
            "GET",
            f"/api/overview.json?if_none_match={h_pub['etag']}",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_q == 200
        assert json.loads(b_q.decode("utf-8"))["unchanged"] is True
    finally:
        srv.server_close()


def test_real_repo_overview_under_400kb_raw() -> None:
    snap = cns_site.site_snapshot(REPO_ROOT, lite=True)
    ov = cns_site.build_overview_snapshot(snap)
    raw = json.dumps(ov, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz = gzip.compress(raw, compresslevel=5)
    assert ov["progressive_tier"] == "overview"
    assert len(raw) < 400 * 1024, f"Overview raw payload exceeded 400KB: {len(raw) / 1024:.1f}KB"
    assert len(gz) < 60 * 1024, f"Overview gzip payload exceeded 60KB: {len(gz) / 1024:.1f}KB"


def test_startup_prewarm_daemon_thread_warms_caches(tmp_path: Path) -> None:
    repo, cfg_path = _make_progressive_repo(tmp_path)
    # Default create_live_server() keeps prewarm=False to avoid background thread leaks in unit tests
    srv_default = cns_site.create_live_server(
        repo, host="127.0.0.1", port=0, config_path=cfg_path, epic_mod=epic
    )
    try:
        assert srv_default.cns_prewarm_started is False
        assert srv_default.cns_prewarm_thread is None
    finally:
        srv_default.server_close()
        assert srv_default._cns_prewarm_stop.is_set()

    srv = cns_site.create_live_server(
        repo, host="127.0.0.1", port=0, config_path=cfg_path, epic_mod=epic, prewarm=True
    )
    try:
        assert srv.cns_prewarm_started is True
        pw = srv.cns_prewarm_thread
        assert isinstance(pw, threading.Thread)
        assert pw.daemon is True
        pw.join(timeout=10.0)
        assert not pw.is_alive()

        primary_ctx = next(iter(srv.cns_repo_registry.values()))
        assert len(primary_ctx.cache) >= 1
        assert len(primary_ctx._overview_cache) >= 1
    finally:
        srv.server_close()


def test_static_build_and_export_public_remain_self_contained(tmp_path: Path) -> None:
    repo, cfg_path = _make_progressive_repo(tmp_path)
    out_dir = tmp_path / "static_out"
    res = cns_site.build_site(repo, out_dir, config_path=cfg_path, exclude_private=True, is_static_export=True, epic_mod=epic)
    html_text = Path(res["index_path"]).read_text(encoding="utf-8")

    # 100% self-contained single-file HTML: ZERO /assets/* refs, ZERO App Shell bootstrap flag, private omitted
    assert "/assets/" not in html_text
    assert "window.__CNS_APP_SHELL__ = true;" not in html_text
    assert "PRIVATE_OVERVIEW_SECRET_CARD" not in html_text
    assert "window.__EOS_I18N_BUNDLES__ =" in html_text
    assert "<style>" in html_text and '<link rel="stylesheet"' not in html_text
    assert '<script src="/assets/' not in html_text
    assert not re.search(r'<script\s+src="[^"]+"', html_text.split("window.__EOS_I18N_BUNDLES__")[0])


def test_node_progressive_hydration_and_skeleton_state_machine() -> None:
    app_js = REPO_ROOT / "framework" / "site_assets" / "app.js"
    node_script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync(process.argv[1], "utf8");
const fetchLog = [];
let failFull = false;
let resolveFull = null;

function makeEl(id) {
  return {
    id,
    innerHTML: "",
    textContent: "",
    hidden: false,
    open: false,
    dataset: {},
    className: "",
    style: {},
    value: "",
    checked: false,
    listeners: {},
    classList: {
      _s: new Set(),
      add(c) { this._s.add(c); },
      remove(c) { this._s.delete(c); },
      toggle(c, f) { if (f === undefined) { if (this._s.has(c)) this._s.delete(c); else this._s.add(c); } else if (f) this._s.add(c); else this._s.delete(c); },
      contains(c) { return this._s.has(c); },
    },
    setAttribute() {},
    getAttribute() { return null; },
    addEventListener(ev, fn) { this.listeners[ev] = fn; },
    removeEventListener() {},
    querySelector(sel) {
      if (sel === "[data-progressive-retry]" && this.innerHTML.includes("data-progressive-retry")) {
        return makeEl("retry-btn");
      }
      return null;
    },
    querySelectorAll() { return []; },
    appendChild() {},
    replaceChild() {},
    remove() {},
    focus() {},
    scrollIntoView() {},
  };
}

const elements = new Map();
const getEl = (id) => {
  if (!elements.has(id)) elements.set(id, makeEl(id));
  return elements.get(id);
};

const overviewPayload = {
  progressive_tier: "overview",
  meta: { repo_id: "r1", repo_name: "Repo 1", snapshot_hash: "ov1", counts: { epics: 1, items: 2, cards: 2, ready_now: 1, done: 1 } },
  streams: [{ id: "epics", title: "Epics", color: "#3b82f6", category: "epics", item_count: 2 }],
  epics: [{ id: "EPIC_001", title: "Epic 1", health: "active", status_summary: { total: 2, done: 1, in_progress: 1, ready: 1 } }],
  items: [{ uid: "EPIC_001/S1-01", id: "S1-01", epic_id: "EPIC_001", item_kind: "card", title: "Active Card", status: "in_progress", effective_status: "ready" }],
  decisions: [],
  owner_inbox: [],
  dag: { nodes: [], edges: [] },
  knowledge: { nodes: [], edges: [] },
  audit: { stale_evidence: [], awaiting_owner: [], overdue_ledger: [], parse_errors: [] },
  board: { active_count: 0, presence: [], messages: [], reservations: [] },
};
const fullPayload = {
  ...overviewPayload,
  progressive_tier: "full",
  meta: { ...overviewPayload.meta, snapshot_hash: "full1" },
  items: [
    ...overviewPayload.items,
    { uid: "EPIC_001/S1-02", id: "S1-02", epic_id: "EPIC_001", item_kind: "card", title: "Done Card", status: "done", effective_status: "done" },
  ],
  dag: { nodes: [{ id: "EPIC_001/S1-01", label: "S1-01" }], edges: [] },
  knowledge: { nodes: [{ id: "k1", label: "K1" }], edges: [] },
};

const win = {
  __CNS_APP_SHELL__: true,
  __EOS_SNAPSHOT__: { progressive_tier: "shell", meta: { repo_id: "r1", repo_name: "Repo 1", counts: {} }, streams: [], epics: [], items: [], decisions: [], owner_inbox: [], dag: { nodes: [], edges: [] }, knowledge: { nodes: [], edges: [] }, audit: {} },
  __EOS_LIVE_API__: "/api/snapshot.json",
  __EOS_RUNTIME__: {
    app_shell: true,
    live_api: "/api/snapshot.json",
    overview_api: "/api/overview.json",
    i18n_api: "/api/i18n",
    i18n_asset_urls: { es: "/assets/i18n/es.json?v=abc123def456" },
  },
  __EOS_I18N_META__: [{ code: "en", nativeName: "English", direction: "ltr", bcp47: "en-US" }, { code: "es", nativeName: "Español", direction: "ltr", bcp47: "es" }],
  __EOS_I18N_EN__: {},
  location: { search: "", hash: "" },
  scrollX: 0,
  scrollY: 120,
  scrollTo(x, y) { this.scrollX = x; this.scrollY = y; },
  addEventListener() {},
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  history: { replaceState() {} },
};

const modObj = { exports: {} };
const sandbox = {
  module: modObj,
  window: win,
  document: {
    documentElement: { lang: "en-US", dir: "ltr", setAttribute() {}, getAttribute() { return null; } },
    body: makeEl("body"),
    hidden: false,
    activeElement: null,
    getElementById: getEl,
    querySelector: (s) => (s.includes("color-scheme") ? { content: "light dark" } : null),
    querySelectorAll: () => [],
    createElement: (tag) => makeEl(tag),
    createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt || "") }),
    addEventListener() {},
  },
  localStorage: { getItem: () => null, setItem() {} },
  navigator: { language: "en-US", languages: ["en-US"] },
  HTMLDialogElement: { prototype: {} },
  history: win.history,
  Intl,
  URLSearchParams,
  console,
  setTimeout: (fn) => { fn(); return 0; },
  clearTimeout() {},
  setInterval: () => 0,
  clearInterval() {},
  fetch: async (url, opts) => {
    fetchLog.push({ url, opts: opts || {} });
    if (url.includes("/assets/i18n/es.json?v=")) {
      return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ "tabs.overview": "Resumen" }) };
    }
    if (url === "/api/overview.json") {
      return { ok: true, status: 200, headers: { get: () => '"ov-1"' }, json: async () => overviewPayload };
    }
    if (url === "/api/snapshot.json") {
      if (failFull) {
        return { ok: false, status: 503, headers: { get: () => null }, json: async () => ({}) };
      }
      if (resolveFull) {
        await new Promise((r) => { resolveFull = r; });
      }
      return { ok: true, status: 200, headers: { get: () => '"full-1"' }, json: async () => fullPayload };
    }
    return { ok: false, status: 404, headers: { get: () => null }, json: async () => ({}) };
  },
};

vm.runInNewContext(src, sandbox, { filename: "app.js" });
const api = modObj.exports;
assert.ok(api && typeof api.hydrateOverviewSnapshot === "function", "Expected test API hooks");

(async () => {
  // Initial App Shell state renders skeleton immediately on overview before overview fetch resolves
  assert.ok(getEl("panel-overview").innerHTML.includes("prog-skel-kpis"), "Expected initial overview skeleton");
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));

  // Verify immutable i18n asset fetch uses force-cache
  const esCat = await api.__EOS_I18N_API__.loadLocaleCatalog("es");
  assert.strictEqual(esCat["tabs.overview"], "Resumen");
  const esFetch = fetchLog.find((f) => f.url === "/assets/i18n/es.json?v=abc123def456");
  assert.ok(esFetch && esFetch.opts.cache === "force-cache", "Expected force-cache on hashed i18n asset");

  // Skeleton HTML renders per-tab structure & explicit error+Retry state
  const skelKanban = api.renderTabSkeletonHtml("kanban");
  assert.ok(skelKanban.includes("prog-skel-kanban"));
  assert.ok(skelKanban.includes("Kanban board"));
  const skelEpics = api.renderTabSkeletonHtml("epics");
  assert.ok(skelEpics.includes("prog-skel-split"));
  const skelGraphs = api.renderTabSkeletonHtml("graphs");
  assert.ok(skelGraphs.includes("prog-skel-canvas"));
  const skelErr = api.renderTabSkeletonHtml("graphs", { error: "HTTP 503" });
  assert.ok(skelErr.includes("is-error"));
  assert.ok(skelErr.includes("data-progressive-retry"));
  assert.ok(skelErr.includes("HTTP 503"));

  // Safe i18n helper fallback & interpolation
  assert.strictEqual(
    api.tProgressive("progressive.missing_key_xyz", "Loading {tab}…", { tab: "Graphs" }),
    "Loading Graphs…"
  );

  // Full hydration completed in background after overview painted
  assert.ok(fetchLog.some((f) => f.url === "/api/overview.json"));
  assert.ok(fetchLog.some((f) => f.url === "/api/snapshot.json"));
  assert.strictEqual(api.getHebbianState().progressiveTier, "full");

  // Silent full merge preserves active tab & scroll position
  win.scrollY = 240;
  api.getHebbianState().tab = "overview";
  api.mergeHydratedSnapshot(fullPayload, "full", { silent: true });
  assert.strictEqual(api.getHebbianState().tab, "overview");
  assert.strictEqual(win.scrollY, 240);

  console.log("OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run(
        ["node", "-e", node_script, str(app_js)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert "OK" in proc.stdout
