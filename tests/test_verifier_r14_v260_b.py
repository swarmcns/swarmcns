"""Regression tests for Verifier Round-14 finding P0-R14-1 (cns_reflex & cns_mcp scope isolation)."""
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

import cns_mcp  # noqa: E402
import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402
from test_verifier_r12_v260_b import _call_tool, _make_r12_b_repo  # noqa: E402


def _seed_reflex_state(repo: Path) -> None:
    """Seed .cns-local/reflex_state.json with public, sidecar local_private, and mount:vault records."""
    now_ts = time.time()
    state: dict[str, Any] = {
        "schema_version": cns_reflex.REFLEX_SCHEMA_VERSION,
        "updated_at": now_ts,
        "updated_iso": "2026-12-19T12:00:00+00:00",
        "card_hops": {
            "card:EPIC_001_PUB/S1-PUB": 1,
            "card:EPIC_001_PUB/S2-SIDECAR-LP": 2,
            "card:EPIC_001_PUB/S2-SC": 3,
            "card:EPIC_006_MNT/S1-MNT": 4,
            "hop-opaque-lp": 2,
            "hop-opaque-sc": 3,
        },
        "hop_counts": {
            "EPIC_001_PUB/S1-PUB": 1,
            "EPIC_001_PUB/S2-SIDECAR-LP": 2,
            "EPIC_001_PUB/S2-SC": 3,
            "EPIC_006_MNT/S1-MNT": 4,
            "hop-opaque-lp": 2,
            "hop-opaque-sc": 3,
        },
        "last_fired_at": {
            "card_ready::EPIC_001_PUB/S1-PUB": now_ts - 10.0,
            "card_ready::EPIC_001_PUB/S2-SIDECAR-LP": now_ts - 20.0,
            "card_ready::EPIC_001_PUB/S2-SC": now_ts - 30.0,
            "card_ready::EPIC_006_MNT/S1-MNT": now_ts - 40.0,
            "card_ready::S2-SIDECAR-LP": now_ts - 21.0,
            "card_ready::S2-SC": now_ts - 31.0,
            "card_ready::S1-MNT": now_ts - 41.0,
        },
        "wake_timestamps": [now_ts - 5.0],
        "dedup_history": [
            {
                "fingerprint": "fp-pub",
                "event_type": "card_ready",
                "target_key": "EPIC_001_PUB/S1-PUB",
                "hop_key": "EPIC_001_PUB/S1-PUB",
                "card_hop_key": "card:EPIC_001_PUB/S1-PUB",
                "summary": "PUBLIC_RFX_PUB fired",
                "private": False,
                "ts": now_ts - 10.0,
            },
            {
                "fingerprint": "fp-lp",
                "event_type": "card_ready",
                "target_key": "EPIC_001_PUB/S2-SIDECAR-LP",
                "hop_key": "hop-opaque-lp",
                "card_hop_key": "card:EPIC_001_PUB/S2-SIDECAR-LP",
                "summary": "SECRET_RFX_SC_LP fired",
                "private": False,
                "ts": now_ts - 20.0,
            },
            {
                "fingerprint": "fp-sc",
                "event_type": "card_ready",
                "target_key": "EPIC_001_PUB/S2-SC",
                "hop_key": "hop-opaque-sc",
                "card_hop_key": "card:EPIC_001_PUB/S2-SC",
                "summary": "SECRET_RFX_SC_VAULT fired",
                "private": True,
                "ts": now_ts - 30.0,
            },
            {
                "fingerprint": "fp-mnt",
                "event_type": "card_ready",
                "target_key": "EPIC_006_MNT/S1-MNT",
                "hop_key": "EPIC_006_MNT/S1-MNT",
                "card_hop_key": "card:EPIC_006_MNT/S1-MNT",
                "summary": "SECRET_RFX_MNT_VAULT fired",
                "private": True,
                "ts": now_ts - 40.0,
            },
            {
                "fingerprint": "fp-unanchored",
                "event_type": "board_addressed_message",
                "target_key": "board:msg-unanchored-priv",
                "hop_key": "board:msg-unanchored-priv",
                "summary": "SECRET_UNANCHORED_LP_RFX",
                "private": True,
                "ts": now_ts - 50.0,
            },
        ],
        "private_keys": [],
        "counters": {"evaluated": 5},
    }
    state_path = repo / ".cns-local" / "reflex_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.chmod(state_path, 0o600)


