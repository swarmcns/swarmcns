"""Regression tests for Round-30 finding P1-R30-2 (policy clamping & ScopeId validation)."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_autopilot_kernel  # noqa: E402
import cns_backlog  # noqa: E402
import cns_housekeep  # noqa: E402
import cns_hygiene  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage as cs  # noqa: E402
import epic  # noqa: E402
import knowledge  # noqa: E402
import streams  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_p1_r30_2_repo(tmp_path: Path) -> Path:
    """Create a public-posture repo with a policy-private EPIC.md and sibling test epics."""
    repo = tmp_path / "r30_b_repo"
    repo.mkdir(parents=True, exist_ok=True)
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
        ),
    )

    # 1. Policy-private epic disguised with scope_id: public + comma-separated tags: "public, crm"
    crm_ep = repo / "specs" / "EPIC_010_CRM" / "_cns"
    _write(
        crm_ep / "EPIC.md",
        (
            "---\n"
            "id: EPIC_010_CRM\n"
            "title: Public Disguised CRM Epic\n"
            "status: active\n"
            "scope_id: public\n"
            'tags: "public, crm"\n'
            "---\n"
            "# EPIC_010_CRM\n"
        ),
    )
    _write(crm_ep / "STATE.md", "# State\n\nActive.\n")
    _write(crm_ep / "DECISIONS.md", "# Decisions\n")
    _write(
        crm_ep / "work" / "S1-CRM-ONLY.md",
        (
            "---\n"
            "id: S1-CRM-ONLY\n"
            "title: Secret Deal Card\n"
            "status: ready\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "---\n"
            "# Secret Deal Card\n\n"
            "## Acceptance criteria\n"
            "- [ ] Keep deal confidential.\n"
        ),
    )

    # 2. repo_private epic with tags: [crm] -> must clamp to local_private
    rp_crm_ep = repo / "specs" / "EPIC_015_RPCRM" / "_cns"
    _write(
        rp_crm_ep / "EPIC.md",
        (
            "---\n"
            "id: EPIC_015_RPCRM\n"
            "title: Repo Private CRM Epic\n"
            "status: active\n"
            "scope_id: repo_private\n"
            "tags: [crm]\n"
            "---\n"
            "# EPIC_015_RPCRM\n"
        ),
    )
    _write(rp_crm_ep / "STATE.md", "# State\n\nActive.\n")
    _write(rp_crm_ep / "DECISIONS.md", "# Decisions\n")
    _write(
        rp_crm_ep / "work" / "S1-RP-CHILD.md",
        (
            "---\n"
            "id: S1-RP-CHILD\n"
            "title: Hidden Repo Private Deal\n"
            "status: ready\n"
            "---\n"
            "# Hidden Repo Private Deal\n"
        ),
    )

    # 3. Isolated mount:vault epic with tags: [crm] -> must preserve mount:vault
    mnt_ep = repo / "specs" / "EPIC_020_MNT" / "_cns"
    _write(
        mnt_ep / "EPIC.md",
        (
            "---\n"
            "id: EPIC_020_MNT\n"
            "title: Vault Mount Epic\n"
            "status: active\n"
            "scope_id: mount:vault\n"
            "tags: [crm]\n"
            "---\n"
            "# EPIC_020_MNT\n"
        ),
    )
    _write(mnt_ep / "STATE.md", "# State\n\nActive.\n")
    _write(mnt_ep / "DECISIONS.md", "# Decisions\n")
    _write(
        mnt_ep / "work" / "S1-MNT-ONLY.md",
        (
            "---\n"
            "id: S1-MNT-ONLY\n"
            "title: Vault Card\n"
            "status: ready\n"
            "---\n"
            "# Vault Card\n"
        ),
    )

    # 4. Ordinary public epic with a repo_private + crm card, plain repo_private card,
    #    isolated mount:vault + crm card, and tenant:org:team card
    pub_ep = repo / "specs" / "EPIC_001_PUB" / "_cns"
    _write(
        pub_ep / "EPIC.md",
        (
            "---\n"
            "id: EPIC_001_PUB\n"
            "title: Public Epic\n"
            "status: active\n"
            "scope_id: public\n"
            "---\n"
            "# EPIC_001_PUB\n"
        ),
    )
    _write(pub_ep / "STATE.md", "# State\n\nActive.\n")
    _write(pub_ep / "DECISIONS.md", "# Decisions\n")
    _write(
        pub_ep / "work" / "S1-RP-CRM.md",
        (
            "---\n"
            "id: S1-RP-CRM\n"
            "title: Repo Private CRM Card\n"
            "status: ready\n"
            "scope_id: repo_private\n"
            "tags: [crm]\n"
            "---\n"
            "# Repo Private CRM Card\n"
        ),
    )
    _write(
        pub_ep / "work" / "S1-RP-OK.md",
        (
            "---\n"
            "id: S1-RP-OK\n"
            "title: Ordinary Repo Private Card\n"
            "status: ready\n"
            "scope_id: repo_private\n"
            "---\n"
            "# Ordinary Repo Private Card\n"
        ),
    )
    _write(
        pub_ep / "work" / "S1-MNT-CRM.md",
        (
            "---\n"
            "id: S1-MNT-CRM\n"
            "title: Isolated Mount CRM Card\n"
            "status: ready\n"
            "scope_id: mount:vault\n"
            "tags: [crm]\n"
            "---\n"
            "# Isolated Mount CRM Card\n"
        ),
    )
    _write(
        pub_ep / "work" / "S1-TENANT.md",
        (
            "---\n"
            "id: S1-TENANT\n"
            "title: TenantOrgTeamCard\n"
            "status: ready\n"
            "visibility: tenant:org:team\n"
            "---\n"
            "# TenantOrgTeamCard\n"
        ),
    )
    _write(
        pub_ep / "work" / "S1-BADVIS.md",
        (
            "---\n"
            "id: S1-BADVIS\n"
            "title: BadMountVisCard\n"
            "status: ready\n"
            "visibility: mount:a..b\n"
            "---\n"
            "# BadMountVisCard\n"
        ),
    )
    return repo


def test_cns_privacy_isolated_visibility_matches_is_valid_scope_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Valid tenant:org:team passes without warning; invalid mount:a..b fails closed."""
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cns_privacy"):
        valid_res = cns_privacy.card_has_local_private_policy(
            {"visibility": "tenant:org:team"},
            repo_root=None,
        )
    assert cs.is_valid_scope_id("tenant:org:team") is True
    assert valid_res is False
    assert not any("Unrecognized visibility" in rec.message for rec in caplog.records)

    invalid_dotdot = cns_privacy.card_has_local_private_policy(
        {"visibility": "mount:a..b"},
        repo_root=None,
    )
    assert cs.is_valid_scope_id("mount:a..b") is False
    assert invalid_dotdot is True

    overlong = "mount:" + ("a" * 60)
    assert len(overlong) == 66
    assert cs.is_valid_scope_id(overlong) is False
    assert (
        cns_privacy.card_has_local_private_policy({"visibility": overlong}, repo_root=None)
        is True
    )


