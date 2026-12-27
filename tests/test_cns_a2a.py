# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Sandbox-safe tests for framework/cns_a2a.py and A2aProfileGateMatrix (#105).

All HTTP/JSON-RPC routing is exercised in-process via ``A2aServer.handle_request``
with ZERO loopback socket binds.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import itertools
import json
import os
from pathlib import Path
import stat
import sys
from unittest import mock

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_a2a  # noqa: E402
import cns_mcp  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_repo_with_epic(tmp_path: Path) -> Path:
    """Create a minimal SwarmCNS repo with one public epic/card and one local_private epic/card."""
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_name: test-a2a\nprivacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    pub_work = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work"
    pub_work.mkdir(parents=True)
    (repo / "specs" / "EPIC_001_PUB" / "_cns" / "STATE.md").write_text(
        "# EPIC_001_PUB\nstatus: active\n",
        encoding="utf-8",
    )
    (repo / "specs" / "EPIC_001_PUB" / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n",
        encoding="utf-8",
    )
    (pub_work / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        "title: Public ready task\n"
        "stage: S1\n"
        "status: todo\n"
        "scope_id: public\n"
        "depends_on: []\n"
        "created: '2026-12-27'\n"
        "updated: '2026-12-27'\n"
        "---\n\n"
        "# S1-01\n\nPublic acceptance criteria.\n",
        encoding="utf-8",
    )

    # Private epic/card inside .cns-local/private/
    priv_work = repo / ".cns-local" / "private" / "EPIC_002_PRV" / "_cns" / "work"
    priv_work.mkdir(parents=True)
    (priv_work / "P1-01.md").write_text(
        "---\n"
        "id: P1-01\n"
        "title: SECRET_INTERNAL_CANARY_TITLE\n"
        "stage: P1\n"
        "status: todo\n"
        "scope_id: local_private\n"
        "depends_on: []\n"
        "created: '2026-12-27'\n"
        "updated: '2026-12-27'\n"
        "---\n\n"
        "# P1-01\n\nSECRET_INTERNAL_CANARY_BODY\n",
        encoding="utf-8",
    )
    return repo


def _rpc(method: str, params: dict | None = None, req_id: int | str = 1) -> bytes:
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params if params is not None else {},
        }
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# 1. Exhaustive Finite-Domain Gate Tests (all 8,192 states matching Lean #105)
# ---------------------------------------------------------------------------


def test_evaluate_a2a_profile_gate_exhaustive_8192_states() -> None:
    count = 0
    for (
        tok_prof,
        srv_prof,
        skill_tier,
        loopback,
        tok_live,
        escape,
        scope_ok,
        req_local_priv,
        policy_ok,
        needs_human,
    ) in itertools.product(
        cns_a2a.VALID_A2A_PROFILES,
        cns_a2a.VALID_A2A_PROFILES,
        cns_a2a.VALID_A2A_SKILL_TIERS,
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
    ):
        count += 1
        decision = cns_a2a.evaluate_a2a_profile_gate(
            tok_prof,
            srv_prof,
            skill_tier,
            loopback,
            tok_live,
            escape,
            scope_ok,
            req_local_priv,
            policy_ok,
            needs_human,
        )
        assert decision in cns_a2a.A2A_GATE_DECISIONS

        # Invariant (5): non-loopback without opt-in always denies.
        if not loopback:
            assert decision == "deny_non_loopback_bind"
            continue

        # Invariant (6): invalid/expired token always denies.
        if not tok_live:
            assert decision == "deny_invalid_token_or_ttl"
            continue

        # Invariants (7)-(8): human-only escapes unconditionally denied.
        if escape or skill_tier == "human_only_escape":
            assert decision == "deny_human_only_escape"
            continue

        # Invariants (9)-(10): scope noninterference & cloud_worker != local_private.
        if not scope_ok or (tok_prof == "cloud_worker" and req_local_priv):
            assert decision == "deny_scope_noninterference"
            continue

        # Monotonic ceiling clamping.
        if not cns_a2a.profile_leq(tok_prof, srv_prof):
            assert decision == "deny_profile_ceiling"
            continue

        # Invariants (11)-(12): skill tier allowed per profile.
        if not cns_a2a.skill_tier_allowed(tok_prof, skill_tier):
            assert decision == "deny_skill_tier"
            continue
        if tok_prof == "readonly":
            assert skill_tier == "read"
        if tok_prof == "cloud_worker":
            assert skill_tier != "execution_claim"

        # Action policy.
        if not policy_ok:
            assert decision == "deny_action_policy"
            continue

        # Invariant (13): human gate returns input-required, never allow_dispatch.
        if needs_human:
            assert decision == "return_input_required"
            continue

        # Invariant (14): allow_dispatch iff all invariants hold.
        assert decision == "allow_dispatch"

    assert count == 8192


