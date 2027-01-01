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


# ---------------------------------------------------------------------------
# 4. EPIC_080_RCP Cross-Seam & Visual QA Remediation Regression Tests
# ---------------------------------------------------------------------------


def test_sim_lab_recap_suite_and_recall_sessions_epic_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import argparse
    import cns_recall

    # Verify sim-lab --suite accepts "recap" and help text reflects 33 / recap (1)
    parser = epic_mod.build_parser()
    ns = parser.parse_args(["sim-lab", "--suite", "recap"])
    assert ns.suite == "recap"
    sim_action = next(
        a
        for sub in parser._actions
        if isinstance(sub, argparse._SubParsersAction)
        for sp in [sub.choices.get("sim-lab")]
        if sp is not None
        for a in sp._actions
        if "--suite" in (a.option_strings or [])
    )
    assert "recap" in (sim_action.choices or ())
    assert "all (35)" in str(sim_action.help)
    assert "recap (1)" in str(sim_action.help)

    # Verify cns recall --sessions --epic passes epic_filter when supported and falls back gracefully
    repo = _make_rich_repo(tmp_path, "rc_epic_filt")
    seen_calls: list[dict[str, Any]] = []

    def _fake_find_with_epic(repo_root: Path, query: str = "", **kwargs: Any) -> dict[str, Any]:
        seen_calls.append(dict(kwargs))
        return {"matches": [], "total_matches": 0, "exclude_private": bool(kwargs.get("exclude_private"))}

    monkeypatch.setattr(cns_recall, "find_sessions", _fake_find_with_epic)
    rc = epic_mod.main(["recall", "recap", "--sessions", "--repo", str(repo), "--epic", "EPIC_001_PUB", "--json"])
    assert rc == 0
    _ = capsys.readouterr()
    assert len(seen_calls) == 1
    assert seen_calls[0].get("epic_filter") == "EPIC_001_PUB"

    # Graceful fallback when find_sessions lacks epic_filter kwarg
    fallback_calls: list[dict[str, Any]] = []

    def _fake_find_no_epic(repo_root: Path, query: str = "", *, limit: int = 10, viewer: Any = None, exclude_private: bool = False, rebuild: bool = False) -> dict[str, Any]:
        fallback_calls.append({"limit": limit, "exclude_private": exclude_private, "rebuild": rebuild})
        return {"matches": [], "total_matches": 0, "exclude_private": exclude_private}

    monkeypatch.setattr(cns_recall, "find_sessions", _fake_find_no_epic)
    rc = epic_mod.main(["recall", "recap", "--sessions", "--repo", str(repo), "--epic", "EPIC_001_PUB", "--json"])
    assert rc == 0
    _ = capsys.readouterr()
    assert len(fallback_calls) == 1
    assert fallback_calls[0]["limit"] >= 1


def test_mcp_non_widening_viewer_context_and_attention_scrub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cns_attention
    import cns_storage

    repo = _make_rich_repo(tmp_path, "mcp_nowiden")
    ro = cns_mcp.CnsMcpServer(repo, profile="readonly")

    # Restricted viewer whose clearance does NOT include "public" or "local_private"
    narrow_viewer = cns_storage.ViewerContext(
        visible=frozenset({"stream:restricted_only"}),
        viewer_id="narrow-bot",
    )
    monkeypatch.setattr(cns_mcp, "_resolve_server_viewer", lambda *a, **kw: narrow_viewer)

    captured_recap_viewers: list[Any] = []
    orig_build_recap = cns_recap.build_human_recap

    def _spy_build_recap(*a: Any, **kw: Any) -> dict[str, Any]:
        captured_recap_viewers.append(kw.get("viewer"))
        return orig_build_recap(*a, **kw)

    monkeypatch.setattr(cns_recap, "build_human_recap", _spy_build_recap)
    is_err, _ = _call_mcp(ro, "cns_recap", {"epic": "EPIC_001_PUB", "exclude_private": True})
    assert not is_err
    assert len(captured_recap_viewers) == 1
    assert captured_recap_viewers[0] is narrow_viewer
    assert "public" not in captured_recap_viewers[0].visible

    # _tool_attention_summary preserves narrow viewer AND scrubs private epic refs recursively
    captured_att_viewers: list[Any] = []

    def _fake_collect_att(*a: Any, **kw: Any) -> dict[str, Any]:
        captured_att_viewers.append(kw.get("viewer"))
        return {
            "ok": True,
            "repo_root": str(repo),
            "counts": {"direct_mentions": 1},
            "categories": {
                "direct_mentions": [
                    {
                        "id": "dm-1",
                        "title": "Mention of EPIC_999_PRV secret",
                        "brief": {"context_lines": ["ref .cns-local/private/EPIC_999_PRV"]},
                    }
                ]
            },
            "items": [],
        }

    monkeypatch.setattr(cns_attention, "collect_owner_attention", _fake_collect_att)
    is_err, att_out = _call_mcp(ro, "cns_attention_summary", {"exclude_private": True})
    assert not is_err
    assert len(captured_att_viewers) == 1
    assert captured_att_viewers[0] is narrow_viewer
    assert "public" not in captured_att_viewers[0].visible
    assert "repo_root" not in att_out
    assert "EPIC_999_PRV" not in json.dumps(att_out)