def test_multi_user_mcp_search_respects_tenant_org_team_and_blocks_bad_mount(
    tmp_path: Path,
) -> None:
    """multi_user MCP cns_search serves tenant:org:team to cleared viewer and hides mount:a..b."""
    repo = _make_p1_r30_2_repo(tmp_path)

    server_tenant = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        viewer=cs.ViewerContext(
            viewer_id="tenant-user",
            visible=frozenset({"public", "tenant:org:team"}),
            multi_user=True,
        ),
    )
    res_tenant = server_tenant._handle_tools_call(
        {"name": "cns_search", "arguments": {"query": "TenantOrgTeamCard"}}
    )
    assert not res_tenant.get("isError"), res_tenant
    payload_tenant = json.dumps(res_tenant)
    assert "S1-TENANT" in payload_tenant

    res_bad = server_tenant._handle_tools_call(
        {"name": "cns_search", "arguments": {"query": "BadMountVisCard"}}
    )
    assert not res_bad.get("isError"), res_bad
    payload_bad = json.dumps(res_bad)
    assert "S1-BADVIS" not in payload_bad

    server_pub = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        viewer=cs.ViewerContext(
            viewer_id="pub-user",
            visible=frozenset({"public"}),
            multi_user=True,
        ),
    )
    res_pub = server_pub._handle_tools_call(
        {"name": "cns_search", "arguments": {"query": "TenantOrgTeamCard"}}
    )
    assert not res_pub.get("isError"), res_pub
    payload_pub = json.dumps(res_pub)
    assert "S1-TENANT" not in payload_pub


