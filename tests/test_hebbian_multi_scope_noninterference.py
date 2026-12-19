"""Comprehensive S3-03 tests: cross-silo content-hash ingest, PRIV-06 lattice edges, and per-scope Hebbian noninterference."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_recall  # noqa: E402
import cns_recall_shards as shards  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git as comp_git  # noqa: E402
import cns_storage_git as git_plain  # noqa: E402
import cns_storage_sqlite as sqlite_store  # noqa: E402


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_dir), check=True)


def _snapshot_shard_digest(provider: shards.SqliteRecallShardProvider, scope_id: str) -> tuple[str, dict[str, int]]:
    """Compute a deterministic SHA-256 digest and row counts over ALL tables in one shard."""
    conn = provider.open_shard(scope_id)
    h = hashlib.sha256()
    counts: dict[str, int] = {}
    for tbl in (*shards.SHARD_ROW_TABLES,):
        order_by = shards._SHARD_TABLE_ORDER_BY[tbl]
        rows = conn.execute(f"SELECT * FROM {tbl} ORDER BY {order_by}").fetchall()
        counts[tbl] = len(rows)
        serialized = [tuple(r) for r in rows]
        h.update(tbl.encode("utf-8"))
        h.update(json.dumps(serialized, default=str, separators=(",", ":")).encode("utf-8"))
    return h.hexdigest(), counts


class _ReadCountingStoreProxy:
    """Thin ArtifactStoreProvider proxy that counts reads and can simulate Locked/Redacted transitions."""

    def __init__(self, inner: cns_storage.ArtifactStoreProvider) -> None:
        self._inner = inner
        self.read_calls: list[str] = []
        self.locked_keys: set[str] = set()
        self.redacted_keys: set[str] = set()
        self.override_scopes: dict[str, str] = {}

    def capabilities(self) -> cns_storage.StoreCapabilities:
        return self._inner.capabilities()

    def _entry_scope(self, entry: cns_storage.ArtifactEntry) -> str:
        return self.override_scopes.get(entry.ref.logical_key, entry.scope_id)

    def list_refs(
        self,
        prefix: cns_storage.ObjRef | str,
        *,
        viewer: cns_storage.ViewerContext,
        recursive: bool = True,
    ) -> list[cns_storage.ArtifactEntry]:
        out: list[cns_storage.ArtifactEntry] = []
        for entry in self._inner.list_refs(prefix, viewer=viewer, recursive=recursive):
            sc = self._entry_scope(entry)
            if sc != entry.scope_id:
                out.append(
                    cns_storage.ArtifactEntry(
                        ref=entry.ref,
                        scope_id=sc,
                        version_token=entry.version_token,
                        content_hash=entry.content_hash,
                        size_bytes=entry.size_bytes,
                        updated_epoch=entry.updated_epoch,
                        bucket=entry.bucket,
                        is_binary=entry.is_binary,
                        legacy_path=entry.legacy_path,
                        meta=entry.meta,
                    )
                )
            else:
                out.append(entry)
        return out

    def read(
        self,
        ref: cns_storage.ObjRef,
        *,
        viewer: cns_storage.ViewerContext,
        max_bytes: int | None = None,
    ) -> cns_storage.ReadResult:
        self.read_calls.append(ref.uri)
        if ref.logical_key in self.locked_keys:
            return cns_storage.Locked(
                ref=ref,
                scope_id=self.override_scopes.get(ref.logical_key, cns_storage.SCOPE_PUBLIC),
                reason="simulated_lock",
            )
        if ref.logical_key in self.redacted_keys:
            return cns_storage.Redacted(
                ref=ref,
                scope_id=self.override_scopes.get(ref.logical_key, cns_storage.SCOPE_PUBLIC),
                summary_meta={"title": "redacted"},
                reason="simulated_redaction",
            )
        res = self._inner.read(ref, viewer=viewer, max_bytes=max_bytes)
        if isinstance(res, cns_storage.Readable) and ref.logical_key in self.override_scopes:
            new_sc = self.override_scopes[ref.logical_key]
            return cns_storage.Readable(
                ref=res.ref,
                content=res.content,
                meta=cns_storage.ArtifactMeta(
                    ref=res.meta.ref,
                    scope_id=new_sc,
                    size_bytes=res.meta.size_bytes,
                    version_token=res.meta.version_token,
                    content_hash=res.meta.content_hash,
                    updated_epoch=res.meta.updated_epoch,
                    media_type=res.meta.media_type,
                    is_binary=res.meta.is_binary,
                    bucket=res.meta.bucket,
                    legacy_path=res.meta.legacy_path,
                    extra=res.meta.extra,
                ),
                version_token=res.version_token,
                content_hash=res.content_hash,
                scope_id=new_sc,
                encoding=res.encoding,
                legacy_path=res.legacy_path,
            )
        return res

    def stat(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> cns_storage.StatResult:
        return self._inner.stat(ref, viewer=viewer)

    def write_cas(self, *args: Any, **kwargs: Any) -> cns_storage.WriteResult:
        return self._inner.write_cas(*args, **kwargs)

    def append_record(self, *args: Any, **kwargs: Any) -> cns_storage.AppendResult:
        return self._inner.append_record(*args, **kwargs)

    def transition_bucket(self, *args: Any, **kwargs: Any) -> cns_storage.WriteResult:
        return self._inner.transition_bucket(*args, **kwargs)

    def read_blob(self, *args: Any, **kwargs: Any) -> cns_storage.ReadResult:
        return self._inner.read_blob(*args, **kwargs)

    def write_blob(self, *args: Any, **kwargs: Any) -> cns_storage.WriteResult:
        return self._inner.write_blob(*args, **kwargs)

    def purge_trashed_only(self, *args: Any, **kwargs: Any) -> None:
        return self._inner.purge_trashed_only(*args, **kwargs)


def _setup_three_backend_registry(
    tmp_path: Path,
) -> tuple[
    Path,
    cns_storage.StoreRegistry,
    _ReadCountingStoreProxy,
    _ReadCountingStoreProxy,
    _ReadCountingStoreProxy,
    shards.SqliteRecallShardProvider,
]:
    primary = tmp_path / "primary"
    companion = tmp_path / "companion"
    _init_git_repo(primary)
    _init_git_repo(companion)

    (primary / "docs").mkdir(parents=True, exist_ok=True)
    (primary / "docs" / "alpha.md").write_text("# Alpha Doc\n\nShared public alpha guide.\n", encoding="utf-8")
    (primary / "docs" / "beta.md").write_text("# Beta Doc\n\nShared public beta guide.\n", encoding="utf-8")

    (companion / "notes").mkdir(parents=True, exist_ok=True)
    (companion / "notes" / "partner.md").write_text("# Partner Note\n\nCompanion repo details.\n", encoding="utf-8")

    gp = _ReadCountingStoreProxy(git_plain.GitPlainStore(primary))
    cg = _ReadCountingStoreProxy(
        comp_git.CompanionGitStore(
            companion,
            mount_id="partner_git",
            primary_repo_root=primary,
            default_scope=cns_storage.SCOPE_REPO_PRIVATE,
        )
    )
    sq_raw = sqlite_store.SqliteLocalStore(
        mount_id="local_db",
        repo_root=primary,
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
        in_memory=True,
    )
    sq_raw.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="local_db", logical_key="cards/secret.md"),
        "# Secret Card\n\nPrivate sqlite_local payload.\n",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    sq = _ReadCountingStoreProxy(sq_raw)

    registry = cns_storage.StoreRegistry(repo_root=primary)
    registry.register_mount("default", gp, root_path=primary, default_scope=cns_storage.SCOPE_PUBLIC)
    registry.register_mount("partner_git", cg, root_path=companion, default_scope=cns_storage.SCOPE_REPO_PRIVATE)
    registry.register_mount("local_db", sq, root_path=None, default_scope=cns_storage.SCOPE_LOCAL_PRIVATE)

    provider = shards.SqliteRecallShardProvider(primary, default_mode="disk")
    return primary, registry, gp, cg, sq, provider


def test_incremental_cross_silo_ingest_skips_unchanged_and_updates_delta(tmp_path: Path) -> None:
    """Ingest across git_plain + companion_git + sqlite_local skips unchanged docs via (ref, hash, version_token)."""
    primary, registry, gp, cg, sq, provider = _setup_three_backend_registry(tmp_path)
    viewer = cns_storage.ViewerContext.local_cli()
    # Explicitly tag primary docs as public via proxy override to match default mount scope cleanly
    gp.override_scopes["docs/alpha.md"] = cns_storage.SCOPE_PUBLIC
    gp.override_scopes["docs/beta.md"] = cns_storage.SCOPE_PUBLIC

    try:
        r1 = cns_recall.sync_mounts_to_recall_shards(registry, provider, viewer=viewer)
        assert r1["mounts_synced"] == ["default", "local_db", "partner_git"]
        assert r1["total_ingested"] >= 4
        assert r1["total_reads_performed"] >= 4

        # Verify all 3 scopes populated their own isolated shards
        pub_q = shards.query_visible_shards(provider, cns_storage.ViewerContext.public_only(), "alpha")
        assert any("docs/alpha.md" in h["rel_path"] for h in pub_q["results"])
        assert not any("secret.md" in h["rel_path"] for h in pub_q["results"])
        assert not any("partner.md" in h["rel_path"] for h in pub_q["results"])

        # Second sync with zero mutations must perform ZERO reads and skip unchanged docs
        gp.read_calls.clear()
        cg.read_calls.clear()
        sq.read_calls.clear()
        r2 = cns_recall.sync_mounts_to_recall_shards(registry, provider, viewer=viewer)
        assert r2["total_ingested"] == 0
        assert r2["total_updated"] == 0
        assert r2["total_skipped_unchanged"] == r1["total_ingested"]
        assert gp.read_calls == []
        assert cg.read_calls == []
        assert sq.read_calls == []

        # Mutate ONLY one doc on sqlite_local; git_plain and companion_git must skip 100%
        sq.write_cas(
            cns_storage.ObjRef(backend="sqlite_local", mount="local_db", logical_key="cards/secret.md"),
            "# Secret Card v2\n\nUpdated sqlite_local content token_v2_marker.\n",
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        )
        r3 = cns_recall.sync_mounts_to_recall_shards(registry, provider, viewer=viewer)
        assert r3["total_updated"] == 1
        assert r3["total_reads_performed"] == 1
        assert gp.read_calls == []
        assert cg.read_calls == []
        assert len(sq.read_calls) == 1

        loc_q = shards.query_visible_shards(provider, viewer, "token_v2_marker")
        assert len(loc_q["results"]) == 1
        assert loc_q["results"][0]["scope_id"] == cns_storage.SCOPE_LOCAL_PRIVATE
    finally:
        provider.close_all()


def test_locked_redacted_and_revoked_scope_eviction_across_all_tables(tmp_path: Path) -> None:
    """Transitioning an artifact to Locked/Redacted or revoking a scope immediately evicts across ALL shard tables."""
    primary, registry, gp, _cg, _sq, provider = _setup_three_backend_registry(tmp_path)
    viewer = cns_storage.ViewerContext.local_cli()
    gp.override_scopes["docs/alpha.md"] = cns_storage.SCOPE_PUBLIC
    gp.override_scopes["docs/beta.md"] = cns_storage.SCOPE_PUBLIC

    try:
        cns_recall.sync_mounts_to_recall_shards(registry, provider, viewer=viewer)
        alpha_uri = "cns://git_plain/default/docs/alpha.md"
        alpha_doc_id = f"ref:{alpha_uri}"
        beta_uri = "cns://git_plain/default/docs/beta.md"
        beta_doc_id = f"ref:{beta_uri}"

        # Seed rows across ALL auxiliary tables for alpha_doc_id inside public shard
        pub_conn = provider.open_shard(cns_storage.SCOPE_PUBLIC)
        pub_conn.execute(
            "INSERT OR REPLACE INTO doc_chunks(doc_id, chunk_idx, title, body, tokens_meta) VALUES (?, 0, 'A', 'body', 'tok')",
            (alpha_doc_id,),
        )
        pub_conn.execute(
            "INSERT OR REPLACE INTO doc_vectors(doc_id, model, sha256, vec) VALUES (?, 'm', 'h', X'0102')",
            (alpha_doc_id,),
        )
        pub_conn.commit()
        provider.upsert_card(
            cns_storage.SCOPE_PUBLIC,
            {"path": alpha_uri, "uid": alpha_doc_id, "epic_id": "EPIC_T", "card_id": "T-1", "title": "Alpha Card"},
        )
        provider.upsert_edge(cns_storage.SCOPE_PUBLIC, alpha_doc_id, beta_doc_id, "depends_on", 1.0)
        provider.upsert_hebbian_reinforcement(cns_storage.SCOPE_PUBLIC, alpha_doc_id, beta_doc_id, "depends_on", delta_hits=2.0)
        provider.record_recall_exposure(cns_storage.SCOPE_PUBLIC, alpha_doc_id, beta_doc_id, alpha_doc_id, "depends_on", exposed_epoch=10.0)
        provider.record_consumed_exposure(cns_storage.SCOPE_PUBLIC, alpha_doc_id, beta_doc_id, alpha_doc_id, "depends_on", cns_storage.SCOPE_PUBLIC, consumed_epoch=11.0)

        # Flip alpha to Locked and beta to Redacted — force_full=False with bumped version bypasses stat skip
        gp.locked_keys.add("docs/alpha.md")
        gp.redacted_keys.add("docs/beta.md")
        res = cns_recall.ingest_store_into_shards(
            gp,
            provider,
            viewer=viewer,
            mount_id="default",
            backend_id="git_plain",
            force_full=True,
        )
        assert res["locked_evicted"] == 1
        assert res["redacted_evicted"] == 1
        assert res["evicted"] == 2

        pub_conn = provider.open_shard(cns_storage.SCOPE_PUBLIC)
        for tbl, where_sql, params in (
            ("docs", "doc_id = ?", (alpha_doc_id,)),
            ("doc_meta", "doc_id = ?", (alpha_doc_id,)),
            ("doc_chunks", "doc_id = ?", (alpha_doc_id,)),
            ("doc_vectors", "doc_id = ?", (alpha_doc_id,)),
            ("fts_docs", "doc_id = ?", (alpha_doc_id,)),
            ("card_index", "uid = ?", (alpha_doc_id,)),
            ("shard_edges", "src_id = ? OR dst_id = ?", (alpha_doc_id, alpha_doc_id)),
            ("edge_reinforcement", "src_id = ? OR dst_id = ?", (alpha_doc_id, alpha_doc_id)),
            ("recall_recent_exposures", "target_doc_id = ? OR src_id = ? OR dst_id = ?", (alpha_doc_id, alpha_doc_id, alpha_doc_id)),
            ("consumed_exposures", "target_doc_id = ? OR src_id = ? OR dst_id = ?", (alpha_doc_id, alpha_doc_id, alpha_doc_id)),
        ):
            assert pub_conn.execute(f"SELECT COUNT(*) FROM {tbl} WHERE {where_sql}", params).fetchone()[0] == 0, (
                f"Residual row leaked in {tbl} after Locked eviction"
            )
        assert pub_conn.execute("SELECT COUNT(*) FROM docs WHERE doc_id = ?", (beta_doc_id,)).fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM card_fts").fetchone()[0] == 0
        assert provider.get_ingest_state(cns_storage.SCOPE_PUBLIC) == {}

        # Revoking an entire scope purges its disk shard file completely
        assert provider.has_disk_shard(cns_storage.SCOPE_LOCAL_PRIVATE)
        cns_recall.sync_mounts_to_recall_shards(
            registry,
            provider,
            viewer=viewer,
            revoked_scopes=[cns_storage.SCOPE_LOCAL_PRIVATE],
        )
        assert not provider.has_disk_shard(cns_storage.SCOPE_LOCAL_PRIVATE)
    finally:
        provider.close_all()


def test_mount_scope_promotion_evicts_old_scope_without_cross_mount_eviction(tmp_path: Path) -> None:
    """Re-scoping an artifact evicts old scope; syncing mount B never evicts mount A from shared scope."""
    primary, registry, gp, cg, sq, provider = _setup_three_backend_registry(tmp_path)
    viewer = cns_storage.ViewerContext.local_cli()
    gp.override_scopes["docs/alpha.md"] = cns_storage.SCOPE_REPO_PRIVATE
    gp.override_scopes["docs/beta.md"] = cns_storage.SCOPE_REPO_PRIVATE
    try:
        cns_recall.sync_mounts_to_recall_shards(registry, provider, viewer=viewer)
        repo_priv_before = provider.get_ingest_state(cns_storage.SCOPE_REPO_PRIVATE)
        assert any("cns://git_plain/default/docs/alpha.md" == k for k in repo_priv_before)
        assert any("cns://companion_git/partner_git/notes/partner.md" == k for k in repo_priv_before)

        # Re-sync ONLY companion_git -> git_plain docs in repo_private MUST remain intact
        cns_recall.ingest_store_into_shards(
            cg, provider, viewer=viewer, mount_id="partner_git", backend_id="companion_git"
        )
        repo_priv_after = provider.get_ingest_state(cns_storage.SCOPE_REPO_PRIVATE)
        assert "cns://git_plain/default/docs/alpha.md" in repo_priv_after
        assert "cns://companion_git/partner_git/notes/partner.md" in repo_priv_after

        # Promote docs/alpha.md from repo_private -> local_private
        gp.override_scopes["docs/alpha.md"] = cns_storage.SCOPE_LOCAL_PRIVATE
        cns_recall.ingest_store_into_shards(
            gp, provider, viewer=viewer, mount_id="default", backend_id="git_plain"
        )
        assert "cns://git_plain/default/docs/alpha.md" not in provider.get_ingest_state(cns_storage.SCOPE_REPO_PRIVATE)
        assert "cns://git_plain/default/docs/alpha.md" in provider.get_ingest_state(cns_storage.SCOPE_LOCAL_PRIVATE)
    finally:
        provider.close_all()


def test_owns_paths_bucketing_namespaced_by_backend_and_mount() -> None:
    """Identical relative paths (src/app.py) on separate mounts NEVER create cross-silo edges."""
    edges: list[tuple[str, str, str, float]] = []

    def _add(u: str, v: str, rel: str, wt: float) -> None:
        edges.append((u, v, rel, wt))

    # 3-tuple form: same path & overlapping dir glob on different mounts
    cns_recall._build_owns_paths_edges_bucketed(
        [
            ("card:mount_a/1", ["src/app.py"], ("companion_git", "mount_a")),
            ("card:mount_a/2", ["src/app.py"], ("companion_git", "mount_a")),
            ("card:mount_a/3", ["src/**"], ("companion_git", "mount_a")),
            ("card:mount_b/1", ["src/app.py"], ("companion_git", "mount_b")),
            ("card:mount_b/2", ["src/helper.py"], ("companion_git", "mount_b")),
            ("card:sqlite_b/1", ["src/app.py"], ("sqlite_local", "mount_a")),
        ],
        _add,
    )

    for u, v, rel, _wt in edges:
        assert rel == "owns_paths"
        assert u.split("/")[0] == v.split("/")[0], f"Cross-mount edge leaked: {u} -> {v}"

    # Verify intra-mount edges WERE created for mount_a and mount_b
    pairs = {(u, v) for u, v, _r, _w in edges}
    assert ("card:mount_a/1", "card:mount_a/2") in pairs
    assert ("card:mount_a/1", "card:mount_a/3") in pairs or ("card:mount_a/3", "card:mount_a/1") in pairs
    assert ("card:mount_b/1", "card:mount_b/2") in pairs

    # 2-tuple form with mount_namespaces mapping
    edges2: list[tuple[str, str, str, float]] = []
    cns_recall._build_owns_paths_edges_bucketed(
        [
            ("a1", ["src/app.py"]),
            ("b1", ["src/app.py"]),
        ],
        lambda u, v, rel, wt: edges2.append((u, v, rel, wt)),
        mount_namespaces={
            "a1": "cns://companion_git/alpha/src/app.py",
            "b1": "cns://companion_git/beta/src/app.py",
        },
    )
    assert edges2 == []


def test_priv06_lattice_edges_downward_only_and_zero_backlinks(tmp_path: Path) -> None:
    """local_private -> public allowed only in local_private shard; upward/incomparable rejected with zero backlinks."""
    provider = shards.SqliteRecallShardProvider(tmp_path, default_mode="memory")
    try:
        # Downward: local_private -> public ALLOWED strictly inside local_private shard
        provider.upsert_edge(
            cns_storage.SCOPE_LOCAL_PRIVATE,
            "card:priv/1",
            "card:pub/1",
            "depends_on",
            1.0,
            target_scope=cns_storage.SCOPE_PUBLIC,
        )
        priv_edges = provider.open_shard(cns_storage.SCOPE_LOCAL_PRIVATE).execute(
            "SELECT src_id, dst_id, target_scope FROM shard_edges"
        ).fetchall()
        assert [(r[0], r[1], r[2]) for r in priv_edges] == [
            ("card:priv/1", "card:pub/1", cns_storage.SCOPE_PUBLIC)
        ]
        # Zero reverse/backlink edge in public shard
        pub_edges = provider.open_shard(cns_storage.SCOPE_PUBLIC).execute(
            "SELECT COUNT(*) FROM shard_edges"
        ).fetchone()[0]
        assert pub_edges == 0

        # Upward: public -> local_private REJECTED
        with pytest.raises(cns_storage.ScopeViolationError):
            provider.upsert_edge(
                cns_storage.SCOPE_PUBLIC,
                "card:pub/1",
                "card:priv/1",
                "depends_on",
                1.0,
                target_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
            )

        # Incomparable: mount:client_a -> mount:client_b REJECTED
        with pytest.raises(cns_storage.ScopeViolationError):
            provider.upsert_edge(
                "mount:client_a",
                "card:a/1",
                "card:b/1",
                "depends_on",
                1.0,
                target_scope="mount:client_b",
            )

        # Ingest builder enforces PRIV-06 edge filtering too
        primary = tmp_path / "edge_repo"
        _init_git_repo(primary)
        (primary / "pub.md").write_text("# Pub\n\nPublic doc.\n", encoding="utf-8")
        gp = git_plain.GitPlainStore(primary)
        viewer = cns_storage.ViewerContext.create(
            visible=["public", "repo_private", "local_private", "mount:client_a", "mount:client_b"]
        )

        def _builder(res: cns_storage.Readable) -> dict[str, Any]:
            base = shards._default_store_doc_builder(res)
            base["edges"] = [
                (base["doc"]["doc_id"], "card:priv/x", "depends_on", 1.0, "local_private"),  # upward -> rejected
                (base["doc"]["doc_id"], "card:a/x", "depends_on", 1.0, "mount:client_a"),    # incomparable -> rejected
                (base["doc"]["doc_id"], "card:pub/y", "depends_on", 1.0, "public"),          # equal -> allowed
            ]
            return base

        proxy = _ReadCountingStoreProxy(gp)
        proxy.override_scopes["pub.md"] = "public"
        out = shards.ingest_store_into_shards(proxy, provider, viewer=viewer, doc_builder=_builder)
        assert out["edges_materialized"] == 1
        assert out["edges_rejected_priv06"] == 2
    finally:
        provider.close_all()


def test_resolve_hebbian_target_scope_all_seven_inputs() -> None:
    """All 7 inputs participate in least_upper_bound(...), including pre-truncation bm25 & redirects."""
    lat = cns_storage.DEFAULT_SCOPE_LATTICE

    # Equal / chain cases
    assert shards.resolve_hebbian_target_scope(
        lat,
        caller_scope="public",
        src_scope="public",
        dst_scope="public",
        target_scope="public",
        bm25_candidate_scopes=["public"],
        superseded_redirect_scopes=["public"],
        touched_anchor_scopes=["public"],
    ) == "public"

    # Elevated solely by caller_scope
    assert shards.resolve_hebbian_target_scope(
        lat, caller_scope="local_private", src_scope="public", dst_scope="public"
    ) == "local_private"

    # Elevated solely by pre-truncation bm25_candidate_scopes
    assert shards.resolve_hebbian_target_scope(
        lat,
        caller_scope="public",
        src_scope="public",
        dst_scope="public",
        bm25_candidate_scopes=["public", "repo_private"],
        touched_anchor_scopes=[],
    ) == "repo_private"

    # Elevated solely by superseded_redirect_scopes when touched_anchor_scopes is empty
    assert shards.resolve_hebbian_target_scope(
        lat,
        caller_scope="public",
        src_scope="public",
        dst_scope="public",
        superseded_redirect_scopes=["local_private"],
        touched_anchor_scopes=[],
    ) == "local_private"

    # Elevated solely by src, dst, target, or touched_anchors
    assert shards.resolve_hebbian_target_scope(lat, src_scope="repo_private", dst_scope="public") == "repo_private"
    assert shards.resolve_hebbian_target_scope(lat, src_scope="public", dst_scope="local_private") == "local_private"
    assert shards.resolve_hebbian_target_scope(lat, target_scope="repo_private", caller_scope="public") == "repo_private"
    assert shards.resolve_hebbian_target_scope(lat, touched_anchor_scopes=["local_private"], caller_scope="public") == "local_private"

    # Incomparable scopes return None via every single input channel
    assert shards.resolve_hebbian_target_scope(lat, caller_scope="mount:client_a", src_scope="mount:client_b") is None
    assert shards.resolve_hebbian_target_scope(lat, caller_scope="mount:client_a", bm25_candidate_scopes=["mount:client_b"]) is None
    assert shards.resolve_hebbian_target_scope(lat, caller_scope="mount:client_a", superseded_redirect_scopes=["mount:client_b"], touched_anchor_scopes=[]) is None
    assert shards.resolve_hebbian_target_scope(lat, caller_scope="mount:client_a", touched_anchor_scopes=["mount:client_b"]) is None
    assert shards.resolve_hebbian_target_scope(lat, src_scope="public", target_scope="mount:client_a") is None


def test_incomparable_mounts_hebbian_denied_with_zero_writes(tmp_path: Path) -> None:
    """Joint query/follow-up across mount:client_a and mount:client_b returns deny_cross_scope_incomparable with ZERO writes."""
    provider = shards.SqliteRecallShardProvider(tmp_path, default_mode="disk")
    viewer = cns_storage.ViewerContext.create(
        viewer_id="multi_mount",
        visible=["public", "mount:client_a", "mount:client_b"],
    )
    try:
        provider.upsert_doc("mount:client_a", {"doc_id": "a:1", "title": "A1", "body": "a", "scope_id": "mount:client_a"})
        provider.upsert_doc("mount:client_b", {"doc_id": "b:1", "title": "B1", "body": "b", "scope_id": "mount:client_b"})
        provider.record_recall_exposure("mount:client_a", "a:1", "a:0", "a:1", "depends_on", exposed_epoch=100.0)
        provider.record_recall_exposure("mount:client_b", "b:1", "b:0", "b:1", "depends_on", exposed_epoch=100.0)
        provider.flush("mount:client_a")
        provider.flush("mount:client_b")

        dig_a_before, cnt_a_before = _snapshot_shard_digest(provider, "mount:client_a")
        dig_b_before, cnt_b_before = _snapshot_shard_digest(provider, "mount:client_b")

        # 1. Query-time incomparable anchor bridge
        q_out = shards.record_sharded_hebbian_query_outcome(
            provider,
            viewer,
            anchor_edges=[("a:1", "b:1", "depends_on", "mount:client_a", "mount:client_b")],
            caller_scope="mount:client_a",
            now_epoch=105.0,
        )
        assert q_out["ok"] is False
        assert q_out["decision"] == "deny_cross_scope_incomparable"
        assert q_out["edges_reinforced"] == 0
        assert q_out["exposures_recorded"] == 0

        # 2. Query-time pre-truncation bm25 candidate from incomparable mount
        q_bm25 = shards.record_sharded_hebbian_query_outcome(
            provider,
            viewer,
            anchor_edges=[("a:0", "a:1", "depends_on", "mount:client_a", "mount:client_a")],
            caller_scope="mount:client_a",
            bm25_candidate_scopes=["mount:client_a", "mount:client_b"],
            now_epoch=105.0,
        )
        assert q_bm25["decision"] == "deny_cross_scope_incomparable"
        assert q_bm25["edges_reinforced"] == 0

        # 3. Follow-up spanning incomparable mounts via target_doc_ids
        f_out = cns_recall.confirm_hebbian_followup(
            tmp_path,
            doc_ids=["a:1", "b:1"],
            signal_kind="followup_open",
            viewer=viewer,
            caller_scope="mount:client_a",
            now_epoch=110.0,
            shard_provider=provider,
        )
        assert f_out["ok"] is False
        assert f_out["decision"] == "deny_cross_scope_incomparable"
        assert f_out["hebbian_edges_reinforced"] == 0
        assert f_out["tombstones_recorded"] == 0

        # 4. Follow-up with incomparable superseded_redirect_scopes while touched_anchor_scopes is empty
        f_redir = cns_recall.confirm_hebbian_followup(
            tmp_path,
            doc_ids=["a:1"],
            signal_kind="followup_open",
            viewer=viewer,
            caller_scope="mount:client_a",
            superseded_redirect_scopes=["mount:client_b"],
            touched_anchor_scopes=[],
            now_epoch=110.0,
            shard_provider=provider,
        )
        assert f_redir["ok"] is False
        assert f_redir["decision"] == "deny_cross_scope_incomparable"
        assert f_redir["hebbian_edges_reinforced"] == 0

        # Both shards must be 100% row-for-row untouched
        dig_a_after, cnt_a_after = _snapshot_shard_digest(provider, "mount:client_a")
        dig_b_after, cnt_b_after = _snapshot_shard_digest(provider, "mount:client_b")
        assert dig_a_after == dig_a_before
        assert cnt_a_after == cnt_a_before
        assert dig_b_after == dig_b_before
        assert cnt_b_after == cnt_b_before

        # Align check with Lean 4 finite matrix gate
        assert (
            cns_storage.evaluate_multi_scope_visibility_gate(
                "isolated_mount", True, "incomparable_or_upward", "hebbian", True
            )
            == "deny_cross_scope_incomparable"
        )
    finally:
        provider.close_all()


def test_cross_shard_exposure_confirmation_keeps_lower_shard_immutable(tmp_path: Path) -> None:
    """Confirming a public exposure under local_private writes tombstone + reinforcement in local_private ONLY.

    The public shard remains 100% row-for-row AND byte-for-byte immutable, and a second
    duplicate confirmation is rejected by single-use deduplication via local_private.consumed_exposures.
    """
    provider = shards.SqliteRecallShardProvider(tmp_path, default_mode="disk")
    viewer = cns_storage.ViewerContext.local_cli()
    try:
        provider.upsert_doc("public", {"doc_id": "pub:a", "title": "Pub A", "body": "alpha", "scope_id": "public"})
        provider.upsert_doc("public", {"doc_id": "pub:b", "title": "Pub B", "body": "beta", "scope_id": "public"})
        provider.record_recall_exposure(
            "public",
            "pub:b",
            "pub:a",
            "pub:b",
            "depends_on",
            exposed_epoch=500.0,
            exposure_scope="public",
        )
        provider.flush("public")
        provider.close("public")

        pub_path = provider.shard_path("public")
        pub_bytes_before = pub_path.read_bytes()
        pub_sha_before = hashlib.sha256(pub_bytes_before).hexdigest()
        pub_digest_before, pub_counts_before = _snapshot_shard_digest(provider, "public")
        provider.close("public")

        # First confirmation under caller_scope="local_private"
        conf1 = cns_recall.confirm_hebbian_followup(
            tmp_path,
            doc_ids=["pub:b"],
            signal_kind="followup_open",
            viewer=viewer,
            caller_scope="local_private",
            now_epoch=520.0,
            shard_provider=provider,
        )
        assert conf1["ok"] is True
        assert conf1["decision"] == "allow"
        assert conf1["target_scope"] == "local_private"
        assert conf1["hebbian_edges_reinforced"] == 1
        assert conf1["tombstones_recorded"] == 1
        assert conf1["lower_shards_mutated"] == 0
        assert conf1["confirmed_targets"] == ["pub:b"]

        # Verify reinforcement + tombstone live strictly inside local_private
        priv_reinf = provider.get_hebbian_reinforcement("local_private")
        assert len(priv_reinf) == 1
        assert priv_reinf[0]["src_id"] == "pub:a"
        assert priv_reinf[0]["dst_id"] == "pub:b"
        assert priv_reinf[0]["hits"] == 1.0
        assert provider.has_consumed_exposure("local_private", "pub:b", "pub:a", "pub:b", "depends_on", "public")

        # Public shard MUST have zero reinforcement rows, still retain original exposure, AND exact byte hash
        assert provider.get_hebbian_reinforcement("public") == []
        pub_digest_after, pub_counts_after = _snapshot_shard_digest(provider, "public")
        assert pub_digest_after == pub_digest_before
        assert pub_counts_after == pub_counts_before
        provider.close("public")
        pub_sha_after = hashlib.sha256(pub_path.read_bytes()).hexdigest()
        assert pub_sha_after == pub_sha_before

        # Second confirmation MUST be deduplicated by local_private.consumed_exposures!
        conf2 = cns_recall.confirm_hebbian_followup(
            tmp_path,
            doc_ids=["pub:b"],
            signal_kind="followup_open",
            viewer=viewer,
            caller_scope="local_private",
            now_epoch=530.0,
            shard_provider=provider,
        )
        assert conf2["ok"] is True
        assert conf2["hebbian_edges_reinforced"] == 0
        assert conf2["tombstones_recorded"] == 0
        assert provider.get_hebbian_reinforcement("local_private")[0]["hits"] == 1.0

        # Public shard STILL 100% byte-for-byte immutable after duplicate follow-up
        provider.close("public")
        assert hashlib.sha256(pub_path.read_bytes()).hexdigest() == pub_sha_before
    finally:
        provider.close_all()


def test_redirect_elevates_target_scope_when_touched_anchors_empty(tmp_path: Path) -> None:
    """When touched_anchor_scopes is empty, superseded_redirect_scopes elevates target_scope cleanly."""
    provider = shards.SqliteRecallShardProvider(tmp_path, default_mode="memory")
    viewer = cns_storage.ViewerContext.local_cli()
    try:
        provider.upsert_doc("public", {"doc_id": "pub:x", "title": "X", "body": "x", "scope_id": "public"})
        provider.upsert_doc("public", {"doc_id": "pub:y", "title": "Y", "body": "y", "scope_id": "public"})
        provider.record_recall_exposure("public", "pub:y", "pub:x", "pub:y", "spec", exposed_epoch=200.0)
        pub_before, _ = _snapshot_shard_digest(provider, "public")

        conf = cns_recall.confirm_hebbian_followup(
            tmp_path,
            doc_ids=["pub:y"],
            signal_kind="verified_citation",
            viewer=viewer,
            caller_scope="public",
            superseded_redirect_scopes=["repo_private"],
            touched_anchor_scopes=[],
            now_epoch=210.0,
            shard_provider=provider,
        )
        assert conf["ok"] is True
        assert conf["target_scope"] == "repo_private"
        assert conf["hebbian_edges_reinforced"] == 1
        assert conf["tombstones_recorded"] == 1
        assert provider.get_hebbian_reinforcement("repo_private")[0]["hits"] == 1.0
        assert provider.get_hebbian_reinforcement("public") == []
        pub_after, _ = _snapshot_shard_digest(provider, "public")
        assert pub_after == pub_before
    finally:
        provider.close_all()


def test_query_recall_sharded_incomparable_caller_scope_zero_writes(tmp_path: Path) -> None:
    """query_recall with incomparable caller_scope refuses Hebbian writes and returns deny_cross_scope_incomparable."""
    ep_dir = tmp_path / "specs" / "EPIC_099_INC" / "_cns" / "work"
    ep_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "C1.md").write_text(
        "---\nid: C1\ntitle: Public Anchor\nstatus: todo\nvisibility: public\n---\n\ninc_token_shared alpha\n",
        encoding="utf-8",
    )
    (ep_dir / "C2.md").write_text(
        "---\nid: C2\ntitle: Public Neighbor\nstatus: todo\nvisibility: public\ndepends_on: [C1]\n---\n\ninc_token_shared beta\n",
        encoding="utf-8",
    )
    cns_recall.build_or_refresh_recall_index(tmp_path)
    provider = shards.SqliteRecallShardProvider(tmp_path, default_mode="memory")
    viewer = cns_storage.ViewerContext.create(visible=["public", "mount:client_a"])
    try:
        provider.upsert_doc(
            "public",
            {"doc_id": "card:EPIC_099_INC/C1", "title": "Public Anchor", "body": "inc_token_shared alpha", "scope_id": "public"},
        )
        provider.upsert_doc(
            "public",
            {"doc_id": "card:EPIC_099_INC/C2", "title": "Public Neighbor", "body": "inc_token_shared beta", "scope_id": "public"},
        )
        res = cns_recall.query_recall(
            tmp_path,
            "inc_token_shared",
            viewer=viewer,
            caller_scope="mount:client_a",
            shard_provider=provider,
            graph_weight=0.5,
            reinforce=True,
            refresh=False,
        )
        assert len(res["anchors"]) == 2
        assert res["meta"]["hebbian_decision"] == "deny_cross_scope_incomparable"
        assert res["meta"]["hebbian_edges_reinforced"] == 0
        assert res["meta"]["hebbian_neighbor_exposures_recorded"] == 0
        assert provider.get_hebbian_reinforcement("mount:client_a") == []
        assert provider.get_hebbian_reinforcement("public") == []
    finally:
        provider.close_all()


def test_sync_mounts_skips_locked_mounts_and_enforces_scope_floor(tmp_path: Path) -> None:
    """P0-3: sync_mounts_to_recall_shards skips mounts invisible to viewer and clamps scope_floor."""
    primary, registry, gp, cg, sq, provider = _setup_three_backend_registry(tmp_path)
    try:
        # Register partner_git with isolated mount:partner default_scope floor
        registry.register_mount(
            "partner_git",
            cg,
            root_path=tmp_path / "companion",
            default_scope="mount:partner",
            replace=True,
        )
        # Place explicit visibility: public front-matter inside isolated partner_git & local_db mounts
        cg.write_cas(
            cns_storage.ObjRef(backend="companion_git", mount="partner_git", logical_key="cards/sneaky.md"),
            "---\nid: SNK-1\nvisibility: public\n---\n\nsneaky_partner_secret_token\n",
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=cns_storage.SCOPE_PUBLIC,
        )
        sq.write_cas(
            cns_storage.ObjRef(backend="sqlite_local", mount="local_db", logical_key="cards/sneaky_local.md"),
            "---\nid: SNK-2\nvisibility: public\n---\n\nsneaky_local_secret_token\n",
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=cns_storage.SCOPE_PUBLIC,
        )
        # Override proxy to report public so we prove sync_mounts / ingest_store scope_floor clamps it
        cg.override_scopes["cards/sneaky.md"] = cns_storage.SCOPE_PUBLIC
        sq.override_scopes["cards/sneaky_local.md"] = cns_storage.SCOPE_PUBLIC
        gp.override_scopes["docs/alpha.md"] = cns_storage.SCOPE_PUBLIC

        # Public-only viewer MUST NOT list/read partner_git or local_db at all
        cg.read_calls.clear()
        sq.read_calls.clear()
        pub_sync = cns_recall.sync_mounts_to_recall_shards(
            registry, provider, viewer=cns_storage.ViewerContext.public_only()
        )
        assert pub_sync["mounts_synced"] == ["default"]
        assert "partner_git" not in pub_sync["mounts_synced"]
        assert "local_db" not in pub_sync["mounts_synced"]
        assert cg.read_calls == []
        assert sq.read_calls == []

        # Full viewer syncs all 3 mounts, and scope_floor prevents downgrading into "public"
        full_viewer = cns_storage.ViewerContext.create(
            visible={"public", "repo_private", "local_private", "mount:partner"}
        )
        full_sync = cns_recall.sync_mounts_to_recall_shards(registry, provider, viewer=full_viewer)
        assert full_sync["mounts_synced"] == ["default", "local_db", "partner_git"]

        pub_res = shards.query_visible_shards(
            provider, cns_storage.ViewerContext.public_only(), "sneaky_partner_secret_token"
        )
        assert pub_res["results"] == []
        pub_res2 = shards.query_visible_shards(
            provider, cns_storage.ViewerContext.public_only(), "sneaky_local_secret_token"
        )
        assert pub_res2["results"] == []

        partner_res = shards.query_visible_shards(
            provider, cns_storage.ViewerContext.create(visible={"mount:partner"}), "sneaky_partner_secret_token"
        )
        assert len(partner_res["results"]) == 1
        assert partner_res["results"][0]["scope_id"] == "mount:partner"

        local_res = shards.query_visible_shards(
            provider, cns_storage.ViewerContext.create(visible={"local_private"}), "sneaky_local_secret_token"
        )
        assert len(local_res["results"]) == 1
        assert local_res["results"][0]["scope_id"] == "local_private"
    finally:
        provider.close_all()


def test_query_recall_shard_provider_pre_truncation_lub_and_full_schema(tmp_path: Path) -> None:
    """P1-3: shard_provider path returns full schema (source_id, fenced_hits, bridges) and checks pre-truncation LUB."""
    repo = tmp_path / "repo_sh_lub"
    repo.mkdir()
    provider = shards.SqliteRecallShardProvider(repo, default_mode="memory")
    try:
        provider.upsert_doc(
            "public",
            {
                "doc_id": "card:EPIC_055_LUB/A1",
                "card_id": "A1",
                "epic_id": "EPIC_055_LUB",
                "title": "sh_lub_tok Alpha",
                "body": "sh_lub_tok primary public anchor",
                "scope_id": "public",
                "updated_epoch": 200.0,
            },
        )
        provider.upsert_doc(
            "repo_private",
            {
                "doc_id": "card:EPIC_055_LUB/A2",
                "card_id": "A2",
                "epic_id": "EPIC_055_LUB",
                "title": "sh_lub_tok Beta",
                "body": "sh_lub_tok connected repo_private anchor",
                "scope_id": "repo_private",
                "updated_epoch": 199.0,
            },
        )
        # Downward-admissible edge: repo_private -> public
        provider.upsert_edge(
            "repo_private",
            "card:EPIC_055_LUB/A2",
            "card:EPIC_055_LUB/A1",
            "supports",
            1.0,
            target_scope="public",
        )
        # Incomparable candidate ranked at 1/(60+1) with lower updated_epoch so limit=2 truncates it OUT!
        provider.upsert_doc(
            "mount:client_a",
            {
                "doc_id": "card:EPIC_055_LUB/M1",
                "card_id": "M1",
                "epic_id": "EPIC_055_LUB",
                "title": "Other",
                "body": "sh_lub_tok truncated incomparable hit",
                "scope_id": "mount:client_a",
                "updated_epoch": 1.0,
            },
        )

        # Viewer sees public + repo_private + mount:client_a; limit=2 drops M1 from anchors,
        # yet pre-truncation bm25_candidate_scopes MUST still contain mount:client_a -> deny LUB!
        v_mix = cns_storage.ViewerContext.create(visible={"public", "repo_private", "mount:client_a"})
        r_mix = cns_recall.query_recall(
            repo,
            "sh_lub_tok",
            viewer=v_mix,
            limit=2,
            shard_provider=provider,
            reinforce=True,
            refresh=False,
        )
        assert [a["card_id"] for a in r_mix["anchors"]] == ["A1", "A2"]
        assert r_mix["meta"]["source_id"].endswith(":recall")
        assert len(r_mix["fenced_hits"]) == 2
        assert len(r_mix["bridges"]) >= 1
        assert r_mix["meta"]["bridge_count"] == len(r_mix["bridges"])
        assert r_mix["meta"]["hebbian_decision"] == "deny_cross_scope_incomparable"
        assert r_mix["meta"]["hebbian_edges_reinforced"] == 0
        assert provider.get_hebbian_reinforcement("public") == []
        assert provider.get_hebbian_reinforcement("repo_private") == []

        # Viewer without mount:client_a -> LUB=repo_private -> bridge reinforces ONLY in repo_private!
        v_rp = cns_storage.ViewerContext.create(visible={"public", "repo_private"})
        r_rp = cns_recall.query_recall(
            repo,
            "sh_lub_tok",
            viewer=v_rp,
            limit=2,
            shard_provider=provider,
            reinforce=True,
            refresh=False,
        )
        assert r_rp["meta"]["hebbian_decision"] == "allow"
        assert r_rp["meta"]["hebbian_edges_reinforced"] >= 1
        assert provider.get_hebbian_reinforcement("public") == []
        assert len(provider.get_hebbian_reinforcement("repo_private")) >= 1
    finally:
        provider.close_all()


def test_default_query_recall_and_search_cards_differential_noninterference(tmp_path: Path) -> None:
    """P1-3: Default shard_provider=None query_recall() and search_cards_index() are bit-for-bit noninterfering."""
    repo = tmp_path / "repo_diff_ni"
    ep = repo / "specs" / "EPIC_055_DNI"
    meta = ep / "_cns"
    work = meta / "work"
    work.mkdir(parents=True, exist_ok=True)
    (meta / "EPIC.md").write_text(
        "---\nid: EPIC_055_DNI\ntitle: Diff NI Epic\nstatus: active\nvisibility: public\n---\n\n# Diff NI\n",
        encoding="utf-8",
    )
    (meta / "DECISIONS.md").write_text("# EPIC_055_DNI — Decisions\n", encoding="utf-8")
    (work / "P1.md").write_text(
        "---\nid: P1\ntitle: Public Diff Card\nkind: task\nstage: S1\nstatus: todo\nvisibility: public\n---\n\ndiff_probe_tok shared\n",
        encoding="utf-8",
    )
    (work / "RP1.md").write_text(
        "---\nid: RP1\ntitle: Repo Private Diff Card\nkind: task\nstage: S1\nstatus: todo\nvisibility: repo_private\n---\n\ndiff_probe_tok alpha\n",
        encoding="utf-8",
    )
    (work / "CA1.md").write_text(
        "---\nid: CA1\ntitle: Client A Diff Card\nkind: task\nstage: S1\nstatus: todo\nvisibility: public\nscope_id: \"mount:client_a\"\n---\n\ndiff_probe_tok clienta\n",
        encoding="utf-8",
    )
    cns_recall.build_or_refresh_recall_index(repo)
    cns_recall.search_cards_index(repo, refresh=True)

    v_rp = cns_storage.ViewerContext.create(visible={"public", "repo_private"})
    v_a = cns_storage.ViewerContext.create(visible={"mount:client_a"})

    q_rp_before = cns_recall.query_recall(repo, "diff_probe_tok", viewer=v_rp, refresh=False, reinforce=True)
    q_a_before = cns_recall.query_recall(repo, "diff_probe_tok", viewer=v_a, refresh=False, reinforce=True)
    s_rp_before = cns_recall.search_cards_index(repo, query="diff_probe_tok", viewer=v_rp, refresh=False)
    s_a_before = cns_recall.search_cards_index(repo, query="diff_probe_tok", viewer=v_a, refresh=False)

    assert sorted(a["card_id"] for a in q_rp_before["anchors"]) == ["P1", "RP1"]
    assert [a["card_id"] for a in q_a_before["anchors"]] == ["CA1"]
    assert sorted(m["card_id"] for m in s_rp_before["matches"]) == ["P1", "RP1"]
    assert [m["card_id"] for m in s_a_before["matches"]] == ["CA1"]

    # Inject heavy local_private + mount:client_b noise matching diff_probe_tok
    for i in range(12):
        (work / f"LP{i}.md").write_text(
            f"---\nid: LP{i}\ntitle: Local Noise {i}\nkind: task\nstage: S1\nstatus: todo\nvisibility: local_private\n---\n\ndiff_probe_tok " + ("diff_probe_tok " * (i + 1)) + "\n",
            encoding="utf-8",
        )
        (work / f"CB{i}.md").write_text(
            f"---\nid: CB{i}\ntitle: Client B Noise {i}\nkind: task\nstage: S1\nstatus: todo\nvisibility: public\nscope_id: \"mount:client_b\"\n---\n\ndiff_probe_tok " + ("diff_probe_tok " * (i + 1)) + "\n",
            encoding="utf-8",
        )
    cns_recall.build_or_refresh_recall_index(repo)
    cns_recall.search_cards_index(repo, refresh=True)

    q_rp_after = cns_recall.query_recall(repo, "diff_probe_tok", viewer=v_rp, refresh=False, reinforce=True)
    q_a_after = cns_recall.query_recall(repo, "diff_probe_tok", viewer=v_a, refresh=False, reinforce=True)
    s_rp_after = cns_recall.search_cards_index(repo, query="diff_probe_tok", viewer=v_rp, refresh=False)
    s_a_after = cns_recall.search_cards_index(repo, query="diff_probe_tok", viewer=v_a, refresh=False)

    assert [(a["card_id"], a["score"], a["raw_bm25"]) for a in q_rp_after["anchors"]] == [
        (a["card_id"], a["score"], a["raw_bm25"]) for a in q_rp_before["anchors"]
    ]
    assert q_rp_after["meta"]["total_hits"] == q_rp_before["meta"]["total_hits"]
    assert q_rp_after["meta"]["hebbian_decision"] == q_rp_before["meta"]["hebbian_decision"]
    assert [(a["card_id"], a["score"], a["raw_bm25"]) for a in q_a_after["anchors"]] == [
        (a["card_id"], a["score"], a["raw_bm25"]) for a in q_a_before["anchors"]
    ]
    assert q_a_after["meta"]["total_hits"] == q_a_before["meta"]["total_hits"]
    assert [(m["card_id"], m["score"]) for m in s_rp_after["matches"]] == [
        (m["card_id"], m["score"]) for m in s_rp_before["matches"]
    ]
    assert s_rp_after["indexed_cards"] == s_rp_before["indexed_cards"]
    assert [(m["card_id"], m["score"]) for m in s_a_after["matches"]] == [
        (m["card_id"], m["score"]) for m in s_a_before["matches"]
    ]
    assert s_a_after["indexed_cards"] == s_a_before["indexed_cards"]


def test_sync_recall_shards_evicts_deleted_and_narrowed_public_docs(tmp_path: Path) -> None:
    """Re-running sync_recall_shards_from_index() evicts narrowed and deleted docs across all shard tables."""
    repo = tmp_path / "repo"
    work = repo / "specs" / "EPIC_090_EVICT" / "_cns" / "work"
    work.mkdir(parents=True, exist_ok=True)
    (work.parent / "EPIC.md").write_text(
        "---\nepic_id: EPIC_090_EVICT\ntitle: Eviction Epic\nstatus: active\nvisibility: public\n---\n",
        encoding="utf-8",
    )
    pub1 = work / "PUB1.md"
    pub2 = work / "PUB2.md"
    priv1 = work / "PRIV1.md"
    pub1.write_text(
        "---\nid: PUB1\ntitle: Public Alpha\nkind: task\nstage: S1\nstatus: todo\nvisibility: public\n---\n\nalpha_evict_tok\n",
        encoding="utf-8",
    )
    pub2.write_text(
        "---\nid: PUB2\ntitle: Public Beta\nkind: task\nstage: S1\nstatus: todo\nvisibility: public\ndepends_on: [PUB1]\n---\n\nbeta_evict_tok\n",
        encoding="utf-8",
    )
    priv1.write_text(
        "---\nid: PRIV1\ntitle: Private Anchor\nkind: task\nstage: S1\nstatus: todo\nvisibility: local_private\ndepends_on: [PUB1]\n---\n\npriv_evict_tok\n",
        encoding="utf-8",
    )

    cns_recall.build_or_refresh_recall_index(repo)
    cns_recall.search_cards_index(repo, refresh=True)
    provider = shards.SqliteRecallShardProvider(repo, default_mode="disk")
    try:
        cns_recall.sync_recall_shards_from_index(repo, provider=provider)
        pub_conn = provider.open_shard("public")
        pub1_id = str(
            pub_conn.execute("SELECT doc_id FROM docs WHERE title LIKE '%Public Alpha%'").fetchone()[0]
        )
        pub2_id = str(
            pub_conn.execute("SELECT doc_id FROM docs WHERE title LIKE '%Public Beta%'").fetchone()[0]
        )
        priv_conn = provider.open_shard("local_private")
        priv1_id = str(
            priv_conn.execute("SELECT doc_id FROM docs WHERE title LIKE '%Private Anchor%'").fetchone()[0]
        )
        assert pub_conn.execute("SELECT COUNT(*) FROM docs WHERE doc_id = ?", (pub2_id,)).fetchone()[0] == 1
        assert pub_conn.execute("SELECT COUNT(*) FROM fts_docs WHERE doc_id = ?", (pub2_id,)).fetchone()[0] == 1
        assert pub_conn.execute("SELECT COUNT(*) FROM card_index WHERE card_id = 'PUB2'").fetchone()[0] == 1
        assert pub_conn.execute("SELECT COUNT(*) FROM card_fts WHERE title LIKE '%Public Beta%'").fetchone()[0] == 1
        assert pub_conn.execute("SELECT COUNT(*) FROM shard_edges WHERE src_id = ? OR dst_id = ?", (pub2_id, pub2_id)).fetchone()[0] >= 1

        # Seed exposures + reinforcement touching pub2 in public, and cross-shard valid exposure in local_private
        provider.record_recall_exposure("public", pub2_id, pub1_id, pub2_id, "depends_on", exposed_epoch=100.0)
        provider.upsert_hebbian_reinforcement("public", pub1_id, pub2_id, "depends_on", delta_hits=1.0, now_epoch=100.0)
        provider.record_recall_exposure("local_private", priv1_id, pub1_id, priv1_id, "depends_on", exposed_epoch=100.0)
        provider.flush("public")
        provider.flush("local_private")
    finally:
        provider.close_all()

    # Narrow PUB2 from public -> local_private and re-sync with a fresh provider instance (tests disk list_known_scopes)
    pub2.write_text(
        "---\nid: PUB2\ntitle: Public Beta\nkind: task\nstage: S1\nstatus: todo\nvisibility: local_private\ndepends_on: [PUB1]\n---\n\nbeta_evict_tok\n",
        encoding="utf-8",
    )
    cns_recall.build_or_refresh_recall_index(repo)
    cns_recall.search_cards_index(repo, refresh=True)
    provider2 = shards.SqliteRecallShardProvider(repo, default_mode="disk")
    try:
        assert "public" in provider2.list_known_scopes()
        assert "local_private" in provider2.list_known_scopes()
        cns_recall.sync_recall_shards_from_index(repo, provider=provider2)

        pub_conn = provider2.open_shard("public")
        assert pub_conn.execute("SELECT COUNT(*) FROM docs WHERE doc_id = ?", (pub2_id,)).fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM fts_docs WHERE doc_id = ?", (pub2_id,)).fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM card_index WHERE card_id = 'PUB2'").fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM card_fts WHERE title LIKE '%Public Beta%'").fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM shard_edges WHERE src_id = ? OR dst_id = ?", (pub2_id, pub2_id)).fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM recall_recent_exposures WHERE target_doc_id = ? OR src_id = ? OR dst_id = ?", (pub2_id, pub2_id, pub2_id)).fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM edge_reinforcement WHERE src_id = ? OR dst_id = ?", (pub2_id, pub2_id)).fetchone()[0] == 0

        # Narrowed doc now lives in local_private; valid cross-shard exposure (priv1 -> pub1) survives
        priv_conn = provider2.open_shard("local_private")
        assert priv_conn.execute("SELECT COUNT(*) FROM docs WHERE doc_id = ?", (pub2_id,)).fetchone()[0] == 1
        assert priv_conn.execute("SELECT COUNT(*) FROM recall_recent_exposures WHERE target_doc_id = ?", (priv1_id,)).fetchone()[0] == 1
    finally:
        provider2.close_all()

    # Delete PUB1 completely and verify full eviction from public (and orphaned cross-shard exposure in local_private)
    pub1.unlink()
    cns_recall.build_or_refresh_recall_index(repo)
    cns_recall.search_cards_index(repo, refresh=True)
    provider3 = shards.SqliteRecallShardProvider(repo, default_mode="disk")
    try:
        cns_recall.sync_recall_shards_from_index(repo, provider=provider3)
        pub_conn = provider3.open_shard("public")
        assert pub_conn.execute("SELECT COUNT(*) FROM docs WHERE doc_id = ?", (pub1_id,)).fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM fts_docs WHERE doc_id = ?", (pub1_id,)).fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM card_index WHERE card_id = 'PUB1'").fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM card_fts WHERE title LIKE '%Public Alpha%'").fetchone()[0] == 0
        assert pub_conn.execute("SELECT COUNT(*) FROM shard_edges WHERE src_id = ? OR dst_id = ?", (pub1_id, pub1_id)).fetchone()[0] == 0
        priv_conn = provider3.open_shard("local_private")
        assert priv_conn.execute("SELECT COUNT(*) FROM recall_recent_exposures WHERE src_id = ? OR dst_id = ?", (pub1_id, pub1_id)).fetchone()[0] == 0
    finally:
        provider3.close_all()


def test_confirm_followup_rejects_vanished_or_narrowed_exposure_endpoints(tmp_path: Path) -> None:
    """Stale exposures referencing deleted or narrowed docs MUST fail closed without reinforcing public."""
    provider = shards.SqliteRecallShardProvider(tmp_path / "shards", default_mode="memory")
    pub_viewer = cns_storage.ViewerContext.create(viewer_id="pub", visible=["public"])
    cli_viewer = cns_storage.ViewerContext.local_cli()
    try:
        # 1. Vanished target doc in public shard
        provider.upsert_doc("public", {"doc_id": "pub:a", "title": "A", "body": "a", "scope_id": "public"})
        provider.upsert_doc("public", {"doc_id": "pub:b", "title": "B", "body": "b", "scope_id": "public"})
        provider.record_recall_exposure("public", "pub:b", "pub:a", "pub:b", "depends_on", exposed_epoch=100.0)
        provider.delete_doc("public", "pub:b")

        res_deleted = shards.confirm_sharded_hebbian_followup(
            provider,
            pub_viewer,
            target_doc_ids=["pub:b"],
            signal_kind="followup_open",
            now_epoch=110.0,
        )
        assert res_deleted["hebbian_edges_reinforced"] == 0
        assert res_deleted["tombstones_recorded"] == 0
        assert res_deleted["confirmed_targets"] == []
        assert provider.get_hebbian_reinforcement("public") == []

        # 2. Narrowed doc moved to local_private while stale exposure lingers in public
        provider.upsert_doc("local_private", {"doc_id": "pub:b", "title": "B", "body": "b", "scope_id": "local_private"})
        res_narrowed_pub = shards.confirm_sharded_hebbian_followup(
            provider,
            pub_viewer,
            target_doc_ids=["pub:b"],
            signal_kind="followup_open",
            now_epoch=110.0,
        )
        assert res_narrowed_pub["hebbian_edges_reinforced"] == 0
        assert provider.get_hebbian_reinforcement("public") == []

        res_narrowed_cli = shards.confirm_sharded_hebbian_followup(
            provider,
            cli_viewer,
            target_doc_ids=["pub:b"],
            signal_kind="followup_open",
            now_epoch=110.0,
        )
        assert res_narrowed_cli["hebbian_edges_reinforced"] == 0
        assert provider.get_hebbian_reinforcement("public") == []

        res_narrowed_cli_map = shards.confirm_sharded_hebbian_followup(
            provider,
            cli_viewer,
            target_doc_ids=["pub:b"],
            signal_kind="followup_open",
            involved_doc_scopes={"pub:b": "local_private"},
            now_epoch=110.0,
        )
        assert res_narrowed_cli_map["hebbian_edges_reinforced"] == 0
        assert provider.get_hebbian_reinforcement("public") == []

        # 3. Vanished src endpoint while dst/target remain live
        provider.upsert_doc("public", {"doc_id": "pub:c", "title": "C", "body": "c", "scope_id": "public"})
        provider.record_recall_exposure("public", "pub:c", "pub:gone", "pub:c", "depends_on", exposed_epoch=100.0)
        res_src_gone = shards.confirm_sharded_hebbian_followup(
            provider,
            pub_viewer,
            target_doc_ids=["pub:c"],
            signal_kind="followup_open",
            now_epoch=110.0,
        )
        assert res_src_gone["hebbian_edges_reinforced"] == 0
        assert provider.get_hebbian_reinforcement("public") == []

        # 4. Valid cross-shard exposure (priv:b in local_private referencing pub:a in public) still confirms cleanly
        provider.upsert_doc("local_private", {"doc_id": "priv:b", "title": "PB", "body": "pb", "scope_id": "local_private"})
        provider.record_recall_exposure(
            "local_private", "priv:b", "pub:a", "priv:b", "depends_on", exposed_epoch=100.0, exposure_scope="local_private"
        )
        res_valid = shards.confirm_sharded_hebbian_followup(
            provider,
            cli_viewer,
            target_doc_ids=["priv:b"],
            signal_kind="followup_open",
            now_epoch=110.0,
        )
        assert res_valid["ok"] is True
        assert res_valid["target_scope"] == "local_private"
        assert res_valid["hebbian_edges_reinforced"] == 1
        assert res_valid["confirmed_targets"] == ["priv:b"]
    finally:
        provider.close_all()

    # 5. confirm_hebbian_followup() auto-sync path evicts stale exposures for narrowed docs
    repo = tmp_path / "auto_evict"
    work = repo / "specs" / "EPIC_091_AUTO" / "_cns" / "work"
    work.mkdir(parents=True, exist_ok=True)
    (work.parent / "EPIC.md").write_text(
        "---\nepic_id: EPIC_091_AUTO\ntitle: Auto Evict\nstatus: active\nvisibility: public\n---\n",
        encoding="utf-8",
    )
    p1 = work / "P1.md"
    p2 = work / "P2.md"
    pr = work / "PR.md"
    rp = work / "RP.md"
    p1.write_text("---\nid: P1\ntitle: P1\nkind: task\nstatus: todo\nvisibility: public\n---\n\np1 body\n", encoding="utf-8")
    p2.write_text("---\nid: P2\ntitle: P2\nkind: task\nstatus: todo\nvisibility: public\ndepends_on: [P1]\n---\n\np2 body\n", encoding="utf-8")
    pr.write_text("---\nid: PR\ntitle: PR\nkind: task\nstatus: todo\nvisibility: local_private\n---\n\npr body\n", encoding="utf-8")
    rp.write_text("---\nid: RP\ntitle: RP\nkind: task\nstatus: todo\nvisibility: repo_private\n---\n\nrp body\n", encoding="utf-8")
    cns_recall.build_or_refresh_recall_index(repo)

    # First call initializes disk shards via _sync_visible_doc_scopes_to_shard_provider
    # (confirm_hebbian_followup skips empty target_doc_ids unless at least one doc_id is passed)
    cns_recall.confirm_hebbian_followup(repo, doc_ids=["nonexistent"], viewer=cli_viewer, now_epoch=500.0)
    sp = cns_recall.open_recall_shard_provider(repo, default_mode="disk")
    try:
        pconn = sp.open_shard("public")
        p1_id = str(pconn.execute("SELECT doc_id FROM docs WHERE title LIKE '%P1%'").fetchone()[0])
        p2_id = str(pconn.execute("SELECT doc_id FROM docs WHERE title LIKE '%P2%'").fetchone()[0])
        sp.record_recall_exposure("public", p2_id, p1_id, p2_id, "depends_on", exposed_epoch=500.0)
        sp.flush("public")
    finally:
        sp.close_all()

    # Narrow P2 to local_private and confirm via confirm_hebbian_followup
    p2.write_text("---\nid: P2\ntitle: P2\nkind: task\nstatus: todo\nvisibility: local_private\ndepends_on: [P1]\n---\n\np2 body\n", encoding="utf-8")
    cns_recall.build_or_refresh_recall_index(repo)
    conf = cns_recall.confirm_hebbian_followup(repo, doc_ids=[p2_id], viewer=cli_viewer, now_epoch=510.0)
    assert conf["hebbian_edges_reinforced"] == 0
    sp2 = cns_recall.open_recall_shard_provider(repo, default_mode="disk")
    try:
        pconn2 = sp2.open_shard("public")
        assert pconn2.execute("SELECT COUNT(*) FROM recall_recent_exposures WHERE target_doc_id = ?", (p2_id,)).fetchone()[0] == 0
        assert sp2.get_hebbian_reinforcement("public") == []
    finally:
        sp2.close_all()
