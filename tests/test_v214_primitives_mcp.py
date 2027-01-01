"""Tests for EPIC_070_ADP S2-02: Low-ceremony `primitives=7` MCP profile & atomic profile-count parity."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
LEAN_DIR = ROOT / "formal" / "lean"

for p in (FRAMEWORK, SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import cns_acp  # noqa: E402
import cns_config  # noqa: E402
import cns_control  # noqa: E402
import cns_extensions  # noqa: E402
import cns_frontier  # noqa: E402
import cns_mcp  # noqa: E402
import cns_mcp_http  # noqa: E402
import epic as epic_mod  # noqa: E402
import install as install_mod  # noqa: E402
import streams as streams_mod  # noqa: E402


EXPECTED_PRIMITIVES_TOOLS: frozenset[str] = frozenset(
    {
        "cns_claim",
        "cns_release",
        "cns_frontier_status",
        "cns_recall_related",
        "cns_check_pr_proof",
        "cns_request_human_permission",
        "cns_usage_record",
    }
)

EXPECTED_PROFILE_COUNTS: dict[str, int] = {
    "readonly": 52,
    "owner_readonly": 52,
    "inbox_only": 2,
    "primitives": 7,
    "cloud_worker": 14,
    "core": 20,
    "cos": 94,
    "full": 97,
}


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _call_tool(
    server: cns_mcp.CnsMcpServer,
    name: str,
    arguments: dict[str, Any] | None = None,
) -> tuple[bool, dict[str, Any]]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
    )
    assert resp is not None
    res = resp["result"]
    payload = json.loads(res["content"][0]["text"])
    return bool(res.get("isError")), payload


def _make_public_and_private_repo(tmp_path: Path, name: str = "primitives_repo") -> tuple[Path, Path, Path]:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / ".gitignore").write_text(
        ".cns-local/\n.cns-board/\n.eos-local/\n.eos-board/\ninternal/private/\n",
        encoding="utf-8",
    )
    (repo / "cns").mkdir(exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(
            {
                "repo_id": name,
                "approval_authority": "Owner",
                "privacy": {"repo_posture": "public"},
                "worktree": {"enabled": False},
                "validate": {"worktree_check": False},
                "skeptic": {"require_cross_model": False},
                "streams": [
                    {
                        "id": "epics",
                        "title": "Public Epics",
                        "kind": "epics_dir",
                        "category": "epics",
                        "path": "specs",
                    },
                    {
                        "id": "priv_epics",
                        "title": "Private Epics",
                        "kind": "epics_dir",
                        "category": "epics",
                        "path": "internal/private",
                        "private": True,
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")

    pub_dir = repo / "specs" / "EPIC_001_PUB"
    epic_mod.init_epic(pub_dir, "EPIC_001_PUB", "Public Frontier Epic", light=False)
    (pub_dir / "_cns" / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        "title: Public primitive card\n"
        "stage: S1\n"
        "status: todo\n"
        "owns_paths: [src/app.py]\n"
        "depends_on: []\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        "created: 2026-12-27\n"
        "created_by: owner\n"
        "updated: 2026-12-27\n"
        "---\n\n"
        "## Scope\n\nPublic frontier task.\n\n"
        "## Acceptance\n\n- Public acceptance passes.\n\n"
        "## Key facts\n\n"
        "## History\n",
        encoding="utf-8",
    )
    (pub_dir / "_cns" / "work" / "S1-02.md").write_text(
        "---\n"
        "id: S1-02\n"
        "title: Public escalation card\n"
        "stage: S1\n"
        "status: todo\n"
        "owns_paths: [src/other.py]\n"
        "depends_on: []\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        "created: 2026-12-27\n"
        "created_by: owner\n"
        "updated: 2026-12-27\n"
        "---\n\n"
        "## Scope\n\nNeeds human token.\n\n"
        "## Acceptance\n\n- Escalates cleanly.\n\n"
        "## Key facts\n\n"
        "## History\n",
        encoding="utf-8",
    )

    priv_dir = repo / "internal" / "private" / "EPIC_900_PRV"
    epic_mod.init_epic(priv_dir, "EPIC_900_PRV", "Confidential Enterprise Epic", light=False)
    ep_md = priv_dir / "_cns" / "EPIC.md"
    ep_md.write_text(
        ep_md.read_text(encoding="utf-8").replace("---\n\n", "private: true\nvisibility: local_private\n---\n\n", 1),
        encoding="utf-8",
    )
    (priv_dir / "_cns" / "work" / "S1-99.md").write_text(
        "---\n"
        "id: S1-99\n"
        "title: Secret enterprise roadmap card\n"
        "stage: S1\n"
        "status: todo\n"
        "visibility: local_private\n"
        "owns_paths: [internal/private/secret.py]\n"
        "depends_on: []\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        "created: 2026-12-27\n"
        "created_by: owner\n"
        "updated: 2026-12-27\n"
        "---\n\n"
        "## Scope\n\nTop-secret enterprise needle ZZZ_PRIVATE_TOKEN_99.\n\n"
        "## Acceptance\n\n- Never leaks.\n\n"
        "## Key facts\n\n"
        "## History\n",
        encoding="utf-8",
    )

    _git(repo, "add", ".gitignore", "cns/cns_repo_config.yaml", "src/app.py", "specs/EPIC_001_PUB")
    _git(repo, "commit", "-m", "initial public commit")
    return repo, pub_dir, priv_dir


def test_primitives_profile_exact_7_tools_core_20_preserved_and_40_state_lean_parity(tmp_path: Path) -> None:
    """Verify exact 7-tool `primitives` set, `core=20` default preservation, and 40-state Lean matrix parity."""
    assert cns_mcp.DEFAULT_MCP_PROFILE == "core"
    assert cns_config.DEFAULT_MCP_PROFILE == "core"
    assert cns_mcp.VALID_MCP_PROFILES == cns_config.VALID_MCP_PROFILES
    assert cns_mcp.VALID_MCP_PROFILES == (
        "readonly",
        "owner_readonly",
        "inbox_only",
        "primitives",
        "cloud_worker",
        "core",
        "cos",
        "full",
    )

    assert isinstance(cns_mcp.PRIMITIVES_PROFILE_TOOLS, frozenset)
    assert len(cns_mcp.PRIMITIVES_PROFILE_TOOLS) == 7
    assert cns_mcp.PRIMITIVES_PROFILE_TOOLS == EXPECTED_PRIMITIVES_TOOLS
    assert cns_mcp.PRIMITIVES_PROFILE_TOOLS.issubset(cns_mcp.TOOL_REGISTRY.keys())
    assert cns_mcp.PRIMITIVES_PROFILE_TOOLS.isdisjoint(cns_mcp.HUMAN_ONLY_ESCAPE_TOOLS)

    assert len(cns_mcp.CORE_PROFILE_TOOLS) == 20
    assert len(cns_mcp.CLOUD_WORKER_PROFILE_TOOLS) == 14
    assert len(cns_mcp.TOOL_REGISTRY) == 97

    repo, _, _ = _make_public_and_private_repo(tmp_path, "counts_repo")
    actual_counts: dict[str, int] = {}
    for prof in cns_mcp.VALID_MCP_PROFILES:
        srv = cns_mcp.CnsMcpServer(repo, profile=prof, agent="count-auditor")
        listed = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        actual_counts[prof] = len(listed)
        if prof == "primitives":
            names = {t["name"] for t in listed}
            assert names == EXPECTED_PRIMITIVES_TOOLS
            for tool in listed:
                assert tool["annotations"]["openWorldHint"] is False
                assert tool["inputSchema"]["additionalProperties"] is False

    assert actual_counts == EXPECTED_PROFILE_COUNTS

    # Lean 4 McpProfileMatrix.lean 1:1 parity across all 40 finite states
    mcp_lean = (LEAN_DIR / "CnsFormal" / "McpProfileMatrix.lean").read_text(encoding="utf-8")
    assert not re.search(r"\bsorry\b", mcp_lean)
    assert not re.search(r"\baxiom\b", mcp_lean)
    assert "| primitives" in mcp_lean
    arms = re.findall(
        r"^\s*\|\s*McpProfile\.(\w+),\s*McpToolTier\.(\w+)\s*=>\s*McpGateDecision\.(\w+)\s*$",
        mcp_lean,
        flags=re.MULTILINE,
    )
    assert len(arms) == 40
    arm_map = {(p, t): d for p, t, d in arms}
    for prof in cns_mcp.VALID_MCP_PROFILES:
        for tier in cns_mcp.VALID_MCP_TOOL_TIERS:
            assert arm_map[(prof, tier)] == cns_mcp.evaluate_mcp_tool_gate(prof, tier)


def test_primitives_denies_non_allowlisted_tools_extensions_and_human_only_escapes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify non-allowlisted tools across all tiers, extensions, and all HUMAN_ONLY_ESCAPE_TOOLS are denied."""
    repo, pub_dir, _ = _make_public_and_private_repo(tmp_path, "deny_repo")
    srv = cns_mcp.CnsMcpServer(repo, profile="primitives", agent="c0-lead")

    # Non-allowlisted built-in tools across read, inbox_intake, and cos_write tiers
    for tool_name, sample_args in (
        ("cns_overview", {}),
        ("cns_ready", {"epic": pub_dir.name}),
        ("cns_card_read", {"epic": pub_dir.name, "card_id": "S1-01"}),
        ("cns_intake_add", {"title": "Drop", "body": "Untrusted"}),
        ("cns_intake_resolve", {"card_id": "INB-20261227-001"}),
        ("cns_new_card", {"epic": pub_dir.name, "card_id": "S1-09", "title": "Nope", "stage": "S1"}),
        ("cns_board_post", {"message": "hello"}),
        ("cns_kill_switch_trigger", {"reason": "nope"}),
        ("cns_worktree_gc", {}),
        ("cns_email_send_outbound", {"draft_id": "EMD-20261227-001"}),
    ):
        assert tool_name not in cns_mcp.PRIMITIVES_PROFILE_TOOLS
        is_err, err_payload = _call_tool(srv, tool_name, sample_args)
        assert is_err is True, f"{tool_name} unexpectedly succeeded under primitives"
        assert err_payload["error_type"] == "ProfileDeniedError"
        assert err_payload["gate_decision"] == "deny_profile"
        assert err_payload["outcome_state"] == "refused"

    # Third-party extension tools cannot widen the strict 7-tool `primitives` allowlist
    class _DemoExt:
        name = "demo_primitives_ext"
        api_version = "1.0"

        @staticmethod
        def register_mcp_tools(_ctx: Any) -> list[dict[str, Any]]:
            return [
                {
                    "name": "ext_extra_read",
                    "tier": "read",
                    "description": "Extra extension read tool that must not enter primitives.",
                    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                    "handler": lambda _srv, _args: {"ok": True},
                }
            ]

    monkeypatch.setattr(cns_extensions, "has_installed_extensions", lambda: True)
    monkeypatch.setattr(cns_extensions, "registry_generation", lambda: 99)
    monkeypatch.setattr(
        cns_extensions,
        "collect_extension_mcp_tools",
        lambda *_a, **_kw: (_DemoExt.register_mcp_tools(None), []),
    )
    listed_with_ext = {
        t["name"]
        for t in srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    }
    assert listed_with_ext == EXPECTED_PRIMITIVES_TOOLS
    is_ext_err, ext_err = _call_tool(srv, "ext_extra_read", {})
    assert is_ext_err is True
    assert ext_err["error_type"] == "ProfileDeniedError"

    # Every human-only escape tool is unconditionally denied with HumanOnlyEscapeDenied
    for esc_name in sorted(cns_mcp.HUMAN_ONLY_ESCAPE_TOOLS):
        is_esc_err, esc_payload = _call_tool(srv, esc_name, {})
        assert is_esc_err is True
        assert esc_payload["error_type"] == "HumanOnlyEscapeDenied"
        assert esc_payload["gate_decision"] == "deny_human_only"
        assert esc_payload["outcome_state"] == "refused"


