"""Regression tests for Verifier Round-13 findings (batch B: P0-R13-1/2 site, P1-R13-1, P1-R13-2)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_autopilot_kernel  # noqa: E402
import cns_chat_store  # noqa: E402
import cns_mandates  # noqa: E402
import cns_replay  # noqa: E402
import cns_site  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
from test_verifier_r9_v260_a import _invoke_site  # noqa: E402
from test_verifier_r10_v260_a import _make_r10_repo  # noqa: E402


def _all_vault_viewer() -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )


def _assert_vary_has_scopes(headers: dict[str, str]) -> None:
    vary_val = ""
    for k, v in headers.items():
        if k.lower() == "vary":
            vary_val = v
            break
    assert "x-cns-scopes" in vary_val.lower(), f"expected Vary to include X-CNS-Scopes, got {vary_val!r}"


def test_p0_r13_1_sidecar_merge_and_symlink_corrupt_fail_closed(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    card_lp_rel = "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md"
    card_sc_rel = "specs/EPIC_001_PUB/_cns/work/S2-SC.md"
    card_pub_rel = "specs/EPIC_001_PUB/_cns/work/S1-PUB.md"

    # Case 1: Both .eos-local and .cns-local sidecars exist; merge must be strictly monotonic.
    eos_dir = repo / ".eos-local"
    cns_dir = repo / ".cns-local"
    eos_dir.mkdir(parents=True, exist_ok=True)
    cns_dir.mkdir(parents=True, exist_ok=True)
    (eos_dir / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    card_lp_rel: "local_private",
                    card_sc_rel: "mount:vault",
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
                    card_lp_rel: "public",  # Attempt to widen; legacy local_private must win
                    card_sc_rel: "public",  # Attempt to widen; legacy mount:vault must win
                },
            }
        ),
        encoding="utf-8",
    )

    ok_merge, merged = cns_site._load_merged_sidecar_scope_map(repo)
    assert ok_merge is True
    assert merged[card_lp_rel] == "local_private"
    assert merged[card_sc_rel] == "mount:vault"

    uids = ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S2-SC"]
    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(
        viewer_id="lp-only",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    v_all = _all_vault_viewer()

    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, uids, viewer=v_pub, exclude_private=True, epic_mod=epic_mod
    ) == ["EPIC_001_PUB/S1-PUB"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, uids, viewer=v_lp, exclude_private=False, epic_mod=epic_mod
    ) == ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, uids, viewer=v_all, exclude_private=False, epic_mod=epic_mod
    ) == uids

    # Case 2: Symlinked .cns-local/storage_scopes_default.json must fail closed (treat as local_private).
    target_json = tmp_path / "external_scopes.json"
    target_json.write_text(json.dumps({"version": 1, "scopes": {card_pub_rel: "public"}}), encoding="utf-8")
    sc_file = cns_dir / "storage_scopes_default.json"
    sc_file.unlink()
    os.symlink(target_json, sc_file)

    ok_sym, _ = cns_site._load_merged_sidecar_scope_map(repo)
    assert ok_sym is False
    assert (
        cns_site._filter_quarantined_cards_for_viewer(
            repo, uids, viewer=v_pub, exclude_private=True, epic_mod=epic_mod
        )
        == []
    )
    # _collect_autopilot_private_scope must also fail closed for public viewers.
    _pe, _pr, p_uids, _pc = cns_site._collect_autopilot_private_scope(repo, epic_mod, viewer=v_pub)
    assert "EPIC_001_PUB/S1-PUB" in p_uids
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in p_uids

    # Case 3: Corrupt sidecar JSON must fail closed.
    sc_file.unlink()
    sc_file.write_text("{not valid json", encoding="utf-8")
    ok_corrupt, _ = cns_site._load_merged_sidecar_scope_map(repo)
    assert ok_corrupt is False
    assert (
        cns_site._filter_quarantined_cards_for_viewer(
            repo, uids, viewer=v_pub, exclude_private=True, epic_mod=epic_mod
        )
        == []
    )


def test_p0_r13_2_autopilot_status_top_level_ledger_skills_wave_history_scopes(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)

    # Seed ResultsLedger entries across public, sidecar local_private, sidecar mount:vault, and mount epic.
    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    ledger.record_outcome(
        "win",
        epic_id="EPIC_001_PUB",
        card_id="S1-PUB",
        card_uid="EPIC_001_PUB/S1-PUB",
        reason="PUBLIC_WIN_REASON",
        is_private=False,
    )
    ledger.record_outcome(
        "win",
        epic_id="EPIC_001_PUB",
        card_id="S2-SIDECAR-LP",
        card_uid="EPIC_001_PUB/S2-SIDECAR-LP",
        reason="SECRET_LP_LEDGER_REASON",
        is_private=True,
    )
    ledger.record_outcome(
        "loss",
        epic_id="EPIC_001_PUB",
        card_id="S2-SC",
        card_uid="EPIC_001_PUB/S2-SC",
        reason="SECRET_VAULT_REASON",
        is_private=False,
    )
    ledger.record_outcome(
        "loss",
        epic_id="EPIC_006_MNT",
        card_id="S1-MNT",
        card_uid="EPIC_006_MNT/S1-MNT",
        reason="SECRET_MNT_REASON",
        is_private=False,
    )

    # Seed Skills observations and admitted skills across all four scopes.
    obs_pub = cns_skills.record_observation(
        repo,
        "PUBLIC_SKILL workflow steps",
        name="public-skill",
        epic_id="EPIC_001_PUB",
        source_card_uid="EPIC_001_PUB/S1-PUB",
        is_private=False,
    )
    cns_skills.admit_skill(
        repo,
        obs_pub["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=0.2,
        human_approved=True,
        local_only=False,
    )
    cns_skills.record_observation(
        repo,
        "SECRET_LP_SKILL internal steps",
        name="lp-skill",
        epic_id="EPIC_001_PUB",
        source_card_uid="EPIC_001_PUB/S2-SIDECAR-LP",
        is_private=True,
    )
    obs_vault = cns_skills.record_observation(
        repo,
        "SECRET_VAULT_SKILL vault steps",
        name="vault-skill",
        epic_id="EPIC_001_PUB",
        source_card_uid="EPIC_001_PUB/S2-SC",
        is_private=False,
    )
    cns_skills.admit_skill(
        repo,
        obs_vault["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=0.3,
        human_approved=True,
        local_only=False,
    )
    cns_skills.record_observation(
        repo,
        "SECRET_MNT_SKILL mount steps",
        name="mnt-skill",
        epic_id="EPIC_006_MNT",
        source_card_uid="EPIC_006_MNT/S1-MNT",
        is_private=False,
    )

    # Seed wave_history.json (using "waves" key consumed by _collect_autopilot_status_payload).
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "wave_history.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "waves": [
                    {"epic_id": "EPIC_001_PUB", "card_uid": "EPIC_001_PUB/S1-PUB", "summary": "PUB_WAVE_OK"},
                    {
                        "epic_id": "EPIC_001_PUB",
                        "card_uid": "EPIC_001_PUB/S2-SC",
                        "summary": "SECRET_VAULT_WAVE",
                    },
                    {
                        "epic_id": "EPIC_006_MNT",
                        "card_uid": "EPIC_006_MNT/S1-MNT",
                        "summary": "SECRET_MNT_WAVE",
                    },
                ],
            }
        ),
        encoding="utf-8",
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
        for hdr, must_have, must_not in (
            (
                "public",
                ("PUBLIC_WIN_REASON", "PUBLIC_SKILL"),
                (
                    "S2-SIDECAR-LP",
                    "SECRET_LP_LEDGER_REASON",
                    "SECRET_LP_SKILL",
                    "S2-SC",
                    "SECRET_VAULT_REASON",
                    "SECRET_VAULT_SKILL",
                    "SECRET_VAULT_WAVE",
                    "EPIC_006_MNT",
                    "S1-MNT",
                    "SECRET_MNT_REASON",
                    "SECRET_MNT_SKILL",
                    "SECRET_MNT_WAVE",
                ),
            ),
            (
                "public,repo_private,local_private",
                ("PUBLIC_WIN_REASON", "PUBLIC_SKILL", "S2-SIDECAR-LP", "SECRET_LP_LEDGER_REASON", "SECRET_LP_SKILL"),
                (
                    "S2-SC",
                    "SECRET_VAULT_REASON",
                    "SECRET_VAULT_SKILL",
                    "SECRET_VAULT_WAVE",
                    "EPIC_006_MNT",
                    "S1-MNT",
                    "SECRET_MNT_REASON",
                    "SECRET_MNT_SKILL",
                    "SECRET_MNT_WAVE",
                ),
            ),
            (
                "public,repo_private,local_private,mount:vault",
                ("PUBLIC_WIN_REASON", "SECRET_VAULT_REASON", "SECRET_VAULT_SKILL", "EPIC_006_MNT", "SECRET_MNT_REASON"),
                (),
            ),
        ):
            st, resp_hdrs, body = _invoke_site(srv, "GET", "/api/autopilot/status", headers={"X-CNS-Scopes": hdr})
            assert st == 200
            _assert_vary_has_scopes(resp_hdrs)
            payload = json.loads(body.decode("utf-8"))
            # Check top-level ledger, skills, and wave_history explicitly (not just reporting).
            top_txt = json.dumps(
                {
                    "ledger": payload.get("ledger"),
                    "skills": payload.get("skills"),
                    "wave_history": payload.get("wave_history"),
                }
            )
            full_txt = json.dumps(payload)
            for tok in must_not:
                assert tok not in top_txt, f"{hdr} /api/autopilot/status top-level leaked {tok}"
                assert tok not in full_txt, f"{hdr} /api/autopilot/status leaked {tok}"
            for tok in must_have:
                assert tok in top_txt, f"{hdr} /api/autopilot/status top-level missing {tok}"
    finally:
        srv.server_close()


def test_p1_r13_1_replay_download_and_bundle_block_sidecar_and_symlink(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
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
        for hdr in ("public", "public,mount:vault"):
            st, resp_hdrs, body = _invoke_site(
                srv, "GET", "/api/replay/download?format=html", headers={"X-CNS-Scopes": hdr}
            )
            assert st == 200
            _assert_vary_has_scopes(resp_hdrs)
            html_txt = body.decode("utf-8")
            assert "S1-PUB" in html_txt
            for tok in ("S2-SIDECAR-LP", "SidecarLocalPrivCard", "S2-SC", "EPIC_006_MNT", "S1-MNT"):
                assert tok not in html_txt, f"{hdr} /api/replay/download leaked {tok}"

        # Also test legacy .eos-local sidecar while .cns-local directory exists.
        eos_dir = repo / ".eos-local"
        cns_dir = repo / ".cns-local"
        eos_dir.mkdir(parents=True, exist_ok=True)
        cns_dir.mkdir(parents=True, exist_ok=True)
        old_sc = cns_dir / "storage_scopes_default.json"
        if old_sc.exists():
            (eos_dir / "storage_scopes_default.json").write_text(old_sc.read_text(encoding="utf-8"), encoding="utf-8")
            old_sc.unlink()
        (cns_dir / "marker.json").write_text("{}", encoding="utf-8")

        st_leg, _, body_leg = _invoke_site(
            srv, "GET", "/api/replay/download?format=html", headers={"X-CNS-Scopes": "public"}
        )
        assert st_leg == 200
        leg_txt = body_leg.decode("utf-8")
        assert "S1-PUB" in leg_txt
        for tok in ("S2-SIDECAR-LP", "SidecarLocalPrivCard", "S2-SC"):
            assert tok not in leg_txt, f"legacy sidecar replay leaked {tok}"

        # Symlinked sidecar must fail closed in replay bundle and HTTP download.
        ext_sc = tmp_path / "ext_replay_sc.json"
        ext_sc.write_text("{}", encoding="utf-8")
        os.symlink(ext_sc, old_sc)
        bundle = cns_replay.compile_replay_bundle(repo, viewer=cns_storage.ViewerContext.public_only())
        assert bundle.get("cards") == []
        st_sym, _, body_sym = _invoke_site(
            srv, "GET", "/api/replay/download?format=html", headers={"X-CNS-Scopes": "public"}
        )
        assert st_sym == 200
        sym_txt = body_sym.decode("utf-8")
        for tok in ("S1-PUB", "S2-SIDECAR-LP", "SidecarLocalPrivCard"):
            assert tok not in sym_txt, f"symlink sidecar replay leaked {tok}"
    finally:
        srv.server_close()


def test_p1_r13_2_governance_flight_recorder_and_chat_enforce_viewer_scopes(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)

    # 1. Governance decisions
    cns_mandates.register_decision(
        repo,
        "DEC-PUB-1",
        title="PUBLIC_OK_DECISION",
        epic="EPIC_001_PUB",
        blocked_cards=["EPIC_001_PUB/S1-PUB"],
        summary="Public decision summary",
    )
    cns_mandates.register_decision(
        repo,
        "DEC-LP-1",
        title="SECRET_PRIV_DECISION",
        epic="EPIC_003_LPE",
        blocked_cards=["EPIC_001_PUB/S2-SIDECAR-LP"],
        summary="Private decision for S2-SIDECAR-LP",
    )
    cns_mandates.register_decision(
        repo,
        "DEC-MNT-1",
        title="SECRET_MNT_DECISION",
        epic="EPIC_006_MNT",
        blocked_cards=["S1-MNT"],
        summary="Vault mount decision",
    )

    # 2. Flight recorder events
    cns_mandates.append_flight_recorder(
        repo,
        event_type="dispatch",
        summary="FLIGHT_PUB_OK dispatched",
        actor="tester",
        card_id="EPIC_001_PUB/S1-PUB",
    )
    cns_mandates.append_flight_recorder(
        repo,
        event_type="dispatch",
        summary="FLIGHT_LP_SECRET dispatched",
        actor="tester",
        card_id="EPIC_001_PUB/S2-SIDECAR-LP",
    )
    cns_mandates.append_flight_recorder(
        repo,
        event_type="dispatch",
        summary="FLIGHT_MNT_SECRET dispatched",
        actor="tester",
        card_id="EPIC_006_MNT/S1-MNT",
    )

    # 3. Chat archive (.cns-chat/)
    archive = cns_chat_store.ChatArchive(repo)
    archive.append_turn(
        user_text="Status on SECRET_LP_CHAT_MSG and EPIC_003_LPE",
        assistant_text="Acknowledged local_private context SECRET_LP_CHAT_MSG",
        provider="local",
    )
    archive.append_turn(
        user_text="Status on SECRET_MNT_CHAT_MSG and EPIC_006_MNT",
        assistant_text="Acknowledged vault mount context SECRET_MNT_CHAT_MSG",
        provider="local",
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
        # Invalid scope token returns 400 on all four routes.
        for path in ("/api/governance/state", "/api/flight-recorder", "/api/chat/state", "/api/chat/search?q=SECRET"):
            st_bad, bad_hdrs, _ = _invoke_site(srv, "GET", path, headers={"X-CNS-Scopes": "bogus:scope"})
            assert st_bad == 400, f"{path} should return 400 on invalid scope"
            _assert_vary_has_scopes(bad_hdrs)

        # GET /api/governance/state
        for hdr, must_have, must_not in (
            (
                "public",
                ("PUBLIC_OK_DECISION",),
                (
                    "SECRET_PRIV_DECISION",
                    "EPIC_003_LPE",
                    "S2-SIDECAR-LP",
                    "SECRET_MNT_DECISION",
                    "EPIC_006_MNT",
                    "S1-MNT",
                ),
            ),
            (
                "public,repo_private,local_private",
                ("PUBLIC_OK_DECISION", "SECRET_PRIV_DECISION", "EPIC_003_LPE"),
                ("SECRET_MNT_DECISION", "EPIC_006_MNT", "S1-MNT"),
            ),
            (
                "public,repo_private,local_private,mount:vault",
                ("PUBLIC_OK_DECISION", "SECRET_PRIV_DECISION", "SECRET_MNT_DECISION", "EPIC_006_MNT"),
                (),
            ),
        ):
            st, resp_hdrs, body = _invoke_site(srv, "GET", "/api/governance/state", headers={"X-CNS-Scopes": hdr})
            assert st == 200
            _assert_vary_has_scopes(resp_hdrs)
            txt = body.decode("utf-8")
            for tok in must_not:
                assert tok not in txt, f"{hdr} /api/governance/state leaked {tok}"
            for tok in must_have:
                assert tok in txt, f"{hdr} /api/governance/state missing {tok}"

        # GET /api/flight-recorder
        for hdr, must_have, must_not in (
            (
                "public",
                ("FLIGHT_PUB_OK",),
                ("S2-SIDECAR-LP", "FLIGHT_LP_SECRET", "EPIC_006_MNT", "S1-MNT", "FLIGHT_MNT_SECRET"),
            ),
            (
                "public,repo_private,local_private",
                ("FLIGHT_PUB_OK", "FLIGHT_LP_SECRET"),
                ("EPIC_006_MNT", "S1-MNT", "FLIGHT_MNT_SECRET"),
            ),
            (
                "public,repo_private,local_private,mount:vault",
                ("FLIGHT_PUB_OK", "FLIGHT_LP_SECRET", "FLIGHT_MNT_SECRET"),
                (),
            ),
        ):
            st, resp_hdrs, body = _invoke_site(srv, "GET", "/api/flight-recorder", headers={"X-CNS-Scopes": hdr})
            assert st == 200
            _assert_vary_has_scopes(resp_hdrs)
            txt = body.decode("utf-8")
            for tok in must_not:
                assert tok not in txt, f"{hdr} /api/flight-recorder leaked {tok}"
            for tok in must_have:
                assert tok in txt, f"{hdr} /api/flight-recorder missing {tok}"

        # GET /api/chat/state & GET /api/chat/search
        for hdr in ("public", "public,repo_private"):
            st_c, hdrs_c, body_c = _invoke_site(srv, "GET", "/api/chat/state", headers={"X-CNS-Scopes": hdr})
            assert st_c == 200
            _assert_vary_has_scopes(hdrs_c)
            chat_st = json.loads(body_c.decode("utf-8"))
            assert chat_st.get("redacted") is True
            assert chat_st.get("messages") == []
            for tok in ("SECRET_LP_CHAT_MSG", "EPIC_003_LPE", "SECRET_MNT_CHAT_MSG", "EPIC_006_MNT"):
                assert tok not in body_c.decode("utf-8"), f"{hdr} /api/chat/state leaked {tok}"

            st_s, hdrs_s, body_s = _invoke_site(
                srv, "GET", "/api/chat/search?q=SECRET", headers={"X-CNS-Scopes": hdr}
            )
            assert st_s == 200
            _assert_vary_has_scopes(hdrs_s)
            chat_sr = json.loads(body_s.decode("utf-8"))
            assert chat_sr.get("redacted") is True
            assert chat_sr.get("hits") == []
            for tok in ("SECRET_LP_CHAT_MSG", "EPIC_003_LPE", "SECRET_MNT_CHAT_MSG", "EPIC_006_MNT"):
                assert tok not in body_s.decode("utf-8"), f"{hdr} /api/chat/search leaked {tok}"

        # With local_private (no mount:vault): LP chat visible, mount:vault mentions filtered out.
        st_lp, hdrs_lp, body_lp = _invoke_site(
            srv, "GET", "/api/chat/state", headers={"X-CNS-Scopes": "public,repo_private,local_private"}
        )
        assert st_lp == 200
        _assert_vary_has_scopes(hdrs_lp)
        lp_txt = body_lp.decode("utf-8")
        assert "SECRET_LP_CHAT_MSG" in lp_txt
        assert "SECRET_MNT_CHAT_MSG" not in lp_txt
        assert "EPIC_006_MNT" not in lp_txt

        st_lps, hdrs_lps, body_lps = _invoke_site(
            srv, "GET", "/api/chat/search?q=SECRET", headers={"X-CNS-Scopes": "public,repo_private,local_private"}
        )
        assert st_lps == 200
        _assert_vary_has_scopes(hdrs_lps)
        lps_txt = body_lps.decode("utf-8")
        assert "SECRET_LP_CHAT_MSG" in lps_txt
        assert "SECRET_MNT_CHAT_MSG" not in lps_txt
        assert "EPIC_006_MNT" not in lps_txt

        # With full scopes including mount:vault: all visible.
        st_all, hdrs_all, body_all = _invoke_site(
            srv,
            "GET",
            "/api/chat/state",
            headers={"X-CNS-Scopes": "public,repo_private,local_private,mount:vault"},
        )
        assert st_all == 200
        _assert_vary_has_scopes(hdrs_all)
        all_txt = body_all.decode("utf-8")
        assert "SECRET_LP_CHAT_MSG" in all_txt
        assert "SECRET_MNT_CHAT_MSG" in all_txt
    finally:
        srv.server_close()
