"""Regression tests for Cold @verifier Round-1 findings (P0-1, P0-2, P2-1) in v2.6.0."""

from __future__ import annotations

import json
import subprocess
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

import cns_backlog  # noqa: E402
import cns_blueprints  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_proof  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


def _call_tool(server: cns_mcp.EosMcpServer, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    assert resp is not None
    result = resp.get("result") or {}
    is_err = bool(result.get("isError"))
    content = result.get("content") or []
    payload = json.loads(content[0]["text"]) if content else {}
    return is_err, payload


def _write_card(
    ep_dir: Path,
    card_id: str,
    title: str,
    *,
    stage: str = "S1",
    status: str = "todo",
    visibility: str | None = None,
    scope_id: str | None = None,
    private: bool = False,
    is_private: bool = False,
    persona: str | None = None,
    team: str | None = None,
    branch: str | None = None,
    worktree: str | None = None,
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
        'created: "2026-12-19"',
        "created_by: owner",
        'updated: "2026-12-19"',
    ]
    if visibility is not None:
        lines.append(f"visibility: {visibility}")
    if scope_id is not None:
        lines.append(f"scope_id: {scope_id}")
    if private:
        lines.append("private: true")
    if is_private:
        lines.append("is_private: true")
    if persona:
        lines.append(f"persona: {persona}")
    if team:
        lines.append(f"team: {team}")
    if branch:
        lines.append(f'branch: "{branch}"')
    if worktree:
        lines.append(f'worktree: "{worktree}"')
    lines.extend(["---", "", f"# {card_id}", "", body or f"{title} body.", ""])
    p = work / f"{card_id}.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _make_repo(tmp_path: Path, name: str = "vr1_repo") -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\ninternal/private/\n", encoding="utf-8")
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: vr1-test\n"
        "privacy:\n"
        "  repo_posture: public\n"
        "  strict_pinning: false\n"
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
    _write_card(
        pub_ep,
        "S1-PUB",
        "PublicVisibleCard",
        visibility="public",
        persona="public_persona",
        team="public_team",
    )
    _write_card(
        pub_ep,
        "S1-SECRET",
        "Confidential Merger Plan",
        scope_id="local_private",
        persona="secret_persona",
        team="secret_team",
        body="Codeword ProjectOmega",
    )
    _write_card(
        pub_ep,
        "S1-ISPRIV",
        "IsPrivateFlagSecret",
        is_private=True,
        persona="ispriv_persona",
        team="ispriv_team",
    )
    _write_card(
        pub_ep,
        "S1-VAULT",
        "MountVaultSecretTitle",
        scope_id="mount:vault",
        persona="vault_persona",
        team="vault_team",
    )

    rpr_ep = repo / "specs" / "EPIC_002_RPR"
    (rpr_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (rpr_ep / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_002_RPR\ntitle: "RepoPrivateEpic"\nstatus: active\nscope_id: repo_private\n---\n\n# EPIC_002_RPR\n',
        encoding="utf-8",
    )
    _write_card(
        rpr_ep,
        "S1-RPR",
        "RepoPrivateOnlySecret",
        scope_id="repo_private",
        persona="rpr_persona",
        team="rpr_team",
    )

    priv_ep = repo / "internal" / "private" / "EPIC_PRIV"
    (priv_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (priv_ep / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_PRIV\ntitle: "LocalPrivateEpic"\nstatus: active\nvisibility: local_private\n---\n\n# EPIC_PRIV\n',
        encoding="utf-8",
    )
    _write_card(
        priv_ep,
        "S1-P1",
        "TopSecretLocalPrivate",
        visibility="local_private",
        persona="priv_persona",
        team="priv_team",
    )
    return repo


# ---------------------------------------------------------------------------
# P0-1: privacy classifier + backlog + site + blueprints
# ---------------------------------------------------------------------------


def test_p0_1_privacy_classifier_honors_scope_id_and_private_booleans(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "priv_cls")
    policy = cns_privacy.load_privacy_policy(repo)

    assert cns_privacy.card_matches_private_policy(card_meta={"scope_id": "public"}, policy=policy, repo_root=repo) is False
    assert cns_privacy.card_matches_private_policy(card_meta={"scope_id": "local_private"}, policy=policy, repo_root=repo) is True
    assert cns_privacy.card_matches_private_policy(card_meta={"scope_id": "repo_private"}, policy=policy, repo_root=repo) is True
    assert cns_privacy.card_matches_private_policy(card_meta={"scope_id": "mount:vault"}, policy=policy, repo_root=repo) is True
    assert cns_privacy.card_matches_private_policy(card_meta={"scope_id": "custom:isolated"}, policy=policy, repo_root=repo) is True
    assert cns_privacy.card_matches_private_policy(card_meta={"is_private": True}, policy=policy, repo_root=repo) is True
    assert cns_privacy.card_matches_private_policy(card_meta={"private": True}, policy=policy, repo_root=repo) is True


def test_p0_1_next_batch_enforces_viewer_scopes_and_mount_isolation(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "nb_repo")

    pub_srv = cns_mcp.EosMcpServer(repo, profile="readonly", agent="ro-pub", allowed_scopes=["public"])
    is_err, res_pub = _call_tool(pub_srv, "cns_next_batch", {"limit": 50})
    assert is_err is False, res_pub
    blob_pub = json.dumps(res_pub)
    assert "PublicVisibleCard" in blob_pub
    assert "Confidential Merger Plan" not in blob_pub
    assert "IsPrivateFlagSecret" not in blob_pub
    assert "MountVaultSecretTitle" not in blob_pub
    assert "RepoPrivateOnlySecret" not in blob_pub
    assert "TopSecretLocalPrivate" not in blob_pub

    # Direct build_next_batch_audit with ["public","repo_private","local_private"] MUST still hide mount:vault!
    core_viewer = cns_storage.ViewerContext.create(
        "tok-core",
        visible=frozenset({"public", "repo_private", "local_private"}),
        is_static_export=False,
        multi_user=False,
    )
    res_core = cns_backlog.build_next_batch_audit(repo, limit=50, viewer=core_viewer, epic_mod=epic)
    blob_core = json.dumps(res_core)
    assert "PublicVisibleCard" in blob_core
    assert "Confidential Merger Plan" in blob_core
    assert "RepoPrivateOnlySecret" in blob_core
    assert "MountVaultSecretTitle" not in blob_core

    # No false closeout candidate when sibling card is locked out of viewer's scope
    ep_mix = repo / "specs" / "EPIC_003_MIX"
    (ep_mix / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_mix / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_003_MIX\ntitle: "Mixed Epic"\nstatus: active\nvisibility: public\n---\n\n# EPIC_003_MIX\n',
        encoding="utf-8",
    )
    _write_card(ep_mix, "S1-DONE", "DonePublicCard", status="done", visibility="public")
    _write_card(ep_mix, "S1-LOCKED", "OpenVaultCard", status="todo", scope_id="mount:vault")
    res_mix = cns_backlog.build_next_batch_audit(repo, limit=50, viewer=core_viewer, epic_mod=epic)
    closeout_ids = [item["id"] for item in res_mix["buckets"]["closeout_candidates"]]
    assert "EPIC_003_MIX" not in closeout_ids


def test_p0_1_site_orchestration_and_autopilot_fallback_scope_enforced(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "site_repo")
    pub_viewer = cns_storage.ViewerContext.public_only()

    orch = cns_site._collect_orchestration_snapshot(repo, epic_mod=epic, exclude_private=False, viewer=pub_viewer)
    orch_blob = json.dumps(orch)
    assert "public_persona" in orch_blob
    for leak in ("secret_persona", "ispriv_persona", "vault_persona", "rpr_persona", "priv_persona"):
        assert leak not in orch_blob

    ctx = cns_site._RepoContext(
        repo_id="vr1-test",
        raw_repo_id="vr1-test",
        repo_name="VR1 Repo",
        repo_root=repo,
        config_path=None,
        extra_streams_path=None,
        exclude_private=False,
        requested_writable=False,
        forced_readonly=True,
        trust_status="trusted",
        trust_warnings=[],
        csrf_token="tok",
        cache_ttl_seconds=0.0,
        epic_mod=epic,
        is_multi_repo=False,
    )
    with patch.object(cns_site, "_load_cns_autopilot_module", return_value=None):
        dr = cns_site._collect_autopilot_dry_run_payload(ctx, viewer=pub_viewer)
    dr_blob = json.dumps(dr)
    assert "EPIC_001_PUB/S1-PUB" in dr_blob
    for leak in ("S1-SECRET", "S1-ISPRIV", "S1-VAULT", "EPIC_002_RPR", "EPIC_PRIV"):
        assert leak not in dr_blob


def test_p0_1_blueprints_existing_card_ids_spi_forwards_viewer_and_resolves_default_store(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "bp_repo")
    ep = epic.load_epic(repo / "specs" / "EPIC_001_PUB")
    pub_viewer = cns_storage.ViewerContext.public_only()

    seen_viewers: list[Any] = []
    real_load_cards = epic.load_cards

    def _spy_load_cards(ep_obj: Any, **kwargs: Any) -> Any:
        seen_viewers.append(kwargs.get("viewer"))
        return real_load_cards(ep_obj, **kwargs)

    with patch.object(epic, "load_cards", side_effect=_spy_load_cards):
        ids = cns_blueprints._existing_card_ids_spi(ep, epic, repo_root=repo, store=None, viewer=pub_viewer)
    assert seen_viewers == [pub_viewer]
    assert "S1-PUB" in ids


# ---------------------------------------------------------------------------
# P0-2: 5 MCP tools enforce ViewerContext / allowed_scopes
# ---------------------------------------------------------------------------


def test_p0_2_mcp_tool_count_and_five_tools_enforce_allowed_scopes(tmp_path: Path) -> None:
    # Verify exact 87 MCP tool count invariant (44/44/2/20/85/87)
    repo = _make_repo(tmp_path, "mcp_p02")
    profile_counts = tuple(
        len(cns_mcp.EosMcpServer(repo, profile=p, agent="cnt").handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})["result"]["tools"])
        for p in ("readonly", "owner_readonly", "inbox_only", "core", "cos", "full")
    )
    assert profile_counts == (44, 44, 2, 20, 85, 87), profile_counts
    assert len(cns_mcp.TOOL_REGISTRY) == 87
    # Initialize git repo + linked worktree bound to mount:vault card and local_private card
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    wt_vault = tmp_path / "wt_vault_secret"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feat/vault-secret", str(wt_vault)],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    _write_card(
        repo / "specs" / "EPIC_001_PUB",
        "S1-VAULT-WT",
        "VaultWorktreeCard",
        scope_id="mount:vault",
        branch="feat/vault-secret",
        worktree=str(wt_vault),
    )

    pub_cos = cns_mcp.EosMcpServer(repo, profile="cos", agent="pub-agent", allowed_scopes=["public"])
    core_ro = cns_mcp.EosMcpServer(
        repo,
        profile="owner_readonly",
        agent="core-ro",
        allowed_scopes=["public", "repo_private", "local_private"],
    )
    vault_ro = cns_mcp.EosMcpServer(
        repo,
        profile="owner_readonly",
        agent="vault-ro",
        allowed_scopes=["public", "repo_private", "local_private", "mount:vault"],
    )

    # 1. cns_knowledge_flag: blocked on local_private, repo_private, and private target_card
    is_err, kfl_priv = _call_tool(
        pub_cos,
        "cns_knowledge_flag",
        {"title": "Inject private", "epic": "EPIC_PRIV", "reason": "test"},
    )
    assert is_err is True and kfl_priv["error_type"] == "PrivacyPolicyError"
    assert not (repo / "internal" / "private" / "EPIC_PRIV" / "_cns" / "work" / "KFL-01.md").exists()

    is_err, kfl_rpr = _call_tool(
        pub_cos,
        "cns_knowledge_flag",
        {"title": "Inject rpr", "epic": "EPIC_002_RPR", "reason": "test"},
    )
    assert is_err is True and kfl_rpr["error_type"] == "PrivacyPolicyError"

    is_err, kfl_tgt = _call_tool(
        pub_cos,
        "cns_knowledge_flag",
        {"title": "Probe secret", "epic": "EPIC_001_PUB", "target_card": "S1-SECRET", "reason": "test"},
    )
    assert is_err is True and kfl_tgt["error_type"] == "PrivacyPolicyError"

    # 2. cns_worktree_status with card_id=: denied outright BEFORE probing worktree/head_sha
    is_err, wt_st_priv = _call_tool(
        pub_cos,
        "cns_worktree_status",
        {"epic": "EPIC_001_PUB", "card_id": "S1-VAULT-WT"},
    )
    assert is_err is True and wt_st_priv["error_type"] == "PrivacyPolicyError"
    assert "head_sha" not in json.dumps(wt_st_priv)
    assert "feat/vault-secret" not in json.dumps(wt_st_priv)

    # 3. cns_list_worktrees: hides mount:vault worktree from core_ro, shows to vault_ro
    is_err, wt_core = _call_tool(core_ro, "cns_list_worktrees", {})
    assert is_err is False, wt_core
    core_blob = json.dumps(wt_core)
    assert "wt_vault_secret" not in core_blob
    assert "feat/vault-secret" not in core_blob
    assert "S1-VAULT-WT" not in core_blob
    assert wt_core["count"] == 1

    is_err, wt_vault_res = _call_tool(vault_ro, "cns_list_worktrees", {})
    assert is_err is False, wt_vault_res
    assert wt_vault_res["count"] == 2
    assert "feat/vault-secret" in json.dumps(wt_vault_res)

    # 4. cns_workflow_plan: blocked on scope_id: repo_private epic in specs/
    is_err, wf_err = _call_tool(
        pub_cos,
        "cns_workflow_plan",
        {"name": "feature-cycle", "epic": "EPIC_002_RPR", "variables": {"topic": "x"}},
    )
    assert is_err is True and wf_err["error_type"] == "PrivacyPolicyError"

    # 5. cns_usage_record: blocked on local_private & scope_id: local_private cards before recording
    is_err, usage_err_priv = _call_tool(
        pub_cos,
        "cns_usage_record",
        {"card_id": "EPIC_PRIV/S1-P1", "tokens": 100, "cost_usd": 0.01},
    )
    assert is_err is True and usage_err_priv["error_type"] == "PrivacyPolicyError"

    is_err, usage_err_scoped = _call_tool(
        pub_cos,
        "cns_usage_record",
        {"epic": "EPIC_001_PUB", "card_id": "S1-SECRET", "tokens": 100, "cost_usd": 0.01},
    )
    assert is_err is True and usage_err_scoped["error_type"] == "PrivacyPolicyError"


