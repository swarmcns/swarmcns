"""Regression tests for Round-34 finding P1-R34-2.

Covers:
1. ``GitPlainStore`` cross-boundary conflicts returning ``Locked(..., reason="scope_conflict")``
   for ALL viewers (including ``ViewerContext.local_cli()``), skipping in ``list_refs``, and
   failing ``stat`` closed — while preserving ``local_private`` for intra-doc frontmatter conflicts.
2. ``cns_mcp`` boundary conflict narrowing returning ``_SCOPE_CONFLICT`` so ``local_cli`` cannot
   see conflicting isolated epics/sidecars in ``_epic_scope_info``, ``_collect_out_of_scope_for_viewer``,
   ``_enforce_epic_viewer_access``, ``_load_sidecar_scope_map``, or ``cns_overview``.
3. ``cns_mcp._collect_private_epic_scope`` preserving mount/stream/sidecar isolated floors on
   ``tags: [crm]`` epics (e.g. ``EPIC_015_RPCRM`` under ``storage.default_scope: mount:vault``) so
   cleared ``mount:vault`` viewers see them in ``_tool_overview``, ``_epic_scope_info``,
   ``_enforce_epic_viewer_access``, and ``_collect_out_of_scope_for_viewer`` while ``local_cli`` cannot.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402
import epic as epic_mod  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_json(path: Path, data: dict) -> Path:
    return _write(path, json.dumps(data, indent=2) + "\n")


def _make_stream_conflict_repo(
    base: Path,
    *,
    stream_extra_yaml: str = "",
    card_extra_fm: str = "",
    epic_extra_fm: str = "",
) -> tuple[Path, Path, Path]:
    repo = base / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: vault_stream\n"
            "    path: specs/EPIC_030_STI\n"
            "    visibility: mount:vault\n"
            f"{stream_extra_yaml}"
        ),
    )
    ep_dir = repo / "specs" / "EPIC_030_STI"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_030_STI\n"
            "title: Isolated Stream Epic\n"
            "status: active\n"
            f"{epic_extra_fm}"
            "---\n"
            "# EPIC_030_STI\n"
        ),
    )
    card_path = _write(
        ep_dir / "_cns" / "work" / "S1-STI.md",
        (
            "---\n"
            "id: S1-STI\n"
            "title: S1-STI Isolated Card\n"
            "status: ready\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            f"{card_extra_fm}"
            "---\n"
            "# S1-STI\n\n"
            "R34_B_CONFLICT_SECRET\n"
        ),
    )
    return repo, ep_dir, card_path


@pytest.mark.parametrize(
    ("label", "stream_extra", "card_extra", "epic_extra"),
    [
        ("stream_vis_vs_scope_id", "    scope_id: mount:other\n", "", ""),
        ("stream_vis_vs_private_true", "    private: true\n", "", ""),
        ("artifact_mount_other_in_vault_stream", "", "scope_id: mount:other\n", ""),
        ("artifact_local_private_in_vault_stream", "", "scope_id: local_private\n", ""),
        ("artifact_private_true_in_vault_stream", "", "private: true\n", ""),
        ("epic_local_private_in_vault_stream", "", "", "private: true\n"),
    ],
)
def test_p1_r34_2_git_plain_store_locks_all_viewers_on_cross_boundary_conflicts(
    tmp_path: Path,
    label: str,
    stream_extra: str,
    card_extra: str,
    epic_extra: str,
) -> None:
    """GitPlainStore.read/stat/list_refs lock out ALL viewers (including local_cli) on boundary conflicts."""
    repo, _ep_dir, _card_path = _make_stream_conflict_repo(
        tmp_path / label,
        stream_extra_yaml=stream_extra,
        card_extra_fm=card_extra,
        epic_extra_fm=epic_extra,
    )
    store = cns_storage_git.GitPlainStore(repo_root=repo)
    ref_obj = cs.ObjRef(
        backend="git_plain",
        mount="default",
        logical_key="specs/EPIC_030_STI/_cns/work/S1-STI.md",
    )
    viewers = [
        cs.ViewerContext.public_only(),
        cs.ViewerContext.local_cli(),
        cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"})),
        cs.ViewerContext(viewer_id="other", visible=frozenset({"public", "mount:other"})),
        cs.ViewerContext(
            viewer_id="all",
            visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
        ),
    ]
    for viewer in viewers:
        rd = store.read(ref_obj, viewer=viewer)
        assert isinstance(rd, cs.Locked), f"{label} leaked read to {viewer.viewer_id}: {rd}"
        assert rd.reason == "scope_conflict", f"{label} unexpected reason for {viewer.viewer_id}: {rd.reason}"
        st = store.stat(ref_obj, viewer=viewer)
        assert isinstance(st, cs.Locked), f"{label} leaked stat to {viewer.viewer_id}: {st}"
        assert st.reason == "scope_conflict"
        listed = [
            e.ref.logical_key
            for e in store.list_refs("specs/EPIC_030_STI", viewer=viewer, recursive=True)
        ]
        assert ref_obj.logical_key not in listed, f"{label} leaked list_refs to {viewer.viewer_id}: {listed}"


def test_p1_r34_2_intradoc_frontmatter_conflict_still_clamps_to_local_private(tmp_path: Path) -> None:
    """Intra-doc frontmatter conflict without cross-boundary conflict remains local_private."""
    repo = tmp_path / "intradoc"
    _write(
        repo / "specs" / "note.md",
        "---\nscope_id: mount:vault\nvisibility: mount:other\n---\nINTRADOC_TOK\n",
    )
    store = cns_storage_git.GitPlainStore(repo_root=repo)
    ref_obj = cs.ObjRef(backend="git_plain", mount="default", logical_key="specs/note.md")
    rd_cli = store.read(ref_obj, viewer=cs.ViewerContext.local_cli())
    assert isinstance(rd_cli, cs.Readable), rd_cli
    assert rd_cli.scope_id == cs.SCOPE_LOCAL_PRIVATE
    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))
    assert isinstance(store.read(ref_obj, viewer=v_vault), cs.Locked)


@pytest.mark.parametrize(
    ("label", "stream_extra", "epic_extra"),
    [
        ("stream_vis_vs_scope_id", "    scope_id: mount:other\n", ""),
        ("stream_vis_vs_private_true", "    private: true\n", ""),
        ("epic_private_true_in_vault_stream", "", "private: true\n"),
    ],
)
def test_p1_r34_2_mcp_hides_conflicting_isolated_epics_from_local_cli(
    tmp_path: Path,
    label: str,
    stream_extra: str,
    epic_extra: str,
) -> None:
    """cns_mcp returns _SCOPE_CONFLICT and blocks local_cli across all epic-scope helpers."""
    repo, ep_dir, _ = _make_stream_conflict_repo(
        tmp_path / label,
        stream_extra_yaml=stream_extra,
        epic_extra_fm=epic_extra,
    )
    v_cli = cs.ViewerContext.local_cli()
    v_all = cs.ViewerContext(
        viewer_id="all",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )

    assert cns_mcp._epic_scope_info(repo, ep_dir) == (True, cns_mcp._SCOPE_CONFLICT)

    oos_names, oos_rels, _, _ = cns_mcp._collect_out_of_scope_for_viewer(repo, v_cli)
    assert "EPIC_030_STI" in oos_names
    assert any("EPIC_030_STI" in r for r in oos_rels)

    oos_names_all, _, _, _ = cns_mcp._collect_out_of_scope_for_viewer(repo, v_all)
    assert "EPIC_030_STI" in oos_names_all

    ep_obj = epic_mod.load_epic(ep_dir)
    srv_cli = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_cli)
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._enforce_epic_viewer_access(srv_cli, ep_obj, {}, op_label="test")

    srv_all = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_all)
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._enforce_epic_viewer_access(srv_all, ep_obj, {}, op_label="test")

    ov = cns_mcp._tool_overview(srv_cli, {})
    assert "EPIC_030_STI" not in json.dumps(ov)


def test_p1_r34_2_mcp_dual_sidecar_conflict_returns_sentinel_not_local_private(tmp_path: Path) -> None:
    """Conflicting .eos-local + .cns-local sidecars yield _SCOPE_CONFLICT and hide from local_cli."""
    repo = tmp_path / "dual_sidecar"
    ep_dir = repo / "specs" / "EPIC_031_DSC"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_031_DSC\ntitle: Dual Sidecar Epic\nstatus: active\n---\n# EPIC_031_DSC\n",
    )
    _write_json(
        repo / ".cns-local" / "storage_scopes_default.json",
        {"version": 1, "scopes": {"specs/EPIC_031_DSC/_cns/EPIC.md": "mount:vault"}},
    )
    _write_json(
        repo / ".eos-local" / "storage_scopes_default.json",
        {"version": 1, "scopes": {"specs/EPIC_031_DSC/_cns/EPIC.md": "mount:other"}},
    )

    smap, ok = cns_mcp._load_sidecar_scope_map(repo)
    assert ok is True
    assert smap["specs/EPIC_031_DSC/_cns/EPIC.md"] == cns_mcp._SCOPE_CONFLICT
    assert cns_mcp._epic_scope_info(repo, ep_dir) == (True, cns_mcp._SCOPE_CONFLICT)

    v_cli = cs.ViewerContext.local_cli()
    oos_names, _, _, _ = cns_mcp._collect_out_of_scope_for_viewer(repo, v_cli)
    assert "EPIC_031_DSC" in oos_names

    store = cns_storage_git.GitPlainStore(repo_root=repo)
    ref_obj = cs.ObjRef(
        backend="git_plain",
        mount="default",
        logical_key="specs/EPIC_031_DSC/_cns/EPIC.md",
    )
    rd_cli = store.read(ref_obj, viewer=v_cli)
    assert isinstance(rd_cli, cs.Locked) and rd_cli.reason == "scope_conflict"


def test_p1_r34_2_mcp_preserves_mount_inherited_crm_epic_for_vault_viewer(tmp_path: Path) -> None:
    """EPIC_015_RPCRM (repo_private + tags:[crm]) under storage.default_scope: mount:vault stays mount:vault."""
    repo = tmp_path / "repo_default_vault"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "storage:\n"
            "  default_backend: git_plain\n"
            "  default_scope: mount:vault\n"
        ),
    )
    ep15 = repo / "specs" / "EPIC_015_RPCRM"
    _write(
        ep15 / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_015_RPCRM\n"
            "title: Repo Private CRM Under Vault\n"
            "status: active\n"
            "visibility: repo_private\n"
            "tags:\n"
            "  - crm\n"
            "---\n"
            "# EPIC_015_RPCRM\n"
        ),
    )
    _write(
        ep15 / "_cns" / "work" / "S1-RPCRM.md",
        (
            "---\n"
            "id: S1-RPCRM\n"
            "title: Vault Inherited CRM Card\n"
            "status: ready\n"
            "---\n"
            "# S1-RPCRM\n"
        ),
    )

    priv_ids, priv_rels, _ = cns_mcp._collect_private_epic_scope(repo)
    assert "EPIC_015_RPCRM" not in priv_ids
    assert not any("EPIC_015_RPCRM" in r for r in priv_rels)

    assert cns_mcp._epic_scope_info(repo, ep15) == (True, "mount:vault")

    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))
    v_cli = cs.ViewerContext.local_cli()
    v_pub = cs.ViewerContext.public_only()

    # Out-of-scope checks: visible to mount:vault, out of scope for local_cli and public_only
    oos_vault, _, _, _ = cns_mcp._collect_out_of_scope_for_viewer(repo, v_vault)
    oos_cli, _, _, _ = cns_mcp._collect_out_of_scope_for_viewer(repo, v_cli)
    oos_pub, _, _, _ = cns_mcp._collect_out_of_scope_for_viewer(repo, v_pub)
    assert "EPIC_015_RPCRM" not in oos_vault
    assert "EPIC_015_RPCRM" in oos_cli
    assert "EPIC_015_RPCRM" in oos_pub

    # _enforce_epic_viewer_access allows mount:vault, denies local_cli and public_only
    ep_obj = epic_mod.load_epic(ep15)
    srv_vault = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_vault)
    assert cns_mcp._enforce_epic_viewer_access(srv_vault, ep_obj, {}, op_label="test") == v_vault

    srv_cli = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_cli)
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._enforce_epic_viewer_access(srv_cli, ep_obj, {}, op_label="test")

    srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_pub)
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._enforce_epic_viewer_access(srv_pub, ep_obj, {}, op_label="test")

    # _tool_overview serves EPIC_015_RPCRM to cleared mount:vault+repo_private viewer
    # and hides it from local_cli and public_only.
    # (Note: EPIC_015_RPCRM also carries explicit visibility: repo_private, so
    # StoreRegistry.for_repo's default_scope=repo_private gates raw EPIC.md reads in
    # streams.py separately unless the viewer also holds repo_private.)
    v_vault_rp = cs.ViewerContext(
        viewer_id="vault_rp",
        visible=frozenset({"public", "repo_private", "mount:vault"}),
    )
    srv_vault_rp = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_vault_rp)
    ov_vault_rp = cns_mcp._tool_overview(srv_vault_rp, {})
    ep_rels_vault_rp = [e.get("rel_path") for e in (ov_vault_rp.get("epics") or [])]
    assert "specs/EPIC_015_RPCRM" in ep_rels_vault_rp, ov_vault_rp

    ov_cli = cns_mcp._tool_overview(srv_cli, {})
    ep_rels_cli = [e.get("rel_path") for e in (ov_cli.get("epics") or [])]
    assert "specs/EPIC_015_RPCRM" not in ep_rels_cli, ov_cli

    ov_pub = cns_mcp._tool_overview(srv_pub, {})
    ep_rels_pub = [e.get("rel_path") for e in (ov_pub.get("epics") or [])]
    assert "specs/EPIC_015_RPCRM" not in ep_rels_pub, ov_pub

    # Default-visibility tags:[crm] epic under storage.default_scope: mount:vault is served
    # to mount:vault-only viewer (no repo_private needed) and hidden from local_cli/public_only.
    ep16 = repo / "specs" / "EPIC_016_DEFCRM"
    _write(
        ep16 / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_016_DEFCRM\n"
            "title: Default Vis CRM Under Vault\n"
            "status: active\n"
            "tags:\n"
            "  - crm\n"
            "---\n"
            "# EPIC_016_DEFCRM\n"
        ),
    )
    _write(
        ep16 / "_cns" / "work" / "S1-DEFCRM.md",
        "---\nid: S1-DEFCRM\ntitle: Card\nstatus: ready\n---\n# S1-DEFCRM\n",
    )
    assert cns_mcp._epic_scope_info(repo, ep16) == (True, "mount:vault")
    ov_vault_only = cns_mcp._tool_overview(srv_vault, {})
    ep_rels_vault_only = [e.get("rel_path") for e in (ov_vault_only.get("epics") or [])]
    assert "specs/EPIC_016_DEFCRM" in ep_rels_vault_only, ov_vault_only
    ov_cli2 = cns_mcp._tool_overview(srv_cli, {})
    assert "specs/EPIC_016_DEFCRM" not in [e.get("rel_path") for e in (ov_cli2.get("epics") or [])]
