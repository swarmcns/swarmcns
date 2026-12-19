"""Regression tests for Verifier Round-17 finding P1-R17-1 part 2 (cns_recall auto-shards & card index)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(FW), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_mcp  # noqa: E402
import cns_recall  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
from test_verifier_r9_v260_a import _write_card, _write_epic  # noqa: E402
from test_verifier_r12_v260_b import _call_tool, _make_r12_b_repo  # noqa: E402


def _recall_body_blob(payload: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in payload.items() if k != "query"})


def _write_sidecar(repo: Path, dotdir: str, mapping: dict[str, str]) -> Path:
    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(json.dumps({"version": 1, "scopes": mapping}), encoding="utf-8")
    return sc_path


def _add_pb2_epic(repo: Path) -> Path:
    pb2_ep = repo / "specs" / "EPIC_004_PB2"
    _write_epic(pb2_ep, "EPIC_004_PB2")
    _write_card(
        pb2_ep,
        "S1-PUB2",
        "PB2 AutoShard Card",
        status="done",
        body="PB2_AUTOSHARD_SENTINEL for post-index sidecar narrowing.",
    )
    return pb2_ep


@pytest.mark.parametrize(
    "narrow_rel",
    [
        "specs/EPIC_004_PB2/_cns/EPIC.md",
        "specs/EPIC_004_PB2/_cns/work/S1-PUB2.md",
    ],
)
def test_p1_r17_1_auto_shards_refresh_false_after_sidecar_narrowing(
    tmp_path: Path,
    narrow_rel: str,
) -> None:
    """(a) Pre-built index + auto-shards MUST hide post-index sidecar-narrowed doc on refresh=False."""
    repo = _make_r12_b_repo(tmp_path)
    _add_pb2_epic(repo)

    # Pre-build recall index and populate shards BEFORE narrowing via sidecar.
    cns_recall.build_or_refresh_recall_index(repo)
    pub_before = cns_recall.query_recall(
        repo,
        "PB2_AUTOSHARD_SENTINEL",
        viewer=cns_storage.ViewerContext.public_only(),
        refresh=False,
    )
    assert "PB2_AUTOSHARD_SENTINEL" in _recall_body_blob(pub_before)

    # Narrow EPIC.md or card via GitPlainStore.write_cas(..., scope_id="mount:vault").
    store = cns_storage_git.GitPlainStore(repo)
    target = repo / narrow_rel
    ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=narrow_rel)
    store.write_cas(
        ref,
        target.read_bytes(),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )

    # On refresh=False with use_auto_shards active, unauthorized viewers MUST NOT see it.
    pub_after = cns_recall.query_recall(
        repo,
        "PB2_AUTOSHARD_SENTINEL",
        viewer=cns_storage.ViewerContext.public_only(),
        refresh=False,
    )
    assert "PB2_AUTOSHARD_SENTINEL" not in _recall_body_blob(pub_after)
    assert pub_after["anchors"] == []

    lp_only = cns_recall.query_recall(
        repo,
        "PB2_AUTOSHARD_SENTINEL",
        viewer=cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"}),
        exclude_private=False,
        refresh=False,
    )
    assert "PB2_AUTOSHARD_SENTINEL" not in _recall_body_blob(lp_only)

    # Authorized viewer holding mount:vault still sees it, classified as mount:vault/private.
    vault_viewer = cns_recall.query_recall(
        repo,
        "PB2_AUTOSHARD_SENTINEL",
        viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
        exclude_private=False,
        refresh=False,
    )
    assert "PB2_AUTOSHARD_SENTINEL" in _recall_body_blob(vault_viewer)
    for anc in vault_viewer["anchors"]:
        assert anc["scope_id"] == "mount:vault"
        assert anc["is_private"] is True


@pytest.mark.parametrize(
    "narrow_rel",
    [
        "specs/EPIC_006_MNT/_cns/EPIC.md",
        "specs/EPIC_006_MNT/_cns/work/S2-NOCLOSE.md",
    ],
)
def test_p1_r17_1_auto_shards_cross_mount_meet_local_private(
    tmp_path: Path,
    narrow_rel: str,
) -> None:
    """(b) Card in mount=vault without frontmatter scope narrowed to mount:vault_b meets at local_private."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    # No frontmatter scope_id/visibility/private — scope comes from mount floor + sidecar.
    _write_card(
        mnt_ep,
        "S2-NOCLOSE",
        "NoFrontmatterMountCard",
        status="done",
        body="MNT_CROSS_MEET_SENTINEL_TOKEN inside mount vault.",
    )

    # Pre-build and warm auto-shards BEFORE narrowing to ensure eviction also works.
    cns_recall.build_or_refresh_recall_index(repo)
    warm = cns_recall.query_recall(
        repo,
        "MNT_CROSS_MEET_SENTINEL_TOKEN",
        viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
        exclude_private=False,
        refresh=True,
    )
    assert "MNT_CROSS_MEET_SENTINEL_TOKEN" in _recall_body_blob(warm)

    # Narrow via default-mount sidecar to mount:vault_b (incomparable with mount:vault -> local_private).
    store = cns_storage_git.GitPlainStore(repo)
    target = repo / narrow_rel
    ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=narrow_rel)
    store.write_cas(
        ref,
        target.read_bytes(),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault_b",
    )

    blocked_scope_sets = (
        ["public"],
        ["public", "mount:vault"],
        ["public", "mount:vault_b"],
        ["public", "mount:vault", "mount:vault_b"],
    )
    for scopes in blocked_scope_sets:
        for do_refresh in (True, False):
            res = cns_recall.query_recall(
                repo,
                "MNT_CROSS_MEET_SENTINEL_TOKEN",
                viewer=cns_storage.ViewerContext.create(visible=scopes),
                exclude_private=False,
                refresh=do_refresh,
            )
            assert "MNT_CROSS_MEET_SENTINEL_TOKEN" not in _recall_body_blob(res), (
                narrow_rel,
                scopes,
                do_refresh,
            )
            assert res["anchors"] == [], (narrow_rel, scopes, do_refresh)

        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
        is_err, pay = _call_tool(
            srv,
            "cns_recall_related",
            {"query": "MNT_CROSS_MEET_SENTINEL_TOKEN", "exclude_private": False},
        )
        assert not is_err, pay
        assert "MNT_CROSS_MEET_SENTINEL_TOKEN" not in _recall_body_blob(pay), (narrow_rel, scopes)

    # Under Round-30+ fail-closed conflict semantics, incomparable mount scopes
    # (mount:vault vs mount:vault_b) MUST fail closed (_SCOPE_CONFLICT) instead of
    # cross-routing into local_private, even for viewers holding every scope.
    all_res = cns_recall.query_recall(
        repo,
        "MNT_CROSS_MEET_SENTINEL_TOKEN",
        viewer=cns_storage.ViewerContext.create(
            visible={"public", "repo_private", "local_private", "mount:vault", "mount:vault_b"}
        ),
        exclude_private=False,
        refresh=True,
    )
    assert "MNT_CROSS_MEET_SENTINEL_TOKEN" not in _recall_body_blob(all_res)
    assert all_res["anchors"] == []


