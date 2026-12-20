"""Regression tests for Round-32 finding P1-R32-2 and cns_privacy._is_git_repo (P1-R32-3)."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
TESTS_DIR = ROOT / "tests"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import cns_board  # noqa: E402
import cns_housekeep  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage as cs  # noqa: E402
from test_verifier_r30_b import _make_p1_r30_2_repo, _write  # noqa: E402


def _make_forgotten_card(card_path: Path, cid: str, extra_fm: str = "") -> Path:
    return _write(
        card_path,
        (
            "---\n"
            f"id: {cid}\n"
            f"title: {cid} Forgotten Card\n"
            "status: ready\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "updated: 2020-01-01\n"
            f"{extra_fm}"
            "---\n"
            f"# {cid}\n\n"
            "## Acceptance criteria\n"
            "- [ ] Verify scope isolation.\n"
        ),
    )


def test_r32_2_boundary_conflict_vs_intra_card_conflict(tmp_path: Path) -> None:
    """Boundary conflicts yield _SCOPE_CONFLICT (hidden from all); intra-card conflicts clamp to local_private."""
    repo = _make_p1_r30_2_repo(tmp_path)

    # 1. S2-OTHER-IN-VAULT (mount:other) inside EPIC_020_MNT (mount:vault) -> boundary conflict
    mnt_work = repo / "specs" / "EPIC_020_MNT" / "_cns" / "work"
    _make_forgotten_card(mnt_work / "S2-OTHER-IN-VAULT.md", "S2-OTHER-IN-VAULT", "scope_id: mount:other\n")
    _make_forgotten_card(mnt_work / "S2-LP-IN-VAULT.md", "S2-LP-IN-VAULT", "visibility: local_private\n")

    # 2. Intra-card frontmatter conflict inside EPIC_001_PUB -> local_private
    pub_work = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work"
    _make_forgotten_card(
        pub_work / "S1-INTRA-CONFLICT.md",
        "S1-INTRA-CONFLICT",
        "scope_id: mount:vault\nvisibility: tenant:org:team\n",
    )

    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))
    v_other = cs.ViewerContext(viewer_id="other", visible=frozenset({"public", "mount:other"}))
    v_tenant = cs.ViewerContext(viewer_id="tenant", visible=frozenset({"public", "tenant:org:team"}))
    v_cli = cs.ViewerContext.local_cli()

    idx_vault = cns_housekeep._collect_scope_visibility_index(repo, v_vault)
    assert idx_vault["card_scopes"]["EPIC_020_MNT/S2-OTHER-IN-VAULT"] == cns_housekeep._SCOPE_CONFLICT
    assert idx_vault["card_scopes"]["EPIC_020_MNT/S2-LP-IN-VAULT"] == cns_housekeep._SCOPE_CONFLICT
    assert idx_vault["card_scopes"]["EPIC_001_PUB/S1-INTRA-CONFLICT"] == cns_housekeep._SCOPE_CONFLICT

    for viewer in (v_vault, v_other, v_tenant, v_cli):
        idx = cns_housekeep._collect_scope_visibility_index(repo, viewer)
        assert "EPIC_020_MNT/S2-OTHER-IN-VAULT" in idx["out_of_scope_card_uids"], viewer.viewer_id
        assert "EPIC_020_MNT/S2-LP-IN-VAULT" in idx["out_of_scope_card_uids"], viewer.viewer_id
        assert "EPIC_001_PUB/S1-INTRA-CONFLICT" in idx["out_of_scope_card_uids"], viewer.viewer_id

        res = cns_housekeep.run_housekeep(
            repo,
            mode="report",
            viewer=viewer,
            exclude_private=False,
        )
        t2_json = json.dumps(res.get("tier2_cards") or [])
        assert "S2-OTHER-IN-VAULT" not in t2_json, f"Leaked to {viewer.viewer_id}: {t2_json}"
        assert "S2-LP-IN-VAULT" not in t2_json, f"Leaked to {viewer.viewer_id}: {t2_json}"
        assert "S1-INTRA-CONFLICT" not in t2_json, f"Leaked intra-conflict to {viewer.viewer_id}: {t2_json}"

    # _collect_private_card_scope includes both boundary conflicts and intra-card local_private
    priv_uids, _priv_by_ep = cns_housekeep._collect_private_card_scope(repo)
    assert "EPIC_020_MNT/S2-OTHER-IN-VAULT" in priv_uids
    assert "EPIC_020_MNT/S2-LP-IN-VAULT" in priv_uids
    assert "EPIC_001_PUB/S1-INTRA-CONFLICT" in priv_uids


def test_r32_2_storage_default_scope_and_submount_floors(tmp_path: Path) -> None:
    """storage.default_scope and storage.mounts.*.default_scope floors redact EPIC_001_PUB from public_only."""
    repo = _make_p1_r30_2_repo(tmp_path / "default_floor")
    _make_forgotten_card(
        repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-PUB-OLD.md",
        "S1-PUB-OLD",
    )
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "storage:\n"
            "  default_backend: git_plain\n"
            "  default_scope: mount:vault\n"
        ),
    )

    assert cns_housekeep._resolve_epic_scope_id(repo, repo / "specs" / "EPIC_001_PUB") == "mount:vault"
    # repo_private + tags:crm under default_scope: mount:vault stays mount:vault (never leaks to local_cli)
    assert cns_housekeep._resolve_epic_scope_id(repo, repo / "specs" / "EPIC_015_RPCRM") == "mount:vault"
    # Explicit local_private epic under default_scope: mount:vault -> _SCOPE_CONFLICT
    _write(
        repo / "specs" / "EPIC_025_LP" / "_cns" / "EPIC.md",
        "---\nid: EPIC_025_LP\ntitle: Local Private Conflict\nstatus: active\nvisibility: local_private\n---\n# LP\n",
    )
    assert (
        cns_housekeep._resolve_epic_scope_id(repo, repo / "specs" / "EPIC_025_LP")
        == cns_housekeep._SCOPE_CONFLICT
    )

    res_pub = cns_housekeep.run_housekeep(
        repo,
        mode="report",
        viewer=cs.ViewerContext.public_only(),
        exclude_private=True,
    )
    t2_pub = json.dumps(res_pub.get("tier2_cards") or [])
    assert "EPIC_001_PUB" not in t2_pub
    assert "EPIC_015_RPCRM" not in t2_pub
    assert "EPIC_025_LP" not in t2_pub

    # POSIX sub-mount scoped to specs/EPIC_001_PUB
    repo_sub = _make_p1_r30_2_repo(tmp_path / "submount_floor")
    _make_forgotten_card(
        repo_sub / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-PUB-OLD.md",
        "S1-PUB-OLD",
    )
    _write(
        repo_sub / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "storage:\n"
            "  default_backend: git_plain\n"
            "  mounts:\n"
            "    vault_pub:\n"
            "      backend: git_plain\n"
            "      root: specs/EPIC_001_PUB\n"
            "      default_scope: mount:vault\n"
        ),
    )
    assert cns_housekeep._resolve_epic_scope_id(repo_sub, repo_sub / "specs" / "EPIC_001_PUB") == "mount:vault"
    res_sub = cns_housekeep.run_housekeep(
        repo_sub,
        mode="report",
        viewer=cs.ViewerContext.public_only(),
        exclude_private=True,
    )
    assert "EPIC_001_PUB" not in json.dumps(res_sub.get("tier2_cards") or [])


def test_r32_2_epic_dir_sidecar_and_ancestor_conflict(tmp_path: Path) -> None:
    """Epic-dir sidecar key specs/EPIC_001_PUB protects the epic; conflicting dir vs EPIC.md yields _SCOPE_CONFLICT."""
    repo = _make_p1_r30_2_repo(tmp_path)
    _make_forgotten_card(
        repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-PUB-OLD.md",
        "S1-PUB-OLD",
    )

    sidecar = repo / ".cns-local" / "storage_scopes_default.json"
    _write(sidecar, json.dumps({"specs/EPIC_001_PUB": "mount:vault"}))

    assert cns_housekeep._resolve_epic_scope_id(repo, repo / "specs" / "EPIC_001_PUB") == "mount:vault"
    res_pub = cns_housekeep.run_housekeep(
        repo,
        mode="report",
        viewer=cs.ViewerContext.public_only(),
        exclude_private=True,
    )
    assert "EPIC_001_PUB" not in json.dumps(res_pub.get("tier2_cards") or [])

    # Conflicting dir vs EPIC.md sidecar -> _SCOPE_CONFLICT (hidden from both mount:vault and mount:other)
    _write(
        sidecar,
        json.dumps(
            {
                "specs/EPIC_001_PUB": "mount:vault",
                "specs/EPIC_001_PUB/_cns/EPIC.md": "mount:other",
            }
        ),
    )
    assert (
        cns_housekeep._resolve_epic_scope_id(repo, repo / "specs" / "EPIC_001_PUB")
        == cns_housekeep._SCOPE_CONFLICT
    )
    for vis in ({"public", "mount:vault"}, {"public", "mount:other"}):
        res_v = cns_housekeep.run_housekeep(
            repo,
            mode="report",
            viewer=cs.ViewerContext(viewer_id="v", visible=frozenset(vis)),
            exclude_private=False,
        )
        assert "EPIC_001_PUB" not in json.dumps(res_v.get("tier2_cards") or [])


def test_r32_2_corrupt_and_symlinked_sidecar_fail_closed_no_crash_no_prune(tmp_path: Path) -> None:
    """Corrupt or symlinked storage_scopes_default.json fails closed without crashing or pruning board reservations."""
    repo = _make_p1_r30_2_repo(tmp_path / "corrupt_repo")
    # Seed an expired reservation to verify Tier-1 prune_stale_board does not run fail-open
    cns_board.reserve_card(
        repo,
        epic_dir=repo / "specs" / "EPIC_001_PUB",
        stage="S9",
        agent="tester",
        ttl_seconds=1,
    )
    # Force reservation expired in reservations.json
    res_file = repo / ".cns-board" / "reservations.json"
    if not res_file.is_file():
        res_file = repo / ".eos-board" / "reservations.json"
    data = json.loads(res_file.read_text(encoding="utf-8"))
    for rec in (data.get("reservations") or {}).values():
        if isinstance(rec, dict):
            rec["expires_at"] = "2020-01-01T00:00:00+00:00"
    res_file.write_text(json.dumps(data), encoding="utf-8")

    # 1. Corrupt JSON sidecar
    sidecar = _write(repo / ".cns-local" / "storage_scopes_default.json", "{not-valid-json")
    idx = cns_housekeep._collect_scope_visibility_index(repo, cs.ViewerContext.public_only())
    assert idx["scope_config_ok"] is False
    assert "EPIC_001_PUB" in idx["out_of_scope_ids"]
    priv_ids, _ = cns_housekeep._collect_private_scope(repo)
    assert "EPIC_001_PUB" in priv_ids

    res = cns_housekeep.run_housekeep(
        repo,
        mode="auto_do",
        apply=True,
        viewer=cs.ViewerContext.public_only(),
        exclude_private=True,
    )
    assert res["ok"] is False
    assert res["status"] == "scope_config_error"
    assert res["tier1_actions"] == []
    assert res["tier2_cards"] == []
    assert res["errors"]
    assert len(cns_board.list_reservations(repo, include_expired=True)) >= 1

    # 2. Symlinked sidecar
    target = _write(tmp_path / "external_scopes.json", json.dumps({"specs/EPIC_001_PUB": "public"}))
    sidecar.unlink()
    sidecar.symlink_to(target)
    res_sym = cns_housekeep.run_housekeep(
        repo,
        mode="report",
        viewer=cs.ViewerContext.public_only(),
        exclude_private=True,
    )
    assert res_sym["ok"] is False
    assert res_sym["status"] == "scope_config_error"
    assert res_sym["tier1_actions"] == []
    assert res_sym["tier2_cards"] == []


def test_r32_2_classify_content_privacy_isolated_visibility_no_warning(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """classify_content_privacy recognizes tenant:org:team without spurious warning; mount:a..b still warns."""
    repo = _make_p1_r30_2_repo(tmp_path)
    s1_tenant = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-TENANT.md"
    s1_bad = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-BADVIS.md"

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cns_privacy"):
        res_ten = cns_privacy.classify_content_privacy(
            s1_tenant.read_text(encoding="utf-8"),
            rel_path="specs/EPIC_001_PUB/_cns/work/S1-TENANT.md",
            repo_root=repo,
        )
    assert res_ten["content_class"] == "local_private_only"
    assert not any("Unrecognized visibility" in rec.message for rec in caplog.records)

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cns_privacy"):
        res_bad = cns_privacy.classify_content_privacy(
            s1_bad.read_text(encoding="utf-8"),
            rel_path="specs/EPIC_001_PUB/_cns/work/S1-BADVIS.md",
            repo_root=repo,
        )
    assert res_bad["content_class"] == "local_private_only"
    assert any("Unrecognized visibility 'mount:a..b'" in rec.message for rec in caplog.records)


def test_r32_3_privacy_is_git_repo_rejects_uninitialized_home_git(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """cns_privacy._is_git_repo returns False on a non-Git workspace under an uninitialized $HOME/.git."""
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    subprocess.run(["git", "init", str(fake_home)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(fake_home), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(fake_home), "config", "user.name", "Test"], check=True)
    _write(fake_home / ".bashrc", "# home\n")
    subprocess.run(["git", "-C", str(fake_home), "add", ".bashrc"], check=True)
    subprocess.run(["git", "-C", str(fake_home), "commit", "-m", "init"], check=True, capture_output=True)

    cns_ws = fake_home / "projects" / "cns_only_ws"
    _write(cns_ws / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    _write(cns_ws / "specs" / "CNS_HOME.md", "# CNS Home\n")

    monkeypatch.setenv("HOME", str(fake_home))
    assert cns_privacy._is_git_repo(cns_ws) is False
    report = cns_privacy.check_privacy(cns_ws)
    assert report["is_git_repo"] is False
