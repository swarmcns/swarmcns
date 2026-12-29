"""Regression tests for SwarmCNS v2.15.0 HTTP MCP write-scope, DOC-21 standing streams, service rate limits, and follow-on dedup fixes."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
HOOKS_DIR = REPO_ROOT / "plugins" / "antigravity-swarmcns" / "hooks"
HARVEST_HOOK = HOOKS_DIR / "cns_followon_harvest.py"

for _p in (REPO_ROOT, FRAMEWORK_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_doctor  # noqa: E402
import cns_followon  # noqa: E402
import cns_mcp  # noqa: E402
import cns_mcp_http  # noqa: E402
import cns_privacy  # noqa: E402
import cns_service  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_private_team_repo(tmp_path: Path, *, multi_user: bool = False) -> Path:
    repo = tmp_path / ("team_mu_repo" if multi_user else "team_repo")
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True, capture_output=True)
    (repo / ".gitignore").write_text(
        ".cns-board/\n.cns-local/\n.eos-board/\n.eos-local/\ninternal/private/\n",
        encoding="utf-8",
    )
    (repo / "cns").mkdir(exist_ok=True)
    team_mode = "multi_user" if multi_user else "solo"
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "privacy:\n"
        "  repo_posture: private_team\n"
        "team:\n"
        f"  mode: {team_mode}\n"
        "streams:\n"
        "  - id: notes\n"
        "    path: specs/EPIC_001_PRV\n"
        "    visibility: repo_private\n"
        "    private: false\n"
        "  - id: local_sec\n"
        "    path: internal/private/EPIC_002_LOC\n"
        "    visibility: local_private\n"
        "    private: true\n",
        encoding="utf-8",
    )
    ep_prv_dir = repo / "specs" / "EPIC_001_PRV"
    epic_mod.init_epic(ep_prv_dir, "EPIC_001_PRV", "Team Private Notes", light=False)
    ep_prv = epic_mod.load_epic(ep_prv_dir, repo_root=repo)
    epic_mod.new_card(
        ep_prv,
        "S1-01",
        "Existing team private card",
        "S1",
        None,
        None,
        None,
        None,
        [],
        [],
        [],
        [],
        "Baseline private card.",
        acceptance=["- [ ] Done"],
    )

    ep_loc_dir = repo / "internal" / "private" / "EPIC_002_LOC"
    epic_mod.init_epic(ep_loc_dir, "EPIC_002_LOC", "Local Private Stream", light=False)
    ep_loc = epic_mod.load_epic(ep_loc_dir, repo_root=repo)
    epic_mod.new_card(
        ep_loc,
        "S1-01",
        "Local private card",
        "S1",
        None,
        None,
        None,
        None,
        [],
        [],
        [],
        [],
        "Local-only card.",
        acceptance=["- [ ] Done"],
        visibility="local_private",
    )

    (repo / ".cns-board").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repo), "add", ".gitignore", "cns/cns_repo_config.yaml", "specs/EPIC_001_PRV"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    return repo


def _make_http_server(
    repo: Path,
    *,
    profile: str,
    allowed_scopes: tuple[str, ...] | None,
) -> cns_mcp.CnsMcpServer:
    srv = cns_mcp.CnsMcpServer(
        repo,
        profile=profile,
        agent=f"http-{profile}",
        allowed_scopes=allowed_scopes,
    )
    srv.is_http = True  # type: ignore[attr-defined]
    srv.cns_mcp_http_profile = profile  # type: ignore[attr-defined]
    return srv


# ---------------------------------------------------------------------------
# 1. HTTP MCP Write Tools on repo_private Streams
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile", ["cos", "core", "full"])
def test_http_mcp_write_tools_allow_repo_private_with_scoped_token(tmp_path: Path, profile: str) -> None:
    repo = _init_private_team_repo(tmp_path, multi_user=False)
    srv = _make_http_server(repo, profile=profile, allowed_scopes=("public", "repo_private"))

    new_res = cns_mcp._tool_new_card(
        srv,
        {
            "epic": "EPIC_001_PRV",
            "card_id": "S1-02",
            "title": f"HTTP {profile} created card",
            "stage": "S1",
            "scope": "Created over HTTP MCP on repo_private stream.",
        },
    )
    assert new_res["ok"] is True
    assert new_res["card_id"] == "S1-02"

    cmt_res = cns_mcp._tool_comment(
        srv,
        {"epic": "EPIC_001_PRV", "card_id": "S1-02", "message": "HTTP comment works"},
    )
    assert cmt_res["card_id"] == "S1-02"
    assert "HTTP comment works" in str(cmt_res)

    st_res = cns_mcp._tool_card_status(
        srv,
        {"epic": "EPIC_001_PRV", "card_id": "S1-02", "status": "blocked", "note": "Waiting on upstream artifact"},
    )
    assert st_res["ok"] is True

    bug_res = cns_mcp._tool_bug(
        srv,
        {
            "epic": "EPIC_001_PRV",
            "title": f"HTTP {profile} bug",
            "severity": "P2",
            "scope": "Scoped repo_private bug.",
        },
    )
    assert bug_res["ok"] is True

    chk_res = cns_mcp._tool_checkpoint(srv, {"epic": "EPIC_001_PRV"})
    assert chk_res["ok"] is True


def test_http_mcp_jsonrpc_e2e_write_repo_private_and_read_stays_fail_closed(tmp_path: Path) -> None:
    repo = _init_private_team_repo(tmp_path, multi_user=False)
    tok_info = cns_mcp_http.ensure_mcp_http_token(
        repo,
        label="scoped-cos",
        profile="cos",
        allowed_scopes=["public", "repo_private"],
    )
    raw_tok = str(tok_info["token"])

    # Real JSON-RPC tools/call (enforcing additionalProperties: false) succeeds on repo_private
    create_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "cns_new_card",
                "arguments": {
                    "epic": "EPIC_001_PRV",
                    "card_id": "S1-09",
                    "title": "JSON-RPC HTTP repo_private card",
                    "stage": "S1",
                    "scope": "Verified through full HTTP JSON-RPC dispatch.",
                },
            },
        }
    ).encode("utf-8")
    r_create = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {raw_tok}",
        body_bytes=create_req,
        profile="cos",
        audit=False,
    )
    assert r_create["status_code"] == 200
    assert r_create["body"]["result"].get("isError") is not True
    create_payload = json.loads(r_create["body"]["result"]["content"][0]["text"])
    assert create_payload["ok"] is True
    assert create_payload["card_id"] == "S1-09"

    # Real JSON-RPC tools/call to local_private is still denied with PrivacyPolicyError
    loc_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "cns_comment",
                "arguments": {
                    "epic": "EPIC_002_LOC",
                    "card_id": "S1-01",
                    "message": "Should be blocked",
                },
            },
        }
    ).encode("utf-8")
    r_loc = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {raw_tok}",
        body_bytes=loc_req,
        profile="cos",
        audit=False,
    )
    assert r_loc["status_code"] == 200
    assert r_loc["body"]["result"].get("isError") is True

    # Real JSON-RPC read without exclude_private=False stays fail-closed to public-only
    read_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "cns_overview",
                "arguments": {},
            },
        }
    ).encode("utf-8")
    r_read = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {raw_tok}",
        body_bytes=read_req,
        profile="cos",
        audit=False,
    )
    assert r_read["status_code"] == 200
    ov_payload = json.loads(r_read["body"]["result"]["content"][0]["text"])
    assert ov_payload["exclude_private"] is True
    assert "EPIC_001_PRV" not in json.dumps(ov_payload)


def test_http_mcp_write_tools_preserve_all_fail_closed_security_invariants(tmp_path: Path) -> None:
    repo = _init_private_team_repo(tmp_path, multi_user=False)
    srv_scoped = _make_http_server(repo, profile="cos", allowed_scopes=("public", "repo_private"))

    # 1. local_private remains blocked when token only has ["public", "repo_private"]
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_new_card(
            srv_scoped,
            {
                "epic": "EPIC_002_LOC",
                "card_id": "S1-02",
                "title": "Should fail on local_private",
                "stage": "S1",
                "scope": "Denied.",
            },
        )
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_comment(
            srv_scoped,
            {"epic": "EPIC_002_LOC", "card_id": "S1-01", "message": "Denied"},
        )

    # 2. HTTP reads STILL fail closed to public-only unless exclude_private=False is passed
    assert cns_mcp._resolve_exclude_private_req(srv_scoped, {}) is True
    assert cns_mcp._resolve_exclude_private_req(srv_scoped, {}, for_write=False) is True
    assert cns_mcp._resolve_exclude_private_req(srv_scoped, {}, for_write=True) is False
    assert cns_mcp._resolve_exclude_private_req(srv_scoped, {"exclude_private": False}, for_write=False) is False

    # 3. Explicit exclude_private=True always fails closed even on writes
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_comment(
            srv_scoped,
            {"epic": "EPIC_001_PRV", "card_id": "S1-01", "message": "Denied", "exclude_private": True},
        )

    # 4. allowed_scopes=None on HTTP fails closed on writes
    srv_none = _make_http_server(repo, profile="cos", allowed_scopes=None)
    assert cns_mcp._resolve_exclude_private_req(srv_none, {}, for_write=True) is True
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_comment(
            srv_none,
            {"epic": "EPIC_001_PRV", "card_id": "S1-01", "message": "Denied"},
        )

    # 5. allowed_scopes=["public"] fails closed on repo_private writes
    srv_pub = _make_http_server(repo, profile="cos", allowed_scopes=("public",))
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_comment(
            srv_pub,
            {"epic": "EPIC_001_PRV", "card_id": "S1-01", "message": "Denied"},
        )

    # 6. readonly / inbox_only / owner_readonly fail closed even with for_write=True
    for ro_prof in ("readonly", "inbox_only", "owner_readonly"):
        srv_ro = _make_http_server(repo, profile=ro_prof, allowed_scopes=("public", "repo_private"))
        assert cns_mcp._resolve_exclude_private_req(srv_ro, {}, for_write=True) is True

    # 7. multi_user mode fails closed on repo_private writes
    repo_mu = _init_private_team_repo(tmp_path, multi_user=True)
    srv_mu = _make_http_server(repo_mu, profile="cos", allowed_scopes=("public", "repo_private"))
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_comment(
            srv_mu,
            {"epic": "EPIC_001_PRV", "card_id": "S1-01", "message": "Denied in multi_user"},
        )


# ---------------------------------------------------------------------------
# 2. cns doctor DOC-21 Standing Stream Exemption
# ---------------------------------------------------------------------------


def test_doctor_doc21_exempts_standing_stream_but_flags_finite_completed_epic(tmp_path: Path) -> None:
    repo = tmp_path / "doc21_repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True, capture_output=True)
    (repo / ".gitignore").write_text(".cns-board/\n.cns-local/\n", encoding="utf-8")
    (repo / "cns").mkdir(exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "streams:\n"
        "  - id: registry\n"
        "    path: specs/EPIC_001_REG\n"
        "    stream_kind: standing_stream\n"
        "    private: false\n"
        "  - id: finite\n"
        "    path: specs/EPIC_002_FIN\n"
        "    private: false\n",
        encoding="utf-8",
    )

    for eid, title, cid in (
        ("EPIC_001_REG", "Standing Registry Stream", "S1-01"),
        ("EPIC_002_FIN", "Finite Delivery Epic", "S1-01"),
    ):
        ep_dir = repo / "specs" / eid
        epic_mod.init_epic(ep_dir, eid, title, light=False)
        ep = epic_mod.load_epic(ep_dir, repo_root=repo)
        epic_mod.new_card(
            ep,
            cid,
            f"Completed card in {eid}",
            "S1",
            None,
            None,
            None,
            None,
            [],
            [],
            [],
            [],
            "Done card.",
            status="done",
            acceptance=["- [x] Done"],
        )

    findings, _meta = cns_doctor._scan_shipped_closeout_doc21(repo, epic_mod=epic_mod)
    doc21_epics = {
        (f.get("details") or {}).get("epic_id")
        for f in findings
        if f.get("code") == "DOC-21" and f.get("category") == "completed_epic_active"
    }
    assert "EPIC_001_REG" not in doc21_epics
    assert "EPIC_002_FIN" in doc21_epics


# ---------------------------------------------------------------------------
# 3. cns service --mcp-rate-limit + HTTP MCP Authenticated Write Burst
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("os_name", ["macos", "linux", "windows"])
def test_service_render_emits_mcp_rate_limit_across_platforms(tmp_path: Path, os_name: str) -> None:
    repo = _init_private_team_repo(tmp_path)
    res = cns_service.render_service_configs(
        repo,
        os_name=os_name,
        services=["mcp_http"],
        target_dir=tmp_path / f"svc_{os_name}",
        mcp_port=8799,
        mcp_profile="cos",
        mcp_rate_limit=300,
    )
    assert res["ok"] is True
    assert res["mcp_rate_limit"] == 300
    svc = res["services"][0]
    assert "--rate-limit" in svc["program_arguments"]
    idx = svc["program_arguments"].index("--rate-limit")
    assert svc["program_arguments"][idx + 1] == "300"
    assert "300" in svc["content"]

    with pytest.raises(cns_service.ServiceValidationError):
        cns_service.render_service_configs(
            repo,
            os_name=os_name,
            services=["mcp_http"],
            target_dir=tmp_path / f"svc_bad_{os_name}",
            mcp_rate_limit=0,
        )


def test_mcp_http_write_profiles_receive_burst_allowance_while_readonly_stays_strict(tmp_path: Path) -> None:
    repo = _init_private_team_repo(tmp_path)
    cos_tok = str(cns_mcp_http.ensure_mcp_http_token(repo, label="bulk-bot", profile="cos")["token"])
    ro_tok = str(cns_mcp_http.ensure_mcp_http_token(repo, label="reader", profile="owner_readonly")["token"])
    ping_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8")

    # cos gets 3x burst allowance (base=2 -> 6 requests succeed, 7th hits 429)
    cos_limiter = cns_mcp_http.McpHttpRateLimiter(max_requests=2, window_seconds=60.0)
    for _ in range(6):
        r = cns_mcp_http.process_mcp_http_request(
            repo,
            host="127.0.0.1",
            auth_header=f"Bearer {cos_tok}",
            body_bytes=ping_body,
            profile="cos",
            rate_limiter=cos_limiter,
            audit=False,
        )
        assert r["status_code"] == 200
    r7 = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {cos_tok}",
        body_bytes=ping_body,
        profile="cos",
        rate_limiter=cos_limiter,
        audit=False,
    )
    assert r7["status_code"] == 429
    assert r7["decision"] == "deny_rate_limited_429"

    # owner_readonly stays strictly at base=2 (3rd hits 429)
    ro_limiter = cns_mcp_http.McpHttpRateLimiter(max_requests=2, window_seconds=60.0)
    for _ in range(2):
        r = cns_mcp_http.process_mcp_http_request(
            repo,
            host="127.0.0.1",
            auth_header=f"Bearer {ro_tok}",
            body_bytes=ping_body,
            profile="owner_readonly",
            rate_limiter=ro_limiter,
            audit=False,
        )
        assert r["status_code"] == 200
    r3 = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {ro_tok}",
        body_bytes=ping_body,
        profile="owner_readonly",
        rate_limiter=ro_limiter,
        audit=False,
    )
    assert r3["status_code"] == 429


# ---------------------------------------------------------------------------
# 4. Auto-Follow-On Harvester Noise Suppression
# ---------------------------------------------------------------------------


def test_followon_harvester_skips_open_card_summaries_and_other_repo_notes(tmp_path: Path) -> None:
    repo = _init_private_team_repo(tmp_path)
    ep = epic_mod.load_epic(repo / "specs" / "EPIC_001_PRV", repo_root=repo)
    epic_mod.new_card(
        ep,
        "S2-02",
        "Open wave card A",
        "S2",
        None,
        None,
        None,
        None,
        [],
        [],
        [],
        [],
        "Open work.",
        status="todo",
        acceptance=["- [ ] Done"],
    )
    epic_mod.new_card(
        ep,
        "S2-03",
        "Open wave card B",
        "S2",
        None,
        None,
        None,
        None,
        [],
        [],
        [],
        [],
        "Open work.",
        status="in_progress",
        acceptance=["- [ ] Done"],
    )

    msg = (
        "Summary complete.\n\n"
        "## Follow-on tasks (explicit + implied)\n"
        "- Continue remaining epic work on S2-02 and S2-03\n"
        "- `S2-02` / `S2-03`: Already tracked wave cards\n"
        "- Review EPIC_001_PRV/S2-02 rollout checklist\n"
        "- Other repo (report-only): Bump SDK version in sibling repo (not edited)\n"
        "- Report-only note for external repo: check docs link\n"
        "- **Explicit:** Add retry backoff metric for bulk imports\n"
    )

    res = cns_followon.harvest_followons_from_text(
        repo,
        msg,
        source_session="sess-1",
        source_agent="worker-1",
    )
    assert res["ok"] is True
    assert res["added"] == 1
    assert res["skipped_existing_card"] >= 2
    assert [it["title"] for it in res["items"]] == ["Add retry backoff metric for bulk imports"]

    # Cross-session identical title with different source_card/kind deduplicates cleanly
    res_dup = cns_followon.harvest_followons_from_text(
        repo,
        "## Follow-on tasks\n- **Implied:** Add retry backoff metric for bulk imports\n",
        source_session="sess-2",
        source_agent="worker-2",
        source_card="S1-01",
    )
    assert res_dup["added"] == 0
    assert res_dup["skipped_duplicate"] == 1

    # Pure-stdlib Stop hook matches exact same noise suppression behavior
    hook_repo = _init_private_team_repo(tmp_path / "hook_sub")
    hook_ep = epic_mod.load_epic(hook_repo / "specs" / "EPIC_001_PRV", repo_root=hook_repo)
    epic_mod.new_card(
        hook_ep,
        "S2-02",
        "Open wave card A",
        "S2",
        None,
        None,
        None,
        None,
        [],
        [],
        [],
        [],
        "Open work.",
        status="todo",
        acceptance=["- [ ] Done"],
    )
    proc = subprocess.run(
        [sys.executable, str(HARVEST_HOOK)],
        input=json.dumps(
            {
                "cwd": str(hook_repo),
                "conversationId": "hook-sess-1",
                "last_assistant_message": msg,
            }
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    harvested = cns_followon.list_followons(hook_repo)
    assert [it["title"] for it in harvested] == ["Add retry backoff metric for bulk imports"]


# ---------------------------------------------------------------------------
# 5. Verifier Delta Regressions (P1-OPS-01, P1-OPS-02, P1-OPS-03, P2-OPS-01)
# ---------------------------------------------------------------------------


def test_http_mcp_adjudicate_conflict_apply_false_stays_fail_closed_and_followons_work(tmp_path: Path) -> None:
    repo = _init_private_team_repo(tmp_path, multi_user=False)
    srv = _make_http_server(repo, profile="cos", allowed_scopes=("public", "repo_private"))

    # P1-OPS-01: cns_adjudicate_conflict(apply=False) is a read preview and MUST fail closed on HTTP
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_adjudicate_conflict(
            srv,
            {"epic": "EPIC_001_PRV", "card_a": "S1-01", "card_b": "S1-01", "apply": False},
        )

    # P1-OPS-02: cns_followon_add and cns_followon_resolve work on repo_private over HTTP MCP
    add_res = cns_mcp._tool_followon_add(
        srv,
        {
            "kind": "explicit",
            "title": "Team private follow-on over HTTP",
            "visibility": "repo_private",
        },
    )
    assert add_res["ok"] is True
    fid = add_res["followon"]["id"]

    res_res = cns_mcp._tool_followon_resolve(
        srv,
        {
            "followon_id": fid,
            "action": "done",
            "resolution": "Resolved over HTTP MCP",
        },
    )
    assert res_res["ok"] is True

    # P1-OPS-02: single-epic repo_private auto-resolution works across claim AND release without epic arg
    single_repo = tmp_path / "single_prv_repo"
    single_repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(single_repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(single_repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(single_repo), "config", "user.name", "Test User"], check=True, capture_output=True)
    (single_repo / ".gitignore").write_text(".cns-board/\n.cns-local/\n", encoding="utf-8")
    (single_repo / "cns").mkdir(exist_ok=True)
    (single_repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "privacy:\n"
        "  repo_posture: private_team\n"
        "streams:\n"
        "  - id: notes\n"
        "    path: specs/EPIC_001_PRV\n"
        "    visibility: repo_private\n"
        "    private: false\n",
        encoding="utf-8",
    )
    ep_dir = single_repo / "specs" / "EPIC_001_PRV"
    epic_mod.init_epic(ep_dir, "EPIC_001_PRV", "Single Private Stream", light=False)
    ep = epic_mod.load_epic(ep_dir, repo_root=single_repo)
    epic_mod.new_card(
        ep, "S1-01", "Single card", "S1", None, None, None, None, [], [], [], [], "Scope.", acceptance=["- [x] Ok"]
    )
    (single_repo / ".cns-board").mkdir(exist_ok=True)
    (single_repo / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")
    srv_full = _make_http_server(single_repo, profile="full", allowed_scopes=("public", "repo_private"))
    cl = cns_mcp._tool_claim(srv_full, {"card_id": "S1-01"})
    assert cl["ok"] is True
    rl = cns_mcp._tool_release(srv_full, {"card_id": "S1-01", "status": "todo", "note": "Releasing without epic arg"})
    assert rl["ok"] is True


def test_followon_harvester_preserves_closed_epic_card_refs_and_nested_parity(tmp_path: Path) -> None:
    repo = _init_private_team_repo(tmp_path)
    # Create a nested 3-level active epic (specs/INCOMPLETE/IN-PROCESS/EPIC_003_NST) with open S3-01
    nst_dir = repo / "specs" / "INCOMPLETE" / "IN-PROCESS" / "EPIC_003_NST"
    epic_mod.init_epic(nst_dir, "EPIC_003_NST", "Nested Active Epic", light=False)
    nst_ep = epic_mod.load_epic(nst_dir, repo_root=repo)
    epic_mod.new_card(
        nst_ep, "S3-01", "Nested open card", "S3", None, None, None, None, [], [], [], [], "Open.", status="todo", acceptance=["- [ ] Ok"]
    )
    # Create a closed epic EPIC_004_DON with DONE S1-01 (note EPIC_001_PRV also has an OPEN S1-01!)
    don_dir = repo / "specs" / "EPIC_004_DON"
    epic_mod.init_epic(don_dir, "EPIC_004_DON", "Done Epic", light=False)
    don_ep = epic_mod.load_epic(don_dir, repo_root=repo)
    epic_mod.new_card(
        don_ep, "S1-01", "Done card", "S1", None, None, None, None, [], [], [], [], "Done.", status="done", acceptance=["- [x] Ok"]
    )

    msg = (
        "## Follow-on tasks\n"
        "- Continue nested work on S3-01\n"
        "- Add benchmark after EPIC_004_DON/S1-01\n"
    )
    # Core harvester skips nested open S3-01, keeps explicit closed EPIC_004_DON/S1-01
    res = cns_followon.harvest_followons_from_text(repo, msg, source_session="s-nested", source_agent="w1")
    assert [it["title"] for it in res["items"]] == ["Add benchmark after EPIC_004_DON/S1-01"]

    # Pure-stdlib Stop hook matches exact same nested + explicit closed-epic behavior
    hook_res = subprocess.run(
        [sys.executable, str(HARVEST_HOOK)],
        input=json.dumps({"cwd": str(repo), "conversationId": "s-nested-hook", "last_assistant_message": msg}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert hook_res.returncode == 0
    all_titles = [it["title"] for it in cns_followon.list_followons(repo)]
    assert all_titles == ["Add benchmark after EPIC_004_DON/S1-01"]


def test_migrate_launchd_validates_mcp_rate_limit_before_mutation(tmp_path: Path) -> None:
    repo = _init_private_team_repo(tmp_path)
    la_dir = tmp_path / "LaunchAgents"
    la_dir.mkdir()
    legacy = la_dir / "dev.epicos.mcp_http.plist"
    legacy.write_text("<plist><dict><key>Label</key><string>dev.epicos.mcp_http</string></dict></plist>", encoding="utf-8")

    # dry_run=True MUST reject invalid mcp_rate_limit
    with pytest.raises(cns_service.ServiceValidationError):
        cns_service.migrate_launchd_services(repo, launch_agents_dir=la_dir, dry_run=True, mcp_rate_limit=0)

    # dry_run=False MUST reject BEFORE unlinking legacy plist
    with pytest.raises(cns_service.ServiceValidationError):
        cns_service.migrate_launchd_services(repo, launch_agents_dir=la_dir, dry_run=False, activate=False, mcp_rate_limit=0)
    assert legacy.is_file()

