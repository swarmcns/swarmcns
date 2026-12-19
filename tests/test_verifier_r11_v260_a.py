"""Regression tests for Verifier Round-11 findings (batch A: P0-R11-1, P1-R11-1, P1-R11-2 item 1)."""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_autopilot_kernel  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic as epic_mod  # noqa: E402
import hooks as autopilot_hooks  # noqa: E402
import streams  # noqa: E402
from test_verifier_r9_v260_a import (  # noqa: E402
    _init_git_repo,
    _invoke_site,
    _write_card,
    _write_epic,
)
from test_verifier_r10_v260_a import _make_r10_repo, _proof_card_ids  # noqa: E402


def _quarantine_all_r11_cards(repo: Path, viewer: object) -> None:
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    for cid in ("S2-SC", "S2-SIDECAR-LP", "S5-RP-QUAR"):
        cns_autopilot_kernel.record_card_quarantine_failure(
            repo,
            epic_root=pub_ep,
            epic_id="EPIC_001_PUB",
            card_id=cid,
            reason=f"Synthetic quarantine failure for {cid}",
            force_until_human=True,
            viewer=viewer,
        )


def test_p0_r11_1_hooks_site_snapshot_accepts_viewer() -> None:
    sig = inspect.signature(autopilot_hooks.site_snapshot)
    assert "viewer" in sig.parameters
    assert "exclude_private" in sig.parameters


