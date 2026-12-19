"""Regression tests for Verifier Round-18 finding P1-R18-3.

Covers:
1. ``cns_mcp`` scope-anchor helpers (``_collect_private_card_scope``,
   ``_collect_out_of_scope_for_viewer``, ``_collect_visible_isolated_anchors``)
   handling locked/redacted isolated-frontmatter cards (``EPIC_001_PUB/S9-VB``
   with ``scope_id: mount:vault_b`` and no sidecar) across ``cns_skills_status``
   and ``cns_autopilot_status``.
2. ``cns_reflex`` (``_collect_repo_events``, ``_collect_repo_cards_index``,
   ``evaluate_reflexes``, ``reflex_tick``) deriving ``ep_eff_sc`` from
   ``EPIC.md`` frontmatter, mount ``default_scope``, privacy flags, and
   sidecar overrides — plus fail-closed symlink handling on ``EPIC.md``.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_autopilot_kernel  # noqa: E402
import cns_config  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_reflex  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
from test_verifier_r12_v260_b import _call_tool, _make_r12_b_repo  # noqa: E402
from test_verifier_r9_v260_a import _write_card  # noqa: E402


def _write_reflex_config(repo: Path, rules: list[dict[str, Any]]) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    cfg["reflex"] = {"enabled": True, "rules": rules}
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def _viewer(scopes: list[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id="test", visible=frozenset(scopes))


def _add_vault_b_mount(repo: Path) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    storage = cfg.setdefault("storage", {})
    mounts = storage.setdefault("mounts", {})
    mounts["vault_b"] = {
        "backend": "git_plain",
        "root": "specs/EPIC_007_MNB",
        "default_scope": "mount:vault_b",
    }
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def test_p1_r18_3_mcp_locked_isolated_frontmatter_card_anchors(tmp_path: Path) -> None:
    """Locked isolated-frontmatter card (no sidecar) must never be misclassified as public."""
    repo = _make_r12_b_repo(tmp_path)
    _add_vault_b_mount(repo)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_card(
        pub_ep,
        "S9-VB",
        "IsolatedVaultBFrontmatterCard",
        status="todo",
        body="VAULT_B_FM_ONLY_SECRET",
        extra_meta={"scope_id": "mount:vault_b"},
    )

    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    ledger.record_outcome(
        "win",
        epic_id="EPIC_001_PUB",
        card_uid="EPIC_001_PUB/S9-VB",
        card_id="S9-VB",
        reason="VB_FM_LEDGER_SENTINEL",
        is_private=True,
    )
    obs = cns_skills.record_observation(
        repo,
        "VB_FM_SKILL_SENTINEL",
        name="vb-fm-skill",
        epic_id="EPIC_001_PUB",
        source_card_uid="EPIC_001_PUB/S9-VB",
        is_private=True,
    )
    cns_skills.admit_skill(
        repo,
        obs["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )

    # Direct helper checks.
    priv_names, priv_rels, priv_dirs = cns_mcp._collect_private_epic_scope(repo)
    priv_uids, priv_only_cids = cns_mcp._collect_private_card_scope(
        repo, priv_names, priv_rels, priv_dirs
    )
    assert "EPIC_001_PUB/S9-VB" in priv_uids
    assert "S9-VB" in priv_only_cids

    for denied_scopes in (
        ["public"],
        ["public", "mount:vault"],
        ["public", "repo_private", "local_private"],
    ):
        denied_v = _viewer(denied_scopes)
        _, _, oos_uids, oos_only = cns_mcp._collect_out_of_scope_for_viewer(repo, denied_v)
        assert "EPIC_001_PUB/S9-VB" in oos_uids, denied_scopes
        assert "S9-VB" in oos_only, denied_scopes
        _, _, iso_uids, _ = cns_mcp._collect_visible_isolated_anchors(repo, denied_v)
        assert "EPIC_001_PUB/S9-VB" not in iso_uids, denied_scopes

        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=denied_scopes)
        for tool in ("cns_skills_status", "cns_autopilot_status"):
            is_err, pay = _call_tool(srv, tool, {"exclude_private": False})
            assert not is_err, pay
            blob = json.dumps(pay)
            assert "VB_FM_SKILL_SENTINEL" not in blob, (denied_scopes, tool)
            assert "VB_FM_LEDGER_SENTINEL" not in blob, (denied_scopes, tool)

    # Authorized vault_b viewer must see the card in iso_card_uids and its anchored records.
    vb_scopes = ["public", "mount:vault_b"]
    vb_v = _viewer(vb_scopes)
    _, _, oos_uids_vb, _ = cns_mcp._collect_out_of_scope_for_viewer(repo, vb_v)
    assert "EPIC_001_PUB/S9-VB" not in oos_uids_vb
    _, _, iso_uids_vb, iso_only_vb = cns_mcp._collect_visible_isolated_anchors(repo, vb_v)
    assert "EPIC_001_PUB/S9-VB" in iso_uids_vb
    assert "S9-VB" in iso_only_vb

    srv_vb = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=vb_scopes)
    is_err_sk, pay_sk = _call_tool(srv_vb, "cns_skills_status", {"exclude_private": False})
    assert not is_err_sk, pay_sk
    assert "VB_FM_SKILL_SENTINEL" in json.dumps(pay_sk)
    is_err_ap, pay_ap = _call_tool(srv_vb, "cns_autopilot_status", {"exclude_private": False})
    assert not is_err_ap, pay_ap
    assert "VB_FM_LEDGER_SENTINEL" in json.dumps(pay_ap)


def test_p1_r18_3_mcp_locked_card_cross_mount_sidecar_meets_local_private(tmp_path: Path) -> None:
    """Locked frontmatter mount:vault_b card narrowed via sidecar to mount:vault meets at local_private."""
    repo = _make_r12_b_repo(tmp_path)
    _add_vault_b_mount(repo)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_card(
        pub_ep,
        "S9-VB",
        "IsolatedVaultBCrossMeet",
        status="todo",
        body="VB_CROSS_MEET_SECRET",
        extra_meta={"scope_id": "mount:vault_b"},
    )
    rel = "specs/EPIC_001_PUB/_cns/work/S9-VB.md"
    store = cns_storage_git.GitPlainStore(repo)
    store.write_cas(
        cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=rel),
        (repo / rel).read_bytes(),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )

    both_v = _viewer(["public", "mount:vault", "mount:vault_b"])
    _, _, oos_uids, _ = cns_mcp._collect_out_of_scope_for_viewer(repo, both_v)
    _, _, iso_uids, _ = cns_mcp._collect_visible_isolated_anchors(repo, both_v)
    assert "EPIC_001_PUB/S9-VB" in oos_uids
    assert "EPIC_001_PUB/S9-VB" not in iso_uids


def test_p1_r18_3_reflex_inherits_epic_frontmatter_and_mount_scope(tmp_path: Path) -> None:
    """EPIC_006_MNT/S2-NOCLOSE (no card scope_id, no epic sidecar) inherits mount:vault and private=True."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_card(
        mnt_ep,
        "S2-NOCLOSE",
        "NoCardScopeMountCard",
        status="todo",
        body="MNT_NOCLOSE_BODY",
    )
    _write_reflex_config(
        repo,
        [
            {
                "id": "r-ready",
                "event": "card_ready_unclaimed",
                "classification": "wake",
                "action": "wake_agent",
                "enabled": True,
            }
        ],
    )

    mnt_viewer = _viewer(["public", "mount:vault"])
    policy = cns_privacy.load_privacy_policy(repo)
    configured_streams = list((cns_config.load_repo_config(repo_root=repo) or {}).get("streams") or [])

    # exclude_private=True must filter S2-NOCLOSE and EPIC_006_MNT even for mount:vault viewer.
    ev_excl = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=True, viewer=mnt_viewer)
    tick_excl = cns_reflex.reflex_tick(repo, dry_run=True, exclude_private=True, viewer=mnt_viewer)
    for res in (ev_excl, tick_excl):
        blob = json.dumps(res)
        assert "S2-NOCLOSE" not in blob
        assert "EPIC_006_MNT" not in blob

    _, cards_excl, _ = cns_reflex._collect_repo_cards_index(
        repo,
        epic_dir=None,
        exclude_private=True,
        policy=policy,
        configured_streams=configured_streams,
        viewer=mnt_viewer,
    )
    assert "EPIC_006_MNT/S2-NOCLOSE" not in cards_excl
    assert "S2-NOCLOSE" not in cards_excl

    # Non-excluded run must index S2-NOCLOSE with private=True and scope_id="mount:vault",
    # and persist dedup_history rows with private=True and scope_id="mount:vault".
    _, cards_incl, _ = cns_reflex._collect_repo_cards_index(
        repo,
        epic_dir=None,
        exclude_private=False,
        policy=policy,
        configured_streams=configured_streams,
        viewer=mnt_viewer,
    )
    s2_card = cards_incl["EPIC_006_MNT/S2-NOCLOSE"]
    assert s2_card["private"] is True
    assert s2_card["scope_id"] == "mount:vault"

    events_incl, _ = cns_reflex._collect_repo_events(
        repo,
        epic_dir=None,
        exclude_private=False,
        budget_band="green",
        stale_claim_seconds=1800,
        now_ts=time.time(),
        policy=policy,
        configured_streams=configured_streams,
        viewer=mnt_viewer,
    )
    s2_events = [e for e in events_incl if e.get("card_id") == "S2-NOCLOSE"]
    assert s2_events, events_incl
    for ev in s2_events:
        assert ev["private"] is True
        assert ev["scope_id"] == "mount:vault"

    ev_run = cns_reflex.evaluate_reflexes(repo, dry_run=False, exclude_private=False, viewer=mnt_viewer)
    assert ev_run.get("ok", True) is not False
    state_path = repo / ".cns-local" / "reflex_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    s2_hist = [h for h in state.get("dedup_history", []) if h.get("card_id") == "S2-NOCLOSE"]
    assert s2_hist, state.get("dedup_history")
    for row in s2_hist:
        assert row["private"] is True
        assert row["scope_id"] == "mount:vault"

    # Also verify reflex_tick non-excluded persists private=True & scope_id="mount:vault".
    state_path.unlink()
    cns_reflex.reflex_tick(repo, dry_run=False, exclude_private=False, viewer=mnt_viewer)
    state_tick = json.loads(state_path.read_text(encoding="utf-8"))
    s2_hist_tick = [h for h in state_tick.get("dedup_history", []) if h.get("card_id") == "S2-NOCLOSE"]
    assert s2_hist_tick, state_tick.get("dedup_history")
    for row in s2_hist_tick:
        assert row["private"] is True
        assert row["scope_id"] == "mount:vault"


