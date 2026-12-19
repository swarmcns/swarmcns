"""Regression tests for Round-31 finding P1-R31-2 (cns_housekeep + cns_privacy)."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
TESTS_DIR = ROOT / "tests"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import cns_housekeep  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage as cs  # noqa: E402
import epic  # noqa: E402
from test_verifier_r30_b import _make_p1_r30_2_repo, _write  # noqa: E402


def test_housekeep_scope_index_and_private_card_scope_preserve_isolated_and_aliases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Isolated mount/tenant cards stay in their scopes; epic display/frontmatter aliases are indexed."""
    repo = _make_p1_r30_2_repo(tmp_path)

    pub_idx = cns_housekeep._collect_scope_visibility_index(repo, cs.ViewerContext.public_only())
    assert pub_idx["card_scopes"]["EPIC_001_PUB/S1-MNT-CRM"] == "mount:vault"
    assert pub_idx["card_scopes"]["EPIC_001_PUB/S1-TENANT"] == "tenant:org:team"
    assert pub_idx["card_scopes"]["EPIC_001_PUB/S1-BADVIS"] == "local_private"
    assert pub_idx["card_scopes"]["EPIC_001_PUB/S1-RP-CRM"] == "local_private"
    assert pub_idx["card_scopes"]["EPIC_001_PUB/S1-RP-OK"] == "repo_private"

    assert pub_idx["epic_scopes"]["EPIC_015_RPCRM"] == "local_private"
    assert pub_idx["epic_scopes"]["EPIC_015_RPC"] == "local_private"
    assert "EPIC_015_RPCRM" in pub_idx["out_of_scope_ids"]
    assert "EPIC_015_RPC" in pub_idx["out_of_scope_ids"]
    assert "EPIC_010_CRM" in pub_idx["out_of_scope_ids"]
    assert "EPIC_020_MNT" in pub_idx["out_of_scope_ids"]

    for hidden_uid in (
        "EPIC_001_PUB/S1-MNT-CRM",
        "EPIC_001_PUB/S1-TENANT",
        "EPIC_001_PUB/S1-BADVIS",
        "EPIC_001_PUB/S1-RP-CRM",
        "EPIC_001_PUB/S1-RP-OK",
        "EPIC_015_RPCRM/S1-RP-CHILD",
        "EPIC_015_RPC/S1-RP-CHILD",
        "EPIC_010_CRM/S1-CRM-ONLY",
        "EPIC_020_MNT/S1-MNT-ONLY",
    ):
        assert hidden_uid in pub_idx["out_of_scope_card_uids"]

    # Cleared mount:vault viewer can see S1-MNT-CRM (policy crm must not collapse it to local_private)
    mnt_viewer = cs.ViewerContext(
        viewer_id="mnt-user",
        visible=frozenset({"public", "mount:vault"}),
    )
    mnt_idx = cns_housekeep._collect_scope_visibility_index(repo, mnt_viewer)
    assert "EPIC_001_PUB/S1-MNT-CRM" not in mnt_idx["out_of_scope_card_uids"]
    assert "EPIC_020_MNT/S1-MNT-ONLY" not in mnt_idx["out_of_scope_card_uids"]
    assert "EPIC_001_PUB/S1-RP-CRM" in mnt_idx["out_of_scope_card_uids"]
    assert "EPIC_001_PUB/S1-TENANT" in mnt_idx["out_of_scope_card_uids"]

    # Cleared tenant:org:team viewer can see S1-TENANT
    ten_viewer = cs.ViewerContext(
        viewer_id="tenant-user",
        visible=frozenset({"public", "tenant:org:team"}),
    )
    ten_idx = cns_housekeep._collect_scope_visibility_index(repo, ten_viewer)
    assert "EPIC_001_PUB/S1-TENANT" not in ten_idx["out_of_scope_card_uids"]
    assert "EPIC_001_PUB/S1-MNT-CRM" in ten_idx["out_of_scope_card_uids"]
    assert "EPIC_001_PUB/S1-BADVIS" in ten_idx["out_of_scope_card_uids"]

    # _collect_private_scope includes display alias EPIC_015_RPC and excludes mount:vault epic
    priv_ids, _priv_rels = cns_housekeep._collect_private_scope(repo)
    assert {"EPIC_010_CRM", "EPIC_015_RPCRM", "EPIC_015_RPC"} <= priv_ids
    assert "EPIC_020_MNT" not in priv_ids

    # _collect_private_card_scope includes genuine local_private cards, not isolated mount/tenant cards
    priv_uids, _priv_by_ep = cns_housekeep._collect_private_card_scope(repo)
    assert "EPIC_001_PUB/S1-RP-CRM" in priv_uids
    assert "EPIC_001_PUB/S1-BADVIS" in priv_uids
    assert "EPIC_010_CRM/S1-CRM-ONLY" in priv_uids
    assert "EPIC_015_RPCRM/S1-RP-CHILD" in priv_uids
    assert "EPIC_015_RPC/S1-RP-CHILD" in priv_uids
    assert "EPIC_001_PUB/S1-MNT-CRM" not in priv_uids
    assert "EPIC_001_PUB/S1-TENANT" not in priv_uids
    assert "EPIC_020_MNT/S1-MNT-ONLY" not in priv_uids
    assert "EPIC_001_PUB/S1-RP-OK" not in priv_uids

    # Frontmatter id/epic_id alias different from folder name is registered too
    custom_ep = repo / "specs" / "EPIC_030_ALIAS" / "_cns"
    _write(
        custom_ep / "EPIC.md",
        (
            "---\n"
            "id: EPIC_CUSTOM_ID\n"
            "epic_id: EPIC_ALT_ID\n"
            "title: Alias Private Epic\n"
            "status: active\n"
            "visibility: local_private\n"
            "---\n"
            "# Alias Private Epic\n"
        ),
    )
    alias_idx = cns_housekeep._collect_scope_visibility_index(repo, cs.ViewerContext.public_only())
    assert {"EPIC_030_ALIAS", "EPIC_030_ALI", "EPIC_CUSTOM_ID", "EPIC_ALT_ID"} <= alias_idx["out_of_scope_ids"]
    priv_ids2, _ = cns_housekeep._collect_private_scope(repo)
    assert {"EPIC_030_ALIAS", "EPIC_030_ALI", "EPIC_CUSTOM_ID", "EPIC_ALT_ID"} <= priv_ids2

    # Symlink card and locked card without isolated scope fail closed to local_private
    pub_work = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work"
    outside_target = _write(tmp_path / "outside_secret.md", "---\nid: S1-SYM\ntitle: Secret\n---\n# Secret\n")
    sym_card = pub_work / "S1-SYM.md"
    sym_card.symlink_to(outside_target)
    sym_idx = cns_housekeep._collect_scope_visibility_index(repo, cs.ViewerContext.public_only())
    assert sym_idx["card_scopes"]["EPIC_001_PUB/S1-SYM"] == "local_private"
    assert "EPIC_001_PUB/S1-SYM" in sym_idx["out_of_scope_card_uids"]
    priv_uids_sym, _ = cns_housekeep._collect_private_card_scope(repo)
    assert "EPIC_001_PUB/S1-SYM" in priv_uids_sym

    locked_card = _write(
        pub_work / "S1-LOCKED-NO-SCOPE.md",
        "---\nid: S1-LOCKED-NO-SCOPE\ntitle: Locked\nstatus: ready\n---\n# Locked\n",
    )
    real_parse_card = epic.parse_card

    def _fake_parse_card(path: Path, *args, **kwargs):
        if Path(path) == locked_card:
            return SimpleNamespace(
                id="S1-LOCKED-NO-SCOPE",
                error="artifact locked: insufficient_viewer_clearance",
                read_state="locked",
                scope_id=None,
                meta={},
            )
        return real_parse_card(path, *args, **kwargs)

    monkeypatch.setattr(epic, "parse_card", _fake_parse_card)
    lock_idx = cns_housekeep._collect_scope_visibility_index(repo, cs.ViewerContext.public_only())
    assert lock_idx["card_scopes"]["EPIC_001_PUB/S1-LOCKED-NO-SCOPE"] == "local_private"
    priv_uids_lock, _ = cns_housekeep._collect_private_card_scope(repo)
    assert "EPIC_001_PUB/S1-LOCKED-NO-SCOPE" in priv_uids_lock