# ---------------------------------------------------------------------------
# P2-1: sandbox PermissionError on ~/.cns + compute_proof_readiness_snapshot
# ---------------------------------------------------------------------------


def test_p2_1_verify_repo_privacy_pin_handles_sandbox_permission_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path, "pin_sbx")
    for env_key in ("CNS_HOME", "CNS_GLOBAL_HOME", "EOS_HOME", "EOS_GLOBAL_HOME"):
        monkeypatch.delenv(env_key, raising=False)

    orig_exists = Path.exists
    orig_is_symlink = Path.is_symlink

    def _deny_cns_exists(self: Path) -> bool:
        if self.name in (".cns", ".eos") and self.parent == Path.home():
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_exists(self)

    def _deny_cns_symlink(self: Path) -> bool:
        if self.name in (".cns", ".eos") and self.parent == Path.home():
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_is_symlink(self)

    with patch.object(Path, "exists", _deny_cns_exists), patch.object(Path, "is_symlink", _deny_cns_symlink):
        # Non-strict: must treat unreachable ~/.cns as absent without crashing
        res_soft = cns_privacy.verify_repo_privacy_pin(repo, policy={"strict_pinning": False}, strict_pinning=False)
        assert res_soft["ok"] is True
        assert res_soft["valid"] is True
        assert res_soft["reason"] == "unpinned"

        # Strict: must fail closed!
        res_strict = cns_privacy.verify_repo_privacy_pin(repo, policy={"strict_pinning": True}, strict_pinning=True)
        assert res_strict["ok"] is False
        assert res_strict["valid"] is False
        assert res_strict["reason"] == "deny_policy_pin_tampered"

        # Direct _raw_global_eos_dir still raises by default
        with pytest.raises(PermissionError):
            cns_privacy._raw_global_eos_dir()


def test_p2_1_compute_proof_readiness_snapshot_counts_locked_mount_cards(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "proof_snap")
    core_viewer = cns_storage.ViewerContext.create(
        "tok-core",
        visible=frozenset({"public", "repo_private", "local_private"}),
        is_static_export=False,
        multi_user=False,
    )
    snap = cns_proof.compute_proof_readiness_snapshot(
        repo,
        viewer=core_viewer,
        include_locked_artifact_count=True,
    )
    cov = snap.get("coverage") or {}
    assert "mount:vault" in (cov.get("locked_skipped_scopes") or [])
    assert int(cov.get("locked_skipped_artifacts") or 0) >= 1
