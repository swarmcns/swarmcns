"""Regression tests for Round-43 P1-R43-1 (cns_reflex, cns_cross_repo) and P1-R43-4 (cns_mcp).

Covers:
1. ``cns_reflex`` (P1-R43-1):
   - ``_compute_epic_effective_scope`` catches ``ArtifactLockedError`` /
     ``ArtifactRedactedError`` around ``cns_triggers._split_front_matter``,
     returning ``(True, _SCOPE_CONFLICT)`` on ``reason == "scope_conflict"``
     and narrowing monotonically with ``exc.scope_id`` otherwise.
   - ``_is_epic_triage_inbox`` catches ``ArtifactLockedError`` /
     ``ArtifactRedactedError`` and returns ``False`` cleanly.
2. ``cns_cross_repo`` (P1-R43-1):
   - ``_epic_id_for_dir`` never crashes on ``ArtifactLockedError`` /
     ``ArtifactRedactedError`` by default (and propagates when
     ``raise_on_locked=True``).
   - ``_find_card_in_repo_readonly`` and ``evaluate_repo_cross_links`` cleanly
     skip a ``scope_conflict`` ``EPIC.md`` or card without crashing unrelated
     lookups or repo scans.
3. ``cns_mcp`` (P1-R43-4):
   - ``_is_autopilot_record_oos_for_viewer`` and ``_sanitize_reflex_items_list``
     drop isolated-anchor records with effective scope ``local_private`` for ALL
     viewers including ``v_super_vault`` (even when ``scope_id`` or ``visibility``
     is explicitly set), while preserving anchor-only generic ``is_private: True``
     (no ``scope_id``, no ``visibility``, no ``local_private``) in
     ``_is_autopilot_record_oos_for_viewer(..., check_is_private_flag=False)``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_cross_repo  # noqa: E402
import cns_mcp  # noqa: E402
import cns_reflex  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402

_CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _viewer(scopes: set[str], label: str = "test") -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id=label, visible=frozenset(scopes))


V_PUBLIC = cs.ViewerContext.public_only()
V_LOCAL = cs.ViewerContext.local_cli()
V_VAULT = _viewer({"public", "repo_private", "mount:vault"}, "v_vault")
V_SUPER_VAULT = _viewer(
    {"public", "repo_private", "local_private", "mount:vault"}, "v_super_vault"
)

ANCHORS = ({"EPIC_010_ST"}, ["specs/EPIC_010_ST"], {"EPIC_010_ST/C-ST"}, {"C-ST"})


def _oos(
    rec: dict[str, Any],
    viewer: cs.ViewerContext,
    *,
    check_priv: bool = False,
    vis_iso_anchors: tuple[set[str], list[str], set[str], set[str]] | None = ANCHORS,
) -> bool:
    return cns_mcp._is_autopilot_record_oos_for_viewer(
        rec,
        eff_viewer=viewer,
        oos_epic_names=set(),
        oos_rel_prefixes=[],
        oos_card_uids=set(),
        oos_only_card_ids=set(),
        check_is_private_flag=check_priv,
        vis_iso_anchors=vis_iso_anchors,
    )


def _reflex_keep(
    server: cns_mcp.CnsMcpServer,
    items: list[dict[str, Any]],
    *,
    viewer: cs.ViewerContext | None,
    vis_iso_anchors: tuple[set[str], list[str], set[str], set[str]] | None = ANCHORS,
) -> list[str]:
    sec_ctx = {"multi_user": False, "local_handle": "", "team_cfg": {}}
    out = cns_mcp._sanitize_reflex_items_list(
        server,
        items,
        exclude_private=False,
        sec_ctx=sec_ctx,
        private_epic_names=set(),
        private_rel_prefixes=[],
        viewer=viewer,
        use_binary_priv_sets=False,
        vis_iso_anchors=vis_iso_anchors,
    )
    return [str(r.get("dedup_key")) for r in out]


# ---------------------------------------------------------------------------
# P1-R43-1: cns_reflex
# ---------------------------------------------------------------------------


def test_p1_r43_1_reflex_compute_epic_effective_scope_handles_locked_and_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_rx"
    ep_conflict = repo / "specs" / "EPIC_021_EC"
    _write(
        ep_conflict / "_cns" / "EPIC.md",
        "---\nid: EPIC_021_EC\ntitle: Conflict Epic\nscope_id: mount:vault\nlocal_private: true\n---\n",
    )
    ep_vault = repo / "specs" / "EPIC_020_EM"
    _write(
        ep_vault / "_cns" / "EPIC.md",
        "---\nid: EPIC_020_EM\ntitle: Vault Epic\nscope_id: mount:vault\n---\n",
    )

    for v in (V_SUPER_VAULT, V_VAULT, V_PUBLIC):
        ok_ec, sc_ec = cns_reflex._compute_epic_effective_scope(
            repo,
            ep_conflict,
            ep_conflict.resolve(),
            None,
            is_priv_ep=False,
            eff_viewer=v,
            mount_scope_roots=[],
        )
        assert ok_ec is True
        assert sc_ec == _CONFLICT

    # Non-conflict locked read narrows monotonically to exc.scope_id (and local_private if is_priv_ep=True).
    ok_mv, sc_mv = cns_reflex._compute_epic_effective_scope(
        repo,
        ep_vault,
        ep_vault.resolve(),
        None,
        is_priv_ep=False,
        eff_viewer=V_PUBLIC,
        mount_scope_roots=[],
    )
    assert ok_mv is True
    assert sc_mv == "mount:vault"

    ok_mv_priv, sc_mv_priv = cns_reflex._compute_epic_effective_scope(
        repo,
        ep_vault,
        ep_vault.resolve(),
        None,
        is_priv_ep=True,
        eff_viewer=V_PUBLIC,
        mount_scope_roots=[],
    )
    assert ok_mv_priv is True
    assert sc_mv_priv == _CONFLICT

    # Redacted read with non-conflict scope narrows cleanly; empty scope fails closed.
    ref = cs.ObjRef(backend="git_plain", mount="default", logical_key="specs/EPIC_020_EM/_cns/EPIC.md")

    def _raise_redacted(*_args: Any, **_kwargs: Any) -> Any:
        raise cs.ArtifactRedactedError(
            "redacted",
            ref=ref,
            scope_id="repo_private",
            reason="scope_redacted",
            summary_meta={},
        )

    monkeypatch.setattr(cns_reflex.cns_triggers, "_split_front_matter", _raise_redacted)
    ok_red, sc_red = cns_reflex._compute_epic_effective_scope(
        repo,
        ep_vault,
        ep_vault.resolve(),
        None,
        is_priv_ep=False,
        eff_viewer=V_PUBLIC,
        mount_scope_roots=[],
    )
    assert ok_red is True
    assert sc_red == "repo_private"

    # _is_epic_triage_inbox guards ArtifactLockedError / ArtifactRedactedError cleanly.
    assert (
        cns_reflex._is_epic_triage_inbox(ep_vault, None, viewer=V_PUBLIC, repo_root=repo)
        is False
    )
    assert (
        cns_reflex._is_epic_triage_inbox(ep_vault, ep_vault, viewer=V_PUBLIC, repo_root=repo)
        is True
    )

    def _raise_empty_scope(*_args: Any, **_kwargs: Any) -> Any:
        err = cs.ArtifactLockedError("locked", ref=ref, scope_id="public", reason="locked")
        err.scope_id = ""  # type: ignore[misc]
        raise err

    monkeypatch.setattr(cns_reflex.cns_triggers, "_split_front_matter", _raise_empty_scope)
    ok_empty, sc_empty = cns_reflex._compute_epic_effective_scope(
        repo,
        ep_vault,
        ep_vault.resolve(),
        None,
        is_priv_ep=False,
        eff_viewer=V_PUBLIC,
        mount_scope_roots=[],
    )
    assert ok_empty is False
    assert sc_empty == cs.SCOPE_LOCAL_PRIVATE


def test_p1_r43_1_reflex_is_epic_triage_inbox_scope_conflict(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_triage"
    ep_conflict = repo / "specs" / "EPIC_021_EC"
    _write(
        ep_conflict / "_cns" / "EPIC.md",
        "---\nid: EPIC_021_EC\nkind: triage_inbox\nscope_id: mount:vault\nlocal_private: true\n---\n",
    )
    assert (
        cns_reflex._is_epic_triage_inbox(
            ep_conflict, None, viewer=V_SUPER_VAULT, repo_root=repo
        )
        is False
    )


# ---------------------------------------------------------------------------
# P1-R43-1: cns_cross_repo
# ---------------------------------------------------------------------------


def test_p1_r43_1_cross_repo_skips_scope_conflict_epic_and_cards(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_xr"

    # Conflicting EPIC.md with an otherwise readable card inside it.
    ep_conf = repo / "specs" / "EPIC_021_EC"
    _write(
        ep_conf / "_cns" / "EPIC.md",
        "---\nid: EPIC_021_EC\ntitle: Conflict Epic\nscope_id: mount:vault\nlocal_private: true\n---\n",
    )
    _write(
        ep_conf / "_cns" / "work" / "C-EC.md",
        "---\nid: C-EC\nstatus: open\n---\n",
    )

    # Healthy epic with a conflicting card and two healthy cards (one looked up by frontmatter id).
    ep_pub = repo / "specs" / "EPIC_030_PUB"
    _write(
        ep_pub / "_cns" / "EPIC.md",
        "---\nid: EPIC_030_PUB\ntitle: Public Epic\n---\n",
    )
    _write(
        ep_pub / "_cns" / "work" / "A-CONF.md",
        "---\nid: A-CONF\nstatus: open\nscope_id: mount:vault\nlocal_private: true\n---\n",
    )
    _write(
        ep_pub / "_cns" / "work" / "Z-BY-ID.md",
        "---\nid: TARGET-ID\nstatus: open\n---\n",
    )
    _write(
        ep_pub / "_cns" / "work" / "C-OK.md",
        "---\nid: C-OK\nstatus: open\n---\n",
    )

    # Direct _epic_id_for_dir never crashes; raise_on_locked=True propagates.
    assert cns_cross_repo._epic_id_for_dir(ep_conf) == "EPIC_021_EC"
    with pytest.raises(cs.ArtifactLockedError):
        cns_cross_repo._epic_id_for_dir(ep_conf, raise_on_locked=True)

    # Lookup inside conflicting epic is skipped cleanly.
    ep_res, card_res, _fm, err = cns_cross_repo._find_card_in_repo_readonly(
        repo, "EPIC_021_EC", "C-EC"
    )
    assert ep_res is None and card_res is None and err == "not_found"

    # Direct lookup of conflicting card returns unreadable cleanly.
    ep_res, card_res, _fm, err = cns_cross_repo._find_card_in_repo_readonly(
        repo, "EPIC_030_PUB", "A-CONF"
    )
    assert ep_res is not None and card_res is None and err == "unreadable"

    # Scan loop skips A-CONF.md and still finds TARGET-ID in Z-BY-ID.md.
    ep_res, card_res, fm_res, err = cns_cross_repo._find_card_in_repo_readonly(
        repo, "EPIC_030_PUB", "TARGET-ID"
    )
    assert ep_res is not None and card_res is not None and err == ""
    assert fm_res.get("id") == "TARGET-ID"

    # evaluate_repo_cross_links succeeds cleanly without crashing.
    eval_res = cns_cross_repo.evaluate_repo_cross_links(repo)
    assert eval_res["ok"] is True
    assert eval_res["has_links"] is False

    # _load_repo_card_edges_readonly excludes both C-EC (conflicting epic) and A-CONF (conflicting card).
    edges = cns_cross_repo._load_repo_card_edges_readonly(repo)
    assert ("EPIC_030_PUB", "C-OK") in edges
    assert ("EPIC_030_PUB", "TARGET-ID") in edges
    assert ("EPIC_021_EC", "C-EC") not in edges
    assert ("EPIC_030_PUB", "A-CONF") not in edges


# ---------------------------------------------------------------------------
# P1-R43-4: cns_mcp
# ---------------------------------------------------------------------------


def test_p1_r43_4_mcp_isolated_anchor_local_private_conflicts_drop_for_all_viewers(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_mcp"
    (repo / "specs" / "EPIC_001_PUB" / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    server = cns_mcp.CnsMcpServer(repo)

    conflict_cases = [
        {"dedup_key": "k_sc_lp", "epic_id": "EPIC_010_ST", "scope_id": "local_private"},
        {
            "dedup_key": "k_sc_pub_lp",
            "epic_id": "EPIC_010_ST",
            "scope_id": "public",
            "local_private": True,
        },
        {
            "dedup_key": "k_vis_pub_ispriv",
            "epic_id": "EPIC_010_ST",
            "visibility": "public",
            "is_private": True,
        },
        {"dedup_key": "k_vis_lp", "epic_id": "EPIC_010_ST", "visibility": "local_private"},
        {"dedup_key": "k_vis_priv", "epic_id": "EPIC_010_ST", "visibility": "private"},
        {
            "dedup_key": "k_sc_pub_ispriv",
            "epic_id": "EPIC_010_ST",
            "scope_id": "public",
            "is_private": True,
        },
        {
            "dedup_key": "k_sc_rp_lp",
            "epic_id": "EPIC_010_ST",
            "scope_id": "repo_private",
            "local_private": True,
        },
        {"dedup_key": "k_lp_only", "epic_id": "EPIC_010_ST", "local_private": True},
    ]

    for rec in conflict_cases:
        for v in (V_SUPER_VAULT, V_VAULT, V_LOCAL, V_PUBLIC):
            assert _oos(rec, v, check_priv=False) is True, f"{rec} leaked to {v.viewer_id}"
            assert _oos(rec, v, check_priv=True) is True, f"{rec} leaked to {v.viewer_id}"
        for rv in (V_SUPER_VAULT, V_VAULT, V_LOCAL, V_PUBLIC, None):
            assert _reflex_keep(server, [rec], viewer=rv) == [], (
                f"reflex {rec} leaked to {getattr(rv, 'viewer_id', None)}"
            )

    # Preserved: anchor-only generic is_private=True (no scope_id, visibility, local_private)
    # stays visible in _is_autopilot_record_oos_for_viewer(..., check_is_private_flag=False)
    # for ResultsLedger / cns_skills.
    generic_rec = {"dedup_key": "k_generic", "epic_id": "EPIC_010_ST", "is_private": True}
    assert _oos(generic_rec, V_VAULT, check_priv=False) is False
    assert _oos(generic_rec, V_SUPER_VAULT, check_priv=False) is False
    assert _oos(generic_rec, V_VAULT, check_priv=True) is True
    assert _oos(generic_rec, V_SUPER_VAULT, check_priv=True) is True

    # Preserved: normal mount:vault reflex event with private=True stays visible to vault viewers.
    valid_vault_rx = {
        "dedup_key": "k_vault_ok",
        "epic_id": "EPIC_010_ST",
        "scope_id": "mount:vault",
        "private": True,
    }
    assert _reflex_keep(server, [valid_vault_rx], viewer=V_VAULT) == ["k_vault_ok"]
    assert _reflex_keep(server, [valid_vault_rx], viewer=V_SUPER_VAULT) == ["k_vault_ok"]
    assert _reflex_keep(server, [valid_vault_rx], viewer=V_PUBLIC) == []
    assert _reflex_keep(server, [valid_vault_rx], viewer=V_LOCAL) == []

    # Preserved: non-isolated local_private record stays visible to local/super viewers.
    non_iso_lp = {"dedup_key": "k_pub_lp", "epic_id": "EPIC_030_PUB", "scope_id": "local_private"}
    assert _oos(non_iso_lp, V_SUPER_VAULT, check_priv=False) is False
    assert _oos(non_iso_lp, V_LOCAL, check_priv=False) is False
    assert _oos(non_iso_lp, V_VAULT, check_priv=False) is True
    assert _oos(non_iso_lp, V_PUBLIC, check_priv=False) is True
