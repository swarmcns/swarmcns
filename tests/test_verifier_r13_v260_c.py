"""Regression tests for Verifier Round-13 findings (batch C: MCP sidecars, autopilot/skills status, history scrubbing)."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_autopilot_kernel  # noqa: E402
import cns_mcp  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
from test_verifier_r12_v260_b import _call_tool, _make_r12_b_repo  # noqa: E402


def _seed_ledger_and_skills(repo: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Record public, local_private sidecar, and mount:vault outcomes, observations, and admitted skills."""
    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    ledger.record_outcome(
        "win",
        card_uid="EPIC_001_PUB/S1-PUB",
        card_id="S1-PUB",
        epic_id="EPIC_001_PUB",
        summary="Public card completed",
        reason="PUBLIC_LEDGER_REASON",
        is_private=False,
    )
    ledger.record_outcome(
        "win",
        card_uid="EPIC_001_PUB/S2-SIDECAR-LP",
        card_id="S2-SIDECAR-LP",
        epic_id="EPIC_001_PUB",
        summary="Local private sidecar card completed",
        reason="SECRET_LP_LEDGER_REASON",
        is_private=True,
    )
    ledger.record_outcome(
        "loss",
        card_uid="EPIC_001_PUB/S2-SC",
        card_id="S2-SC",
        epic_id="EPIC_001_PUB",
        summary="Vault sidecar card failed",
        reason="SECRET_VAULT_REASON",
        is_private=True,
    )
    ledger.record_outcome(
        "loss",
        card_uid="EPIC_006_MNT/S1-MNT",
        card_id="S1-MNT",
        epic_id="EPIC_006_MNT",
        summary="Vault mount card failed",
        reason="SECRET_MNT_REASON",
        is_private=True,
    )

    obs_pub = cns_skills.record_observation(
        repo,
        "Public skill note PUBLIC_SKILL_NOTE",
        name="pub-skill",
        source_card_uid="EPIC_001_PUB/S1-PUB",
        epic_id="EPIC_001_PUB",
        is_private=False,
    )
    obs_lp = cns_skills.record_observation(
        repo,
        "Local private skill note SECRET_LP_SKILL",
        name="lp-skill",
        source_card_uid="EPIC_001_PUB/S2-SIDECAR-LP",
        epic_id="EPIC_001_PUB",
        is_private=True,
    )
    obs_sc = cns_skills.record_observation(
        repo,
        "Vault sidecar skill note SECRET_VAULT_SKILL",
        name="vault-sc-skill",
        source_card_uid="EPIC_001_PUB/S2-SC",
        epic_id="EPIC_001_PUB",
        is_private=True,
    )
    obs_mnt = cns_skills.record_observation(
        repo,
        "Vault mount skill note SECRET_MNT_SKILL",
        name="vault-mnt-skill",
        source_card_uid="EPIC_006_MNT/S1-MNT",
        epic_id="EPIC_006_MNT",
        is_private=True,
    )

    sk_pub = cns_skills.admit_skill(
        repo,
        obs_pub["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )
    sk_lp = cns_skills.admit_skill(
        repo,
        obs_lp["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )
    sk_sc = cns_skills.admit_skill(
        repo,
        obs_sc["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )
    cns_skills.admit_skill(
        repo,
        obs_mnt["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )
    return sk_pub, sk_lp, sk_sc


def test_p0_r13_2_mcp_autopilot_and_skills_status_scope_isolation(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    sk_pub, sk_lp, sk_sc = _seed_ledger_and_skills(repo)

    # Also test unanchored is_private=True entries (must be hidden from non-local_private viewers).
    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    ledger.record_outcome(
        "win",
        card_uid="",
        card_id="",
        epic_id="",
        summary="Unanchored local private outcome",
        reason="UNANCHORED_LP_LEDGER",
        is_private=True,
    )
    cns_skills.record_observation(
        repo,
        "Unanchored private observation UNANCHORED_LP_SKILL",
        name="unanchored-lp",
        source_card_uid="",
        epic_id="",
        is_private=True,
    )

    # 1. Public viewer (exclude_private=False passed explicitly must still enforce scope).
    srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    is_err_ap, ap_pub = _call_tool(srv_pub, "cns_autopilot_status", {"exclude_private": False})
    assert not is_err_ap, ap_pub
    blob_ap_pub = json.dumps(ap_pub)
    assert "S1-PUB" in blob_ap_pub
    assert "PUBLIC_LEDGER_REASON" in blob_ap_pub
    for secret in (
        "S2-SIDECAR-LP",
        "SECRET_LP_LEDGER_REASON",
        "UNANCHORED_LP_LEDGER",
        "S2-SC",
        "SECRET_VAULT_REASON",
        "EPIC_006_MNT",
        "S1-MNT",
        "SECRET_MNT_REASON",
    ):
        assert secret not in blob_ap_pub, f"autopilot_status leaked {secret!r} to public viewer"
    assert ap_pub["ledger"]["retained_count"] == 1
    assert ap_pub["ledger"]["total_wins"] == 1
    assert ap_pub["ledger"]["total_losses"] == 0

    is_err_sk, sk_pub_res = _call_tool(srv_pub, "cns_skills_status", {"exclude_private": False})
    assert not is_err_sk, sk_pub_res
    blob_sk_pub = json.dumps(sk_pub_res)
    assert "PUBLIC_SKILL_NOTE" in blob_sk_pub
    assert sk_pub["skill_id"] in sk_pub_res["verified_ids"]
    for secret in (
        "S2-SIDECAR-LP",
        "SECRET_LP_SKILL",
        "UNANCHORED_LP_SKILL",
        "S2-SC",
        "SECRET_VAULT_SKILL",
        "EPIC_006_MNT",
        "S1-MNT",
        "SECRET_MNT_SKILL",
        sk_lp["skill_id"],
        sk_sc["skill_id"],
    ):
        assert secret not in blob_sk_pub, f"skills_status leaked {secret!r} to public viewer"
    assert sk_pub_res["observations_count"] == 1
    assert sk_pub_res["admitted_count"] == 1
    assert sk_pub_res["verified_count"] == 1

    # 2. Local-private viewer WITHOUT mount:vault must see public + local_private, NEVER vault.
    srv_lp = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        allowed_scopes=["public", "repo_private", "local_private"],
    )
    is_err_ap_lp, ap_lp = _call_tool(srv_lp, "cns_autopilot_status", {"exclude_private": False})
    assert not is_err_ap_lp, ap_lp
    blob_ap_lp = json.dumps(ap_lp)
    assert "S1-PUB" in blob_ap_lp
    assert "S2-SIDECAR-LP" in blob_ap_lp
    assert "SECRET_LP_LEDGER_REASON" in blob_ap_lp
    assert "UNANCHORED_LP_LEDGER" in blob_ap_lp
    for secret in (
        "S2-SC",
        "SECRET_VAULT_REASON",
        "EPIC_006_MNT",
        "S1-MNT",
        "SECRET_MNT_REASON",
    ):
        assert secret not in blob_ap_lp, f"autopilot_status leaked {secret!r} to local_private viewer"
    assert ap_lp["ledger"]["retained_count"] == 3
    assert ap_lp["ledger"]["total_wins"] == 3
    assert ap_lp["ledger"]["total_losses"] == 0

    is_err_sk_lp, sk_lp_res = _call_tool(srv_lp, "cns_skills_status", {"exclude_private": False})
    assert not is_err_sk_lp, sk_lp_res
    blob_sk_lp = json.dumps(sk_lp_res)
    assert "PUBLIC_SKILL_NOTE" in blob_sk_lp
    assert "SECRET_LP_SKILL" in blob_sk_lp
    assert "UNANCHORED_LP_SKILL" in blob_sk_lp
    assert sk_pub["skill_id"] in sk_lp_res["verified_ids"]
    assert sk_lp["skill_id"] in sk_lp_res["verified_ids"]
    for secret in (
        "S2-SC",
        "SECRET_VAULT_SKILL",
        "EPIC_006_MNT",
        "S1-MNT",
        "SECRET_MNT_SKILL",
        sk_sc["skill_id"],
    ):
        assert secret not in blob_sk_lp, f"skills_status leaked {secret!r} to local_private viewer"
    assert sk_lp_res["observations_count"] == 3
    assert sk_lp_res["admitted_count"] == 2
    assert sk_lp_res["verified_count"] == 2

    # 3. Vault-mount viewer WITHOUT local_private must see public + mount:vault, NEVER local_private.
    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    is_err_ap_m, ap_m = _call_tool(srv_mnt, "cns_autopilot_status", {"exclude_private": False})
    assert not is_err_ap_m, ap_m
    blob_ap_m = json.dumps(ap_m)
    assert "S1-PUB" in blob_ap_m
    assert "S2-SC" in blob_ap_m
    assert "SECRET_VAULT_REASON" in blob_ap_m
    assert "EPIC_006_MNT" in blob_ap_m
    assert "S1-MNT" in blob_ap_m
    assert "SECRET_MNT_REASON" in blob_ap_m
    for secret in ("S2-SIDECAR-LP", "SECRET_LP_LEDGER_REASON", "UNANCHORED_LP_LEDGER"):
        assert secret not in blob_ap_m, f"autopilot_status leaked {secret!r} to mount:vault viewer"
    assert ap_m["ledger"]["retained_count"] == 3
    assert ap_m["ledger"]["total_wins"] == 1
    assert ap_m["ledger"]["total_losses"] == 2

    is_err_sk_m, sk_m_res = _call_tool(srv_mnt, "cns_skills_status", {"exclude_private": False})
    assert not is_err_sk_m, sk_m_res
    blob_sk_m = json.dumps(sk_m_res)
    assert "PUBLIC_SKILL_NOTE" in blob_sk_m
    assert "SECRET_VAULT_SKILL" in blob_sk_m
    assert "SECRET_MNT_SKILL" in blob_sk_m
    assert sk_sc["skill_id"] in sk_m_res["verified_ids"]
    for secret in ("S2-SIDECAR-LP", "SECRET_LP_SKILL", "UNANCHORED_LP_SKILL", sk_lp["skill_id"]):
        assert secret not in blob_sk_m, f"skills_status leaked {secret!r} to mount:vault viewer"
    assert sk_m_res["observations_count"] == 3
    assert sk_m_res["admitted_count"] == 3
    assert sk_m_res["verified_count"] == 3


def test_p0_r13_2_build_autopilot_status_report_scrubs_legacy_history_text(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    now_ep = time.time()
    log_path = cns_autopilot_kernel.autopilot_status_log_path(repo)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "ts_epoch": now_ep - 2.0,
            "state": "running",
            "escalation_tier": 0,
            "is_private": False,
            "summary_one_liner": "Clean public progress on S1-PUB",
            "status_markdown": "## Autopilot\n- OK: EPIC_001_PUB/S1-PUB (PUBLIC_REASON)\n",
            "blockers": [{"card_uid": "EPIC_001_PUB/S1-PUB", "reason": "PUBLIC_REASON"}],
            "what_succeeded": ["EPIC_001_PUB/S1-PUB"],
        },
        {
            "ts_epoch": now_ep,
            "state": "paused",
            "escalation_tier": 1,
            "is_private": False,
            "summary_one_liner": "Legacy entry S1-PUB S2-SIDECAR-LP S2-SC",
            "status_markdown": (
                "## Autopilot\n"
                "- OK: EPIC_001_PUB/S1-PUB (PUBLIC_REASON)\n"
                "- Blocked: EPIC_001_PUB/S2-SIDECAR-LP (SECRET_LP_REASON)\n"
                "- Blocked: EPIC_001_PUB/S2-SC (SECRET_VAULT_REASON)\n"
            ),
            "why_stopped": {
                "code": "blocked",
                "summary": "S2-SIDECAR-LP SECRET_LP_REASON; S2-SC SECRET_VAULT_REASON",
            },
            "blockers": [
                {"card_uid": "EPIC_001_PUB/S1-PUB", "reason": "PUBLIC_REASON; note S2-SC SECRET_VAULT_REASON"},
                {"card_uid": "EPIC_001_PUB/S2-SIDECAR-LP", "reason": "SECRET_LP_REASON"},
                {"card_uid": "EPIC_001_PUB/S2-SC", "reason": "SECRET_VAULT_REASON"},
            ],
            "what_succeeded": [
                "EPIC_001_PUB/S1-PUB",
                "EPIC_001_PUB/S2-SIDECAR-LP",
                "EPIC_001_PUB/S2-SC",
            ],
        },
    ]
    log_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    # Public viewer: neither S2-SIDECAR-LP nor S2-SC (or their reasons) may appear in history[*].
    rep_pub = cns_autopilot_kernel.build_autopilot_status_report(
        repo,
        include_markdown=True,
        exclude_private=True,
        viewer=cns_storage.ViewerContext.public_only(),
    )
    hist_pub_blob = json.dumps(rep_pub["history"])
    assert "S1-PUB" in hist_pub_blob
    assert "PUBLIC_REASON" in hist_pub_blob
    for secret in ("S2-SIDECAR-LP", "SECRET_LP_REASON", "S2-SC", "SECRET_VAULT_REASON"):
        assert secret not in hist_pub_blob, f"history leaked {secret!r} to public viewer"
    # Direct load_autopilot_status_log(exclude_private=True) must also scrub summary_one_liner / status_markdown.
    raw_pub_log = cns_autopilot_kernel.load_autopilot_status_log(
        repo,
        exclude_private=True,
        viewer=cns_storage.ViewerContext.public_only(),
    )
    raw_pub_blob = json.dumps(raw_pub_log)
    for secret in ("S2-SIDECAR-LP", "SECRET_LP_REASON", "S2-SC", "SECRET_VAULT_REASON"):
        assert secret not in raw_pub_blob, f"load_autopilot_status_log leaked {secret!r}"

    # local_private viewer (without mount:vault): sees S2-SIDECAR-LP, NEVER S2-SC / SECRET_VAULT_REASON.
    v_lp = cns_storage.ViewerContext(
        viewer_id="lp-viewer",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    rep_lp = cns_autopilot_kernel.build_autopilot_status_report(
        repo,
        include_markdown=True,
        exclude_private=False,
        viewer=v_lp,
    )
    hist_lp_blob = json.dumps(rep_lp["history"])
    assert "S1-PUB" in hist_lp_blob
    assert "S2-SIDECAR-LP" in hist_lp_blob
    assert "SECRET_LP_REASON" in hist_lp_blob
    assert "S2-SC" not in hist_lp_blob
    assert "SECRET_VAULT_REASON" not in hist_lp_blob


def test_p0_r13_1_merged_sidecars_and_symlink_corrupt_fail_closed(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    cns_dir = repo / ".cns-local"
    eos_dir = repo / ".eos-local"
    eos_dir.mkdir(parents=True, exist_ok=True)
    cns_sc = cns_dir / "storage_scopes_default.json"
    eos_sc = eos_dir / "storage_scopes_default.json"
    original_data = json.loads(cns_sc.read_text(encoding="utf-8"))
    lp_key = "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md"
    sc_key = "specs/EPIC_001_PUB/_cns/work/S2-SC.md"

    # 1. Partial migration: .cns-local/ dir exists (with ONLY S2-SC), legacy .eos-local/ has S2-SIDECAR-LP.
    # Round-34 fail-closed: conflicting isolated scopes (mount:vault vs mount:other) become _SCOPE_CONFLICT in cns_mcp.
    cns_sc.write_text(
        json.dumps({"version": 1, "scopes": {sc_key: "mount:vault"}}),
        encoding="utf-8",
    )
    eos_sc.write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    lp_key: "local_private",
                    sc_key: "mount:other",
                },
            }
        ),
        encoding="utf-8",
    )
    mcp_map, mcp_ok = cns_mcp._load_sidecar_scope_map(repo)
    assert mcp_ok is True
    assert mcp_map[lp_key] == "local_private"
    assert mcp_map[sc_key] == cns_mcp._SCOPE_CONFLICT

    k_map, k_ok = cns_autopilot_kernel._load_merged_sidecar_scope_map(
        repo,
        cs_mod=cns_storage,
        cs_git_mod=cns_storage_git,
    )
    assert k_ok is True
    assert k_map[lp_key] == "local_private"
    # Note: cns_autopilot_kernel._load_merged_sidecar_scope_map still uses _more_restrictive_scope on this branch (fixed in P1-R35-3).
    assert k_map[sc_key] == "local_private"

    # Kernel filter rejects both S2-SIDECAR-LP and S2-SC for public, and S2-SC for mount:vault (conflict narrowed to lp).
    v_pub = cns_storage.ViewerContext.public_only()
    v_mnt = cns_storage.ViewerContext(
        viewer_id="mnt-viewer",
        visible=frozenset({"public", "mount:vault"}),
    )
    kept_pub = cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        repo,
        ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S2-SC"],
        viewer=v_pub,
        exclude_private=True,
    )
    assert kept_pub == ["EPIC_001_PUB/S1-PUB"]
    kept_mnt = cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        repo,
        ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SC"],
        viewer=v_mnt,
        exclude_private=False,
    )
    assert kept_mnt == ["EPIC_001_PUB/S1-PUB"]

    # 2. Only legacy .eos-local/ sidecar present while .cns-local/ directory exists.
    cns_sc.unlink()
    eos_sc.write_text(json.dumps(original_data), encoding="utf-8")
    mcp_map_leg, mcp_ok_leg = cns_mcp._load_sidecar_scope_map(repo)
    assert mcp_ok_leg is True
    assert mcp_map_leg[lp_key] == "local_private"
    assert mcp_map_leg[sc_key] == "mount:vault"
    kept_leg_pub = cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        repo,
        ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S2-SC"],
        viewer=v_pub,
        exclude_private=True,
    )
    assert kept_leg_pub == ["EPIC_001_PUB/S1-PUB"]

    # 3. Corrupt JSON sidecar fails closed in both cns_mcp and cns_autopilot_kernel.
    cns_sc.write_text("{not valid json", encoding="utf-8")
    mcp_map_bad, mcp_ok_bad = cns_mcp._load_sidecar_scope_map(repo)
    assert mcp_ok_bad is False and mcp_map_bad == {}
    v_lp = cns_storage.ViewerContext(
        viewer_id="lp-viewer",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    assert (
        cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo,
            ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SC"],
            viewer=v_lp,
            exclude_private=False,
        )
        == []
    )
    _ep_n, _rel_p, oos_uids, _only_c = cns_mcp._collect_out_of_scope_for_viewer(repo, v_lp)
    assert "EPIC_001_PUB/S1-PUB" in oos_uids
    assert "EPIC_001_PUB/S2-SC" in oos_uids

    # 4. Symlinked sidecar fails closed in both cns_mcp and cns_autopilot_kernel (even for local_private viewer).
    target_json = tmp_path / "external_scopes.json"
    target_json.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")
    cns_sc.unlink()
    cns_sc.symlink_to(target_json)
    mcp_map_sym, mcp_ok_sym = cns_mcp._load_sidecar_scope_map(repo)
    assert mcp_ok_sym is False and mcp_map_sym == {}
    assert (
        cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo,
            ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S2-SC"],
            viewer=v_lp,
            exclude_private=False,
        )
        == []
    )
    # Also test symlinked legacy .eos-local sidecar.
    cns_sc.unlink()
    eos_sc.unlink()
    eos_sc.symlink_to(target_json)
    mcp_map_esym, mcp_ok_esym = cns_mcp._load_sidecar_scope_map(repo)
    assert mcp_ok_esym is False and mcp_map_esym == {}
    assert (
        cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo,
            ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP"],
            viewer=v_lp,
            exclude_private=False,
        )
        == []
    )
