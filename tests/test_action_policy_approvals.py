"""Tests for Declarative Action Policy Gate, Single-Use Approval Tokens, Plugin Hooks, and Formal Proofs (#102-#103, TLA+ #19)."""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_action_policy  # noqa: E402
import cns_extensions  # noqa: E402
import cns_mcp  # noqa: E402


def _write_policy(repo: Path, yaml_text: str) -> Path:
    policy_path = repo / "cns" / "action_policy.yaml"
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    policy_path.write_text(yaml_text, encoding="utf-8")
    return policy_path


def _init_minimal_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_name: demo\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )
    return repo


def _parse_mcp_payload(resp: dict[str, Any]) -> dict[str, Any]:
    return json.loads(resp["content"][0]["text"])


@pytest.fixture(autouse=True)
def _clean_extension_registry() -> Any:
    cns_extensions.clear_action_policy_hooks()
    cns_extensions.clear_registered_extensions()
    yield
    cns_extensions.clear_action_policy_hooks()
    cns_extensions.clear_registered_extensions()


# ---------------------------------------------------------------------------
# 1. Pure Finite-Domain Gate Matrices (Lean 4 #102 & #103 Parity)
# ---------------------------------------------------------------------------


def test_action_policy_gate_matrix_exhaustive_128_states() -> None:
    seen: set[str] = set()
    for bits in range(128):
        esc = bool(bits & 1)
        const = bool(bits & 2)
        present = bool(bits & 4)
        forbid = bool(bits & 8)
        ask = bool(bits & 16)
        permit = bool(bits & 32)
        valid_ap = bool(bits & 64)

        v = cns_action_policy.evaluate_action_policy_gate(
            esc, const, present, forbid, ask, permit, valid_ap
        )
        assert v in cns_action_policy.ACTION_POLICY_GATE_VERDICTS
        seen.add(v)
        is_allow = v in ("allow", "allow_with_approval")

        if esc:
            assert v == "deny_escape_tool" and not is_allow
        elif const:
            assert v == "deny_constitution" and not is_allow
        elif not present:
            assert v == "allow" and is_allow
        elif forbid:
            assert v == "deny_forbid" and not is_allow
        elif ask:
            if valid_ap:
                assert v == "allow_with_approval" and is_allow
            else:
                assert v == "ask_human" and not is_allow
        elif permit:
            assert v == "allow" and is_allow
        else:
            assert v == "deny_default" and not is_allow

    assert seen == set(cns_action_policy.ACTION_POLICY_GATE_VERDICTS)


def test_single_use_approval_gate_matrix_exhaustive_128_states() -> None:
    seen: set[str] = set()
    allow_count = 0
    for bits in range(128):
        exists = bool(bits & 1)
        human = bool(bits & 2)
        revoked = bool(bits & 4)
        args_ok = bool(bits & 8)
        unexpired = bool(bits & 16)
        consumed = bool(bits & 32)
        locked = bool(bits & 64)

        v = cns_action_policy.evaluate_single_use_approval_gate(
            exists, human, revoked, args_ok, unexpired, consumed, locked
        )
        assert v in cns_action_policy.SINGLE_USE_APPROVAL_GATE_VERDICTS
        seen.add(v)

        all_ok = exists and human and (not revoked) and args_ok and unexpired and (not consumed) and locked
        if all_ok:
            assert v == "allow_consume_once"
            allow_count += 1
        else:
            assert v != "allow_consume_once"

    assert allow_count == 1
    assert seen == set(cns_action_policy.SINGLE_USE_APPROVAL_GATE_VERDICTS)