def test_p0_r11_1_quarantined_cards_viewer_matrix_snapshot_status_and_kernel(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )
    _quarantine_all_r11_cards(repo, v_all)

    # Seed a status log entry whose breakers.quarantined_cards holds all 3 UIDs to exercise history/latest filtering.
    all_q = ["EPIC_001_PUB/S2-SC", "EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S5-RP-QUAR"]
    cns_autopilot_kernel.append_autopilot_status_entry(
        repo,
        {
            "epic_id": "EPIC_001_PUB",
            "state": "paused_awaiting_human",
            "escalation_tier": 2,
            "breakers": {"quarantined_cards": list(all_q)},
            "budget": {"spend_band": "green", "spent_usd_24h": 1.25, "cap_usd_24h": 10.0},
        },
    )

    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=v_all,
    )
    cases = [
        (
            "public",
            frozenset({"public"}),
            set(),
            {"EPIC_001_PUB/S2-SC", "EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S5-RP-QUAR"},
            True,
        ),
        (
            "public,repo_private",
            frozenset({"public", "repo_private"}),
            {"EPIC_001_PUB/S5-RP-QUAR"},
            {"EPIC_001_PUB/S2-SC", "EPIC_001_PUB/S2-SIDECAR-LP"},
            True,
        ),
        (
            "public,mount:vault",
            frozenset({"public", "mount:vault"}),
            {"EPIC_001_PUB/S2-SC"},
            {"EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S5-RP-QUAR"},
            True,
        ),
        (
            "public,repo_private,local_private",
            frozenset({"public", "repo_private", "local_private"}),
            {"EPIC_001_PUB/S2-SIDECAR-LP", "EPIC_001_PUB/S5-RP-QUAR"},
            {"EPIC_001_PUB/S2-SC"},
            False,
        ),
    ]
    try:
        for hdr, scopes, must_have, must_not, expect_redacted in cases:
            # 1. GET /api/snapshot.json
            st, _, body = _invoke_site(srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": hdr})
            assert st == 200, f"snapshot failed for {hdr}"
            snap = json.loads(body.decode("utf-8"))
            ap = (snap.get("modules") or {}).get("autopilot") or {}
            q_snap = set(ap.get("quarantined_cards") or [])
            q_rep_brk = set(((ap.get("reporting") or {}).get("breakers") or {}).get("quarantined_cards") or [])
            q_rep_latest = set(
                (((ap.get("reporting") or {}).get("latest") or {}).get("breakers") or {}).get("quarantined_cards") or []
            )
            for label, q_set in (("snap", q_snap), ("rep.breakers", q_rep_brk), ("rep.latest", q_rep_latest)):
                for uid in must_have:
                    assert uid in q_set, f"{hdr} missing {uid} in {label}: {q_set}"
                for uid in must_not:
                    assert uid not in q_set, f"{hdr} leaked {uid} in {label}: {q_set}"
            if expect_redacted:
                assert ap.get("exclude_private") is True, f"{hdr} should redact autopilot module"
                assert "budget" not in ap or (ap.get("budget") or {}).get("redacted") is True
                assert "results_ledger" not in ap or (ap.get("results_ledger") or {}).get("redacted") is True
            else:
                assert ap.get("exclude_private") is False, f"{hdr} should not redact autopilot module"
                assert "budget" in ap and (ap.get("budget") or {}).get("redacted") is not True
                assert "results_ledger" in ap and (ap.get("results_ledger") or {}).get("redacted") is not True

            # 2. GET /api/autopilot/status
            st2, _, body2 = _invoke_site(srv, "GET", "/api/autopilot/status", headers={"X-CNS-Scopes": hdr})
            assert st2 == 200, f"autopilot status failed for {hdr}"
            st_http = json.loads(body2.decode("utf-8"))
            rep_http = st_http.get("reporting") or {}
            q_http_top = set(st_http.get("quarantined_cards") or [])
            q_http_brk = set((rep_http.get("breakers") or {}).get("quarantined_cards") or [])
            q_http_latest = set(((rep_http.get("latest") or {}).get("breakers") or {}).get("quarantined_cards") or [])
            for label, q_set in (("http.top", q_http_top), ("http.breakers", q_http_brk), ("http.latest", q_http_latest)):
                for uid in must_have:
                    assert uid in q_set, f"{hdr} missing {uid} in {label}: {q_set}"
                for uid in must_not:
                    assert uid not in q_set, f"{hdr} leaked {uid} in {label}: {q_set}"
            if expect_redacted:
                assert (rep_http.get("budget") or {}).get("redacted") is True
                assert rep_http.get("status_md_path") == "<local-only>"
            else:
                assert (rep_http.get("budget") or {}).get("redacted") is not True
                assert rep_http.get("status_md_path") != "<local-only>"

            # 2b. GET /api/autopilot/report
            st2r, _, body2r = _invoke_site(srv, "GET", "/api/autopilot/report", headers={"X-CNS-Scopes": hdr})
            assert st2r == 200, f"autopilot report failed for {hdr}"
            rep_only = json.loads(body2r.decode("utf-8"))
            q_ro_brk = set((rep_only.get("breakers") or {}).get("quarantined_cards") or [])
            q_ro_latest = set(((rep_only.get("latest") or {}).get("breakers") or {}).get("quarantined_cards") or [])
            for label, q_set in (("report.breakers", q_ro_brk), ("report.latest", q_ro_latest)):
                for uid in must_have:
                    assert uid in q_set, f"{hdr} missing {uid} in {label}: {q_set}"
                for uid in must_not:
                    assert uid not in q_set, f"{hdr} leaked {uid} in {label}: {q_set}"

            # 3. Direct build_autopilot_status_report (MCP cns_autopilot_report path)
            v_cur = cns_storage.ViewerContext.create(viewer_id=f"test-{hdr}", visible=scopes)
            rep_k = cns_autopilot_kernel.build_autopilot_status_report(
                repo,
                include_markdown=False,
                exclude_private=False,
                viewer=v_cur,
            )
            q_k_brk = set((rep_k.get("breakers") or {}).get("quarantined_cards") or [])
            q_k_hist = set(
                ((rep_k["history"][0] if rep_k.get("history") else {}).get("breakers") or {}).get("quarantined_cards")
                or []
            )
            for label, q_set in (("kernel.breakers", q_k_brk), ("kernel.history[0]", q_k_hist)):
                for uid in must_have:
                    assert uid in q_set, f"{hdr} missing {uid} in {label}: {q_set}"
                for uid in must_not:
                    assert uid not in q_set, f"{hdr} leaked {uid} in {label}: {q_set}"
            if expect_redacted:
                assert rep_k.get("exclude_private") is True
                assert (rep_k.get("budget") or {}).get("redacted") is True
                assert rep_k.get("status_md_path") == "<local-only>"
            else:
                assert rep_k.get("exclude_private") is False
                assert (rep_k.get("budget") or {}).get("redacted") is not True
    finally:
        srv.server_close()


def test_p0_r11_1_card_file_fingerprint_uses_repo_root_and_local_cli_viewer(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    seen_calls: list[dict] = []
    real_read = cns_autopilot_kernel._spi_read_bytes

    def _spy(path_or_ref, *, repo_root=None, store=None, viewer=None):
        seen_calls.append({"repo_root": repo_root, "viewer": viewer})
        return real_read(path_or_ref, repo_root=repo_root, store=store, viewer=viewer)

    with patch.object(cns_autopilot_kernel, "_spi_read_bytes", side_effect=_spy):
        fp = cns_autopilot_kernel._card_file_fingerprint(pub_ep, "S1-PUB", repo_root=repo)
    assert fp["card_sha256"]
    assert len(seen_calls) == 1
    assert Path(seen_calls[0]["repo_root"]).resolve() == repo.resolve()
    assert seen_calls[0]["viewer"] is not None
    assert seen_calls[0]["viewer"].can_see("local_private")

    # Sidecar mount:vault card must fail closed under default local_cli viewer.
    import pytest

    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_autopilot_kernel._card_file_fingerprint(pub_ep, "S2-SC", repo_root=repo)


def test_p1_r11_1_snapshot_sqlite_local_returns_items_and_proof_readiness(tmp_path: Path) -> None:
    repo = tmp_path / "r11_sqlite_repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "r11_sqlite_repo",
        "privacy": {"repo_posture": "private_team"},
        "storage": {"default_backend": "sqlite_local"},
        "streams": [
            {"id": "main_specs", "kind": "epics_dir", "path": "specs", "visibility": "public"},
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})

    sql_store = cns_storage_sqlite.SqliteLocalStore(mount_id="default", repo_root=repo)
    sql_store.write_cas(
        cns_storage.ObjRef(
            backend="sqlite_local",
            mount="default",
            logical_key="specs/EPIC_001_PUB/_cns/EPIC.md",
        ),
        (pub_ep / "_cns" / "EPIC.md").read_text(encoding="utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    sql_store.write_cas(
        cns_storage.ObjRef(
            backend="sqlite_local",
            mount="default",
            logical_key="specs/EPIC_001_PUB/_cns/work/S1-SQL-PUB.md",
        ),
        "---\nid: S1-SQL-PUB\ntitle: SqlitePublicDone\nstage: S1\nstatus: done\nvisibility: public\n---\n\nBody.\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    sql_store.write_cas(
        cns_storage.ObjRef(
            backend="sqlite_local",
            mount="default",
            logical_key="specs/EPIC_001_PUB/_cns/work/S2-SQL-LP.md",
        ),
        "---\nid: S2-SQL-LP\ntitle: SqlitePrivNoFmVis\nstage: S1\nstatus: done\n---\n\nSecret.\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
    )

    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
    )
    try:
        st, _, body = _invoke_site(srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public"})
        assert st == 200
        snap = json.loads(body.decode("utf-8"))
        item_uids = {it.get("uid") for it in (snap.get("items") or []) if isinstance(it, dict)}
        pr_uids = _proof_card_ids(snap)
        assert "EPIC_001_PUB/S1-SQL-PUB" in item_uids
        assert "EPIC_001_PUB/S2-SQL-LP" not in item_uids
        assert "EPIC_001_PUB/S1-SQL-PUB" in pr_uids
        assert "EPIC_001_PUB/S2-SQL-LP" not in pr_uids

        # Authorized local_private viewer sees both SQLite cards in snapshot items
        st_lp, _, body_lp = _invoke_site(
            srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public,local_private"}
        )
        assert st_lp == 200
        snap_lp = json.loads(body_lp.decode("utf-8"))
        item_uids_lp = {it.get("uid") for it in (snap_lp.get("items") or []) if isinstance(it, dict)}
        assert {"EPIC_001_PUB/S1-SQL-PUB", "EPIC_001_PUB/S2-SQL-LP"}.issubset(item_uids_lp)
    finally:
        srv.server_close()


def test_p1_r11_2_chronology_and_orchestrator_viewer_scoping(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)

    # Add card history lines to EPIC_002_STR/S1-STR and EPIC_006_MNT/S1-MNT
    str_card = repo / "specs" / "team" / "EPIC_002_STR" / "_cns" / "work" / "S1-STR.md"
    str_txt = str_card.read_text(encoding="utf-8")
    str_card.write_text(
        str_txt + "\n## History\n\n- 2026-12-18 10:00 ET — status todo -> done (TEAM_RP_HIST)\n",
        encoding="utf-8",
    )
    mnt_card = repo / "specs" / "EPIC_006_MNT" / "_cns" / "work" / "S1-MNT.md"
    assert mnt_card.is_file()
    mnt_txt = mnt_card.read_text(encoding="utf-8")
    mnt_card.write_text(
        mnt_txt + "\n## History\n\n- 2026-12-18 11:00 ET — status todo -> done (VAULT_MNT_HIST)\n",
        encoding="utf-8",
    )

    # Add a local_private board message referencing EPIC_003_LPE
    bdir = repo / ".cns-board"
    bdir.mkdir(parents=True, exist_ok=True)
    msg = {
        "id": "m-lp-1",
        "ts": "2026-12-18T16:00:00Z",
        "kind": "note",
        "epic": "EPIC_003_LPE",
        "card": "S1-LPE",
        "from_agent": "worker",
        "to": "@all",
        "message": "SECRET_LP_BOARD_MSG",
    }
    (bdir / "messages.jsonl").write_text(json.dumps(msg) + "\n", encoding="utf-8")

    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )
    v_rp = cns_storage.ViewerContext.create(
        viewer_id="rp",
        visible=frozenset({"public", "repo_private"}),
    )
    v_mnt = cns_storage.ViewerContext.create(
        viewer_id="mnt",
        visible=frozenset({"public", "mount:vault"}),
    )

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
        # 1. GET /api/chronology with public
        st, _, body = _invoke_site(srv, "GET", "/api/chronology", headers={"X-CNS-Scopes": "public"})
        assert st == 200
        raw_pub = body.decode("utf-8")
        assert "SECRET_LP_BOARD_MSG" not in raw_pub
        assert "EPIC_002_STR/S1-STR" not in raw_pub
        assert "EPIC_006_MNT/S1-MNT" not in raw_pub

        # 2. GET /api/chronology with public,repo_private
        st, _, body = _invoke_site(srv, "GET", "/api/chronology", headers={"X-CNS-Scopes": "public,repo_private"})
        assert st == 200
        ev_rp = json.loads(body.decode("utf-8")).get("events") or []
        uids_rp = {e.get("uid") for e in ev_rp if isinstance(e, dict)}
        raw_rp = body.decode("utf-8")
        assert "EPIC_002_STR/S1-STR" in uids_rp
        assert "SECRET_LP_BOARD_MSG" not in raw_rp
        assert "EPIC_006_MNT/S1-MNT" not in uids_rp

        # 3. GET /api/chronology with public,mount:vault
        st, _, body = _invoke_site(srv, "GET", "/api/chronology", headers={"X-CNS-Scopes": "public,mount:vault"})
        assert st == 200
        ev_mnt = json.loads(body.decode("utf-8")).get("events") or []
        uids_mnt = {e.get("uid") for e in ev_mnt if isinstance(e, dict)}
        raw_mnt = body.decode("utf-8")
        assert "EPIC_006_MNT/S1-MNT" in uids_mnt
        assert "SECRET_LP_BOARD_MSG" not in raw_mnt
        assert "EPIC_002_STR/S1-STR" not in uids_mnt
    finally:
        srv.server_close()

    # 4. Direct streams.collect_chronology(repo, viewer=v_rp)
    chron_rp = streams.collect_chronology(repo, viewer=v_rp, epic_mod=epic_mod, include_board=True)
    chron_rp_raw = json.dumps(chron_rp)
    assert "SECRET_LP_BOARD_MSG" not in chron_rp_raw
    assert any(e.get("uid") == "EPIC_002_STR/S1-STR" for e in chron_rp.get("events") or [])

    # 5. streams.filter_orchestrator_for_private with public,repo_private and public,mount:vault
    orch_in = {
        "ok": True,
        "enabled": True,
        "recent_adjudications": [
            {"epic_id": "EPIC_001_PUB", "card_id": "S1-PUB", "summary": "pub ok"},
            {"epic_id": "EPIC_003_LPE", "card_id": "S1-LPE", "summary": "SECRET_LPE_ADJ"},
        ],
        "recent_skeptic_audits": [],
        "pending_escalations": [],
    }
    for v_cur in (v_rp, v_mnt):
        orch_out = streams.filter_orchestrator_for_private(repo, orch_in, viewer=v_cur)
        raw_o = json.dumps(orch_out)
        assert "SECRET_LPE_ADJ" not in raw_o
        assert "EPIC_003_LPE" not in raw_o
        assert "S1-PUB" in raw_o
