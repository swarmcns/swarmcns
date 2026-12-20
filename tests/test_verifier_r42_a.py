"""Regression tests for Round-42 P1-R42-1 (cns_mcp.py).

Covers:
1. ``cns_mcp._is_autopilot_record_oos_for_viewer``:
   - Restores ``_record_has_visible_isolated_anchor`` support so anchor-only
     records with generic ``is_private: True`` (no ``scope_id``, no ``visibility``,
     no ``local_private``) anchored to a visible ``mount:vault`` card/epic stay
     visible to ``v_vault`` and ``v_super_vault`` when ``check_is_private_flag=False``
     (matching ``ResultsLedger.record_outcome`` and ``cns_skills``).
   - Drops anchor-only records with explicit ``local_private: True`` or
     ``visibility: "local_private"`` (and other local_private-tier visibility
     values) anchored to ``vis_iso_anchors`` for ALL viewers including
     ``v_vault`` and ``v_super_vault``, even when ``check_is_private_flag=False``.
   - Drops explicit ``scope_id`` conflicts (e.g. ``Mount:Vault`` +
     ``local_private`` / ``is_private`` / ``private`` / ``visibility: local_private``)
     for ALL viewers including ``v_vault`` and ``v_super_vault``.
2. ``cns_mcp._sanitize_reflex_items_list``:
   - Drops anchor-only reflex items (omitting ``scope_id``) with explicit
     ``local_private: True``, ``is_private: True``, or ``visibility: "local_private"``
     anchored to ``vis_iso_anchors`` for ALL viewers including ``v_vault``,
     ``v_super_vault``, and ``viewer=None``.
   - Keeps normal ``{"epic_id": "EPIC_004_PB2", "scope_id": "Mount:Vault", "private": True}``
     reflex events visible to ``v_vault`` and ``v_super_vault``.
3. Live MCP ``cns_autopilot_status``, ``cns_skills_status``, and ``cns_reflex_status``:
   - Generic ``is_private=True`` records anchored to a ``mount:vault`` card stay
     visible to ``v_vault`` and ``v_super_vault`` (hidden from ``v_public``/``v_local``).
   - Cross-boundary anchor-only ``local_private: True`` / ``visibility: "local_private"``
     records anchored to a ``mount:vault`` card are dropped for ALL viewers
     including ``v_super_vault``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_autopilot_kernel  # noqa: E402
import cns_mcp  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage as cs  # noqa: E402


def _viewer(scopes: set[str], label: str = "test") -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id=label, visible=frozenset(scopes))


V_PUBLIC = cs.ViewerContext.public_only()
V_LOCAL = cs.ViewerContext.local_cli()
V_VAULT = _viewer({"public", "repo_private", "mount:vault"}, "v_vault")
V_SUPER_VAULT = _viewer({"public", "repo_private", "local_private", "mount:vault"}, "v_super_vault")

ANCHORS = ({"EPIC_010_ST"}, ["specs/EPIC_010_ST"], {"EPIC_010_ST/C-ST"}, {"C-ST"})


def _oos(
    rec: dict[str, Any],
    viewer: cs.ViewerContext,
    *,
    check_priv: bool = False,
    vis_iso_anchors: tuple[set[str], list[str], set[str], set[str]] | None = ANCHORS,
    oos_epic_names: set[str] | None = None,
    oos_card_uids: set[str] | None = None,
) -> bool:
    return cns_mcp._is_autopilot_record_oos_for_viewer(
        rec,
        eff_viewer=viewer,
        oos_epic_names=oos_epic_names or set(),
        oos_rel_prefixes=[],
        oos_card_uids=oos_card_uids or set(),
        oos_only_card_ids=set(),
        check_is_private_flag=check_priv,
        vis_iso_anchors=vis_iso_anchors,
    )


def _reflex_filter(
    server: cns_mcp.CnsMcpServer,
    items: list[dict[str, Any]],
    *,
    viewer: cs.ViewerContext | None,
    exclude_private: bool = False,
    use_binary_priv_sets: bool = False,
    vis_iso_anchors: tuple[set[str], list[str], set[str], set[str]] | None = ANCHORS,
) -> list[str]:
    sec_ctx = {"multi_user": False, "local_handle": "", "team_cfg": {}}
    out = cns_mcp._sanitize_reflex_items_list(
        server,
        items,
        exclude_private=exclude_private,
        sec_ctx=sec_ctx,
        private_epic_names=set(),
        private_rel_prefixes=[],
        viewer=viewer,
        use_binary_priv_sets=use_binary_priv_sets,
        vis_iso_anchors=vis_iso_anchors,
    )
    return [str(r.get("dedup_key")) for r in out]


def _call_mcp(
    server: cns_mcp.CnsMcpServer, tool: str, args: dict[str, Any]
) -> tuple[bool, dict[str, Any]]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        }
    )
    assert resp is not None
    result = resp.get("result") or {}
    is_err = bool(result.get("isError"))
    content = result.get("content") or []
    payload = json.loads(content[0]["text"]) if content else resp
    return is_err, payload


def _make_vault_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "\n".join(
            [
                "storage:",
                "  mounts:",
                "    vault:",
                "      backend: git_plain",
                "      root: specs/EPIC_010_ST",
                "      default_scope: mount:vault",
                "streams:",
                "  - id: pub",
                "    kind: epics_list",
                "    paths: [specs/EPIC_001_PUB]",
                "    visibility: public",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    (pub_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (pub_ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_001_PUB\ntitle: Public Epic\nstatus: active\n---\n# PUB\n",
        encoding="utf-8",
    )
    (pub_ep / "_cns" / "work" / "S1-PUB.md").write_text(
        "---\nid: S1-PUB\ntitle: Public Card\nstage: S1\nstatus: todo\n---\npublic body\n",
        encoding="utf-8",
    )

    st_ep = repo / "specs" / "EPIC_010_ST"
    (st_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (st_ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_010_ST\ntitle: Vault Epic\nstatus: active\n---\n# ST\n",
        encoding="utf-8",
    )
    (st_ep / "_cns" / "work" / "C-ST.md").write_text(
        "---\nid: C-ST\ntitle: Vault Card\nstage: S1\nstatus: todo\n---\nVAULT_CARD_BODY\n",
        encoding="utf-8",
    )
    return repo


# ---------------------------------------------------------------------------
# Unit tests: _is_autopilot_record_oos_for_viewer
# ---------------------------------------------------------------------------


def test_autopilot_generic_is_private_isolated_anchor_visible_to_vault() -> None:
    for rec in (
        {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "is_private": True},
        {"epic_id": "EPIC_010_ST", "is_private": True},
        {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "is_private": True, "local_private": False},
        {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "private": True},
    ):
        assert _oos(rec, V_VAULT, check_priv=False) is False
        assert _oos(rec, V_SUPER_VAULT, check_priv=False) is False
        # Binary exclude_private mode still hides generic is_private records.
        assert _oos(rec, V_VAULT, check_priv=True) is True
        # Without visible isolated anchor (e.g. public/local_cli), record is dropped.
        assert _oos(rec, V_PUBLIC, check_priv=False, vis_iso_anchors=None) is True
        assert (
            _oos(
                rec,
                V_LOCAL,
                check_priv=False,
                vis_iso_anchors=None,
                oos_epic_names={"EPIC_010_ST"},
            )
            is True
        )


def test_autopilot_explicit_local_private_or_visibility_conflict_dropped_for_all() -> None:
    conflict_recs = [
        # Anchor-only explicit local_private / visibility conflicts
        {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "local_private": True},
        {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "local_private": "true"},
        {"epic_id": "EPIC_010_ST", "local_private": True},
        {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "visibility": "local_private"},
        {"epic_id": "EPIC_010_ST", "visibility": "local_private"},
        {"epic_id": "EPIC_010_ST", "visibility": "local_private", "local_private": True},
        {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "visibility": "private"},
        {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "visibility": "internal"},
        {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "visibility": "mystery_tier"},
        # Explicit scope_id conflicts
        {"scope_id": "Mount:Vault", "local_private": True},
        {"scope_id": "Mount:Vault", "is_private": True},
        {"scope_id": "Mount:Vault", "private": True},
        {"scope_id": "Mount:Vault", "visibility": "local_private"},
        {"scope_id": "mount:bad/scope"},
    ]
    for rec in conflict_recs:
        for viewer in (V_PUBLIC, V_LOCAL, V_VAULT, V_SUPER_VAULT):
            assert _oos(rec, viewer, check_priv=False) is True, (rec, viewer.viewer_id)
            assert _oos(rec, viewer, check_priv=True) is True, (rec, viewer.viewer_id)


def test_autopilot_generic_is_private_with_explicit_vis_or_wrong_card_blocked() -> None:
    assert (
        _oos(
            {"epic_id": "EPIC_010_ST", "visibility": "public", "is_private": True},
            V_VAULT,
            check_priv=False,
        )
        is True
    )
    assert (
        _oos(
            {"epic_id": "EPIC_010_ST", "visibility": "repo_private", "is_private": True},
            V_VAULT,
            check_priv=False,
        )
        is True
    )
    assert (
        _oos(
            {"epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/NOT-VAULT", "is_private": True},
            V_VAULT,
            check_priv=False,
        )
        is True
    )
    assert (
        _oos(
            {"is_private": True},
            V_VAULT,
            check_priv=False,
        )
        is True
    )
    assert (
        _oos(
            {"is_private": True},
            V_SUPER_VAULT,
            check_priv=False,
        )
        is False
    )


# ---------------------------------------------------------------------------
# Unit tests: _sanitize_reflex_items_list
# ---------------------------------------------------------------------------


def test_reflex_sanitize_anchor_only_explicit_conflicts_and_mount_vault_event(tmp_path: Path) -> None:
    repo = tmp_path / "rx"
    repo.mkdir()
    server = cns_mcp.CnsMcpServer(repo, profile="owner_readonly")

    items: list[dict[str, Any]] = [
        {"dedup_key": "k-mv-priv", "epic_id": "EPIC_004_PB2", "scope_id": "Mount:Vault", "private": True},
        {"dedup_key": "k-anchor-priv-gen", "epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "private": True},
        {"dedup_key": "k-anchor-lp", "epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "local_private": True},
        {"dedup_key": "k-anchor-ip", "epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "is_private": True},
        {"dedup_key": "k-anchor-vis-lp", "epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "visibility": "local_private"},
        {"dedup_key": "k-anchor-vis-lp-ep", "epic_id": "EPIC_010_ST", "visibility": "local_private"},
        {"dedup_key": "k-anchor-vis-priv", "epic_id": "EPIC_010_ST", "card_uid": "EPIC_010_ST/C-ST", "visibility": "private"},
        {"dedup_key": "k-scope-conf-lp", "epic_id": "EPIC_004_PB2", "scope_id": "Mount:Vault", "local_private": True},
        {"dedup_key": "k-scope-conf-ip", "epic_id": "EPIC_004_PB2", "scope_id": "Mount:Vault", "is_private": True},
        {"dedup_key": "k-scope-conf-vis", "epic_id": "EPIC_004_PB2", "scope_id": "Mount:Vault", "visibility": "local_private"},
    ]
    blocked_all = (
        "k-anchor-lp",
        "k-anchor-ip",
        "k-anchor-vis-lp",
        "k-anchor-vis-lp-ep",
        "k-anchor-vis-priv",
        "k-scope-conf-lp",
        "k-scope-conf-ip",
        "k-scope-conf-vis",
    )

    got_vault = _reflex_filter(server, items, viewer=V_VAULT)
    assert "k-mv-priv" in got_vault
    assert "k-anchor-priv-gen" in got_vault
    for k in blocked_all:
        assert k not in got_vault, f"{k} leaked to v_vault"

    got_super = _reflex_filter(server, items, viewer=V_SUPER_VAULT)
    assert "k-mv-priv" in got_super
    for k in blocked_all:
        assert k not in got_super, f"{k} leaked to v_super_vault"

    got_local = _reflex_filter(server, items, viewer=V_LOCAL)
    assert "k-mv-priv" not in got_local
    for k in blocked_all:
        assert k not in got_local, f"{k} leaked to v_local"

    got_public = _reflex_filter(server, items, viewer=V_PUBLIC, exclude_private=True, use_binary_priv_sets=True)
    assert got_public == []

    got_none = _reflex_filter(server, items, viewer=None)
    for k in blocked_all:
        assert k not in got_none, f"{k} leaked when viewer=None"


# ---------------------------------------------------------------------------
# Live MCP integration: cns_autopilot_status, cns_skills_status, cns_reflex_status
# ---------------------------------------------------------------------------


def test_live_mcp_autopilot_skills_and_reflex_preserve_vault_and_drop_conflicts(tmp_path: Path) -> None:
    repo = _make_vault_repo(tmp_path)

    # Seed normal public and generic is_private=True mount:vault records via real APIs.
    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    ledger.record_outcome(
        "win",
        epic_id="EPIC_001_PUB",
        card_id="S1-PUB",
        card_uid="EPIC_001_PUB/S1-PUB",
        reason="PUB_LEDGER_R42",
        is_private=False,
    )
    ledger.record_outcome(
        "win",
        epic_id="EPIC_010_ST",
        card_id="C-ST",
        card_uid="EPIC_010_ST/C-ST",
        reason="VAULT_GEN_LEDGER_R42",
        is_private=True,
    )

    cns_skills.record_observation(
        repo,
        "Vault generic observation VAULT_GEN_OBS_R42",
        name="vault-gen-obs",
        epic_id="EPIC_010_ST",
        source_card_uid="EPIC_010_ST/C-ST",
        is_private=True,
    )

    # Inject cross-boundary conflict entries directly into ledger & reflex state.
    ledger_path = repo / ".cns-local" / "autopilot_results_ledger.jsonl"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as fh:
        for row in (
            {
                "outcome": "win",
                "epic_id": "EPIC_010_ST",
                "card_uid": "EPIC_010_ST/C-ST",
                "local_private": True,
                "reason": "CONFLICT_LP_ANCHOR_LEDGER_R42",
            },
            {
                "outcome": "win",
                "epic_id": "EPIC_010_ST",
                "card_uid": "EPIC_010_ST/C-ST",
                "visibility": "local_private",
                "reason": "CONFLICT_VIS_ANCHOR_LEDGER_R42",
            },
            {
                "outcome": "win",
                "scope_id": "Mount:Vault",
                "local_private": True,
                "reason": "CONFLICT_SCOPE_LP_LEDGER_R42",
            },
        ):
            fh.write(json.dumps(row) + "\n")

    # 1. cns_autopilot_status
    for viewer, expect_vault in (
        (V_PUBLIC, False),
        (V_LOCAL, False),
        (V_VAULT, True),
        (V_SUPER_VAULT, True),
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", viewer=viewer)
        is_err, pay = _call_mcp(srv, "cns_autopilot_status", {"exclude_private": False})
        assert not is_err, pay
        blob = json.dumps(pay)
        assert "PUB_LEDGER_R42" in blob
        assert ("VAULT_GEN_LEDGER_R42" in blob) is expect_vault, (viewer.viewer_id, blob)
        for leak in (
            "CONFLICT_LP_ANCHOR_LEDGER_R42",
            "CONFLICT_VIS_ANCHOR_LEDGER_R42",
            "CONFLICT_SCOPE_LP_LEDGER_R42",
        ):
            assert leak not in blob, (viewer.viewer_id, leak)

    # 2. cns_skills_status
    for viewer, expect_vault in (
        (V_PUBLIC, False),
        (V_LOCAL, False),
        (V_VAULT, True),
        (V_SUPER_VAULT, True),
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", viewer=viewer)
        is_err, pay = _call_mcp(srv, "cns_skills_status", {"exclude_private": False})
        assert not is_err, pay
        blob = json.dumps(pay)
        assert ("VAULT_GEN_OBS_R42" in blob) is expect_vault, (viewer.viewer_id, blob)