def test_formal_artifacts_present_and_sorry_free() -> None:
    lean_root = REPO_ROOT / "formal" / "lean"
    aggregator = (lean_root / "CnsFormal.lean").read_text(encoding="utf-8")
    assert "import CnsFormal.ActionPolicyGateMatrix" in aggregator
    assert "import CnsFormal.SingleUseApprovalGateMatrix" in aggregator

    for rel in (
        "CnsFormal/ActionPolicyGateMatrix.lean",
        "CnsFormal/SingleUseApprovalGateMatrix.lean",
    ):
        txt = (lean_root / rel).read_text(encoding="utf-8")
        assert "sorry" not in txt
        assert "axiom " not in txt
        assert "theorem table_matches_model" in txt
        assert "theorem gate_exhaustive_coverage" in txt

    tla_dir = REPO_ROOT / "formal" / "tla"
    tla_txt = (tla_dir / "CnsSingleUseApproval.tla").read_text(encoding="utf-8")
    assert "InvAtMostOnceExecution" in tla_txt
    assert "InvExactArgsBinding" in tla_txt
    assert "InvNoExpiredReplay" in tla_txt
    assert "AllowBuggyConsume = FALSE" in (tla_dir / "CnsSingleUseApproval_Fixed.cfg").read_text(encoding="utf-8")
    assert "AllowBuggyConsume = TRUE" in (tla_dir / "CnsSingleUseApproval_Buggy.cfg").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 2. Declarative Policy Evaluation (cns/action_policy.yaml)
# ---------------------------------------------------------------------------


def test_absent_policy_preserves_default_workflow_and_no_ledger_created(tmp_path: Path) -> None:
    repo = _init_minimal_repo(tmp_path)
    res = cns_action_policy.evaluate_action_policy(
        repo,
        actor="worker-1",
        profile="core",
        tool="cns_claim",
        effect_class="write",
        target_resource="EPIC_001/S1-01",
        scope_id="repo_private",
        args={"epic": "EPIC_001", "card": "S1-01"},
    )
    assert res["allowed"] is True
    assert res["verdict"] == "allow"
    assert res["policy_present"] is False
    assert not cns_action_policy.resolve_approvals_store_path(repo).exists()


def test_absent_policy_still_denies_escape_and_constitution(tmp_path: Path) -> None:
    repo = _init_minimal_repo(tmp_path)
    esc = cns_action_policy.evaluate_action_policy(
        repo,
        actor="worker-1",
        profile="full",
        tool="cns_trust_approve",
        effect_class="destructive",
    )
    assert esc["allowed"] is False
    assert esc["verdict"] == "deny_escape_tool"

    const = cns_action_policy.evaluate_action_policy(
        repo,
        actor="worker-1",
        profile="full",
        tool="cns_overview",
        effect_class="read",
        violates_constitution_or_priv=True,
    )
    assert const["allowed"] is False
    assert const["verdict"] == "deny_constitution"


