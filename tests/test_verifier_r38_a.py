"""Regression tests for Round-38 findings P1-R38-1 and P1-R38-3 (framework/streams.py).

Covers:
1. _clamp_explicit_meta_scope clamping all explicit scope/visibility/private fields
   via _clamp_boundary_scope (preserving _SCOPE_CONFLICT) while preserving
   _derive_item_scope_id's direct unit contract.
2. Live repros for EPIC_031_VP (scope_id: mount:vault, private: true) and
   EPIC_032_AB (scope_id: mount:alpha, visibility: mount:beta) across
   collect_repo_snapshot (epics/cards/decisions/streams/notes),
   scan_repo_stale_evidence, and collect_private_board_scope.
3. Policy-only force_private_tags: [crm] cards/epics/notes inside mount:vault
   remaining visible to v_vault.
4. Sidecar key normalization (trailing slashes, backslashes, skipping empty/..
   traversal keys, merging duplicate normalized keys preserving _SCOPE_CONFLICT)
   in _load_sidecar_scope_map, _sidecar_epic_scope_floor, _sidecar_card_scope_floor,
   and collect_private_board_scope.
5. Trailing-slash sidecar {"specs/EPIC_030_STI/": "mount:vault"} + force_private_tags: [crm]
   keeping EPIC_030_STI/S1-CRM at mount:vault (NOT in priv_card_uids) for v_vault.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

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


def _v_alpha() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="alpha", visible=frozenset({"public", "mount:alpha"}))


def _v_beta() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="beta", visible=frozenset({"public", "mount:beta"}))


def _v_both_alpha_beta() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="alpha_beta",
        visible=frozenset({"public", "repo_private", "local_private", "mount:alpha", "mount:beta"}),
    )


def test_derive_item_scope_id_contract_preserved() -> None:
    """Direct unit contract tested by test_claim_structured_overlaps.py remains intact."""
    assert streams._derive_item_scope_id(explicit_scope="public", visibility="mount:vault") == "mount:vault"
    assert streams._derive_item_scope_id(explicit_scope="mount:vault", visibility="mount:other") == "local_private"
    assert streams._derive_item_scope_id(explicit_scope=None, visibility="confidential") == "local_private"


def test_clamp_explicit_meta_scope_conflicts_and_deferral() -> None:
    """_clamp_explicit_meta_scope preserves _SCOPE_CONFLICT and excludes policy-only tags."""
    assert streams._clamp_explicit_meta_scope({"scope_id": "mount:vault", "private": True}) == _CONFLICT
    assert streams._clamp_explicit_meta_scope({"scope_id": "mount:vault", "is_private": "yes"}) == _CONFLICT
    assert streams._clamp_explicit_meta_scope({"scope_id": "mount:vault", "local_private": "1"}) == _CONFLICT
    assert streams._clamp_explicit_meta_scope({"scope_id": "mount:vault", "stream": "private"}) == _CONFLICT
    assert streams._clamp_explicit_meta_scope({"scope_id": "mount:vault"}, explicit_private=True) == _CONFLICT
    assert (
        streams._clamp_explicit_meta_scope({"scope_id": "mount:alpha", "visibility": "mount:beta"})
        == _CONFLICT
    )
    assert (
        streams._clamp_explicit_meta_scope({"scope_id": "mount:beta"}, extra_scope="mount:alpha")
        == _CONFLICT
    )
    assert (
        streams._clamp_explicit_meta_scope({"scope_id": "mount:vault", "visibility": "confidential"})
        == _CONFLICT
    )
    assert (
        streams._clamp_explicit_meta_scope({"scope_id": "mount:vault", "visibility": "public"})
        == "mount:vault"
    )
    assert streams._clamp_explicit_meta_scope({"visibility": "tracked"}) == "repo_private"
    assert streams._clamp_explicit_meta_scope({"visibility": True}) == "local_private"
    assert (
        streams._clamp_explicit_meta_scope({"scope_id": "mount:vault", "tags": ["crm"]})
        == "mount:vault"
    )
    assert streams._clamp_explicit_meta_scope({"scope_id": "bad scope!!!"}) == "local_private"
    assert (
        streams._clamp_explicit_meta_scope({"scope_id": "bad scope!!!", "visibility": "mount:vault"})
        == _CONFLICT
    )


def _make_r38_conflict_repo(base: Path) -> Path:
    repo = base / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "streams:\n"
            "  - id: specs\n"
            "    kind: epics_dir\n"
            "    path: specs\n"
            "    visibility: public\n"
            "  - id: vault_notes\n"
            "    kind: markdown_dir\n"
            "    path: vault_notes\n"
            "    visibility: mount:vault\n"
            "  - id: conflict_stream\n"
            "    kind: epics_dir\n"
            "    path: conflict_epics\n"
            "    scope_id: mount:alpha\n"
            "    visibility: mount:beta\n"
        ),
    )

    # EPIC_031_VP: scope_id: mount:vault + private: true -> _SCOPE_CONFLICT
    ep_vp = repo / "specs" / "EPIC_031_VP"
    _write(
        ep_vp / "_cns" / "EPIC.md",
        "---\nid: EPIC_031_VP\ntitle: VP Conflict Epic\nstatus: active\nscope_id: mount:vault\nprivate: true\n---\n",
    )
    _write(
        ep_vp / "_cns" / "work" / "C1-VP.md",
        (
            "---\n"
            "id: C1-VP\n"
            "title: VP Card\n"
            "status: done\n"
            "evidence:\n"
            "  - missing/vp_proof.txt\n"
            "---\nVP_CARD_TOK\n"
        ),
    )

    # EPIC_032_AB: scope_id: mount:alpha + visibility: mount:beta -> _SCOPE_CONFLICT
    ep_ab = repo / "specs" / "EPIC_032_AB"
    _write(
        ep_ab / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_032_AB\n"
            "title: AB Conflict Epic\n"
            "status: active\n"
            "scope_id: mount:alpha\n"
            "visibility: mount:beta\n"
            "---\n"
        ),
    )
    _write(
        ep_ab / "_cns" / "work" / "C1-AB.md",
        (
            "---\n"
            "id: C1-AB\n"
            "title: AB Card\n"
            "status: done\n"
            "evidence:\n"
            "  - missing/ab_proof.txt\n"
            "---\nAB_CARD_TOK\n"
        ),
    )
    _write(
        ep_ab / "_cns" / "DECISIONS.md",
        (
            "# Decisions\n\n"
            "## D-20261219-032 — AB Conflict Decision\n"
            "- **Date/Time (ET):** 2026-12-19 10:00 ET\n"
            "- **Decision:** AB_DEC_TOK\n"
        ),
    )

    # EPIC_033_PUB: public epic containing conflicting cards and a valid public card
    ep_pub = repo / "specs" / "EPIC_033_PUB"
    _write(
        ep_pub / "_cns" / "EPIC.md",
        "---\nid: EPIC_033_PUB\ntitle: Public Epic\nstatus: active\n---\n",
    )
    _write(
        ep_pub / "_cns" / "work" / "C1-PUB.md",
        "---\nid: C1-PUB\ntitle: Public Card\nstatus: todo\n---\nPUB_CARD_TOK\n",
    )
    _write(
        ep_pub / "_cns" / "work" / "C2-CARD-AB.md",
        (
            "---\n"
            "id: C2-CARD-AB\n"
            "title: Card AB Conflict\n"
            "status: done\n"
            "scope_id: mount:alpha\n"
            "visibility: mount:beta\n"
            "evidence:\n"
            "  - missing/card_ab.txt\n"
            "---\nCARD_AB_TOK\n"
        ),
    )
    _write(
        ep_pub / "_cns" / "work" / "C3-CARD-VP.md",
        (
            "---\n"
            "id: C3-CARD-VP\n"
            "title: Card VP Conflict\n"
            "status: done\n"
            "scope_id: mount:vault\n"
            "private: true\n"
            "evidence:\n"
            "  - missing/card_vp.txt\n"
            "---\nCARD_VP_TOK\n"
        ),
    )

    # EPIC_034_CRM: policy-only CRM tag inside mount:vault epic stays mount:vault
    ep_vcrm = repo / "specs" / "EPIC_034_CRM"
    _write(
        ep_vcrm / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_034_CRM\n"
            "title: Vault CRM Epic\n"
            "status: active\n"
            "scope_id: mount:vault\n"
            "tags: [crm]\n"
            "---\n"
        ),
    )
    _write(
        ep_vcrm / "_cns" / "work" / "C1-VCRM.md",
        (
            "---\n"
            "id: C1-VCRM\n"
            "title: Vault CRM Card\n"
            "status: todo\n"
            "tags: [crm]\n"
            "---\nVCRM_TOK\n"
        ),
    )

    # Notes inside mount:vault markdown_dir stream
    _write(
        repo / "vault_notes" / "crm_note.md",
        "---\ntitle: Vault CRM Note\ntags: [crm]\n---\nVAULT_CRM_NOTE_OK\n",
    )
    _write(
        repo / "vault_notes" / "conflict_note.md",
        (
            "---\n"
            "title: Conflict Note\n"
            "scope_id: mount:alpha\n"
            "visibility: mount:beta\n"
            "---\nCONFLICT_NOTE_LEAK\n"
        ),
    )

    # Epic inside conflicting stream
    ep_cs = repo / "conflict_epics" / "EPIC_035_CS"
    _write(
        ep_cs / "_cns" / "EPIC.md",
        "---\nid: EPIC_035_CS\ntitle: Conflicting Stream Epic\nstatus: active\n---\n",
    )
    _write(
        ep_cs / "_cns" / "work" / "C1-CS.md",
        "---\nid: C1-CS\ntitle: CS Card\nstatus: todo\n---\nCS_CARD_TOK\n",
    )
    return repo


def test_p1_r38_1_conflict_epics_cards_decisions_notes_hidden_from_all_viewers(tmp_path: Path) -> None:
    repo = _make_r38_conflict_repo(tmp_path)
    all_viewers = [
        cs.ViewerContext.public_only(),
        cs.ViewerContext.local_cli(),
        _v_vault(),
        _v_super_vault(),
        _v_alpha(),
        _v_beta(),
        _v_both_alpha_beta(),
    ]

    for viewer in all_viewers:
        snap = streams.collect_repo_snapshot(repo, viewer=viewer)
        epic_ids = {e["id"] for e in snap["epics"]}
        item_uids = {it["uid"] for it in snap["items"]}
        dec_uids = {d["uid"] for d in snap["decisions"]}
        stream_ids = {s["id"] for s in snap["streams"]}

        # EPIC_031_VP & EPIC_032_AB & conflict_stream must be hidden from every viewer.
        assert "EPIC_031_VP" not in epic_ids, viewer.viewer_id
        assert "EPIC_032_AB" not in epic_ids, viewer.viewer_id
        assert "EPIC_035_CS" not in epic_ids, viewer.viewer_id
        assert "conflict_stream" not in stream_ids, viewer.viewer_id

        assert "EPIC_031_VP/C1-VP" not in item_uids, viewer.viewer_id
        assert "EPIC_032_AB/C1-AB" not in item_uids, viewer.viewer_id
        assert "EPIC_033_PUB/C2-CARD-AB" not in item_uids, viewer.viewer_id
        assert "EPIC_033_PUB/C3-CARD-VP" not in item_uids, viewer.viewer_id
        assert "vault_notes/conflict_note" not in item_uids, viewer.viewer_id
        assert "EPIC_032_AB/D-20261219-032" not in dec_uids, viewer.viewer_id

        # Stale evidence scan must also exclude all conflicting epics & cards.
        stale = streams.scan_repo_stale_evidence(repo, viewer=viewer)
        stale_uids = {f"{s.get('epic_id')}/{s.get('card_id')}" for s in stale}
        assert "EPIC_031_VP/C1-VP" not in stale_uids, viewer.viewer_id
        assert "EPIC_032_AB/C1-AB" not in stale_uids, viewer.viewer_id
        assert "EPIC_033_PUB/C2-CARD-AB" not in stale_uids, viewer.viewer_id
        assert "EPIC_033_PUB/C3-CARD-VP" not in stale_uids, viewer.viewer_id

        # Private board scope must classify all conflicting epics & cards as private/blocked.
        pbs = streams.collect_private_board_scope(repo, viewer=viewer)
        assert "EPIC_031_VP" in pbs["priv_epic_names"], viewer.viewer_id
        assert "EPIC_032_AB" in pbs["priv_epic_names"], viewer.viewer_id
        assert "EPIC_031_VP/C1-VP" in pbs["priv_card_uids"], viewer.viewer_id
        assert "EPIC_032_AB/C1-AB" in pbs["priv_card_uids"], viewer.viewer_id
        assert "EPIC_033_PUB/C2-CARD-AB" in pbs["priv_card_uids"], viewer.viewer_id
        assert "EPIC_033_PUB/C3-CARD-VP" in pbs["priv_card_uids"], viewer.viewer_id

    # Policy-only CRM epic/card/note inside mount:vault stays visible to v_vault.
    snap_vault = streams.collect_repo_snapshot(repo, viewer=_v_vault())
    assert "EPIC_033_PUB" in {e["id"] for e in snap_vault["epics"]}
    assert "EPIC_033_PUB/C1-PUB" in {it["uid"] for it in snap_vault["items"]}
    assert "EPIC_034_CRM" in {e["id"] for e in snap_vault["epics"]}
    assert "EPIC_034_CRM/C1-VCRM" in {it["uid"] for it in snap_vault["items"]}
    assert "vault_notes/crm_note" in {it["uid"] for it in snap_vault["items"]}

    pbs_vault = streams.collect_private_board_scope(repo, viewer=_v_vault())
    assert "EPIC_034_CRM" not in pbs_vault["priv_epic_names"]
    assert "EPIC_034_CRM/C1-VCRM" not in pbs_vault["priv_card_uids"]

    # And stays hidden from public_only & local_cli.
    for other_v in (cs.ViewerContext.public_only(), cs.ViewerContext.local_cli()):
        snap_other = streams.collect_repo_snapshot(repo, viewer=other_v)
        assert "EPIC_034_CRM" not in {e["id"] for e in snap_other["epics"]}
        assert "EPIC_034_CRM/C1-VCRM" not in {it["uid"] for it in snap_other["items"]}


def test_p1_r38_3_sidecar_normalization_unit_and_traversal() -> None:
    """_normalize_sidecar_key/map normalize slashes, skip traversal, and merge duplicates."""
    assert streams._normalize_sidecar_key("specs/EPIC_030_STI/") == "specs/EPIC_030_STI"
    assert streams._normalize_sidecar_key("\\specs\\EPIC_030_STI\\") == "specs/EPIC_030_STI"
    assert streams._normalize_sidecar_key("") is None
    assert streams._normalize_sidecar_key("/") is None
    assert streams._normalize_sidecar_key(".") is None
    assert streams._normalize_sidecar_key("../secret") is None
    assert streams._normalize_sidecar_key("specs/../secret") is None

    merged = streams._normalize_sidecar_scope_map(
        {
            "specs/EPIC_030_STI/": "mount:vault",
            "/specs\\EPIC_050_DUP/": "mount:alpha",
            "specs/EPIC_050_DUP": "mount:beta",
            "../escape": "mount:evil",
            "/": "local_private",
        },
        cns_storage_git,
    )
    assert merged == {
        "specs/EPIC_030_STI": "mount:vault",
        "specs/EPIC_050_DUP": _CONFLICT,
    }

    assert (
        streams._sidecar_epic_scope_floor(
            {"specs/EPIC_030_STI/": "mount:vault"},
            "specs/EPIC_030_STI",
            cns_storage_git,
        )
        == "mount:vault"
    )
    assert (
        streams._sidecar_epic_scope_floor(
            {"specs/EPIC_050_DUP": "mount:alpha", "specs/EPIC_050_DUP/": "mount:beta"},
            "specs/EPIC_050_DUP/",
            cns_storage_git,
        )
        == _CONFLICT
    )
    assert (
        streams._sidecar_card_scope_floor(
            {
                "specs/EPIC_050_DUP/_cns/work/C1.md/": "mount:alpha",
                "specs\\EPIC_050_DUP\\_eos\\work\\C1.md": "mount:beta",
            },
            "specs/EPIC_050_DUP/_cns/work/C1.md",
            cns_storage_git,
        )
        == _CONFLICT
    )
    assert (
        streams._sidecar_epic_scope_floor(
            {"specs/EPIC_030_STI/": "mount:vault"},
            "../EPIC_030_STI",
            cns_storage_git,
        )
        is None
    )


def test_p1_r38_3_trailing_slash_sidecar_crm_vault_and_conflict(tmp_path: Path) -> None:
    """Trailing-slash sidecar keeps CRM card at mount:vault for v_vault and conflicts merge fail-closed."""
    repo = tmp_path / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "privacy:\n  repo_posture: public\n  force_private_tags:\n    - crm\n",
    )
    ep_dir = repo / "specs" / "EPIC_030_STI"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_030_STI\ntitle: Vault Sidecar Epic\nstatus: active\n---\n",
    )
    _write(
        ep_dir / "_cns" / "work" / "S1-CRM.md",
        "---\nid: S1-CRM\ntitle: CRM Card\nstatus: todo\ntags: [crm]\n---\nCRM_OK\n",
    )
    ep_dup = repo / "specs" / "EPIC_050_DUP"
    _write(
        ep_dup / "_cns" / "EPIC.md",
        "---\nid: EPIC_050_DUP\ntitle: Duplicate Sidecar Conflict\nstatus: active\n---\n",
    )
    _write(
        ep_dup / "_cns" / "work" / "D1-DUP.md",
        (
            "---\n"
            "id: D1-DUP\n"
            "title: Dup Card\n"
            "status: done\n"
            "evidence:\n"
            "  - missing/dup.txt\n"
            "---\nDUP_TOK\n"
        ),
    )

    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps(
            {
                "specs/EPIC_030_STI/": "mount:vault",
                "specs/EPIC_050_DUP": "mount:alpha",
                "specs/EPIC_050_DUP/": "mount:beta",
                "../ignored": "local_private",
            }
        ),
    )

    smap = streams._load_sidecar_scope_map(repo)
    assert smap["specs/EPIC_030_STI"] == "mount:vault"
    assert smap["specs/EPIC_050_DUP"] == _CONFLICT
    assert "../ignored" not in smap

    # v_vault sees EPIC_030_STI/S1-CRM (NOT in priv_card_uids!)
    pbs_vault = streams.collect_private_board_scope(repo, viewer=_v_vault())
    assert "EPIC_030_STI" not in pbs_vault["priv_epic_names"]
    assert "EPIC_030_STI/S1-CRM" not in pbs_vault["priv_card_uids"]

    snap_vault = streams.collect_repo_snapshot(repo, viewer=_v_vault())
    assert "EPIC_030_STI" in {e["id"] for e in snap_vault["epics"]}
    assert "EPIC_030_STI/S1-CRM" in {it["uid"] for it in snap_vault["items"]}

    # public_only does NOT see EPIC_030_STI or S1-CRM
    pbs_pub = streams.collect_private_board_scope(repo, viewer=cs.ViewerContext.public_only())
    assert "EPIC_030_STI" in pbs_pub["priv_epic_names"]
    assert "EPIC_030_STI/S1-CRM" in pbs_pub["priv_card_uids"]
    snap_pub = streams.collect_repo_snapshot(repo, viewer=cs.ViewerContext.public_only())
    assert "EPIC_030_STI" not in {e["id"] for e in snap_pub["epics"]}
    assert "EPIC_030_STI/S1-CRM" not in {it["uid"] for it in snap_pub["items"]}

    # Duplicate normalized sidecar keys block EPIC_050_DUP for ALL viewers including local_cli & alpha_beta
    for viewer in (cs.ViewerContext.local_cli(), _v_both_alpha_beta(), _v_super_vault()):
        pbs_v = streams.collect_private_board_scope(repo, viewer=viewer)
        assert "EPIC_050_DUP" in pbs_v["priv_epic_names"], viewer.viewer_id
        assert "EPIC_050_DUP/D1-DUP" in pbs_v["priv_card_uids"], viewer.viewer_id
        snap_v = streams.collect_repo_snapshot(repo, viewer=viewer)
        assert "EPIC_050_DUP" not in {e["id"] for e in snap_v["epics"]}, viewer.viewer_id
        stale_v = streams.scan_repo_stale_evidence(repo, viewer=viewer)
        assert "EPIC_050_DUP" not in {s.get("epic_id") for s in stale_v}, viewer.viewer_id