def test_profile_leq_partial_order_and_monotonic_chain() -> None:
    for p in cns_a2a.VALID_A2A_PROFILES:
        assert cns_a2a.profile_leq(p, p) is True
    assert cns_a2a.profile_leq("cloud_worker", "core") is True
    assert cns_a2a.profile_leq("core", "full") is True
    assert cns_a2a.profile_leq("cloud_worker", "full") is True
    assert cns_a2a.profile_leq("readonly", "core") is True
    assert cns_a2a.profile_leq("readonly", "full") is True
    assert cns_a2a.profile_leq("full", "core") is False
    assert cns_a2a.profile_leq("core", "cloud_worker") is False
    assert cns_a2a.profile_leq("core", "readonly") is False
    assert cns_a2a.profile_leq("cloud_worker", "readonly") is False
    assert cns_a2a.profile_leq("readonly", "cloud_worker") is False


def test_invalid_gate_inputs_fail_loudly() -> None:
    with pytest.raises(ValueError):
        cns_a2a.evaluate_a2a_profile_gate("bogus", "core", "read", True, True, False, True, False, True, False)
    with pytest.raises(ValueError):
        cns_a2a.evaluate_a2a_profile_gate("core", "bogus", "read", True, True, False, True, False, True, False)
    with pytest.raises(ValueError):
        cns_a2a.evaluate_a2a_profile_gate("core", "core", "bogus", True, True, False, True, False, True, False)


# ---------------------------------------------------------------------------
# 2. Loopback-First Bind & Token Store Hygiene (0o600, SHA-256, TTL, Scopes)
# ---------------------------------------------------------------------------


def test_loopback_first_bind_enforcement(tmp_path: Path) -> None:
    repo = _make_repo_with_epic(tmp_path)
    for host in ("127.0.0.1", "::1", "localhost"):
        srv = cns_a2a.A2aServer(repo, host=host, port=0)
        assert srv.host == host

    for bad_host in ("0.0.0.0", "::", "192.168.1.5", "example.com"):
        with pytest.raises(cns_a2a.A2aBindError):
            cns_a2a.A2aServer(repo, host=bad_host, port=8768)

    opt_in = cns_a2a.A2aServer(repo, host="0.0.0.0", port=8768, allow_non_loopback=True)
    assert opt_in.is_loopback_or_opt_in is True


def test_token_store_0600_sha256_ttl_and_revocation(tmp_path: Path) -> None:
    repo = _make_repo_with_epic(tmp_path)

    # Default scope strictly public.
    tok = cns_a2a.create_a2a_token(repo, label="reader", profile="readonly")
    assert tok["ok"] and tok["created"] and tok["token"].startswith("cns_a2a_")
    assert tok["allowed_scopes"] == ["public"]

    tok_path = Path(tok["token_path"])
    raw_file = tok_path.read_text(encoding="utf-8")
    assert tok["token"] not in raw_file  # plaintext NEVER persisted
    assert tok["fingerprint"] in raw_file
    if os.name != "nt":
        assert (stat.S_IMODE(tok_path.stat().st_mode) & 0o077) == 0

    # Metadata listing exposes zero plaintext token or SHA-256 digest.
    listed = cns_a2a.list_a2a_tokens(repo)
    assert listed["ok"] and listed["token_store_valid"]
    assert tok["token"] not in json.dumps(listed)
    assert "token_sha256" not in json.dumps(listed)

    # cloud_worker TTL bounds & local_private forbidden.
    with pytest.raises(ValueError):
        cns_a2a.create_a2a_token(repo, label="cw-short", profile="cloud_worker", ttl_seconds=30)
    with pytest.raises(ValueError):
        cns_a2a.create_a2a_token(repo, label="cw-long", profile="cloud_worker", ttl_seconds=86401)
    with pytest.raises(ValueError):
        cns_a2a.create_a2a_token(
            repo,
            label="cw-priv",
            profile="cloud_worker",
            allowed_scopes=["public", "local_private"],
            ttl_seconds=300,
        )

    cw = cns_a2a.create_a2a_token(repo, label="cw-ok", profile="cloud_worker", ttl_seconds=120)
    assert cns_a2a.verify_a2a_bearer(repo, cw["token"])["valid"] is True
    future = datetime.now(timezone.utc) + timedelta(seconds=125)
    expired = cns_a2a.verify_a2a_bearer(repo, cw["token"], now=future)
    assert expired["valid"] is False
    assert expired["reason"] == "token_expired"

    # Revocation fails closed.
    rev = cns_a2a.revoke_a2a_token(repo, label="reader")
    assert rev["revoked"] is True
    assert cns_a2a.verify_a2a_bearer(repo, tok["token"])["valid"] is False

    # Insecure permissions fail closed.
    if os.name != "nt":
        os.chmod(tok_path, 0o644)
        res = cns_a2a.verify_a2a_bearer(repo, cw["token"])
        assert res["valid"] is False
        assert "insecure_mode" in res["reason"]
        os.chmod(tok_path, 0o600)


