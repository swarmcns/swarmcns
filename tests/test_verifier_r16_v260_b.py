"""Regression tests for Verifier Round-16 findings P1-R16-1 (part 3), P2-R16-1, and P2-R16-2."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_board  # noqa: E402
import cns_reflex  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import knowledge  # noqa: E402
from test_verifier_r12_v260_b import _make_r12_b_repo  # noqa: E402
from test_verifier_r9_v260_a import _write_card  # noqa: E402


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.chmod(path, 0o600)


def _merge_sidecar(repo: Path, dir_name: str, entries: dict[str, str]) -> Path:
    sc_path = repo / dir_name / "storage_scopes_default.json"
    existing: dict[str, str] = {}
    if sc_path.is_file():
        raw = json.loads(sc_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            scopes = raw.get("scopes") if isinstance(raw.get("scopes"), dict) else raw
            existing = {str(k): str(v) for k, v in scopes.items()}
    existing.update(entries)
    _write_json(sc_path, {"version": 1, "scopes": existing})
    return sc_path


def _write_reflex_config(repo: Path, rules: list[dict[str, Any]]) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    cfg["reflex"] = {
        "enabled": True,
        "rules": rules,
    }
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def _write_decisions(ep_dir: Path, content: str) -> None:
    dec_path = ep_dir / "_cns" / "DECISIONS.md"
    dec_path.parent.mkdir(parents=True, exist_ok=True)
    dec_path.write_text(content, encoding="utf-8")


def _write_claims(ep_dir: Path, claims: list[dict[str, Any]]) -> None:
    aud_dir = ep_dir / "_cns" / "audit"
    aud_dir.mkdir(parents=True, exist_ok=True)
    (aud_dir / "claims.yaml").write_text(
        yaml.safe_dump({"version": 1, "updated": "2026-12-19", "claims": claims}, sort_keys=False),
        encoding="utf-8",
    )


def _viewer(scopes: list[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id="test", visible=frozenset(scopes))


def test_p1_r16_1_part3_bare_epic_rel_sidecar_blocks_reflex_events_and_status(tmp_path: Path) -> None:
    """P1-R16-1 part 3: bare <ep_rel> sidecar blocks card & board events in evaluate_reflexes/reflex_tick/get_reflex_status."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pub2_ep = repo / "specs" / "EPIC_004_PB2"
    _write_card(
        pub2_ep,
        "S1-PUB2",
        "SecondPublicCard",
        status="todo",
        body="PUB2_SECRET_VAULT",
        extra_meta={"visibility": "public"},
    )
    _write_reflex_config(
        repo,
        [
            {
                "id": "r-ready",
                "event": "card_ready_unclaimed",
                "classification": "wake",
                "action": "wake_agent",
                "enabled": True,
            },
            {
                "id": "r-board",
                "event": "board_addressed_message",
                "classification": "wake",
                "action": "wake_agent",
                "enabled": True,
            },
        ],
    )
    # Narrow ONLY via bare <ep_rel> entry in .cns-local/storage_scopes_default.json.
    _merge_sidecar(repo, ".cns-local", {"specs/EPIC_004_PB2": "mount:vault"})

    cns_board.post_message(
        repo,
        from_agent="peer",
        message="@worker handle EPIC_004_PB2/S1-PUB2 vault task",
        epic="EPIC_004_PB2",
        card="S1-PUB2",
        kind="directive",
        to="@worker",
    )
    cns_board.post_message(
        repo,
        from_agent="peer",
        message="@worker handle bare S1-PUB2 vault task",
        card="S1-PUB2",
        kind="directive",
        to="@worker",
    )
    cns_board.post_message(
        repo,
        from_agent="peer",
        message="@worker handle rel-epic vault task",
        epic="specs/EPIC_004_PB2",
        kind="directive",
        to="@worker",
    )

    pub_viewer = _viewer(["public"])
    lp_viewer = _viewer(["public", "local_private"])
    mnt_viewer = _viewer(["public", "mount:vault"])

    for bad_viewer in (pub_viewer, lp_viewer):
        ev_res = cns_reflex.evaluate_reflexes(
            repo,
            dry_run=True,
            exclude_private=(bad_viewer is pub_viewer),
            viewer=bad_viewer,
        )
        blob = json.dumps(ev_res)
        assert "EPIC_004_PB2" not in blob
        assert "S1-PUB2" not in blob

        tick_res = cns_reflex.reflex_tick(
            repo,
            dry_run=True,
            exclude_private=(bad_viewer is pub_viewer),
            viewer=bad_viewer,
        )
        tick_blob = json.dumps(tick_res)
        assert "EPIC_004_PB2" not in tick_blob
        assert "S1-PUB2" not in tick_blob

    # Authorized mount:vault viewer retains its own epic card and board events (with scope_id).
    mnt_ev_res = cns_reflex.evaluate_reflexes(
        repo,
        dry_run=False,
        exclude_private=False,
        viewer=mnt_viewer,
    )
    mnt_blob = json.dumps(mnt_ev_res)
    assert "EPIC_004_PB2" in mnt_blob
    assert "S1-PUB2" in mnt_blob

    # State rows written for EPIC_004_PB2 must be hidden from public and local_private viewers,
    # even when referencing a bare <ep_rel> sidecar for a deleted/undiscovered epic.
    _merge_sidecar(repo, ".cns-local", {"specs/EPIC_999_GONE": "mount:vault"})
    state_path = repo / ".cns-local" / "reflex_state.json"
    st = json.loads(state_path.read_text(encoding="utf-8"))
    st.setdefault("dedup_history", []).append(
        {
            "fingerprint": "fp-gone-ep",
            "rule_id": "r-ready",
            "event_type": "card_ready_unclaimed",
            "classification": "wake",
            "epic_id": "EPIC_999_GONE",
            "card_id": "S1-GONE",
            "target_key": "EPIC_999_GONE/S1-GONE",
            "hop_key": "card:EPIC_999_GONE/S1-GONE",
            "card_hop_key": "card:EPIC_999_GONE/S1-GONE",
            "hop_count": 1,
            "private": False,
            "decision": "allow_wake",
            "timestamp": time.time(),
        }
    )
    _write_json(state_path, st)

    for bad_viewer in (pub_viewer, lp_viewer):
        st_res = cns_reflex.get_reflex_status(
            repo,
            exclude_private=(bad_viewer is pub_viewer),
            viewer=bad_viewer,
        )
        st_blob = json.dumps(st_res)
        assert "EPIC_004_PB2" not in st_blob
        assert "S1-PUB2" not in st_blob
        assert "EPIC_999_GONE" not in st_blob
        assert "S1-GONE" not in st_blob

    mnt_st = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=mnt_viewer)
    assert "EPIC_004_PB2" in json.dumps(mnt_st)
    assert "EPIC_999_GONE" in json.dumps(mnt_st)