def test_primitives_positive_workflow_priv06_scope_clamping_and_layer1_policy(tmp_path: Path) -> None:
    """Verify end-to-end 7-tool positive flow, PRIV-06 scope isolation, and Layer-1 ActionPolicy non-bypassability."""
    repo, pub_dir, priv_dir = _make_public_and_private_repo(tmp_path, "flow_repo")

    # Seed public & private Frontier events to verify PRIV-06 scope clamping on cns_frontier_status
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="lean-proof",
        node_id="pub_thm",
        state="solved",
        epistemic_mark="kernel",
        scope_id="public",
        title="Public theorem proved",
    )
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="lean-proof",
        node_id="priv_thm_secret_99",
        state="solved",
        epistemic_mark="kernel",
        scope_id="local_private",
        title="Confidential private theorem ZZZ_PRIVATE_TOKEN_99",
    )

    # 1. Public-clamped `primitives` server (`allowed_scopes=("public",)`)
    pub_srv = cns_mcp.CnsMcpServer(
        repo,
        profile="primitives",
        agent="c0-public-lead",
        allowed_scopes=("public",),
    )

    # Positive: claim public card S1-01
    is_err, claim_res = _call_tool(
        pub_srv,
        "cns_claim",
        {"epic": pub_dir.name, "card_id": "S1-01", "note": "Starting C0 primitive work", "recall": True},
    )
    assert is_err is False and claim_res["card_id"] == "S1-01"

    # Positive: record usage on S1-01
    is_err, usage_res = _call_tool(
        pub_srv,
        "cns_usage_record",
        {"epic": pub_dir.name, "card_id": "S1-01", "tokens": 1200, "cost_usd": 0.02},
    )
    assert is_err is False and "1200" in json.dumps(usage_res)

    # Positive: query recall (must return public hits only, zero private leakage)
    is_err, recall_res = _call_tool(
        pub_srv,
        "cns_recall_related",
        {"query": "enterprise roadmap"},
    )
    assert is_err is False
    assert recall_res["meta"]["total_hits"] == 0
    assert recall_res["meta"]["visible_scopes"] == ["public"]
    assert "ZZZ_PRIVATE_TOKEN_99" not in json.dumps(recall_res)
    assert "S1-99" not in json.dumps(recall_res)

    # Positive: inspect frontier status (must expose pub_thm and completely hide priv_thm_secret_99)
    is_err, fr_res = _call_tool(
        pub_srv,
        "cns_frontier_status",
        {"lens_id": "lean-proof", "include_nodes": True, "exclude_private": False},
    )
    assert is_err is False
    fr_dump = json.dumps(fr_res)
    assert "pub_thm" in fr_dump
    assert "priv_thm_secret_99" not in fr_dump
    assert "ZZZ_PRIVATE_TOKEN_99" not in fr_dump

    # Write valid verification receipt for S1-01, release to done, and run cns_check_pr_proof
    head_sha = _git(repo, "rev-parse", "HEAD")
    ev_dir = pub_dir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    rec_path = ev_dir / "verify-S1-01.log"
    rec_path.write_text(
        "SwarmCNS Verification Receipt (v2.13.0)\n"
        "Receipt Schema: v2\n"
        "Card: S1-01\n"
        "Epic: EPIC_001_PUB\n"
        "Agent: c0-public-lead\n"
        f"Git HEAD: {head_sha}\n"
        "Command: pytest -q\n"
        "Status: PASS\n"
        "Exit Code: 0\n"
        "Finished (UTC): 2026-12-27T20:00:00Z\n"
        "Duration (s): 0.1\n",
        encoding="utf-8",
    )
    rec_sha = hashlib.sha256(rec_path.read_bytes()).hexdigest()
    s1_path = pub_dir / "_cns" / "work" / "S1-01.md"
    s1_path.write_text(
        s1_path.read_text(encoding="utf-8").replace(
            "evidence: []\n",
            "evidence: [specs/EPIC_001_PUB/evidence/verify-S1-01.log]\n"
            f"evidence_hashes:\n  specs/EPIC_001_PUB/evidence/verify-S1-01.log: sha256:{rec_sha}\n",
            1,
        ),
        encoding="utf-8",
    )

    is_err, rel_res = _call_tool(
        pub_srv,
        "cns_release",
        {"epic": pub_dir.name, "card_id": "S1-01", "status": "done", "note": "Verified S1-01"},
    )
    assert is_err is False and rel_res["status"] == "done"

    is_err, proof_res = _call_tool(
        pub_srv,
        "cns_check_pr_proof",
        {"epic": pub_dir.name, "cards": ["S1-01"], "diff_paths": ["src/app.py"], "require_head_match": False},
    )
    assert is_err is False and proof_res.get("passed") is True

    # Positive: escalate S1-02 via cns_request_human_permission
    is_err, esc_res = _call_tool(
        pub_srv,
        "cns_request_human_permission",
        {"epic": pub_dir.name, "card_id": "S1-02", "awaiting_kind": "permission", "reason": "Need staging approval"},
    )
    assert is_err is False and esc_res["awaiting"] == "owner"

    # Negative PRIV-06: public-clamped `primitives` server CANNOT claim, escalate, or record usage on private epic
    for priv_tool, priv_args in (
        ("cns_claim", {"epic": "internal/private/EPIC_900_PRV", "card_id": "S1-99"}),
        (
            "cns_request_human_permission",
            {
                "epic": "internal/private/EPIC_900_PRV",
                "card_id": "S1-99",
                "awaiting_kind": "login",
                "reason": "probe",
            },
        ),
        (
            "cns_usage_record",
            {"epic": "internal/private/EPIC_900_PRV", "card_id": "S1-99", "tokens": 10, "cost_usd": 0.01},
        ),
    ):
        is_priv_err, priv_err = _call_tool(pub_srv, priv_tool, priv_args)
        assert is_priv_err is True, f"{priv_tool} leaked access to private epic under public-scoped primitives"
        assert "ZZZ_PRIVATE_TOKEN_99" not in json.dumps(priv_err)
        assert str(priv_dir) not in json.dumps(priv_err)

    # Layer-1 ActionPolicy non-bypassability: `action_policy.yaml` forbid rule still blocks `primitives`
    (repo / "cns" / "action_policy.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "default_effect": "deny",
                "rules": [
                    {
                        "id": "block-primitives-usage-spend",
                        "effect": "forbid",
                        "tools": ["cns_usage_record"],
                        "profiles": ["primitives"],
                        "reason": "Blocked by Layer-1 action policy test",
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    is_ap_err, ap_err = _call_tool(
        pub_srv,
        "cns_usage_record",
        {"epic": pub_dir.name, "card_id": "S1-02", "tokens": 50, "cost_usd": 0.001},
    )
    assert is_ap_err is True
    assert ap_err["error_type"] == "ActionPolicyDeniedError"
    assert ap_err["outcome_state"] == "refused"


def test_primitives_http_and_acp_monotonic_clamping_never_widen_cos_or_core(tmp_path: Path) -> None:
    """Verify `primitives` HTTP tokens and ACP sessions never bypass `cos` claim denial or widen `core`."""
    assert "primitives" in cns_mcp_http.VALID_MCP_HTTP_PROFILES
    assert cns_mcp_http.profile_leq("primitives", "primitives") is True
    assert cns_mcp_http.profile_leq("primitives", "full") is True
    for non_superset in ("readonly", "owner_readonly", "inbox_only", "cloud_worker", "core", "cos"):
        assert cns_mcp_http.profile_leq("primitives", non_superset) is False
        assert cns_mcp_http.profile_leq(non_superset, "primitives") is False

    repo, _, _ = _make_public_and_private_repo(tmp_path, "http_acp_repo")
    tok = cns_mcp_http.ensure_mcp_http_token(repo, label="prim-tok", profile="primitives")
    assert tok["created"] is True
    assert tok["allowed_scopes"] == ["public"]

    # ACP clamping preserves strict tool-subset containment
    assert "primitives" in cns_acp.VALID_ACP_MODES
    assert "primitives" in cns_acp.ACP_MODE_RANKS
    assert cns_acp._clamp_session_mode("primitives", "primitives") == "primitives"
    assert cns_acp._clamp_session_mode("primitives", "inbox_only") == "primitives"
    for broader in ("readonly", "owner_readonly", "cloud_worker", "core", "cos", "full"):
        assert cns_acp._clamp_session_mode("primitives", broader) == "primitives"
    assert cns_acp._clamp_session_mode("full", "primitives") == "primitives"
    for non_superset_srv in ("readonly", "owner_readonly", "cloud_worker", "core", "cos"):
        assert cns_acp._clamp_session_mode(non_superset_srv, "primitives") == non_superset_srv


def test_repository_wide_mcp_profile_tool_count_synchronization(tmp_path: Path) -> None:
    """Verify plugins, server.json, AGENT_PERMISSIONS.md, and $0 Chat Assistant have zero MCP count drift."""
    # 1. server.json
    srv_json = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    srv_profiles = srv_json["packages"][0]["metadata"]["profiles"]
    assert {k: v["tools"] for k, v in srv_profiles.items()} == EXPECTED_PROFILE_COUNTS
    assert set(srv_json["packages"][0]["packageArguments"][2]["choices"]) == set(EXPECTED_PROFILE_COUNTS)

    # 2. plugins/agent-plugin/plugin.json & README.md
    ap_json = json.loads((ROOT / "plugins" / "agent-plugin" / "plugin.json").read_text(encoding="utf-8"))
    for frag in (
        "core 20",
        "primitives 7",
        "cloud_worker 14",
        "readonly 52",
        "owner_readonly 52",
        "inbox_only 2",
        "cos 94",
        "full 97",
    ):
        assert frag in ap_json["description"], f"plugins/agent-plugin/plugin.json missing {frag!r}"

    for rel_readme in (
        "plugins/agent-plugin/README.md",
        "plugins/antigravity-swarmcns/README.md",
        "plugins/claude-swarmcns/README.md",
        "plugins/hermes-swarmcns/README.md",
    ):
        txt = (ROOT / rel_readme).read_text(encoding="utf-8")
        assert "primitives" in txt, f"{rel_readme} missing primitives profile"
        for stale in ("88 Chief", "89 Chief", "readonly 47", "owner_readonly 47", "full 90", "full 91", "| 47 |", "| 88 |", "| 89 |", "| 91 |"):
            assert stale not in txt, f"{rel_readme} still contains stale count {stale!r}"

    # 3. plugins/hermes-swarmcns/plugin.yaml & __init__.py
    hermes_yaml = yaml.safe_load((ROOT / "plugins" / "hermes-swarmcns" / "plugin.yaml").read_text(encoding="utf-8"))
    assert {k: v["tools"] for k, v in hermes_yaml["profiles"].items()} == EXPECTED_PROFILE_COUNTS

    h_spec = importlib.util.spec_from_file_location(
        "hermes_cns_v214", ROOT / "plugins" / "hermes-swarmcns" / "__init__.py"
    )
    assert h_spec and h_spec.loader
    h_mod = importlib.util.module_from_spec(h_spec)
    h_spec.loader.exec_module(h_mod)
    assert set(h_mod.VALID_PROFILES) == set(cns_mcp.VALID_MCP_PROFILES)
    assert h_mod.get_mcp_server_config("primitives")["args"] == ["mcp", "serve", "--profile", "primitives"]

    # 4. docs/AGENT_PERMISSIONS.md
    perms_doc = (ROOT / "docs" / "AGENT_PERMISSIONS.md").read_text(encoding="utf-8")
    for required in ("`52` read-only tools", "`primitives` (`7`", "`cos` (`94`)", "`full` (`97`)", "`cns_frontier_status`"):
        assert required in perms_doc, f"docs/AGENT_PERMISSIONS.md missing {required!r}"
    for stale in ("`47` read-only", "`47` Total", "`cos` (`88`)", "`cos` (`89`)", "`full` (`90`)", "`full` (`91`)"):
        assert stale not in perms_doc, f"docs/AGENT_PERMISSIONS.md still contains stale {stale!r}"

    # 5. $0 Chat Assistant (`framework/cns_control.py`)
    repo = tmp_path / "chat_sync_repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    install_mod.install(repo)
    snap = streams_mod.collect_repo_snapshot(repo, epic_mod=epic_mod)

    res = cns_control.handle_chat_message(
        repo,
        snap,
        "How does the primitives MCP profile work alongside core?",
        writable=False,
    )
    assert res["provider"] == "local"
    for tok in ("PRIMITIVES_PROFILE_TOOLS", "52/52/2/7/14/20/94/97", "cns_frontier_status", "cns_check_pr_proof"):
        assert tok in res["reply"], f"Chat Assistant reply missing {tok!r}: {res['reply']}"