# ---------------------------------------------------------------------------
# 3. Agent Card Privacy (Zero Scope / Custom-Mount Enumeration Oracle)
# ---------------------------------------------------------------------------


def test_agent_card_public_only_zero_scope_enumeration(tmp_path: Path) -> None:
    repo = _make_repo_with_epic(tmp_path)
    # Create a custom mount/private scope file that must NEVER leak into agent.json.
    secret_cfg = repo / ".cns-local" / "cns_local_streams.yaml"
    secret_cfg.parent.mkdir(parents=True, exist_ok=True)
    secret_cfg.write_text("streams:\n  mount:ultra_secret_vault:\n    path: secret\n", encoding="utf-8")
    cns_a2a.create_a2a_token(
        repo,
        label="tok-secret-mount",
        profile="core",
        allowed_scopes=["public", "local_private", "mount:ultra_secret_vault"],
    )

    srv = cns_a2a.A2aServer(repo, profile="core")
    code, headers, card = srv.handle_request("GET", "/.well-known/agent.json")
    assert code == 200
    assert headers["Cache-Control"] == "no-store"

    expected_skills = {
        "triage_ready_cards",
        "read_frontier",
        "claim_and_verify_card",
        "blind_audit_card",
        "recall_memory",
    }
    assert {s["id"] for s in card["skills"]} == expected_skills
    assert card["capabilities"]["inputRequired"] is True
    assert card["authentication"]["schemes"] == ["bearer"]

    blob = json.dumps(card)
    for forbidden in (
        "local_private",
        "repo_private",
        "ultra_secret_vault",
        "mount:",
        "tenant:",
        "stream:",
        "tok-secret-mount",
        "SECRET_INTERNAL_CANARY",
    ):
        assert forbidden not in blob

    # Non-GET rejected on Agent Card.
    code_post, _, _ = srv.handle_request("POST", "/.well-known/agent.json")
    assert code_post == 405


# ---------------------------------------------------------------------------
# 4. In-Process JSON-RPC Lifecycle, Profile Clamping, Escapes & Scope Isolation
# ---------------------------------------------------------------------------