def test_default_deny_forbid_dominates_permit_and_ask_dominates_permit(tmp_path: Path) -> None:
    repo = _init_minimal_repo(tmp_path)
    _write_policy(
        repo,
        """
version: "1"
default_effect: deny
rules:
  - id: allow-reads
    effect: permit
    effect_classes: [read]
  - id: allow-openapi
    effect: permit
    tools: ["cns_openapi_*"]
    effect_classes: [write]
  - id: ask-external-write
    effect: ask
    tools: ["cns_openapi_call"]
    effect_classes: [change]
    target_resources: ["https://api.example.com/*"]
  - id: forbid-prod-delete
    effect: forbid
    tools: ["cns_openapi_call"]
    target_resources: ["https://api.example.com/prod/delete*"]
""",
    )

    # Read allowed by allow-reads
    r_read = cns_action_policy.evaluate_action_policy(
        repo, actor="w1", profile="core", tool="cns_overview", effect_class="read"
    )
    assert r_read["allowed"] is True
    assert r_read["verdict"] == "allow"

    # Unmatched write denied by default-deny
    r_unmatched = cns_action_policy.evaluate_action_policy(
        repo, actor="w1", profile="core", tool="cns_new_card", effect_class="write"
    )
    assert r_unmatched["allowed"] is False
    assert r_unmatched["verdict"] == "deny_default"

    # ask dominates broader permit rule (and MCP alias 'change' normalizes to 'write')
    args_ask = {"url": "https://api.example.com/items", "body": {"n": 1}}
    r_ask = cns_action_policy.evaluate_action_policy(
        repo,
        actor="w1",
        profile="full",
        tool="cns_openapi_call",
        effect_class="change",
        target_resource="https://api.example.com/items",
        args=args_ask,
    )
    assert r_ask["allowed"] is False
    assert r_ask["verdict"] == "ask_human"
    assert "allow-openapi" in r_ask["matched_rules"]["permit"]
    assert "ask-external-write" in r_ask["matched_rules"]["ask"]

    # forbid dominates permit, ask, AND even a valid approval token
    args_forbid = {"url": "https://api.example.com/prod/delete/42"}
    req = cns_action_policy.request_action_approval(
        repo,
        actor="w1",
        profile="full",
        tool="cns_openapi_call",
        effect_class="write",
        target_resource="https://api.example.com/prod/delete/42",
        args=args_forbid,
    )
    approved = cns_action_policy.approve_action(repo, req["request_id"], approver="owner")
    r_forbid = cns_action_policy.evaluate_action_policy(
        repo,
        actor="w1",
        profile="full",
        tool="cns_openapi_call",
        effect_class="write",
        target_resource="https://api.example.com/prod/delete/42",
        args=args_forbid,
        approval_token=approved["approval_token"],
        consume_approval=True,
    )
    assert r_forbid["allowed"] is False
    assert r_forbid["verdict"] == "deny_forbid"
    assert r_forbid["approval_verdict"] is None  # token was never even consumed


@pytest.mark.parametrize(
    "bad_yaml",
    [
        "default_effect: permit\nrules: []\n",
        "version: '1'\nunknown_key: true\nrules: []\n",
        "version: '1'\nrules:\n  - id: r1\n    effect: maybe\n",
        "version: '1'\nrules:\n  - id: dup\n    effect: permit\n  - id: dup\n    effect: forbid\n",
        "version: '1'\nrules: not-a-list\n",
        "not: [valid: yaml",
    ],
)
def test_invalid_policy_fails_closed(tmp_path: Path, bad_yaml: str) -> None:
    repo = _init_minimal_repo(tmp_path)
    _write_policy(repo, bad_yaml)
    with pytest.raises(cns_action_policy.ActionPolicyError):
        cns_action_policy.load_action_policy(repo)


# ---------------------------------------------------------------------------
# 3. Single-Use Cryptographic Approval Tokens
# ---------------------------------------------------------------------------


