"""Regression tests for Verifier Round-16 finding P1-R16-1 (cns_mcp & cns_recall)."""
from __future__ import annotations

import json
import os
import sys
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
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_recall  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
from test_verifier_r9_v260_a import _write_card, _write_epic  # noqa: E402
from test_verifier_r12_v260_b import (  # noqa: E402
    _call_tool,
    _make_r12_b_repo,
    _read_resource as _read_resource_json,
)


def _recall_body_blob(payload: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in payload.items() if k != "query"})


def _read_resource(server: cns_mcp.CnsMcpServer, uri: str) -> str:
    return json.dumps(_read_resource_json(server, uri, exclude_private=False))


def _write_sidecar(repo: Path, dotdir: str, mapping: dict[str, str]) -> Path:
    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(json.dumps({"version": 1, "scopes": mapping}), encoding="utf-8")
    return sc_path


def _add_pb2_epic(repo: Path, *, with_decision: bool = False) -> Path:
    pb2_ep = repo / "specs" / "EPIC_004_PB2"
    _write_epic(pb2_ep, "EPIC_004_PB2")
    _write_card(
        pb2_ep,
        "S1-PUB2",
        "PB2 Vaulted Card",
        status="done",
        body="PB2_SENTINEL_UNIQUE_TOKEN for cross-surface isolation verification.",
    )
    if with_decision:
        dec_path = pb2_ep / "_cns" / "DECISIONS.md"
        dec_path.write_text(
            "# Decisions\n\n"
            "## D-20261219-01 — PB2 decision\n\n"
            "- **date/time (ET):** 2026-12-19 09:00\n"
            "- **by:** Orchestrator\n"
            "- **decision:** PB2_DECISION_SENTINEL_TOKEN inside epic narrowed by sidecar.\n"
            "- **verbatim:** none recorded\n"
            "- **rationale:** verify epic sidecar narrowing covers decisions.\n"
            "- **supersedes:** []\n"
            "- **standing:** true\n"
            "- **source:** test\n",
            encoding="utf-8",
        )
    return pb2_ep


def test_p1_r16_1_narrow_helpers_meet_distinct_isolated_scopes_at_local_private() -> None:
    assert cns_mcp._narrow_card_scope("mount:vault", "mount:vault_b") == "local_private"
    assert cns_mcp._narrow_card_scope("mount:vault_b", "mount:vault") == "local_private"
    assert cns_mcp._narrow_card_scope("tenant:a", "stream:b") == "local_private"
    assert cns_mcp._narrow_card_scope("mount:vault", "mount:vault") == "mount:vault"
    assert cns_mcp._narrow_card_scope("public", "mount:vault") == "mount:vault"
    assert cns_mcp._narrow_card_scope("repo_private", "mount:vault") == "mount:vault"
    assert cns_mcp._narrow_card_scope("mount:vault", "public") == "mount:vault"
    assert cns_mcp._narrow_card_scope("mount:vault", "repo_private") == "mount:vault"

    assert (
        cns_mcp._derive_effective_card_scope({"scope_id": "mount:vault_b"}, "mount:vault")
        == "local_private"
    )
    assert (
        cns_mcp._derive_effective_card_scope({"scope_id": "mount:vault"}, "mount:vault")
        == "mount:vault"
    )
    assert (
        cns_mcp._derive_effective_card_scope({"scope_id": "public"}, "mount:vault")
        == "mount:vault"
    )