def test_p0_r14_1_get_reflex_status_scope_isolation(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    _seed_reflex_state(repo)

    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    v_lp = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private"}), viewer_id="lp"
    )
    v_mnt = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "mount:vault"}), viewer_id="mnt"
    )

    # 1. Public viewer (exclude_private=False AND True)
    for excl in (False, True):
        st_pub = cns_reflex.get_reflex_status(repo, exclude_private=excl, viewer=v_pub)
        assert st_pub["ok"] is True
        blob_pub = json.dumps(st_pub)
        assert "S1-PUB" in blob_pub
        assert "PUBLIC_RFX_PUB" in blob_pub
        for secret in (
            "S2-SIDECAR-LP",
            "SECRET_RFX_SC_LP",
            "hop-opaque-lp",
            "S2-SC",
            "SECRET_RFX_SC_VAULT",
            "hop-opaque-sc",
            "EPIC_006_MNT",
            "S1-MNT",
            "SECRET_RFX_MNT_VAULT",
            "SECRET_UNANCHORED_LP_RFX",
        ):
            assert secret not in blob_pub, f"public (excl={excl}) leaked {secret!r}"
        assert st_pub["dedup_history_count"] == 1

    # 2. Local-private viewer WITHOUT mount:vault sees public + S2-SIDECAR-LP, NEVER vault
    st_lp = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_lp)
    assert st_lp["ok"] is True
    blob_lp = json.dumps(st_lp)
    for expected in ("S1-PUB", "PUBLIC_RFX_PUB", "S2-SIDECAR-LP", "SECRET_RFX_SC_LP", "SECRET_UNANCHORED_LP_RFX"):
        assert expected in blob_lp, f"local_private missing authorized {expected!r}"
    for secret in ("S2-SC", "SECRET_RFX_SC_VAULT", "hop-opaque-sc", "EPIC_006_MNT", "S1-MNT", "SECRET_RFX_MNT_VAULT"):
        assert secret not in blob_lp, f"local_private leaked {secret!r}"
    assert st_lp["dedup_history_count"] == 3

    # 3. Vault-mount viewer WITHOUT local_private sees public + S2-SC + EPIC_006_MNT/S1-MNT, NEVER local_private
    st_mnt = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_mnt)
    assert st_mnt["ok"] is True
    blob_mnt = json.dumps(st_mnt)
    for expected in ("S1-PUB", "PUBLIC_RFX_PUB", "S2-SC", "SECRET_RFX_SC_VAULT", "EPIC_006_MNT/S1-MNT", "SECRET_RFX_MNT_VAULT"):
        assert expected in blob_mnt, f"mount:vault missing authorized {expected!r}"
    for secret in ("S2-SIDECAR-LP", "SECRET_RFX_SC_LP", "hop-opaque-lp", "SECRET_UNANCHORED_LP_RFX"):
        assert secret not in blob_mnt, f"mount:vault leaked {secret!r}"
    assert st_mnt["dedup_history_count"] == 3