def test_run_housekeep_public_only_redacts_policy_and_isolated_cards(tmp_path: Path) -> None:
    """run_housekeep(..., viewer=public_only(), exclude_private=True) leaks zero protected cards/epics."""
    repo = _make_p1_r30_2_repo(tmp_path)
    res = cns_housekeep.run_housekeep(
        repo,
        mode="report",
        viewer=cs.ViewerContext.public_only(),
        exclude_private=True,
    )
    t2_json = json.dumps(res.get("tier2_cards") or [])
    t3_json = json.dumps(res.get("tier3_escalations") or [])
    combined = f"{t2_json}\n{t3_json}"

    for forbidden in (
        "EPIC_010_CRM",
        "EPIC_015_RPCRM",
        "EPIC_015_RPC",
        "EPIC_020_MNT",
        "S1-CRM-ONLY",
        "S1-RP-CHILD",
        "S1-MNT-ONLY",
        "S1-RP-CRM",
        "S1-RP-OK",
        "S1-MNT-CRM",
        "S1-TENANT",
        "S1-BADVIS",
        "force_private_tags",
    ):
        assert forbidden not in combined, f"Leaked {forbidden!r} to public_only: {combined}"


def test_cns_privacy_isolated_visibility_no_false_priv00_or_priv06_warning(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """check_privacy and check_priv06_references recognize tenant:org:team while failing closed on mount:a..b."""
    repo = _make_p1_r30_2_repo(tmp_path)

    for strict_mode, expected_bad_sev in ((True, "error"), (False, "warning")):
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="cns_privacy"):
            report = cns_privacy.check_privacy(repo, strict=strict_mode)

        priv00 = [f for f in report["findings"] if f.get("code") == "PRIV-00"]
        assert not any("S1-TENANT" in str(f.get("path") or "") for f in priv00), priv00
        assert not any("tenant:org:team" in rec.message for rec in caplog.records)

        bad_priv00 = [f for f in priv00 if "S1-BADVIS" in str(f.get("path") or "")]
        assert len(bad_priv00) == 1
        assert bad_priv00[0]["severity"] == expected_bad_sev
        assert any("mount:a..b" in rec.message for rec in caplog.records)

    # Direct check_priv06_references: tenant:org:team logs no warning yet still flags local_private path leak
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cns_privacy"):
        ten_findings = cns_privacy.check_priv06_references(
            repo,
            card_path="specs/EPIC_001_PUB/_cns/work/S1-TENANT.md",
            meta={"id": "S1-TENANT", "visibility": "tenant:org:team"},
            body="See .cns-local/private/secret.md for raw notes.\n",
        )
    assert not any("Unrecognized visibility" in rec.message for rec in caplog.records)
    assert any(f.get("code") == "PRIV-06" for f in ten_findings)

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cns_privacy"):
        bad_findings = cns_privacy.check_priv06_references(
            repo,
            card_path="specs/EPIC_001_PUB/_cns/work/S1-BADVIS.md",
            meta={"id": "S1-BADVIS", "visibility": "mount:a..b"},
            body="See .cns-local/private/secret.md for raw notes.\n",
        )
    assert any("Unrecognized visibility 'mount:a..b'" in rec.message for rec in caplog.records)
    assert any(f.get("code") == "PRIV-06" for f in bad_findings)