def test_tasks_send_get_cancel_and_cross_token_isolation(tmp_path: Path) -> None:
    repo = _make_repo_with_epic(tmp_path)
    tok_ro = cns_a2a.create_a2a_token(repo, label="ro1", profile="readonly", allowed_scopes=["public"])
    tok_other = cns_a2a.create_a2a_token(repo, label="ro2", profile="readonly", allowed_scopes=["public"])
    srv = cns_a2a.A2aServer(repo, profile="core")

    # Missing auth -> 401.
    code, _, err = srv.handle_request("POST", "/a2a", body=_rpc("tasks/send", {"skill": "triage_ready_cards"}))
    assert code == 401
    assert err["error"]["code"] == -32001

    # triage_ready_cards succeeds and NEVER leaks local_private canary.
    auth_hdr = {"Authorization": f"Bearer {tok_ro['token']}"}
    code, _, resp = srv.handle_request(
        "POST",
        "/a2a",
        headers=auth_hdr,
        body=_rpc("tasks/send", {"id": "t-ready-1", "skill": "triage_ready_cards", "input": {}}),
    )
    assert code == 200
    task = resp["result"]
    assert task["id"] == "t-ready-1"
    assert task["status"]["state"] == "completed"
    assert "SECRET_INTERNAL_CANARY" not in json.dumps(task)

    # tasks/get works for owning token.
    code, _, g_resp = srv.handle_request("POST", "/a2a", headers=auth_hdr, body=_rpc("tasks/get", {"id": "t-ready-1"}))
    assert code == 200
    assert g_resp["result"]["id"] == "t-ready-1"

    # Cross-token tasks/get fails closed with 404.
    other_hdr = {"Authorization": f"Bearer {tok_other['token']}"}
    code, _, g_other = srv.handle_request("POST", "/a2a", headers=other_hdr, body=_rpc("tasks/get", {"id": "t-ready-1"}))
    assert code == 404
    assert g_other["error"]["code"] == -32004

    # Readonly token cannot invoke mutating/claim skill.
    code, _, err_ro = srv.handle_request(
        "POST",
        "/a2a",
        headers=auth_hdr,
        body=_rpc("tasks/send", {"skill": "claim_and_verify_card", "input": {"card_id": "S1-01"}}),
    )
    assert code == 403
    assert err_ro["error"]["data"]["decision"] == "deny_skill_tier"

    # Requesting uncleared scope fails closed.
    code, _, err_sc = srv.handle_request(
        "POST",
        "/a2a",
        headers=auth_hdr,
        body=_rpc("tasks/send", {"skill": "triage_ready_cards", "requested_scopes": ["local_private"]}),
    )
    assert code == 403
    assert err_sc["error"]["data"]["decision"] == "deny_scope_noninterference"

    # Token exceeding server ceiling fails closed.
    tok_full = cns_a2a.create_a2a_token(repo, label="full1", profile="full", allowed_scopes=["public"])
    srv_ro = cns_a2a.A2aServer(repo, profile="readonly")
    code, _, err_ceil = srv_ro.handle_request(
        "POST",
        "/a2a",
        headers={"Authorization": f"Bearer {tok_full['token']}"},
        body=_rpc("tasks/send", {"skill": "triage_ready_cards"}),
    )
    assert code == 403
    assert err_ceil["error"]["data"]["decision"] == "deny_profile_ceiling"

    # Every HUMAN_ONLY_ESCAPE_TOOLS entry is unconditionally denied even for full token on full server.
    srv_full = cns_a2a.A2aServer(repo, profile="full")
    for esc_tool in ("cns_trust_approve", "cns_sandbox_shell", "cns_email_send", "cns_privacy_relax"):
        assert esc_tool in cns_mcp.HUMAN_ONLY_ESCAPE_TOOLS
        code, _, err_esc = srv_full.handle_request(
            "POST",
            "/a2a",
            headers={"Authorization": f"Bearer {tok_full['token']}"},
            body=_rpc("tasks/send", {"skill": esc_tool}),
        )
        assert code == 403
        assert err_esc["error"]["data"]["decision"] == "deny_human_only_escape"

    # Audit log exists, is 0o600, and contains zero raw bearer tokens.
    audit_path = repo / ".cns-local" / "a2a_audit.jsonl"
    assert audit_path.exists()
    audit_txt = audit_path.read_text(encoding="utf-8")
    assert tok_ro["token"] not in audit_txt
    assert tok_full["token"] not in audit_txt
    if os.name != "nt":
        assert (stat.S_IMODE(audit_path.stat().st_mode) & 0o077) == 0


