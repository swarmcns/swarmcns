"""Regression tests for Round-33 finding P1-R33-2 (isolated stream visibility preservation)."""

from __future__ import annotations

import json
import logging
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

import cns_housekeep  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_recall  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_isolated_stream_repo(
    base: Path,
    *,
    stream_extra_yaml: str = "",
    stream_visibility: str = "mount:vault",
    epic_extra_fm: str = "",
) -> tuple[Path, Path, Path]:
    repo = base / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: vault_stream\n"
            "    path: specs/EPIC_030_STI\n"
            f"    visibility: {stream_visibility}\n"
            f"{stream_extra_yaml}"
        ),
    )
    ep_dir = repo / "specs" / "EPIC_030_STI"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_030_STI\n"
            "title: Isolated Stream Epic\n"
            "status: active\n"
            f"{epic_extra_fm}"
            "---\n"
            "# EPIC_030_STI\n"
        ),
    )
    card_path = _write(
        ep_dir / "_cns" / "work" / "S1-STI.md",
        (
            "---\n"
            "id: S1-STI\n"
            "title: S1-STI Isolated Forgotten Card\n"
            "status: ready\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "updated: 2020-01-01\n"
            "---\n"
            "# S1-STI\n\n"
            "UNIQUE_STI_VAULT_TOKEN_R33_B\n\n"
            "## Acceptance criteria\n"
            "- [ ] Verify isolated stream visibility.\n"
        ),
    )
    return repo, ep_dir, card_path


def _assert_isolated_stream_end_to_end(repo: Path, ep_dir: Path, card_path: Path) -> None:
    v_cli = cs.ViewerContext.local_cli()
    v_pub = cs.ViewerContext.public_only()
    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))

    # 1. cns_privacy preserves canonical isolated scope string and private=False
    streams = cns_privacy._load_all_configured_streams(repo)
    assert len(streams) == 1
    assert streams[0]["_normalized_visibility"] == "mount:vault"
    assert streams[0]["private"] is False
    assert cns_privacy.is_epic_in_private_stream(repo, ep_dir) is False

    # 2. cns_housekeep resolves mount:vault, hides from local_cli/public, shows to mount:vault
    assert cns_housekeep._resolve_epic_scope_id(repo, ep_dir) == "mount:vault"
    res_cli = cns_housekeep.run_housekeep(repo, mode="report", viewer=v_cli, exclude_private=False)
    res_pub = cns_housekeep.run_housekeep(repo, mode="report", viewer=v_pub, exclude_private=False)
    res_vault = cns_housekeep.run_housekeep(repo, mode="report", viewer=v_vault, exclude_private=False)
    assert "EPIC_030_STI" not in json.dumps(res_cli.get("tier2_cards") or [])
    assert "S1-STI" not in json.dumps(res_cli.get("tier2_cards") or [])
    assert "EPIC_030_STI" not in json.dumps(res_pub.get("tier2_cards") or [])
    assert "EPIC_030_STI" in json.dumps(res_vault.get("tier2_cards") or [])

    # 3. GitPlainStore.read returns Readable to mount:vault and Locked(scope_id='mount:vault') to local_cli
    store = cns_storage_git.GitPlainStore(repo_root=repo)
    ref_obj = cs.ObjRef(backend="git_plain", mount="default", logical_key="specs/EPIC_030_STI/_cns/work/S1-STI.md")
    rd_cli = store.read(ref_obj, viewer=v_cli)
    rd_vault = store.read(ref_obj, viewer=v_vault)
    assert isinstance(rd_cli, cs.Locked), rd_cli
    assert rd_cli.scope_id == "mount:vault"
    assert isinstance(rd_vault, cs.Readable), rd_vault
    assert rd_vault.scope_id == "mount:vault"
    assert card_path.exists()

    # 4. cns_recall.query_recall hides from local_cli and serves to mount:vault
    q_cli = cns_recall.query_recall(
        repo,
        "UNIQUE_STI_VAULT_TOKEN_R33_B",
        viewer=v_cli,
        exclude_private=False,
        refresh=True,
    )
    q_vault = cns_recall.query_recall(
        repo,
        "UNIQUE_STI_VAULT_TOKEN_R33_B",
        viewer=v_vault,
        exclude_private=False,
        refresh=False,
    )
    hits_cli = [
        (h.get("doc_id"), h.get("scope_id"))
        for g in (q_cli.get("groups") or {}).values()
        for h in g
    ]
    hits_vault = [
        (h.get("doc_id"), h.get("scope_id"))
        for g in (q_vault.get("groups") or {}).values()
        for h in g
    ]
    assert hits_cli == [], hits_cli
    assert ("card:EPIC_030_STI/S1-STI", "mount:vault") in hits_vault, hits_vault

    # 5. cns_mcp._epic_scope_info preserves mount:vault
    assert cns_mcp._epic_scope_info(repo, ep_dir) == (True, "mount:vault")


