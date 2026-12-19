"""Regression tests for Round-35 finding P1-R35-2.

Covers all three parts:
1. ``cns_mcp._derive_effective_card_scope`` returns ``_SCOPE_CONFLICT`` on
   card/epic/sidecar cross-boundary conflicts instead of early-returning
   ``local_private``, and applies ``card_private`` policy (e.g. ``tags: [crm]``)
   ONLY after folding card explicit scope + epic scope + sidecar scope and only
   when still in ``(public, repo_private)`` so ``S1-CRM`` inside a
   ``mount:vault`` epic stays ``mount:vault`` and is returned by ``_tool_ready``.
2. ``cns_mcp._resolve_locked_card_scope`` recognizes ``scope_conflict`` on locked
   cards (both ``card.error`` / ``card.lock_reason`` and ``prov.read``
   ``Locked(..., reason="scope_conflict")``), guards ``ViewerContext.create``
   against ``_SCOPE_CONFLICT``, and callers use ``_viewer_can_see_scope`` so
   conflicting cards like ``EPIC_002_LP/S4-VAULT`` appear in ``oos_card_uids``
   for ``ViewerContext.local_cli()``.
3. ``cns_recall._epic_frontmatter_and_mount_scope`` and its callers fold
   owning stream and sidecar isolated floors BEFORE applying
   ``_meta_has_local_private_policy`` so ``tags: [crm]`` epics in isolated
   ``mount:vault`` streams/sidecars stay ``mount:vault`` in
   ``list_epics_index`` and ``query_recall`` while explicit ``private: true``
   still collides to ``_SCOPE_CONFLICT``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_mcp  # noqa: E402
import cns_recall  # noqa: E402
import cns_storage as cs  # noqa: E402
import epic as epic_mod  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_json(path: Path, data: dict) -> Path:
    return _write(path, json.dumps(data, indent=2) + "\n")


# ---------------------------------------------------------------------------
# Part 1: cns_mcp._derive_effective_card_scope + _tool_ready
# ---------------------------------------------------------------------------


def test_p1_r35_2_derive_effective_card_scope_conflict_and_policy_order(tmp_path: Path) -> None:
    """Explicit private vs isolated scope returns _SCOPE_CONFLICT; policy tags preserve isolated floor."""
    assert (
        cns_mcp._derive_effective_card_scope({"id": "S2", "private": True}, "mount:vault")
        == cns_mcp._SCOPE_CONFLICT
    )
    assert (
        cns_mcp._derive_effective_card_scope({"id": "S3", "scope_id": "mount:vault"}, "local_private")
        == cns_mcp._SCOPE_CONFLICT
    )
    assert (
        cns_mcp._derive_effective_card_scope({"id": "S4", "visibility": "private"}, "mount:vault")
        == cns_mcp._SCOPE_CONFLICT
    )
    assert (
        cns_mcp._derive_effective_card_scope({"id": "S5", "is_private": "yes"}, "mount:vault")
        == cns_mcp._SCOPE_CONFLICT
    )
    assert (
        cns_mcp._derive_effective_card_scope(
            {"id": "S6", "tags": ["crm"]}, "mount:vault", card_private=True
        )
        == "mount:vault"
    )
    assert (
        cns_mcp._derive_effective_card_scope(
            {"id": "S7", "tags": ["crm"]}, "public", card_private=True
        )
        == cs.SCOPE_LOCAL_PRIVATE
    )
    assert (
        cns_mcp._derive_effective_card_scope(
            {"id": "S8", "tags": ["crm"]}, "repo_private", card_private=True
        )
        == cs.SCOPE_LOCAL_PRIVATE
    )

    # Sidecar-inherited mount:vault preserves tags:[crm] card; conflicting sidecar -> _SCOPE_CONFLICT
    repo = tmp_path / "repo_sc"
    ep_dir = repo / "specs" / "EPIC_015_SC"
    _write(ep_dir / "_cns" / "EPIC.md", "---\nid: EPIC_015_SC\ntitle: Sc\n---\n")
    _write(ep_dir / "_cns" / "work" / "S1-CRM.md", "---\nid: S1-CRM\ntitle: Crm\ntags:\n  - crm\n---\n")
    _write_json(
        repo / ".cns-local" / "storage_scopes_default.json",
        {"version": 1, "scopes": {"specs/EPIC_015_SC/_cns/work/S1-CRM.md": "mount:vault"}},
    )
    ep = epic_mod.load_epic(ep_dir)
    assert (
        cns_mcp._derive_effective_card_scope(
            {"id": "S1-CRM", "tags": ["crm"]},
            cs.SCOPE_PUBLIC,
            card_private=True,
            repo_root=repo,
            ep=ep,
            card_id="S1-CRM",
        )
        == "mount:vault"
    )
    assert (
        cns_mcp._derive_effective_card_scope(
            {"id": "S1-CRM", "private": True},
            cs.SCOPE_PUBLIC,
            card_private=True,
            repo_root=repo,
            ep=ep,
            card_id="S1-CRM",
        )
        == cns_mcp._SCOPE_CONFLICT
    )


@pytest.mark.parametrize("mode", ["storage_default_scope", "stream_visibility"])
def test_p1_r35_2_tool_ready_returns_crm_card_in_vault_epic(tmp_path: Path, mode: str) -> None:
    """S1-CRM (tags:[crm], status:todo) in mount:vault epic is served to mount:vault viewers."""
    repo = tmp_path / f"repo_{mode}"
    if mode == "storage_default_scope":
        cfg = (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "storage:\n"
            "  default_scope: mount:vault\n"
        )
    else:
        cfg = (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "streams:\n"
            "  - id: vault_stream\n"
            "    path: specs/EPIC_015_RPCRM\n"
            "    visibility: mount:vault\n"
        )
    _write(repo / "cns" / "cns_repo_config.yaml", cfg)
    ep_dir = repo / "specs" / "EPIC_015_RPCRM"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_015_RPCRM\ntitle: Vault CRM Epic\ntags:\n  - crm\n---\nBody\n",
    )
    _write(
        ep_dir / "_cns" / "work" / "S1-CRM.md",
        (
            "---\n"
            "id: S1-CRM\n"
            "title: Vault CRM Task\n"
            "status: todo\n"
            "tags:\n"
            "  - crm\n"
            "---\n"
            "VAULT_CRM_CARD_BODY\n"
        ),
    )

    v_vault = cs.ViewerContext(
        viewer_id="vault",
        visible=frozenset({"public", "mount:vault"}),
    )
    v_cli = cs.ViewerContext.local_cli()
    v_pub = cs.ViewerContext.public_only()

    srv_vault = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_vault)
    res_vault = cns_mcp._tool_ready(srv_vault, {"exclude_private": False})
    card_ids_vault = [c.get("id") for c in (res_vault.get("cards") or [])]
    assert "S1-CRM" in card_ids_vault, res_vault

    srv_cli = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_cli)
    res_cli = cns_mcp._tool_ready(srv_cli, {"exclude_private": False})
    assert "S1-CRM" not in [c.get("id") for c in (res_cli.get("cards") or [])]

    srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_pub)
    res_pub = cns_mcp._tool_ready(srv_pub, {"exclude_private": False})
    assert "S1-CRM" not in [c.get("id") for c in (res_pub.get("cards") or [])]


# ---------------------------------------------------------------------------
# Part 2: cns_mcp._resolve_locked_card_scope + oos_card_uids for local_cli
# ---------------------------------------------------------------------------


def test_p1_r35_2_locked_scope_conflict_added_to_oos_for_local_cli(tmp_path: Path) -> None:
    """S4-VAULT (scope_id: mount:vault) in private:true EPIC_002_LP is hidden from local_cli."""
    repo = tmp_path / "repo_lp_conflict"
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    ep_dir = repo / "specs" / "EPIC_002_LP"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_002_LP\ntitle: Local Private Epic\nprivate: true\n---\n",
    )
    _write(
        ep_dir / "_cns" / "work" / "S4-VAULT.md",
        (
            "---\n"
            "id: S4-VAULT\n"
            "title: Conflicting Vault Card\n"
            "status: todo\n"
            "scope_id: mount:vault\n"
            "---\n"
            "CONFLICT_SECRET_TOKEN\n"
        ),
    )

    v_cli = cs.ViewerContext.local_cli()
    _oos_eps, _oos_rels, oos_card_uids, _oos_cids = cns_mcp._collect_out_of_scope_for_viewer(
        repo, v_cli
    )
    assert "EPIC_002_LP/S4-VAULT" in oos_card_uids, oos_card_uids

    # _collect_visible_isolated_anchors must fail closed without raising ValueError
    _iso_eps, _iso_rels, iso_uids, _iso_cids = cns_mcp._collect_visible_isolated_anchors(
        repo,
        cs.ViewerContext(
            viewer_id="all",
            visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
        ),
    )
    assert "EPIC_002_LP/S4-VAULT" not in iso_uids

    # Direct unit checks for _resolve_locked_card_scope conflict branches
    ep = epic_mod.load_epic(ep_dir)
    c_err = SimpleNamespace(
        id="S4-VAULT",
        error="artifact locked (scope=local_private): scope_conflict",
        read_state="locked",
        meta={},
        path=ep_dir / "_cns" / "work" / "S4-VAULT.md",
        ref=None,
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep, "S4-VAULT", c_err, cs.SCOPE_LOCAL_PRIVATE, {}, True, card_lp=True
    ) == (cns_mcp._SCOPE_CONFLICT, True)

    c_reason = SimpleNamespace(
        id="S4-VAULT",
        error="artifact locked (scope=local_private): blocked",
        lock_reason="scope_conflict",
        read_state="locked",
        meta={},
        path=None,
        ref=None,
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep, "S4-VAULT", c_reason, cs.SCOPE_LOCAL_PRIVATE, {}, True, card_lp=True
    ) == (cns_mcp._SCOPE_CONFLICT, True)

    # Pre-ViewerContext.create guard when cand_sc=mount:vault conflicts with ep_scope=local_private
    c_pre = SimpleNamespace(
        id="S4-VAULT",
        error="artifact locked (scope=mount:vault): insufficient_viewer_clearance",
        read_state="locked",
        meta={},
        path=ep_dir / "_cns" / "work" / "S4-VAULT.md",
        ref=None,
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep, "S4-VAULT", c_pre, cs.SCOPE_LOCAL_PRIVATE, {}, True, card_lp=True
    ) == (cns_mcp._SCOPE_CONFLICT, True)


# ---------------------------------------------------------------------------
# Part 3: cns_recall._epic_frontmatter_and_mount_scope + stream/sidecar floors
# ---------------------------------------------------------------------------


def test_p1_r35_2_recall_preserves_stream_and_sidecar_crm_epics(tmp_path: Path) -> None:
    """EPIC_030_STI (tags:[crm]) in mount:vault stream/sidecar stays mount:vault in recall."""
    repo = tmp_path / "repo_recall_crm"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "streams:\n"
            "  - id: vault_stream\n"
            "    path: specs/EPIC_030_STI\n"
            "    visibility: mount:vault\n"
        ),
    )
    ep_dir = repo / "specs" / "EPIC_030_STI"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_030_STI\n"
            "title: Vault Stream CRM\n"
            "tags:\n"
            "  - crm\n"
            "---\n"
            "UNIQUE_VAULT_RECALL_NEEDLE_R35B\n"
        ),
    )
    _write(
        ep_dir / "_cns" / "work" / "S1-CRM.md",
        (
            "---\n"
            "id: S1-CRM\n"
            "title: Vault CRM Recall Card\n"
            "status: todo\n"
            "tags:\n"
            "  - crm\n"
            "---\n"
            "UNIQUE_VAULT_RECALL_NEEDLE_R35B\n"
        ),
    )

    # Conflicting explicit private: true epic in the same stream must still collapse to _SCOPE_CONFLICT
    ep_conf = repo / "specs" / "EPIC_031_CONF"
    _write(
        ep_conf / "_cns" / "EPIC.md",
        "---\nid: EPIC_031_CONF\ntitle: Conflict\nprivate: true\n---\nCONFLICT_NEEDLE_R35B\n",
    )

    assert (
        cns_recall._epic_frontmatter_and_mount_scope(
            repo,
            ep_dir,
            ep_meta_dir_name="_cns",
            stream_scope_floor="mount:vault",
        )
        == "mount:vault"
    )
    assert (
        cns_recall._epic_frontmatter_and_mount_scope(
            repo,
            ep_dir,
            ep_meta_dir_name="_cns",
            sidecar_scope_floor="mount:vault",
        )
        == "mount:vault"
    )
    assert (
        cns_recall._epic_frontmatter_and_mount_scope(
            repo,
            ep_conf,
            ep_meta_dir_name="_cns",
            stream_scope_floor="mount:vault",
        )
        == cns_recall._SCOPE_CONFLICT
    )

    v_vault = cs.ViewerContext(
        viewer_id="vault",
        visible=frozenset({"public", "mount:vault"}),
    )
    v_cli = cs.ViewerContext.local_cli()
    v_pub = cs.ViewerContext.public_only()

    ep_idx_vault = cns_recall.list_epics_index(repo, viewer=v_vault)
    vault_epic_ids = [e.get("epic_id") for e in (ep_idx_vault.get("epics") or [])]
    assert "EPIC_030_STI" in vault_epic_ids, ep_idx_vault

    q_vault = cns_recall.query_recall(repo, "UNIQUE_VAULT_RECALL_NEEDLE_R35B", viewer=v_vault)
    q_vault_items = q_vault if isinstance(q_vault, list) else (q_vault.get("anchors") or [])
    assert q_vault_items, q_vault

    ep_idx_cli = cns_recall.list_epics_index(repo, viewer=v_cli)
    assert "EPIC_030_STI" not in [e.get("epic_id") for e in (ep_idx_cli.get("epics") or [])]
    q_cli = cns_recall.query_recall(repo, "UNIQUE_VAULT_RECALL_NEEDLE_R35B", viewer=v_cli)
    q_cli_items = q_cli if isinstance(q_cli, list) else (q_cli.get("anchors") or [])
    assert q_cli_items == []

    ep_idx_pub = cns_recall.list_epics_index(repo, viewer=v_pub)
    assert "EPIC_030_STI" not in [e.get("epic_id") for e in (ep_idx_pub.get("epics") or [])]
    q_pub = cns_recall.query_recall(repo, "UNIQUE_VAULT_RECALL_NEEDLE_R35B", viewer=v_pub)
    q_pub_items = q_pub if isinstance(q_pub, list) else (q_pub.get("anchors") or [])
    assert q_pub_items == []