def test_input_required_human_gate_and_cancel(tmp_path: Path) -> None:
    repo = _make_repo_with_epic(tmp_path)
    (repo / "cns" / "action_policy.yaml").write_text(
        "version: '1'\n"
        "default_effect: deny\n"
        "rules:\n"
        "  - id: permit-ready\n"
        "    effect: permit\n"
        "    tool: cns_ready\n"
        "  - id: ask-claim\n"
        "    effect: ask\n"
        "    tool: cns_claim\n"
        "    reason: Requires owner approval before claiming.\n",
        encoding="utf-8",
    )
    tok_core = cns_a2a.create_a2a_token(repo, label="core1", profile="core", allowed_scopes=["public"])
    srv = cns_a2a.A2aServer(repo, profile="core")
    hdrs = {"Authorization": f"Bearer {tok_core['token']}"}

    # Unmatched tool under default_effect: deny is rejected.
    code_deny, _, err_deny = srv.handle_request(
        "POST",
        "/a2a",
        headers=hdrs,
        body=_rpc("tasks/send", {"id": "t-deny-1", "skill": "recall_memory", "input": {"query": "test"}}),
    )
    assert code_deny == 403
    assert err_deny["error"]["data"]["decision"] == "deny_action_policy"

    # ask rule triggers input-required with apr_* request ID.
    code, _, resp = srv.handle_request(
        "POST",
        "/a2a",
        headers=hdrs,
        body=_rpc(
            "tasks/send",
            {"id": "t-ask-1", "skill": "claim_and_verify_card", "input": {"card_id": "S1-01", "epic": "EPIC_001_PUB"}},
        ),
    )
    assert code == 200
    task = resp["result"]
    assert task["status"]["state"] == "input-required"
    assert task["status"]["approval_request_id"].startswith("apr_")

    # Cancel transitions input-required -> canceled.
    code, _, c_resp = srv.handle_request("POST", "/a2a", headers=hdrs, body=_rpc("tasks/cancel", {"id": "t-ask-1"}))
    assert code == 200
    assert c_resp["result"]["status"]["state"] == "canceled"

    # Delegated DEC-* human-gate detection also maps to input-required.
    fake_mcp_res = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {
                        "ok": False,
                        "status": "waiting_human",
                        "decision_id": "DEC-20261227-01",
                        "message": "Blocked on DEC-20261227-01",
                    }
                ),
            }
        ],
        "isError": True,
    }
    with mock.patch.object(cns_mcp.CnsMcpServer, "_handle_tools_call", return_value=fake_mcp_res):
        code, _, dec_resp = srv.handle_request(
            "POST",
            "/a2a",
            headers=hdrs,
            body=_rpc("tasks/send", {"id": "t-dec-1", "skill": "triage_ready_cards"}),
        )
    assert code == 200
    assert dec_resp["result"]["status"]["state"] == "input-required"
    assert dec_resp["result"]["status"]["decision_id"] == "DEC-20261227-01"


def test_rate_limiting_and_cli_subparsers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _make_repo_with_epic(tmp_path)
    tok = cns_a2a.create_a2a_token(repo, label="rl", profile="readonly")
    srv = cns_a2a.A2aServer(repo, profile="readonly", rate_limit_per_min=1, rate_clock=lambda: 100.0)
    hdrs = {"Authorization": f"Bearer {tok['token']}"}

    code1, h1, _ = srv.handle_request("POST", "/a2a", headers=hdrs, body=_rpc("tasks/send", {"skill": "triage_ready_cards"}))
    assert code1 == 200
    assert h1["X-RateLimit-Remaining"] == "0"

    code2, h2, err2 = srv.handle_request("POST", "/a2a", headers=hdrs, body=_rpc("tasks/send", {"skill": "triage_ready_cards"}))
    assert code2 == 429
    assert int(h2["Retry-After"]) >= 1
    assert err2["error"]["code"] == -32029

    # Verify CLI registration contract for epic.py wiring.
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    cns_a2a.register_cli_subparsers(sub)

    args_card = parser.parse_args(["a2a", "card", "--profile", "core"])
    assert cns_a2a.cmd_a2a(args_card, repo_root=repo) == 0
    out_card = json.loads(capsys.readouterr().out)
    assert out_card["supportedProfileCeiling"] == "core"

    args_chk = parser.parse_args(["a2a", "serve", "--repo", str(repo), "--check-only"])
    assert cns_a2a.cmd_a2a(args_chk, repo_root=repo) == 0
    out_chk = json.loads(capsys.readouterr().out)
    assert out_chk["ok"] is True

    args_tok_list = parser.parse_args(["a2a", "token", "list", "--repo", str(repo)])
    assert cns_a2a.cmd_a2a(args_tok_list, repo_root=repo) == 0
    out_list = json.loads(capsys.readouterr().out)
    assert out_list["ok"] is True and len(out_list["tokens"]) == 1


