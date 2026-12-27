"""Regression tests for EPIC_069_A2A/S3-04 integrated security & storage seams.

Covers:
- P0 #1: cns_frontier mount & EPIC.md scope resolution + lean/experiments/theory intersection
- P0 #2: allow_plaintext_disk_index: false propagation on git_plain & companion_git mounts
- P0 #3: cns_action_policy.infer_scope_id / resolve_target_scope_id & cns_new_card prose collision
- P1 #4: cns_pods unmarked public epic scope classification under repo_posture: public
- P1 #5: cns_scale.rebuild_index honoring storage.mounts and skipping relocated_to.json tombstones
- P1 #6: worktree .cns-local/ resolution across cns_action_policy, cns_cred_gateway, and cns_a2a
- P1 #9 (partial): lazy cns_mcp import inside cns_a2a
- P2 #13: cns_openapi_call json_body schema type declaration
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FW_DIR = REPO_ROOT / "framework"
if str(FW_DIR) not in sys.path:
    sys.path.insert(0, str(FW_DIR))

import cns_a2a  # noqa: E402
import cns_action_policy  # noqa: E402
import cns_cred_gateway  # noqa: E402
import cns_frontier  # noqa: E402
import cns_mcp  # noqa: E402
import cns_pods  # noqa: E402
import cns_scale  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test Bot"], check=True)
    (path / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "init"], check=True)
    return path


def _write_epic(
    base_root: Path,
    epic_id: str,
    *,
    epic_fm: str = "",
    cards: dict[str, str] | None = None,
    rel_prefix: str = "specs",
) -> Path:
    ep_dir = base_root / rel_prefix / epic_id
    meta = ep_dir / "_cns"
    work = meta / "work"
    work.mkdir(parents=True, exist_ok=True)
    fm_body = f"id: {epic_id}\nstatus: active\n"
    if epic_fm:
        fm_body += epic_fm.rstrip() + "\n"
    (meta / "EPIC.md").write_text(f"---\n{fm_body}---\n# {epic_id}\n", encoding="utf-8")
    for cid, cbody in (cards or {}).items():
        (work / f"{cid}.md").write_text(cbody, encoding="utf-8")
    return ep_dir


# ---------------------------------------------------------------------------
# P0 #1: cns_frontier mount & EPIC.md scope resolution + adapter intersection
# ---------------------------------------------------------------------------


def test_frontier_delivery_blocks_epic_and_mount_scoped_unmarked_cards(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    mount_dir = tmp_path / "mount_secret"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n"
        "  repo_posture: public\n"
        "storage:\n"
        "  mounts:\n"
        "    secret_mount:\n"
        "      backend: git_plain\n"
        f"      path: {mount_dir}\n"
        "      default_scope: tenant:secret_client\n"
        "      epics:\n"
        "        - EPIC_002_TENANT\n",
        encoding="utf-8",
    )

    _write_epic(
        repo,
        "EPIC_001_PUB",
        epic_fm="scope_id: public",
        cards={
            "S1-01": "---\nid: S1-01\nstatus: done\ntitle: Public Card\n---\n# body\n",
        },
    )
    _write_epic(
        repo,
        "EPIC_003_LOCAL",
        epic_fm="scope_id: local_private",
        cards={
            "L1-01": "---\nid: L1-01\nstatus: todo\ntitle: Secret Local Card\n---\n# body\n",
        },
    )
    _write_epic(
        mount_dir,
        "EPIC_002_TENANT",
        cards={
            "T1-01": "---\nid: T1-01\nstatus: done\ntitle: Tenant Secret Card\n---\n# body\n",
        },
    )

    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({"public"}))
    nodes_pub, _ = cns_frontier._project_delivery_adapter(
        repo, viewer=pub_viewer, locked_scopes=set()
    )
    assert any("S1-01" in nid for nid in nodes_pub)
    assert not any("L1-01" in nid or "Secret Local" in str(v) for nid, v in nodes_pub.items())
    assert not any("T1-01" in nid or "Tenant Secret" in str(v) for nid, v in nodes_pub.items())

    export_viewer = cns_storage.ViewerContext.create(
        "export", visible=frozenset({"public"}), is_static_export=True
    )
    export_nodes, _ = cns_frontier._project_delivery_adapter(
        repo, viewer=export_viewer, locked_scopes=set()
    )
    assert any("S1-01" in nid for nid in export_nodes)
    assert not any("L1-01" in nid or "T1-01" in nid for nid in export_nodes)

    tenant_viewer = cns_storage.ViewerContext.create(
        "tenant", visible=frozenset({"public", "tenant:secret_client"})
    )
    nodes_tenant, _ = cns_frontier._project_delivery_adapter(
        repo, viewer=tenant_viewer, locked_scopes=set()
    )
    assert any("S1-01" in nid for nid in nodes_tenant)
    assert any("T1-01" in nid for nid in nodes_tenant)
    assert not any("L1-01" in nid for nid in nodes_tenant)


def test_frontier_lean_experiments_theory_intersect_epic_scope(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write_epic(repo, "EPIC_001_PUB", epic_fm="scope_id: public", cards={})
    _write_epic(repo, "EPIC_002_PRIV", epic_fm="scope_id: local_private", cards={})

    lean_hook = SimpleNamespace(
        site_snapshot=lambda _root, exclude_private=False: {
            "cards": [
                {
                    "id": "C-PUB",
                    "epic": "EPIC_001_PUB",
                    "owns_paths": ["pub.lean"],
                    "status": "done",
                    "axioms_checked": True,
                },
                {
                    "id": "C-PRIV",
                    "epic": "EPIC_002_PRIV",
                    "owns_paths": ["priv.lean"],
                    "status": "done",
                    "axioms_checked": True,
                },
            ],
            "load_bearing_graph": {
                "nodes": [
                    {"id": "Pub.thm", "name": "Pub.thm", "file": "pub.lean", "has_sorry": False},
                    {"id": "Priv.thm", "name": "Priv.thm", "file": "priv.lean", "has_sorry": False},
                ],
                "edges": [],
            },
        }
    )
    exp_hook = SimpleNamespace(
        site_snapshot=lambda _root, exclude_private=False: {
            "leaderboard": [
                {"id": "E-PUB", "epic": "EPIC_001_PUB", "title": "Pub Exp", "keep_decision": "keep"},
                {"id": "E-PRIV", "epic": "EPIC_002_PRIV", "title": "Priv Exp", "keep_decision": "keep"},
            ],
            "recent_ledger": [
                {"card_id": "L-PRIV", "epic": "EPIC_002_PRIV", "title": "Priv Ledger", "keep_decision": "discard"},
            ],
        }
    )
    theory_hook = SimpleNamespace(
        site_snapshot=lambda _root, exclude_private=False: {
            "nodes": [
                {"key": "T-PUB", "epic": "EPIC_001_PUB", "title": "Pub Claim", "kind": "claim"},
                {"key": "T-PRIV", "epic": "EPIC_002_PRIV", "title": "Priv Claim", "kind": "claim"},
            ],
            "edges": [],
        }
    )

    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({"public"}))
    hooks = {"lean": lean_hook, "experiments": exp_hook, "theory": theory_hook}

    lean_nodes = cns_frontier._project_lean_adapter(repo, hooks, viewer=pub_viewer, locked_scopes=set())
    assert "lean:Pub.thm" in lean_nodes
    assert "lean:Priv.thm" not in lean_nodes

    exp_nodes = cns_frontier._project_experiments_adapter(repo, hooks, viewer=pub_viewer, locked_scopes=set())
    assert "exp:EPIC_001_PUB/E-PUB" in exp_nodes
    assert "exp:EPIC_002_PRIV/E-PRIV" not in exp_nodes
    assert "exp:EPIC_002_PRIV/L-PRIV" not in exp_nodes

    th_nodes = cns_frontier._project_theory_adapter(repo, hooks, viewer=pub_viewer, locked_scopes=set())
    assert "theory:T-PUB" in th_nodes
    assert "theory:T-PRIV" not in th_nodes


# ---------------------------------------------------------------------------
# P0 #2: allow_plaintext_disk_index: false on git_plain & companion_git
# ---------------------------------------------------------------------------


def test_allow_plaintext_disk_index_propagated_on_git_and_companion_mounts(tmp_path: Path) -> None:
    primary = _init_git_repo(tmp_path / "primary")
    companion = _init_git_repo(tmp_path / "companion")
    gp_mount = tmp_path / "gp_mount"
    gp_mount.mkdir()

    direct_gp = cns_storage_git.GitPlainStore(
        gp_mount, mount_id="gp1", default_scope="tenant:alpha", allow_plaintext_disk_index=False
    )
    assert direct_gp.capabilities().allow_plaintext_disk_index is False

    direct_cg = cns_storage_companion_git.CompanionGitStore(
        companion,
        mount_id="cg1",
        primary_repo_root=primary,
        default_scope="tenant:beta",
        allow_plaintext_disk_index=False,
    )
    assert direct_cg.capabilities().allow_plaintext_disk_index is False
    assert direct_cg._delegate.capabilities().allow_plaintext_disk_index is False

    (primary / "cns").mkdir(exist_ok=True)
    (primary / "cns" / "cns_repo_config.yaml").write_text(
        "storage:\n"
        "  mounts:\n"
        "    gp_nodisk:\n"
        "      backend: git_plain\n"
        f"      path: {gp_mount}\n"
        "      default_scope: tenant:alpha\n"
        "      allow_plaintext_disk_index: false\n"
        "    cg_nodisk:\n"
        "      backend: companion_git\n"
        f"      path: {companion}\n"
        "      default_scope: tenant:beta\n"
        "      allow_plaintext_disk_index: false\n",
        encoding="utf-8",
    )

    reg = cns_storage.StoreRegistry.for_repo(primary)
    assert reg.get_mount("gp_nodisk").provider.capabilities().allow_plaintext_disk_index is False
    assert reg.get_mount("cg_nodisk").provider.capabilities().allow_plaintext_disk_index is False
    assert reg.get_mount("default").provider.capabilities().allow_plaintext_disk_index is True

    alpha_viewer = cns_storage.ViewerContext.create("alpha", visible=frozenset({"public", "tenant:alpha"}))
    beta_viewer = cns_storage.ViewerContext.create("beta", visible=frozenset({"public", "tenant:beta"}))
    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({"public"}))

    assert cns_frontier.viewer_has_no_disk_index_mount(primary, viewer=alpha_viewer, registry=reg) is True
    assert cns_frontier.viewer_has_no_disk_index_mount(primary, viewer=beta_viewer, registry=reg) is True
    assert cns_frontier.viewer_has_no_disk_index_mount(primary, viewer=pub_viewer, registry=reg) is False

    # Top-level storage.allow_plaintext_disk_index: false intersects default + all mounts.
    (primary / "cns" / "cns_repo_config.yaml").write_text(
        "storage:\n"
        "  allow_plaintext_disk_index: false\n"
        "  mounts:\n"
        "    gp_child:\n"
        "      backend: git_plain\n"
        f"      path: {gp_mount}\n"
        "      default_scope: tenant:alpha\n",
        encoding="utf-8",
    )
    reg_top = cns_storage.StoreRegistry.for_repo(primary)
    assert reg_top.get_mount("default").provider.capabilities().allow_plaintext_disk_index is False
    assert reg_top.get_mount("gp_child").provider.capabilities().allow_plaintext_disk_index is False
    assert cns_frontier.viewer_has_no_disk_index_mount(primary, viewer=pub_viewer, registry=reg_top) is True


# ---------------------------------------------------------------------------
# P0 #3: cns_action_policy scope inference & authoritative disk resolution
# ---------------------------------------------------------------------------


def test_action_policy_scope_inference_and_spoof_resistance(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    mount_dir = tmp_path / "tenant_mount"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n"
        "  repo_posture: public\n"
        "storage:\n"
        "  mounts:\n"
        "    client_a:\n"
        "      backend: git_plain\n"
        f"      path: {mount_dir}\n"
        "      default_scope: tenant:client_a\n"
        "      epics:\n"
        "        - EPIC_CLIENT_A\n",
        encoding="utf-8",
    )
    (repo / "cns" / "action_policy.yaml").write_text(
        "schema_version: '1'\n"
        "rules:\n"
        "  - id: allow-pub-card-create\n"
        "    effect: permit\n"
        "    tools: ['cns_new_card']\n"
        "    scopes: ['public', 'repo_private']\n"
        "  - id: forbid-local-private-trash\n"
        "    effect: forbid\n"
        "    tools: ['cns_card_trash']\n"
        "    scopes: ['local_private', 'tenant:client_a']\n",
        encoding="utf-8",
    )

    _write_epic(
        repo,
        "EPIC_PUB",
        epic_fm="scope_id: public",
        cards={"P1-01": "---\nid: P1-01\nstatus: todo\ntitle: Pub\n---\n"},
    )
    _write_epic(
        repo,
        "EPIC_HR",
        rel_prefix="internal/private",
        epic_fm="scope_id: local_private",
        cards={"H1-01": "---\nid: H1-01\nstatus: todo\ntitle: HR\n---\n"},
    )
    _write_epic(
        mount_dir,
        "EPIC_CLIENT_A",
        cards={"A1-01": "---\nid: A1-01\nstatus: todo\ntitle: ClientA\n---\n"},
    )

    # Prose "scope" on cns_new_card must never be treated as a scope_id.
    assert (
        cns_action_policy.infer_scope_id(
            {"scope": "Fix UTF-8 parser", "epic": "EPIC_PUB"},
            tool="cns_new_card",
        )
        == "repo_private"
    )
    assert cns_action_policy.infer_scope_id({"scope": "Fix UTF-8 parser"}) == "repo_private"
    assert cns_action_policy.infer_scope_id({"scope": "local_private"}) == "local_private"

    # Authoritative target resolution beats caller-spoofed scope_id: "public".
    assert (
        cns_action_policy.resolve_target_scope_id(
            repo,
            {"id": "H1-01", "epic": "internal/private/EPIC_HR", "scope_id": "public"},
            tool="cns_card_trash",
        )
        == "local_private"
    )
    assert (
        cns_action_policy.resolve_target_scope_id(
            repo,
            {"id": "A1-01", "epic": "EPIC_CLIENT_A", "scope_id": "public"},
            tool="cns_card_trash",
        )
        == "tenant:client_a"
    )
    # Public card with prose scope on cns_new_card resolves to public (permitted by policy).
    assert (
        cns_action_policy.resolve_target_scope_id(
            repo,
            {"epic": "EPIC_PUB", "scope": "Fix UTF-8 parser"},
            tool="cns_new_card",
        )
        == "public"
    )

    # Verify through CnsMcpServer tool dispatch.
    mcp_srv = cns_mcp.CnsMcpServer(repo, profile="cos", agent="tester")
    res_new = mcp_srv._handle_tools_call(
        {
            "name": "cns_new_card",
            "arguments": {
                "epic": "EPIC_PUB",
                "id": "P1-02",
                "title": "UTF-8 Fix",
                "scope": "Fix UTF-8 parser",
            },
        }
    )
    text_new = json.dumps(res_new)
    assert "ActionPolicyDeniedError" not in text_new

    res_trash = mcp_srv._handle_tools_call(
        {
            "name": "cns_card_trash",
            "arguments": {
                "epic": "internal/private/EPIC_HR",
                "card_id": "H1-01",
                "reason": "attempt on local_private epic without scope_id",
            },
        }
    )
    assert res_trash.get("isError") is True
    assert "ActionPolicyDeniedError" in json.dumps(res_trash) or "forbid" in json.dumps(res_trash).lower()


# ---------------------------------------------------------------------------
# P1 #4: cns_pods unmarked public epic scope under repo_posture: public
# ---------------------------------------------------------------------------


def test_pods_classifies_unmarked_public_epics_as_public(tmp_path: Path) -> None:
    repo = tmp_path / "pub_repo"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    _write_epic(
        repo,
        "EPIC_001_UNMARKED",
        cards={"S1-01": "---\nid: S1-01\nstatus: todo\ntitle: Unmarked\n---\n"},
    )
    _write_epic(repo, "EPIC_002_EMPTY", cards={})
    _write_epic(
        repo,
        "EPIC_003_PRIVATE",
        epic_fm="visibility: local_private",
        cards={"P1-01": "---\nid: P1-01\nstatus: todo\ntitle: Private\n---\n"},
    )

    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({"public"}))
    profiles = cns_pods.discover_epics_profile(repo, viewer=pub_viewer)
    by_id = {p["epic_id"]: p for p in profiles}
    assert "EPIC_001_UNMARKED" in by_id
    assert by_id["EPIC_001_UNMARKED"]["scope_hint"] == "public"
    assert "EPIC_002_EMPTY" in by_id
    assert by_id["EPIC_002_EMPTY"]["scope_hint"] == "public"
    assert "EPIC_003_PRIVATE" not in by_id


# ---------------------------------------------------------------------------
# P1 #5: cns_scale.rebuild_index follows storage.mounts & skips tombstones
# ---------------------------------------------------------------------------


def test_scale_rebuild_index_follows_mounts_and_skips_tombstones(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    pod1 = tmp_path / "pod1"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n"
        "  repo_posture: public\n"
        "storage:\n"
        "  mounts:\n"
        "    pod-1:\n"
        "      backend: git_plain\n"
        f"      path: {pod1}\n"
        "      default_scope: public\n"
        "      epics:\n"
        "        - EPIC_001_MOVED\n",
        encoding="utf-8",
    )

    # Stale tombstoned copy on default mount (status: todo)
    stale_ep = _write_epic(
        repo,
        "EPIC_001_MOVED",
        cards={"S1-02": "---\nid: S1-02\nstatus: todo\ntitle: Stale Copy\n---\n"},
    )
    (stale_ep / "_cns" / "relocated_to.json").write_text(
        json.dumps({"target_mount": "pod-1", "epic_id": "EPIC_001_MOVED"}),
        encoding="utf-8",
    )

    # Authoritative copy on pod-1 (status: in_progress)
    _write_epic(
        pod1,
        "EPIC_001_MOVED",
        cards={"S1-02": "---\nid: S1-02\nstatus: in_progress\ntitle: Live Pod Copy\n---\n"},
    )

    # Also test an epic that exists ONLY on pod-1 (default copy archived)
    _write_epic(
        pod1,
        "EPIC_002_ARCHIVED_SRC",
        cards={"A1-01": "---\nid: A1-01\nstatus: done\ntitle: Only On Pod1\n---\n"},
    )

    stats = cns_scale.rebuild_index(repo)
    assert stats["cards_indexed"] == 2

    store = cns_scale._open_tier1_store(repo)
    try:
        rows = store.list_card_index()
        by_uid = {r["card_uid"]: r for r in rows}
        assert by_uid["EPIC_001_MOVED/S1-02"]["status"] == "in_progress"
        assert by_uid["EPIC_001_MOVED/S1-02"]["scope_id"] == "public"
        assert by_uid["EPIC_002_ARCHIVED_SRC/A1-01"]["status"] == "done"
        assert by_uid["EPIC_002_ARCHIVED_SRC/A1-01"]["scope_id"] == "public"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# P1 #6: worktree .cns-local/ shared state across policy, vault, and A2A
# ---------------------------------------------------------------------------


def test_worktree_shares_cns_local_state_across_security_modules(tmp_path: Path) -> None:
    primary = _init_git_repo(tmp_path / "primary")
    wt = tmp_path / "wt_worker"
    subprocess.run(
        ["git", "-C", str(primary), "worktree", "add", "-q", "-b", "worker-1", str(wt)],
        check=True,
    )

    # 1. cns_action_policy approvals ledger & repo_id
    assert cns_action_policy._resolve_repo_id(wt) == cns_action_policy._resolve_repo_id(primary)
    req = cns_action_policy.request_action_approval(
        wt,
        actor="worker-1",
        profile="write_safe",
        tool="cns_card_trash",
        effect_class="change",
        target_resource="S1-01",
        scope_id="local_private",
        args={"id": "S1-01"},
        reason="needs owner approval",
        rule_ids=["ask-trash"],
    )
    assert cns_action_policy.resolve_approvals_store_path(wt) == (
        cns_action_policy.resolve_approvals_store_path(primary)
    )
    assert cns_action_policy.resolve_approvals_store_path(primary).is_file()
    assert not (wt / ".cns-local" / "action_approvals.json").exists()
    listed_reqs = cns_action_policy.list_pending_approvals(primary)
    assert any(r["request_id"] == req["request_id"] for r in listed_reqs)

    # 2. cns_cred_gateway vault
    assert cns_cred_gateway.resolve_vault_dir(wt) == cns_cred_gateway.resolve_vault_dir(primary)
    cns_cred_gateway.store_vault_credential(primary, "TEST_API_KEY", "secret-value-123")
    hit = cns_cred_gateway.read_vault_credential(wt, "TEST_API_KEY")
    assert hit is not None
    assert hit["value"] == "secret-value-123"
    assert not (wt / ".cns-local" / "vault").exists()

    # 3. cns_a2a tokens
    created = cns_a2a.create_a2a_token(primary, label="wt-peer", profile="readonly")
    assert created["ok"] is True
    wt_tokens = cns_a2a.list_a2a_tokens(wt)
    assert any(t["label"] == "wt-peer" for t in wt_tokens.get("tokens", []))
    assert not (wt / ".cns-local" / "a2a_tokens.json").exists()

    # Symlink refusal preserved
    sym = tmp_path / "sym_repo"
    os.symlink(str(primary), str(sym))
    with pytest.raises(cns_action_policy.ActionPolicyError):
        cns_action_policy._resolve_primary_state_root(sym)
    with pytest.raises(cns_cred_gateway.CredentialGatewayCustodyError):
        cns_cred_gateway.resolve_vault_dir(sym)
    with pytest.raises(cns_a2a.A2aTokenError):
        cns_a2a.list_a2a_tokens(sym)


# ---------------------------------------------------------------------------
# P1 #9 (partial): lazy cns_mcp import in cns_a2a
# ---------------------------------------------------------------------------


def test_cns_a2a_import_does_not_eagerly_import_cns_mcp() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(FW_DIR)!r}); "
                "import cns_a2a; "
                "assert 'cns_mcp' not in sys.modules, 'cns_mcp imported eagerly'; "
                "assert 'cns_site' not in sys.modules, 'cns_site imported eagerly'; "
                "print('OK')"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "OK"


# ---------------------------------------------------------------------------
# P2 #13: cns_openapi_call json_body schema includes explicit JSON type list
# ---------------------------------------------------------------------------


def test_cns_openapi_call_json_body_has_explicit_schema_type(tmp_path: Path) -> None:
    srv = cns_mcp.CnsMcpServer(tmp_path, profile="cos", agent="tester")
    tools = srv._permitted_tools()
    spec = next((t for t in tools if t["name"] == "cns_openapi_call"), None)
    assert spec is not None
    json_body_schema = spec["inputSchema"]["properties"]["json_body"]
    assert "type" in json_body_schema
    assert set(json_body_schema["type"]) >= {"object", "array", "string", "number", "boolean", "null"}


# ---------------------------------------------------------------------------
# Round-2 Carbon Audit Regressions:
#   1. P0: resolve_target_scope_id on .cns-local/streams/* bare epic & omitted epic
#   2. P1: .cns-local/pods/<pod> public mount NOT misclassified as local_private
#   3. P1: empty spare pods inherit repo default_scope & drain preserves public lens
# ---------------------------------------------------------------------------


def test_action_policy_resolve_target_scope_covers_private_streams_and_omitted_epic(tmp_path: Path) -> None:
    repo = tmp_path / "priv_stream_repo"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n"
        "streams:\n"
        "  - id: priv_hr\n"
        "    path: .cns-local/streams/priv_hr\n"
        "    private: true\n",
        encoding="utf-8",
    )
    priv_ep = repo / ".cns-local" / "streams" / "priv_hr" / "EPIC_002_PRV"
    (priv_ep / "work").mkdir(parents=True)
    (priv_ep / "EPIC.md").write_text("---\nepic_id: EPIC_002_PRV\nvisibility: local_private\n---\n", encoding="utf-8")
    (priv_ep / "work" / "S1-PRIV.md").write_text(
        "---\nid: S1-PRIV\nvisibility: local_private\nstatus: todo\ntitle: Secret\n---\n",
        encoding="utf-8",
    )

    # 1. Bare epic name pointing into .cns-local/streams/priv_hr/EPIC_002_PRV
    assert (
        cns_action_policy.resolve_target_scope_id(
            repo,
            {"epic": "EPIC_002_PRV", "card_id": "S1-PRIV"},
            tool="cns_card_trash",
        )
        == "local_private"
    )
    # 2. Omitted optional `epic` with only `card_id`
    assert (
        cns_action_policy.resolve_target_scope_id(
            repo,
            {"card_id": "S1-PRIV"},
            tool="cns_card_trash",
        )
        == "local_private"
    )
    # 3. Omitted `epic` + caller-spoofed `scope_id: public` still fails closed to local_private
    assert (
        cns_action_policy.resolve_target_scope_id(
            repo,
            {"card_id": "S1-PRIV", "scope_id": "public"},
            tool="cns_card_trash",
        )
        == "local_private"
    )


def test_pod_mounts_preserve_public_visibility_across_scale_pods_policy_and_drain(tmp_path: Path) -> None:
    repo = tmp_path / "pub_pod_repo"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: pub_pod_repo\nprivacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    _write_epic(
        repo,
        "EPIC_001_TST",
        cards={
            "S1-01": "---\nid: S1-01\nstatus: todo\ntitle: Public One\n---\n",
            "S1-02": "---\nid: S1-02\nstatus: done\ntitle: Public Two\n---\n",
        },
    )
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    boot = cns_pods.bootstrap_pods(repo, target_agents=1200, pods=2, apply=True)
    assert boot["ok"] is True

    # Empty spare pod-2 inherits repo_posture: public -> default_scope: public
    cfg_text = (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    import yaml

    cfg_doc = yaml.safe_load(cfg_text)
    assert cfg_doc["storage"]["mounts"]["pod-1"]["default_scope"] == "public"
    assert cfg_doc["storage"]["mounts"]["pod-2"]["default_scope"] == "public"

    # 1. cns_scale.rebuild_index indexes public cards on pod-1 as `public`, NOT `local_private`
    cns_storage.clear_lazy_storage_config_cache()
    cns_scale.rebuild_index(repo)
    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({"public"}))
    store = cns_scale._open_tier1_store(repo)
    try:
        rows = store.list_card_index()
        by_cid = {r["card_id"]: r for r in rows}
        assert by_cid["S1-01"]["scope_id"] == "public"
        assert by_cid["S1-02"]["scope_id"] == "public"
    finally:
        store.close()

    # 2. cns_pods.discover_epics_profile still sees EPIC_001_TST as `public`
    profiles = cns_pods.discover_epics_profile(repo, viewer=pub_viewer)
    assert len(profiles) == 1
    assert profiles[0]["epic_id"] == "EPIC_001_TST"
    assert profiles[0]["scope_hint"] == "public"

    # 3. cns_action_policy.resolve_target_scope_id resolves public pod epic as `public`
    assert (
        cns_action_policy.resolve_target_scope_id(repo, {"epic": "EPIC_001_TST"}, tool="cns_claim")
        == "public"
    )

    # 4. Draining pod-1 -> pod-2 preserves public visibility in Mission Lenses (`delivery`)
    dr = cns_pods.drain_pod(repo, "pod-1", to_pod="pod-2", apply=True)
    assert dr["ok"] is True
    cns_storage.clear_lazy_storage_config_cache()
    lens = cns_frontier.build_lens(repo, "delivery", viewer=pub_viewer)
    assert len(lens.get("nodes") or []) >= 2


def test_bound_mount_post_cutover_full_card_lifecycle_and_blind_review(tmp_path: Path) -> None:
    """Round-3 Carbon E2E: new/claim/comment/verify/review-packet/release work on pod-bound & archived-source epics."""
    import cns_blind_review
    import cns_storage_relocate
    import epic as epic_mod

    repo = tmp_path / "pod_lifecycle_repo"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: pod_lifecycle_repo\n"
        "privacy:\n"
        "  repo_posture: public\n"
        "skeptic:\n"
        "  auto_on_done: true\n"
        "  require_fresh_evidence: true\n"
        "  require_evidence_files: true\n",
        encoding="utf-8",
    )
    epic_mod.init_epic(repo / "specs" / "EPIC_001_TST", "EPIC_001_TST", title="Pod Lifecycle Test")
    ep = epic_mod.load_epic(repo / "specs" / "EPIC_001_TST")
    epic_mod.new_card(ep, "S1-01", title="Pre-cutover card", stage="S1", scope="Initial scope")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    # Bootstrap onto 2 pods (moves EPIC_001_TST to pod-1)
    boot = cns_pods.bootstrap_pods(repo, target_agents=1200, pods=2, apply=True)
    assert boot["ok"] is True
    cns_storage.clear_lazy_storage_config_cache()

    # 1. `new_card` after cutover writes to pod-1 (NOT tombstoned default mount)
    ep_after = epic_mod.load_epic(repo / "specs" / "EPIC_001_TST")
    epic_mod.new_card(ep_after, "S1-02", title="Post-cutover card", stage="S1", scope="Bound scope")
    assert not (repo / "specs" / "EPIC_001_TST" / "_cns" / "work" / "S1-02.md").exists()
    assert (repo / ".cns-local" / "pods" / "pod-1" / "specs" / "EPIC_001_TST" / "_cns" / "work" / "S1-02.md").is_file()

    # Duplicate creation on bound mount still raises CnsError
    with pytest.raises(epic_mod.CnsError, match="already exists"):
        epic_mod.new_card(ep_after, "S1-02", title="Dup", stage="S1", scope="Dup")

    # 2. load_cards sees both S1-01 and S1-02
    cards_now, errs = epic_mod.load_cards(ep_after)
    assert not errs
    assert set(cards_now.keys()) == {"S1-01", "S1-02"}

    # 3. claim -> comment -> failed verify (must block Skeptic QA!) -> pass verify -> blind review -> release!
    epic_mod.claim_card(ep_after, "S1-02", agent="worker-1", owns_paths=["src/mod.py"])
    comm = epic_mod.add_card_comment_epic(ep_after, "S1-02", author="worker-1", message="Verified comment on pod-1")
    assert comm["card_id"] == "S1-02"
    v_fail = epic_mod.run_card_verification(ep_after, "S1-02", [sys.executable, "-c", "import sys; sys.exit(1)"], agent="worker-1")
    assert v_fail["exit_code"] == 1
    with pytest.raises(epic_mod.CnsError, match="failed_verification_receipt|Skeptic QA rejected"):
        epic_mod.release_card(
            ep_after,
            "S1-02",
            agent="worker-1",
            status="done",
            note="Should be blocked by exit-1 receipt",
            skeptic_by="verifier",
        )
    v_res = epic_mod.run_card_verification(ep_after, "S1-02", [sys.executable, "-c", "print('ok')"], agent="worker-1")
    assert v_res["exit_code"] == 0
    # resolve_evidence_path returns the real POSIX file on pod-1 (so .is_file() is True)
    resolved_ev = epic_mod.resolve_evidence_path(ep_after, "evidence/verify-S1-02.log", repo_root=repo)
    assert resolved_ev is not None and resolved_ev.is_file()
    assert ".cns-local/pods/pod-1" in resolved_ev.as_posix()
    # Zero empty evidence dir recreated on tombstoned default mount
    assert not (repo / "specs" / "EPIC_001_TST" / "evidence").exists()
    pkt = cns_blind_review.build_blind_review_packet(ep_after, "S1-02", repo_root=repo)
    assert pkt["card_id"] == "S1-02"
    assert len(pkt.get("verification_receipts") or pkt.get("receipts") or []) >= 1
    epic_mod.release_card(
        ep_after,
        "S1-02",
        agent="worker-1",
        status="done",
        note="Done on pod-1",
        skeptic_by="verifier",
    )
    done_cards, _ = epic_mod.load_cards(ep_after)
    assert done_cards["S1-02"].status == "done"
    assert done_cards["S1-02"].meta.get("evidence_hashes"), "evidence_hashes must be populated on bound mount"

    # Stale evidence scan reports 0 stale cards on pod-1
    import streams as streams_mod

    stale_rep = streams_mod.scan_repo_stale_evidence(repo, epic_mod=epic_mod)
    assert not stale_rep, f"Unexpected stale evidence on pod-1: {stale_rep}"

    # 4. Relocate with --archive-source onto pod-2 and verify S1-01 lifecycle works with 0 files on default
    rel = cns_storage_relocate.relocate_mount(
        repo,
        "EPIC_001_TST",
        to_mount="pod-2",
        from_mount="pod-1",
        dry_run=False,
        archive_source=True,
    )
    assert rel.ok is True
    cns_storage.clear_lazy_storage_config_cache()
    ep_pod2 = epic_mod.load_epic(repo / "specs" / "EPIC_001_TST")
    epic_mod.claim_card(ep_pod2, "S1-01", agent="worker-2", owns_paths=["src/other.py"])
    epic_mod.add_card_comment_epic(ep_pod2, "S1-01", author="worker-2", message="Works after archive-source")
    pkt2 = cns_blind_review.build_blind_review_packet(ep_pod2, "S1-01", repo_root=repo)
    assert pkt2["card_id"] == "S1-01"


