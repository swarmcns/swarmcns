"""Regression tests for Verifier Round-15 finding P1-R15-1 (cns_reflex & cns_mcp)."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_autopilot_kernel  # noqa: E402
import cns_board  # noqa: E402
import cns_mcp  # noqa: E402
import cns_reflex  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
from test_verifier_r12_v260_b import _call_tool, _make_r12_b_repo  # noqa: E402


def _write_reflex_state(repo: Path, state: dict[str, Any]) -> None:
    state_path = repo / ".cns-local" / "reflex_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.chmod(state_path, 0o600)


def test_p1_r15_1_mcp_skills_and_autopilot_hide_public_anchored_private_records(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    ledger = cns_autopilot_kernel.ResultsLedger(repo)

    # Public non-private baseline (visible to all viewers).
    ledger.record_outcome(
        "win",
        epic_id="EPIC_001_PUB",
        card_uid="EPIC_001_PUB/S1-PUB",
        card_id="S1-PUB",
        reason="PUB_LEDGER_VISIBLE",
        is_private=False,
    )
    obs_pub = cns_skills.record_observation(
        repo,
        "PUB_SKILL_VISIBLE",
        name="pub-visible",
        epic_id="EPIC_001_PUB",
        source_card_uid="EPIC_001_PUB/S1-PUB",
        is_private=False,
    )
    cns_skills.admit_skill(
        repo,
        obs_pub["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )

    # Public-anchored is_private=True records (narrowed to local_private; MUST NOT leak to public or mount:vault).
    ledger.record_outcome(
        "win",
        epic_id="EPIC_001_PUB",
        card_uid="EPIC_001_PUB/S1-PUB",
        card_id="S1-PUB",
        reason="SECRET_LP_LEDGER_ON_PUB_CARD",
        is_private=True,
    )
    obs_lp_pub = cns_skills.record_observation(
        repo,
        "SECRET_LP_SKILL_ON_PUB_CARD",
        name="lp-on-pub-card",
        epic_id="EPIC_001_PUB",
        source_card_uid="EPIC_001_PUB/S1-PUB",
        is_private=True,
    )
    cns_skills.admit_skill(
        repo,
        obs_lp_pub["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )

    # Epic-only public-anchored is_private=True record (MUST NOT leak to public or mount:vault).
    ledger.record_outcome(
        "loss",
        epic_id="EPIC_001_PUB",
        card_uid="",
        card_id="",
        reason="SECRET_LP_LEDGER_ON_PUB_EPIC",
        is_private=True,
    )
    cns_skills.record_observation(
        repo,
        "SECRET_LP_SKILL_ON_PUB_EPIC",
        name="lp-on-pub-epic",
        epic_id="EPIC_001_PUB",
        source_card_uid="",
        is_private=True,
    )

    # Mount:vault-anchored is_private=True records (MUST remain visible to public,mount:vault, hidden from public & lp).
    ledger.record_outcome(
        "loss",
        epic_id="EPIC_006_MNT",
        card_uid="EPIC_006_MNT/S1-MNT",
        card_id="S1-MNT",
        reason="MNT_LEDGER_ON_VAULT_CARD",
        is_private=True,
    )
    obs_mnt = cns_skills.record_observation(
        repo,
        "MNT_SKILL_ON_VAULT_CARD",
        name="mnt-on-vault-card",
        epic_id="EPIC_006_MNT",
        source_card_uid="EPIC_006_MNT/S1-MNT",
        is_private=True,
    )
    cns_skills.admit_skill(
        repo,
        obs_mnt["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )
    obs_sc_mnt = cns_skills.record_observation(
        repo,
        "SC_MNT_SKILL_ON_PUB_EPIC_VAULT_CARD",
        name="sc-mnt-on-pub-epic",
        epic_id="EPIC_001_PUB",
        source_card_uid="EPIC_001_PUB/S2-SC",
        is_private=True,
    )
    cns_skills.admit_skill(
        repo,
        obs_sc_mnt["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )

    # 1. public viewer
    srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    for tool in ("cns_autopilot_status", "cns_skills_status"):
        is_err, pay = _call_tool(srv_pub, tool, {"exclude_private": False})
        assert not is_err, pay
        blob = json.dumps(pay)
        for secret in (
            "SECRET_LP_LEDGER_ON_PUB_CARD",
            "SECRET_LP_SKILL_ON_PUB_CARD",
            "SECRET_LP_LEDGER_ON_PUB_EPIC",
            "SECRET_LP_SKILL_ON_PUB_EPIC",
            "MNT_LEDGER_ON_VAULT_CARD",
            "MNT_SKILL_ON_VAULT_CARD",
            "SC_MNT_SKILL_ON_PUB_EPIC_VAULT_CARD",
        ):
            assert secret not in blob, f"public {tool} leaked {secret!r}"
    _, sk_pub = _call_tool(srv_pub, "cns_skills_status", {"exclude_private": False})
    assert "PUB_SKILL_VISIBLE" in json.dumps(sk_pub)
    _, ap_pub = _call_tool(srv_pub, "cns_autopilot_status", {"exclude_private": False})
    assert "PUB_LEDGER_VISIBLE" in json.dumps(ap_pub)

    # 2. public,mount:vault viewer (NO local_private)
    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    is_err_ap, ap_mnt = _call_tool(srv_mnt, "cns_autopilot_status", {"exclude_private": False})
    assert not is_err_ap, ap_mnt
    blob_ap_mnt = json.dumps(ap_mnt)
    assert "PUB_LEDGER_VISIBLE" in blob_ap_mnt
    assert "MNT_LEDGER_ON_VAULT_CARD" in blob_ap_mnt
    for secret in ("SECRET_LP_LEDGER_ON_PUB_CARD", "SECRET_LP_LEDGER_ON_PUB_EPIC"):
        assert secret not in blob_ap_mnt, f"mount:vault cns_autopilot_status leaked {secret!r}"

    is_err_sk, sk_mnt = _call_tool(srv_mnt, "cns_skills_status", {"exclude_private": False})
    assert not is_err_sk, sk_mnt
    blob_sk_mnt = json.dumps(sk_mnt)
    for expected in ("PUB_SKILL_VISIBLE", "MNT_SKILL_ON_VAULT_CARD", "SC_MNT_SKILL_ON_PUB_EPIC_VAULT_CARD"):
        assert expected in blob_sk_mnt, f"mount:vault cns_skills_status missing {expected!r}"
    for secret in ("SECRET_LP_SKILL_ON_PUB_CARD", "SECRET_LP_SKILL_ON_PUB_EPIC"):
        assert secret not in blob_sk_mnt, f"mount:vault cns_skills_status leaked {secret!r}"

    # 3. public,repo_private,local_private viewer sees LP-on-pub but NEVER mount:vault
    srv_lp = cns_mcp.CnsMcpServer(
        repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"]
    )
    _, ap_lp = _call_tool(srv_lp, "cns_autopilot_status", {"exclude_private": False})
    blob_ap_lp = json.dumps(ap_lp)
    assert "SECRET_LP_LEDGER_ON_PUB_CARD" in blob_ap_lp
    assert "SECRET_LP_LEDGER_ON_PUB_EPIC" in blob_ap_lp
    assert "MNT_LEDGER_ON_VAULT_CARD" not in blob_ap_lp

    _, sk_lp = _call_tool(srv_lp, "cns_skills_status", {"exclude_private": False})
    blob_sk_lp = json.dumps(sk_lp)
    assert "SECRET_LP_SKILL_ON_PUB_CARD" in blob_sk_lp
    assert "SECRET_LP_SKILL_ON_PUB_EPIC" in blob_sk_lp
    assert "MNT_SKILL_ON_VAULT_CARD" not in blob_sk_lp
    assert "SC_MNT_SKILL_ON_PUB_EPIC_VAULT_CARD" not in blob_sk_lp


def test_p1_r15_1_reflex_hides_public_anchored_private_dedup_history(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    now_ts = time.time()
    _write_reflex_state(
        repo,
        {
            "schema_version": cns_reflex.REFLEX_SCHEMA_VERSION,
            "updated_at": now_ts,
            "updated_iso": "2026-12-19T14:00:00+00:00",
            "card_hops": {
                "card:EPIC_001_PUB/S1-PUB": 1,
                "card:EPIC_006_MNT/S1-MNT": 2,
                "hop-lp-on-pub-card": 3,
            },
            "hop_counts": {
                "EPIC_001_PUB/S1-PUB": 1,
                "EPIC_006_MNT/S1-MNT": 2,
                "board:msg-lp": 1,
                "hop-lp-on-pub-card": 3,
            },
            "last_fired_at": {
                "card_ready::EPIC_001_PUB/S1-PUB": now_ts - 5.0,
                "card_ready::EPIC_006_MNT/S1-MNT": now_ts - 10.0,
                "board_addressed_message::board:msg-lp": now_ts - 15.0,
                "board_addressed_message::msg-lp": now_ts - 15.0,
                "card_ready::hop-lp-on-pub-card": now_ts - 20.0,
            },
            "wake_timestamps": [now_ts - 5.0],
            "dedup_history": [
                {
                    "fingerprint": "fp-pub",
                    "event_type": "card_ready",
                    "epic_id": "EPIC_001_PUB",
                    "card_id": "S1-PUB",
                    "target_key": "EPIC_001_PUB/S1-PUB",
                    "hop_key": "EPIC_001_PUB/S1-PUB",
                    "card_hop_key": "card:EPIC_001_PUB/S1-PUB",
                    "summary": "PUB_RFX_OK",
                    "private": False,
                    "ts": now_ts - 5.0,
                },
                {
                    "fingerprint": "fp-lp-on-pub-epic",
                    "event_type": "board_addressed_message",
                    "epic_id": "EPIC_001_PUB",
                    "card_id": "",
                    "target_key": "board:msg-lp",
                    "hop_key": "board:msg-lp",
                    "summary": "SECRET_LP_BOARD_ON_PUB_EPIC",
                    "private": True,
                    "ts": now_ts - 15.0,
                },
                {
                    "fingerprint": "fp-lp-on-pub-card",
                    "event_type": "card_ready",
                    "epic_id": "EPIC_001_PUB",
                    "card_id": "S1-PUB",
                    "target_key": "EPIC_001_PUB/S1-PUB",
                    "hop_key": "hop-lp-on-pub-card",
                    "card_hop_key": "card:EPIC_001_PUB/S1-PUB",
                    "summary": "SECRET_LP_CARD_ON_PUB_CARD",
                    "private": True,
                    "ts": now_ts - 20.0,
                },
                {
                    "fingerprint": "fp-mnt",
                    "event_type": "card_ready",
                    "epic_id": "EPIC_006_MNT",
                    "card_id": "S1-MNT",
                    "target_key": "EPIC_006_MNT/S1-MNT",
                    "hop_key": "EPIC_006_MNT/S1-MNT",
                    "card_hop_key": "card:EPIC_006_MNT/S1-MNT",
                    "summary": "MNT_RFX_ALLOWED",
                    "private": True,
                    "ts": now_ts - 10.0,
                },
            ],
            "private_keys": [],
            "counters": {"evaluated": 4},
        },
    )

    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    v_mnt = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:vault"}), viewer_id="mnt")
    v_lp = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private"}), viewer_id="lp"
    )

    # Direct get_reflex_status checks
    st_pub = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_pub)
    blob_pub = json.dumps(st_pub)
    assert "PUB_RFX_OK" in blob_pub
    for secret in ("SECRET_LP_BOARD_ON_PUB_EPIC", "SECRET_LP_CARD_ON_PUB_CARD", "msg-lp", "hop-lp-on-pub-card", "MNT_RFX_ALLOWED"):
        assert secret not in blob_pub, f"get_reflex_status(public) leaked {secret!r}"

    st_mnt = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_mnt)
    blob_mnt = json.dumps(st_mnt)
    assert "PUB_RFX_OK" in blob_mnt
    assert "MNT_RFX_ALLOWED" in blob_mnt
    for secret in ("SECRET_LP_BOARD_ON_PUB_EPIC", "SECRET_LP_CARD_ON_PUB_CARD", "msg-lp", "hop-lp-on-pub-card"):
        assert secret not in blob_mnt, f"get_reflex_status(mount:vault) leaked {secret!r}"

    st_lp = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_lp)
    blob_lp = json.dumps(st_lp)
    assert "SECRET_LP_BOARD_ON_PUB_EPIC" in blob_lp
    assert "SECRET_LP_CARD_ON_PUB_CARD" in blob_lp
    assert "MNT_RFX_ALLOWED" not in blob_lp

    # MCP cns_reflex_status checks
    for scopes, expected, forbidden in (
        (
            ["public"],
            ("PUB_RFX_OK",),
            ("SECRET_LP_BOARD_ON_PUB_EPIC", "SECRET_LP_CARD_ON_PUB_CARD", "msg-lp", "hop-lp-on-pub-card", "MNT_RFX_ALLOWED"),
        ),
        (
            ["public", "mount:vault"],
            ("PUB_RFX_OK", "MNT_RFX_ALLOWED"),
            ("SECRET_LP_BOARD_ON_PUB_EPIC", "SECRET_LP_CARD_ON_PUB_CARD", "msg-lp", "hop-lp-on-pub-card"),
        ),
        (
            ["public", "repo_private", "local_private"],
            ("PUB_RFX_OK", "SECRET_LP_BOARD_ON_PUB_EPIC", "SECRET_LP_CARD_ON_PUB_CARD"),
            ("MNT_RFX_ALLOWED",),
        ),
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
        is_err, pay = _call_tool(srv, "cns_reflex_status", {"exclude_private": False, "include_events": True})
        assert not is_err, pay
        blob = json.dumps(pay)
        for exp in expected:
            assert exp in blob, f"MCP {scopes} missing {exp!r}"
        for sec in forbidden:
            assert sec not in blob, f"MCP {scopes} leaked {sec!r}"


def test_p1_r15_1_board_messages_on_sidecar_cards_reflex_tick_and_status(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)

    msg_pub = cns_board.post_message(
        repo,
        from_agent="coord",
        to="@worker",
        kind="directive",
        message="PUB_BOARD_DIRECTIVE please check",
        epic="EPIC_001_PUB",
        card="S1-PUB",
    )
    msg_sc = cns_board.post_message(
        repo,
        from_agent="coord",
        to="@worker",
        kind="directive",
        message="SECRET_VAULT_BOARD_DIRECTIVE please check",
        epic="EPIC_001_PUB",
        card="S2-SC",
    )
    msg_lp = cns_board.post_message(
        repo,
        from_agent="coord",
        to="@worker",
        kind="directive",
        message="SECRET_LP_BOARD_DIRECTIVE please check",
        epic="EPIC_001_PUB",
        card="S2-SIDECAR-LP",
    )

    id_pub = str(msg_pub["id"])
    id_sc = str(msg_sc["id"])
    id_lp = str(msg_lp["id"])

    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    v_lp = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private"}), viewer_id="lp"
    )
    v_mnt = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:vault"}), viewer_id="mnt")
    v_all = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}), viewer_id="all"
    )

    # Run reflex_tick with vault+lp viewer so all 3 board messages are persisted into reflex_state.json.
    tick = cns_reflex.reflex_tick(repo, dry_run=False, exclude_private=False, viewer=v_all)
    assert tick["ok"] is True

    # Verify _collect_repo_events emitted card_id on board-message events (persisted in dedup_history).
    st_all = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_all)
    by_target = {str(e.get("target_key") or ""): e for e in st_all.get("recent_events") or []}
    assert by_target[id_pub]["card_id"] == "S1-PUB"
    assert by_target[id_sc]["card_id"] == "S2-SC"
    assert by_target[id_lp]["card_id"] == "S2-SIDECAR-LP"

    # Check direct get_reflex_status across all 3 scopes.

    for label, viewer, expected_ids, forbidden_ids, forbidden_cids in (
        ("public", v_pub, (id_pub,), (id_sc, id_lp), ("S2-SC", "S2-SIDECAR-LP")),
        ("local_private", v_lp, (id_pub, id_lp), (id_sc,), ("S2-SC",)),
        ("mount:vault", v_mnt, (id_pub, id_sc), (id_lp,), ("S2-SIDECAR-LP",)),
    ):
        st = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=viewer)
        blob = json.dumps(
            {
                "recent_events": st["recent_events"],
                "hop_counts": st["hop_counts"],
                "card_hops": st["card_hops"],
                "last_fired_at": st["last_fired_at"],
            }
        )
        for eid in expected_ids:
            assert eid in blob, f"get_reflex_status({label}) missing authorized {eid!r}"
        for fid in forbidden_ids:
            assert fid not in blob, f"get_reflex_status({label}) leaked {fid!r}"
            assert f"board:{fid}" not in blob, f"get_reflex_status({label}) leaked board:{fid!r}"
        for fcid in forbidden_cids:
            assert fcid not in blob, f"get_reflex_status({label}) leaked card {fcid!r}"

    # Check MCP cns_reflex_status across all 3 scopes.
    for scopes, expected_ids, forbidden_ids, forbidden_cids in (
        (["public"], (id_pub,), (id_sc, id_lp), ("S2-SC", "S2-SIDECAR-LP")),
        (["public", "repo_private", "local_private"], (id_pub, id_lp), (id_sc,), ("S2-SC",)),
        (["public", "mount:vault"], (id_pub, id_sc), (id_lp,), ("S2-SIDECAR-LP",)),
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
        is_err, pay = _call_tool(srv, "cns_reflex_status", {"exclude_private": False, "include_events": True})
        assert not is_err, pay
        blob = json.dumps(
            {
                "recent_events": pay["recent_events"],
                "hop_counts": pay["hop_counts"],
                "last_fired_at": pay["last_fired_at"],
            }
        )
        for eid in expected_ids:
            assert eid in blob, f"MCP {scopes} missing authorized {eid!r}"
        for fid in forbidden_ids:
            assert fid not in blob, f"MCP {scopes} leaked {fid!r}"
            assert f"board:{fid}" not in blob, f"MCP {scopes} leaked board:{fid!r}"
        for fcid in forbidden_cids:
            assert fcid not in blob, f"MCP {scopes} leaked card {fcid!r}"


def test_p1_r15_1_legacy_board_dedup_entry_without_card_id_still_filtered(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    msg_sc = cns_board.post_message(
        repo,
        from_agent="coord",
        to="@worker",
        kind="directive",
        message="SECRET_LEGACY_VAULT_BOARD",
        epic="EPIC_001_PUB",
        card="S2-SC",
    )
    msg_lp = cns_board.post_message(
        repo,
        from_agent="coord",
        to="@worker",
        kind="directive",
        message="SECRET_LEGACY_LP_BOARD",
        epic="EPIC_001_PUB",
        card="S2-SIDECAR-LP",
    )
    id_sc = str(msg_sc["id"])
    id_lp = str(msg_lp["id"])
    now_ts = time.time()

    # Simulate legacy dedup_history where card_id was empty ("").
    _write_reflex_state(
        repo,
        {
            "schema_version": cns_reflex.REFLEX_SCHEMA_VERSION,
            "updated_at": now_ts,
            "updated_iso": "2026-12-19T14:00:00+00:00",
            "card_hops": {},
            "hop_counts": {f"board:{id_sc}": 1, f"board:{id_lp}": 1},
            "last_fired_at": {
                f"board_addressed_message::{id_sc}": now_ts - 5.0,
                f"board_addressed_message::{id_lp}": now_ts - 6.0,
            },
            "wake_timestamps": [],
            "dedup_history": [
                {
                    "fingerprint": "fp-leg-sc",
                    "event_type": "board_addressed_message",
                    "epic_id": "EPIC_001_PUB",
                    "card_id": "",
                    "target_key": id_sc,
                    "hop_key": f"board:{id_sc}",
                    "card_hop_key": "",
                    "private": False,
                    "ts": now_ts - 5.0,
                },
                {
                    "fingerprint": "fp-leg-lp",
                    "event_type": "board_addressed_message",
                    "epic_id": "EPIC_001_PUB",
                    "card_id": "",
                    "target_key": id_lp,
                    "hop_key": f"board:{id_lp}",
                    "card_hop_key": "",
                    "private": False,
                    "ts": now_ts - 6.0,
                },
            ],
            "private_keys": [],
            "counters": {"evaluated": 2},
        },
    )

    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    v_lp = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private"}), viewer_id="lp"
    )
    v_mnt = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:vault"}), viewer_id="mnt")

    st_pub = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_pub)
    blob_pub = json.dumps(st_pub)
    assert id_sc not in blob_pub and id_lp not in blob_pub

    st_lp = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_lp)
    blob_lp = json.dumps(st_lp)
    assert id_sc not in blob_lp and id_lp in blob_lp

    st_mnt = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_mnt)
    blob_mnt = json.dumps(st_mnt)
    assert id_lp not in blob_mnt and id_sc in blob_mnt


def test_p1_r15_1_mcp_tool_reflex_status_purges_dropped_recent_keys(tmp_path: Path) -> None:
    """Verify _tool_reflex_status purges hop_key/card_hop_key/target_key of dropped recent_events."""
    repo = _make_r12_b_repo(tmp_path)
    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])

    orig_get = cns_reflex.get_reflex_status

    def _fake_get(*args: Any, **kwargs: Any) -> dict[str, Any]:
        base = orig_get(*args, **kwargs)
        base = dict(base)
        base["recent_events"] = [
            {
                "event_type": "board_addressed_message",
                "epic_id": "EPIC_001_PUB",
                "card_id": "",
                "target_key": "board:secret-dropped-msg",
                "hop_key": "opaque-dropped-hop",
                "card_hop_key": "card:opaque-dropped-card-hop",
                "summary": "SECRET_DROPPED_ON_PUB",
                "private": True,
            },
            {
                "event_type": "card_ready",
                "epic_id": "EPIC_001_PUB",
                "card_id": "S1-PUB",
                "target_key": "EPIC_001_PUB/S1-PUB",
                "hop_key": "EPIC_001_PUB/S1-PUB",
                "card_hop_key": "card:EPIC_001_PUB/S1-PUB",
                "summary": "PUB_RETAINED",
                "private": False,
            },
        ]
        base["hop_counts"] = {
            "opaque-dropped-hop": 2,
            "board:secret-dropped-msg": 1,
            "secret-dropped-msg": 1,
            "EPIC_001_PUB/S1-PUB": 1,
        }
        base["last_fired_at"] = {
            "board_addressed_message::board:secret-dropped-msg": 100.0,
            "board_addressed_message::secret-dropped-msg": 100.0,
            "card_ready::opaque-dropped-card-hop": 100.0,
            "card_ready::EPIC_001_PUB/S1-PUB": 200.0,
        }
        base["dedup_history_count"] = 2
        return base

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(cns_reflex, "get_reflex_status", _fake_get)
    try:
        is_err, pay = _call_tool(srv_mnt, "cns_reflex_status", {"exclude_private": False, "include_events": True})
        assert not is_err, pay
        assert "PUB_RETAINED" in json.dumps(pay["recent_events"])
        assert "EPIC_001_PUB/S1-PUB" in pay["hop_counts"]
        assert "card_ready::EPIC_001_PUB/S1-PUB" in pay["last_fired_at"]
        assert pay["dedup_history_count"] == 1
        blob = json.dumps(pay)
        for leaked in (
            "SECRET_DROPPED_ON_PUB",
            "secret-dropped-msg",
            "opaque-dropped-hop",
            "opaque-dropped-card-hop",
        ):
            assert leaked not in blob, f"MCP _tool_reflex_status failed to purge {leaked!r}"
    finally:
        monkeypatch.undo()


def test_p1_r15_1_epic_level_sidecar_scope_in_get_reflex_status(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pub2_ep = repo / "specs" / "EPIC_004_PB2"
    reg = cns_storage.StoreRegistry.for_repo(repo)
    gp = reg.get_provider(cns_storage.DEFAULT_MOUNT)
    ep_ref = reg.to_ref(pub2_ep / "_cns" / "EPIC.md", repo_root=repo, for_write=False)
    gp.write_cas(
        ep_ref,
        (pub2_ep / "_cns" / "EPIC.md").read_text(encoding="utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )

    msg_pb2 = cns_board.post_message(
        repo,
        from_agent="coord",
        to="@worker",
        kind="directive",
        message="PB2_VAULT_BOARD",
        epic="EPIC_004_PB2",
        card="S1-PUB2",
    )
    id_pb2 = str(msg_pb2["id"])
    now_ts = time.time()
    _write_reflex_state(
        repo,
        {
            "schema_version": cns_reflex.REFLEX_SCHEMA_VERSION,
            "updated_at": now_ts,
            "updated_iso": "2026-12-19T14:00:00+00:00",
            "card_hops": {"card:EPIC_004_PB2/S1-PUB2": 1},
            "hop_counts": {f"board:{id_pb2}": 1},
            "last_fired_at": {f"board_addressed_message::{id_pb2}": now_ts - 5.0},
            "wake_timestamps": [],
            "dedup_history": [
                {
                    "fingerprint": "fp-pb2",
                    "event_type": "board_addressed_message",
                    "epic_id": "EPIC_004_PB2",
                    "card_id": "",
                    "target_key": id_pb2,
                    "hop_key": f"board:{id_pb2}",
                    "card_hop_key": "",
                    "private": True,
                    "ts": now_ts - 5.0,
                }
            ],
            "private_keys": [],
            "counters": {"evaluated": 1},
        },
    )

    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    v_lp = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private"}), viewer_id="lp"
    )
    v_mnt = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:vault"}), viewer_id="mnt")

    assert id_pb2 not in json.dumps(cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_pub))
    assert id_pb2 not in json.dumps(cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_lp))
    assert id_pb2 in json.dumps(cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_mnt))