def test_http_browser_csrf_content_type_and_socket_peer_guards(tmp_path: Path) -> None:
    repo = _make_repo_with_epic(tmp_path)
    tok = cns_a2a.create_a2a_token(repo, label="csrf", profile="readonly")
    srv = cns_a2a.A2aServer(repo, profile="readonly")

    # Cross-origin browser GET /.well-known/agent.json rejected
    c_orig, _, _ = srv.handle_request("GET", "/.well-known/agent.json", headers={"Origin": "https://evil.example"})
    assert c_orig == 403
    c_null, _, _ = srv.handle_request("GET", "/.well-known/agent.json", headers={"Origin": "null"})
    assert c_null == 403
    c_sfs, _, _ = srv.handle_request("GET", "/.well-known/agent.json", headers={"Sec-Fetch-Site": "cross-site"})
    assert c_sfs == 403

    # POST /a2a with text/plain rejected with 415
    c_ct, _, _ = srv.handle_request(
        "POST",
        "/a2a",
        headers={"Authorization": f"Bearer {tok['token']}", "Content-Type": "text/plain"},
        body=_rpc("tasks/send", {"skill": "triage_ready_cards"}),
    )
    assert c_ct == 415

    # Socket traffic requires Host header and loopback peer IP
    c_nohost, _, _ = srv.handle_request(
        "GET", "/.well-known/agent.json", headers={}, from_http_socket=True, client_ip="127.0.0.1"
    )
    assert c_nohost == 403
    c_peer, _, _ = srv.handle_request(
        "GET", "/.well-known/agent.json", headers={"Host": "127.0.0.1:8768"}, from_http_socket=True, client_ip="10.0.0.5"
    )
    assert c_peer == 403


def test_a2a_ask_approve_and_single_use_resume_e2e(tmp_path: Path) -> None:
    repo = _make_repo_with_epic(tmp_path)
    (repo / "cns" / "action_policy.yaml").write_text(
        "version: '1'\ndefault_effect: deny\nrules:\n"
        "  - id: ask-claim\n    effect: ask\n    tools: ['cns_claim']\n    effect_classes: ['write']\n",
        encoding="utf-8",
    )
    tok = cns_a2a.create_a2a_token(repo, label="builder", profile="core", allowed_scopes=["public"])
    srv = cns_a2a.A2aServer(repo, profile="core")
    hdrs = {"Authorization": f"Bearer {tok['token']}", "Content-Type": "application/json"}

    # 1. Initial claim triggers input-required and mints an apr_* request
    c1, _, r1 = srv.handle_request(
        "POST",
        "/a2a",
        headers=hdrs,
        body=_rpc(
            "tasks/send",
            {
                "skill": "claim_and_verify_card",
                "arguments": {"card_id": "S1-01", "epic": "EPIC_001_PUB", "agent": "a2a-builder"},
            },
        ),
    )
    assert c1 == 200
    assert r1["result"]["status"]["state"] == "input-required"
    apr_id = r1["result"]["status"]["approval_request_id"]
    assert apr_id.startswith("apr_")

    # 2. Human approves -> single-use token succeeds end-to-end without double-consume burn
    import cns_action_policy

    ap = cns_action_policy.approve_action(repo, apr_id, approver="owner")
    token_once = ap["approval_token"]
    c2, _, r2 = srv.handle_request(
        "POST",
        "/a2a",
        headers=hdrs,
        body=_rpc(
            "tasks/send",
            {
                "skill": "claim_and_verify_card",
                "arguments": {
                    "card_id": "S1-01",
                    "epic": "EPIC_001_PUB",
                    "agent": "a2a-builder",
                    "_approval_token": token_once,
                },
            },
        ),
    )
    assert c2 == 200
    assert r2["result"]["status"]["state"] == "completed", r2

    # 3. Replay with the same consumed single-use token is rejected
    c3, _, r3 = srv.handle_request(
        "POST",
        "/a2a",
        headers=hdrs,
        body=_rpc(
            "tasks/send",
            {
                "skill": "claim_and_verify_card",
                "arguments": {
                    "card_id": "S1-01",
                    "epic": "EPIC_001_PUB",
                    "agent": "a2a-builder",
                    "_approval_token": token_once,
                },
            },
        ),
    )
    assert c3 == 403 or r3.get("result", {}).get("status", {}).get("state") != "completed"