def test_p1_r18_3_reflex_symlink_epic_md_fails_closed(tmp_path: Path) -> None:
    """Symlinked EPIC.md must fail closed even for a viewer holding local_private and mount:vault."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_card(mnt_ep, "S2-SYM", "SymlinkEpicCard", status="todo", body="SYM_SECRET")
    ep_md = mnt_ep / "_cns" / "EPIC.md"
    outside_md = tmp_path / "outside_epic.md"
    outside_md.write_text(ep_md.read_text(encoding="utf-8"), encoding="utf-8")
    os.unlink(ep_md)
    os.symlink(outside_md, ep_md)

    all_v = _viewer(["public", "repo_private", "local_private", "mount:vault"])
    policy = cns_privacy.load_privacy_policy(repo)
    configured_streams = list((cns_config.load_repo_config(repo_root=repo) or {}).get("streams") or [])
    oos_eps: set[str] = set()
    events, priv_eps = cns_reflex._collect_repo_events(
        repo,
        epic_dir=None,
        exclude_private=False,
        budget_band="green",
        stale_claim_seconds=1800,
        now_ts=time.time(),
        policy=policy,
        configured_streams=configured_streams,
        out_of_scope_epic_ids=oos_eps,
        viewer=all_v,
    )
    assert not [e for e in events if e.get("card_id") == "S2-SYM"]
    assert "EPIC_006_MNT" in priv_eps
    assert "EPIC_006_MNT" in oos_eps

    oos_cards_eps: set[str] = set()
    _, cards_by_id, priv_card_eps = cns_reflex._collect_repo_cards_index(
        repo,
        epic_dir=None,
        exclude_private=False,
        policy=policy,
        configured_streams=configured_streams,
        out_of_scope_epic_ids=oos_cards_eps,
        viewer=all_v,
    )
    assert "EPIC_006_MNT/S2-SYM" not in cards_by_id
    assert "EPIC_006_MNT" in priv_card_eps
    assert "EPIC_006_MNT" in oos_cards_eps