def test_p1_r17_1_sync_mounts_and_explicit_shard_provider_enforce_live_sidecar(
    tmp_path: Path,
) -> None:
    """Direct sync_mounts_to_recall_shards and query_recall(shard_provider=...) both narrow live."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_card(
        mnt_ep,
        "S3-STALE",
        "StaleShardMountCard",
        status="done",
        body="STALE_SHARD_CROSS_MNT_SENTINEL.",
    )

    reg = cns_storage.StoreRegistry.for_repo(repo)
    vault_only_reg = cns_storage.StoreRegistry(repo_root=repo)
    m_vault = reg.get_mount("vault")
    vault_only_reg.register_mount(
        "vault",
        m_vault.provider,
        root_path=m_vault.root_path,
        default_scope=m_vault.default_scope,
    )
    viewer_va = cns_storage.ViewerContext.create(visible={"public", "mount:vault"})
    viewer_va_vb = cns_storage.ViewerContext.create(visible={"public", "mount:vault", "mount:vault_b"})
    provider = cns_recall.open_recall_shard_provider(
        repo,
        allow_plaintext_disk_index=True,
        unlocked_scopes=["public", "repo_private", "local_private", "mount:vault", "mount:vault_b"],
    )
    try:
        # Ingest BEFORE sidecar narrowing so stale row lives inside mount:vault shard.
        cns_recall.sync_mounts_to_recall_shards(vault_only_reg, provider, viewer=viewer_va)
        before = cns_recall.query_recall(
            repo,
            "STALE_SHARD_CROSS_MNT_SENTINEL",
            viewer=viewer_va,
            exclude_private=False,
            shard_provider=provider,
        )
        assert "STALE_SHARD_CROSS_MNT_SENTINEL" in _recall_body_blob(before)

        # Narrow via sidecar to mount:vault_b.
        _write_sidecar(
            repo,
            ".cns-local",
            {"specs/EPIC_006_MNT/_cns/work/S3-STALE.md": "mount:vault_b"},
        )

        # Query-time narrowing MUST hide stale row immediately even BEFORE re-sync.
        stale_va = cns_recall.query_recall(
            repo,
            "STALE_SHARD_CROSS_MNT_SENTINEL",
            viewer=viewer_va,
            exclude_private=False,
            shard_provider=provider,
        )
        stale_va_vb = cns_recall.query_recall(
            repo,
            "STALE_SHARD_CROSS_MNT_SENTINEL",
            viewer=viewer_va_vb,
            exclude_private=False,
            shard_provider=provider,
        )
        assert "STALE_SHARD_CROSS_MNT_SENTINEL" not in _recall_body_blob(stale_va)
        assert "STALE_SHARD_CROSS_MNT_SENTINEL" not in _recall_body_blob(stale_va_vb)

        # Ingestion-time re-sync MUST evict stale row from mount:vault shard.
        sync_res = cns_recall.sync_mounts_to_recall_shards(vault_only_reg, provider, viewer=viewer_va)
        assert sync_res["total_evicted"] >= 1
        sconn = provider.open_shard("mount:vault")
        remaining = sconn.execute(
            "SELECT doc_id FROM docs WHERE doc_id LIKE '%S3-STALE%'"
        ).fetchall()
        assert remaining == []
    finally:
        provider.close_all()


def test_p1_r17_1_plan_card_index_refresh_non_public_scope_to_scope_invalidation(
    tmp_path: Path,
) -> None:
    """_plan_card_index_refresh MUST rebuild cards when epic scope changes between non-public scopes."""
    repo = _make_r12_b_repo(tmp_path)
    pb2_ep = _add_pb2_epic(repo)
    ep_rel = "specs/EPIC_004_PB2"
    card_rel = f"{ep_rel}/_cns/work/S1-PUB2.md"

    # Seed sidecar at repo_private (non-public).
    _write_sidecar(repo, ".cns-local", {f"{ep_rel}/_cns/EPIC.md": "repo_private"})
    cns_recall.refresh_card_index(repo)

    def _stored_scopes() -> tuple[str, str]:
        res, _mode, _reason = cns_recall._with_card_index(
            repo,
            lambda conn, _m: (
                str(
                    conn.execute(
                        "SELECT scope_id FROM epic_index WHERE epic_dir = ?", (ep_rel,)
                    ).fetchone()[0]
                ),
                str(
                    conn.execute(
                        "SELECT scope_id FROM card_index WHERE path = ?", (card_rel,)
                    ).fetchone()[0]
                ),
            ),
        )
        return res

    assert _stored_scopes()[0] == "repo_private"
    assert _stored_scopes()[1] in ("repo_private", "local_private")

    # Transition repo_private -> mount:vault (both is_private == 1).
    # Verify _plan_card_index_refresh marks cards dirty via prev_epic_scope != ep_scope_id!
    _write_sidecar(repo, ".cns-local", {f"{ep_rel}/_cns/EPIC.md": "mount:vault"})
    with cns_recall.recall_index_lock(repo):
        conn = cns_recall._open_recall_db(repo, create=False)
        assert conn is not None
        try:
            plan_rp_to_mv = cns_recall._plan_card_index_refresh(conn, repo, force=False)
        finally:
            conn.close()
    assert plan_rp_to_mv["dirty"] is True
    assert {e["epic_dir"]: e["scope_id"] for e in plan_rp_to_mv["upsert_epics"]}[ep_rel] == "mount:vault"
    assert card_rel in {rec["path"] for rec, _fts in plan_rp_to_mv["upsert_cards"]}
    cns_recall.refresh_card_index(repo)
    assert _stored_scopes()[0] == "mount:vault"

    # Transition mount:vault -> local_private (both is_private == 1).
    _write_sidecar(repo, ".cns-local", {f"{ep_rel}/_cns/EPIC.md": "local_private"})
    cns_recall.refresh_card_index(repo)
    assert _stored_scopes() == ("local_private", "local_private")

    # Verify _plan_card_index_refresh also detects scope narrowing even with identical cfg_sig/mtime.
    def _check_narrow_plan(conn: Any, _mode: str) -> dict[str, Any]:
        conn.execute("UPDATE epic_index SET scope_id = 'mount:vault' WHERE epic_dir = ?", (ep_rel,))
        conn.commit()
        return cns_recall._plan_card_index_refresh(conn, repo, force=False)

    with cns_recall.recall_index_lock(repo):
        conn = cns_recall._open_recall_db(repo, create=False)
        assert conn is not None
        try:
            plan = _check_narrow_plan(conn, "disk")
        finally:
            conn.close()
    assert plan["dirty"] is True
    up_ep = {e["epic_dir"]: e["scope_id"] for e in plan["upsert_epics"]}
    assert up_ep[ep_rel] == "local_private"
    up_cd = {rec["path"]: rec["scope_id"] for rec, _fts in plan["upsert_cards"]}
    assert up_cd[card_rel] == "local_private"
    assert (pb2_ep / "_cns" / "EPIC.md").exists()


@pytest.mark.parametrize("dotdir", [".cns-local", ".eos-local"])
@pytest.mark.parametrize("mode", ["corrupt_json", "symlink"])
def test_p1_r17_1_auto_shards_corrupt_or_symlinked_sidecar_fail_closed(
    tmp_path: Path,
    dotdir: str,
    mode: str,
) -> None:
    """Corrupt or symlinked sidecar in either dotdir fails closed on auto-shards, direct provider, and card index."""
    repo = _make_r12_b_repo(tmp_path)
    _add_pb2_epic(repo)
    cns_recall.build_or_refresh_recall_index(repo)

    # Confirm visible before sidecar fault.
    ok_res = cns_recall.query_recall(
        repo,
        "PB2_AUTOSHARD_SENTINEL",
        viewer=cns_storage.ViewerContext.public_only(),
        refresh=False,
    )
    assert "PB2_AUTOSHARD_SENTINEL" in _recall_body_blob(ok_res)

    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    if sc_path.exists() or sc_path.is_symlink():
        sc_path.unlink()
    if mode == "corrupt_json":
        sc_path.write_text("{not-valid-json", encoding="utf-8")
    else:
        target = tmp_path / "outside_scopes.json"
        target.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")
        os.symlink(target, sc_path)

    for scopes in (
        ["public"],
        ["public", "mount:vault"],
        ["public", "repo_private"],
    ):
        res = cns_recall.query_recall(
            repo,
            "PB2_AUTOSHARD_SENTINEL",
            viewer=cns_storage.ViewerContext.create(visible=scopes),
            exclude_private=False,
            refresh=False,
        )
        assert res["anchors"] == [], (dotdir, mode, scopes)
        assert "PB2_AUTOSHARD_SENTINEL" not in _recall_body_blob(res), (dotdir, mode, scopes)

    # Direct shard_provider also fails closed.
    provider = cns_recall.open_recall_shard_provider(
        repo,
        allow_plaintext_disk_index=True,
        unlocked_scopes=["public", "mount:vault", "local_private"],
    )
    try:
        provider.upsert_doc(
            "public",
            {
                "doc_id": "card:EPIC_004_PB2/S1-PUB2",
                "kind": "card",
                "epic_id": "EPIC_004_PB2",
                "card_id": "S1-PUB2",
                "status": "done",
                "visibility": "public",
                "is_private": 0,
                "updated_epoch": 1.0,
                "rel_path": "specs/EPIC_004_PB2/_cns/work/S1-PUB2.md",
                "sha256": "abc",
                "title": "PB2 AutoShard Card",
                "body": "PB2_AUTOSHARD_SENTINEL",
                "tokens_meta": "PB2_AUTOSHARD_SENTINEL",
                "scope_id": "public",
            },
        )
        direct_res = cns_recall.query_recall(
            repo,
            "PB2_AUTOSHARD_SENTINEL",
            viewer=cns_storage.ViewerContext.public_only(),
            refresh=False,
            shard_provider=provider,
        )
        assert direct_res["anchors"] == []
        assert "PB2_AUTOSHARD_SENTINEL" not in _recall_body_blob(direct_res)
    finally:
        provider.close_all()

    # _plan_card_index_refresh fails closed (either raises StorageError loudly or clamps to local_private).
    try:
        cns_recall.refresh_card_index(repo)
        with cns_recall.recall_index_lock(repo):
            conn = cns_recall._open_recall_db(repo, create=False)
            assert conn is not None
            try:
                plan = cns_recall._plan_card_index_refresh(conn, repo, force=False)
            finally:
                conn.close()
        assert plan["dirty"] is True
        assert all(e["scope_id"] == "local_private" for e in plan["upsert_epics"])
        assert all(rec["scope_id"] == "local_private" for rec, _fts in plan["upsert_cards"])
    except cns_storage.StorageError:
        assert mode == "corrupt_json"