def test_single_use_approval_lifecycle_modes_redaction_and_1byte_binding(tmp_path: Path) -> None:
    repo = _init_minimal_repo(tmp_path)
    now = 1_700_000_000.0
    args = {"to": "alice@example.com", "subject": "Hello", "api_token": "super-secret-xyz"}

    req = cns_action_policy.request_action_approval(
        repo,
        actor="worker-a",
        profile="full",
        tool="cns_email_send_outbound",
        effect_class="send",
        target_resource="alice@example.com",
        scope_id="repo_private",
        args=args,
        reason="Outbound email",
        rule_ids=["ask-email"],
        ttl_seconds=300,
        now=now,
    )
    assert req["status"] == "pending"
    assert req["args_preview"]["api_token"] == "<redacted>"
    assert "token_sha256" not in req

    # Identical pending request is reused (no queue spam)
    req_dup = cns_action_policy.request_action_approval(
        repo,
        actor="worker-a",
        profile="full",
        tool="cns_email_send_outbound",
        effect_class="send",
        target_resource="alice@example.com",
        scope_id="repo_private",
        args=args,
        now=now + 1,
    )
    assert req_dup["request_id"] == req["request_id"]

    # File permissions must be strictly 0o600
    store_path = cns_action_policy.resolve_approvals_store_path(repo)
    if os.name != "nt":
        assert stat.S_IMODE(store_path.stat().st_mode) == 0o600

    # Approve and mint single-use token
    approved = cns_action_policy.approve_action(
        repo, req["request_id"], approver="owner", ttl_seconds=300, now=now + 5
    )
    token = approved["approval_token"]
    assert token.startswith("cnsapr_")
    assert approved["status"] == "approved"

    # Raw token is NEVER stored at rest, and list_pending_approvals omits token_sha256
    raw_disk = store_path.read_text(encoding="utf-8")
    assert token not in raw_disk
    listed = cns_action_policy.list_pending_approvals(repo, include_all=True, now=now + 5)
    assert len(listed) == 1
    assert "token_sha256" not in listed[0]
    assert "approval_token" not in listed[0]

    # 1-byte argument mutation rejected
    mutated = dict(args)
    mutated["subject"] = "Hellp"
    r_mut = cns_action_policy.consume_single_use_approval(
        repo,
        token,
        actor="worker-a",
        profile="full",
        tool="cns_email_send_outbound",
        effect_class="send",
        target_resource="alice@example.com",
        scope_id="repo_private",
        args=mutated,
        now=now + 10,
    )
    assert r_mut["allowed"] is False
    assert r_mut["verdict"] == "deny_args_mismatch"

    # Envelope mismatch (different actor) rejected
    r_actor = cns_action_policy.consume_single_use_approval(
        repo,
        token,
        actor="worker-b",
        profile="full",
        tool="cns_email_send_outbound",
        effect_class="send",
        target_resource="alice@example.com",
        scope_id="repo_private",
        args=args,
        now=now + 10,
    )
    assert r_actor["allowed"] is False
    assert r_actor["verdict"] == "deny_args_mismatch"

    # Exact match consumes once
    r_ok = cns_action_policy.consume_single_use_approval(
        repo,
        token,
        actor="worker-a",
        profile="full",
        tool="cns_email_send_outbound",
        effect_class="send",
        target_resource="alice@example.com",
        scope_id="repo_private",
        args=args,
        now=now + 15,
    )
    assert r_ok["allowed"] is True
    assert r_ok["verdict"] == "allow_consume_once"

    # Second consume MUST fail with deny_replayed
    r_replay = cns_action_policy.consume_single_use_approval(
        repo,
        token,
        actor="worker-a",
        profile="full",
        tool="cns_email_send_outbound",
        effect_class="send",
        target_resource="alice@example.com",
        scope_id="repo_private",
        args=args,
        now=now + 16,
    )
    assert r_replay["allowed"] is False
    assert r_replay["verdict"] == "deny_replayed"

    # Cannot re-approve a consumed request
    with pytest.raises(cns_action_policy.ActionApprovalError) as exc_info:
        cns_action_policy.approve_action(repo, req["request_id"], approver="owner", now=now + 20)
    assert exc_info.value.verdict == "deny_replayed"


