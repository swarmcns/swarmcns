"""Adversarial multi-viewer tests for S3-04: viewer-keyed caches, ETags, Vary, and MCP HTTP allowed_scopes."""

from __future__ import annotations

import email.message
import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
for _p in (ROOT, FRAMEWORK):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_mcp  # noqa: E402
import cns_mcp_http  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402
import streams  # noqa: E402


def _make_dual_scope_repo(tmp_path: Path, name: str = "dual_repo") -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n", encoding="utf-8")
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: dual-test\n"
        "streams:\n"
        "  - id: epics\n"
        "    title: Public Epics\n"
        "    kind: epics_dir\n"
        "    path: specs\n",
        encoding="utf-8",
    )

    # Public epic
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    (pub_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (pub_ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_001_PUB\ntitle: \"Public Epic\"\nstatus: active\nvisibility: public\n---\n\n# EPIC_001_PUB\n",
        encoding="utf-8",
    )
    (pub_ep / "001_000_PUB_MASTER_ORCHESTRATION.md").write_text(
        "# Public Master Spec\n\nVisible to everyone.\n",
        encoding="utf-8",
    )
    (pub_ep / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## D-20261218-01 — Public choice\n\n"
        "- **date/time (ET):** 2026-12-18 10:00\n"
        "- **by:** owner\n"
        "- **decision:** Keep public docs clean.\n"
        "- **verbatim:** none recorded\n"
        "- **rationale:** Transparency.\n"
        "- **supersedes:** []\n"
        "- **amends:** []\n"
        "- **standing:** false\n"
        "- **source:** spec\n",
        encoding="utf-8",
    )
    (pub_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        'title: "Public Task"\n'
        "kind: task\n"
        "stage: S1\n"
        "status: todo\n"
        "owner: null\n"
        "depends_on: []\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        'created: "2026-12-18"\n'
        "created_by: owner\n"
        'updated: "2026-12-18"\n'
        "---\n\n# S1-01\n\nPublic card body.\n",
        encoding="utf-8",
    )

    # Private epic under specs/ with visibility: local_private
    priv_ep = repo / "specs" / "EPIC_002_PRV"
    (priv_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (priv_ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_002_PRV\ntitle: \"Private Epic\"\nstatus: active\nvisibility: local_private\n---\n\n# EPIC_002_PRV\n",
        encoding="utf-8",
    )
    (priv_ep / "002_000_PRV_MASTER_ORCHESTRATION.md").write_text(
        "# SECRET_SPEC_TOKEN_XYZ\n\nTop secret master spec.\n",
        encoding="utf-8",
    )
    (priv_ep / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## D-20261218-02 — SECRET_DECISION_TOKEN_XYZ\n\n"
        "- **date/time (ET):** 2026-12-18 11:00\n"
        "- **by:** owner\n"
        "- **decision:** Keep private secret safe.\n"
        "- **verbatim:** none recorded\n"
        "- **rationale:** Privacy.\n"
        "- **supersedes:** []\n"
        "- **amends:** []\n"
        "- **standing:** false\n"
        "- **source:** private\n",
        encoding="utf-8",
    )
    (priv_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        'title: "SECRET_CARD_TOKEN_XYZ"\n'
        "kind: task\n"
        "stage: S1\n"
        "status: todo\n"
        "visibility: local_private\n"
        "private: true\n"
        "owner: null\n"
        "depends_on: []\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        'created: "2026-12-18"\n'
        "created_by: owner\n"
        'updated: "2026-12-18"\n'
        "---\n\n# S1-01\n\nSECRET_CARD_BODY_XYZ\n",
        encoding="utf-8",
    )
    return repo


def _invoke_site_handler(
    server: Any,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Invoke cns_site RequestHandlerClass in-process with zero socket dependency."""
    raw_lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1:8765"]
    for k, v in (headers or {}).items():
        raw_lines.append(f"{k}: {v}")
    raw_req = ("\r\n".join(raw_lines) + "\r\n\r\n").encode("latin-1")

    class _MemSock:
        def __init__(self, data: bytes) -> None:
            self._rfile = io.BytesIO(data)
            self._wfile = io.BytesIO()

        def makefile(self, mode: str, *args: Any, **kwargs: Any) -> io.BytesIO:
            if "r" in mode:
                return self._rfile
            return self._wfile

        def sendall(self, data: bytes) -> None:
            self._wfile.write(data)

        def close(self) -> None:
            return

    sock = _MemSock(raw_req)
    server.RequestHandlerClass(sock, ("127.0.0.1", 54321), server)
    raw_resp = sock._wfile.getvalue()
    head_bytes, sep, body = raw_resp.partition(b"\r\n\r\n")
    assert sep, f"Malformed HTTP response: {raw_resp!r}"
    lines = head_bytes.decode("latin-1").split("\r\n")
    status_code = int(lines[0].split()[1])
    hdr_map: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            hk, hv = line.split(":", 1)
            hdr_map[hk.strip().lower()] = hv.strip()
    return status_code, hdr_map, body


# ---------------------------------------------------------------------------
# 1. streams.py viewer-keyed caches & snapshot_hash noninterference
# ---------------------------------------------------------------------------


def test_streams_five_caches_keyed_by_viewer_mount_backend_and_no_poisoning(tmp_path: Path) -> None:
    repo = _make_dual_scope_repo(tmp_path)
    streams.clear_caches()

    v_local = cns_storage.ViewerContext.local_cli()
    v_public = cns_storage.ViewerContext.public_only()
    assert v_local.viewer_clearance_hash != v_public.viewer_clearance_hash

    priv_spec = repo / "specs" / "EPIC_002_PRV" / "002_000_PRV_MASTER_ORCHESTRATION.md"
    priv_ep = epic.load_epic(repo / "specs" / "EPIC_002_PRV")

    # Warm _TEXT_CACHE, _SPEC_CACHE, _CARD_CACHE, _DECISIONS_CACHE as local_cli
    txt, _ = streams._safe_read_text(priv_spec, viewer=v_local, repo_root=repo)
    assert "SECRET_SPEC_TOKEN_XYZ" in txt

    doc = streams._build_spec_doc_cached(priv_spec, repo, is_master=True, viewer=v_local)
    assert "SECRET_SPEC_TOKEN_XYZ" in doc["markdown"]

    cards, _errs, extras = streams._load_cards_cached(priv_ep, epic, viewer=v_local)
    assert "S1-01" in cards
    assert "SECRET_CARD_BODY_XYZ" in extras["S1-01"][2]

    decs, _derrs = streams._load_decisions_cached(priv_ep, epic, viewer=v_local)
    assert any("SECRET_DECISION_TOKEN_XYZ" in str(d.title) for d in decs)

    # Also verify a .cns-local file warmed as local_cli is NEVER served to public viewer
    local_only_spec = repo / ".cns-local" / "secret_note.md"
    local_only_spec.write_text("# LOCAL_ONLY_SECRET_TOKEN\n", encoding="utf-8")
    ltxt, _ = streams._safe_read_text(local_only_spec, viewer=v_local, repo_root=repo)
    assert "LOCAL_ONLY_SECRET_TOKEN" in ltxt
    with pytest.raises(cns_storage.ArtifactLockedError):
        streams._safe_read_text(local_only_spec, viewer=v_public, repo_root=repo)
    with pytest.raises(cns_storage.ArtifactLockedError):
        streams._build_spec_doc_cached(local_only_spec, repo, is_master=False, viewer=v_public)

    # Public viewer MUST NOT receive poisoned cache hits from local_cli on card or decisions
    pub_cards, _pub_errs, pub_extras = streams._load_cards_cached(priv_ep, epic, viewer=v_public)
    assert "S1-01" not in pub_extras
    if "S1-01" in pub_cards:
        assert getattr(pub_cards["S1-01"], "read_state", "") == "locked"

    with pytest.raises(cns_storage.ArtifactLockedError):
        streams._load_decisions_cached(priv_ep, epic, viewer=v_public)

    # Warm _EPIC_INGEST_CACHE for both viewers and check snapshot_hash divergence
    snap_local = streams.collect_repo_snapshot(repo, viewer=v_local, epic_mod=epic, include_post_upgrade_notice=False)
    snap_public = streams.collect_repo_snapshot(repo, viewer=v_public, epic_mod=epic, include_post_upgrade_notice=False)
    assert "SECRET_CARD_TOKEN_XYZ" in json.dumps(snap_local)
    assert "SECRET_CARD_TOKEN_XYZ" not in json.dumps(snap_public)
    assert snap_local["meta"]["snapshot_hash"] != snap_public["meta"]["snapshot_hash"]

    # Every key in ALL 5 process-global caches MUST start with the 5-tuple viewer/mount/backend prefix
    for cname, cmap in (
        ("_TEXT_CACHE", streams._TEXT_CACHE),
        ("_SPEC_CACHE", streams._SPEC_CACHE),
        ("_CARD_CACHE", streams._CARD_CACHE),
        ("_DECISIONS_CACHE", streams._DECISIONS_CACHE),
        ("_EPIC_INGEST_CACHE", streams._EPIC_INGEST_CACHE),
    ):
        assert cmap, f"{cname} should be populated"
        for k in cmap.keys():
            assert isinstance(k, tuple) and len(k) >= 2, f"{cname} key is not structured tuple: {k!r}"
            prefix = k[0]
            assert isinstance(prefix, tuple) and len(prefix) == 5, f"{cname} missing 5-tuple scope prefix: {k!r}"
            root_s, mount_id, backend_id, visible_set, clearance_hash = prefix
            assert isinstance(root_s, str)
            assert mount_id == cns_storage.DEFAULT_MOUNT
            assert backend_id == cns_storage.DEFAULT_BACKEND
            assert isinstance(visible_set, frozenset)
            assert isinstance(clearance_hash, str) and len(clearance_hash) == 16


def test_streams_snapshot_hash_diverges_across_distinct_viewers_even_on_public_only_repo(tmp_path: Path) -> None:
    repo = tmp_path / "pub_only"
    ep = repo / "specs" / "EPIC_001_PUB"
    (ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: \"Only Public\"\nkind: task\nstage: S1\nstatus: todo\n---\n\nBody.\n",
        encoding="utf-8",
    )
    v_public = cns_storage.ViewerContext.public_only()
    v_local = cns_storage.ViewerContext.local_cli()
    v_alpha = cns_storage.ViewerContext.create("alpha", visible=frozenset({"public", "mount:alpha"}))

    s_pub = streams.collect_repo_snapshot(repo, viewer=v_public, epic_mod=epic, include_post_upgrade_notice=False)
    s_loc = streams.collect_repo_snapshot(repo, viewer=v_local, epic_mod=epic, include_post_upgrade_notice=False)
    s_alp = streams.collect_repo_snapshot(repo, viewer=v_alpha, epic_mod=epic, include_post_upgrade_notice=False)

    hashes = {
        s_pub["meta"]["snapshot_hash"],
        s_loc["meta"]["snapshot_hash"],
        s_alp["meta"]["snapshot_hash"],
    }
    assert len(hashes) == 3


# ---------------------------------------------------------------------------
# 2. cns_site.py viewer-keyed _RepoContext.cache, ETags, 304 refusal & Vary
# ---------------------------------------------------------------------------


def test_cns_site_viewer_cache_etags_vary_and_no_cross_viewer_304(tmp_path: Path) -> None:
    repo = _make_dual_scope_repo(tmp_path, name="site_dual")
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic,
    )
    try:
        v_local = cns_storage.ViewerContext.local_cli()
        v_public = cns_storage.ViewerContext.public_only()

        # 1. HTML / emits Vary: Authorization, X-CNS-Scopes
        st_html, h_html, b_html = _invoke_site_handler(srv, "GET", "/")
        assert st_html == 200
        assert "authorization" in h_html.get("vary", "").lower()
        assert "x-cns-scopes" in h_html.get("vary", "").lower()
        assert len(b_html) > 0

        # 2. /api/snapshot.json for full local viewer vs X-CNS-Scopes: public
        st_loc, h_loc, b_loc = _invoke_site_handler(srv, "GET", "/api/snapshot.json")
        assert st_loc == 200
        etag_loc = h_loc["etag"]
        assert etag_loc.strip('"').endswith(f"-{v_local.viewer_clearance_hash}")
        assert "authorization" in h_loc.get("vary", "").lower()
        assert "x-cns-scopes" in h_loc.get("vary", "").lower()
        assert b"SECRET_CARD_TOKEN_XYZ" in b_loc

        st_pub, h_pub, b_pub = _invoke_site_handler(
            srv,
            "GET",
            "/api/snapshot.json",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_pub == 200
        etag_pub = h_pub["etag"]
        assert etag_pub != etag_loc
        assert etag_pub.strip('"').endswith(f"-{v_public.viewer_clearance_hash}")
        assert "authorization" in h_pub.get("vary", "").lower()
        assert "x-cns-scopes" in h_pub.get("vary", "").lower()
        assert b"SECRET_CARD_TOKEN_XYZ" not in b_pub

        # 3. Cross-viewer If-None-Match (local ETag sent by public viewer, AND wildcard *) MUST NOT return 304
        st_cross, h_cross, b_cross = _invoke_site_handler(
            srv,
            "GET",
            "/api/snapshot.json",
            headers={"X-CNS-Scopes": "public", "If-None-Match": etag_loc},
        )
        assert st_cross == 200
        assert h_cross["etag"] == etag_pub
        assert b"SECRET_CARD_TOKEN_XYZ" not in b_cross

        st_star, _h_star, b_star = _invoke_site_handler(
            srv,
            "GET",
            "/api/snapshot.json",
            headers={"X-CNS-Scopes": "public", "If-None-Match": "*"},
        )
        assert st_star == 200
        assert b"SECRET_CARD_TOKEN_XYZ" not in b_star

        # Same-viewer If-None-Match returns 304 WITH Vary
        st_304, h_304, _b_304 = _invoke_site_handler(
            srv,
            "GET",
            "/api/snapshot.json",
            headers={"X-CNS-Scopes": "public", "If-None-Match": etag_pub},
        )
        assert st_304 == 304
        assert h_304["etag"] == etag_pub
        assert "authorization" in h_304.get("vary", "").lower()
        assert "x-cns-scopes" in h_304.get("vary", "").lower()

        # 4. /api/board ETag isolation & cross-viewer 304 refusal
        sb_loc, hb_loc, _bb_loc = _invoke_site_handler(srv, "GET", "/api/board")
        sb_pub, hb_pub, _bb_pub = _invoke_site_handler(
            srv, "GET", "/api/board", headers={"X-CNS-Scopes": "public"}
        )
        assert sb_loc == 200 and sb_pub == 200
        assert hb_loc["etag"] != hb_pub["etag"]
        assert hb_loc["etag"].strip('"').endswith(f"-{v_local.viewer_clearance_hash}")
        assert hb_pub["etag"].strip('"').endswith(f"-{v_public.viewer_clearance_hash}")
        assert "authorization" in hb_pub.get("vary", "").lower()
        assert "x-cns-scopes" in hb_pub.get("vary", "").lower()

        sb_cross, hb_cross, _ = _invoke_site_handler(
            srv,
            "GET",
            "/api/board",
            headers={"X-CNS-Scopes": "public", "If-None-Match": hb_loc["etag"]},
        )
        assert sb_cross == 200
        assert hb_cross["etag"] == hb_pub["etag"]

        sb_304, hb_304, _ = _invoke_site_handler(
            srv,
            "GET",
            "/api/board",
            headers={"X-CNS-Scopes": "public", "If-None-Match": hb_pub["etag"]},
        )
        assert sb_304 == 304
        assert "authorization" in hb_304.get("vary", "").lower()
        assert "x-cns-scopes" in hb_304.get("vary", "").lower()

        # 5. /api/state includes Vary header
        st_state, h_state, b_state = _invoke_site_handler(
            srv, "GET", "/api/state", headers={"X-CNS-Scopes": "public"}
        )
        assert st_state == 200
        assert "authorization" in h_state.get("vary", "").lower()
        assert "x-cns-scopes" in h_state.get("vary", "").lower()
        assert b"SECRET_CARD_TOKEN_XYZ" not in b_state

        # 6. /api/i18n/en.json still supports ETag -> 304 cleanly
        st_i18n, h_i18n, _ = _invoke_site_handler(srv, "GET", "/api/i18n/en.json")
        assert st_i18n == 200 and h_i18n.get("etag")
        st_i18n_304, _, _ = _invoke_site_handler(
            srv, "GET", "/api/i18n/en.json", headers={"If-None-Match": h_i18n["etag"]}
        )
        assert st_i18n_304 == 304

        # 7. _RepoContext.cache keys are strictly (mode, viewer_clearance_hash) tuples
        ctx = srv._cns_primary_ctx if hasattr(srv, "_cns_primary_ctx") else None
        if ctx is None:
            # Verify via a fresh direct assertion on _RepoContext
            direct_ctx = cns_site._RepoContext(
                repo_id="r",
                raw_repo_id="r",
                repo_name="r",
                repo_root=repo,
                config_path=None,
                extra_streams_path=None,
                exclude_private=False,
                requested_writable=False,
                forced_readonly=True,
                trust_status="trusted",
                trust_warnings=[],
                csrf_token="t",
                cache_ttl_seconds=60.0,
                epic_mod=epic,
                is_multi_repo=False,
            )
            direct_ctx.get_snapshot_entry(lite=True, viewer=v_local)
            direct_ctx.get_snapshot_entry(lite=True, viewer=v_public)
            assert set(direct_ctx.cache.keys()) == {
                ("lite", v_local.viewer_clearance_hash),
                ("lite", v_public.viewer_clearance_hash),
            }
    finally:
        srv.server_close()


def test_cns_site_x_cns_scopes_never_widens_and_invalid_fails_closed(tmp_path: Path) -> None:
    repo = _make_dual_scope_repo(tmp_path, name="site_nowiden")
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=True,
        writable=False,
        epic_mod=epic,
    )
    try:
        st, _hdrs, body = _invoke_site_handler(
            srv,
            "GET",
            "/api/snapshot.json",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st == 200
        assert b"SECRET_CARD_TOKEN_XYZ" not in body
        snap = json.loads(body.decode("utf-8"))
        assert snap["meta"]["visible_scopes"] == ["public"]

        st_bad, hdrs_bad, body_bad = _invoke_site_handler(
            srv,
            "GET",
            "/api/snapshot.json",
            headers={"X-CNS-Scopes": "INVALID!!SCOPE"},
        )
        assert st_bad == 400
        assert "authorization" in hdrs_bad.get("vary", "").lower()
        assert "x-cns-scopes" in hdrs_bad.get("vary", "").lower()
        err_bad = json.loads(body_bad.decode("utf-8"))
        assert err_bad["error"] == "invalid_scopes"
    finally:
        srv.server_close()


# ---------------------------------------------------------------------------
# 3. cns_mcp_http.py allowed_scopes fail-closed default & 403 session_forbidden
# ---------------------------------------------------------------------------


def test_mcp_http_missing_allowed_scopes_fails_closed_to_public(tmp_path: Path) -> None:
    repo = _make_dual_scope_repo(tmp_path, name="mcp_default_pub")
    tok_info = cns_mcp_http.ensure_mcp_http_token(
        repo,
        label="owner-tok",
        profile="owner_readonly",
        allowed_scopes=["public", "repo_private", "local_private"],
    )
    raw_tok = str(tok_info["token"])
    tok_path = Path(tok_info["token_path"])

    # Simulate legacy persisted token record with NO "allowed_scopes" field
    store = json.loads(tok_path.read_text(encoding="utf-8"))
    store["tokens"]["owner-tok"].pop("allowed_scopes", None)
    tok_path.write_text(json.dumps(store, indent=2), encoding="utf-8")
    if os.name != "nt":
        os.chmod(tok_path, 0o600)

    ver = cns_mcp_http.verify_mcp_http_bearer(repo, raw_tok, expected_profile="owner_readonly")
    assert ver["valid"] is True
    assert ver["allowed_scopes_valid"] is True
    assert ver["allowed_scopes"] == ["public"]

    ov_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "cns_overview", "arguments": {"exclude_private": False}},
        }
    ).encode("utf-8")
    res = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {raw_tok}",
        body_bytes=ov_req,
        profile="owner_readonly",
    )
    assert res["status_code"] == 200
    payload = json.loads(res["body"]["result"]["content"][0]["text"])
    assert payload["exclude_private"] is True
    assert "SECRET_CARD_TOKEN_XYZ" not in json.dumps(payload)


def test_mcp_http_rejects_invalid_allowed_scopes(tmp_path: Path) -> None:
    repo = _make_dual_scope_repo(tmp_path, name="mcp_bad_scopes")
    with pytest.raises(ValueError):
        cns_mcp_http.ensure_mcp_http_token(repo, label="bad1", profile="readonly", allowed_scopes="public")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        cns_mcp_http.ensure_mcp_http_token(repo, label="bad2", profile="readonly", allowed_scopes=["public", "BAD!!SCOPE"])

    tok_info = cns_mcp_http.ensure_mcp_http_token(repo, label="tampered", profile="owner_readonly")
    raw_tok = str(tok_info["token"])
    tok_path = Path(tok_info["token_path"])
    store = json.loads(tok_path.read_text(encoding="utf-8"))
    store["tokens"]["tampered"]["allowed_scopes"] = ["public", "../escape"]
    tok_path.write_text(json.dumps(store, indent=2), encoding="utf-8")
    if os.name != "nt":
        os.chmod(tok_path, 0o600)

    ver = cns_mcp_http.verify_mcp_http_bearer(repo, raw_tok, expected_profile="owner_readonly")
    assert ver["valid"] is False
    assert ver["allowed_scopes_valid"] is False

    res = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {raw_tok}",
        body_bytes=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8"),
        profile="owner_readonly",
    )
    assert res["status_code"] == 403
    assert res["body"]["error"] == "invalid_allowed_scopes"


def test_mcp_http_session_narrowing_returns_403_session_forbidden(tmp_path: Path) -> None:
    repo = _make_dual_scope_repo(tmp_path, name="mcp_narrow")
    tok_info = cns_mcp_http.ensure_mcp_http_token(
        repo,
        label="session-tok",
        profile="owner_readonly",
        allowed_scopes=["public", "repo_private", "local_private"],
    )
    raw_tok = str(tok_info["token"])
    tok_path = Path(tok_info["token_path"])
    sessions = cns_mcp_http.McpHttpSessionStore()

    init_body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        }
    ).encode("utf-8")
    init_res = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {raw_tok}",
        body_bytes=init_body,
        profile="owner_readonly",
        session_store=sessions,
    )
    assert init_res["status_code"] == 200
    sid = init_res["headers"]["Mcp-Session-Id"]

    # Same scopes -> 200 OK
    ping_body = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}).encode("utf-8")
    ok_res = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {raw_tok}",
        body_bytes=ping_body,
        profile="owner_readonly",
        session_store=sessions,
        session_id_header=sid,
    )
    assert ok_res["status_code"] == 200

    # Narrow token allowed_scopes mid-session -> MUST immediately return 403 session_forbidden
    store = json.loads(tok_path.read_text(encoding="utf-8"))
    store["tokens"]["session-tok"]["allowed_scopes"] = ["public"]
    tok_path.write_text(json.dumps(store, indent=2), encoding="utf-8")
    if os.name != "nt":
        os.chmod(tok_path, 0o600)

    narrowed_res = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {raw_tok}",
        body_bytes=ping_body,
        profile="owner_readonly",
        session_store=sessions,
        session_id_header=sid,
    )
    assert narrowed_res["status_code"] == 403
    assert narrowed_res["body"]["error"] == "session_forbidden"

    # Session delete with narrowed scopes is also forbidden
    assert (
        sessions.delete(
            sid,
            token_fingerprint=str(tok_info["fingerprint"]),
            profile="owner_readonly",
            current_allowed_scopes=["public"],
        )
        == "forbidden"
    )


# ---------------------------------------------------------------------------
# 4. Canonical CnsMcpServer & strict intersection across all 6 MCP profiles
# ---------------------------------------------------------------------------


def test_canonical_cns_mcp_server_alias_and_all_six_profiles_intersection(tmp_path: Path) -> None:
    repo = _make_dual_scope_repo(tmp_path, name="mcp_profiles")
    assert cns_mcp.EosMcpServer is cns_mcp.CnsMcpServer
    assert "CnsMcpServer" in cns_mcp.__all__
    assert "EosMcpServer" in cns_mcp.__all__

    with pytest.raises(ValueError):
        cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes="public")
    with pytest.raises(ValueError):
        cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["not valid!!"])

    all_profiles = ("core", "readonly", "owner_readonly", "inbox_only", "cos", "full")
    profile_allows_private = {"owner_readonly", "core", "cos", "full"}
    all_three = frozenset({"public", "repo_private", "local_private"})
    pub_only = frozenset({"public"})

    for profile in all_profiles:
        for multi_user in (False, True):
            for tok_scopes in (all_three, frozenset({"public", "repo_private"}), pub_only, frozenset()):
                for req_scopes in (None, ["public", "repo_private", "local_private", "mount:extra"], ["public"]):
                    srv = cns_mcp.CnsMcpServer(
                        repo,
                        profile=profile,
                        agent="tester",
                        allowed_scopes=tok_scopes,
                    )
                    eff = srv.resolve_effective_viewer(
                        {"exclude_private": False, **({"scopes": req_scopes} if req_scopes is not None else {})},
                        multi_user=multi_user,
                    )
                    prof_ceil = all_three if (profile in profile_allows_private and not multi_user) else pub_only
                    expected = tok_scopes & prof_ceil
                    if req_scopes is not None:
                        expected = expected & frozenset(req_scopes)
                    assert eff.visible == expected, (
                        f"profile={profile} multi_user={multi_user} tok={tok_scopes} req={req_scopes}: "
                        f"got {eff.visible}, expected {expected}"
                    )


# ---------------------------------------------------------------------------
# 5. Stage-3 Cold @verifier regressions: P0-1, P0-2, P1-1, P1-4
# ---------------------------------------------------------------------------


def _make_multiscope_audit_repo(tmp_path: Path, name: str = "audit_repo") -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n", encoding="utf-8")
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: audit-test\n"
        "streams:\n"
        "  - id: epics\n"
        "    title: Epics\n"
        "    kind: epics_dir\n"
        "    path: specs\n",
        encoding="utf-8",
    )
    ep = repo / "specs" / "EPIC_001_AUD"
    (ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep / "specs").mkdir(parents=True, exist_ok=True)
    (ep / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_001_AUD\ntitle: "Audit Epic"\nstatus: active\nvisibility: public\n---\n\n# EPIC_001_AUD\n',
        encoding="utf-8",
    )
    (ep / "001_000_AUD_MASTER_ORCHESTRATION.md").write_text(
        "---\nvisibility: public\n---\n\n# Public Master Spec\n\nPUB_MASTER_VISIBLE\n",
        encoding="utf-8",
    )
    (ep / "specs" / "pub_spec.md").write_text(
        "---\nvisibility: public\n---\n\n# Public Child Spec\n\nPUB_CHILD_SPEC_TOKEN\n",
        encoding="utf-8",
    )
    (ep / "specs" / "repo_priv_spec.md").write_text(
        "---\nvisibility: repo_private\n---\n\n# Repo Private Child Spec\n\nREPO_PRIV_SPEC_SECRET\n",
        encoding="utf-8",
    )
    (ep / "specs" / "scoped_repo_priv_doc.md").write_text(
        "---\nscope_id: repo_private\n---\n\n# Scoped Repo Private Doc\n\nSCOPED_REPO_PRIV_SECRET\n",
        encoding="utf-8",
    )
    (ep / "specs" / "local_priv_spec.md").write_text(
        "---\nvisibility: local_private\n---\n\n# Local Private Child Spec\n\nLOCAL_PRIV_SPEC_SECRET\n",
        encoding="utf-8",
    )
    (ep / "specs" / "mount_a_spec.md").write_text(
        '---\nscope_id: "mount:client_a"\n---\n\n# Mount A Spec\n\nMOUNT_A_SPEC_SECRET\n',
        encoding="utf-8",
    )

    def _card(cid: str, title: str, body: str, extra_fm: str = "") -> None:
        (ep / "_cns" / "work" / f"{cid}.md").write_text(
            "---\n"
            f"id: {cid}\n"
            f'title: "{title}"\n'
            "kind: task\n"
            "stage: S1\n"
            "status: todo\n"
            "owner: null\n"
            "depends_on: []\n"
            "decisions: []\n"
            "spec: []\n"
            "evidence: []\n"
            f"{extra_fm}"
            'created: "2026-12-18"\n'
            "created_by: owner\n"
            'updated: "2026-12-18"\n'
            "---\n\n"
            f"# {cid}\n\n{body}\n",
            encoding="utf-8",
        )

    _card("S1-01", "Public Card", "SHARED_QUERY_TOK PUBLIC_CARD_TOK", "visibility: public\n")
    _card("S1-02", "Repo Private Card", "SHARED_QUERY_TOK REPO_PRIV_CARD_TOK", "visibility: repo_private\n")
    _card("S1-03", "Local Private Card", "SHARED_QUERY_TOK LOCAL_PRIV_CARD_TOK", "visibility: local_private\nprivate: true\n")
    _card("S1-04", "Mount A Card", "SHARED_QUERY_TOK MOUNT_A_CARD_TOK", 'scope_id: "mount:client_a"\n')
    _card("S1-05", "Mount B Card", "SHARED_QUERY_TOK MOUNT_B_CARD_TOK", 'scope_id: "mount:client_b"\n')

    # Private epic with decision + inbox note for board/resources tests
    priv_ep = repo / "specs" / "EPIC_002_PRIV"
    (priv_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (priv_ep / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_002_PRIV\ntitle: "Private Audit Epic"\nstatus: active\nvisibility: local_private\n---\n\n# EPIC_002_PRIV\n',
        encoding="utf-8",
    )
    (priv_ep / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## D-20261218-99 — LOCAL_PRIV_DECISION_TOK\n\n"
        "- **date/time (ET):** 2026-12-18 12:00\n"
        "- **by:** owner\n"
        "- **decision:** SHARED_QUERY_TOK keep confidential.\n"
        "- **verbatim:** none recorded\n"
        "- **rationale:** Isolation.\n"
        "- **supersedes:** []\n"
        "- **amends:** []\n"
        "- **standing:** false\n"
        "- **source:** private\n",
        encoding="utf-8",
    )
    (priv_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: \"LOCAL_PRIV_EPIC_CARD_TOK\"\nkind: task\nstage: S1\nstatus: todo\n"
        "visibility: local_private\nprivate: true\n---\n\nSHARED_QUERY_TOK private epic card\n",
        encoding="utf-8",
    )
    return repo


def test_p0_1_api_doc_never_widens_public_viewer_to_repo_private(tmp_path: Path) -> None:
    repo = _make_multiscope_audit_repo(tmp_path, name="p0_1_doc")
    srv = cns_site.create_live_server(
        repo, host="127.0.0.1", port=0, exclude_private=False, writable=False, epic_mod=epic
    )
    try:
        # Public doc is readable under X-CNS-Scopes: public and ?scopes=public
        st_pub, h_pub, b_pub = _invoke_site_handler(
            srv,
            "GET",
            "/api/doc?path=specs/EPIC_001_AUD/specs/pub_spec.md",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_pub == 200
        assert b"PUB_CHILD_SPEC_TOKEN" in b_pub
        assert "x-cns-scopes" in h_pub.get("vary", "").lower()

        # Explicit repo_private, scope_id: repo_private, local_private, and mount:* MUST be 403 for public viewer
        for rel_path in (
            "specs/EPIC_001_AUD/specs/repo_priv_spec.md",
            "specs/EPIC_001_AUD/specs/scoped_repo_priv_doc.md",
            "specs/EPIC_001_AUD/specs/local_priv_spec.md",
            "specs/EPIC_001_AUD/specs/mount_a_spec.md",
        ):
            st_hdr, h_hdr, b_hdr = _invoke_site_handler(
                srv, "GET", f"/api/doc?path={rel_path}", headers={"X-CNS-Scopes": "public"}
            )
            assert st_hdr == 403, f"expected 403 for {rel_path} via X-CNS-Scopes: public, got {st_hdr}: {b_hdr!r}"
            assert "authorization" in h_hdr.get("vary", "").lower()
            assert "x-cns-scopes" in h_hdr.get("vary", "").lower()

            st_qs, h_qs, _ = _invoke_site_handler(
                srv, "GET", f"/api/doc?path={rel_path}&scopes=public"
            )
            assert st_qs == 403, f"expected 403 for {rel_path} via ?scopes=public, got {st_qs}"
            assert "x-cns-scopes" in h_qs.get("vary", "").lower()
    finally:
        srv.server_close()


def test_p0_2_mcp_allowed_scopes_cannot_be_bypassed_with_exclude_private_false(tmp_path: Path) -> None:
    repo = _make_multiscope_audit_repo(tmp_path, name="p0_2_mcp")

    # 1. Token allowed_scopes = ["public", "repo_private"] with {"exclude_private": False}
    srv_rp = cns_mcp.CnsMcpServer(
        repo, profile="owner_readonly", agent="tester", allowed_scopes=("public", "repo_private")
    )
    # Allowed: public & repo_private
    assert "PUBLIC_CARD_TOK" in json.dumps(
        cns_mcp._tool_card_read(srv_rp, {"epic": "EPIC_001_AUD", "card_id": "S1-01", "exclude_private": False})
    )
    assert "REPO_PRIV_CARD_TOK" in json.dumps(
        cns_mcp._tool_card_read(srv_rp, {"epic": "EPIC_001_AUD", "card_id": "S1-02", "exclude_private": False})
    )
    # Denied: local_private, mount:client_a, mount:client_b
    for blocked_ep, blocked_cid in (
        ("EPIC_001_AUD", "S1-03"),
        ("EPIC_001_AUD", "S1-04"),
        ("EPIC_001_AUD", "S1-05"),
        ("EPIC_002_PRIV", "S1-01"),
    ):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_card_read(
                srv_rp, {"epic": blocked_ep, "card_id": blocked_cid, "exclude_private": False}
            )

    ready_rp = json.dumps(cns_mcp._tool_ready(srv_rp, {"exclude_private": False}))
    assert "Public Card" in ready_rp
    assert "Repo Private Card" in ready_rp
    assert "Local Private Card" not in ready_rp
    assert "Mount A Card" not in ready_rp
    assert "Mount B Card" not in ready_rp
    assert "LOCAL_PRIV_EPIC_CARD_TOK" not in ready_rp

    search_rp = json.dumps(
        cns_mcp._tool_search(srv_rp, {"query": "SHARED_QUERY_TOK", "scope": "all", "exclude_private": False})
    )
    assert "LOCAL_PRIV_CARD_TOK" not in search_rp
    assert "LOCAL_PRIV_DECISION_TOK" not in search_rp
    assert "LOCAL_PRIV_EPIC_CARD_TOK" not in search_rp
    assert "MOUNT_A_CARD_TOK" not in search_rp
    assert "MOUNT_B_CARD_TOK" not in search_rp

    board_rp = cns_mcp._tool_board_snapshot(srv_rp, {"exclude_private": False})
    assert "LOCAL_PRIV_EPIC_CARD_TOK" not in json.dumps(board_rp)

    for uri in ("cns://overview", "cns://board", "cns://decisions", "cns://active-scope", "cns://finops"):
        res_txt = srv_rp._handle_resources_read({"uri": uri, "exclude_private": False})["contents"][0]["text"]
        assert "LOCAL_PRIV_CARD_TOK" not in res_txt
        assert "LOCAL_PRIV_DECISION_TOK" not in res_txt
        assert "LOCAL_PRIV_EPIC_CARD_TOK" not in res_txt
        assert "MOUNT_A_CARD_TOK" not in res_txt
        assert "MOUNT_B_CARD_TOK" not in res_txt

    # 2a. Token allowed_scopes = ["mount:client_a"] with default server.viewer=None (local_cli)
    # intersects strictly to empty set -> NEVER mints mount:* clearance from allowed_scopes alone!
    srv_ma_untrusted = cns_mcp.CnsMcpServer(
        repo, profile="owner_readonly", agent="tester", allowed_scopes=("mount:client_a",)
    )
    assert srv_ma_untrusted.resolve_effective_viewer({"exclude_private": False}).visible == frozenset()
    for blocked_cid in ("S1-01", "S1-02", "S1-03", "S1-04", "S1-05"):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_card_read(
                srv_ma_untrusted, {"epic": "EPIC_001_AUD", "card_id": blocked_cid, "exclude_private": False}
            )

    # 2b. Token allowed_scopes = ["mount:client_a"] with mount-cleared viewer allows ONLY mount:client_a
    srv_ma = cns_mcp.CnsMcpServer(
        repo, profile="owner_readonly", agent="tester", allowed_scopes=("mount:client_a",)
    )
    srv_ma.viewer = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:client_a"}))  # type: ignore[attr-defined]
    assert "MOUNT_A_CARD_TOK" in json.dumps(
        cns_mcp._tool_card_read(srv_ma, {"epic": "EPIC_001_AUD", "card_id": "S1-04", "exclude_private": False})
    )
    for blocked_cid in ("S1-01", "S1-02", "S1-03", "S1-05"):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_card_read(
                srv_ma, {"epic": "EPIC_001_AUD", "card_id": blocked_cid, "exclude_private": False}
            )
    search_ma = json.dumps(
        cns_mcp._tool_search(srv_ma, {"query": "SHARED_QUERY_TOK", "scope": "all", "exclude_private": False})
    )
    assert "MOUNT_B_CARD_TOK" not in search_ma
    assert "LOCAL_PRIV_CARD_TOK" not in search_ma
    assert "REPO_PRIV_CARD_TOK" not in search_ma
    ready_ma = json.dumps(cns_mcp._tool_ready(srv_ma, {"exclude_private": False}))
    assert "Mount B Card" not in ready_ma
    assert "Local Private Card" not in ready_ma
    res_ov_ma = srv_ma._handle_resources_read({"uri": "cns://overview", "exclude_private": False})["contents"][0]["text"]
    assert "LOCAL_PRIV_EPIC_CARD_TOK" not in res_ov_ma
    assert "MOUNT_B_CARD_TOK" not in res_ov_ma


def test_p1_1_streams_collect_snapshot_propagates_viewer_and_suppresses_locked_parse_errors(tmp_path: Path) -> None:
    repo = _make_multiscope_audit_repo(tmp_path, name="p1_1_streams")
    streams.clear_caches()

    v_pub = cns_storage.ViewerContext.public_only()
    snap_pub = streams.collect_repo_snapshot(repo, viewer=v_pub, epic_mod=epic, include_post_upgrade_notice=False)
    pub_dump = json.dumps(snap_pub)
    assert "PUB_CHILD_SPEC_TOKEN" in pub_dump
    assert "REPO_PRIV_SPEC_SECRET" not in pub_dump
    assert "LOCAL_PRIV_SPEC_SECRET" not in pub_dump
    assert "MOUNT_A_SPEC_SECRET" not in pub_dump
    assert "MOUNT_A_CARD_TOK" not in pub_dump
    assert not any("artifact locked" in str(e).lower() for e in (snap_pub.get("parse_errors") or []))
    assert not any("mount:client_a" in str(e).lower() for e in (snap_pub.get("parse_errors") or []))

    v_local = cns_storage.ViewerContext.local_cli()
    snap_local = streams.collect_repo_snapshot(repo, viewer=v_local, epic_mod=epic, include_post_upgrade_notice=False)
    assert not any("artifact locked" in str(e).lower() for e in (snap_local.get("parse_errors") or []))
    assert not any("mount:client_a" in str(e).lower() for e in (snap_local.get("parse_errors") or []))
    assert "REPO_PRIV_SPEC_SECRET" in json.dumps(snap_local)
    assert "LOCAL_PRIV_SPEC_SECRET" in json.dumps(snap_local)
    assert "MOUNT_A_SPEC_SECRET" not in json.dumps(snap_local)

    v_ma = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:client_a"}))
    snap_ma = streams.collect_repo_snapshot(repo, viewer=v_ma, epic_mod=epic, include_post_upgrade_notice=False)
    ma_ids = sorted(i["id"] for i in snap_ma["items"] if i["epic_id"] == "EPIC_001_AUD")
    assert ma_ids == ["S1-01", "S1-04"]
    assert "MOUNT_A_SPEC_SECRET" in json.dumps(snap_ma)
    assert not any("artifact locked" in str(e).lower() for e in (snap_ma.get("parse_errors") or []))


def test_p1_4_site_routes_unify_header_query_intersection_and_vary(tmp_path: Path) -> None:
    repo = _make_multiscope_audit_repo(tmp_path, name="p1_4_site")
    srv = cns_site.create_live_server(
        repo, host="127.0.0.1", port=0, exclude_private=False, writable=False, epic_mod=epic
    )
    routes = (
        "/",
        "/api/snapshot.json",
        "/api/state",
        "/api/board",
        "/api/doc?path=specs/EPIC_001_AUD/specs/pub_spec.md",
        "/api/ambient/status",
        "/api/chains/status",
        "/api/followons",
        "/api/upstream/status",
        "/api/chronology",
        "/api/board/search?q=test",
        "/api/board/archive",
    )
    try:
        for route in routes:
            sep = "&" if "?" in route else "?"
            st_ok, h_ok, _ = _invoke_site_handler(
                srv,
                "GET",
                f"{route}{sep}scopes=public",
                headers={"X-CNS-Scopes": "public,repo_private"},
            )
            assert st_ok == 200, f"{route} returned {st_ok}"
            vary = h_ok.get("vary", "").lower()
            assert "authorization" in vary, f"{route} missing Authorization in Vary: {vary!r}"
            assert "x-cns-scopes" in vary, f"{route} missing X-CNS-Scopes in Vary: {vary!r}"

            # Invalid scope token in X-CNS-Scopes OR ?scopes= MUST return 400 invalid_scopes with Vary
            st_bad_h, h_bad_h, b_bad_h = _invoke_site_handler(
                srv, "GET", route, headers={"X-CNS-Scopes": "../bad"}
            )
            assert st_bad_h == 400, f"{route} bad header expected 400, got {st_bad_h}"
            assert json.loads(b_bad_h.decode("utf-8"))["error"] == "invalid_scopes"
            assert "x-cns-scopes" in h_bad_h.get("vary", "").lower()

            st_bad_q, h_bad_q, b_bad_q = _invoke_site_handler(
                srv, "GET", f"{route}{sep}scopes=../bad"
            )
            assert st_bad_q == 400, f"{route} bad query expected 400, got {st_bad_q}"
            assert json.loads(b_bad_q.decode("utf-8"))["error"] == "invalid_scopes"
            assert "x-cns-scopes" in h_bad_q.get("vary", "").lower()

        # Verify intersection across BOTH X-CNS-Scopes and ?scopes= on JSON routes
        st_int, _h_int, b_int = _invoke_site_handler(
            srv,
            "GET",
            "/api/snapshot.json?scopes=public,repo_private",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_int == 200
        snap_int = json.loads(b_int.decode("utf-8"))
        assert snap_int["meta"]["visible_scopes"] == ["public"]
        assert "REPO_PRIV_CARD_TOK" not in b_int.decode("utf-8")

        st_chron, _h_chron, b_chron = _invoke_site_handler(
            srv,
            "GET",
            "/api/chronology",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_chron == 200
        chron = json.loads(b_chron.decode("utf-8"))
        assert chron["visible_scopes"] == ["public"]
        assert "LOCAL_PRIV_EPIC_CARD_TOK" not in b_chron.decode("utf-8")
    finally:
        srv.server_close()


# ---------------------------------------------------------------------------
# 6. G3 Round-2 verifier regressions: R2-P1-1
# ---------------------------------------------------------------------------


def _make_r2_p1_1_repo(tmp_path: Path, name: str = "r2_p1_1_repo") -> Path:
    repo = _make_multiscope_audit_repo(tmp_path, name=name)

    # Add a public decision to EPIC_001_AUD
    pub_ep = repo / "specs" / "EPIC_001_AUD"
    (pub_ep / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## D-20261218-01 — PUB_DECISION_TOK\n\n"
        "- **date/time (ET):** 2026-12-18 09:00\n"
        "- **by:** owner\n"
        "- **decision:** Public decision visible to public viewers.\n"
        "- **verbatim:** none recorded\n"
        "- **rationale:** Transparency.\n"
        "- **supersedes:** []\n"
        "- **amends:** []\n"
        "- **standing:** false\n"
        "- **source:** spec\n",
        encoding="utf-8",
    )

    # Add a repo_private epic with its own decision and claimed card
    rp_ep = repo / "specs" / "EPIC_003_RP"
    (rp_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (rp_ep / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_003_RP\ntitle: "Repo Private Epic"\nstatus: active\nvisibility: repo_private\n---\n\n# EPIC_003_RP\n',
        encoding="utf-8",
    )
    (rp_ep / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## D-20261218-50 — REPO_PRIV_DECISION_TOK\n\n"
        "- **date/time (ET):** 2026-12-18 10:30\n"
        "- **by:** owner\n"
        "- **decision:** Repo-private decision visible to repo_private viewers only.\n"
        "- **verbatim:** none recorded\n"
        "- **rationale:** Team-internal.\n"
        "- **supersedes:** []\n"
        "- **amends:** []\n"
        "- **standing:** false\n"
        "- **source:** team\n",
        encoding="utf-8",
    )
    (rp_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        'title: "REPO_PRIV_EPIC_CARD_TOK"\n'
        "kind: task\n"
        "stage: S1\n"
        "status: in_progress\n"
        "visibility: repo_private\n"
        "owner: agent-rp\n"
        "claimed_by: agent-rp\n"
        "claimed_at: '2026-12-18T10:30:00Z'\n"
        "claim_epoch: 1\n"
        "depends_on: []\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        'created: "2026-12-18"\n'
        "created_by: owner\n"
        'updated: "2026-12-18"\n'
        "---\n\n# S1-01\n\nRepo-private active card.\n",
        encoding="utf-8",
    )

    # Mark one card in each scope as actively claimed in EPIC_001_AUD & EPIC_002_PRIV
    def _mark_claimed(card_path: Path, agent: str) -> None:
        txt = card_path.read_text(encoding="utf-8")
        txt = txt.replace("status: todo\n", f"status: in_progress\nclaimed_by: {agent}\nclaimed_at: '2026-12-18T11:00:00Z'\nclaim_epoch: 1\n", 1)
        txt = txt.replace("owner: null\n", f"owner: {agent}\n", 1)
        card_path.write_text(txt, encoding="utf-8")

    _mark_claimed(pub_ep / "_cns" / "work" / "S1-01.md", "agent-pub")
    _mark_claimed(pub_ep / "_cns" / "work" / "S1-02.md", "agent-rp-aud")
    _mark_claimed(pub_ep / "_cns" / "work" / "S1-03.md", "agent-lp")
    _mark_claimed(pub_ep / "_cns" / "work" / "S1-04.md", "agent-ma")
    _mark_claimed(pub_ep / "_cns" / "work" / "S1-05.md", "agent-mb")
    _mark_claimed(repo / "specs" / "EPIC_002_PRIV" / "_cns" / "work" / "S1-01.md", "agent-lp-ep")

    # Add a mount:client_a decision inside a mount:client_a epic
    ma_ep = repo / "specs" / "EPIC_004_MA"
    (ma_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ma_ep / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_004_MA\ntitle: "Mount A Epic"\nstatus: active\nscope_id: "mount:client_a"\n---\n\n# EPIC_004_MA\n',
        encoding="utf-8",
    )
    (ma_ep / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## D-20261218-60 — MOUNT_A_DECISION_TOK\n\n"
        "- **date/time (ET):** 2026-12-18 11:30\n"
        "- **by:** owner\n"
        "- **decision:** Mount A scoped decision.\n"
        "- **verbatim:** none recorded\n"
        "- **rationale:** Client A isolation.\n"
        "- **supersedes:** []\n"
        "- **amends:** []\n"
        "- **standing:** false\n"
        "- **source:** mount\n",
        encoding="utf-8",
    )
    return repo


def test_r2_p1_1_orchestrator_tick_and_worktree_gc_honor_allowed_scopes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_r2_p1_1_repo(tmp_path, name="r2_orch_gc")

    srv_pub = cns_mcp.CnsMcpServer(
        repo, profile="owner_readonly", agent="tester", allowed_scopes=("public",)
    )
    srv_rp = cns_mcp.CnsMcpServer(
        repo, profile="owner_readonly", agent="tester", allowed_scopes=("public", "repo_private")
    )

    # cns_orchestrator_tick: exclude_private=False MUST NOT bypass restricted allowed_scopes
    for blocked_ep in ("EPIC_002_PRIV", "EPIC_003_RP", "EPIC_004_MA"):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_orchestrator_tick(
                srv_pub, {"epic": blocked_ep, "exclude_private": False}
            )
    for blocked_ep in ("EPIC_002_PRIV", "EPIC_004_MA"):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_orchestrator_tick(
                srv_rp, {"epic": blocked_ep, "exclude_private": False}
            )
    # repo_private epic IS allowed for ("public", "repo_private")
    tick_rp = cns_mcp._tool_orchestrator_tick(
        srv_rp, {"epic": "EPIC_003_RP", "exclude_private": False}
    )
    assert isinstance(tick_rp, dict)

    # Unscoped tick redacts private epic references when allowed_scopes=("public",)
    seen_filter_flags: list[bool] = []
    orig_filter = cns_mcp.streams_mod.filter_orchestrator_for_private

    def _spy_filter(rr: Any, res: Any, **kw: Any) -> Any:
        seen_filter_flags.append(bool(kw.get("exclude_private")))
        return orig_filter(rr, res, **kw)

    monkeypatch.setattr(cns_mcp.streams_mod, "filter_orchestrator_for_private", _spy_filter)
    cns_mcp._tool_orchestrator_tick(srv_pub, {"exclude_private": False})
    assert seen_filter_flags == [True]

    # cns_worktree_gc: redacts invisible scopes even when {"exclude_private": False}
    fake_gc = {
        "dry_run": True,
        "eligible": [
            {
                "path": str(repo / "wt-lp"),
                "branch": "feat/lp-secret",
                "bound_card": "EPIC_002_PRIV/S1-01",
                "reason": "active_card:EPIC_002_PRIV/S1-01:in_progress",
            },
            {
                "path": str(repo / "wt-rp"),
                "branch": "feat/rp-team",
                "bound_card": "EPIC_003_RP/S1-01",
                "reason": "active_card:EPIC_003_RP/S1-01:in_progress",
            },
            {
                "path": str(repo / "wt-ma"),
                "branch": "feat/ma-client",
                "bound_card": "EPIC_001_AUD/S1-04",
                "reason": "active_card:EPIC_001_AUD/S1-04:in_progress",
            },
            {
                "path": str(repo / "wt-pub"),
                "branch": "feat/pub-ok",
                "bound_card": "EPIC_001_AUD/S1-01",
                "reason": "active_card:EPIC_001_AUD/S1-01:in_progress",
            },
        ],
        "removed": [],
        "skipped": [],
    }
    monkeypatch.setattr(cns_mcp.cns_worktree, "gc_worktrees", lambda *a, **kw: fake_gc)
    monkeypatch.setattr(cns_mcp.cns_worktree, "discover_worktrees", lambda *a, **kw: [])

    gc_pub = cns_mcp._tool_worktree_gc(srv_pub, {"exclude_private": False})
    gc_pub_txt = json.dumps(gc_pub)
    assert "feat/pub-ok" in gc_pub_txt
    assert "feat/lp-secret" not in gc_pub_txt
    assert "feat/rp-team" not in gc_pub_txt
    assert "feat/ma-client" not in gc_pub_txt
    assert "EPIC_002_PRIV" not in gc_pub_txt
    assert "EPIC_003_RP" not in gc_pub_txt
    assert "S1-04" not in gc_pub_txt

    gc_rp = cns_mcp._tool_worktree_gc(srv_rp, {"exclude_private": False})
    gc_rp_txt = json.dumps(gc_rp)
    assert "feat/pub-ok" in gc_rp_txt
    assert "feat/rp-team" in gc_rp_txt
    assert "feat/lp-secret" not in gc_rp_txt
    assert "feat/ma-client" not in gc_rp_txt


def test_r2_p1_1_dirty_diff_usage_show_and_lifecycle_privacy_enforce_scopes(tmp_path: Path) -> None:
    repo = _make_r2_p1_1_repo(tmp_path, name="r2_tools_scopes")
    srv_pub = cns_mcp.CnsMcpServer(
        repo, profile="core", agent="tester", allowed_scopes=("public",)
    )
    srv_rp = cns_mcp.CnsMcpServer(
        repo, profile="core", agent="tester", allowed_scopes=("public", "repo_private")
    )

    # 1. cns_get_card_dirty_diff
    for ep_id, cid in (
        ("EPIC_001_AUD", "S1-02"),  # repo_private
        ("EPIC_001_AUD", "S1-03"),  # local_private
        ("EPIC_001_AUD", "S1-04"),  # mount:client_a
        ("EPIC_002_PRIV", "S1-01"),  # local_private epic
        ("EPIC_003_RP", "S1-01"),  # repo_private epic
    ):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_get_card_dirty_diff(
                srv_pub, {"epic": ep_id, "card_id": cid, "exclude_private": False}
            )
    for ep_id, cid in (
        ("EPIC_001_AUD", "S1-03"),  # local_private
        ("EPIC_001_AUD", "S1-04"),  # mount:client_a
        ("EPIC_002_PRIV", "S1-01"),  # local_private epic
    ):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_get_card_dirty_diff(
                srv_rp, {"epic": ep_id, "card_id": cid, "exclude_private": False}
            )
    # Allowed for ("public", "repo_private")
    dd_rp = cns_mcp._tool_get_card_dirty_diff(
        srv_rp, {"epic": "EPIC_001_AUD", "card_id": "S1-02", "exclude_private": False}
    )
    assert dd_rp["card_id"] == "S1-02"

    # 2. cns_usage_show (epic and card_id)
    for blocked_ep in ("EPIC_002_PRIV", "EPIC_003_RP", "EPIC_004_MA"):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_usage_show(srv_pub, {"epic": blocked_ep, "exclude_private": False})
    for ep_id, cid in (
        ("EPIC_001_AUD", "S1-02"),
        ("EPIC_001_AUD", "S1-03"),
        ("EPIC_001_AUD", "S1-04"),
    ):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_usage_show(
                srv_pub, {"epic": ep_id, "card_id": cid, "exclude_private": False}
            )
    for ep_id, cid in (
        ("EPIC_001_AUD", "S1-03"),
        ("EPIC_001_AUD", "S1-04"),
        ("EPIC_002_PRIV", "S1-01"),
    ):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._tool_usage_show(
                srv_rp, {"epic": ep_id, "card_id": cid, "exclude_private": False}
            )
    usage_rp = cns_mcp._tool_usage_show(
        srv_rp, {"epic": "EPIC_003_RP", "card_id": "S1-01", "exclude_private": False}
    )
    assert "card_budget" in usage_rp

    # 3. _enforce_card_lifecycle_privacy (guards cns_card_status/archive/unarchive/trash/restore)
    ep_aud = epic.load_epic(repo / "specs" / "EPIC_001_AUD")
    ep_priv = epic.load_epic(repo / "specs" / "EPIC_002_PRIV")
    ep_rp = epic.load_epic(repo / "specs" / "EPIC_003_RP")

    for ep_obj, cid in (
        (ep_aud, "S1-02"),
        (ep_aud, "S1-03"),
        (ep_aud, "S1-04"),
        (ep_priv, "S1-01"),
        (ep_rp, "S1-01"),
    ):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._enforce_card_lifecycle_privacy(
                srv_pub, ep_obj, cid, {"exclude_private": False}
            )
    for ep_obj, cid in (
        (ep_aud, "S1-03"),
        (ep_aud, "S1-04"),
        (ep_priv, "S1-01"),
    ):
        with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
            cns_mcp._enforce_card_lifecycle_privacy(
                srv_rp, ep_obj, cid, {"exclude_private": False}
            )
    # Allowed: public & repo_private for srv_rp
    cns_mcp._enforce_card_lifecycle_privacy(srv_rp, ep_aud, "S1-01", {"exclude_private": False})
    cns_mcp._enforce_card_lifecycle_privacy(srv_rp, ep_aud, "S1-02", {"exclude_private": False})
    cns_mcp._enforce_card_lifecycle_privacy(srv_rp, ep_rp, "S1-01", {"exclude_private": False})

    # cns_card_status refuses to mutate local_private card for ("public", "repo_private")
    with pytest.raises(cns_mcp.cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_card_status(
            srv_rp,
            {
                "epic": "EPIC_001_AUD",
                "card_id": "S1-03",
                "status": "blocked",
                "note": "should fail",
                "exclude_private": False,
            },
        )


def test_r2_p1_1_resources_honor_exact_viewer_across_scopes(tmp_path: Path) -> None:
    repo = _make_r2_p1_1_repo(tmp_path, name="r2_resources_scopes")

    srv_pub = cns_mcp.CnsMcpServer(
        repo, profile="owner_readonly", agent="tester", allowed_scopes=("public",)
    )
    srv_rp = cns_mcp.CnsMcpServer(
        repo, profile="owner_readonly", agent="tester", allowed_scopes=("public", "repo_private")
    )
    srv_ma_lp = cns_mcp.CnsMcpServer(
        repo,
        profile="owner_readonly",
        agent="tester",
        allowed_scopes=("mount:client_a", "local_private"),
    )
    srv_ma_lp.viewer = cns_storage.ViewerContext.create(  # type: ignore[attr-defined]
        visible=frozenset({"public", "repo_private", "local_private", "mount:client_a", "mount:client_b"})
    )

    def _read(srv: Any, uri: str) -> str:
        return srv._handle_resources_read({"uri": uri, "exclude_private": False})["contents"][0]["text"]

    # 1. cns://decisions
    dec_pub = _read(srv_pub, "cns://decisions")
    assert "PUB_DECISION_TOK" in dec_pub
    assert "REPO_PRIV_DECISION_TOK" not in dec_pub
    assert "LOCAL_PRIV_DECISION_TOK" not in dec_pub
    assert "MOUNT_A_DECISION_TOK" not in dec_pub

    dec_rp = _read(srv_rp, "cns://decisions")
    assert "PUB_DECISION_TOK" in dec_rp
    assert "REPO_PRIV_DECISION_TOK" in dec_rp
    assert "LOCAL_PRIV_DECISION_TOK" not in dec_rp
    assert "MOUNT_A_DECISION_TOK" not in dec_rp

    dec_ma_lp = _read(srv_ma_lp, "cns://decisions")
    assert "PUB_DECISION_TOK" not in dec_ma_lp
    assert "REPO_PRIV_DECISION_TOK" not in dec_ma_lp
    assert "LOCAL_PRIV_DECISION_TOK" in dec_ma_lp
    assert "MOUNT_A_DECISION_TOK" in dec_ma_lp

    # 2. cns://proof-packets
    pp_pub = _read(srv_pub, "cns://proof-packets")
    assert "Public Card" in pp_pub
    assert "Repo Private Card" not in pp_pub
    assert "REPO_PRIV_EPIC_CARD_TOK" not in pp_pub
    assert "Local Private Card" not in pp_pub
    assert "LOCAL_PRIV_EPIC_CARD_TOK" not in pp_pub
    assert "Mount A Card" not in pp_pub
    assert "Mount B Card" not in pp_pub

    pp_rp = _read(srv_rp, "cns://proof-packets")
    assert "Public Card" in pp_rp
    assert "Repo Private Card" in pp_rp
    assert "REPO_PRIV_EPIC_CARD_TOK" in pp_rp
    assert "Local Private Card" not in pp_rp
    assert "LOCAL_PRIV_EPIC_CARD_TOK" not in pp_rp
    assert "Mount A Card" not in pp_rp
    assert "Mount B Card" not in pp_rp

    pp_ma_lp = _read(srv_ma_lp, "cns://proof-packets")
    pp_ma_lp_obj = json.loads(pp_ma_lp)
    pp_ma_lp_ids = {(c["epic"], c["id"]) for c in pp_ma_lp_obj["cards"]}
    assert "Public Card" not in pp_ma_lp
    assert "Repo Private Card" not in pp_ma_lp
    assert "REPO_PRIV_EPIC_CARD_TOK" not in pp_ma_lp
    # cns_proof.compute_proof_readiness_snapshot(viewer=eff_viewer) honors exact mount:*
    # clearance: mount:client_a (S1-04) and local_private (S1-03, redacted private epic S1-01)
    # are included, while public, repo_private, and mount:client_b (S1-05) stay excluded.
    assert ("EPIC_001_AUD", "S1-01") not in pp_ma_lp_ids
    assert ("EPIC_001_AUD", "S1-02") not in pp_ma_lp_ids
    assert ("EPIC_001_AUD", "S1-03") in pp_ma_lp_ids
    assert ("EPIC_001_AUD", "S1-04") in pp_ma_lp_ids
    assert ("EPIC_001_AUD", "S1-05") not in pp_ma_lp_ids
    assert ("EPIC_003_RP", "S1-01") not in pp_ma_lp_ids
    assert ("[REDACTED PRIVATE EPIC]", "S1-01") in pp_ma_lp_ids
    assert pp_ma_lp_obj["total_cards"] == 3

    # 3. cns://active-scope
    as_pub = _read(srv_pub, "cns://active-scope")
    assert "PUBLIC_CARD_TOK" in as_pub or "Public Card" in as_pub
    assert "Repo Private Card" not in as_pub
    assert "REPO_PRIV_EPIC_CARD_TOK" not in as_pub
    assert "Local Private Card" not in as_pub
    assert "LOCAL_PRIV_EPIC_CARD_TOK" not in as_pub
    assert "Mount A Card" not in as_pub
    assert "Mount B Card" not in as_pub

    as_rp = _read(srv_rp, "cns://active-scope")
    assert "Public Card" in as_rp
    assert "Repo Private Card" in as_rp
    assert "REPO_PRIV_EPIC_CARD_TOK" in as_rp
    assert "Local Private Card" not in as_rp
    assert "LOCAL_PRIV_EPIC_CARD_TOK" not in as_rp
    assert "Mount A Card" not in as_rp
    assert "Mount B Card" not in as_rp

    as_ma_lp = _read(srv_ma_lp, "cns://active-scope")
    assert "Public Card" not in as_ma_lp
    assert "Repo Private Card" not in as_ma_lp
    assert "REPO_PRIV_EPIC_CARD_TOK" not in as_ma_lp
    assert "Mount A Card" in as_ma_lp
    assert "Mount B Card" not in as_ma_lp
    assert "Local Private Card" in as_ma_lp
    assert "LOCAL_PRIV_EPIC_CARD_TOK" in as_ma_lp

    # 4. Backwards compatibility: direct call with exclude_private_requested=True (viewer=None)
    for fn in (
        cns_mcp._read_resource_decisions,
        cns_mcp._read_resource_proof_packets,
        cns_mcp._read_resource_active_scope,
    ):
        legacy_out = json.dumps(fn(srv_rp, exclude_private_requested=True))
        assert "REPO_PRIV_DECISION_TOK" not in legacy_out
        assert "REPO_PRIV_EPIC_CARD_TOK" not in legacy_out
        assert "LOCAL_PRIV_DECISION_TOK" not in legacy_out
        assert "LOCAL_PRIV_EPIC_CARD_TOK" not in legacy_out
        assert "Mount A Card" not in legacy_out


# ---------------------------------------------------------------------------
# G4 regressions: Findings #2 (sentinels), #3 (follow-ons), #7 (meta.storage)
# ---------------------------------------------------------------------------


def _make_clean_public_repo(tmp_path: Path, name: str = "clean_pub") -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: clean-pub\n"
        "streams:\n"
        "  - id: epics\n"
        "    title: Public Epics\n"
        "    kind: epics_dir\n"
        "    path: specs\n",
        encoding="utf-8",
    )
    ep = repo / "specs" / "EPIC_001_PUB"
    (ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_001_PUB\ntitle: \"Public Epic\"\nstatus: active\nvisibility: public\n---\n\n# EPIC_001_PUB\n",
        encoding="utf-8",
    )
    (ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: \"Public Task\"\nkind: task\nstage: S1\nstatus: todo\n---\n\nBody.\n",
        encoding="utf-8",
    )
    return repo


def _invoke_site_post(
    server: Any,
    path: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    body_bytes = json.dumps(payload).encode("utf-8")
    raw_lines = [
        f"POST {path} HTTP/1.1",
        "Host: 127.0.0.1:8765",
        "Content-Type: application/json",
        f"Content-Length: {len(body_bytes)}",
    ]
    for k, v in (headers or {}).items():
        raw_lines.append(f"{k}: {v}")
    raw_req = ("\r\n".join(raw_lines) + "\r\n\r\n").encode("latin-1") + body_bytes

    class _MemSock:
        def __init__(self, data: bytes) -> None:
            self._rfile = io.BytesIO(data)
            self._wfile = io.BytesIO()

        def makefile(self, mode: str, *args: Any, **kwargs: Any) -> io.BytesIO:
            if "r" in mode:
                return self._rfile
            return self._wfile

        def sendall(self, data: bytes) -> None:
            self._wfile.write(data)

        def close(self) -> None:
            pass

    sock = _MemSock(raw_req)
    server.RequestHandlerClass(sock, ("127.0.0.1", 54321), server)
    raw_resp = sock._wfile.getvalue()
    head_bytes, _, resp_body = raw_resp.partition(b"\r\n\r\n")
    head_lines = head_bytes.decode("latin-1").split("\r\n")
    status = int(head_lines[0].split(" ", 2)[1])
    msg = email.message.Message()
    for line in head_lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            msg[k.strip()] = v.strip()
    hdrs = {k.lower(): v for k, v in msg.items()}
    return status, hdrs, resp_body


def test_g4_scoped_sentinels_check_snapshot_site_and_mcp(tmp_path: Path) -> None:
    """Finding #2: scoped sentinels resolve for cleared callers and never leak to uncleared callers."""
    import cns_sentinel

    repo = _make_clean_public_repo(tmp_path, name="g4_sent_repo")
    # Public, repo_private, local_private, and mount:alpha sentinels (note: zero private epics in repo!)
    cns_sentinel.set_sentinel(repo, "pub-ready", status="READY", head_sha="a" * 40, notes="PUBLIC_SENT_TOK")
    cns_sentinel.set_sentinel(
        repo, "rp-ready", status="READY", head_sha="b" * 40, notes="REPO_PRIV_SENT_TOK", scope_id="repo_private"
    )
    cns_sentinel.set_sentinel(
        repo, "lp-ready", status="READY", head_sha="c" * 40, notes="LOCAL_PRIV_SENT_TOK", scope_id="local_private"
    )
    cns_sentinel.set_sentinel(
        repo, "ma-ready", status="READY", head_sha="d" * 40, notes="MOUNT_ALPHA_SENT_TOK", scope_id="mount:alpha"
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_local = cns_storage.ViewerContext.local_cli()
    v_alpha = cns_storage.ViewerContext.create("alpha", visible=frozenset({"public", "mount:alpha"}))
    reg = cns_storage.StoreRegistry.for_repo(repo)
    prov = reg.get_provider(cns_storage.DEFAULT_MOUNT)

    # 1. check_sentinel honors viewer + scope_id + store (fail-closed -> MISSING)
    assert cns_sentinel.check_sentinel(repo, "lp-ready", viewer=v_local)["status"] == "READY"
    assert cns_sentinel.check_sentinel(repo, "lp-ready", viewer=v_local, scope_id="local_private")["exit_code"] == 0
    assert cns_sentinel.check_sentinel(repo, "lp-ready", viewer=v_pub)["status"] == "MISSING"
    assert cns_sentinel.check_sentinel(repo, "lp-ready", viewer=v_pub, scope_id="local_private")["exit_code"] == 2
    assert cns_sentinel.check_sentinel(repo, "lp-ready", viewer=v_alpha)["status"] == "MISSING"
    assert cns_sentinel.check_sentinel(repo, "ma-ready", viewer=v_alpha)["status"] == "READY"
    assert cns_sentinel.check_sentinel(repo, "ma-ready", viewer=v_alpha, scope_id="mount:alpha", store=prov)["status"] == "READY"
    assert cns_sentinel.check_sentinel(repo, "ma-ready", viewer=v_pub, scope_id="mount:alpha", store=prov)["status"] == "MISSING"

    # 2. filter_sentinels_for_private ALWAYS enforces item scope_id even when repo has zero private epics
    mixed = [
        {"slug": "pub-ready", "status": "READY"},
        {"slug": "lp-ready", "status": "READY", "scope_id": "local_private"},
        {"slug": "ma-ready", "status": "READY", "scope_id": "mount:alpha"},
    ]
    assert [s["slug"] for s in streams.filter_sentinels_for_private(repo, mixed, viewer=v_pub)] == ["pub-ready"]
    assert [s["slug"] for s in streams.filter_sentinels_for_private(repo, mixed, viewer=v_alpha)] == [
        "pub-ready",
        "ma-ready",
    ]
    assert [s["slug"] for s in streams.filter_sentinels_for_private(repo, mixed, viewer=v_local)] == [
        "pub-ready",
        "lp-ready",
    ]

    # 3. collect_repo_snapshot passes eff_viewer into list_sentinels + filter_sentinels_for_private
    s_pub = streams.collect_repo_snapshot(repo, viewer=v_pub, epic_mod=epic, include_post_upgrade_notice=False)
    s_alpha = streams.collect_repo_snapshot(repo, viewer=v_alpha, epic_mod=epic, include_post_upgrade_notice=False)
    s_local = streams.collect_repo_snapshot(repo, viewer=v_local, epic_mod=epic, include_post_upgrade_notice=False)
    assert [s["slug"] for s in s_pub["sentinels"]] == ["pub-ready"]
    assert {s["slug"] for s in s_alpha["sentinels"]} == {"pub-ready", "ma-ready"}
    assert {s["slug"] for s in s_local["sentinels"]} == {"pub-ready", "rp-ready", "lp-ready"}
    assert "LOCAL_PRIV_SENT_TOK" not in json.dumps(s_alpha["sentinels"])
    assert "MOUNT_ALPHA_SENT_TOK" not in json.dumps(s_pub["sentinels"])

    # 4. GET /api/sentinels emits Vary and enforces viewer clearance
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic,
    )
    next(iter(srv.cns_repo_registry.values())).viewer = cns_storage.ViewerContext.create(  # type: ignore[attr-defined]
        "all", visible=frozenset({"public", "repo_private", "local_private", "mount:alpha"})
    )
    try:
        st_p, h_p, b_p = _invoke_site_handler(srv, "GET", "/api/sentinels", headers={"X-CNS-Scopes": "public"})
        assert st_p == 200
        assert "authorization" in h_p.get("vary", "").lower()
        assert "x-cns-scopes" in h_p.get("vary", "").lower()
        assert [s["slug"] for s in json.loads(b_p)["sentinels"]] == ["pub-ready"]

        st_a, h_a, b_a = _invoke_site_handler(srv, "GET", "/api/sentinels", headers={"X-CNS-Scopes": "public,mount:alpha"})
        assert st_a == 200
        assert "x-cns-scopes" in h_a.get("vary", "").lower()
        assert {s["slug"] for s in json.loads(b_a)["sentinels"]} == {"pub-ready", "ma-ready"}
        assert "LOCAL_PRIV_SENT_TOK" not in b_a.decode("utf-8")
    finally:
        srv.server_close()

    # 5. MCP cns_sentinel_check (list + single) honors server.viewer ∩ allowed_scopes
    v_all = cns_storage.ViewerContext.create(
        "all", visible=frozenset({"public", "repo_private", "local_private", "mount:alpha"})
    )
    mcp_alpha = cns_mcp.CnsMcpServer(
        repo_root=repo,
        profile="full",
        viewer=v_all,
        allowed_scopes=frozenset({"public", "mount:alpha"}),
    )
    list_res = cns_mcp._tool_sentinel_check(mcp_alpha, {})
    assert {s["slug"] for s in list_res["sentinels"]} == {"pub-ready", "ma-ready"}
    assert "LOCAL_PRIV_SENT_TOK" not in json.dumps(list_res)
    assert cns_mcp._tool_sentinel_check(mcp_alpha, {"slug": "ma-ready"})["status"] == "READY"
    assert cns_mcp._tool_sentinel_check(mcp_alpha, {"slug": "lp-ready"})["status"] == "MISSING"


def test_g4_followons_honor_exact_allowed_scopes_mcp_and_site(tmp_path: Path) -> None:
    """Finding #3: MCP & Dashboard follow-on endpoints enforce exact allowed_scopes."""
    import cns_followon
    import cns_privacy

    repo = _make_clean_public_repo(tmp_path, name="g4_fo_repo")
    fo_pub = cns_followon.add_followon(repo, kind="explicit", title="PUB_FO_TOK")["followon"]
    fo_lp = cns_followon.add_followon(
        repo, kind="explicit", title="LP_FO_TOK", visibility="local_private", scope_id="local_private"
    )["followon"]
    fo_ma = cns_followon.add_followon(
        repo, kind="explicit", title="MA_FO_TOK", visibility="local_private", scope_id="mount:alpha"
    )["followon"]
    fo_lp_inline = cns_followon.add_followon(
        repo, kind="explicit", title="LP_INLINE_FO_TOK", visibility="local_private"
    )["followon"]

    v_alpha = cns_storage.ViewerContext.create("alpha", visible=frozenset({"public", "mount:alpha"}))
    # Direct cns_followon helpers honor viewer=
    assert cns_followon.count_open_followons(repo, viewer=v_alpha)["total"] == 2
    sum_alpha = cns_followon.summarize_followons(repo, viewer=v_alpha, fence_untrusted=False)
    assert {it["id"] for it in sum_alpha["items"]} == {fo_pub["id"], fo_ma["id"]}
    with pytest.raises(cns_followon.FollowOnValidationError):
        cns_followon.resolve_followon(repo, fo_lp["id"], action="done", by="alpha", viewer=v_alpha)

    # MCP server with viewer=all ∩ allowed_scopes=["public", "mount:alpha"]
    v_all = cns_storage.ViewerContext.create(
        "all", visible=frozenset({"public", "repo_private", "local_private", "mount:alpha"})
    )
    mcp_alpha = cns_mcp.CnsMcpServer(
        repo_root=repo,
        profile="full",
        viewer=v_all,
        allowed_scopes=frozenset({"public", "mount:alpha"}),
    )
    list_res = cns_mcp._tool_followon_list(mcp_alpha, {"status": "open"})
    assert {it["id"] for it in list_res["items"]} == {fo_pub["id"], fo_ma["id"]}
    assert list_res["open_counts"]["total"] == 2
    blob = json.dumps(list_res)
    assert "LP_FO_TOK" not in blob and "LP_INLINE_FO_TOK" not in blob and "MA_FO_TOK" in blob

    # Cannot add into uncleared local_private scope, CAN add into mount:alpha
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_followon_add(mcp_alpha, {"kind": "explicit", "title": "Blocked LP", "scope_id": "local_private"})
    added_ma = cns_mcp._tool_followon_add(
        mcp_alpha, {"kind": "explicit", "title": "MA_ADDED_TOK", "scope_id": "mount:alpha"}
    )
    assert added_ma["ok"] is True

    # Cannot resolve local_private follow-ons; CAN resolve mount:alpha follow-on
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_followon_resolve(mcp_alpha, {"followon_id": fo_lp["id"], "action": "done", "by": "alpha"})
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_followon_resolve(mcp_alpha, {"followon_id": fo_lp_inline["id"], "action": "done", "by": "alpha"})
    res_ma = cns_mcp._tool_followon_resolve(mcp_alpha, {"followon_id": fo_ma["id"], "action": "done", "by": "alpha"})
    assert res_ma["ok"] is True and res_ma["followon"]["status"] == "done"

    # Default viewer=None with allowed_scopes=["public", "repo_private"] hides local_private AND never mints mount:alpha
    mcp_rp = cns_mcp.CnsMcpServer(
        repo_root=repo,
        profile="full",
        allowed_scopes=frozenset({"public", "repo_private"}),
    )
    rp_list = cns_mcp._tool_followon_list(mcp_rp, {"status": "open"})
    assert {it["id"] for it in rp_list["items"]} == {fo_pub["id"]}
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_followon_resolve(mcp_rp, {"followon_id": fo_lp["id"], "action": "done", "by": "rp"})

    # Dashboard GET /api/followons & POST /api/followons/resolve + /add honor X-CNS-Scopes
    fo_ma2 = cns_followon.add_followon(
        repo, kind="explicit", title="MA_FO2_TOK", visibility="local_private", scope_id="mount:alpha"
    )["followon"]
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=True,
        epic_mod=epic,
    )
    next(iter(srv.cns_repo_registry.values())).viewer = v_all  # type: ignore[attr-defined]
    try:
        st_g, h_g, b_g = _invoke_site_handler(
            srv, "GET", "/api/followons?status=open", headers={"X-CNS-Scopes": "public,mount:alpha"}
        )
        assert st_g == 200
        assert "x-cns-scopes" in h_g.get("vary", "").lower()
        got = json.loads(b_g)
        got_ids = {it["id"] for it in got["items"]}
        assert fo_ma2["id"] in got_ids and fo_pub["id"] in got_ids
        assert fo_lp["id"] not in got_ids and fo_lp_inline["id"] not in got_ids
        assert "LP_FO_TOK" not in b_g.decode("utf-8")

        csrf = srv.cns_csrf_token  # type: ignore[attr-defined]
        st_add_deny, _h, b_add_deny = _invoke_site_post(
            srv,
            "/api/followons/add",
            {"kind": "explicit", "title": "Deny LP", "scope_id": "local_private"},
            headers={"X-SwarmCNS-CSRF": csrf, "X-CNS-Scopes": "public,mount:alpha"},
        )
        assert st_add_deny == 403
        assert json.loads(b_add_deny)["error"] == "scope_forbidden"

        st_res_deny, _h, b_res_deny = _invoke_site_post(
            srv,
            "/api/followons/resolve",
            {"followon_id": fo_lp["id"], "action": "done"},
            headers={"X-SwarmCNS-CSRF": csrf, "X-CNS-Scopes": "public,mount:alpha"},
        )
        assert st_res_deny == 400
        assert json.loads(b_res_deny)["error"] == "followon_resolve_failed"

        st_res_ok, _h, b_ok = _invoke_site_post(
            srv,
            "/api/followons/resolve",
            {"followon_id": fo_ma2["id"], "action": "done"},
            headers={"X-SwarmCNS-CSRF": csrf, "X-CNS-Scopes": "public,mount:alpha"},
        )
        assert st_res_ok == 200 and json.loads(b_ok)["followon"]["status"] == "done"
    finally:
        srv.server_close()


def test_g4_snapshot_emits_meta_storage_and_visible_scopes(tmp_path: Path) -> None:
    """Finding #7: collect_repo_snapshot emits meta['storage'] alongside meta['visible_scopes']."""
    repo = _make_clean_public_repo(tmp_path, name="g4_storage_meta")
    v_alpha = cns_storage.ViewerContext.create("alpha", visible=frozenset({"public", "mount:alpha"}))
    snap = streams.collect_repo_snapshot(repo, viewer=v_alpha, epic_mod=epic, include_post_upgrade_notice=False)
    meta = snap["meta"]
    assert meta["visible_scopes"] == ["mount:alpha", "public"]
    assert isinstance(meta.get("storage"), dict)
    assert meta["storage"]["backend_id"] == cns_storage.DEFAULT_BACKEND
    assert meta["storage"]["mount_id"] == cns_storage.DEFAULT_MOUNT
    assert int(meta["storage"]["mount_count"]) >= 1