@pytest.mark.parametrize(
    "narrow_rel",
    [
        "specs/EPIC_006_MNT/_cns/EPIC.md",
        "specs/EPIC_006_MNT/_cns/work/S1-MNT.md",
    ],
)
def test_p1_r16_1_cross_mount_sidecar_narrowing_hides_records_from_vault_a_and_b(
    tmp_path: Path,
    narrow_rel: str,
) -> None:
    repo = _make_r12_b_repo(tmp_path)
    store = cns_storage_git.GitPlainStore(repo)
    target_path = repo / narrow_rel
    ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=narrow_rel)
    store.write_cas(
        ref,
        target_path.read_bytes(),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault_b",
    )

    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    ledger.record_outcome(
        "win",
        epic_id="EPIC_006_MNT",
        card_uid="EPIC_006_MNT/S1-MNT",
        card_id="S1-MNT",
        reason="CROSS_MNT_LEDGER_SECRET",
        is_private=True,
    )
    obs = cns_skills.record_observation(
        repo,
        "CROSS_MNT_SKILL_SECRET",
        name="cross-mnt-skill",
        epic_id="EPIC_006_MNT",
        source_card_uid="EPIC_006_MNT/S1-MNT",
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

    for scopes in (
        ["public"],
        ["public", "mount:vault"],
        ["public", "mount:vault_b"],
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
        for tool in ("cns_skills_status", "cns_autopilot_status"):
            is_err, pay = _call_tool(srv, tool, {"exclude_private": False})
            assert not is_err, pay
            blob = json.dumps(pay)
            assert "CROSS_MNT_SKILL_SECRET" not in blob, (narrow_rel, scopes, tool)
            assert "CROSS_MNT_LEDGER_SECRET" not in blob, (narrow_rel, scopes, tool)

    # Distinct isolated scopes meet at local_private:
    # - EPIC.md narrowed to mount:vault_b makes ep_scope=local_private (visible to lp).
    # - S1-MNT.md narrowed to mount:vault_b keeps ep_scope=mount:vault (hidden from lp without mount:vault).
    srv_lp = cns_mcp.CnsMcpServer(
        repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"]
    )
    _, sk_lp = _call_tool(srv_lp, "cns_skills_status", {"exclude_private": False})
    _, ap_lp = _call_tool(srv_lp, "cns_autopilot_status", {"exclude_private": False})
    if narrow_rel.endswith("EPIC.md"):
        assert "CROSS_MNT_SKILL_SECRET" in json.dumps(sk_lp)
        assert "CROSS_MNT_LEDGER_SECRET" in json.dumps(ap_lp)
    else:
        assert "CROSS_MNT_SKILL_SECRET" not in json.dumps(sk_lp)
        assert "CROSS_MNT_LEDGER_SECRET" not in json.dumps(ap_lp)
        srv_all = cns_mcp.CnsMcpServer(
            repo,
            profile="full",
            allowed_scopes=["public", "repo_private", "local_private", "mount:vault", "mount:vault_b"],
        )
        _, sk_all = _call_tool(srv_all, "cns_skills_status", {"exclude_private": False})
        _, ap_all = _call_tool(srv_all, "cns_autopilot_status", {"exclude_private": False})
        assert "CROSS_MNT_SKILL_SECRET" in json.dumps(sk_all)
        assert "CROSS_MNT_LEDGER_SECRET" in json.dumps(ap_all)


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
def test_p1_r16_1_epic_sidecar_isolation_across_card_read_recall_and_proof_packets(
    tmp_path: Path,
    sidecar_dir: str,
    sidecar_key: str,
    target_scope: str,
) -> None:
    repo = _make_r12_b_repo(tmp_path)
    pb2_ep = _add_pb2_epic(repo, with_decision=True)
    other_dir = ".eos-local" if sidecar_dir == ".cns-local" else ".cns-local"

    if sidecar_dir == ".cns-local" and sidecar_key == "specs/EPIC_004_PB2/_cns/EPIC.md":
        store = cns_storage_git.GitPlainStore(repo)
        ref = cns_storage.ObjRef(
            backend="git_plain",
            mount="default",
            logical_key="specs/EPIC_004_PB2/_cns/EPIC.md",
        )
        store.write_cas(
            ref,
            (pb2_ep / "_cns" / "EPIC.md").read_bytes(),
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=target_scope,
        )
    else:
        _write_sidecar(repo, sidecar_dir, {sidecar_key: target_scope})
    # Put widening "public" entry in the sibling dotdir to verify monotonic merge.
    _write_sidecar(repo, other_dir, {sidecar_key: "public"})

    cases: list[tuple[list[str], bool]] = [
        (["public"], False),
        (["public", "repo_private", "local_private"], target_scope == "local_private"),
        (["public", "mount:vault"], target_scope == "mount:vault"),
        (["public", "repo_private", "local_private", "mount:vault"], True),
    ]

    for scopes, expect_visible in cases:
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)

        # 1. cns_card_read
        is_err, card_pay = _call_tool(
            srv,
            "cns_card_read",
            {"epic": "EPIC_004_PB2", "card_id": "S1-PUB2", "exclude_private": False},
        )
        if expect_visible:
            assert not is_err, (sidecar_dir, sidecar_key, target_scope, scopes, card_pay)
            assert "PB2_SENTINEL_UNIQUE_TOKEN" in json.dumps(card_pay)
        else:
            assert is_err, (sidecar_dir, sidecar_key, target_scope, scopes, card_pay)
            assert "PB2_SENTINEL_UNIQUE_TOKEN" not in json.dumps(card_pay)

        # 2. cns_recall_related (card + decision)
        is_err_rc, rc_pay = _call_tool(
            srv,
            "cns_recall_related",
            {"query": "PB2_SENTINEL_UNIQUE_TOKEN", "exclude_private": False},
        )
        assert not is_err_rc, rc_pay
        rc_blob = _recall_body_blob(rc_pay)
        assert ("PB2_SENTINEL_UNIQUE_TOKEN" in rc_blob) is expect_visible, (
            sidecar_dir,
            sidecar_key,
            target_scope,
            scopes,
        )
        assert ("S1-PUB2" in rc_blob) is expect_visible

        is_err_dc, dc_pay = _call_tool(
            srv,
            "cns_recall_related",
            {"query": "PB2_DECISION_SENTINEL_TOKEN", "exclude_private": False},
        )
        assert not is_err_dc, dc_pay
        dc_blob = _recall_body_blob(dc_pay)
        assert ("PB2_DECISION_SENTINEL_TOKEN" in dc_blob) is expect_visible

        # 3. cns://proof-packets
        pp_text = _read_resource(srv, "cns://proof-packets")
        assert ("S1-PUB2" in pp_text) is expect_visible, (
            sidecar_dir,
            sidecar_key,
            target_scope,
            scopes,
        )
        assert ("EPIC_004_PB2" in pp_text) is expect_visible


@pytest.mark.parametrize("dotdir", [".cns-local", ".eos-local"])
@pytest.mark.parametrize("fault_kind", ["corrupt", "symlink"])
def test_p1_r16_1_corrupt_or_symlinked_sidecar_fails_closed_everywhere(
    tmp_path: Path,
    dotdir: str,
    fault_kind: str,
) -> None:
    repo = _make_r12_b_repo(tmp_path)
    _add_pb2_epic(repo, with_decision=True)

    # Pre-build recall index while clean to ensure refresh=True AND refresh=False invalidate/fail closed.
    cns_recall.build_or_refresh_recall_index(repo, force=True)

    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    if sc_path.exists() or sc_path.is_symlink():
        sc_path.unlink()
    if fault_kind == "corrupt":
        sc_path.write_text("{not valid json", encoding="utf-8")
    else:
        outside = tmp_path / "outside_scopes.json"
        outside.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")
        os.symlink(outside, sc_path)

    for scopes in (["public"], ["public", "mount:vault"]):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)

        is_err, card_pay = _call_tool(
            srv,
            "cns_card_read",
            {"epic": "EPIC_004_PB2", "card_id": "S1-PUB2", "exclude_private": False},
        )
        assert is_err, (dotdir, fault_kind, scopes, card_pay)
        assert "PB2_SENTINEL_UNIQUE_TOKEN" not in json.dumps(card_pay)

        is_err_rc, rc_pay = _call_tool(
            srv,
            "cns_recall_related",
            {"query": "PB2_SENTINEL_UNIQUE_TOKEN", "exclude_private": False},
        )
        if is_err_rc:
            assert rc_pay.get("error_type") in ("StorageError", "PathEscapeError", "PrivacyPolicyError"), rc_pay
        assert "PB2_SENTINEL_UNIQUE_TOKEN" not in _recall_body_blob(rc_pay)
        assert "S1-PUB2" not in _recall_body_blob(rc_pay)

        pp_text = _read_resource(srv, "cns://proof-packets")
        assert "S1-PUB2" not in pp_text
        assert "EPIC_004_PB2" not in pp_text

    # Also verify query_recall(refresh=False) fails closed immediately on corrupt/symlinked sidecar.
    v_pub = cns_storage.ViewerContext.public_only()
    res_no_refresh = cns_recall.query_recall(
        repo,
        "PB2_SENTINEL_UNIQUE_TOKEN",
        refresh=False,
        exclude_private=False,
        viewer=v_pub,
    )
    assert "PB2_SENTINEL_UNIQUE_TOKEN" not in _recall_body_blob(res_no_refresh)
    assert "S1-PUB2" not in _recall_body_blob(res_no_refresh)


def test_p1_r16_1_symlinked_epic_md_fails_closed_in_epic_scope_info(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    pb2_ep = _add_pb2_epic(repo)
    ep_md = pb2_ep / "_cns" / "EPIC.md"
    outside = tmp_path / "outside_epic.md"
    outside.write_text(ep_md.read_text(encoding="utf-8"), encoding="utf-8")
    ep_md.unlink()
    os.symlink(outside, ep_md)

    is_priv, sc = cns_mcp._epic_scope_info(repo, pb2_ep)
    assert is_priv is True
    assert sc == "local_private"
