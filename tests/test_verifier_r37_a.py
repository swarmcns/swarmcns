"""Regression tests for Round-37 finding P1-R37-1 (framework/streams.py).

Covers:
1. collect_repo_snapshot DECISIONS.md cross-mount/private conflict clamping
   (_SCOPE_CONFLICT hidden from all viewers, including v_super_vault and local_cli)
   and deferred policy-only force_private_tags inside mount:vault epics.
2. collect_private_board_scope _SCOPE_CONFLICT preservation (never collapsed by
   normalize_scope_id), including S2-PRIV (private: true) and S3-OTHER (mount:other)
   inside mount:vault for v_super_vault, plus viewer_sees_core fast-path safety.
3. Dual-sidecar conflicts (.cns-local mount:alpha + .eos-local mount:beta) blocking
   EPIC_050_DSC for ViewerContext.local_cli() across collect_private_board_scope,
   collect_repo_snapshot, and scan_repo_stale_evidence.
4. Direct unit checks for _mount_default_scope_for_path, _sidecar_*_scope_floor,
   _more_restrictive_decision_scope/visibility, and _derive_claim_scope_and_privacy.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_privacy  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402
import streams  # noqa: E402

_CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _v_vault() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))


def _v_super_vault() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="super_vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )


def _v_both_alpha_beta() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="alpha_beta",
        visible=frozenset({"public", "repo_private", "local_private", "mount:alpha", "mount:beta"}),
    )


def _make_crm_in_vault_repo(base: Path) -> Path:
    repo = base / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "streams:\n"
            "  - id: vault_stream\n"
            "    path: specs/EPIC_030_STI\n"
            "    visibility: mount:vault\n"
            "  - id: pub_stream\n"
            "    path: specs/EPIC_031_PUB\n"
            "    visibility: public\n"
        ),
    )
    ep_dir = repo / "specs" / "EPIC_030_STI"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_030_STI\ntitle: Secret Vault Epic\nstatus: active\n---\n# EPIC_030_STI\n",
    )
    _write(
        ep_dir / "_cns" / "work" / "S1-CRM.md",
        "---\nid: S1-CRM\ntitle: CRM Card\nstatus: todo\ntags: [crm]\n---\nCRM_BODY_TOK\n",
    )
    _write(
        ep_dir / "_cns" / "work" / "S2-PRIV.md",
        "---\nid: S2-PRIV\ntitle: Private Card in Vault\nstatus: todo\nprivate: true\n---\nPRIV_BODY_TOK\n",
    )
    _write(
        ep_dir / "_cns" / "work" / "S3-OTHER.md",
        "---\nid: S3-OTHER\ntitle: Other Mount Card\nstatus: todo\nscope_id: mount:other\n---\nOTHER_BODY_TOK\n",
    )
    _write(
        ep_dir / "_cns" / "DECISIONS.md",
        (
            "# Decisions\n\n"
            "## D-20261219-001 — CRM Decision in Vault\n"
            "- **Date/Time (ET):** 2026-12-19 10:00 ET\n"
            "- **Tags:** crm\n"
            "- **Decision:** VAULT_CRM_DEC_OK\n\n"
            "## D-20261219-002 — Other Mount Decision in Vault\n"
            "- **Date/Time (ET):** 2026-12-19 10:01 ET\n"
            "- **Scope_id:** mount:other\n"
            "- **Decision:** OTHER_DEC_LEAK_TOK\n\n"
            "## D-20261219-003 — Explicit Private Decision in Vault\n"
            "- **Date/Time (ET):** 2026-12-19 10:02 ET\n"
            "- **Private:** true\n"
            "- **Decision:** PRIV_DEC_LEAK_TOK\n\n"
            "## D-20261219-004 — Explicit Local Private Visibility Decision in Vault\n"
            "- **Date/Time (ET):** 2026-12-19 10:03 ET\n"
            "- **Visibility:** local_private\n"
            "- **Decision:** VIS_LP_DEC_LEAK_TOK\n"
        ),
    )
    pub_dir = repo / "specs" / "EPIC_031_PUB"
    _write(
        pub_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_031_PUB\ntitle: Public Epic\nstatus: active\n---\n",
    )
    _write(
        pub_dir / "_cns" / "work" / "P1-CRM.md",
        "---\nid: P1-CRM\ntitle: CRM in Public\nstatus: ready\ntags: [crm]\n---\nPUB_CRM_TOK\n",
    )
    _write(
        pub_dir / "_cns" / "work" / "P2-SC-PRIV.md",
        "---\nid: P2-SC-PRIV\ntitle: Sidecar Vault Private Card\nstatus: ready\nprivate: true\n---\nSC_PRIV_TOK\n",
    )
    _write(
        pub_dir / "_cns" / "DECISIONS.md",
        (
            "# Decisions\n\n"
            "## D-20261219-010 — CRM Decision in Public Epic\n"
            "- **Date/Time (ET):** 2026-12-19 11:00 ET\n"
            "- **Tags:** crm\n"
            "- **Decision:** PUB_CRM_DEC_LP_TOK\n\n"
            "## D-20261219-011 — Duplicate Conflicting Scope Decision\n"
            "- **Date/Time (ET):** 2026-12-19 11:01 ET\n"
            "- **Scope_id:** mount:vault\n"
            "- **Scope_id:** mount:other\n"
            "- **Decision:** DUP_SCOPE_CONFLICT_TOK\n\n"
            "## D-20261219-012 — Duplicate Conflicting Visibility Decision\n"
            "- **Date/Time (ET):** 2026-12-19 11:02 ET\n"
            "- **Visibility:** mount:vault\n"
            "- **Visibility:** mount:other\n"
            "- **Decision:** DUP_VIS_CONFLICT_TOK\n\n"
            "## D-20261219-013 — Vault Scope With Private True\n"
            "- **Date/Time (ET):** 2026-12-19 11:03 ET\n"
            "- **Scope_id:** mount:vault\n"
            "- **Private:** true\n"
            "- **Decision:** VAULT_PRIV_DEC_CONFLICT_TOK\n"
        ),
    )
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_031_PUB/_cns/work/P2-SC-PRIV.md": "mount:vault"}),
    )
    return repo


def _decision_ids(snap: dict) -> set[str]:
    return {str(d.get("id")) for d in snap.get("decisions") or []}


def test_decisions_cross_mount_and_crm_in_vault(tmp_path: Path) -> None:
    repo = _make_crm_in_vault_repo(tmp_path)

    snap_pub = streams.collect_repo_snapshot(repo, viewer=cs.ViewerContext.public_only())
    snap_cli = streams.collect_repo_snapshot(repo, viewer=cs.ViewerContext.local_cli())
    snap_vault = streams.collect_repo_snapshot(repo, viewer=_v_vault())
    snap_super = streams.collect_repo_snapshot(repo, viewer=_v_super_vault())

    # D-20261219-001 (Tags: crm inside mount:vault) stays mount:vault: visible to v_vault/v_super_vault, hidden from public/local_cli
    assert "D-20261219-001" in _decision_ids(snap_vault)
    assert "D-20261219-001" in _decision_ids(snap_super)
    assert "D-20261219-001" not in _decision_ids(snap_pub)
    assert "D-20261219-001" not in _decision_ids(snap_cli)
    d1 = next(d for d in snap_vault["decisions"] if d["id"] == "D-20261219-001")
    assert d1["scope_id"] == "mount:vault"

    # Conflicting decisions must be hidden from ALL viewers (including v_super_vault and local_cli)
    conflicting = {
        "D-20261219-002",
        "D-20261219-003",
        "D-20261219-004",
        "D-20261219-011",
        "D-20261219-012",
        "D-20261219-013",
    }
    for name, snap in (
        ("public", snap_pub),
        ("local_cli", snap_cli),
        ("vault", snap_vault),
        ("super_vault", snap_super),
    ):
        assert not (conflicting & _decision_ids(snap)), f"{name} leaked {conflicting & _decision_ids(snap)}"

    # Control: Tags: crm inside public epic still narrows to local_private
    assert "D-20261219-010" not in _decision_ids(snap_pub)
    assert "D-20261219-010" not in _decision_ids(snap_vault)
    assert "D-20261219-010" in _decision_ids(snap_cli)
    assert "D-20261219-010" in _decision_ids(snap_super)


def test_collect_private_board_scope_blocks_conflicts_for_super_vault(tmp_path: Path) -> None:
    repo = _make_crm_in_vault_repo(tmp_path)

    sc_super = streams.collect_private_board_scope(repo, viewer=_v_super_vault())
    assert "EPIC_030_STI/S2-PRIV" in sc_super["priv_card_uids"]
    assert "EPIC_030_STI/S3-OTHER" in sc_super["priv_card_uids"]
    assert "EPIC_031_PUB/P2-SC-PRIV" in sc_super["priv_card_uids"]
    assert "EPIC_030_STI/S1-CRM" not in sc_super["priv_card_uids"]
    assert "S2-PRIV" in sc_super["unique_priv_cids"]
    assert "S3-OTHER" in sc_super["unique_priv_cids"]
    assert "P2-SC-PRIV" in sc_super["unique_priv_cids"]

    sc_vault = streams.collect_private_board_scope(repo, viewer=_v_vault())
    assert "EPIC_030_STI/S1-CRM" not in sc_vault["priv_card_uids"]
    assert "EPIC_030_STI/S2-PRIV" in sc_vault["priv_card_uids"]
    assert "EPIC_030_STI/S3-OTHER" in sc_vault["priv_card_uids"]

    sc_cli = streams.collect_private_board_scope(repo, viewer=cs.ViewerContext.local_cli())
    assert "EPIC_030_STI" in sc_cli["priv_epic_names"]
    assert "EPIC_030_STI/S1-CRM" in sc_cli["priv_card_uids"]
    assert "EPIC_030_STI/S2-PRIV" in sc_cli["priv_card_uids"]
    assert "EPIC_030_STI/S3-OTHER" in sc_cli["priv_card_uids"]
    assert "EPIC_031_PUB/P1-CRM" not in sc_cli["priv_card_uids"]


def test_collect_private_board_scope_blocks_conflicting_stream(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: bad_stream\n"
            "    path: specs/EPIC_040_BAD\n"
            "    visibility: mount:vault\n"
            "    scope_id: mount:other\n"
        ),
    )
    _write(
        repo / "specs" / "EPIC_040_BAD" / "_cns" / "EPIC.md",
        "---\nid: EPIC_040_BAD\ntitle: Conflicting Stream Epic\nstatus: active\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_040_BAD" / "_cns" / "work" / "B1.md",
        "---\nid: B1\ntitle: Bad Stream Card\nstatus: todo\n---\n",
    )
    sc_super = streams.collect_private_board_scope(repo, viewer=_v_super_vault())
    assert "EPIC_040_BAD" in sc_super["priv_epic_names"]
    assert "EPIC_040_BAD/B1" in sc_super["priv_card_uids"]


def test_dual_sidecar_conflict_blocked_across_streams_surfaces(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "privacy:\n  repo_posture: public\n",
    )
    ep_dir = repo / "specs" / "EPIC_050_DSC"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_050_DSC\ntitle: Dual Sidecar Conflict\nstatus: active\n---\n",
    )
    _write(
        ep_dir / "_cns" / "work" / "D1.md",
        (
            "---\n"
            "id: D1\n"
            "title: Dual Sidecar Card\n"
            "status: done\n"
            "verify_status: verified\n"
            "evidence: [missing_evidence_file.txt]\n"
            "---\n"
            "DUAL_SIDECAR_SECRET_TOK\n"
        ),
    )
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps(
            {
                "specs/EPIC_050_DSC": "mount:alpha",
                "specs/EPIC_051_ABS": "mount:alpha",
            }
        ),
    )
    _write(
        repo / ".eos-local" / "storage_scopes_default.json",
        json.dumps(
            {
                "specs/EPIC_050_DSC": "mount:beta",
                "specs/EPIC_051_ABS": "mount:beta",
            }
        ),
    )

    for v in (cs.ViewerContext.local_cli(), _v_both_alpha_beta()):
        sc = streams.collect_private_board_scope(repo, viewer=v)
        assert "EPIC_050_DSC" in sc["priv_epic_names"]
        assert "EPIC_051_ABS" in sc["priv_epic_names"]
        assert "EPIC_050_DSC/D1" in sc["priv_card_uids"]

        snap = streams.collect_repo_snapshot(repo, viewer=v)
        epic_ids = {str(e.get("id")) for e in snap.get("epics") or []}
        assert "EPIC_050_DSC" not in epic_ids
        card_uids = {str(c.get("uid") or c.get("item_uid")) for c in snap.get("cards") or []}
        assert "EPIC_050_DSC/D1" not in card_uids

        stale = streams.scan_repo_stale_evidence(repo, viewer=v)
        stale_items = stale.get("items") or stale.get("stale_evidence") or [] if isinstance(stale, dict) else stale
        stale_epics = {str(item.get("epic_id")) for item in stale_items}
        assert "EPIC_050_DSC" not in stale_epics


def test_helpers_preserve_scope_conflict(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    lp_ep = repo / "internal" / "private" / "EPIC_LP"
    mnt_ep = repo / "specs" / "EPIC_MNT"
    lp_ep.mkdir(parents=True)
    mnt_ep.mkdir(parents=True)

    # Root default_scope skips local-private prefix; conflicting nested mount yields _SCOPE_CONFLICT
    roots = [
        (repo.resolve(), "mount:vault"),
        ((repo / "specs").resolve(), "mount:other"),
    ]
    assert streams._mount_default_scope_for_path(lp_ep, roots, repo_root=repo) is None
    assert streams._mount_default_scope_for_path(mnt_ep, roots, repo_root=repo) == _CONFLICT

    # Sidecar floor helpers preserve _SCOPE_CONFLICT and detect alias conflicts
    smap_epic = {"specs/EPIC_A": "mount:alpha", "specs/EPIC_A/_cns/EPIC.md": "mount:beta"}
    assert streams._sidecar_epic_scope_floor(smap_epic, "specs/EPIC_A", cns_storage_git) == _CONFLICT
    assert streams._sidecar_epic_scope_floor({"specs/EPIC_B": _CONFLICT}, "specs/EPIC_B", cns_storage_git) == _CONFLICT

    smap_card = {
        "specs/EPIC_A/_cns/work/C1.md": "mount:alpha",
        "specs/EPIC_A/_eos/work/C1.md": "mount:beta",
    }
    assert (
        streams._sidecar_card_scope_floor(smap_card, "specs/EPIC_A/_cns/work/C1.md", cns_storage_git)
        == _CONFLICT
    )

    # Decision duplicate scalar combiners preserve _SCOPE_CONFLICT
    assert streams._more_restrictive_decision_scope("mount:vault", "mount:other") == _CONFLICT
    assert streams._more_restrictive_decision_visibility("mount:vault", "mount:other") == _CONFLICT

    # Claim scope helper yields _SCOPE_CONFLICT on cross-mount/private and keeps mount:vault on policy-only tags
    policy = {"force_private_tags": ["crm"], "repo_posture": "public"}
    _, _, _, sc_crm = streams._derive_claim_scope_and_privacy(
        {"tags": ["crm"]},
        ep_root=mnt_ep,
        ep_scope_id="mount:vault",
        ep_is_private=False,
        policy=policy,
        repo_root=repo,
        cns_priv_mod=cns_privacy,
        cs_mod=cs,
        cs_git_mod=cns_storage_git,
    )
    assert sc_crm == "mount:vault"
    _, _, _, sc_other = streams._derive_claim_scope_and_privacy(
        {"scope_id": "mount:other"},
        ep_root=mnt_ep,
        ep_scope_id="mount:vault",
        ep_is_private=False,
        policy=policy,
        repo_root=repo,
        cns_priv_mod=cns_privacy,
        cs_mod=cs,
        cs_git_mod=cns_storage_git,
    )
    assert sc_other == _CONFLICT
    _, _, _, sc_priv = streams._derive_claim_scope_and_privacy(
        {"private": True},
        ep_root=mnt_ep,
        ep_scope_id="mount:vault",
        ep_is_private=False,
        policy=policy,
        repo_root=repo,
        cns_priv_mod=cns_privacy,
        cs_mod=cs,
        cs_git_mod=cns_storage_git,
    )
    assert sc_priv == _CONFLICT
