"""Round 41 verifier regression tests for P1-R41-1 (core storage/knowledge), P2-R41-2 (cns_digest), and P2-R41-3 (cns_privacy/cns_storage_git)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_digest  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import knowledge  # noqa: E402
import streams  # noqa: E402


def _viewer(vid: str, *scopes: str) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id=vid, visible=frozenset(scopes))


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _seed_epic(
    repo: Path,
    epic_id: str,
    *,
    rel_parent: str = "specs",
    card_id: str = "C1-TST",
    card_body: str = "SECRET_CARD_BODY",
    epic_fm_extra: str = "",
) -> Path:
    ep = repo / rel_parent / epic_id
    meta = ep / "_cns"
    _write(
        meta / "EPIC.md",
        f"---\nid: {epic_id}\ntitle: {epic_id} Title\nstatus: active\n{epic_fm_extra}---\n\n# {epic_id}\n",
    )
    _write(
        meta / "work" / f"{card_id}.md",
        f"---\nid: {card_id}\ntitle: {card_id} Title\nstatus: todo\n---\n\n{card_body}\n",
    )
    return ep


# ---------------------------------------------------------------------------
# P1-R41-1: Sidecar mixed-case normalization & invalid value fail-closed
# ---------------------------------------------------------------------------


def test_sidecar_mixed_case_mount_vault_git_and_streams(tmp_path: Path) -> None:
    repo = tmp_path / "repo_sc_case"
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    _seed_epic(repo, "EPIC_040_SEC", card_id="C1-SEC", card_body="VAULT_ONLY_TOKEN_41")
    _seed_epic(repo, "EPIC_041_PUB", card_id="C1-PUB", card_body="PUBLIC_OK_TOKEN_41")
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_SEC": "Mount:Vault"}),
    )

    store = cns_storage_git.GitPlainStore(repo)
    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _viewer("v_vault", "public", "mount:vault")

    sec_ref = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_040_SEC/_cns/work/C1-SEC.md")
    pub_ref = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_041_PUB/_cns/work/C1-PUB.md")

    assert store.stat(sec_ref, viewer=v_vault).scope_id == "mount:vault"
    res_vault = store.read(sec_ref, viewer=v_vault)
    assert isinstance(res_vault, cns_storage.Readable)
    assert "VAULT_ONLY_TOKEN_41" in str(res_vault.content)
    res_cli = store.read(sec_ref, viewer=v_cli)
    assert isinstance(res_cli, cns_storage.Locked)
    assert res_cli.scope_id == "mount:vault"
    res_pub = store.read(sec_ref, viewer=v_pub)
    assert isinstance(res_pub, cns_storage.Locked)
    assert res_pub.scope_id == "mount:vault"

    res_ok = store.read(pub_ref, viewer=v_pub)
    assert isinstance(res_ok, cns_storage.Readable)
    assert "PUBLIC_OK_TOKEN_41" in str(res_ok.content)

    # streams snapshot shares GitPlainStore sidecar handling.
    snap_cli = streams.collect_repo_snapshot(repo, viewer=v_cli)
    snap_vault = streams.collect_repo_snapshot(repo, viewer=v_vault)
    assert "VAULT_ONLY_TOKEN_41" not in json.dumps(snap_cli)
    assert "C1-SEC" not in json.dumps(snap_cli)
    assert "C1-SEC" in json.dumps(snap_vault)


@pytest.mark.parametrize(
    "bad_val",
    ["mount:bad/scope", "", "   ", 123, True, None, ["mount:vault"], cns_storage_git._SCOPE_CONFLICT],
)
def test_sidecar_invalid_value_raises_storage_error(tmp_path: Path, bad_val: Any) -> None:
    repo = tmp_path / "repo_sc_bad"
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    _seed_epic(repo, "EPIC_040_SEC", card_id="C1-SEC", card_body="BAD_SIDECAR_TOKEN_41")
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_SEC": bad_val}),
    )

    store = cns_storage_git.GitPlainStore(repo)
    sec_ref = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_040_SEC/_cns/work/C1-SEC.md")
    v_cli = cns_storage.ViewerContext.local_cli()
    with pytest.raises(cns_storage.StorageError):
        store.stat(sec_ref, viewer=v_cli)
    with pytest.raises(cns_storage.StorageError):
        store.read(sec_ref, viewer=v_cli)


def test_knowledge_coverage_sidecar_mixed_case_and_invalid_fail_closed(tmp_path: Path) -> None:
    repo = tmp_path / "repo_know_sc"
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    ep_sec = _seed_epic(repo, "EPIC_040_SEC", card_id="C1-SEC", card_body="VAULT_COV_TOKEN_41")
    ep_pub = _seed_epic(repo, "EPIC_041_PUB", card_id="C1-PUB", card_body="PUB_COV_TOKEN_41")
    _write(
        ep_sec / "_cns" / "audit" / "claims.yaml",
        "version: 1\nclaims:\n  - id: CLM-SEC-040\n    title: Vault Claim\n    verdict: verified\n",
    )
    _write(
        ep_pub / "_cns" / "audit" / "claims.yaml",
        "version: 1\nclaims:\n  - id: CLM-PUB-041\n    title: Public Claim\n    verdict: verified\n",
    )
    sidecar = _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_SEC": "Mount:Vault"}),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _viewer("v_vault", "public", "mount:vault")

    cov_pub = knowledge.compute_provenance_coverage(repo, viewer=v_pub)
    cov_cli = knowledge.compute_provenance_coverage(repo, viewer=v_cli)
    cov_vault = knowledge.compute_provenance_coverage(repo, viewer=v_vault)

    assert "CLM-SEC-040" not in json.dumps(cov_pub)
    assert "CLM-SEC-040" not in json.dumps(cov_cli)
    assert "CLM-PUB-041" in json.dumps(cov_pub) or cov_pub["outputs_total"] == 1
    assert "EPIC_040_SEC" not in json.dumps(cov_cli)
    assert cov_vault["outputs_total"] == 2
    assert "CLM-SEC-040" in json.dumps(cov_vault)
    assert "EPIC_040_SEC" in json.dumps(cov_vault)

    for bad_val in ("mount:bad/scope", "", "   ", 123, None):
        _write(sidecar, json.dumps({"specs/EPIC_040_SEC": bad_val}))
        cov_bad_cli = knowledge.compute_provenance_coverage(repo, viewer=v_cli)
        cov_bad_vault = knowledge.compute_provenance_coverage(repo, viewer=v_vault)
        assert cov_bad_cli["outputs_total"] == 0
        assert cov_bad_vault["outputs_total"] == 0
        assert "CLM-SEC-040" not in json.dumps(cov_bad_cli)
        assert "EPIC_041_PUB" not in json.dumps(cov_bad_cli)


# ---------------------------------------------------------------------------
# P2-R41-2: cns_digest._should_skip_locked_scope handles scope_conflict
# ---------------------------------------------------------------------------


def test_digest_skips_scope_conflict_without_crashing(tmp_path: Path) -> None:
    v_cli = cns_storage.ViewerContext.local_cli()
    conflict_exc = cns_storage.ArtifactLockedError(
        cns_storage.ObjRef("git_plain", "default", "specs/VAULT_CONF/EPIC_090/_cns/EPIC.md"),
        scope_id="local_private",
        reason="scope_conflict",
    )
    assert v_cli.can_see("local_private") is True
    assert (
        cns_digest._should_skip_locked_scope(conflict_exc, exclude_private=False, viewer=v_cli)
        is True
    )
    assert (
        cns_digest._should_skip_locked_scope(conflict_exc, exclude_private=True, viewer=v_cli)
        is True
    )

    repo = tmp_path / "repo_digest_conf"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: s_conf\n"
            "    kind: epics_dir\n"
            "    path: specs/VAULT_CONF\n"
            "    scope_id: mount:vault\n"
            "    is_private: true\n"
        ),
    )
    _seed_epic(repo, "EPIC_090_CF", rel_parent="specs/VAULT_CONF", card_id="C-CF", card_body="CONF_SECRET_41")
    _seed_epic(repo, "EPIC_091_PUB", rel_parent="specs", card_id="C-OK", card_body="PUB_DIGEST_OK_41")

    weekly = cns_digest.build_weekly_digest(repo, exclude_private=False, viewer=v_cli)
    strategy = cns_digest.build_strategy_digest(repo, exclude_private=False, viewer=v_cli)

    assert "CONF_SECRET_41" not in json.dumps(weekly)
    assert "EPIC_090_CF" not in json.dumps(weekly)
    assert "CONF_SECRET_41" not in json.dumps(strategy)
    assert "EPIC_090_CF" not in json.dumps(strategy)
    assert "EPIC_091_PUB" in json.dumps(strategy)


# ---------------------------------------------------------------------------
# P2-R41-3: Truthy private flag parsing across cns_privacy & cns_storage_git
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("false_val", ['"false"', '"no"', '"0"', "false"])
def test_stream_string_false_private_not_coerced_to_local_private(tmp_path: Path, false_val: str) -> None:
    repo = tmp_path / "repo_str_false"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: pub_str_false\n"
            "    kind: epics_dir\n"
            "    path: specs/PUB_ST\n"
            "    scope_id: PUBLIC\n"
            f"    private: {false_val}\n"
            "  - id: mv_str_false\n"
            "    kind: epics_dir\n"
            "    path: specs/MV_ST\n"
            "    scope_id: Mount:Vault\n"
            f"    private: {false_val}\n"
        ),
    )
    ep_pub = _seed_epic(repo, "EPIC_010_PUB", rel_parent="specs/PUB_ST", card_id="C-PUB", card_body="STR_FALSE_PUB")
    ep_mv = _seed_epic(repo, "EPIC_020_MV", rel_parent="specs/MV_ST", card_id="C-MV", card_body="STR_FALSE_MV")

    loaded_streams = cns_privacy._load_all_configured_streams(repo)
    by_id = {s["id"]: s for s in loaded_streams}
    assert by_id["pub_str_false"].get("_normalized_visibility") != "local_private"
    assert by_id["pub_str_false"]["private"] is not True
    assert by_id["mv_str_false"].get("_normalized_visibility") != "local_private"
    assert by_id["mv_str_false"]["private"] is not True

    assert cns_privacy.is_epic_in_private_stream(repo, ep_pub) is False
    assert cns_privacy.is_epic_in_private_stream(repo, ep_mv) is False
    assert cns_privacy.list_private_streams(repo) == []

    store = cns_storage_git.GitPlainStore(repo)
    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _viewer("v_vault", "public", "mount:vault")

    pub_ref = cns_storage.ObjRef("git_plain", "default", "specs/PUB_ST/EPIC_010_PUB/_cns/work/C-PUB.md")
    mv_ref = cns_storage.ObjRef("git_plain", "default", "specs/MV_ST/EPIC_020_MV/_cns/work/C-MV.md")

    assert store.stat(pub_ref, viewer=v_pub).scope_id == "public"
    res_pub = store.read(pub_ref, viewer=v_pub)
    assert isinstance(res_pub, cns_storage.Readable)
    assert "STR_FALSE_PUB" in str(res_pub.content)

    # Mount:Vault + private: "false" stays mount:vault (NOT _SCOPE_CONFLICT).
    assert store.stat(mv_ref, viewer=v_vault).scope_id == "mount:vault"
    res_mv = store.read(mv_ref, viewer=v_vault)
    assert isinstance(res_mv, cns_storage.Readable)
    assert "STR_FALSE_MV" in str(res_mv.content)
    res_cli = store.read(mv_ref, viewer=v_cli)
    assert isinstance(res_cli, cns_storage.Locked)
    assert res_cli.scope_id == "mount:vault"
    assert res_cli.reason == "insufficient_viewer_clearance"


@pytest.mark.parametrize("true_val", ['"true"', '"yes"', '"1"', "true"])
def test_stream_string_true_private_remains_local_private_and_conflicts_with_vault(
    tmp_path: Path, true_val: str
) -> None:
    repo = tmp_path / "repo_str_true"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: lp_str_true\n"
            "    kind: epics_dir\n"
            "    path: specs/LP_ST\n"
            f"    private: {true_val}\n"
            "  - id: mv_str_true\n"
            "    kind: epics_dir\n"
            "    path: specs/MV_CF\n"
            "    scope_id: Mount:Vault\n"
            f"    private: {true_val}\n"
        ),
    )
    ep_lp = _seed_epic(repo, "EPIC_010_LP", rel_parent="specs/LP_ST", card_id="C-LP", card_body="STR_TRUE_LP")
    ep_cf = _seed_epic(repo, "EPIC_020_CF", rel_parent="specs/MV_CF", card_id="C-CF", card_body="STR_TRUE_CF")

    loaded_streams = cns_privacy._load_all_configured_streams(repo)
    by_id = {s["id"]: s for s in loaded_streams}
    assert by_id["lp_str_true"]["_normalized_visibility"] == "local_private"
    assert by_id["lp_str_true"]["private"] is True
    assert cns_privacy.is_epic_in_private_stream(repo, ep_lp) is True
    assert cns_privacy.is_epic_in_private_stream(repo, ep_cf) is True

    store = cns_storage_git.GitPlainStore(repo)
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _viewer("v_vault", "public", "mount:vault")

    lp_ref = cns_storage.ObjRef("git_plain", "default", "specs/LP_ST/EPIC_010_LP/_cns/work/C-LP.md")
    cf_ref = cns_storage.ObjRef("git_plain", "default", "specs/MV_CF/EPIC_020_CF/_cns/work/C-CF.md")

    assert store.stat(lp_ref, viewer=v_cli).scope_id == "local_private"
    res_cf_vault = store.read(cf_ref, viewer=v_vault)
    assert isinstance(res_cf_vault, cns_storage.Locked)
    assert res_cf_vault.reason == "scope_conflict"
    res_cf_cli = store.read(cf_ref, viewer=v_cli)
    assert isinstance(res_cf_cli, cns_storage.Locked)
    assert res_cf_cli.reason == "scope_conflict"


def test_epic_meta_string_false_private_and_move_guard(tmp_path: Path) -> None:
    repo = tmp_path / "repo_meta_false"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: not_priv\n"
            "    kind: epics_dir\n"
            "    path: specs/NOT_PRIV\n"
            '    private: "false"\n'
        ),
    )
    ep = _seed_epic(
        repo,
        "EPIC_030_META",
        rel_parent="specs/NOT_PRIV",
        epic_fm_extra='private: "false"\n',
    )
    card_file = ep / "_cns" / "work" / "C1-TST.md"
    assert cns_privacy.is_epic_meta_private(ep) is False
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_privacy.move_card_to_private_stream(repo, card_path=card_file, target_stream_id="not_priv")
