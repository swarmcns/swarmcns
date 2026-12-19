"""Regression tests for Verifier Round-14 findings (batch A: P0-R14-1 site, P1-R14-1, P1-R14-2)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import autopilot as autopilot_mod  # noqa: E402
import cns_autopilot_kernel  # noqa: E402
import cns_board  # noqa: E402
import cns_mandates  # noqa: E402
import cns_reflex  # noqa: E402
import cns_site  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import knowledge as knowledge_mod  # noqa: E402
from test_verifier_r9_v260_a import _invoke_site  # noqa: E402
from test_verifier_r10_v260_a import _make_r10_repo  # noqa: E402


def _all_vault_viewer() -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )


def _lp_only_viewer() -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext.create(
        viewer_id="lp-only",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )


def _setup_r14_sidecars(repo: Path) -> None:
    """Place S2-SIDECAR-LP as local_private and S2-SC as mount:vault in monotonic sidecars."""
    cns_dir = repo / ".cns-local"
    eos_dir = repo / ".eos-local"
    cns_dir.mkdir(parents=True, exist_ok=True)
    eos_dir.mkdir(parents=True, exist_ok=True)
    (eos_dir / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "local_private",
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:vault",
                },
            }
        ),
        encoding="utf-8",
    )
    (cns_dir / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "public",
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "public",
                },
            }
        ),
        encoding="utf-8",
    )


def test_p0_r14_1_autopilot_status_agents_reflex_kill_switch_skills_and_vault(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    _setup_r14_sidecars(repo)

    # 1. Kill-switch reason & clear_reason containing both local_private and mount:vault tokens
    ks_path = cns_board.kill_switch_path(repo)
    ks_path.parent.mkdir(parents=True, exist_ok=True)
    ks_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active": True,
                "exists": True,
                "actor": "tester",
                "reason": "Halted on EPIC_001_PUB/S2-SIDECAR-LP (SECRET_KS_LP) and EPIC_006_MNT/S1-MNT (SECRET_KS_MNT)",
                "clear_reason": "Cleared EPIC_001_PUB/S2-SC (SECRET_CLR_SC); PUBLIC_CLR ok",
                "terminated": [],
                "escalated_sigkill": [],
                "skipped_unmanaged": [],
            }
        ),
        encoding="utf-8",
    )
    os.chmod(ks_path, 0o600)

    # 2. Agent registry presence rows
    cns_board.record_presence(
        repo,
        agent="worker-pub",
        status="active",
        epic="EPIC_001_PUB",
        card="S1-PUB",
        note="PUBLIC_AGENT_NOTE",
    )
    cns_board.record_presence(
        repo,
        agent="worker-lp",
        status="active",
        epic="EPIC_001_PUB",
        card="S2-SIDECAR-LP",
        note="SECRET_LP_AGENT_NOTE",
    )
    cns_board.record_presence(
        repo,
        agent="worker-sc",
        status="active",
        epic="EPIC_001_PUB",
        card="S2-SC",
        note="SECRET_VAULT_AGENT_NOTE",
    )
    cns_board.record_presence(
        repo,
        agent="worker-mnt",
        status="active",
        epic="EPIC_006_MNT",
        card="S1-MNT",
        note="SECRET_MNT_AGENT_NOTE",
    )

    # 3. Reflex state with recent_events / card_hops / hop_counts / last_fired_at
    reflex_path = repo / ".cns-local" / "reflex_state.json"
    reflex_path.parent.mkdir(parents=True, exist_ok=True)
    reflex_state = {
        "schema_version": cns_reflex.REFLEX_SCHEMA_VERSION,
        "updated_at": 1700000000.0,
        "updated_iso": "2026-12-19T00:00:00Z",
        "card_hops": {
            "EPIC_001_PUB/S1-PUB": 1,
            "EPIC_001_PUB/S2-SIDECAR-LP": 2,
            "EPIC_001_PUB/S2-SC": 3,
            "EPIC_006_MNT/S1-MNT": 4,
        },
        "hop_counts": {
            "wake_on:card:EPIC_001_PUB/S1-PUB": 1,
            "wake_on:card:EPIC_001_PUB/S2-SIDECAR-LP": 2,
            "wake_on:card:EPIC_001_PUB/S2-SC": 3,
            "wake_on:card:EPIC_006_MNT/S1-MNT": 4,
        },
        "last_fired_at": {
            "r1::EPIC_001_PUB/S1-PUB": 1700000000.0,
            "r1::EPIC_001_PUB/S2-SIDECAR-LP": 1700000001.0,
            "r1::EPIC_001_PUB/S2-SC": 1700000002.0,
            "r1::EPIC_006_MNT/S1-MNT": 1700000003.0,
        },
        "dedup_history": [
            {
                "fingerprint": "fp-pub",
                "target_key": "card:EPIC_001_PUB/S1-PUB",
                "hop_key": "wake_on:card:EPIC_001_PUB/S1-PUB",
                "summary": "PUBLIC_RFX",
            },
            {
                "fingerprint": "fp-lp",
                "target_key": "card:EPIC_001_PUB/S2-SIDECAR-LP",
                "hop_key": "wake_on:card:EPIC_001_PUB/S2-SIDECAR-LP",
                "summary": "SECRET_RFX_LP",
            },
            {
                "fingerprint": "fp-sc",
                "target_key": "card:EPIC_001_PUB/S2-SC",
                "hop_key": "wake_on:card:EPIC_001_PUB/S2-SC",
                "summary": "SECRET_RFX_SC_VAULT",
            },
            {
                "fingerprint": "fp-mnt",
                "target_key": "card:EPIC_006_MNT/S1-MNT",
                "hop_key": "wake_on:card:EPIC_006_MNT/S1-MNT",
                "summary": "SECRET_RFX_MNT_VAULT",
            },
        ],
        "wake_timestamps": [],
        "counters": {},
    }
    reflex_path.write_text(json.dumps(reflex_state), encoding="utf-8")
    os.chmod(reflex_path, 0o600)

    # 4. Skills (one mount:vault tampered + one unanchored local_private) + ResultsLedger entries
    obs_mnt = cns_skills.record_observation(
        repo,
        "SECRET_SKILL_MNT_VAULT workflow steps",
        name="mnt-vault-skill",
        source_card_uid="EPIC_006_MNT/S1-MNT",
        epic_id="EPIC_006_MNT",
        is_private=True,
    )
    obs_lp_unanch = cns_skills.record_observation(
        repo,
        "SECRET_SKILL_LP_UNANCH internal steps",
        name="lp-unanch-skill",
        is_private=True,
    )
    obs_mnt_id = obs_mnt["observation_id"]
    obs_lp_id = obs_lp_unanch["observation_id"]
    adm_mnt = cns_skills.admit_skill(
        repo,
        obs_mnt_id,
        verify_receipt_ok=True,
        bakeoff_delta=0.2,
        human_approved=True,
        local_only=True,
    )
    sk_mnt_id = adm_mnt["skill_id"]
    adm_lp = cns_skills.admit_skill(
        repo,
        obs_lp_id,
        verify_receipt_ok=True,
        bakeoff_delta=0.2,
        human_approved=True,
        local_only=True,
    )
    sk_lp_id = adm_lp["skill_id"]

    # Tamper admitted mount:vault skill so verify_admitted_skills emits an error mentioning sk_mnt_id.
    sk_reg_p = repo / cns_skills.ADMITTED_SKILLS_REL_PATH
    if not sk_reg_p.is_file():
        sk_reg_p = repo / ".eos-local" / "admitted_skills.json"
    sk_doc = json.loads(sk_reg_p.read_text(encoding="utf-8"))
    tampered_hit = False
    for s_entry in sk_doc.get("entries") or []:
        if s_entry.get("skill_id") == sk_mnt_id:
            s_entry["content"] = "SECRET_SKILL_MNT_VAULT_TAMPERED"
            s_entry["sha256"] = "0" * 64
            tampered_hit = True
    assert tampered_hit, f"expected {sk_mnt_id} in {sk_reg_p}"
    sk_reg_p.write_text(json.dumps(sk_doc), encoding="utf-8")
    os.chmod(sk_reg_p, 0o600)

    # ResultsLedger entries: one mount:vault (is_private=True, anchored to EPIC_006_MNT) and one unanchored local_private
    ledger_obj = cns_autopilot_kernel.ResultsLedger(repo)
    ledger_obj.record_outcome(
        "win",
        card_id="S1-MNT",
        card_uid="EPIC_006_MNT/S1-MNT",
        epic_id="EPIC_006_MNT",
        reason="MNT_LEDGER_VISIBLE_TO_VAULT",
        is_private=True,
    )
    ledger_obj.record_outcome(
        "win",
        reason="UNANCHORED_LP_LEDGER_SECRET",
        is_private=True,
    )

    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=_all_vault_viewer(),
    )
    try:
        # --- Scope: public ---
        st, _, body = _invoke_site(srv, "GET", "/api/autopilot/status", headers={"X-CNS-Scopes": "public"})
        assert st == 200
        raw_pub = body.decode("utf-8")
        for forbidden in (
            "SECRET_KS_LP",
            "SECRET_KS_MNT",
            "SECRET_CLR_SC",
            "S2-SIDECAR-LP",
            "S2-SC",
            "EPIC_006_MNT",
            "S1-MNT",
            "SECRET_LP_AGENT_NOTE",
            "SECRET_VAULT_AGENT_NOTE",
            "SECRET_MNT_AGENT_NOTE",
            "SECRET_RFX_LP",
            "SECRET_RFX_SC_VAULT",
            "SECRET_RFX_MNT_VAULT",
            "SECRET_SKILL_MNT_VAULT",
            "SECRET_SKILL_LP_UNANCH",
            "MNT_LEDGER_VISIBLE_TO_VAULT",
            "UNANCHORED_LP_LEDGER_SECRET",
            sk_mnt_id,
            sk_lp_id,
        ):
            assert forbidden not in raw_pub, f"public leaked {forbidden!r}"
        assert "PUBLIC_AGENT_NOTE" in raw_pub
        pub_data = json.loads(raw_pub)
        assert pub_data["reflex"]["state_exists"] is True
        assert "PUBLIC_RFX" in json.dumps(pub_data["reflex"])
        assert "PUBLIC_CLR" in raw_pub

        # --- Scope: public,repo_private,local_private ---
        st, _, body = _invoke_site(
            srv,
            "GET",
            "/api/autopilot/status",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st == 200
        raw_lp = body.decode("utf-8")
        lp_data = json.loads(raw_lp)
        for forbidden in (
            "S2-SC",
            "EPIC_006_MNT",
            "S1-MNT",
            "SECRET_VAULT_AGENT_NOTE",
            "SECRET_MNT_AGENT_NOTE",
            "SECRET_KS_MNT",
            "SECRET_CLR_SC",
            "SECRET_RFX_SC_VAULT",
            "SECRET_RFX_MNT_VAULT",
            "SECRET_SKILL_MNT_VAULT",
            "MNT_LEDGER_VISIBLE_TO_VAULT",
            sk_mnt_id,
            obs_mnt_id,
        ):
            assert forbidden not in raw_lp, f"local_private leaked {forbidden!r}"
        assert "SECRET_KS_LP" in lp_data["kill_switch"]["reason"]
        assert "PUBLIC_CLR" in lp_data["kill_switch"]["clear_reason"]
        assert "SECRET_LP_AGENT_NOTE" in json.dumps(lp_data["agents"])
        assert "PUBLIC_RFX" in json.dumps(lp_data["reflex"])
        assert "SECRET_RFX_LP" in json.dumps(lp_data["reflex"])
        assert all(sk_mnt_id not in str(e) for e in (lp_data["skills"].get("errors") or []))
        assert any(
            t.get("skill_id") == "[redacted_private]" for t in (lp_data["skills"].get("tampered") or [])
        )

        # --- Scope: public,mount:vault ---
        st, _, body = _invoke_site(
            srv,
            "GET",
            "/api/autopilot/status",
            headers={"X-CNS-Scopes": "public,mount:vault"},
        )
        assert st == 200
        raw_vlt = body.decode("utf-8")
        vlt_data = json.loads(raw_vlt)
        for forbidden in (
            "S2-SIDECAR-LP",
            "SECRET_KS_LP",
            "SECRET_LP_AGENT_NOTE",
            "SECRET_RFX_LP",
            "SECRET_SKILL_LP_UNANCH",
            "SECRET_OBS_LP_UNANCH",
            "UNANCHORED_LP_LEDGER_SECRET",
            sk_lp_id,
            obs_lp_id,
        ):
            assert forbidden not in raw_vlt, f"mount:vault leaked {forbidden!r}"
        # Authorized is_private=True mount:vault skill & ledger entries must be retained!
        assert any(
            s.get("skill_id") == sk_mnt_id for s in (vlt_data["skills"].get("admitted_skills") or [])
        ), "mount:vault viewer should retain authorized is_private=True mount:vault skill"
        assert any(
            "MNT_LEDGER_VISIBLE_TO_VAULT" in str(e.get("reason") or e.get("summary") or "")
            for e in (vlt_data["ledger"].get("recent") or [])
        ), "mount:vault viewer should retain authorized is_private=True mount:vault ledger entry"
        assert "SECRET_MNT_AGENT_NOTE" in json.dumps(vlt_data["agents"])
        assert "SECRET_KS_MNT" in vlt_data["kill_switch"]["reason"]
    finally:
        srv.server_close()


def test_p1_r14_1_flight_recorder_blocks_card_scoped_decisions_and_legacy_rows(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    _setup_r14_sidecars(repo)

    cns_mandates.register_decision(
        repo,
        "DEC-LP",
        title="SECRET_LP_DEC",
        epic="EPIC_001_PUB",
        blocked_cards=["EPIC_001_PUB/S2-SIDECAR-LP"],
    )
    cns_mandates.register_decision(
        repo,
        "DEC-SC",
        title="SECRET_VAULT_DEC",
        epic="EPIC_001_PUB",
        blocked_cards=["EPIC_001_PUB/S2-SC"],
    )
    cns_mandates.register_decision(
        repo,
        "DEC-PUB",
        title="PUBLIC_DEC_OK",
        epic="EPIC_001_PUB",
        blocked_cards=["EPIC_001_PUB/S1-PUB"],
    )
    cns_mandates.resolve_decision(
        repo,
        "DEC-LP",
        resolution="Resolved SECRET_LP_DEC_RES",
        actor="human",
        actor_type="human",
        epic="EPIC_001_PUB",
    )
    cns_mandates.lock_rolled_back_decision(
        repo,
        "DEC-SC",
        reversal_id="REV-SC",
        actor="human",
        reason="Rolled back SECRET_VAULT_DEC_RB",
        epic="EPIC_001_PUB",
    )

    # Verify newly written flight_recorder.jsonl entries include blocked_cards in metadata.
    rows = cns_mandates.read_flight_recorder(repo, limit=50)
    by_type_did = {(r.get("event_type"), r.get("decision_id")): r for r in rows}
    assert by_type_did[("decision_registered", "DEC-LP")]["metadata"]["blocked_cards"] == [
        "EPIC_001_PUB/S2-SIDECAR-LP"
    ]
    assert by_type_did[("decision_resolved", "DEC-LP")]["metadata"]["blocked_cards"] == [
        "EPIC_001_PUB/S2-SIDECAR-LP"
    ]
    assert by_type_did[("decision_rolled_back", "DEC-SC")]["metadata"]["blocked_cards"] == [
        "EPIC_001_PUB/S2-SC"
    ]

    # Inject legacy rows lacking blocked_cards and epic in metadata.
    cns_mandates.append_flight_recorder(
        repo,
        event_type="decision_registered",
        summary="Legacy DEC-LP: SECRET_LEGACY_LP_DEC",
        actor="human",
        decision_id="DEC-LP",
        metadata={"dispute_stage": 4},
    )
    cns_mandates.append_flight_recorder(
        repo,
        event_type="decision_registered",
        summary="Legacy DEC-SC: SECRET_LEGACY_VAULT_DEC",
        actor="human",
        decision_id="DEC-SC",
        metadata={"dispute_stage": 4},
    )

    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=_all_vault_viewer(),
    )
    try:
        st, _, body = _invoke_site(srv, "GET", "/api/flight-recorder", headers={"X-CNS-Scopes": "public"})
        assert st == 200
        raw_pub = body.decode("utf-8")
        for forbidden in (
            "SECRET_LP_DEC",
            "SECRET_VAULT_DEC",
            "SECRET_LP_DEC_RES",
            "SECRET_VAULT_DEC_RB",
            "SECRET_LEGACY_LP_DEC",
            "SECRET_LEGACY_VAULT_DEC",
        ):
            assert forbidden not in raw_pub, f"public flight-recorder leaked {forbidden!r}"
        assert "PUBLIC_DEC_OK" in raw_pub

        st, _, body = _invoke_site(
            srv,
            "GET",
            "/api/flight-recorder",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st == 200
        raw_lp = body.decode("utf-8")
        assert "SECRET_VAULT_DEC" not in raw_lp
        assert "SECRET_VAULT_DEC_RB" not in raw_lp
        assert "SECRET_LEGACY_VAULT_DEC" not in raw_lp
        assert "SECRET_LP_DEC" in raw_lp
        assert "PUBLIC_DEC_OK" in raw_lp

        st, _, body = _invoke_site(
            srv,
            "GET",
            "/api/flight-recorder",
            headers={"X-CNS-Scopes": "public,mount:vault"},
        )
        assert st == 200
        raw_vlt = body.decode("utf-8")
        assert "SECRET_LP_DEC" not in raw_vlt
        assert "SECRET_LP_DEC_RES" not in raw_vlt
        assert "SECRET_LEGACY_LP_DEC" not in raw_vlt
        assert "SECRET_VAULT_DEC" in raw_vlt
        assert "PUBLIC_DEC_OK" in raw_vlt
    finally:
        srv.server_close()


def test_p1_r14_2_corrupt_sidecar_and_storage_error_fail_closed_for_lp_viewer(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    _setup_r14_sidecars(repo)
    uids = ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SC"]
    v_lp = _lp_only_viewer()

    # Case 1: Valid sidecar, but load_cards raises StorageError -> both helpers must fail closed.
    with patch.object(epic_mod, "load_cards", side_effect=cns_storage.StorageError("boom")):
        assert (
            cns_site._filter_quarantined_cards_for_viewer(
                repo, uids, viewer=v_lp, exclude_private=False, epic_mod=epic_mod
            )
            == []
        )
        assert (
            autopilot_mod._filter_quarantined_cards_for_viewer(
                repo, uids, viewer=v_lp, exclude_private=False
            )
            == []
        )

    # Case 2: Corrupt JSON in .cns-local/storage_scopes_default.json -> both helpers must fail closed for v_lp.
    (repo / ".cns-local" / "storage_scopes_default.json").write_text("{corrupt json", encoding="utf-8")
    assert (
        cns_site._filter_quarantined_cards_for_viewer(
            repo, uids, viewer=v_lp, exclude_private=False, epic_mod=epic_mod
        )
        == []
    )
    assert (
        autopilot_mod._filter_quarantined_cards_for_viewer(
            repo, uids, viewer=v_lp, exclude_private=False
        )
        == []
    )


def test_p1_r14_2_knowledge_coverage_exclude_private_cli_sidecar_and_corrupt(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    _setup_r14_sidecars(repo)

    # Ensure S2-SIDECAR-LP is marked done so it would otherwise appear in provenance coverage.
    lp_card = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S2-SIDECAR-LP.md"
    txt = lp_card.read_text(encoding="utf-8")
    for src in ("status: ready", "status: in_progress", "status: blocked", "status: todo", "status: quarantined"):
        txt = txt.replace(src, "status: done")
    lp_card.write_text(txt, encoding="utf-8")

    # Case 1: CLI path (exclude_private=True, viewer=None) must hide S2-SIDECAR-LP and S2-SC.
    cov_pub = knowledge_mod.compute_provenance_coverage(repo, exclude_private=True)
    cov_raw = json.dumps(cov_pub)
    assert "S2-SIDECAR-LP" not in cov_raw
    assert "S2-SC" not in cov_raw
    assert "EPIC_006_MNT" not in cov_raw

    # Case 2: Corrupt sidecar JSON must fail closed (0 cards / 0 unverified).
    sc_file = repo / ".cns-local" / "storage_scopes_default.json"
    sc_file.write_text("{not-json", encoding="utf-8")
    cov_corrupt = knowledge_mod.compute_provenance_coverage(repo, exclude_private=True)
    assert "S2-SIDECAR-LP" not in json.dumps(cov_corrupt)
    assert "S1-PUB" not in json.dumps(cov_corrupt)
    assert (cov_corrupt.get("summary") or {}).get("total_cards", 0) == 0

    # Case 3: Symlinked sidecar must fail closed (0 cards / 0 unverified).
    ext = tmp_path / "ext_scopes.json"
    ext.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")
    sc_file.unlink()
    os.symlink(ext, sc_file)
    cov_sym = knowledge_mod.compute_provenance_coverage(repo, exclude_private=True)
    assert "S2-SIDECAR-LP" not in json.dumps(cov_sym)
    assert "S1-PUB" not in json.dumps(cov_sym)
    assert (cov_sym.get("summary") or {}).get("total_cards", 0) == 0