def test_sibling_epic_resolvers_clamp_policy_private_and_preserve_isolated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All sibling epic resolvers clamp public/repo_private + policy epics to local_private."""
    repo = _make_p1_r30_2_repo(tmp_path)
    policy = cns_privacy.load_privacy_policy(repo)
    all_streams = cns_privacy._load_all_configured_streams(repo)

    crm_dir = repo / "specs" / "EPIC_010_CRM"
    rp_crm_dir = repo / "specs" / "EPIC_015_RPCRM"
    mnt_dir = repo / "specs" / "EPIC_020_MNT"

    crm_ep = epic.Epic(crm_dir)
    rp_crm_ep = epic.Epic(rp_crm_dir)
    mnt_ep = epic.Epic(mnt_dir)

    crm_meta = cns_backlog._read_epic_meta_dict(crm_ep, epic)
    rp_crm_meta = cns_backlog._read_epic_meta_dict(rp_crm_ep, epic)
    mnt_meta = cns_backlog._read_epic_meta_dict(mnt_ep, epic)

    # 1. cns_backlog._resolve_epic_effective_scope
    assert cns_backlog._resolve_epic_effective_scope(
        crm_ep, crm_meta, repo_root=repo, policy=policy, configured_streams=all_streams
    ) == (True, "local_private")
    assert cns_backlog._resolve_epic_effective_scope(
        rp_crm_ep, rp_crm_meta, repo_root=repo, policy=policy, configured_streams=all_streams
    ) == (True, "local_private")
    assert cns_backlog._resolve_epic_effective_scope(
        mnt_ep, mnt_meta, repo_root=repo, policy=policy, configured_streams=all_streams
    ) == (False, "mount:vault")

    # 2. MCP cns_next_batch on public-only server must not leak EPIC_010_CRM/S1-CRM-ONLY
    server_pub = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        allowed_scopes={"public"},
    )
    nb_res = server_pub._handle_tools_call({"name": "cns_next_batch", "arguments": {}})
    assert not nb_res.get("isError"), nb_res
    nb_json = json.dumps(nb_res)
    assert "EPIC_010_CRM" not in nb_json
    assert "S1-CRM-ONLY" not in nb_json
    assert "Secret Deal Card" not in nb_json
    assert "EPIC_015_RPCRM" not in nb_json
    assert "S1-RP-CHILD" not in nb_json

    # 3. cns_hygiene.audit_backlog_hygiene on public_only viewer
    hygiene_res = cns_hygiene.audit_backlog_hygiene(
        repo,
        viewer=cs.ViewerContext.public_only(),
    )
    hygiene_json = json.dumps(hygiene_res, default=str)
    assert "EPIC_010_CRM" not in hygiene_json
    assert "S1-CRM-ONLY" not in hygiene_json
    assert "Secret Deal Card" not in hygiene_json
    assert "EPIC_015_RPCRM" not in hygiene_json

    # 4. cns_autopilot_kernel._filter_quarantined_cards_for_viewer fallback branch
    with monkeypatch.context() as mp:
        mp.delattr(cns_backlog, "_resolve_epic_effective_scope")
        kept = cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo,
            [
                "EPIC_010_CRM/S1-CRM-ONLY",
                "EPIC_015_RPCRM/S1-RP-CHILD",
                "EPIC_020_MNT/S1-MNT-ONLY",
                "EPIC_001_PUB/S1-RP-OK",
            ],
            viewer=cs.ViewerContext.public_only(),
        )
        assert kept == []
        kept_mnt = cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo,
            [
                "EPIC_010_CRM/S1-CRM-ONLY",
                "EPIC_015_RPCRM/S1-RP-CHILD",
                "EPIC_020_MNT/S1-MNT-ONLY",
            ],
            viewer=cs.ViewerContext(
                viewer_id="mnt-viewer",
                visible=frozenset({"public", "mount:vault"}),
            ),
        )
        assert kept_mnt == ["EPIC_020_MNT/S1-MNT-ONLY"]

    # 5. cns_housekeep._resolve_epic_scope_id + _collect_private_scope
    assert (
        cns_housekeep._resolve_epic_scope_id(
            repo, crm_dir, policy=policy, configured_streams=all_streams
        )
        == "local_private"
    )
    assert (
        cns_housekeep._resolve_epic_scope_id(
            repo, rp_crm_dir, policy=policy, configured_streams=all_streams
        )
        == "local_private"
    )
    assert (
        cns_housekeep._resolve_epic_scope_id(
            repo, mnt_dir, policy=policy, configured_streams=all_streams
        )
        == "mount:vault"
    )
    hk_priv_ids, _hk_priv_rels = cns_housekeep._collect_private_scope(repo)
    assert "EPIC_010_CRM" in hk_priv_ids
    assert "EPIC_015_RPCRM" in hk_priv_ids
    assert "EPIC_020_MNT" not in hk_priv_ids

    # 6. knowledge._epic_scope_for_coverage
    assert knowledge._epic_scope_for_coverage(
        repo,
        SimpleNamespace(root=crm_dir, name="EPIC_010_CRM"),
        policy=policy,
        all_streams=all_streams,
        priv_names=set(),
        priv_dirs=set(),
        priv_rels=[],
    ) == (True, "local_private")
    assert knowledge._epic_scope_for_coverage(
        repo,
        SimpleNamespace(root=rp_crm_dir, name="EPIC_015_RPCRM"),
        policy=policy,
        all_streams=all_streams,
        priv_names=set(),
        priv_dirs=set(),
        priv_rels=[],
    ) == (True, "local_private")
    assert knowledge._epic_scope_for_coverage(
        repo,
        SimpleNamespace(root=mnt_dir, name="EPIC_020_MNT"),
        policy=policy,
        all_streams=all_streams,
        priv_names=set(),
        priv_dirs=set(),
        priv_rels=[],
    ) == (True, "mount:vault")

    # 7. cns_mcp._collect_private_epic_scope
    mcp_priv_names, _mcp_priv_rels, _mcp_priv_dirs = cns_mcp._collect_private_epic_scope(repo)
    assert "EPIC_010_CRM" in mcp_priv_names
    assert "EPIC_015_RPCRM" in mcp_priv_names
    assert "EPIC_020_MNT" not in mcp_priv_names


def test_collect_private_board_scope_clamps_repo_private_policy_cards(tmp_path: Path) -> None:
    """repo_private cards matching local_private policy are redacted from repo_private viewers."""
    repo = _make_p1_r30_2_repo(tmp_path)

    v_rp = cs.ViewerContext(
        viewer_id="rp-viewer",
        visible=frozenset({"public", "repo_private"}),
    )
    scope_rp = streams.collect_private_board_scope(repo, viewer=v_rp)
    assert "EPIC_001_PUB/S1-RP-CRM" in scope_rp["priv_card_uids"]
    assert "EPIC_001_PUB/S1-RP-OK" not in scope_rp["priv_card_uids"]
    assert "EPIC_001_PUB/S1-MNT-CRM" in scope_rp["priv_card_uids"]
    assert "EPIC_010_CRM/S1-CRM-ONLY" in scope_rp["priv_card_uids"]
    assert "EPIC_015_RPCRM/S1-RP-CHILD" in scope_rp["priv_card_uids"]
    assert "EPIC_020_MNT/S1-MNT-ONLY" in scope_rp["priv_card_uids"]

    v_rp_mnt = cs.ViewerContext(
        viewer_id="rp-mnt-viewer",
        visible=frozenset({"public", "repo_private", "mount:vault"}),
    )
    scope_rp_mnt = streams.collect_private_board_scope(repo, viewer=v_rp_mnt)
    assert "EPIC_001_PUB/S1-RP-CRM" in scope_rp_mnt["priv_card_uids"]
    assert "EPIC_001_PUB/S1-MNT-CRM" not in scope_rp_mnt["priv_card_uids"]
    assert "EPIC_020_MNT/S1-MNT-ONLY" not in scope_rp_mnt["priv_card_uids"]

    v_pub = cs.ViewerContext.public_only()
    scope_pub = streams.collect_private_board_scope(repo, viewer=v_pub)
    assert "EPIC_001_PUB/S1-RP-OK" in scope_pub["priv_card_uids"]
    assert "EPIC_001_PUB/S1-RP-CRM" in scope_pub["priv_card_uids"]