def test_p1_r16_1_part3_dual_isolated_sidecar_and_corrupt_sidecar_fail_closed(tmp_path: Path) -> None:
    """Distinct isolated sidecar scopes narrow to local_private; corrupt/symlinked sidecars fail closed."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pub2_ep = repo / "specs" / "EPIC_004_PB2"
    _write_card(
        pub2_ep,
        "S1-PUB2",
        "SecondPublicCard",
        status="todo",
        body="DUAL_ISO_BODY",
        extra_meta={"visibility": "public"},
    )
    _write_reflex_config(
        repo,
        [{"id": "r-ready", "event": "card_ready_unclaimed", "classification": "wake", "action": "wake_agent", "enabled": True}],
    )
    # .cns-local says mount:vault, legacy .eos-local says mount:vault_b -> meet at local_private.
    _merge_sidecar(repo, ".cns-local", {"specs/EPIC_004_PB2": "mount:vault"})
    _merge_sidecar(repo, ".eos-local", {"specs/EPIC_004_PB2/_eos/EPIC.md": "mount:vault_b"})

    both_mounts = _viewer(["public", "mount:vault", "mount:vault_b"])
    lp_viewer = _viewer(["public", "local_private"])

    res_both = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=both_mounts)
    assert "EPIC_004_PB2" not in json.dumps(res_both)
    assert "S1-PUB2" not in json.dumps(res_both)

    # Round-34 fail-closed: conflicting isolated sidecars (mount:vault vs mount:vault_b) lock for ALL viewers (never widen to local_private).
    res_lp = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=lp_viewer)
    assert "EPIC_004_PB2" not in json.dumps(res_lp)
    assert "S1-PUB2" not in json.dumps(res_lp)

    # Corrupt sidecar fails closed in _collect_repo_events / evaluate_reflexes and get_reflex_status.
    (repo / ".cns-local" / "storage_scopes_default.json").write_text("{not valid json", encoding="utf-8")
    res_corrupt = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=lp_viewer)
    assert "EPIC_004_PB2" not in json.dumps(res_corrupt)
    assert "EPIC_001_PUB" not in json.dumps(res_corrupt)
    st_corrupt = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=lp_viewer)
    assert st_corrupt["ok"] is False
    assert st_corrupt["recent_events"] == []

    # Symlinked sidecar fails closed.
    target = tmp_path / "external_scopes.json"
    _write_json(target, {"version": 1, "scopes": {}})
    sc_link = repo / ".cns-local" / "storage_scopes_default.json"
    sc_link.unlink()
    sc_link.symlink_to(target)
    res_sym = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=lp_viewer)
    assert "EPIC_001_PUB" not in json.dumps(res_sym)
    st_sym = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=lp_viewer)
    assert st_sym["ok"] is False


def test_p2_r16_1_knowledge_coverage_preserves_decisions_and_claims_for_mount_and_repo_private(tmp_path: Path) -> None:
    """P2-R16-1: compute_provenance_coverage uses raw explicit visibility for decisions and claims."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pub2_ep = repo / "specs" / "EPIC_004_PB2"
    _write_card(
        pub2_ep,
        "S1-PUB2",
        "SecondPublicCard",
        status="done",
        body="VAULT_CARD_WITH_DEC",
        extra_meta={"decisions": ["D-20261219-01"]},
    )
    _write_decisions(
        pub2_ep,
        (
            "## D-20261219-01 — Vault decision\n"
            "- **Status:** active\n"
            "- **Rationale:** Scoped to epic sidecar.\n\n"
            "## D-20261219-02 — Explicit local_private decision\n"
            "- **Status:** active\n"
            "- **Visibility:** private\n"
            "- **Rationale:** Hidden from mount:vault.\n"
        ),
    )
    _write_claims(
        pub2_ep,
        [
            {
                "id": "CLM-001",
                "statement": "Vault claim without explicit visibility",
                "status": "supported",
            },
            {
                "id": "CLM-LP",
                "statement": "Explicitly local_private claim under vault epic",
                "status": "supported",
                "visibility": "private",
            },
        ],
    )
    _merge_sidecar(repo, ".cns-local", {"specs/EPIC_004_PB2/_cns/EPIC.md": "mount:vault"})

    # Also set up repo_private epic with linked done card, decision, and claim lacking explicit visibility.
    team_ep = repo / "specs" / "team" / "EPIC_002_STR"
    _write_card(
        team_ep,
        "S1-STR",
        "TeamRepoPrivCard",
        status="done",
        body="TEAM_CARD_WITH_DEC",
        extra_meta={"decisions": ["D-20261219-11"]},
    )
    _write_decisions(
        team_ep,
        "## D-20261219-11 — Team decision\n- **Status:** active\n- **Rationale:** Inherited repo_private.\n",
    )
    _write_claims(
        team_ep,
        [{"id": "CLM-T01", "statement": "Team claim inheriting repo_private", "status": "supported"}],
    )

    mnt_viewer = _viewer(["public", "mount:vault"])
    pub_viewer = _viewer(["public"])
    lp_viewer = _viewer(["public", "local_private"])
    rp_viewer = _viewer(["public", "repo_private"])

    cov_mnt = knowledge.compute_provenance_coverage(repo, epic_filter="EPIC_004_PB2", viewer=mnt_viewer)
    assert cov_mnt["by_kind"]["decision"]["total"] == 1  # D-20261219-01 retained; explicit visibility:private D-20261219-02 hidden
    assert cov_mnt["by_kind"]["claim"]["total"] == 1  # CLM-001 retained; explicit visibility:private CLM-LP hidden
    assert cov_mnt["by_kind"]["card"]["total"] == 1
    assert cov_mnt["by_kind"]["card"]["unlinked"] == 0
    assert [it for it in (cov_mnt.get("unlinked_tail") or []) if it.get("kind") == "card"] == []
    assert "D-20261219-02" not in json.dumps(cov_mnt)
    assert "CLM-LP" not in json.dumps(cov_mnt)

    for bad_viewer in (pub_viewer, lp_viewer):
        cov_bad = knowledge.compute_provenance_coverage(repo, epic_filter="EPIC_004_PB2", viewer=bad_viewer)
        assert cov_bad["by_kind"]["card"]["total"] == 0
        assert cov_bad["by_kind"]["decision"]["total"] == 0
        assert cov_bad["by_kind"]["claim"]["total"] == 0

    cov_rp = knowledge.compute_provenance_coverage(repo, epic_filter="EPIC_002_STR", viewer=rp_viewer)
    assert cov_rp["by_kind"]["decision"]["total"] == 1
    assert cov_rp["by_kind"]["claim"]["total"] == 1
    assert cov_rp["by_kind"]["card"]["total"] == 1
    assert cov_rp["by_kind"]["card"]["unlinked"] == 0

    cov_pub_rp = knowledge.compute_provenance_coverage(repo, epic_filter="EPIC_002_STR", viewer=pub_viewer)
    assert cov_pub_rp["by_kind"]["card"]["total"] == 0
    assert cov_pub_rp["by_kind"]["decision"]["total"] == 0
    assert cov_pub_rp["by_kind"]["claim"]["total"] == 0


