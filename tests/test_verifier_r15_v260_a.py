"""Regression tests for Verifier Round-15 findings (P1-R15-1 site slice & P1-R15-2 all 3 helpers)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import autopilot as autopilot_mod  # noqa: E402
import cns_autopilot_kernel  # noqa: E402
import cns_reflex  # noqa: E402
import cns_site  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import epic as epic_mod  # noqa: E402
import knowledge as knowledge_mod  # noqa: E402
from test_verifier_r9_v260_a import _invoke_site, _write_card, _write_epic  # noqa: E402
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


def _vault_viewer() -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext.create(
        viewer_id="pub-vault",
        visible=frozenset({"public", "mount:vault"}),
    )


def _setup_card_sidecars(repo: Path) -> None:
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


def test_p1_r15_1_public_anchored_private_records_hidden_from_vault_and_public(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    _setup_card_sidecars(repo)

    # 1. is_private=True skill observation + admitted skill anchored to PUBLIC epic/card
    obs_lp_pub = cns_skills.record_observation(
        repo,
        "SECRET_LP_SKILL_ON_PUB_CARD steps",
        name="lp-on-pub-skill",
        epic_id="EPIC_001_PUB",
        source_card_uid="EPIC_001_PUB/S1-PUB",
        is_private=True,
    )
    obs_lp_pub_id = obs_lp_pub["observation_id"]
    adm_lp_pub = cns_skills.admit_skill(
        repo,
        obs_lp_pub_id,
        verify_receipt_ok=True,
        bakeoff_delta=0.2,
        human_approved=True,
        local_only=True,
    )
    sk_lp_pub_id = adm_lp_pub["skill_id"]

    # 2. Control: is_private=True skill anchored to mount:vault epic/card & sidecar mount:vault card
    obs_mnt = cns_skills.record_observation(
        repo,
        "MNT_VAULT_SKILL_OK steps",
        name="mnt-vault-skill",
        epic_id="EPIC_006_MNT",
        source_card_uid="EPIC_006_MNT/S1-MNT",
        is_private=True,
    )
    adm_mnt = cns_skills.admit_skill(
        repo,
        obs_mnt["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=0.2,
        human_approved=True,
        local_only=True,
    )
    sk_mnt_id = adm_mnt["skill_id"]

    obs_sc = cns_skills.record_observation(
        repo,
        "SC_VAULT_SKILL_OK steps",
        name="sc-vault-skill",
        epic_id="EPIC_001_PUB",
        source_card_uid="EPIC_001_PUB/S2-SC",
        is_private=True,
    )
    obs_sc_id = obs_sc["observation_id"]

    # 3. ResultsLedger: is_private=True anchored to PUBLIC epic/card vs mount:vault epic/card
    ledger_obj = cns_autopilot_kernel.ResultsLedger(repo)
    ledger_obj.record_outcome(
        "win",
        epic_id="EPIC_001_PUB",
        card_id="S1-PUB",
        card_uid="EPIC_001_PUB/S1-PUB",
        reason="SECRET_LP_LEDGER_ON_PUB_CARD",
        is_private=True,
    )
    ledger_obj.record_outcome(
        "win",
        epic_id="EPIC_006_MNT",
        card_id="S1-MNT",
        card_uid="EPIC_006_MNT/S1-MNT",
        reason="MNT_LEDGER_VISIBLE_TO_VAULT",
        is_private=True,
    )

    # 4. Reflex state with private=True event anchored to PUBLIC epic vs mount:vault sidecar card
    reflex_path = repo / ".cns-local" / "reflex_state.json"
    reflex_path.parent.mkdir(parents=True, exist_ok=True)
    reflex_state = {
        "schema_version": cns_reflex.REFLEX_SCHEMA_VERSION,
        "updated_at": 1700000000.0,
        "updated_iso": "2026-12-19T00:00:00Z",
        "card_hops": {
            "EPIC_001_PUB/S1-PUB": 1,
        },
        "hop_counts": {
            "wake_on:board:msg-lp": 1,
            "wake_on:card:EPIC_001_PUB/S2-SC": 2,
            "wake_on:card:EPIC_001_PUB/S1-PUB": 1,
        },
        "last_fired_at": {
            "r1::board:msg-lp": 1700000001.0,
            "r1::card:EPIC_001_PUB/S2-SC": 1700000002.0,
            "r1::card:EPIC_001_PUB/S1-PUB": 1700000000.0,
        },
        "dedup_history": [
            {
                "fingerprint": "fp-pub",
                "epic_id": "EPIC_001_PUB",
                "target_key": "card:EPIC_001_PUB/S1-PUB",
                "hop_key": "wake_on:card:EPIC_001_PUB/S1-PUB",
                "summary": "PUBLIC_RFX_OK",
            },
            {
                "fingerprint": "fp-lp-pub",
                "epic_id": "EPIC_001_PUB",
                "private": True,
                "summary": "SECRET_LP_BOARD_ON_PUB_EPIC",
                "target_key": "board:msg-lp",
                "hop_key": "wake_on:board:msg-lp",
            },
            {
                "fingerprint": "fp-sc-priv",
                "private": True,
                "summary": "VAULT_RFX_SC_OK",
                "target_key": "card:EPIC_001_PUB/S2-SC",
                "hop_key": "wake_on:card:EPIC_001_PUB/S2-SC",
            },
        ],
        "wake_timestamps": [],
        "counters": {},
    }
    reflex_path.write_text(json.dumps(reflex_state), encoding="utf-8")
    os.chmod(reflex_path, 0o600)

    # Direct helper check: metadata.is_private on public epic + fail-closed when isolated_anchors omitted
    pe, pr, p_uids, p_cids = cns_site._collect_autopilot_private_scope(repo, epic_mod, viewer=_vault_viewer())
    assert cns_site._is_autopilot_record_private(
        {"epic_id": "EPIC_001_PUB", "metadata": {"is_private": True}},
        pe,
        pr,
        p_uids,
        p_cids,
        viewer=_vault_viewer(),
    ) is True
    assert cns_site._is_autopilot_record_private(
        {"epic_id": "EPIC_006_MNT", "source_card_uid": "EPIC_006_MNT/S1-MNT", "is_private": True},
        pe,
        pr,
        p_uids,
        p_cids,
        viewer=_vault_viewer(),
        isolated_anchors=None,
    ) is True

    # Direct _filter_reflex_status_for_viewer check with non-public anchor rule
    pe2, pr2, p_uids2, p_cids2, iso_v = cns_site._collect_autopilot_scope_index(
        repo, epic_mod, viewer=_vault_viewer()
    )
    filtered_rfx = cns_site._filter_reflex_status_for_viewer(
        {
            "recent_events": list(reflex_state["dedup_history"]),
            "hop_counts": dict(reflex_state["hop_counts"]),
            "last_fired_at": dict(reflex_state["last_fired_at"]),
            "dedup_history_count": 3,
        },
        pe2,
        pr2,
        p_uids2,
        p_cids2,
        viewer=_vault_viewer(),
        check_is_private_flag=False,
        isolated_anchors=iso_v,
    )
    rfx_dump = json.dumps(filtered_rfx)
    assert "SECRET_LP_BOARD_ON_PUB_EPIC" not in rfx_dump
    assert "msg-lp" not in rfx_dump
    assert "PUBLIC_RFX_OK" in rfx_dump
    assert "VAULT_RFX_SC_OK" in rfx_dump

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
        # public viewer: hides everything private/vault
        st, _, body = _invoke_site(srv, "GET", "/api/autopilot/status", headers={"X-CNS-Scopes": "public"})
        assert st == 200
        raw_pub = body.decode("utf-8")
        for forbidden in (
            "SECRET_LP_SKILL_ON_PUB_CARD",
            obs_lp_pub_id,
            sk_lp_pub_id,
            "SECRET_LP_LEDGER_ON_PUB_CARD",
            "SECRET_LP_BOARD_ON_PUB_EPIC",
            "msg-lp",
            "MNT_VAULT_SKILL_OK",
            sk_mnt_id,
            "SC_VAULT_SKILL_OK",
            obs_sc_id,
            "MNT_LEDGER_VISIBLE_TO_VAULT",
            "VAULT_RFX_SC_OK",
        ):
            assert forbidden not in raw_pub, f"public leaked {forbidden!r}"
        assert "PUBLIC_RFX_OK" in raw_pub

        # public,mount:vault viewer: hides public-anchored is_private=True/private=True, retains mount:vault-anchored
        st, _, body = _invoke_site(
            srv, "GET", "/api/autopilot/status", headers={"X-CNS-Scopes": "public,mount:vault"}
        )
        assert st == 200
        raw_vlt = body.decode("utf-8")
        vlt_data = json.loads(raw_vlt)
        for forbidden in (
            "SECRET_LP_SKILL_ON_PUB_CARD",
            obs_lp_pub_id,
            sk_lp_pub_id,
            "SECRET_LP_LEDGER_ON_PUB_CARD",
            "SECRET_LP_BOARD_ON_PUB_EPIC",
            "msg-lp",
        ):
            assert forbidden not in raw_vlt, f"public,mount:vault leaked {forbidden!r}"
        assert any(
            s.get("skill_id") == sk_mnt_id for s in (vlt_data["skills"].get("admitted_skills") or [])
        )
        assert any(
            o.get("observation_id") == obs_sc_id for o in (vlt_data["skills"].get("observations") or [])
        )
        assert any(
            "MNT_LEDGER_VISIBLE_TO_VAULT" in str(e.get("reason") or e.get("summary") or "")
            for e in (vlt_data["ledger"].get("recent") or [])
        )
        assert "VAULT_RFX_SC_OK" in json.dumps(vlt_data["reflex"])
        assert "PUBLIC_RFX_OK" in json.dumps(vlt_data["reflex"])

        # public,repo_private,local_private viewer: retains LP-on-pub, hides mount:vault
        st, _, body = _invoke_site(
            srv,
            "GET",
            "/api/autopilot/status",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st == 200
        raw_lp = body.decode("utf-8")
        for forbidden in (
            "MNT_VAULT_SKILL_OK",
            sk_mnt_id,
            "SC_VAULT_SKILL_OK",
            obs_sc_id,
            "MNT_LEDGER_VISIBLE_TO_VAULT",
            "VAULT_RFX_SC_OK",
        ):
            assert forbidden not in raw_lp, f"local_private leaked {forbidden!r}"
        assert "SECRET_LP_SKILL_ON_PUB_CARD" in raw_lp
        assert "SECRET_LP_LEDGER_ON_PUB_CARD" in raw_lp
        assert "SECRET_LP_BOARD_ON_PUB_EPIC" in raw_lp
    finally:
        srv.server_close()


@pytest.mark.parametrize("sidecar_dir", [".cns-local", ".eos-local"])
@pytest.mark.parametrize(
    "sidecar_key",
    [
        "specs/EPIC_004_PB2/_cns/EPIC.md",
        "specs/EPIC_004_PB2/_eos/EPIC.md",
        "specs/EPIC_004_PB2",
    ],
)
@pytest.mark.parametrize("target_scope", ["mount:vault", "local_private"])
def test_p1_r15_2_epic_sidecar_scope_narrows_coverage_snapshot_and_quarantine(
    tmp_path: Path,
    sidecar_dir: str,
    sidecar_key: str,
    target_scope: str,
) -> None:
    repo = _make_r10_repo(tmp_path)
    pb2_ep = repo / "specs" / "EPIC_004_PB2"
    _write_epic(pb2_ep, "EPIC_004_PB2")
    _write_card(
        pb2_ep,
        "S1-PUB2",
        "Pub2Card",
        status="done",
        body="PB2_SENTINEL",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = _lp_only_viewer()
    v_vault = _vault_viewer()
    v_all = _all_vault_viewer()

    # Monotonic narrowing check: put target_scope in sidecar_dir and "public" in the other dotdir
    other_dir = ".eos-local" if sidecar_dir == ".cns-local" else ".cns-local"
    (repo / sidecar_dir).mkdir(parents=True, exist_ok=True)
    (repo / other_dir).mkdir(parents=True, exist_ok=True)
    if sidecar_dir == ".cns-local" and sidecar_key == "specs/EPIC_004_PB2/_cns/EPIC.md":
        store = cns_storage_git.GitPlainStore(repo)
        ep_md_bytes = (pb2_ep / "_cns" / "EPIC.md").read_bytes()
        ref = cns_storage.ObjRef(
            backend="git_plain", mount="default", logical_key="specs/EPIC_004_PB2/_cns/EPIC.md"
        )
        store.write_cas(
            ref,
            ep_md_bytes,
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=target_scope,
        )
    else:
        (repo / sidecar_dir / "storage_scopes_default.json").write_text(
            json.dumps({"version": 1, "scopes": {sidecar_key: target_scope}}),
            encoding="utf-8",
        )
    (repo / other_dir / "storage_scopes_default.json").write_text(
        json.dumps({"version": 1, "scopes": {sidecar_key: "public"}}),
        encoding="utf-8",
    )

    # 1. knowledge.compute_provenance_coverage (exclude_private=True, viewer=None)
    cov_excl = json.dumps(knowledge_mod.compute_provenance_coverage(repo, exclude_private=True))
    assert "EPIC_004_PB2" not in cov_excl
    assert "S1-PUB2" not in cov_excl

    # 2. knowledge.compute_provenance_coverage across viewers
    for viewer, expect_visible in (
        (v_pub, False),
        (v_lp, target_scope == "local_private"),
        (v_vault, target_scope == "mount:vault"),
        (v_all, True),
    ):
        cov_txt = json.dumps(
            knowledge_mod.compute_provenance_coverage(repo, exclude_private=False, viewer=viewer)
        )
        assert ("EPIC_004_PB2" in cov_txt) is expect_visible, (sidecar_dir, sidecar_key, target_scope, viewer.viewer_id)
        assert ("S1-PUB2" in cov_txt) is expect_visible

    # 3. GET /api/snapshot.json (knowledge.coverage)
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
        for hdr_scopes, expect_visible in (
            ("public", False),
            ("public,repo_private,local_private", target_scope == "local_private"),
            ("public,mount:vault", target_scope == "mount:vault"),
        ):
            st, _, body = _invoke_site(
                srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": hdr_scopes}
            )
            assert st == 200
            snap = json.loads(body.decode("utf-8"))
            snap_cov = json.dumps((snap.get("knowledge") or {}).get("coverage") or {})
            assert ("EPIC_004_PB2" in snap_cov) is expect_visible
            assert ("S1-PUB2" in snap_cov) is expect_visible
    finally:
        srv.server_close()

    # 4. cns_site._filter_quarantined_cards_for_viewer and autopilot._filter_quarantined_cards_for_viewer
    cand_uids = ["EPIC_004_PB2/S1-PUB2", "EPIC_001_PUB/S1-PUB"]
    for viewer, expect_pb2 in (
        (v_pub, False),
        (v_lp, target_scope == "local_private"),
        (v_vault, target_scope == "mount:vault"),
        (v_all, True),
    ):
        expected = ["EPIC_004_PB2/S1-PUB2", "EPIC_001_PUB/S1-PUB"] if expect_pb2 else ["EPIC_001_PUB/S1-PUB"]
        got_site = cns_site._filter_quarantined_cards_for_viewer(
            repo, cand_uids, viewer=viewer, exclude_private=False, epic_mod=epic_mod
        )
        got_ap = autopilot_mod._filter_quarantined_cards_for_viewer(
            repo, cand_uids, viewer=viewer, exclude_private=False
        )
        assert got_site == expected, (sidecar_dir, sidecar_key, target_scope, viewer.viewer_id, got_site)
        assert got_ap == expected, (sidecar_dir, sidecar_key, target_scope, viewer.viewer_id, got_ap)


def test_p1_r15_2_fail_closed_corrupt_symlink_and_storage_error(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    pb2_ep = repo / "specs" / "EPIC_004_PB2"
    _write_epic(pb2_ep, "EPIC_004_PB2")
    _write_card(pb2_ep, "S1-PUB2", "Pub2Card", status="done", body="PB2_SENTINEL")
    v_pub = cns_storage.ViewerContext.public_only()
    cand_uids = ["EPIC_004_PB2/S1-PUB2", "EPIC_001_PUB/S1-PUB"]

    # Corrupt sidecar JSON
    cns_dir = repo / ".cns-local"
    cns_dir.mkdir(parents=True, exist_ok=True)
    sc_p = cns_dir / "storage_scopes_default.json"
    sc_p.write_text("{corrupt", encoding="utf-8")
    assert cns_site._filter_quarantined_cards_for_viewer(repo, cand_uids, viewer=v_pub, epic_mod=epic_mod) == []
    assert autopilot_mod._filter_quarantined_cards_for_viewer(repo, cand_uids, viewer=v_pub) == []
    cov_bad = knowledge_mod.compute_provenance_coverage(repo, exclude_private=False, viewer=v_pub)
    assert "EPIC_004_PB2" not in json.dumps(cov_bad)

    # Symlinked sidecar JSON
    target_json = tmp_path / "external_scopes.json"
    target_json.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")
    sc_p.unlink()
    os.symlink(str(target_json), str(sc_p))
    assert cns_site._filter_quarantined_cards_for_viewer(repo, cand_uids, viewer=v_pub, epic_mod=epic_mod) == []
    assert autopilot_mod._filter_quarantined_cards_for_viewer(repo, cand_uids, viewer=v_pub) == []
    cov_sym = knowledge_mod.compute_provenance_coverage(repo, exclude_private=False, viewer=v_pub)
    assert "EPIC_004_PB2" not in json.dumps(cov_sym)

    # Symlinked EPIC.md in cns_site._filter_quarantined_cards_for_viewer
    sc_p.unlink()
    sc_p.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")
    ep_md = pb2_ep / "_cns" / "EPIC.md"
    ext_ep_md = tmp_path / "ext_epic.md"
    ext_ep_md.write_bytes(ep_md.read_bytes())
    ep_md.unlink()
    os.symlink(str(ext_ep_md), str(ep_md))
    assert cns_site._filter_quarantined_cards_for_viewer(repo, cand_uids, viewer=v_pub, epic_mod=epic_mod) == [
        "EPIC_001_PUB/S1-PUB"
    ]

    # StorageError in load_cards fails closed
    with patch.object(epic_mod, "load_cards", side_effect=cns_storage.StorageError("boom")):
        assert cns_site._filter_quarantined_cards_for_viewer(repo, cand_uids, viewer=v_pub, epic_mod=epic_mod) == []
        assert autopilot_mod._filter_quarantined_cards_for_viewer(repo, cand_uids, viewer=v_pub) == []
