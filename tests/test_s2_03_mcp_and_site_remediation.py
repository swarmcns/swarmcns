"""Regression tests for S2-03 Slice 4: MCP, HTTP MCP, Dashboard Site & Control remediation."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
for _p in (ROOT, FRAMEWORK):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_chain  # noqa: E402
import cns_control  # noqa: E402
import cns_human_wait  # noqa: E402
import cns_mcp  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


def _write_card(
    ep_dir: Path,
    card_id: str,
    title: str,
    *,
    stage: str = "S1",
    status: str = "todo",
    visibility: str | None = None,
    private: bool = False,
    scope_id: str | None = None,
    body: str = "",
) -> Path:
    work = ep_dir / "_cns" / "work"
    work.mkdir(parents=True, exist_ok=True)
    lines = [
        "---",
        f"id: {card_id}",
        f'title: "{title}"',
        "kind: task",
        f"stage: {stage}",
        f"status: {status}",
        "owner: null",
        "depends_on: []",
        "decisions: []",
        "spec: []",
        "evidence: []",
        'created: "2026-12-18"',
        "created_by: owner",
        'updated: "2026-12-18"',
    ]
    if visibility:
        lines.append(f"visibility: {visibility}")
    if private:
        lines.append("private: true")
    if scope_id:
        lines.append(f"scope_id: {scope_id}")
    lines.extend(["---", "", f"# {card_id}", "", body or f"{title} body.", ""])
    p = work / f"{card_id}.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _make_tri_scope_repo(tmp_path: Path, name: str = "tri_repo") -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\ninternal/private/\n", encoding="utf-8")
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: tri-test\n"
        "storage:\n"
        "  mounts:\n"
        "    vault:\n"
        "      backend: git_plain\n"
        "      path: vault\n"
        "      default_scope: mount:vault\n"
        "streams:\n"
        "  - id: epics\n"
        "    title: Public Epics\n"
        "    kind: epics_dir\n"
        "    path: specs\n"
        "  - id: private_epics\n"
        "    title: Private Epics\n"
        "    kind: epics_dir\n"
        "    path: internal/private\n"
        "    private: true\n",
        encoding="utf-8",
    )

    pub_ep = repo / "specs" / "EPIC_001_PUB"
    (pub_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (pub_ep / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_001_PUB\ntitle: "Public Epic"\nstatus: active\nvisibility: public\n---\n\n# EPIC_001_PUB\n',
        encoding="utf-8",
    )
    _write_card(pub_ep, "S1-01", "PUBLIC_CARD_ALPHA", visibility="public", body="PUBLIC_SEARCH_TERM")

    repo_priv_ep = repo / "specs" / "EPIC_002_RPR"
    (repo_priv_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (repo_priv_ep / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_002_RPR\ntitle: "Repo Private Epic"\nstatus: active\nvisibility: repo_private\n---\n\n# EPIC_002_RPR\n',
        encoding="utf-8",
    )
    _write_card(
        repo_priv_ep,
        "S1-01",
        "REPO_PRIVATE_SECRET_BETA",
        visibility="repo_private",
        scope_id="repo_private",
        body="REPO_PRIVATE_BODY_BETA",
    )

    loc_priv_ep = repo / "internal" / "private" / "EPIC_003_LPR"
    (loc_priv_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (loc_priv_ep / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_003_LPR\ntitle: "Local Private Epic"\nstatus: active\nvisibility: local_private\nprivate: true\n---\n\n# EPIC_003_LPR\n',
        encoding="utf-8",
    )
    _write_card(
        loc_priv_ep,
        "S1-01",
        "LOCAL_PRIVATE_SECRET_GAMMA",
        visibility="local_private",
        private=True,
        scope_id="local_private",
        body="LOCAL_PRIVATE_BODY_GAMMA PUBLIC_SEARCH_TERM",
    )
    return repo


def _call_mcp(server: Any, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    resp = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    )
    res = resp["result"]
    payload = json.loads(res["content"][0]["text"])
    return bool(res.get("isError")), payload


def _invoke_site(
    server: Any,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    raw_lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1:8765"]
    for k, v in (headers or {}).items():
        raw_lines.append(f"{k}: {v}")
    raw_req = ("\r\n".join(raw_lines) + "\r\n\r\n").encode("latin-1")

    class _MemSock:
        def __init__(self, data: bytes) -> None:
            self._rfile = io.BytesIO(data)
            self._wfile = io.BytesIO()

        def makefile(self, mode: str, *args: Any, **kwargs: Any) -> io.BytesIO:
            return self._rfile if "r" in mode else self._wfile

        def sendall(self, data: bytes) -> None:
            self._wfile.write(data)

        def close(self) -> None:
            return

    sock = _MemSock(raw_req)
    server.RequestHandlerClass(sock, ("127.0.0.1", 54321), server)
    head_bytes, sep, body = sock._wfile.getvalue().partition(b"\r\n\r\n")
    assert sep
    lines = head_bytes.decode("latin-1").split("\r\n")
    status_code = int(lines[0].split()[1])
    hdr_map: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            hk, hv = line.split(":", 1)
            hdr_map[hk.strip().lower()] = hv.strip()
    return status_code, hdr_map, body


# ---------------------------------------------------------------------------
# 1. MCP tool counts, empty scopes fail-closed, isolated mount:* ceiling
# ---------------------------------------------------------------------------


def test_mcp_tool_counts_empty_scopes_and_mount_scope_ceiling(tmp_path: Path) -> None:
    repo = _make_tri_scope_repo(tmp_path, "mcp_counts")
    expected = {
        "readonly": 47,
        "owner_readonly": 47,
        "inbox_only": 2,
        "cloud_worker": 14,
        "core": 20,
        "cos": 88,
        "full": 90,
    }
    for prof, want in expected.items():
        srv = cns_mcp.CnsMcpServer(repo, profile=prof)
        listed = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        assert len(listed) == want, f"profile={prof} got {len(listed)}, expected {want}"

    # Empty/whitespace string scopes MUST fail closed to frozenset()
    full_srv = cns_mcp.CnsMcpServer(repo, profile="full")
    for blank in ("", "   ", "\t"):
        eff = full_srv.resolve_effective_viewer({"exclude_private": False, "scopes": blank})
        assert eff.visible == frozenset(), f"blank scopes {blank!r} leaked {eff.visible}"

    # Configured isolated mount:* token scopes are preserved when profile/non-multi-user permits
    mnt_srv = cns_mcp.CnsMcpServer(repo, profile="core", allowed_scopes=["public", "mount:vault"])
    eff_mnt = mnt_srv.resolve_effective_viewer({"exclude_private": False})
    assert eff_mnt.visible == frozenset({"public", "mount:vault"})

    # Unconfigured mount:* token scopes are NEVER minted from allowed_scopes alone
    unconf_mnt = cns_mcp.CnsMcpServer(repo, profile="core", allowed_scopes=["mount:unconfigured"])
    assert unconf_mnt.resolve_effective_viewer({"exclude_private": False}).visible == frozenset()

    # Still restricted under multi_user=True, readonly, or explicit exclude_private=True
    assert mnt_srv.resolve_effective_viewer({"exclude_private": False}, multi_user=True).visible == frozenset({"public"})
    assert mnt_srv.resolve_effective_viewer({"exclude_private": True}).visible == frozenset({"public"})
    ro_mnt = cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["public", "mount:vault"])
    assert ro_mnt.resolve_effective_viewer({"exclude_private": False}).visible == frozenset({"public"})

    # Binary exclude_private MUST be True when repo_private is missing even if local_private is present
    lp_only = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "local_private"])
    assert cns_mcp._resolve_binary_exclude_private(lp_only, {"exclude_private": False}) is True


# ---------------------------------------------------------------------------
# 2. All 16 previously unguarded epic/card MCP tools enforce eff_viewer
# ---------------------------------------------------------------------------


def test_mcp_all_epic_card_tools_enforce_allowed_scopes(tmp_path: Path) -> None:
    repo = _make_tri_scope_repo(tmp_path, "mcp_authz")
    pub_full = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"], agent="pub-agent")
    loc_only = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "local_private"], agent="lp-agent")

    blocked_calls = [
        ("cns_new_card", {"epic": "EPIC_003_LPR", "card_id": "S1-99", "title": "Sneak", "stage": "S1"}),
        ("cns_bug", {"epic": "EPIC_003_LPR", "title": "Sneak Bug"}),
        ("cns_comment", {"epic": "EPIC_003_LPR", "card_id": "S1-01", "message": "peek"}),
        ("cns_inbox_add", {"epic": "EPIC_003_LPR", "message": "inject"}),
        ("cns_inbox_ack", {"epic": "EPIC_003_LPR", "entry_id": "INB-01"}),
        ("cns_intake_resolve", {"card_id": "INB-20261218-999", "note": "close private"}),
        ("cns_intake_reply_draft", {"card_id": "S1-01", "epic": "EPIC_003_LPR", "summary": "draft"}),
        ("cns_promote_card", {"src_card_id": "S1-01", "from_epic": "internal/private/EPIC_003_LPR", "to_epic": "EPIC_001_PUB", "dry_run": True}),
        ("cns_checkpoint", {"epic": "EPIC_003_LPR"}),
        ("cns_claim", {"epic": "EPIC_003_LPR", "card_id": "S1-01"}),
        ("cns_release", {"epic": "EPIC_003_LPR", "card_id": "S1-01", "status": "done", "note": "sneak"}),
        ("cns_rewind_card", {"epic": "EPIC_003_LPR", "card_id": "S1-01"}),
        ("cns_request_human_permission", {"epic": "EPIC_003_LPR", "card_id": "S1-01", "awaiting_kind": "permission", "reason": "peek"}),
        ("cns_adjudicate_conflict", {"epic": "EPIC_003_LPR"}),
        ("cns_skeptic_audit", {"epic": "EPIC_003_LPR"}),
    ]
    for tool_name, tool_args in blocked_calls:
        is_err, payload = _call_mcp(pub_full, tool_name, tool_args)
        assert is_err is True, f"{tool_name} MUST deny public-only token on local_private epic"
        assert payload["error_type"] == "PrivacyPolicyError", f"{tool_name} returned {payload}"
        assert "LOCAL_PRIVATE_SECRET_GAMMA" not in json.dumps(payload)

    # Local-private-only token MUST be denied on repo_private epic too
    is_err_rp, payload_rp = _call_mcp(loc_only, "cns_claim", {"epic": "EPIC_002_RPR", "card_id": "S1-01"})
    assert is_err_rp is True and payload_rp["error_type"] == "PrivacyPolicyError"

    # Error URI & private path scrubbing for non-local_private viewers
    err_res = pub_full._error_tool_result(
        "ArtifactLockedError",
        "Artifact cns://git_plain/default/internal/private/EPIC_003_LPR/_cns/work/S1-01.md is locked",
    )
    err_body = err_res["content"][0]["text"]
    assert "EPIC_003_LPR" not in err_body
    assert "internal/private" not in err_body

    # _tool_notify_status MUST NOT leak raw repo_root
    is_err_n, notify_payload = _call_mcp(pub_full, "cns_notify_status", {})
    assert is_err_n is False
    assert "repo_root" not in notify_payload
    assert str(repo) not in json.dumps(notify_payload)

    # _tool_check_pr_proof MUST redact repo_private card for public-only token
    is_err_pr, pr_payload = _call_mcp(
        pub_full,
        "cns_check_pr_proof",
        {"cards": ["EPIC_001_PUB/S1-01", "EPIC_002_RPR/S1-01"], "diff_paths": ["app.py"]},
    )
    assert is_err_pr is False
    assert "REPO_PRIVATE_SECRET_BETA" not in json.dumps(pr_payload)


def test_mcp_ops_due_honors_allowed_scopes(tmp_path: Path) -> None:
    repo = _make_tri_scope_repo(tmp_path, "mcp_ops_due")
    pub_srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    seen_kwargs: dict[str, Any] = {}

    class _FakeOps:
        @staticmethod
        def ops_due(repo_root: Any, **kwargs: Any) -> dict[str, Any]:
            seen_kwargs.update(kwargs)
            return {"items": [], "overdue_count": 0, "due_soon_count": 0}

    with patch.object(cns_mcp.cns_config, "module_hooks_by_name", return_value=[("ops", _FakeOps())]):
        is_err, res = _call_mcp(pub_srv, "cns_ops_due", {"exclude_private": False})
    assert is_err is False and res["enabled"] is True
    assert seen_kwargs["exclude_private"] is True


# ---------------------------------------------------------------------------
# 3. Dashboard cns_site.py: 17 GET routes gated + Vary + repo_private non-leak
# ---------------------------------------------------------------------------


def test_cns_site_all_17_get_routes_gate_scopes_and_vary(tmp_path: Path) -> None:
    repo = _make_tri_scope_repo(tmp_path, "site_17")
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic,
    )
    try:
        routes = [
            "/api/recall?q=PUBLIC_SEARCH_TERM",
            "/api/wake-triggers",
            "/api/bakeoffs",
            "/api/autopilot/status",
            "/api/autopilot/report",
            "/api/autopilot/dry-run",
            "/api/cards/lifecycle",
            "/api/intake/routes",
            "/api/gc/shipped",
            "/api/orchestrator",
            "/api/transcript?uid=EPIC_001_PUB/S1-01",
            "/api/card/dirty-diff?epic=EPIC_001_PUB&card=S1-01",
            "/api/privacy/streams",
            "/api/replay/download?format=json",
            "/api/worktrees",
            "/api/card/attempts?epic=EPIC_001_PUB&card=S1-01",
            "/api/finops/leaderboard",
        ]
        for r in routes:
            sep = "&" if "?" in r else "?"
            st_bad, h_bad, _ = _invoke_site(srv, "GET", f"{r}{sep}scopes=BAD!!SCOPE")
            assert st_bad == 400, f"{r} must reject invalid scopes with 400, got {st_bad}"
            assert "x-cns-scopes" in h_bad.get("vary", "").lower(), f"{r} missing Vary on 400"

            st_ok, h_ok, body_ok = _invoke_site(srv, "GET", r, headers={"X-CNS-Scopes": "public"})
            assert "authorization" in h_ok.get("vary", "").lower(), f"{r} missing Authorization in Vary"
            assert "x-cns-scopes" in h_ok.get("vary", "").lower(), f"{r} missing X-CNS-Scopes in Vary"
            assert b"LOCAL_PRIVATE_SECRET_GAMMA" not in body_ok, f"{r} leaked local_private secret (status={st_ok})"
            assert b"REPO_PRIVATE_SECRET_BETA" not in body_ok, f"{r} leaked repo_private secret (status={st_ok})"

        # /api/privacy/streams MUST hide private streams for X-CNS-Scopes: public
        st_ps, _h_ps, b_ps = _invoke_site(srv, "GET", "/api/privacy/streams", headers={"X-CNS-Scopes": "public"})
        assert st_ps == 200
        ps_data = json.loads(b_ps.decode("utf-8"))
        assert ps_data["exclude_private"] is True
        assert ps_data["private_streams"] == []

        # /api/recall with ?exclude_private=1 MUST NOT leak local_private recall hits
        st_rc, _h_rc, b_rc = _invoke_site(srv, "GET", "/api/recall?q=PUBLIC_SEARCH_TERM&exclude_private=1")
        assert st_rc == 200
        assert b"LOCAL_PRIVATE_SECRET_GAMMA" not in b_rc
        assert b"REPO_PRIVATE_SECRET_BETA" not in b_rc
    finally:
        srv.server_close()


def test_cns_site_repo_private_header_does_not_leak_local_private_board_or_waits(tmp_path: Path) -> None:
    repo = _make_tri_scope_repo(tmp_path, "site_rpr_board")
    loc_ep = repo / "internal" / "private" / "EPIC_003_LPR"
    cns_human_wait.request_human_wait(
        repo,
        "EPIC_003_LPR",
        "S1-01",
        awaiting_kind="permission",
        reason="LOCAL_PRIVATE_WAIT_SECRET",
    )
    assert (loc_ep / "_cns" / "work" / "S1-01.md").is_file()

    # Add a repo_private and local_private chain draft
    dirs = cns_chain._resolve_chain_dirs(repo)
    dirs["draft_chains"].mkdir(parents=True, exist_ok=True)
    (dirs["draft_chains"] / "ch_rpr.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "chain_id": "ch_rpr",
                "title": "REPO_PRIVATE_DRAFT_CHAIN",
                "visibility": "repo_private",
                "streams": [{"id": "s1", "title": "S1", "adapter": "print_only", "depends_on": []}],
            }
        ),
        encoding="utf-8",
    )
    (dirs["draft_chains"] / "ch_lpr.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "chain_id": "ch_lpr",
                "title": "LOCAL_PRIVATE_DRAFT_CHAIN",
                "visibility": "local_private",
                "streams": [{"id": "s1", "title": "S1", "adapter": "print_only", "depends_on": []}],
            }
        ),
        encoding="utf-8",
    )

    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic,
    )
    try:
        st_b, _h_b, body_b = _invoke_site(srv, "GET", "/api/board", headers={"X-CNS-Scopes": "public,repo_private"})
        assert st_b == 200
        assert b"LOCAL_PRIVATE_WAIT_SECRET" not in body_b
        assert b"LOCAL_PRIVATE_SECRET_GAMMA" not in body_b

        st_c, _h_c, body_c = _invoke_site(
            srv, "GET", "/api/chains/status", headers={"X-CNS-Scopes": "public,repo_private"}
        )
        assert st_c == 200
        assert b"REPO_PRIVATE_DRAFT_CHAIN" in body_c
        assert b"LOCAL_PRIVATE_DRAFT_CHAIN" not in body_c

        st_cp, _h_cp, body_cp = _invoke_site(srv, "GET", "/api/chains/status", headers={"X-CNS-Scopes": "public"})
        assert st_cp == 200
        assert b"REPO_PRIVATE_DRAFT_CHAIN" not in body_cp
        assert b"LOCAL_PRIVATE_DRAFT_CHAIN" not in body_cp
    finally:
        srv.server_close()


# ---------------------------------------------------------------------------
# 4. StorageError HTTP status mapping across cns_control & cns_site
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "want_status", "want_code"),
    [
        (cns_storage.ArtifactLockedError("locked"), 403, "artifact_locked"),
        (cns_storage.ArtifactRedactedError("redacted"), 403, "artifact_redacted"),
        (cns_storage.ScopeViolationError("bad scope"), 403, "scope_violation"),
        (cns_storage.VersionConflictError("conflict"), 409, "version_conflict"),
        (cns_storage.InvalidObjRefError("bad ref"), 422, "invalid_obj_ref"),
        (cns_storage.UnsupportedCapabilityError("unsupported"), 422, "unsupported_capability"),
        (cns_storage.MountNotFoundError("no mount"), 422, "mount_not_found"),
    ],
)
def test_storage_error_translation_control_and_site(
    tmp_path: Path,
    exc: Exception,
    want_status: int,
    want_code: str,
) -> None:
    ce = cns_control._storage_error_to_control_error(exc)
    assert ce is not None
    assert ce.status == want_status
    assert ce.code == want_code

    repo = _make_tri_scope_repo(tmp_path, f"site_err_{want_code}")
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic,
    )
    try:
        with patch.object(cns_site.cns_control, "list_private_streams", side_effect=exc):
            st, h, body = _invoke_site(srv, "GET", "/api/privacy/streams")
        assert st == want_status
        assert json.loads(body.decode("utf-8"))["error"] == want_code
        assert "x-cns-scopes" in h.get("vary", "").lower()
    finally:
        srv.server_close()