def test_http_rem_edge_rbac_kanban_etag_and_sessions_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cns_attention
    import cns_recall
    import cns_storage

    repo = _make_rich_repo(tmp_path, "http_rem_edge")
    # Declare streams inside cns/cns_repo_config.yaml (canonical load_streams_config source)
    cfg_p = repo / "cns" / "cns_repo_config.yaml"
    cfg_p.write_text(
        "schema_version: 1\n"
        "privacy:\n"
        "  repo_posture: private_team\n"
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
    # Tag public epic into stream "core" and add a card with a private owns_paths entry + secret-like text
    pub_emd = repo / "specs" / "EPIC_001_PUB" / "_cns" / "EPIC.md"
    pub_raw = pub_emd.read_text(encoding="utf-8")
    p_parts = pub_raw.split("---", 2)
    if len(p_parts) == 3:
        pub_emd.write_text(f"---{p_parts[1]}stream: core\n---{p_parts[2]}", encoding="utf-8")
    pub_card = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-01.md"
    pub_card.write_text(
        pub_card.read_text(encoding="utf-8").replace(
            "owns_paths: [framework/cns_site.py]",
            "owns_paths: [framework/cns_site.py, .cns-local/private/secret.yaml]",
        ),
        encoding="utf-8",
    )

    srv = cns_site.create_live_server(repo, port=0, writable=True, epic_mod=epic_mod)
    csrf = srv.cns_csrf_token  # type: ignore[attr-defined]
    try:
        # 1. /api/kanban.json stream counts are accurate non-None ints + private owns_paths filtered
        st, kb, _ = _dispatch(srv, "GET", "/api/kanban.json?exclude_private=1")
        assert st == 200
        core_streams = [s for s in kb["streams"] if s["id"] == "core"]
        assert len(core_streams) == 1
        cs_entry = core_streams[0]
        for k in ("total", "count", "open", "done", "blocked", "in_progress", "todo"):
            assert isinstance(cs_entry.get(k), int)
        assert cs_entry["total"] == 1
        assert cs_entry["count"] == 1
        assert cs_entry["open"] == 1
        assert cs_entry["in_progress"] == 1
        assert cs_entry["done"] == 0
        assert all(".cns-local/private" not in p for it in kb["items"] for p in it.get("owns_paths", []))

        # 2. /api/kanban.json fails closed when storage provider returns Locked
        orig_get_prov = cns_storage.StoreRegistry.get_provider

        class _LockedProvider:
            def __init__(self, inner: Any) -> None:
                self._inner = inner
                self.mount_id = getattr(inner, "mount_id", cns_storage.DEFAULT_MOUNT)

            def capabilities(self) -> Any:
                return self._inner.capabilities()

            def read(self, ref: Any, *, viewer: Any = None) -> Any:
                if "EPIC_001_PUB" in str(getattr(ref, "logical_key", "")):
                    return cns_storage.Locked(
                        reason="scope_denied",
                        scope_id="local_private",
                        ref=ref,
                    )
                return self._inner.read(ref, viewer=viewer)

        monkeypatch.setattr(
            cns_storage.StoreRegistry,
            "get_provider",
            lambda self_reg, *a, **kw: _LockedProvider(orig_get_prov(self_reg, *a, **kw)),
        )
        st_l, kb_l, _ = _dispatch(srv, "GET", "/api/kanban.json?exclude_private=1&refresh=1")
        assert st_l == 200
        assert all(e["id"] != "EPIC_001_PUB" for e in kb_l["epics"])
        assert all(i["epic_id"] != "EPIC_001_PUB" for i in kb_l["items"])
        monkeypatch.setattr(cns_storage.StoreRegistry, "get_provider", orig_get_prov)

        # 3. /api/recap and /api/workstreams omit repo_root unconditionally
        st, rec_full, _ = _dispatch(srv, "GET", "/api/recap?epic=EPIC_001_PUB&exclude_private=0")
        assert st == 200 and "repo_root" not in rec_full
        st, ws_full, _ = _dispatch(srv, "GET", "/api/workstreams?limit=5&exclude_private=0")
        assert st == 200 and "repo_root" not in ws_full

        # 4. /api/sessions/find guarantees ok: True, omits repo_root, and forwards readonly
        seen_sf_kwargs: list[dict[str, Any]] = []
        orig_find_sessions = cns_recall.find_sessions

        def _spy_find_sessions(*a: Any, **kw: Any) -> dict[str, Any]:
            seen_sf_kwargs.append(dict(kw))
            return {"matches": [], "total_matches": 0, "repo_root": str(repo), "elapsed_ms": 1.2}

        monkeypatch.setattr(cns_recall, "find_sessions", _spy_find_sessions)
        st, sf_ok, _ = _dispatch(srv, "GET", "/api/sessions/find?q=recap&exclude_private=1")
        assert st == 200
        assert sf_ok["ok"] is True
        assert "repo_root" not in sf_ok
        assert len(seen_sf_kwargs) == 1
        monkeypatch.setattr(cns_recall, "find_sessions", orig_find_sessions)

        # 5. /api/attention viewer_clearance_hash ETag isolation + Vary on 304 + repo_root omitted
        st_pub, att_pub, hdrs_pub = _dispatch(srv, "GET", "/api/attention?exclude_private=1")
        assert st_pub == 200
        assert "repo_root" not in att_pub
        etag_pub = hdrs_pub.get("ETag")
        assert etag_pub
        assert "authorization" in (hdrs_pub.get("Vary") or "").lower()

        st_304, _, hdrs_304 = _dispatch(
            srv, "GET", "/api/attention?exclude_private=1", headers={"If-None-Match": etag_pub}
        )
        assert st_304 == 304
        assert "authorization" in (hdrs_304.get("Vary") or "").lower()
        assert "x-cns-scopes" in (hdrs_304.get("Vary") or "").lower()

        # Replaying public ETag under a different viewer clearance (no exclude_private) MUST NOT 304
        st_other, _, _ = _dispatch(
            srv, "GET", "/api/attention?exclude_private=0", headers={"If-None-Match": etag_pub}
        )
        assert st_other == 200

        # 6. POST /api/attention/resolve multi_user non-leader blocked on awaiting_owner even if category spoofed
        cfg_p = repo / "cns" / "cns_repo_config.yaml"
        cfg_p.write_text(
            "schema_version: 1\nprivacy:\n  repo_posture: private_team\nteam:\n  mode: multi_user\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(
            cns_attention,
            "collect_owner_attention",
            lambda *a, **kw: {
                "ok": True,
                "items": [{"id": "aw-1", "category": "awaiting_owner", "title": "Need owner signoff"}],
                "categories": {"awaiting_owner": [{"id": "aw-1", "category": "awaiting_owner"}]},
                "counts": {"awaiting_owner": 1},
            },
        )
        st_rbac, rbac_body, rbac_hdrs = _dispatch(
            srv,
            "POST",
            "/api/attention/resolve",
            {"item_id": "aw-1", "category": "direct_mentions", "action": "ack"},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st_rbac == 403
        assert rbac_body["error"] == "forbidden_role"
        assert "authorization" in (rbac_hdrs.get("Vary") or "").lower()
        assert "x-cns-scopes" in (rbac_hdrs.get("Vary") or "").lower()
    finally:
        srv.server_close()


def test_multi_scope_viewer_access_without_local_private(tmp_path: Path) -> None:
    import cns_attention
    import cns_recall
    import cns_storage

    repo = _make_rich_repo(tmp_path, "multiscope_repo")

    # Configure repo_private, mount:finance, and mount:legal epics + streams
    streams_yaml = repo / "cns" / "streams.yaml"
    streams_yaml.write_text(
        streams_yaml.read_text(encoding="utf-8")
        + "  - id: team\n    title: Team Repo Private\n    visibility: repo_private\n    paths: [specs/EPIC_010_TEM]\n"
        + "  - id: fin\n    title: Finance Mount\n    scope_id: mount:finance\n    paths: [specs/EPIC_020_FIN]\n"
        + "  - id: leg\n    title: Legal Mount\n    scope_id: mount:legal\n    paths: [specs/EPIC_030_LEG]\n",
        encoding="utf-8",
    )
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg_path.write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )

    def _add_scoped_epic(eid: str, title: str, scope_id: str, card_title: str) -> None:
        ep_dir = repo / "specs" / eid
        epic_mod.init_epic(ep_dir, eid, title, light=True, scope=f"Scope {eid}")
        ep = epic_mod.load_epic(ep_dir)
        epic_mod.new_card(ep, "S1-01", card_title, stage="S1", scope=card_title)
        emd = ep_dir / "_cns" / "EPIC.md"
        txt = emd.read_text(encoding="utf-8")
        parts = txt.split("---", 2)
        if len(parts) == 3:
            extra = f"scope_id: {scope_id}\n"
            if scope_id == "repo_private":
                extra += "visibility: repo_private\n"
            emd.write_text(f"---{parts[1]}{extra}---{parts[2]}", encoding="utf-8")
        cpath = ep_dir / "_cns" / "work" / "S1-01.md"
        cpath.write_text(
            cpath.read_text(encoding="utf-8").replace("status: todo", "status: wait-human"),
            encoding="utf-8",
        )

    _add_scoped_epic("EPIC_010_TEM", "TeamRepoPrivateEpic", "repo_private", "TeamCardVisible")
    _add_scoped_epic("EPIC_020_FIN", "FinanceMountEpic", "mount:finance", "FinanceCardVisible")
    _add_scoped_epic("EPIC_030_LEG", "LegalMountEpic", "mount:legal", "LegalCardDenied")

    # Seed FTS5 session index with finance & legal & local_private markers
    cns_board.post_message(
        repo,
        from_agent="fin-bot",
        to="@owner",
        kind="note",
        epic="EPIC_020_FIN",
        message="Quarterly ledger reconciliation fin-needle-ok",
        scope_id="mount:finance",
    )
    cns_board.post_message(
        repo,
        from_agent="leg-bot",
        to="@owner",
        kind="note",
        epic="EPIC_030_LEG",
        message="Litigation brief leg-needle-secret",
        scope_id="mount:legal",
    )
    cns_recall.find_sessions(repo, "", rebuild=True)
    cns_board.clear_caches()
    epic_mod.clear_path_caches()

    fin_viewer = cns_storage.ViewerContext.create("fin-user", visible={"public", "mount:finance"})
    team_viewer = cns_storage.ViewerContext.create("team-user", visible={"public", "repo_private"})

    # cns_attention direct: finance sees FinanceCardVisible, NOT LegalCardDenied or EPIC_999_PRV
    att_fin = cns_attention.collect_owner_attention(repo, viewer=fin_viewer, epic_mod=epic_mod)
    att_fin_dump = json.dumps(att_fin)
    assert "FinanceCardVisible" in att_fin_dump
    assert "LegalCardDenied" not in att_fin_dump
    assert "ConfidentialVaultSecretCard" not in att_fin_dump
    assert att_fin["categories"]["action_approvals"] == []

    # HTTP server checks with multi-scope viewer (without local_private)
    owner_viewer = cns_storage.ViewerContext.create(
        "local", visible={"public", "repo_private", "local_private", "mount:finance", "mount:legal"}
    )
    srv = cns_site.create_live_server(repo, port=0, writable=True, epic_mod=epic_mod, viewer=owner_viewer)
    try:
        fin_hdrs = {"X-CNS-Scopes": "public,mount:finance"}
        team_hdrs = {"X-CNS-Scopes": "public,repo_private"}

        # /api/recap
        st_fr, fr_body, _ = _dispatch(srv, "GET", "/api/recap?epic=EPIC_020_FIN", headers=fin_hdrs)
        assert st_fr == 200 and fr_body["found"] is True
        assert "FinanceCardVisible" in json.dumps(fr_body)
        assert "repo_root" not in fr_body
        st_fl, fl_body, _ = _dispatch(srv, "GET", "/api/recap?epic=EPIC_030_LEG", headers=fin_hdrs)
        assert st_fl == 200 and fl_body["found"] is False
        st_fp, fp_body, _ = _dispatch(srv, "GET", "/api/recap?epic=EPIC_999_PRV", headers=fin_hdrs)
        assert st_fp == 200 and fp_body["found"] is False

        st_tr, tr_body, _ = _dispatch(srv, "GET", "/api/recap?epic=EPIC_010_TEM", headers=team_hdrs)
        assert st_tr == 200 and tr_body["found"] is True
        assert "TeamCardVisible" in json.dumps(tr_body)

        # /api/workstreams
        st_fw, fw_body, _ = _dispatch(srv, "GET", "/api/workstreams?limit=20", headers=fin_hdrs)
        assert st_fw == 200
        fw_dump = json.dumps(fw_body)
        assert "EPIC_020_FIN" in fw_dump
        assert "EPIC_030_LEG" not in fw_dump
        assert "EPIC_999_PRV" not in fw_dump

        # /api/kanban.json
        st_fk, fk_body, _ = _dispatch(srv, "GET", "/api/kanban.json?refresh=1", headers=fin_hdrs)
        assert st_fk == 200
        fk_ids = {e["id"] for e in fk_body["epics"]}
        assert "EPIC_020_FIN" in fk_ids
        assert "EPIC_030_LEG" not in fk_ids
        assert "EPIC_999_PRV" not in fk_ids

        st_tk, tk_body, _ = _dispatch(srv, "GET", "/api/kanban.json?refresh=1", headers=team_hdrs)
        assert st_tk == 200
        tk_ids = {e["id"] for e in tk_body["epics"]}
        assert "EPIC_010_TEM" in tk_ids
        assert "EPIC_030_LEG" not in tk_ids
        assert "EPIC_999_PRV" not in tk_ids

        # /api/sessions/find
        st_fs, fs_body, _ = _dispatch(srv, "GET", "/api/sessions/find?q=fin-needle-ok", headers=fin_hdrs)
        assert st_fs == 200 and fs_body["ok"] is True
        assert "repo_root" not in fs_body
        assert "fin-needle-ok" in json.dumps(fs_body)
        st_ls, ls_body, _ = _dispatch(srv, "GET", "/api/sessions/find?q=leg-needle-secret", headers=fin_hdrs)
        assert st_ls == 200 and ls_body["ok"] is True
        assert ls_body["matches"] == [] and ls_body["total_matches"] == 0

        # /api/attention
        st_fa, fa_body, _ = _dispatch(srv, "GET", "/api/attention", headers=fin_hdrs)
        assert st_fa == 200 and "repo_root" not in fa_body
        fa_dump = json.dumps(fa_body)
        assert "FinanceCardVisible" in fa_dump
        assert "LegalCardDenied" not in fa_dump
        assert "ConfidentialVaultSecretCard" not in fa_dump
    finally:
        srv.server_close()

    # MCP cns_recap & cns_attention_summary with finance / team viewers (no local_private)
    mcp_fin = cns_mcp.CnsMcpServer(
        repo, profile="cos", viewer=fin_viewer, allowed_scopes=frozenset({"public", "mount:finance"})
    )
    mcp_fin_recap = cns_mcp._tool_recap(mcp_fin, {"epic": "EPIC_020_FIN"})
    assert mcp_fin_recap["found"] is True
    assert "FinanceCardVisible" in json.dumps(mcp_fin_recap)
    assert "repo_root" not in mcp_fin_recap
    mcp_fin_deny = cns_mcp._tool_recap(mcp_fin, {"epic": "EPIC_030_LEG"})
    assert mcp_fin_deny["found"] is False
    mcp_fin_att = cns_mcp._tool_attention_summary(mcp_fin, {})
    assert "FinanceCardVisible" in json.dumps(mcp_fin_att)
    assert "LegalCardDenied" not in json.dumps(mcp_fin_att)
    assert "ConfidentialVaultSecretCard" not in json.dumps(mcp_fin_att)
    assert "repo_root" not in mcp_fin_att

    mcp_team = cns_mcp.CnsMcpServer(
        repo, profile="cloud_worker", allowed_scopes=frozenset({"public", "repo_private"})
    )
    mcp_team_recap = cns_mcp._tool_recap(mcp_team, {"epic": "EPIC_010_TEM"})
    assert mcp_team_recap["found"] is True
    assert "TeamCardVisible" in json.dumps(mcp_team_recap)
    assert "repo_root" not in mcp_team_recap
    mcp_team_lp = cns_mcp._tool_recap(mcp_team, {"epic": "EPIC_999_PRV"})
    assert mcp_team_lp["found"] is False