def test_r33_2_repro1_stream_visibility_mount_vault_preserved(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Repro 1: stream with visibility: mount:vault stays mount:vault across all surfaces (no spurious warnings)."""
    repo, ep_dir, card_path = _make_isolated_stream_repo(tmp_path)
    with caplog.at_level(logging.WARNING, logger="cns_privacy"):
        _assert_isolated_stream_end_to_end(repo, ep_dir, card_path)
    assert not any("Unrecognized visibility" in rec.message for rec in caplog.records)


def test_r33_2_repro2_stream_visibility_and_scope_id_mount_vault(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Repro 2: stream with both scope_id: mount:vault and visibility: mount:vault does not collide."""
    repo, ep_dir, card_path = _make_isolated_stream_repo(
        tmp_path,
        stream_extra_yaml="    scope_id: mount:vault\n",
    )
    with caplog.at_level(logging.WARNING, logger="cns_privacy"):
        _assert_isolated_stream_end_to_end(repo, ep_dir, card_path)
    assert not any("Unrecognized visibility" in rec.message for rec in caplog.records)


@pytest.mark.parametrize(
    ("raw_vis", "expected"),
    [
        ("Mount:Vault", "mount:vault"),
        ("tenant:org:team", "tenant:org:team"),
        ("stream:alpha", "stream:alpha"),
    ],
)
def test_r33_2_isolated_stream_variants_and_no_epic_widening(
    tmp_path: Path,
    raw_vis: str,
    expected: str,
) -> None:
    """Canonical lowercase isolated visibility is preserved and EPIC.md visibility: public cannot widen it."""
    repo, ep_dir, _card_path = _make_isolated_stream_repo(
        tmp_path,
        stream_visibility=raw_vis,
        epic_extra_fm="visibility: public\n",
    )
    streams = cns_privacy._load_all_configured_streams(repo)
    assert streams[0]["_normalized_visibility"] == expected
    assert streams[0]["private"] is False
    assert cns_housekeep._resolve_epic_scope_id(repo, ep_dir) == expected
    assert cns_mcp._epic_scope_info(repo, ep_dir) == (True, expected)
    store = cns_storage_git.GitPlainStore(repo_root=repo)
    ref_obj = cs.ObjRef(backend="git_plain", mount="default", logical_key="specs/EPIC_030_STI/_cns/work/S1-STI.md")
    rd_cli = store.read(ref_obj, viewer=cs.ViewerContext.local_cli())
    rd_iso = store.read(
        ref_obj,
        viewer=cs.ViewerContext(viewer_id="iso", visible=frozenset({"public", expected})),
    )
    assert isinstance(rd_cli, cs.Locked) and rd_cli.scope_id == expected
    assert isinstance(rd_iso, cs.Readable) and rd_iso.scope_id == expected


def test_r33_2_conflicting_and_invalid_stream_visibility_fail_closed(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Conflicting isolated/private/scope_id stream declarations and invalid visibility fail closed."""
    # 1. visibility: mount:vault + scope_id: mount:other -> conflict
    repo_conflict, ep_conflict, _ = _make_isolated_stream_repo(
        tmp_path / "conflict",
        stream_extra_yaml="    scope_id: mount:other\n",
    )
    assert cns_housekeep._resolve_epic_scope_id(repo_conflict, ep_conflict) == cns_housekeep._SCOPE_CONFLICT
    assert cns_mcp._epic_scope_info(repo_conflict, ep_conflict) == (True, cns_mcp._SCOPE_CONFLICT)
    store_c = cns_storage_git.GitPlainStore(repo_root=repo_conflict)
    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))
    ref_obj = cs.ObjRef(backend="git_plain", mount="default", logical_key="specs/EPIC_030_STI/_cns/work/S1-STI.md")
    assert isinstance(
        store_c.read(ref_obj, viewer=v_vault),
        cs.Locked,
    )

    # 2. visibility: mount:vault + explicit private: true -> conflict
    repo_priv, ep_priv, _ = _make_isolated_stream_repo(
        tmp_path / "explicit_priv",
        stream_extra_yaml="    private: true\n",
    )
    assert cns_housekeep._resolve_epic_scope_id(repo_priv, ep_priv) == cns_housekeep._SCOPE_CONFLICT
    assert cns_mcp._epic_scope_info(repo_priv, ep_priv) == (True, cns_mcp._SCOPE_CONFLICT)
    store_p = cns_storage_git.GitPlainStore(repo_root=repo_priv)
    assert isinstance(
        store_p.read(ref_obj, viewer=v_vault),
        cs.Locked,
    )

    # 3. invalid isolated visibility mount:a..b -> warns and clamps to local_private
    repo_bad, ep_bad, _ = _make_isolated_stream_repo(
        tmp_path / "invalid",
        stream_visibility="mount:a..b",
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cns_privacy"):
        streams_bad = cns_privacy._load_all_configured_streams(repo_bad)
    assert streams_bad[0]["_normalized_visibility"] == "local_private"
    assert streams_bad[0]["private"] is True
    assert any("Unrecognized visibility 'mount:a..b'" in rec.message for rec in caplog.records)
    assert cns_housekeep._resolve_epic_scope_id(repo_bad, ep_bad) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_mcp._epic_scope_info(repo_bad, ep_bad) == (True, cs.SCOPE_LOCAL_PRIVATE)