def test_p0_r14_1_mcp_reflex_status_scope_isolation(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    _seed_reflex_state(repo)

    # 1. Public viewer with exclude_private=False explicitly
    srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    is_err_p, pay_p = _call_tool(srv_pub, "cns_reflex_status", {"exclude_private": False, "include_events": True})
    assert not is_err_p, pay_p
    blob_p = json.dumps(pay_p)
    assert "S1-PUB" in blob_p
    assert "PUBLIC_RFX_PUB" in blob_p
    for secret in (
        "S2-SIDECAR-LP",
        "SECRET_RFX_SC_LP",
        "hop-opaque-lp",
        "S2-SC",
        "SECRET_RFX_SC_VAULT",
        "hop-opaque-sc",
        "EPIC_006_MNT",
        "S1-MNT",
        "SECRET_RFX_MNT_VAULT",
        "SECRET_UNANCHORED_LP_RFX",
    ):
        assert secret not in blob_p, f"MCP public leaked {secret!r}"
    assert pay_p["dedup_history_count"] == 1

    # 2. Local-private viewer WITHOUT mount:vault
    srv_lp = cns_mcp.CnsMcpServer(
        repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"]
    )
    is_err_l, pay_l = _call_tool(srv_lp, "cns_reflex_status", {"exclude_private": False, "include_events": True})
    assert not is_err_l, pay_l
    blob_l = json.dumps(pay_l)
    for expected in ("S1-PUB", "PUBLIC_RFX_PUB", "S2-SIDECAR-LP", "SECRET_RFX_SC_LP", "SECRET_UNANCHORED_LP_RFX"):
        assert expected in blob_l, f"MCP local_private missing authorized {expected!r}"
    for secret in ("S2-SC", "SECRET_RFX_SC_VAULT", "hop-opaque-sc", "EPIC_006_MNT", "S1-MNT", "SECRET_RFX_MNT_VAULT"):
        assert secret not in blob_l, f"MCP local_private leaked {secret!r}"
    assert pay_l["dedup_history_count"] == 3

    # 3. Vault-mount viewer WITHOUT local_private
    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    is_err_m, pay_m = _call_tool(srv_mnt, "cns_reflex_status", {"exclude_private": False, "include_events": True})
    assert not is_err_m, pay_m
    blob_m = json.dumps(pay_m)
    for expected in ("S1-PUB", "PUBLIC_RFX_PUB", "S2-SC", "SECRET_RFX_SC_VAULT", "EPIC_006_MNT/S1-MNT", "SECRET_RFX_MNT_VAULT"):
        assert expected in blob_m, f"MCP mount:vault missing authorized {expected!r}"
    for secret in ("S2-SIDECAR-LP", "SECRET_RFX_SC_LP", "hop-opaque-lp", "SECRET_UNANCHORED_LP_RFX"):
        assert secret not in blob_m, f"MCP mount:vault leaked {secret!r}"
    assert pay_m["dedup_history_count"] == 3


def test_p0_r14_1_merged_legacy_eos_local_sidecar_isolation(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    _seed_reflex_state(repo)

    # Narrow S2-SIDECAR-LP in legacy .eos-local sidecar while .cns-local/ directory exists.
    eos_sc_dir = repo / ".eos-local"
    eos_sc_dir.mkdir(parents=True, exist_ok=True)
    cns_sc_path = repo / ".cns-local" / "storage_scopes_default.json"
    orig_data = json.loads(cns_sc_path.read_text(encoding="utf-8"))
    # Remove S2-SIDECAR-LP from .cns-local and place it ONLY in .eos-local.
    for k in list(orig_data.get("scopes", {})):
        if "S2-SIDECAR-LP" in k:
            del orig_data["scopes"][k]
    cns_sc_path.write_text(json.dumps(orig_data), encoding="utf-8")
    (eos_sc_dir / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {"specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "local_private"},
            }
        ),
        encoding="utf-8",
    )

    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    st_pub = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_pub)
    assert st_pub["ok"] is True
    blob = json.dumps(st_pub)
    assert "S1-PUB" in blob
    assert "S2-SIDECAR-LP" not in blob
    assert "SECRET_RFX_SC_LP" not in blob


@pytest.mark.parametrize("mode", ["corrupt_cns", "corrupt_eos", "symlink_cns", "symlink_eos"])
def test_p0_r14_1_corrupt_or_symlink_sidecar_fails_closed(tmp_path: Path, mode: str) -> None:
    repo = _make_r12_b_repo(tmp_path)
    _seed_reflex_state(repo)

    target_dir = repo / (".cns-local" if mode.endswith("cns") else ".eos-local")
    target_dir.mkdir(parents=True, exist_ok=True)
    sc_file = target_dir / "storage_scopes_default.json"
    if mode.startswith("corrupt"):
        sc_file.write_text("{not valid json", encoding="utf-8")
    else:
        decoy = tmp_path / "decoy_scopes.json"
        decoy.write_text('{"version": 1, "scopes": {}}', encoding="utf-8")
        if sc_file.exists() or sc_file.is_symlink():
            sc_file.unlink()
        os.symlink(str(decoy), str(sc_file))

    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    st = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_pub)
    assert st["ok"] is False
    assert st["sidecar_corrupt"] is True
    assert st["card_hops"] == {}
    assert st["hop_counts"] == {}
    assert st["last_fired_at"] == {}
    assert st["recent_events"] == []
    assert st["dedup_history_count"] == 0
    blob = json.dumps(st)
    for secret in ("S2-SIDECAR-LP", "SECRET_RFX_SC_LP", "S2-SC", "SECRET_RFX_SC_VAULT", "EPIC_006_MNT", "S1-MNT"):
        assert secret not in blob, f"{mode} leaked {secret!r}"

    # MCP cns_reflex_status must also fail closed with zero leaks.
    srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    is_err, pay = _call_tool(srv_pub, "cns_reflex_status", {"exclude_private": False, "include_events": True})
    pay_blob = json.dumps(pay)
    assert is_err or (
        pay.get("ok") is False
        and pay.get("hop_counts") == {}
        and pay.get("last_fired_at") == {}
        and pay.get("recent_events") == []
        and pay.get("wake_recommendations") == []
    )
    for secret in ("S2-SIDECAR-LP", "SECRET_RFX_SC_LP", "S2-SC", "SECRET_RFX_SC_VAULT", "EPIC_006_MNT", "S1-MNT"):
        assert secret not in pay_blob, f"MCP {mode} leaked {secret!r}"