def test_p2_r16_2_site_filter_reflex_status_strips_prefixes_and_cross_purges_maps() -> None:
    """P2-R16-2: _filter_reflex_status_for_viewer purges prefix-stripped and :: variants across all maps."""
    pub_viewer = _viewer(["public"])
    raw_reflex = {
        "ok": True,
        "recent_events": [
            {
                "event_type": "board_addressed_message",
                "epic_id": "EPIC_001_PUB",
                "card_id": "S1-PUB",
                "private": True,
                "target_key": "board:msg-direct-lp",
                "hop_key": "wake_on:board:msg-direct-lp",
                "card_hop_key": "card:msg-direct-lp",
                "summary": "LP event on public card",
            },
            {
                "event_type": "board_addressed_message",
                "epic_id": "EPIC_001_PUB",
                "card_id": "S1-PUB",
                "private": True,
                "target_key": "",
                "hop_key": "r1::msg-suffix-lp",
                "summary": "LP event with suffix-only hop_key",
            },
            {
                "event_type": "board_addressed_message",
                "epic_id": "EPIC_001_PUB",
                "card_id": "S1-PUB",
                "private": False,
                "target_key": "board:msg-pub",
                "hop_key": "wake_on:board:msg-pub",
                "summary": "Visible public event",
            },
        ],
        "dedup_history_count": 3,
        "card_hops": {
            "board:msg-direct-lp": 1,
            "msg-direct-lp": 1,
            "wake_on:board:msg-direct-lp": 1,
            "card:msg-direct-lp": 1,
            "msg-suffix-lp": 1,
            "board:msg-pub": 2,
        },
        "hop_counts": {
            "board:msg-direct-lp": 1,
            "msg-direct-lp": 1,
            "r1::msg-direct-lp": 1,
            "r1::board:msg-direct-lp": 1,
            "r1::msg-suffix-lp": 1,
            "msg-pub": 2,
        },
        "last_fired_at": {
            "r1::msg-direct-lp": 123.0,
            "r1::board:msg-direct-lp": 124.0,
            "r1::wake_on:board:msg-direct-lp": 125.0,
            "msg-direct-lp": 126.0,
            "r1::msg-suffix-lp": 127.0,
            "r1::board:msg-pub": 200.0,
            "r1::msg-other-pub": 201.0,
        },
    }

    filtered = cns_site._filter_reflex_status_for_viewer(
        raw_reflex,
        private_epic_names=set(),
        private_rel_prefixes=[],
        private_card_uids=set(),
        private_only_card_ids=set(),
        viewer=pub_viewer,
        check_is_private_flag=True,
    )

    assert len(filtered["recent_events"]) == 1
    assert filtered["recent_events"][0]["target_key"] == "board:msg-pub"
    assert filtered["dedup_history_count"] == 1
    assert filtered["card_hops"] == {"board:msg-pub": 2}
    assert filtered["hop_counts"] == {"msg-pub": 2}
    assert filtered["last_fired_at"] == {
        "r1::board:msg-pub": 200.0,
        "r1::msg-other-pub": 201.0,
    }
