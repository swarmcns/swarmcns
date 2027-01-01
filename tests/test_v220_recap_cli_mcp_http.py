"""Integration tests for EPIC_080_RCP card S2-01: CLI, MCP cns_recap, and HTTP APIs."""

from __future__ import annotations

import http.client
import io
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_mcp  # noqa: E402
import cns_recap  # noqa: E402
import cns_site  # noqa: E402
import epic as epic_mod  # noqa: E402


def _make_rich_repo(tmp_path: Path, name: str = "s201_repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n.cns-board/\n.eos-board/\n", encoding="utf-8")
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )
    (cns_dir / "streams.yaml").write_text(
        "schema_version: 1\n"
        "streams:\n"
        "  - id: core\n"
        "    title: Core Stream\n"
        "    visibility: public\n"
        "    paths: [specs/EPIC_001_PUB]\n"
        "  - id: vault\n"
        "    title: Private Vault\n"
        "    visibility: local_private\n"
        "    private: true\n"
        "    paths: [.cns-local/private]\n",
        encoding="utf-8",
    )

    # Public active epic
    ep_pub_dir = repo / "specs" / "EPIC_001_PUB"
    epic_mod.init_epic(ep_pub_dir, "EPIC_001_PUB", "Public Active Epic", light=True, scope="Build recap wiring")
    ep_pub = epic_mod.load_epic(ep_pub_dir)
    epic_mod.new_card(ep_pub, "S1-01", "Wire recap API endpoints", stage="S1", scope="Add HTTP routes")
    (ep_pub_dir / "_cns" / "work" / "S1-01.md").write_text(
        (ep_pub_dir / "_cns" / "work" / "S1-01.md")
        .read_text(encoding="utf-8")
        .replace("status: todo", "status: in_progress\nagent: worker-alpha\nowns_paths: [framework/cns_site.py]"),
        encoding="utf-8",
    )
    (ep_pub_dir / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## DEC-20261231-01: Keep core=20 frozen\n"
        "- Status: approved\n"
        "- Choice: Add cns_recap outside CORE_PROFILE_TOOLS.\n\n"
        "## DEC-20261231-02: Drop polling loop\n"
        "- Status: rejected\n"
        "- Reason: Polling wastes tokens; use ETag/304 instead.\n",
        encoding="utf-8",
    )

    # Completed historical epic (MUST be excluded from /api/kanban.json)
    ep_done_dir = repo / "specs" / "EPIC_002_OLD"
    epic_mod.init_epic(ep_done_dir, "EPIC_002_OLD", "Completed Legacy Epic", light=True, scope="Old work")
    ep_done = epic_mod.load_epic(ep_done_dir)
    epic_mod.new_card(ep_done, "S1-01", "Historical completed card", stage="S1", scope="Legacy done")
    (ep_done_dir / "_cns" / "EPIC.md").write_text(
        (ep_done_dir / "_cns" / "EPIC.md")
        .read_text(encoding="utf-8")
        .replace("status: active", "status: complete")
        + "\nstatus: complete\n",
        encoding="utf-8",
    ) if "status:" not in (ep_done_dir / "_cns" / "EPIC.md").read_text(encoding="utf-8") else (ep_done_dir / "_cns" / "EPIC.md").write_text(
        (ep_done_dir / "_cns" / "EPIC.md")
        .read_text(encoding="utf-8")
        .replace("status: active", "status: complete")
        .replace("status: in_progress", "status: complete"),
        encoding="utf-8",
    )
    # Ensure frontmatter explicitly marks status: complete
    old_emd = (ep_done_dir / "_cns" / "EPIC.md").read_text(encoding="utf-8")
    if "status: complete" not in old_emd:
        parts = old_emd.split("---", 2)
        if len(parts) == 3:
            (ep_done_dir / "_cns" / "EPIC.md").write_text(
                f"---{parts[1]}status: complete\n---{parts[2]}",
                encoding="utf-8",
            )
    old_c = (ep_done_dir / "_cns" / "work" / "S1-01.md").read_text(encoding="utf-8")
    (ep_done_dir / "_cns" / "work" / "S1-01.md").write_text(
        old_c.replace("status: todo", "status: done"),
        encoding="utf-8",
    )

    # Local private epic (MUST be hidden when exclude_private=True / public viewer)
    ep_priv_dir = repo / ".cns-local" / "private" / "EPIC_999_PRV"
    epic_mod.init_epic(ep_priv_dir, "EPIC_999_PRV", "TopSecretVaultEpic", light=True, scope="Confidential vault roadmap")
    ep_priv = epic_mod.load_epic(ep_priv_dir)
    epic_mod.new_card(ep_priv, "S1-01", "ConfidentialVaultSecretCard", stage="S1", scope="Secret work")
    priv_emd = (ep_priv_dir / "_cns" / "EPIC.md").read_text(encoding="utf-8")
    p_parts = priv_emd.split("---", 2)
    if len(p_parts) == 3:
        (ep_priv_dir / "_cns" / "EPIC.md").write_text(
            f"---{p_parts[1]}visibility: local_private\nscope_id: local_private\n---{p_parts[2]}",
            encoding="utf-8",
        )

    # Board activity + presence + ambient for workstreams & session finder
    cns_board.post_message(
        repo,
        from_agent="worker-alpha",
        to="@owner",
        kind="escalation",
        epic="EPIC_001_PUB",
        message="Prod deploy decision for oauth middleware credentials needed",
        needs_human=True,
    )
    cns_board.post_message(
        repo,
        from_agent="secret-agent",
        to="@owner",
        kind="note",
        epic="EPIC_999_PRV",
        scope_id="local_private",
        message="TopSecretVaultWhisper token rotation plan",
        session_id="sess-priv-999",
    )
    board_dir = repo / ".cns-board"
    board_dir.mkdir(parents=True, exist_ok=True)
    (board_dir / "presence.json").write_text(
        json.dumps(
            {
                "agents": {
                    "worker-alpha": {
                        "agent": "worker-alpha",
                        "session_id": "sess-pub-101",
                        "tool": "antigravity",
                        "epic": "EPIC_001_PUB",
                        "card": "S1-01",
                        "title": "Public Recap HTTP Wiring",
                        "status": "active",
                        "owns_paths": ["framework/cns_site.py"],
                        "updated_at": "2026-12-31T20:00:00Z",
                    },
                    "secret-agent": {
                        "agent": "secret-agent",
                        "session_id": "sess-priv-999",
                        "tool": "claude",
                        "epic": "EPIC_999_PRV",
                        "title": "TopSecretVaultSessionTitle",
                        "status": "active",
                        "scope_id": "local_private",
                        "updated_at": "2026-12-31T20:01:00Z",
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    (repo / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    return repo


def _dispatch(
    srv: Any,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], http.client.HTTPMessage]:
    payload = json.dumps(body).encode("utf-8") if body is not None else b""
    hdrs: dict[str, str] = {"Host": "127.0.0.1:8765"}
    if body is not None:
        hdrs["Content-Type"] = "application/json"
        hdrs["Content-Length"] = str(len(payload))
    if headers:
        hdrs.update(headers)
    raw = (
        f"{method} {path} HTTP/1.1\r\n"
        + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
        + "\r\n"
    ).encode("utf-8") + payload

    class _FakeSock:
        def __init__(self, data: bytes) -> None:
            self._rfile = io.BytesIO(data)
            self._wfile = io.BytesIO()

        def makefile(self, mode: str, *args: Any, **kwargs: Any):
            return self._rfile if "r" in mode else self._wfile

        def sendall(self, b: bytes) -> None:
            self._wfile.write(b)

        def close(self) -> None:
            pass

    sock = _FakeSock(raw)
    srv.RequestHandlerClass(sock, ("127.0.0.1", 54321), srv)
    resp_raw = sock._wfile.getvalue()

    class _FakeRespSock:
        def __init__(self, data: bytes) -> None:
            self._bio = io.BytesIO(data)

        def makefile(self, mode: str, *args: Any, **kwargs: Any):
            return self._bio

    resp = http.client.HTTPResponse(_FakeRespSock(resp_raw))  # type: ignore[arg-type]
    resp.begin()
    resp_body = resp.read()
    ctype = resp.getheader("Content-Type") or ""
    if resp.status == 304:
        return 304, {}, resp.headers
    if "application/json" in ctype:
        return resp.status, json.loads(resp_body.decode("utf-8")), resp.headers
    return resp.status, {"raw": resp_body.decode("utf-8", errors="replace")}, resp.headers


def _call_mcp(srv: cns_mcp.EosMcpServer, tool: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    resp = srv.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    )
    res = resp["result"]
    txt = res["content"][0]["text"]
    return bool(res.get("isError")), json.loads(txt)


# ---------------------------------------------------------------------------
# 1. CLI: cns recap, cns find-session, cns recall --sessions
# ---------------------------------------------------------------------------


def test_cli_recap_find_session_and_recall_sessions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _make_rich_repo(tmp_path, "cli_s201")

    # cns recap (text <= 20 non-empty lines)
    rc = epic_mod.main(["recap", "--repo", str(repo), "--epic", "EPIC_001_PUB"])
    assert rc == 0
    out_txt = capsys.readouterr().out
    non_empty = [ln for ln in out_txt.splitlines() if ln.strip()]
    assert len(non_empty) <= 20
    assert "Goal" in out_txt
    assert "Key Decisions" in out_txt

    # cns recap --json --exclude-private (non-oracle on private epic)
    rc = epic_mod.main(["recap", "--repo", str(repo), "--epic", "EPIC_999_PRV", "--exclude-private", "--json"])
    assert rc == 0
    priv_out = json.loads(capsys.readouterr().out)
    assert priv_out["found"] is False
    assert "TopSecretVaultEpic" not in json.dumps(priv_out)

    # cns recap --json on nonexistent epic matches shape identically
    rc = epic_mod.main(["recap", "--repo", str(repo), "--epic", "EPIC_888_NOP", "--exclude-private", "--json"])
    assert rc == 0
    nop_out = json.loads(capsys.readouterr().out)
    assert nop_out["found"] is False
    assert set(priv_out["sections"].keys()) == set(nop_out["sections"].keys())

    # cns find-session
    rc = epic_mod.main(["find-session", "recap", "--repo", str(repo), "--rebuild", "--json"])
    assert rc == 0
    fs_all = json.loads(capsys.readouterr().out)
    assert fs_all["total_matches"] >= 1
    assert any("sess-pub-101" in m["session_id"] or m["epic_id"] == "EPIC_001_PUB" for m in fs_all["matches"])

    # cns find-session --exclude-private never leaks private sessions
    rc = epic_mod.main(["find-session", "TopSecretVault", "--repo", str(repo), "--exclude-private", "--json"])
    assert rc == 0
    fs_priv = json.loads(capsys.readouterr().out)
    assert fs_priv["total_matches"] == 0
    assert fs_priv["matches"] == []
    assert "TopSecretVault" not in json.dumps(fs_priv["matches"])

    # cns recall --sessions parity
    rc = epic_mod.main(["recall", "recap", "--sessions", "--repo", str(repo), "--limit", "5", "--exclude-private", "--json"])
    assert rc == 0
    rc_sess = json.loads(capsys.readouterr().out)
    assert rc_sess["exclude_private"] is True
    assert rc_sess["total_matches"] >= 1
    assert "TopSecretVault" not in json.dumps(rc_sess["matches"])


# ---------------------------------------------------------------------------
# 2. MCP: cns_recap (97 tools, core=20 frozen) & cns_attention_summary briefs
# ---------------------------------------------------------------------------


def test_mcp_recap_profile_matrix_isolation_and_attention_briefs(tmp_path: Path) -> None:
    repo = _make_rich_repo(tmp_path, "mcp_s201")

    spec = cns_mcp.TOOL_REGISTRY["cns_recap"]
    assert spec.tier == "read"
    assert spec.effect_class == "read"
    assert spec.idempotent_hint is True
    assert spec.open_world_hint is False
    assert spec.input_schema["additionalProperties"] is False
    assert "cns_recap" not in cns_mcp.CORE_PROFILE_TOOLS
    assert "cns_recap" not in cns_mcp.PRIMITIVES_PROFILE_TOOLS
    assert "cns_recap" not in cns_mcp.CLOUD_WORKER_PROFILE_TOOLS
    assert len(cns_mcp.CORE_PROFILE_TOOLS) == 20
    assert len(cns_mcp.TOOL_REGISTRY) == 97

    expected = {
        "readonly": 52,
        "owner_readonly": 52,
        "inbox_only": 2,
        "primitives": 7,
        "cloud_worker": 14,
        "core": 20,
        "cos": 94,
        "full": 97,
    }
    for prof, count in expected.items():
        srv = cns_mcp.CnsMcpServer(repo, profile=prof)
        tools = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        names = {t["name"] for t in tools}
        assert len(names) == count, f"{prof}: expected {count}, got {len(names)}"
        if prof in ("readonly", "owner_readonly", "cos", "full"):
            assert "cns_recap" in names
        else:
            assert "cns_recap" not in names

    # readonly viewer gets public recap <= 20 lines and zero private oracle
    ro = cns_mcp.CnsMcpServer(repo, profile="readonly")
    is_err, pub_recap = _call_mcp(ro, "cns_recap", {"epic": "EPIC_001_PUB"})
    assert not is_err
    assert pub_recap["found"] is True
    assert pub_recap["read_only"] is True
    assert pub_recap["exclude_private"] is True
    assert pub_recap["line_count"] <= 20
    assert set(pub_recap["sections"].keys()) == set(cns_recap.RECAP_SECTIONS)
    assert "TopSecretVault" not in json.dumps(pub_recap)

    is_err, priv_probe = _call_mcp(ro, "cns_recap", {"epic": "EPIC_999_PRV"})
    assert not is_err
    assert priv_probe["found"] is False
    assert "TopSecretVault" not in json.dumps(priv_probe)

    is_err, nop_probe = _call_mcp(ro, "cns_recap", {"epic": "EPIC_777_MISSING"})
    assert not is_err
    assert nop_probe["found"] is False
    assert priv_probe["sections"] == nop_probe["sections"]

    # full/cos owner with exclude_private=False sees private epic recap
    cos = cns_mcp.CnsMcpServer(repo, profile="cos")
    is_err, owner_priv = _call_mcp(cos, "cns_recap", {"epic": "EPIC_999_PRV", "exclude_private": False, "full": True})
    assert not is_err
    assert owner_priv["found"] is True
    assert "TopSecretVaultEpic" in json.dumps(owner_priv)

    # Path traversal rejected loudly
    is_err, bad = _call_mcp(ro, "cns_recap", {"epic": "../etc/passwd"})
    assert is_err
    assert ".." in json.dumps(bad)

    # cns_attention_summary exposes item.brief cleanly without leaking private items
    is_err, att = _call_mcp(ro, "cns_attention_summary", {})
    assert not is_err
    assert att["exclude_private"] is True
    assert att["counts"]["direct_mentions"] >= 1
    assert "TopSecretVault" not in json.dumps(att)
    dm_item = att["categories"]["direct_mentions"][0]
    assert isinstance(dm_item.get("brief"), dict)
    for k in ("context_lines", "blast_radius_flags", "risk_level", "options", "recommendation", "custom_reply_prompt"):
        assert k in dm_item["brief"]
    flag_ids = {f["id"] for f in dm_item["brief"]["blast_radius_flags"]}
    assert "prod_deploy" in flag_ids or "secrets" in flag_ids or "iam_auth" in flag_ids


# ---------------------------------------------------------------------------
# 3. HTTP: /api/recap, /api/workstreams, /api/sessions/find, /api/kanban.json,
#          /api/overview.json active_workstreams, /api/attention/resolve custom
# ---------------------------------------------------------------------------


def test_http_recap_workstreams_sessions_kanban_and_custom_resolve(tmp_path: Path) -> None:
    repo = _make_rich_repo(tmp_path, "http_s201")
    srv = cns_site.create_live_server(repo, port=0, writable=True, epic_mod=epic_mod)
    csrf = srv.cns_csrf_token  # type: ignore[attr-defined]
    try:
        # Runtime links present in live HTML
        st, html, _ = _dispatch(srv, "GET", "/")
        assert st == 200
        for link_key in ('"recap_api": "/api/recap"', '"workstreams_api": "/api/workstreams"', '"session_find_api": "/api/sessions/find"', '"kanban_api": "/api/kanban.json"'):
            assert link_key in html["raw"]

        # GET /api/recap with ETag/304 & Vary
        st, rec, hdrs = _dispatch(srv, "GET", "/api/recap?epic=EPIC_001_PUB&exclude_private=1")
        assert st == 200
        assert rec["found"] is True
        assert rec["line_count"] <= 20
        assert "repo_root" not in rec
        assert "TopSecretVault" not in json.dumps(rec)
        etag = hdrs.get("ETag")
        assert etag
        vary = (hdrs.get("Vary") or "").lower()
        assert "authorization" in vary and "x-cns-scopes" in vary

        st304, _, hdrs304 = _dispatch(
            srv,
            "GET",
            "/api/recap?epic=EPIC_001_PUB&exclude_private=1",
            headers={"If-None-Match": etag},
        )
        assert st304 == 304
        assert "authorization" in (hdrs304.get("Vary") or "").lower()

        # Non-oracle private epic probe via HTTP
        st, priv_rec, _ = _dispatch(srv, "GET", "/api/recap?epic=EPIC_999_PRV&exclude_private=1")
        assert st == 200 and priv_rec["found"] is False
        assert "TopSecretVault" not in json.dumps(priv_rec)

        # Traversal rejected
        st, _, _ = _dispatch(srv, "GET", "/api/recap?epic=../secret")
        assert st == 400

        # GET /api/workstreams with ETag/304, Vary, and privacy isolation
        st, ws, ws_hdrs = _dispatch(srv, "GET", "/api/workstreams?limit=10&exclude_private=1")
        assert st == 200 and ws["ok"] is True
        assert ws["count"] <= 10
        assert "repo_root" not in ws
        assert "TopSecretVault" not in json.dumps(ws)
        ws_etag = ws_hdrs.get("ETag")
        assert ws_etag
        assert "authorization" in (ws_hdrs.get("Vary") or "").lower()
        st304, _, _ = _dispatch(
            srv, "GET", "/api/workstreams?limit=10&exclude_private=1", headers={"If-None-Match": ws_etag}
        )
        assert st304 == 304

        # GET /api/overview.json embeds compact active_workstreams (<= 10)
        st, ov, _ = _dispatch(srv, "GET", "/api/overview.json?exclude_private=1")
        assert st == 200
        assert isinstance(ov.get("active_workstreams"), list)
        assert len(ov["active_workstreams"]) <= 10
        assert "TopSecretVault" not in json.dumps(ov["active_workstreams"])

        # GET /api/sessions/find with ETag/304, Vary, and privacy isolation
        st, sf, sf_hdrs = _dispatch(srv, "GET", "/api/sessions/find?q=recap&limit=5&exclude_private=1")
        assert st == 200
        assert sf["total_matches"] >= 1
        assert "TopSecretVault" not in json.dumps(sf)
        sf_etag = sf_hdrs.get("ETag")
        assert sf_etag
        assert "authorization" in (sf_hdrs.get("Vary") or "").lower()
        st304, _, _ = _dispatch(
            srv, "GET", "/api/sessions/find?q=recap&limit=5&exclude_private=1", headers={"If-None-Match": sf_etag}
        )
        assert st304 == 304

        st, sf_priv, _ = _dispatch(srv, "GET", "/api/sessions/find?q=TopSecretVault&exclude_private=1")
        assert st == 200 and sf_priv["total_matches"] == 0

        # GET /api/kanban.json: active-only, fast, viewer-isolated, ETag/304, Vary
        t0 = time.perf_counter()
        st, kb, kb_hdrs = _dispatch(srv, "GET", "/api/kanban.json?exclude_private=1")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert st == 200
        assert kb["progressive_tier"] == "kanban"
        assert kb["active_only"] is True
        epic_ids = {e["id"] for e in kb["epics"]}
        assert "EPIC_001_PUB" in epic_ids
        assert "EPIC_002_OLD" not in epic_ids  # completed epic excluded
        assert "EPIC_999_PRV" not in epic_ids  # private epic excluded
        assert "TopSecretVault" not in json.dumps(kb)
        assert "EPIC_001_PUB" in kb["board"]["queue_revs"]
        assert isinstance(kb["streams"], list)
        assert len(kb["items"]) == 1
        assert kb["items"][0]["epic_id"] == "EPIC_001_PUB"
        assert elapsed_ms < 2000.0  # generous CI ceiling; local runs in <50ms
        kb_etag = kb_hdrs.get("ETag")
        assert kb_etag
        assert "authorization" in (kb_hdrs.get("Vary") or "").lower()
        st304, _, _ = _dispatch(
            srv, "GET", "/api/kanban.json?exclude_private=1", headers={"If-None-Match": kb_etag}
        )
        assert st304 == 304

        # POST /api/attention/resolve forwards action="custom" and validates note
        st, att, _ = _dispatch(srv, "GET", "/api/attention?exclude_private=1")
        assert st == 200
        mid = att["categories"]["direct_mentions"][0]["id"]
        assert isinstance(att["categories"]["direct_mentions"][0].get("brief"), dict)

        # Missing CSRF -> 403
        st, _, _ = _dispatch(
            srv, "POST", "/api/attention/resolve", {"item_id": mid, "category": "direct_mentions", "action": "custom", "note": "x"}
        )
        assert st == 403

        # Empty note for custom -> 400
        st, err_body, _ = _dispatch(
            srv,
            "POST",
            "/api/attention/resolve",
            {"item_id": mid, "category": "direct_mentions", "action": "custom", "note": "   "},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 400 and err_body["error"] == "empty_custom_note"

        # Valid custom reply -> 200
        st, res_ok, _ = _dispatch(
            srv,
            "POST",
            "/api/attention/resolve",
            {
                "item_id": mid,
                "category": "direct_mentions",
                "action": "custom",
                "note": "Hold prod deploy until oauth rotation finishes tomorrow.",
            },
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 200 and res_ok["ok"] is True
        assert res_ok["action"] == "custom_reply"
        assert "Hold prod deploy" in res_ok["note"]
    finally:
        srv.server_close()
