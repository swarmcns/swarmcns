"""Regression tests for Verifier Round-12 findings (batch A: P0-R12-1 & P1-R12-1 item 2)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_autopilot_kernel  # noqa: E402
import cns_board  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402
from test_verifier_r9_v260_a import _invoke_site  # noqa: E402
from test_verifier_r10_v260_a import _make_r10_repo  # noqa: E402


def _seed_r12_board_messages(repo: Path) -> None:
    cns_board.post_message(
        repo,
        from_agent="tester",
        to="@all",
        message="TOK_BOARD_PUB public progress update",
        epic="EPIC_001_PUB",
        card="S1-PUB",
        kind="note",
    )
    cns_board.post_message(
        repo,
        from_agent="tester",
        to="@all",
        message="TOK_BOARD_SC_LP sidecar local_private note",
        epic="EPIC_001_PUB",
        card="S2-SIDECAR-LP",
        kind="note",
    )
    cns_board.post_message(
        repo,
        from_agent="tester",
        to="@all",
        message="TOK_BOARD_SC_MNT sidecar mount vault note",
        epic="EPIC_001_PUB",
        card="S2-SC",
        kind="note",
    )
    cns_board.post_message(
        repo,
        from_agent="tester",
        to="@all",
        message="TOK_BOARD_MNT isolated mount epic note",
        epic="EPIC_006_MNT",
        card="S1-MNT",
        kind="note",
    )


def _seed_r12_autopilot_status_entries(repo: Path) -> None:
    # Entry 1: sidecar local_private only (verifies append_autopilot_status_entry tags is_private=True)
    e_lp = cns_autopilot_kernel.append_autopilot_status_entry(
        repo,
        {
            "epic_id": "EPIC_001_PUB",
            "state": "paused_awaiting_human",
            "escalation_tier": 2,
            "what_succeeded": ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP"],
            "blockers": [
                {
                    "card_uid": "EPIC_001_PUB/S2-SIDECAR-LP",
                    "kind": "quarantine",
                    "reason": "SECRET_LP_REASON",
                }
            ],
            "budget": {"spend_band": "green", "spent_usd_24h": 0.5, "cap_usd_24h": 10.0},
        },
    )
    assert e_lp["is_private"] is True, "append_autopilot_status_entry must tag sidecar local_private entry private"

    # Entry 2: sidecar mount:vault only (verifies append_autopilot_status_entry tags is_private=True)
    e_sc = cns_autopilot_kernel.append_autopilot_status_entry(
        repo,
        {
            "epic_id": "EPIC_001_PUB",
            "state": "paused_awaiting_human",
            "escalation_tier": 2,
            "what_succeeded": ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SC"],
            "blockers": [
                {
                    "card_uid": "EPIC_001_PUB/S2-SC",
                    "kind": "quarantine",
                    "reason": "SECRET_VAULT_REASON",
                }
            ],
            "budget": {"spend_band": "green", "spent_usd_24h": 0.75, "cap_usd_24h": 10.0},
        },
    )
    assert e_sc["is_private"] is True, "append_autopilot_status_entry must tag sidecar mount:vault entry private"

    # Entry 3: simulate a legacy/pre-existing entry on disk with is_private=False referencing public + sidecar LP + mount:vault
    log_path = cns_autopilot_kernel.autopilot_status_log_path(repo)
    legacy_row = {
        "schema_version": 1,
        "seq": 3,
        "ts_utc": "2026-12-19T12:00:00Z",
        "ts_epoch": 1797681600.0,
        "trigger": "manual",
        "run_id": "legacy-r12",
        "epic_id": "EPIC_001_PUB",
        "state": "paused_awaiting_human",
        "escalation_tier": 2,
        "runner": "synthetic",
        "profile": "basic",
        "progress": {
            "cards_completed_session": 3,
            "cards_completed_since_last_report": 1,
            "cards_in_progress": 0,
            "cards_held_blocked": 3,
            "cards_remaining_ready": 1,
            "waves_executed": 1,
            "wave_current": 1,
        },
        "budget": {
            "spend_band": "green",
            "spent_usd_24h": 1.0,
            "cap_usd_24h": 10.0,
            "session_cost_usd": 0.2,
            "session_cap_usd": 5.0,
            "invocations_last_hour": 1,
            "wall_minutes_last_hour": 1.0,
        },
        "breakers": {
            "kill_switch_active": False,
            "board_paused": False,
            "autopilot_frozen": False,
            "canary_active": False,
            "cooloff_active": False,
            "consecutive_failures": 0,
            "max_consecutive_failures": 3,
            "consecutive_fuse_tripped": False,
            "quarantined_cards": ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S2-SC"],
        },
        "why_stopped": {"code": "quarantined", "summary": "Blocked on EPIC_001_PUB/S2-SC and EPIC_001_PUB/S2-SIDECAR-LP"},
        "what_succeeded": ["EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S2-SC"],
        "blockers": [
            {"card_uid": "EPIC_001_PUB/S1-PUB", "kind": "blocked", "reason": "PUBLIC_OK_REASON"},
            {"card_uid": "EPIC_001_PUB/S2-SIDECAR-LP", "kind": "quarantine", "reason": "SECRET_LP_REASON"},
            {"card_uid": "EPIC_001_PUB/S2-SC", "kind": "quarantine", "reason": "SECRET_VAULT_REASON"},
            {"card_uid": "EPIC_006_MNT/S1-MNT", "kind": "quarantine", "reason": "SECRET_MNT_REASON"},
        ],
        "question_for_human": "Resolve EPIC_001_PUB/S2-SC?",
        "resume_command": "cns dispatch --epic EPIC_001_PUB --multi-wave",
        "is_private": False,
    }
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(legacy_row) + "\n")


def test_p0_r12_1_collect_private_board_scope_sidecar_and_legacy_eos(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(
        viewer_id="lp-no-vault",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )

    sc_none = streams.collect_private_board_scope(repo)
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in sc_none["priv_card_uids"]
    assert "EPIC_001_PUB/S2-SC" in sc_none["priv_card_uids"]
    assert "EPIC_006_MNT" in sc_none["priv_epic_names"]

    sc_pub = streams.collect_private_board_scope(repo, viewer=v_pub)
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in sc_pub["priv_card_uids"]
    assert "EPIC_001_PUB/S2-SC" in sc_pub["priv_card_uids"]
    assert "EPIC_006_MNT" in sc_pub["priv_epic_names"]

    sc_lp = streams.collect_private_board_scope(repo, viewer=v_lp)
    assert "EPIC_001_PUB/S2-SIDECAR-LP" not in sc_lp["priv_card_uids"]
    assert "EPIC_001_PUB/S2-SC" in sc_lp["priv_card_uids"]
    assert "EPIC_006_MNT" in sc_lp["priv_epic_names"]
    assert "EPIC_003_LPE" not in sc_lp["priv_epic_names"]
    assert "EPIC_002_STR" not in sc_lp["priv_epic_names"]

    sc_all = streams.collect_private_board_scope(repo, viewer=v_all)
    assert not sc_all["priv_card_uids"]
    assert not sc_all["priv_epic_names"]

    # Also verify legacy .eos-local/storage_scopes_default.json sidecar fallback.
    cns_sc = repo / ".cns-local" / "storage_scopes_default.json"
    eos_dir = repo / ".eos-local"
    eos_dir.mkdir(parents=True, exist_ok=True)
    (eos_dir / "storage_scopes_default.json").write_text(cns_sc.read_text(encoding="utf-8"), encoding="utf-8")
    cns_sc.rename(repo / ".cns-local" / "storage_scopes_default.json.bak")
    sc_legacy = streams.collect_private_board_scope(repo, viewer=v_pub)
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in sc_legacy["priv_card_uids"]
    assert "EPIC_001_PUB/S2-SC" in sc_legacy["priv_card_uids"]


def test_p0_r12_1_autopilot_report_status_and_snapshot_filter_viewer_scopes(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    _seed_r12_autopilot_status_entries(repo)

    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(
        viewer_id="lp-no-vault",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )

    # Direct kernel calls
    rep_pub = cns_autopilot_kernel.build_autopilot_status_report(
        repo, since="all", history=10, include_markdown=True, viewer=v_pub
    )
    rep_pub_txt = json.dumps(rep_pub)
    for tok in ("S2-SIDECAR-LP", "SECRET_LP_REASON", "S2-SC", "SECRET_VAULT_REASON", "EPIC_006_MNT", "SECRET_MNT_REASON"):
        assert tok not in rep_pub_txt, f"public kernel report leaked {tok}"
    assert "S1-PUB" in rep_pub_txt

    rep_lp = cns_autopilot_kernel.build_autopilot_status_report(
        repo, since="all", history=10, include_markdown=True, viewer=v_lp
    )
    rep_lp_txt = json.dumps(rep_lp)
    for tok in ("S2-SC", "SECRET_VAULT_REASON", "EPIC_006_MNT", "SECRET_MNT_REASON"):
        assert tok not in rep_lp_txt, f"lp-no-vault kernel report leaked {tok}"
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in (rep_lp.get("what_succeeded") or [])
    assert "SECRET_LP_REASON" in rep_lp_txt
    assert "S2-SC" not in str(rep_lp.get("status_markdown") or "")
    assert "SECRET_VAULT_REASON" not in str(rep_lp.get("status_markdown") or "")

    # HTTP surfaces
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=v_all,
    )
    try:
        for hdr, must_have, must_not in (
            (
                "public",
                ("EPIC_001_PUB/S1-PUB", "PUBLIC_OK_REASON"),
                ("S2-SIDECAR-LP", "SECRET_LP_REASON", "S2-SC", "SECRET_VAULT_REASON", "EPIC_006_MNT", "SECRET_MNT_REASON"),
            ),
            (
                "public,repo_private,local_private",
                ("EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP", "SECRET_LP_REASON"),
                ("S2-SC", "SECRET_VAULT_REASON", "EPIC_006_MNT", "SECRET_MNT_REASON"),
            ),
            (
                "public,repo_private,local_private,mount:vault",
                ("EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S2-SC", "SECRET_VAULT_REASON"),
                (),
            ),
        ):
            # 1. /api/snapshot.json
            st, _, body = _invoke_site(srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": hdr})
            assert st == 200
            ap_rep = ((json.loads(body.decode("utf-8")).get("modules") or {}).get("autopilot") or {}).get("reporting") or {}
            ap_txt = json.dumps(ap_rep)
            for tok in must_not:
                assert tok not in ap_txt, f"{hdr} /api/snapshot.json leaked {tok}"
            for tok in must_have:
                assert tok in ap_txt, f"{hdr} /api/snapshot.json missing {tok}"

            # 2. /api/autopilot/status
            st2, _, body2 = _invoke_site(srv, "GET", "/api/autopilot/status", headers={"X-CNS-Scopes": hdr})
            assert st2 == 200
            st_txt = json.dumps(json.loads(body2.decode("utf-8")).get("reporting") or {})
            for tok in must_not:
                assert tok not in st_txt, f"{hdr} /api/autopilot/status leaked {tok}"
            for tok in must_have:
                assert tok in st_txt, f"{hdr} /api/autopilot/status missing {tok}"

            # 3. /api/autopilot/report?include_markdown=1&since=all
            st3, _, body3 = _invoke_site(
                srv,
                "GET",
                "/api/autopilot/report?include_markdown=1&since=all",
                headers={"X-CNS-Scopes": hdr},
            )
            assert st3 == 200
            rep_http = json.loads(body3.decode("utf-8"))
            rep_http_txt = json.dumps(rep_http)
            md_txt = str(rep_http.get("status_markdown") or "")
            for tok in must_not:
                assert tok not in rep_http_txt, f"{hdr} /api/autopilot/report leaked {tok}"
                assert tok not in md_txt, f"{hdr} /api/autopilot/report status_markdown leaked {tok}"
            for tok in must_have:
                assert tok in rep_http_txt, f"{hdr} /api/autopilot/report missing {tok}"
    finally:
        srv.server_close()


def test_p1_r12_1_board_chronology_search_state_and_orchestrator_viewer_filtering(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    _seed_r12_board_messages(repo)

    fake_orch = {
        "ok": True,
        "enabled": True,
        "mode": "advisory",
        "epics_count": 4,
        "recent_adjudications": [
            {"epic": "EPIC_001_PUB", "card": "S1-PUB", "summary": "PUB_ADJ public decision"},
            {"epic": "EPIC_001_PUB", "card": "S2-SIDECAR-LP", "summary": "SECRET_SIDECAR_LP_ADJ"},
            {"epic": "EPIC_001_PUB", "card": "S2-SC", "summary": "SECRET_VAULT_ADJ"},
            {"epic": "EPIC_006_MNT", "card": "S1-MNT", "summary": "SECRET_MNT_EPIC_ADJ"},
        ],
        "recent_skeptic_audits": [],
        "pending_escalations": [],
    }

    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(
        viewer_id="lp-no-vault",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )

    # Direct filter_orchestrator_for_private checks
    orch_pub = json.dumps(streams.filter_orchestrator_for_private(repo, fake_orch, viewer=v_pub))
    assert "PUB_ADJ" in orch_pub
    for tok in ("SECRET_SIDECAR_LP_ADJ", "SECRET_VAULT_ADJ", "SECRET_MNT_EPIC_ADJ", "EPIC_006_MNT", "S2-SC", "S2-SIDECAR-LP"):
        assert tok not in orch_pub, f"public orchestrator leaked {tok}"

    orch_lp = json.dumps(streams.filter_orchestrator_for_private(repo, fake_orch, viewer=v_lp))
    assert "PUB_ADJ" in orch_lp
    assert "SECRET_SIDECAR_LP_ADJ" in orch_lp
    for tok in ("SECRET_VAULT_ADJ", "SECRET_MNT_EPIC_ADJ", "EPIC_006_MNT", "S2-SC"):
        assert tok not in orch_lp, f"lp-no-vault orchestrator leaked {tok}"

    orch_all = json.dumps(streams.filter_orchestrator_for_private(repo, fake_orch, viewer=v_all))
    for tok in ("PUB_ADJ", "SECRET_SIDECAR_LP_ADJ", "SECRET_VAULT_ADJ", "SECRET_MNT_EPIC_ADJ"):
        assert tok in orch_all

    with patch.object(streams._eos_orchestrator, "orchestrator_status", return_value=fake_orch):
        srv = cns_site.create_live_server(
            repo,
            host="127.0.0.1",
            port=0,
            exclude_private=False,
            writable=False,
            epic_mod=epic_mod,
            viewer=v_all,
        )
        try:
            for hdr, must_have_board, must_not_board, must_have_orch, must_not_orch in (
                (
                    "public",
                    ("TOK_BOARD_PUB",),
                    ("TOK_BOARD_SC_LP", "TOK_BOARD_SC_MNT", "TOK_BOARD_MNT", "EPIC_006_MNT", "S1-MNT", "S2-SC", "S2-SIDECAR-LP"),
                    ("PUB_ADJ",),
                    ("SECRET_SIDECAR_LP_ADJ", "SECRET_VAULT_ADJ", "SECRET_MNT_EPIC_ADJ"),
                ),
                (
                    "public,repo_private,local_private",
                    ("TOK_BOARD_PUB", "TOK_BOARD_SC_LP"),
                    ("TOK_BOARD_SC_MNT", "TOK_BOARD_MNT", "EPIC_006_MNT", "S1-MNT", "S2-SC"),
                    ("PUB_ADJ", "SECRET_SIDECAR_LP_ADJ"),
                    ("SECRET_VAULT_ADJ", "SECRET_MNT_EPIC_ADJ"),
                ),
                (
                    "public,repo_private,local_private,mount:vault",
                    ("TOK_BOARD_PUB", "TOK_BOARD_SC_LP", "TOK_BOARD_SC_MNT", "TOK_BOARD_MNT"),
                    (),
                    ("PUB_ADJ", "SECRET_SIDECAR_LP_ADJ", "SECRET_VAULT_ADJ", "SECRET_MNT_EPIC_ADJ"),
                    (),
                ),
            ):
                for route in (
                    "/api/snapshot.json",
                    "/api/state",
                    "/api/board",
                    "/api/chronology",
                    "/api/board/search?q=TOK_BOARD",
                ):
                    st, _, body = _invoke_site(srv, "GET", route, headers={"X-CNS-Scopes": hdr})
                    assert st == 200, f"{route} failed for {hdr}"
                    payload = json.loads(body.decode("utf-8"))
                    txt = json.dumps(payload)
                    for tok in must_not_board:
                        assert tok not in txt, f"{hdr} {route} leaked {tok}"
                    for tok in must_have_board:
                        assert tok in txt, f"{hdr} {route} missing {tok}"
                    if route in ("/api/snapshot.json", "/api/state"):
                        orch_txt = json.dumps(payload.get("orchestrator") or {})
                        for tok in must_not_orch:
                            assert tok not in orch_txt, f"{hdr} {route} orchestrator leaked {tok}"
                        for tok in must_have_orch:
                            assert tok in orch_txt, f"{hdr} {route} orchestrator missing {tok}"
        finally:
            srv.server_close()