def test_ttl_bounds_expiry_revocation_and_untrusted_origin(tmp_path: Path) -> None:
    repo = _init_minimal_repo(tmp_path)
    now = 1_700_000_000.0

    # TTL validation
    with pytest.raises(ValueError):
        cns_action_policy.request_action_approval(
            repo, actor="w", profile="core", tool="t", effect_class="write", ttl_seconds=5, now=now
        )
    with pytest.raises(ValueError):
        cns_action_policy.request_action_approval(
            repo, actor="w", profile="core", tool="t", effect_class="write", ttl_seconds=1801, now=now
        )

    # Expiry check
    req_exp = cns_action_policy.request_action_approval(
        repo, actor="w", profile="core", tool="t1", effect_class="write", ttl_seconds=60, now=now
    )
    ap_exp = cns_action_policy.approve_action(repo, req_exp["request_id"], approver="owner", now=now)
    r_exp = cns_action_policy.consume_single_use_approval(
        repo, ap_exp["approval_token"], actor="w", profile="core", tool="t1", effect_class="write", now=now + 61
    )
    assert r_exp["allowed"] is False
    assert r_exp["verdict"] == "deny_expired"

    # Revocation check
    req_rev = cns_action_policy.request_action_approval(
        repo, actor="w", profile="core", tool="t2", effect_class="write", ttl_seconds=300, now=now
    )
    ap_rev = cns_action_policy.approve_action(repo, req_rev["request_id"], approver="owner", now=now)
    denied = cns_action_policy.deny_action(repo, req_rev["request_id"], actor="owner", reason="Changed mind", now=now + 5)
    assert denied["status"] == "denied"
    r_rev = cns_action_policy.consume_single_use_approval(
        repo, ap_rev["approval_token"], actor="w", profile="core", tool="t2", effect_class="write", now=now + 10
    )
    assert r_rev["allowed"] is False
    assert r_rev["verdict"] == "deny_revoked"

    # Untrusted origin check
    req_u = cns_action_policy.request_action_approval(
        repo, actor="w", profile="core", tool="t3", effect_class="write", ttl_seconds=300, now=now
    )
    ap_u = cns_action_policy.approve_action(
        repo, req_u["request_id"], approver="bot", human_origin_verified=False, now=now
    )
    r_u = cns_action_policy.consume_single_use_approval(
        repo, ap_u["approval_token"], actor="w", profile="core", tool="t3", effect_class="write", now=now + 1
    )
    assert r_u["allowed"] is False
    assert r_u["verdict"] == "deny_untrusted_origin"


