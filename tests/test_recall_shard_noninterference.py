"""Differential noninterference, codec, and security tests for per-scope recall shards (EPIC_055_SUB S3-02).

Covers:
  1. Runtime protocol conformance for OpaqueShardStore & RecallShardProvider.
  2. Differential BM25 noninterference: inserting/editing/deleting 20 docs & cards
     with overlapping high-frequency query terms in hidden scopes (local_private,
     mount:client_b) leaves public and mount:client_a scores, raw_bm25, ranks,
     doc_ids, and epic_index totals BIT-FOR-BIT identical — and hidden shard
     files are NEVER opened.
  3. Scope-invariant RRF fusion and deterministic tie-breaking.
  4. Dual Python 3.10+ codecs: binary fast path (Python 3.11+) and gzip_bundle
     canonical row-bundle fallback (Python 3.9/3.10) with lazy FTS5 build:
     structured `find` does NOT trigger card_fts build; non-empty query DOES.
  5. Zero plaintext .sqlite disk writes when allow_plaintext_disk_index=False
     via both InMemoryOpaqueShardStore and StoreBackedOpaqueShardStore.
  6. Pre-open symlink rejection, 0o700/0o600 permissions, cross-scope blob swap
     rejection, PRIV-06 downward edge gating, and complete purge().
  7. End-to-end cns_recall.py shard_provider integration.
"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import stat
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_recall  # noqa: E402
import cns_recall_shards as shards  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_sqlite  # noqa: E402


def _seed_sample_doc(
    provider: shards.SqliteRecallShardProvider,
    scope_id: str,
    doc_id: str,
    *,
    title: str,
    body: str,
    epic_id: str = "EPIC_001_DEM",
    updated_epoch: float = 1700000000.0,
    review_status: str = "reviewed",
    mode: shards.ShardMode | None = None,
) -> None:
    provider.upsert_doc(
        scope_id,
        {
            "doc_id": doc_id,
            "kind": "spec",
            "epic_id": epic_id,
            "card_id": doc_id,
            "status": "active",
            "visibility": scope_id,
            "scope_id": scope_id,
            "updated_epoch": updated_epoch,
            "rel_path": f"specs/{epic_id}/{doc_id}.md",
            "title": title,
            "body": body,
            "tokens_meta": f"{epic_id} {doc_id}",
            "review_status": review_status,
        },
        meta={"source": "unit-test", "scope_id": scope_id},
        chunks=[{"chunk_idx": 0, "title": title, "body": body, "tokens_meta": doc_id}],
        mode=mode,
    )


def _seed_sample_card(
    provider: shards.SqliteRecallShardProvider,
    scope_id: str,
    card_id: str,
    *,
    title: str,
    body: str = "",
    epic_id: str = "EPIC_001_DEM",
    epic_dir: str = "specs/EPIC_001_DEM",
    status: str = "todo",
    updated_epoch: float = 1700000000.0,
    mode: shards.ShardMode | None = None,
) -> int:
    return provider.upsert_card(
        scope_id,
        {
            "path": f"{epic_dir}/_cns/work/{scope_id.replace(':', '_')}_{card_id}.md",
            "uid": f"{epic_id}:{scope_id}:{card_id}",
            "epic_id": epic_id,
            "card_id": card_id,
            "epic_dir": epic_dir,
            "title": title,
            "status": status,
            "stage": "S1",
            "kind": "task",
            "severity": "P1",
            "scope_id": scope_id,
            "visibility": scope_id,
            "updated_epoch": updated_epoch,
        },
        body=body or title,
        tokens_meta=f"{epic_id} {card_id}",
        mode=mode,
    )


def _seed_sample_epic(
    provider: shards.SqliteRecallShardProvider,
    scope_id: str,
    *,
    epic_id: str = "EPIC_001_DEM",
    epic_dir: str = "specs/EPIC_001_DEM",
    title: str = "Demo Shared Epic",
    status: str = "active",
    mode: shards.ShardMode | None = None,
) -> None:
    provider.upsert_epic(
        scope_id,
        {
            "epic_id": epic_id,
            "epic_dir": epic_dir,
            "title": title,
            "status": status,
            "scope_id": scope_id,
        },
        mode=mode,
    )


# ---------------------------------------------------------------------------
# 1. Protocol Conformance
# ---------------------------------------------------------------------------


def test_protocols_runtime_checkable(tmp_path: Path) -> None:
    mem_store = shards.InMemoryOpaqueShardStore()
    assert isinstance(mem_store, shards.OpaqueShardStore)

    git_store = cns_storage_git.GitPlainStore(tmp_path)
    backed_store = shards.StoreBackedOpaqueShardStore(git_store)
    assert isinstance(backed_store, shards.OpaqueShardStore)

    provider = shards.SqliteRecallShardProvider(tmp_path, opaque_store=mem_store)
    assert isinstance(provider, shards.RecallShardProvider)


# ---------------------------------------------------------------------------
# 2. Differential BM25 & epic_index Noninterference + Never-Open Guarantee
# ---------------------------------------------------------------------------


def test_differential_bm25_and_epic_index_noninterference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    # Seed visible scopes (public, mount:client_a) and hidden scopes (local_private, mount:client_b)
    seeder = shards.SqliteRecallShardProvider(repo)
    try:
        for sc in ("public", "mount:client_a", "local_private", "mount:client_b"):
            _seed_sample_epic(seeder, sc, epic_id="EPIC_001_DEM", epic_dir="specs/EPIC_001_DEM")

        # Public docs with shared term "quorum"
        _seed_sample_doc(
            seeder,
            "public",
            "pub-1",
            title="Public Quorum Consensus",
            body="quorum consensus protocol notes for general readers alpha",
            updated_epoch=1700000100.0,
        )
        _seed_sample_doc(
            seeder,
            "public",
            "pub-2",
            title="Public Storage Overview",
            body="storage layout with one quorum reference beta",
            updated_epoch=1700000050.0,
        )
        _seed_sample_card(seeder, "public", "P1", title="Public quorum card", status="todo")
        _seed_sample_card(seeder, "public", "P2", title="Public done card", status="done")

        # mount:client_a docs
        _seed_sample_doc(
            seeder,
            "mount:client_a",
            "ca-1",
            title="Client A Quorum SLA",
            body="client_a quorum latency targets and consensus failover",
            updated_epoch=1700000200.0,
        )
        _seed_sample_doc(
            seeder,
            "mount:client_a",
            "ca-2",
            title="Client A Runbook",
            body="runbook mentioning quorum rotation once",
            updated_epoch=1700000150.0,
        )
        _seed_sample_card(seeder, "mount:client_a", "A1", title="Client A task", status="in_progress")

        # Initial hidden docs in local_private & mount:client_b
        _seed_sample_doc(
            seeder,
            "local_private",
            "priv-0",
            title="Private Baseline",
            body="private quorum baseline",
        )
        _seed_sample_doc(
            seeder,
            "mount:client_b",
            "cb-0",
            title="Client B Baseline",
            body="client_b quorum baseline",
        )
        _seed_sample_card(seeder, "local_private", "H0", title="Hidden card", status="blocked")
        for sc in ("public", "mount:client_a", "local_private", "mount:client_b"):
            seeder.flush(sc)
    finally:
        seeder.close_all()

    public_viewer = cns_storage.ViewerContext(
        viewer_id="anon-pub",
        visible=frozenset({"public"}),
    )
    client_a_viewer = cns_storage.ViewerContext(
        viewer_id="alice",
        visible=frozenset({"mount:client_a"}),
    )

    hidden_paths = {
        str(seeder.shard_path("local_private").resolve()),
        str(seeder.shard_path("mount:client_b").resolve()),
    }
    real_connect = sqlite3.connect

    def _guarded_connect(database, *args, **kwargs):
        db_str = str(database)
        if db_str != ":memory:":
            if str(Path(db_str).resolve()) in hidden_paths:
                raise AssertionError(f"Forbidden open of hidden shard: {db_str}")
        return real_connect(database, *args, **kwargs)

    # Baseline queries
    monkeypatch.setattr(sqlite3, "connect", _guarded_connect)
    reader_before = shards.SqliteRecallShardProvider(repo)
    try:
        pub_q_before = shards.query_visible_shards(reader_before, public_viewer, "quorum consensus")
        pub_ep_before = shards.aggregate_epic_index(reader_before, public_viewer)
        assert reader_before.opened_scopes_history() == ["public"]

        reader_before.reset_opened_history()
        ca_q_before = shards.query_visible_shards(reader_before, client_a_viewer, "quorum consensus")
        ca_ep_before = shards.aggregate_epic_index(reader_before, client_a_viewer)
        assert reader_before.opened_scopes_history() == ["mount:client_a"]
    finally:
        reader_before.close_all()
        monkeypatch.setattr(sqlite3, "connect", real_connect)

    # Mutate hidden scopes aggressively: add 20 overlapping docs, edit, delete
    mutator = shards.SqliteRecallShardProvider(repo)
    try:
        for i in range(20):
            hf_body = ("quorum consensus " * (i + 3)) + f"secret_payload_{i}"
            target_scope = "local_private" if i % 2 == 0 else "mount:client_b"
            _seed_sample_doc(
                mutator,
                target_scope,
                f"hidden-{i}",
                title=f"Secret Quorum Consensus {i}",
                body=hf_body,
                updated_epoch=1700001000.0 + i,
            )
            _seed_sample_card(
                mutator,
                target_scope,
                f"HC-{i}",
                title=f"Hidden quorum card {i}",
                status="todo" if i % 3 == 0 else "in_progress",
            )
        # Edit and delete a few hidden docs
        _seed_sample_doc(
            mutator,
            "local_private",
            "hidden-0",
            title="Edited Secret Quorum",
            body="quorum " * 50,
            updated_epoch=1700009999.0,
        )
        mutator.delete_doc("local_private", "priv-0")
        mutator.delete_doc("mount:client_b", "cb-0")
        mutator.flush("local_private")
        mutator.flush("mount:client_b")
    finally:
        mutator.close_all()

    # Re-run visible queries with guarded sqlite3.connect proving hidden shards are NEVER opened
    monkeypatch.setattr(sqlite3, "connect", _guarded_connect)
    reader_after = shards.SqliteRecallShardProvider(repo)
    try:
        pub_q_after = shards.query_visible_shards(reader_after, public_viewer, "quorum consensus")
        pub_ep_after = shards.aggregate_epic_index(reader_after, public_viewer)
        assert reader_after.opened_scopes_history() == ["public"]

        reader_after.reset_opened_history()
        ca_q_after = shards.query_visible_shards(reader_after, client_a_viewer, "quorum consensus")
        ca_ep_after = shards.aggregate_epic_index(reader_after, client_a_viewer)
        assert reader_after.opened_scopes_history() == ["mount:client_a"]
    finally:
        reader_after.close_all()
        monkeypatch.setattr(sqlite3, "connect", real_connect)

    # Bit-for-bit equality on scores, raw_bm25, ranks, doc_ids, and epic_index totals
    assert pub_q_after == pub_q_before
    assert pub_ep_after == pub_ep_before
    assert ca_q_after == ca_q_before
    assert ca_ep_after == ca_ep_before

    # Verify exact public epic_index totals exclude ALL hidden cards
    assert pub_ep_after["indexed_cards"] == 2
    assert pub_ep_after["epics"][0]["total"] == 2
    assert pub_ep_after["epics"][0]["todo"] == 1
    assert pub_ep_after["epics"][0]["done"] == 1
    assert pub_ep_after["epics"][0]["open"] == 1

    # Verify exact client_a epic_index totals exclude public & hidden cards
    assert ca_ep_after["indexed_cards"] == 1
    assert ca_ep_after["epics"][0]["in_progress"] == 1
    assert ca_ep_after["epics"][0]["total"] == 1

    # Verify scope-invariant RRF scores match exact formula 1/(60 + rank)
    for rank_idx, item in enumerate(pub_q_after["results"], start=1):
        assert item["shard_rank"] == rank_idx
        assert item["score"] == 1.0 / float(shards.DEFAULT_RRF_K + rank_idx)


def test_locked_scope_and_static_export_never_opened(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    seeder = shards.SqliteRecallShardProvider(repo)
    try:
        _seed_sample_doc(seeder, "public", "pub-1", title="Public Alpha", body="alpha signal")
        _seed_sample_doc(seeder, "local_private", "priv-1", title="Private Alpha", body="alpha signal")
        _seed_sample_doc(seeder, "mount:client_a", "ca-1", title="Client A Alpha", body="alpha signal")
        for sc in ("public", "local_private", "mount:client_a"):
            seeder.flush(sc)
    finally:
        seeder.close_all()

    provider = shards.SqliteRecallShardProvider(repo)
    try:
        provider.lock_scope("mount:client_a")

        # Static export clamps strictly to public
        static_viewer = cns_storage.ViewerContext(
            viewer_id="exporter",
            visible=frozenset({"public", "local_private", "mount:client_a"}),
            is_static_export=True,
        )
        res_static = shards.query_visible_shards(provider, static_viewer, "alpha")
        assert [r["doc_id"] for r in res_static["results"]] == ["pub-1"]
        assert provider.opened_scopes_history() == ["public"]

        # Non-static viewer with locked scope skips locked scope without opening it
        provider.close_all()
        provider.reset_opened_history()
        user_viewer = cns_storage.ViewerContext(
            viewer_id="bob",
            visible=frozenset({"public", "mount:client_a"}),
        )
        res_user = shards.query_visible_shards(provider, user_viewer, "alpha")
        assert [r["doc_id"] for r in res_user["results"]] == ["pub-1"]
        assert provider.opened_scopes_history() == ["public"]
        assert res_user["meta"]["visible_scopes"] == ["public"]

        with pytest.raises(cns_storage.ScopeViolationError):
            provider.open_shard("mount:client_a")
    finally:
        provider.close_all()


# ---------------------------------------------------------------------------
# 3. Codec Round-Trip (gzip_bundle lazy FTS5 + binary when supported) & Zero Disk Writes
# ---------------------------------------------------------------------------


def test_gzip_bundle_fallback_lazy_fts_and_zero_disk_writes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    opaque = shards.InMemoryOpaqueShardStore()
    writer = shards.SqliteRecallShardProvider(
        repo,
        opaque_store=opaque,
        allow_plaintext_disk_index=False,
        force_codec="gzip_bundle",
    )
    try:
        assert writer.default_mode == "opaque"
        _seed_sample_epic(writer, "public")
        _seed_sample_doc(
            writer,
            "public",
            "doc-1",
            title="Ephemeral Shard Design",
            body="portable gzip bundle canonical json lazy indexing",
        )
        _seed_sample_card(
            writer,
            "public",
            "C1",
            title="Implement portable bundle",
            body="lazy card_fts rebuild verification token_xylophone",
            status="todo",
        )
        # Seed binary vector + Hebbian tables to ensure full table round-trip
        conn = writer.open_shard("public")
        vec_bytes = b"\x00\x01\x02\x03\xfe\xff"
        conn.execute(
            "INSERT INTO doc_vectors(doc_id, model, sha256, vec) VALUES (?, ?, ?, ?)",
            ("doc-1", "test-model", "deadbeef", vec_bytes),
        )
        conn.execute(
            "INSERT INTO edge_reinforcement(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("doc-1", "doc-2", "depends_on", 3.0, 0.4, 1700000000.0),
        )
        conn.execute(
            "INSERT INTO consumed_exposures(target_doc_id, src_id, dst_id, rel, source_scope, consumed_epoch) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("doc-1", "doc-0", "doc-1", "depends_on", "public", 1700000001.0),
        )
        writer.upsert_edge("public", "doc-1", "doc-0", "depends_on", 1.2, target_scope="public")
        writer.flush("public")
    finally:
        writer.close_all()

    # Zero plaintext .sqlite files anywhere on disk
    assert list(repo.rglob("*.sqlite")) == []
    raw_blob = opaque.load_shard_bytes("public")
    assert raw_blob is not None and raw_blob.startswith(shards.GZIP_BUNDLE_MAGIC)

    # Restore via fresh provider and verify lazy FTS5 behavior
    reader = shards.SqliteRecallShardProvider(
        repo,
        opaque_store=opaque,
        allow_plaintext_disk_index=False,
        force_codec="gzip_bundle",
    )
    try:
        conn2 = reader.open_shard("public")
        assert shards.is_fts_docs_dirty(conn2) is True
        assert shards.is_card_fts_dirty(conn2) is True
        assert conn2.execute("SELECT COUNT(*) FROM fts_docs").fetchone()[0] == 0
        assert conn2.execute("SELECT COUNT(*) FROM card_fts").fetchone()[0] == 0

        # Binary vector and Hebbian tables round-tripped faithfully
        vrow = conn2.execute("SELECT vec FROM doc_vectors WHERE doc_id = 'doc-1'").fetchone()
        assert bytes(vrow[0]) == vec_bytes
        assert conn2.execute("SELECT hits FROM edge_reinforcement").fetchone()[0] == 3.0
        assert conn2.execute("SELECT COUNT(*) FROM consumed_exposures").fetchone()[0] == 1
        assert conn2.execute("SELECT COUNT(*) FROM shard_edges").fetchone()[0] == 1

        viewer = cns_storage.ViewerContext(viewer_id="local", visible=frozenset({"public"}))

        # Structured `find` (empty query) MUST NOT rebuild card_fts and MUST stay fast
        t0 = time.perf_counter()
        find_res = shards.search_cards_visible_shards(reader, viewer, query="", statuses=["todo"])
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 100.0
        assert len(find_res["matches"]) == 1
        assert find_res["matches"][0]["card_id"] == "C1"
        assert shards.is_card_fts_dirty(conn2) is True
        assert conn2.execute("SELECT COUNT(*) FROM card_fts").fetchone()[0] == 0

        # Non-empty full-text card query MUST lazily populate card_fts
        fts_card_res = shards.search_cards_visible_shards(reader, viewer, query="token_xylophone")
        assert len(fts_card_res["matches"]) == 1
        assert shards.is_card_fts_dirty(conn2) is False
        assert shards.is_fts_docs_dirty(conn2) is True  # docs FTS still untouched!

        # Non-empty doc recall query MUST lazily populate fts_docs
        doc_res = shards.query_visible_shards(reader, viewer, "portable lazy")
        assert [r["doc_id"] for r in doc_res["results"]] == ["doc-1"]
        assert shards.is_fts_docs_dirty(conn2) is False

        # Cross-scope blob swap must fail closed
        with pytest.raises(cns_storage.ScopeViolationError):
            shards.deserialize_shard_gzip_bundle(raw_blob, scope_id="local_private")
    finally:
        reader.close_all()

    assert list(repo.rglob("*.sqlite")) == []


def test_binary_codec_path_matches_interpreter_capability() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    shards.init_shard_schema(conn, "public")
    try:
        if shards.supports_sqlite_binary_codec(conn):
            assert shards.select_shard_codec(conn, force_codec="auto") == shards.CODEC_BINARY
            conn.execute(
                "INSERT INTO docs(doc_id, title, body, scope_id) VALUES (?, ?, ?, ?)",
                ("b-1", "Binary Fast Path", "hello binary sqlite", "public"),
            )
            conn.execute(
                "INSERT INTO fts_docs(doc_id, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
                ("b-1", "Binary Fast Path", "hello binary sqlite", ""),
            )
            blob = shards.serialize_shard_binary(conn)
            assert blob.startswith(shards.BINARY_MAGIC)
            restored = shards.deserialize_shard_binary(blob, scope_id="public")
            try:
                hit = restored.execute(
                    "SELECT doc_id FROM fts_docs WHERE fts_docs MATCH ?", ("binary",)
                ).fetchone()
                assert hit is not None and hit[0] == "b-1"
            finally:
                restored.close()
            with pytest.raises(cns_storage.ScopeViolationError):
                shards.deserialize_shard_binary(blob, scope_id="local_private")
        else:
            assert shards.select_shard_codec(conn, force_codec="auto") == shards.CODEC_GZIP_BUNDLE
            with pytest.raises(shards.ShardCodecError):
                shards.serialize_shard_binary(conn)
            with pytest.raises(shards.ShardCodecError):
                shards.select_shard_codec(conn, force_codec="binary")
    finally:
        conn.close()


def test_store_backed_opaque_shard_store_with_sqlite_local(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    backing = cns_storage_sqlite.SqliteLocalStore(
        mount_id="enc_mount",
        repo_root=repo,
        allow_plaintext_disk_index=False,
        in_memory=True,
    )
    opaque = shards.StoreBackedOpaqueShardStore(backing, mount="enc_mount")
    provider = shards.SqliteRecallShardProvider(
        repo,
        opaque_store=opaque,
        allow_plaintext_disk_index=False,
    )
    try:
        _seed_sample_doc(provider, "public", "sb-1", title="Store Backed", body="zero disk sqlite shard")
        provider.flush("public")
        assert opaque.list_stored_scopes() == ["public"]
    finally:
        provider.close_all()

    # Zero plaintext shard files created on disk
    assert not (repo / shards.SHARDS_REL_DIR).exists()
    assert list(repo.rglob("*.sqlite")) == []

    # Re-open from StoreBackedOpaqueShardStore
    reader = shards.SqliteRecallShardProvider(
        repo,
        opaque_store=opaque,
        allow_plaintext_disk_index=False,
    )
    try:
        viewer = cns_storage.ViewerContext(viewer_id="local", visible=frozenset({"public"}))
        res = shards.query_visible_shards(reader, viewer, "zero disk")
        assert [r["doc_id"] for r in res["results"]] == ["sb-1"]
        reader.purge("public")
        assert opaque.load_shard_bytes("public") is None
        assert opaque.list_stored_scopes() == []
    finally:
        reader.close_all()


# ---------------------------------------------------------------------------
# 4. Symlink Rejection, Permissions, Scope Purity, PRIV-06 Edges & Purge
# ---------------------------------------------------------------------------


def test_symlink_rejection_and_permissions_and_purge(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    # Pre-open intermediate symlink on .cns-local/recall_shards rejected
    (repo / ".cns-local").mkdir(mode=0o700)
    os.symlink(str(outside), str(repo / ".cns-local" / "recall_shards"))
    bad_provider = shards.SqliteRecallShardProvider(repo)
    with pytest.raises(shards.ShardSecurityError):
        bad_provider.open_shard("public")
    (repo / ".cns-local" / "recall_shards").unlink()

    # Direct symlink on shard DB file rejected
    real_dir = repo / ".cns-local" / "recall_shards"
    real_dir.mkdir(mode=0o700)
    target_file = outside / "evil.sqlite"
    target_file.write_bytes(b"")
    os.symlink(str(target_file), str(bad_provider.shard_path("public")))
    with pytest.raises(shards.ShardSecurityError):
        bad_provider.open_shard("public")
    bad_provider.shard_path("public").unlink()

    # Hardened creation enforces 0o700 dir & 0o600 file
    good_provider = shards.SqliteRecallShardProvider(repo)
    try:
        _seed_sample_doc(good_provider, "public", "d1", title="Perm Test", body="permissions check")
        good_provider.flush("public")
        dir_mode = stat.S_IMODE(real_dir.stat().st_mode)
        db_mode = stat.S_IMODE(good_provider.shard_path("public").stat().st_mode)
        assert dir_mode == 0o700
        assert db_mode == 0o600

        # Single-scope purity enforcement
        with pytest.raises(cns_storage.ScopeViolationError):
            good_provider.upsert_doc(
                "public",
                {"doc_id": "bad", "title": "Leak", "body": "no", "scope_id": "local_private"},
            )

        # PRIV-06 downward edge enforcement
        good_provider.upsert_edge("local_private", "priv-1", "pub-1", "references", target_scope="public")
        with pytest.raises(cns_storage.ScopeViolationError):
            good_provider.upsert_edge("public", "pub-1", "priv-1", "references", target_scope="local_private")
        with pytest.raises(cns_storage.ScopeViolationError):
            good_provider.upsert_edge(
                "mount:client_a", "a1", "b1", "references", target_scope="mount:client_b"
            )

        # Complete purge removes disk shard and sidecars
        assert good_provider.has_disk_shard("public") is True
        good_provider.purge("public")
        assert good_provider.has_disk_shard("public") is False
        for suffix in ("", "-wal", "-shm", "-journal"):
            assert not Path(f"{good_provider.shard_path('public')}{suffix}").exists()
    finally:
        good_provider.close_all()


# ---------------------------------------------------------------------------
# 5. cns_recall.py Sharded Entry Points
# ---------------------------------------------------------------------------


def test_cns_recall_shard_provider_integration(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    provider = cns_recall.open_recall_shard_provider(
        repo,
        opaque_store=shards.InMemoryOpaqueShardStore(),
        allow_plaintext_disk_index=False,
    )
    try:
        _seed_sample_epic(provider, "public", epic_id="EPIC_099_SHD", epic_dir="specs/EPIC_099_SHD")
        _seed_sample_epic(provider, "local_private", epic_id="EPIC_099_SHD", epic_dir="specs/EPIC_099_SHD")
        _seed_sample_doc(
            provider, "public", "pub-doc", title="Public Integration", body="integration beacon alpha", epic_id="EPIC_099_SHD"
        )
        _seed_sample_doc(
            provider, "local_private", "priv-doc", title="Private Integration", body="integration beacon secret", epic_id="EPIC_099_SHD"
        )
        _seed_sample_card(provider, "public", "P1", title="Public card", epic_id="EPIC_099_SHD", epic_dir="specs/EPIC_099_SHD")
        _seed_sample_card(provider, "local_private", "H1", title="Private card", epic_id="EPIC_099_SHD", epic_dir="specs/EPIC_099_SHD")

        q_pub = cns_recall.query_recall(repo, "integration beacon", exclude_private=True, shard_provider=provider)
        assert [a["doc_id"] for a in q_pub["anchors"]] == ["pub-doc"]
        assert q_pub["meta"]["fusion"] == "scope_invariant_rrf"

        ep_pub = cns_recall.list_epics_index(repo, exclude_private=True, shard_provider=provider)
        assert ep_pub["indexed_cards"] == 1
        assert ep_pub["epics"][0]["total"] == 1

        ep_all = cns_recall.list_epics_index(repo, exclude_private=False, shard_provider=provider)
        assert ep_all["indexed_cards"] == 2
        assert ep_all["epics"][0]["total"] == 2
    finally:
        provider.close_all()


def test_store_backed_opaque_shard_store_non_local_private_viewers(tmp_path: Path) -> None:
    """P1-5: Viewers lacking local_private save/load/list/purge their own opaque shards with zero ArtifactLockedError."""
    repo = tmp_path / "repo"
    repo.mkdir()
    backing = cns_storage_sqlite.SqliteLocalStore(
        mount_id="enc_mount",
        repo_root=repo,
        allow_plaintext_disk_index=False,
        in_memory=True,
    )
    v_pub = cns_storage.ViewerContext.public_only()
    v_a = cns_storage.ViewerContext.create(visible={"mount:client_a"})

    pub_opaque = shards.StoreBackedOpaqueShardStore(backing, mount="enc_mount", viewer=v_pub)
    a_opaque = shards.StoreBackedOpaqueShardStore(backing, mount="enc_mount", viewer=v_a)

    pub_opaque.save_shard_bytes("public", b"pub-opaque-payload")
    a_opaque.save_shard_bytes("mount:client_a", b"client-a-opaque-payload")

    # Neither viewer requires local_private and neither sees the other's scope
    assert pub_opaque.load_shard_bytes("public") == b"pub-opaque-payload"
    assert a_opaque.load_shard_bytes("mount:client_a") == b"client-a-opaque-payload"
    assert pub_opaque.list_stored_scopes() == ["public"]
    assert a_opaque.list_stored_scopes() == ["mount:client_a"]

    # No shared manifest.json blob exists under local_private
    all_keys = {
        e.ref.logical_key
        for e in backing.list_refs(
            shards.DEFAULT_OPAQUE_PREFIX,
            viewer=cns_storage.ViewerContext.create(visible={"public", "local_private", "mount:client_a"}),
            recursive=True,
        )
    }
    assert not any(k.endswith("manifest.json") for k in all_keys)

    # Purge works cleanly without local_private clearance
    pub_opaque.purge_shard("public")
    assert pub_opaque.load_shard_bytes("public") is None
    assert pub_opaque.list_stored_scopes() == []
    # mount:client_a remains intact
    assert a_opaque.load_shard_bytes("mount:client_a") == b"client-a-opaque-payload"
    assert a_opaque.list_stored_scopes() == ["mount:client_a"]
