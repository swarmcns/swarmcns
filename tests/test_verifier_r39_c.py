"""Regression tests for Round-39 P1-R39-3: stream is_private / local_private cross-seam clamping."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

FRAMEWORK_DIR = Path(__file__).resolve().parent.parent / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_housekeep  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git as cs_git  # noqa: E402
import streams  # noqa: E402


def _make_secret_stream_repo(tmp_path: Path, stream_entry: dict[str, object]) -> tuple[Path, Path]:
    """Create a minimal repo with a configured stream containing EPIC_035_ST and a stale card."""
    import yaml

    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "streams": [stream_entry],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8"
    )
    rel_stream = str(stream_entry["path"])
    ep_dir = repo / rel_stream / "EPIC_035_ST"
    work_dir = ep_dir / "_cns" / "work"
    work_dir.mkdir(parents=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_035_ST\ntitle: Stream Test Epic\nstatus: active\n---\n\nStream epic body.\n",
        encoding="utf-8",
    )
    card_path = work_dir / "C1-ST.md"
    card_path.write_text(
        "---\n"
        "id: C1-ST\n"
        "title: Stream Card Secret\n"
        "status: done\n"
        "evidence:\n"
        "  - missing_artifact_for_stale_check.txt\n"
        "---\n\n"
        "SECRET_STREAM_PAYLOAD_999\n",
        encoding="utf-8",
    )
    return repo, card_path


def _vault_viewer() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="vault_user",
        visible=frozenset({cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE, "mount:vault"}),
    )


def _super_vault_viewer() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="super_vault_user",
        visible=frozenset(
            {cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE, cs.SCOPE_LOCAL_PRIVATE, "mount:vault"}
        ),
    )


def _snapshot_epic_ids(snap: dict[str, object]) -> set[str]:
    epics = snap.get("epics") or []
    return {str(e.get("epic_id") or e.get("id") or e.get("name") or "") for e in epics if isinstance(e, dict)}


@pytest.mark.parametrize(
    "priv_fields",
    [
        {"is_private": True},
        {"local_private": True},
        {"is_private": "yes"},
        {"local_private": "1"},
        {"private": False, "is_private": True},
        {"private": False, "local_private": True},
        {"visibility": "public", "is_private": True},
    ],
)
def test_stream_is_private_and_local_private_hide_from_restricted_viewers(
    tmp_path: Path, priv_fields: dict[str, object]
) -> None:
    stream_entry = {
        "id": "s1",
        "kind": "epics_dir",
        "path": "specs/SECRET_STREAM",
        **priv_fields,
    }
    repo, _card_path = _make_secret_stream_repo(tmp_path, stream_entry)
    card_ref = cs.ObjRef.local("specs/SECRET_STREAM/EPIC_035_ST/_cns/work/C1-ST.md")
    store = cs_git.GitPlainStore(repo)

    for viewer in (cs.ViewerContext.public_only(), _vault_viewer()):
        res = store.read(card_ref, viewer=viewer)
        assert isinstance(res, cs.Locked), f"Expected Locked for {viewer.viewer_id}, got {type(res).__name__}"
        stale = streams.scan_repo_stale_evidence(repo, viewer=viewer)
        assert stale == [], f"Expected empty stale evidence for {viewer.viewer_id}, got {stale!r}"
        snap = streams.collect_repo_snapshot(repo, viewer=viewer)
        assert "EPIC_035_ST" not in _snapshot_epic_ids(snap)
        assert "SECRET_STREAM_PAYLOAD_999" not in json.dumps(snap)

    # Pure local_private (no mount conflict) remains accessible to local_cli
    res_local = store.read(card_ref, viewer=cs.ViewerContext.local_cli())
    assert isinstance(res_local, cs.Readable)
    assert "SECRET_STREAM_PAYLOAD_999" in res_local.content
    snap_local = streams.collect_repo_snapshot(repo, viewer=cs.ViewerContext.local_cli())
    assert "EPIC_035_ST" in _snapshot_epic_ids(snap_local)
    stale_local = streams.scan_repo_stale_evidence(repo, viewer=cs.ViewerContext.local_cli())
    assert any("C1-ST" in str(it.get("uid") or it.get("card_id") or "") for it in stale_local)


@pytest.mark.parametrize(
    "conflict_fields",
    [
        {"scope_id": "mount:vault", "is_private": True},
        {"scope_id": "mount:vault", "local_private": True},
        {"visibility": "mount:vault", "is_private": True},
        {"visibility": "mount:vault", "local_private": True},
        {"scope_id": "mount:vault", "private": False, "is_private": True},
        {"visibility": "public", "scope_id": "mount:vault", "is_private": True},
    ],
)
def test_stream_isolated_scope_plus_local_private_flag_conflicts_for_all_viewers(
    tmp_path: Path, conflict_fields: dict[str, object]
) -> None:
    stream_entry = {
        "id": "s1",
        "kind": "epics_dir",
        "path": "specs/SECRET_STREAM",
        **conflict_fields,
    }
    repo, _card_path = _make_secret_stream_repo(tmp_path, stream_entry)
    card_ref = cs.ObjRef.local("specs/SECRET_STREAM/EPIC_035_ST/_cns/work/C1-ST.md")
    store = cs_git.GitPlainStore(repo)

    all_viewers = (
        cs.ViewerContext.public_only(),
        cs.ViewerContext.local_cli(),
        _vault_viewer(),
        _super_vault_viewer(),
    )
    assert store._infer_stream_scope(card_ref.logical_key) == cs_git._SCOPE_CONFLICT
    for viewer in all_viewers:
        res = store.read(card_ref, viewer=viewer)
        assert isinstance(res, cs.Locked), f"Expected Locked for {viewer.viewer_id}, got {type(res).__name__}"
        assert res.reason == "scope_conflict"
        snap = streams.collect_repo_snapshot(repo, viewer=viewer)
        assert "EPIC_035_ST" not in _snapshot_epic_ids(snap)
        assert "SECRET_STREAM_PAYLOAD_999" not in json.dumps(snap)
        stale = streams.scan_repo_stale_evidence(repo, viewer=viewer)
        assert stale == [], f"Expected empty stale evidence for {viewer.viewer_id}, got {stale!r}"

    # MCP and Housekeep also treat conflicted stream as conflicting / hidden
    ep_dir = repo / "specs" / "SECRET_STREAM" / "EPIC_035_ST"
    mcp_priv, mcp_scope = cns_mcp._epic_scope_info(repo, ep_dir)
    assert mcp_priv is True
    assert mcp_scope == cs_git._SCOPE_CONFLICT
    hk_scope = cns_housekeep._resolve_epic_scope_id(repo, ep_dir)
    assert hk_scope == cs_git._SCOPE_CONFLICT


def test_stream_mixed_case_mount_scope_preserved_in_git_plain_store(tmp_path: Path) -> None:
    stream_entry = {
        "id": "s_mnt",
        "kind": "epics_dir",
        "path": "specs/VAULT_STREAM",
        "scope_id": "Mount:Vault",
    }
    repo, _card_path = _make_secret_stream_repo(tmp_path, stream_entry)
    card_ref = cs.ObjRef.local("specs/VAULT_STREAM/EPIC_035_ST/_cns/work/C1-ST.md")
    store = cs_git.GitPlainStore(repo)

    for denied in (cs.ViewerContext.public_only(), cs.ViewerContext.local_cli()):
        res = store.read(card_ref, viewer=denied)
        assert isinstance(res, cs.Locked)
        assert res.scope_id == "mount:vault"
    res_ok = store.read(card_ref, viewer=_vault_viewer())
    assert isinstance(res_ok, cs.Readable)
    assert "SECRET_STREAM_PAYLOAD_999" in res_ok.content


def test_cns_privacy_helpers_honor_is_private_and_local_private(tmp_path: Path) -> None:
    stream_entry = {
        "id": "s1",
        "kind": "epics_dir",
        "path": "specs/SECRET_STREAM",
        "is_private": True,
    }
    repo, _card_path = _make_secret_stream_repo(tmp_path, stream_entry)
    ep_dir = repo / "specs" / "SECRET_STREAM" / "EPIC_035_ST"

    assert cns_privacy.is_epic_in_private_stream(repo, ep_dir) is True
    priv_streams = cns_privacy.list_private_streams(repo)
    assert [s["id"] for s in priv_streams] == ["s1"]
    assert cns_privacy._stream_entry_is_private_for_pin({"id": "s1", "is_private": True}) is True
    assert cns_privacy._stream_entry_is_private_for_pin({"id": "s1", "local_private": True}) is True

    ep_meta_dir = tmp_path / "ep_meta"
    (ep_meta_dir / "_cns").mkdir(parents=True)
    (ep_meta_dir / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_999_LP\nlocal_private: true\n---\n\nBody.\n", encoding="utf-8"
    )
    assert cns_privacy.is_epic_meta_private(ep_meta_dir) is True

    (ep_meta_dir / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_999_IP\nis_private: true\n---\n\nBody.\n", encoding="utf-8"
    )
    assert cns_privacy.is_epic_meta_private(ep_meta_dir) is True


@pytest.mark.parametrize(
    "bad_key",
    ["specs/./EPIC_040_SEC", "specs//EPIC_040_SEC", "../bad", "///"],
)
def test_streams_fail_closed_on_invalid_sidecar_keys(tmp_path: Path, bad_key: str) -> None:
    repo = tmp_path / "repo"
    ep_dir = repo / "specs" / "EPIC_040_SEC"
    (ep_dir / "_cns" / "work").mkdir(parents=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_040_SEC\ntitle: Sidecar Test\nstatus: active\n---\n\nBody.\n",
        encoding="utf-8",
    )
    (ep_dir / "_cns" / "work" / "C1-SC.md").write_text(
        "---\nid: C1-SC\ntitle: Sidecar Secret Card\nstatus: done\nevidence:\n  - missing.txt\n---\n\n"
        "SIDECAR_SECRET_777\n",
        encoding="utf-8",
    )
    (repo / ".cns-local").mkdir(parents=True)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({bad_key: "mount:vault"}), encoding="utf-8"
    )

    with pytest.raises(cs.StorageError):
        streams._load_sidecar_scope_map(repo)

    snap = streams.collect_repo_snapshot(repo, viewer=cs.ViewerContext.public_only())
    assert "EPIC_040_SEC" not in _snapshot_epic_ids(snap)
    assert "SIDECAR_SECRET_777" not in json.dumps(snap)
    assert streams.scan_repo_stale_evidence(repo, viewer=cs.ViewerContext.public_only()) == []