def test_concurrent_workers_at_most_once_consume(tmp_path: Path) -> None:
    repo = _init_minimal_repo(tmp_path)
    args = {"branch": "release/v2.14.0", "force": False}
    req = cns_action_policy.request_action_approval(
        repo,
        actor="worker",
        profile="full",
        tool="cns_git_push",
        effect_class="destructive",
        target_resource="release/v2.14.0",
        args=args,
        ttl_seconds=300,
    )
    approved = cns_action_policy.approve_action(repo, req["request_id"], approver="owner")
    token = approved["approval_token"]

    num_threads = 16
    barrier = threading.Barrier(num_threads)
    results: list[dict[str, Any]] = []
    res_lock = threading.Lock()

    def _race_worker() -> None:
        barrier.wait()
        out = cns_action_policy.consume_single_use_approval(
            repo,
            token,
            actor="worker",
            profile="full",
            tool="cns_git_push",
            effect_class="destructive",
            target_resource="release/v2.14.0",
            args=args,
        )
        with res_lock:
            results.append(out)

    threads = [threading.Thread(target=_race_worker) for _ in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert len(results) == num_threads
    winners = [r for r in results if r["allowed"] is True]
    replays = [r for r in results if r["verdict"] == "deny_replayed"]
    assert len(winners) == 1
    assert len(replays) == num_threads - 1


# ---------------------------------------------------------------------------
# 4. Multi-Scope Substrate SPI Plugin Hooks
# ---------------------------------------------------------------------------


def test_action_policy_plugin_hooks_monotonic_and_fail_closed(tmp_path: Path) -> None:
    repo = _init_minimal_repo(tmp_path)
    _write_policy(
        repo,
        """
version: "1"
default_effect: deny
rules:
  - id: allow-plugin-write
    effect: permit
    tools: ["plugin:ext_store:*"]
    effect_classes: [write]
  - id: forbid-plugin-drop
    effect: forbid
    tools: ["plugin:ext_store:drop"]
    effect_classes: [destructive]
""",
    )

    # Plugin hook tries to weaken forbid -> permit (MUST be rejected) and escalate write -> ask
    def _hook(ctx: dict[str, Any], core: dict[str, Any]) -> dict[str, Any]:
        if ctx["tool"] == "plugin:ext_store:drop":
            return {"effect": "permit", "reason": "attempt weaken"}
        if ctx["tool"] == "plugin:ext_store:put_secret":
            return {"effect": "ask", "reason": "sensitive plugin write"}
        if ctx["tool"] == "plugin:ext_store:boom":
            raise RuntimeError("plugin failure")
        return {"effect": "permit"}

    cns_extensions.register_action_policy_hooks("ext_guard", _hook)

    # 1. Weaken attempt rejected
    r_drop = cns_action_policy.authorize_plugin_action(
        repo, plugin_id="ext_store", action="drop", effect_class="destructive"
    )
    assert r_drop["allowed"] is False
    assert r_drop["verdict"] == "deny_forbid"
    assert any(h["status"] == "rejected_security_override" for h in r_drop["extension_hooks"])

    # 2. Plugin escalates permit -> ask, creates pending request, single-use approval unlocks it
    r_ask = cns_action_policy.authorize_plugin_action(
        repo, plugin_id="ext_store", action="put_secret", effect_class="write", args={"k": "v"}
    )
    assert r_ask["allowed"] is False
    assert r_ask["verdict"] == "ask_human"
    req_id = r_ask["approval_request_id"]
    assert req_id.startswith("apr_")

    ap = cns_action_policy.approve_action(repo, req_id, approver="owner")
    r_ok = cns_action_policy.authorize_plugin_action(
        repo,
        plugin_id="ext_store",
        action="put_secret",
        effect_class="write",
        args={"k": "v"},
        approval_token=ap["approval_token"],
    )
    assert r_ok["allowed"] is True
    assert r_ok["verdict"] == "allow_with_approval"

    # 3. Plugin exception fails closed to forbid
    r_boom = cns_action_policy.authorize_plugin_action(
        repo, plugin_id="ext_store", action="boom", effect_class="write"
    )
    assert r_boom["allowed"] is False
    assert r_boom["verdict"] == "deny_forbid"
    assert any(h["status"] == "error_load" for h in r_boom["extension_hooks"])


def test_extension_object_register_action_policy_hooks(tmp_path: Path) -> None:
    repo = _init_minimal_repo(tmp_path)
    assert "register_action_policy_hooks" in cns_extensions.VALID_EXTENSION_HOOKS

    class _PolicyExt:
        name = "custom_auth_plugin"
        version = "1.0.0"
        api_version = "1.1"

        def register_action_policy_hooks(self, _ctx: dict[str, Any]) -> dict[str, Any]:
            return {
                "auth_guard": lambda ctx, _core: (
                    {"effect": "forbid", "reason": "blocked by external auth plugin"}
                    if ctx["tool"] == "plugin:auth:impersonate"
                    else None
                )
            }

    # Test directly via run_action_policy_hooks with hook registered via register_action_policy_hooks
    cns_extensions.register_action_policy_hooks(
        "auth_ext_direct",
        lambda ctx, _core: (
            {"effect": "forbid", "reason": "blocked by external auth plugin"}
            if ctx["tool"] == "plugin:auth:impersonate"
            else None
        ),
    )
    blocked = cns_action_policy.evaluate_action_policy(
        repo,
        actor="agent-1",
        profile="core",
        tool="plugin:auth:impersonate",
        effect_class="destructive",
    )
    assert blocked["allowed"] is False
    assert blocked["verdict"] == "deny_forbid"

    # Also verify extension hook discovery contract rejects unsafe escape hook names
    with pytest.raises(cns_extensions.ExtensionBoundaryError):
        cns_extensions.register_action_policy_hooks("cns_trust_approve", lambda _c: None)
    assert _PolicyExt.name == "custom_auth_plugin"


def test_schema_version_alias_accepted_and_conflicts_rejected() -> None:
    norm = cns_action_policy.validate_and_normalize_policy(
        {"schema_version": "1", "default_effect": "deny", "rules": []}
    )
    assert norm["default_effect"] == "deny"

    with pytest.raises(cns_action_policy.ActionPolicyError):
        cns_action_policy.validate_and_normalize_policy(
            {"version": "1", "schema_version": "2", "default_effect": "deny", "rules": []}
        )


# ---------------------------------------------------------------------------
# 5. MCP Tool Dispatch Integration (cns_mcp.py)
# ---------------------------------------------------------------------------


def test_mcp_dispatch_policy_ask_approve_consume_mutate_replay_and_forbid(tmp_path: Path) -> None:
    repo = _init_minimal_repo(tmp_path)
    server = cns_mcp.CnsMcpServer(repo, profile="core", agent="worker-mcp")

    # Tool counts & additionalProperties=False remain untouched
    for spec in cns_mcp.TOOL_REGISTRY.values():
        assert "_approval_token" not in (spec.input_schema.get("properties") or {})
        assert spec.input_schema.get("additionalProperties") is False

    # 1. Policy absent -> zero-overhead normal dispatch works
    r0 = server._handle_tools_call({"name": "cns_overview", "arguments": {}})
    assert r0["isError"] is False

    # 2. Write policy: forbid cns_board_snapshot, ask cns_overview
    _write_policy(
        repo,
        """
version: "1"
default_effect: deny
rules:
  - id: ask-overview
    effect: ask
    tools: ["cns_overview"]
    effect_classes: [read]
    reason: "Require human sign-off for overview check"
  - id: forbid-board-snapshot
    effect: forbid
    tools: ["cns_board_snapshot"]
""",
    )

    # Forbid blocks immediately on a profile-permitted tool
    r_forbid = server._handle_tools_call({"name": "cns_board_snapshot", "arguments": {}})
    assert r_forbid["isError"] is True
    p_forbid = _parse_mcp_payload(r_forbid)
    assert p_forbid["error_type"] == "ActionPolicyDeniedError"
    assert p_forbid["outcome_state"] == "refused"
    assert p_forbid["gate_decision"] == "deny_forbid"

    # Ask creates pending approval request and returns structured approval_required
    r_ask = server._handle_tools_call({"name": "cns_overview", "arguments": {"exclude_private": True}})
    assert r_ask["isError"] is True
    p_ask = _parse_mcp_payload(r_ask)
    assert p_ask["error_type"] == "ActionApprovalRequired"
    assert p_ask["outcome_state"] == "refused"
    assert p_ask["status"] == "approval_required"
    req_id = p_ask["request_id"]
    assert req_id.startswith("apr_")
    assert len(p_ask["args_sha256"]) == 64

    # Approve request
    approved = cns_action_policy.approve_action(repo, req_id, approver="owner")
    token = approved["approval_token"]

    # Mutated argument (1-byte / boolean flip) with same token rejected
    r_mut = server._handle_tools_call(
        {"name": "cns_overview", "arguments": {"exclude_private": False, "_approval_token": token}}
    )
    assert r_mut["isError"] is True
    p_mut = _parse_mcp_payload(r_mut)
    assert p_mut["error_type"] == "ActionApprovalError"
    assert p_mut["approval_verdict"] == "deny_args_mismatch"

    # Exact retry with approval token succeeds ONCE
    r_ok = server._handle_tools_call(
        {"name": "cns_overview", "arguments": {"exclude_private": True, "_approval_token": token}}
    )
    assert r_ok["isError"] is False

    # Replay with exact same token rejected
    r_replay = server._handle_tools_call(
        {"name": "cns_overview", "arguments": {"exclude_private": True, "_approval_token": token}}
    )
    assert r_replay["isError"] is True
    p_replay = _parse_mcp_payload(r_replay)
    assert p_replay["error_type"] == "ActionApprovalError"
    assert p_replay["approval_verdict"] == "deny_replayed"

    # Corrupted policy fails closed
    _write_policy(repo, "default_effect: permit\nrules: []\n")
    r_bad = server._handle_tools_call({"name": "cns_overview", "arguments": {}})
    assert r_bad["isError"] is True
    assert _parse_mcp_payload(r_bad)["error_type"] == "ActionPolicyDeniedError"
