"""Comprehensive regression tests for SwarmCNS v2.8.1 S1-01 Hebbian backend contract."""

from __future__ import annotations

import http.client
import inspect
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_recall  # noqa: E402
import cns_recall_shards  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _write_card(
    ep_dir: Path,
    card_id: str,
    title: str,
    *,
    status: str = "todo",
    stage: str = "S1",
    updated: str = "2026-12-20",
    owns_paths: list[str] | None = None,
    depends_on: list[str] | None = None,
    visibility: str = "",
) -> Path:
    meta: dict[str, Any] = {
        "id": card_id,
        "title": title,
        "stage": stage,
        "status": status,
        "owns_paths": owns_paths or [],
        "depends_on": depends_on or [],
        "updated": updated,
    }
    if visibility:
        meta["visibility"] = visibility
    cns_sub = ep_dir / "_cns" if (ep_dir / "_cns").is_dir() else ep_dir / "_eos"
    card_path = cns_sub / "work" / f"{card_id}.md"
    card_path.parent.mkdir(parents=True, exist_ok=True)
    card_path.write_text(
        f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n\n# {card_id}: {title}\n\nDetails.\n",
        encoding="utf-8",
    )
    return card_path


def _init_repo(tmp_path: Path, name: str = "v281_repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Tester")
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "cns_repo_config.yaml").write_text(
        f"repo_id: {name}\n"
        "approval_authority: Owner\n"
        "worktree:\n  enabled: false\n"
        "validate:\n  worktree_check: false\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    return repo


def _http_get(
    host: str,
    port: int,
    path: str,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, body
    finally:
        conn.close()


def _create_pre_v281_db_without_source_cols(db_path: Path) -> None:
    """Create a minimal pre-v2.8.1 recall DB lacking `source` and `organic_hits`."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE docs (
                doc_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                epic_id TEXT NOT NULL,
                card_id TEXT NOT NULL,
                status TEXT NOT NULL,
                visibility TEXT NOT NULL,
                is_private INTEGER NOT NULL,
                standing INTEGER NOT NULL,
                updated_epoch REAL NOT NULL,
                rel_path TEXT NOT NULL,
                mtime_ns INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                tokens_meta TEXT NOT NULL,
                review_status TEXT NOT NULL DEFAULT 'unreviewed',
                reviewed_by TEXT NOT NULL DEFAULT '',
                reviewed_at TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '',
                provenance_tier TEXT NOT NULL DEFAULT 'unverified_claim',
                has_receipt INTEGER NOT NULL DEFAULT 0,
                receipt_sha_valid INTEGER NOT NULL DEFAULT 0,
                scope_id TEXT NOT NULL DEFAULT 'public'
            );
            CREATE TABLE doc_meta (
                doc_id TEXT PRIMARY KEY,
                meta_json TEXT NOT NULL
            );
            CREATE TABLE edges (
                src_id TEXT NOT NULL,
                dst_id TEXT NOT NULL,
                rel TEXT NOT NULL,
                weight REAL NOT NULL,
                PRIMARY KEY (src_id, dst_id, rel)
            );
            CREATE TABLE recall_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE edge_reinforcement_public (
                src_id TEXT NOT NULL,
                dst_id TEXT NOT NULL,
                rel TEXT NOT NULL,
                hits REAL NOT NULL,
                weight_boost REAL NOT NULL,
                last_traversed_epoch REAL NOT NULL,
                PRIMARY KEY (src_id, dst_id, rel)
            );
            CREATE TABLE edge_reinforcement_private (
                src_id TEXT NOT NULL,
                dst_id TEXT NOT NULL,
                rel TEXT NOT NULL,
                hits REAL NOT NULL,
                weight_boost REAL NOT NULL,
                last_traversed_epoch REAL NOT NULL,
                PRIMARY KEY (src_id, dst_id, rel)
            );
            """
        )
        now_ep = time.time()
        conn.execute(
            "INSERT INTO recall_meta(key, value) VALUES ('schema_version', ?)",
            (str(cns_recall.SCHEMA_VERSION),),
        )
        conn.execute(
            "INSERT INTO docs VALUES "
            "('card:E1/S1-01','card','E1','S1-01','done','public',0,0,?,'specs/E1/_cns/work/S1-01.md',1,'h1','One','BODY_SENTINEL','','unreviewed','','','','unverified_claim',0,0,'public')",
            (now_ep,),
        )
        conn.execute(
            "INSERT INTO docs VALUES "
            "('card:E1/S1-02','card','E1','S1-02','done','public',0,0,?,'specs/E1/_cns/work/S1-02.md',1,'h2','Two','BODY_SENTINEL','','unreviewed','','','','unverified_claim',0,0,'public')",
            (now_ep,),
        )
        conn.execute(
            "INSERT INTO edges VALUES ('card:E1/S1-02', 'card:E1/S1-01', 'depends_on', 0.85)"
        )
        conn.execute(
            "INSERT INTO edge_reinforcement_public VALUES ('card:E1/S1-02', 'card:E1/S1-01', 'depends_on', 2.0, 1.28, ?)",
            (now_ep,),
        )
        conn.commit()
    finally:
        conn.close()


def test_source_organic_hits_backfill_vs_live_and_upgrade_rules(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "source_split_repo")
    ep_a = repo / "specs" / "EPIC_001_ALP"
    epic_mod.init_epic(ep_a, "EPIC_001_ALP", "Alpha", light=True)
    _write_card(ep_a, "S1-01", "Base Done", status="done", updated="2026-10-01")
    _write_card(ep_a, "S1-02", "Backfill Edge Card", status="done", updated="2026-10-15", depends_on=["S1-01"])
    _write_card(ep_a, "S1-03", "Live Reinforced Card", status="done", updated="2026-10-20", depends_on=["S1-01"])
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")

    now_ep = time.time()
    cns_recall.build_or_refresh_recall_index(repo, force=True, backfill_hebbian=True)

    # Verify schema columns exist and backfill wrote source='backfill', organic_hits=0.0
    db_path = cns_recall.recall_index_path(repo)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cols_pub = {str(r[1]) for r in conn.execute("PRAGMA table_info(edge_reinforcement_public)").fetchall()}
        cols_priv = {str(r[1]) for r in conn.execute("PRAGMA table_info(edge_reinforcement_private)").fetchall()}
        assert {"source", "organic_hits"} <= cols_pub
        assert {"source", "organic_hits"} <= cols_priv
        rows = conn.execute("SELECT * FROM edge_reinforcement_public").fetchall()
        assert len(rows) == 2
        for r in rows:
            assert r["source"] == "backfill"
            assert float(r["organic_hits"]) == 0.0
    finally:
        conn.close()

    g0 = cns_recall.export_recall_graph(repo, exclude_private=True, now_epoch=now_ep)
    assert g0["stats"]["reinforced_edges"] == 2
    assert g0["stats"]["live_reinforced_edges"] == 0
    assert g0["stats"]["backfill_reinforced_edges"] == 2
    for e in g0["edges"]:
        if e["reinforced"]:
            assert e["source"] == "backfill"
            assert e["organic_hits"] == 0.0
            assert e["is_live_recall"] is False

    # Promote S1-03 -> S1-01 via live _upsert_hebbian_edges
    live_edge = ("card:EPIC_001_ALP/S1-03", "card:EPIC_001_ALP/S1-01", "depends_on")
    with cns_recall.recall_index_lock(repo):
        conn = cns_recall._open_recall_db(repo, create=False)
        assert conn is not None
        try:
            wrote = cns_recall._upsert_hebbian_edges(
                conn,
                {live_edge: False},
                signal_kind="anchor_coactivation",
                is_internal_anchor_only=False,
                within_recall_window=True,
                is_static_export=False,
                reinforce_enabled=True,
                exclude_private=False,
                db_writable=True,
                now_epoch=now_ep,
            )
            assert wrote == 1
            # Ensure a subsequent call with signal_kind='verified_citation' increments decayed organic_hits
            wrote2 = cns_recall._upsert_hebbian_edges(
                conn,
                {live_edge: False},
                signal_kind="verified_citation",
                is_internal_anchor_only=False,
                within_recall_window=True,
                is_static_export=False,
                reinforce_enabled=True,
                exclude_private=False,
                db_writable=True,
                now_epoch=now_ep + 90 * 86400,
            )
            assert wrote2 == 1
            conn.commit()
        finally:
            conn.close()

    # Re-running backfill must never overwrite or downgrade the live edge
    bf_res = cns_recall.backfill_verified_card_citations(repo, refresh=False)
    assert bf_res["total_edges_seeded"] == 0

    g1 = cns_recall.export_recall_graph(repo, exclude_private=True, now_epoch=now_ep + 90 * 86400)
    assert g1["stats"]["reinforced_edges"] == 2
    assert g1["stats"]["live_reinforced_edges"] == 1
    assert g1["stats"]["backfill_reinforced_edges"] == 1
    e_live = next(e for e in g1["edges"] if e["from"] == live_edge[0] and e["to"] == live_edge[1])
    e_backfill = next(e for e in g1["edges"] if e["from"] == "card:EPIC_001_ALP/S1-02")
    assert e_live["source"] == "verified_citation"
    assert e_live["organic_hits"] == pytest.approx(1.5, abs=0.02)
    assert e_live["is_live_recall"] is True
    assert e_backfill["source"] == "backfill"
    assert e_backfill["organic_hits"] == 0.0
    assert e_backfill["is_live_recall"] is False


def test_readonly_pre_v281_single_and_sharded_dbs_never_raise(tmp_path: Path) -> None:
    # 1. Single-DB read-only 0o444 pre-v2.8.1 database
    repo = _init_repo(tmp_path, "ro_prev281_repo")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    db_path = cns_recall.recall_index_path(repo)
    _create_pre_v281_db_without_source_cols(db_path)
    os.chmod(db_path, 0o444)
    try:
        g = cns_recall.export_recall_graph(repo, exclude_private=True)
        assert g["ok"] is True
        assert g["index_available"] is True
        assert len(g["edges"]) == 1
        e0 = g["edges"][0]
        assert e0["source"] == "organic"
        assert e0["organic_hits"] == 0.0
        assert e0["is_live_recall"] is False
        assert g["stats"]["reinforced_edges"] == 1
        assert g["stats"]["live_reinforced_edges"] == 0
        assert g["stats"]["backfill_reinforced_edges"] == 1
    finally:
        os.chmod(db_path, 0o600)

    # Confirm writable DB migration adds columns without losing historical row
    with cns_recall.recall_index_lock(repo):
        conn = cns_recall._open_recall_db(repo, create=False)
        assert conn is not None
        try:
            assert cns_recall._ensure_hebbian_source_columns(conn) is True
            assert cns_recall._ensure_hebbian_source_columns(conn) is False
            conn.commit()
            row = conn.execute("SELECT hits, source, organic_hits FROM edge_reinforcement_public").fetchone()
            assert float(row["hits"]) == 2.0
            assert row["source"] == "organic"
            assert float(row["organic_hits"]) == 0.0
        finally:
            conn.close()

    # 2. Sharded read-only pre-v2.8.1 shard lacking source/organic_hits
    store = cns_recall_shards.InMemoryOpaqueShardStore()
    provider = cns_recall_shards.SqliteRecallShardProvider(
        opaque_store=store,
        allow_plaintext_disk_index=False,
        default_mode="opaque",
        unlocked_scopes=("public",),
    )
    # Build a legacy shard connection manually without source/organic_hits
    legacy_conn = sqlite3.connect(":memory:")
    legacy_conn.row_factory = sqlite3.Row
    legacy_conn.executescript(
        """
        CREATE TABLE docs (
            doc_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL DEFAULT 'doc',
            epic_id TEXT NOT NULL DEFAULT '',
            card_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT '',
            visibility TEXT NOT NULL DEFAULT 'public',
            is_private INTEGER NOT NULL DEFAULT 0,
            updated_epoch REAL NOT NULL DEFAULT 0.0,
            rel_path TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            review_status TEXT NOT NULL DEFAULT 'unreviewed',
            provenance_tier TEXT NOT NULL DEFAULT 'unverified_claim',
            scope_id TEXT NOT NULL
        );
        CREATE TABLE doc_meta (doc_id TEXT PRIMARY KEY, meta_json TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE shard_edges (
            src_id TEXT NOT NULL, dst_id TEXT NOT NULL, rel TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0, target_scope TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (src_id, dst_id, rel)
        );
        CREATE TABLE edge_reinforcement (
            src_id TEXT NOT NULL, dst_id TEXT NOT NULL, rel TEXT NOT NULL,
            hits REAL NOT NULL DEFAULT 0.0, weight_boost REAL NOT NULL DEFAULT 0.0,
            last_traversed_epoch REAL NOT NULL DEFAULT 0.0,
            PRIMARY KEY (src_id, dst_id, rel)
        );
        CREATE TABLE shard_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO shard_meta VALUES ('scope_id', 'public');
        INSERT INTO shard_meta VALUES ('schema_version', '1');
        """
    )
    now_ep = time.time()
    legacy_conn.execute(
        "INSERT INTO docs VALUES ('card:E1/A','card','E1','A','done','public',0,?,'specs/E1/A.md','Card A','unreviewed','unverified_claim','public')",
        (now_ep,),
    )
    legacy_conn.execute(
        "INSERT INTO docs VALUES ('card:E2/B','card','E2','B','done','public',0,?,'specs/E2/B.md','Card B','unreviewed','unverified_claim','public')",
        (now_ep,),
    )
    legacy_conn.execute(
        "INSERT INTO doc_meta VALUES ('card:E1/A', '{\"owns_paths\":[\"src/hot.py\"]}')"
    )
    legacy_conn.execute(
        "INSERT INTO doc_meta VALUES ('card:E2/B', '{\"owns_paths\":[\"src/hot.py\"]}')"
    )
    legacy_conn.execute(
        "INSERT INTO shard_edges VALUES ('card:E1/A','card:E2/B','depends_on',0.85,'public')"
    )
    legacy_conn.execute(
        "INSERT INTO edge_reinforcement VALUES ('card:E1/A','card:E2/B','depends_on',3.0,1.3, ?)",
        (now_ep,),
    )
    legacy_conn.commit()
    legacy_conn.execute("PRAGMA query_only=ON;")
    provider._conns["public"] = legacy_conn  # type: ignore[attr-defined]
    provider._modes["public"] = "opaque"  # type: ignore[attr-defined]
    viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({"public"}))
    sg = cns_recall.export_recall_graph(repo, viewer=viewer, shard_provider=provider, now_epoch=now_ep)
    assert sg["ok"] is True
    assert len(sg["edges"]) == 1
    assert sg["edges"][0]["source"] == "organic"
    assert sg["edges"][0]["organic_hits"] == 0.0
    assert sg["edges"][0]["is_live_recall"] is False
    # Unconditional doc_meta load yields top_shared_paths even with empty sidecar_map!
    assert len(sg["stats"]["top_shared_paths"]) == 1
    assert sg["stats"]["top_shared_paths"][0]["path"] == "src/hot.py"
    assert sg["stats"]["top_shared_paths"][0]["epic_count"] == 2
    assert sg["stats"]["top_shared_paths"][0]["epics"] == ["E1", "E2"]

    # Also verify get_hebbian_reinforcement handles pre-v2.8.1 shard safely
    hrows = provider.get_hebbian_reinforcement("public")
    assert len(hrows) == 1
    assert hrows[0]["source"] == "organic"
    assert hrows[0]["organic_hits"] == 0.0


def test_top_shared_paths_cap_sort_and_privacy_filtering(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "hotspots_repo")
    ep1 = repo / "specs" / "EPIC_001_ONE"
    ep2 = repo / "specs" / "EPIC_002_TWO"
    ep3 = repo / "specs" / "EPIC_003_THR"
    epic_mod.init_epic(ep1, "EPIC_001_ONE", "One", light=True)
    epic_mod.init_epic(ep2, "EPIC_002_TWO", "Two", light=True)
    epic_mod.init_epic(ep3, "EPIC_003_THR", "Three", light=True)

    # 18 public shared paths (cap must be 15), plus single-epic path, plus private-prefix paths
    many_paths = [f"src/mod_{i:02d}.py" for i in range(18)]
    _write_card(
        ep1,
        "S1-01",
        "One A",
        owns_paths=[
            *many_paths,
            "src/only_one_epic.py",
            ".cns-local/secret.json",
            ".eos-local/legacy_secret.json",
            "internal/private/plan.md",
            "internal/roadmap.md",
            ".private-provenance/origin.md",
        ],
    )
    _write_card(
        ep2,
        "S1-01",
        "Two A",
        owns_paths=[
            *many_paths,
            ".cns-local/secret.json",
            ".eos-local/legacy_secret.json",
            "internal/private/plan.md",
            "internal/roadmap.md",
            ".private-provenance/origin.md",
        ],
    )
    _write_card(ep3, "S1-01", "Three A", owns_paths=["src/mod_05.py"])
    _write_card(ep1, "S1-02", "One B", owns_paths=["src/mod_02.py"])
    _write_card(ep3, "S1-99", "SECRET_CARD", owns_paths=["src/priv_only_shared.py"], visibility="local_private")
    _write_card(ep2, "S1-99", "SECRET_CARD_2", owns_paths=["src/priv_only_shared.py"], visibility="local_private")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init hotspots")

    cns_recall.build_or_refresh_recall_index(repo, force=True)

    pub_g = cns_recall.export_recall_graph(repo, exclude_private=True)
    pub_hot = pub_g["stats"]["top_shared_paths"]
    assert len(pub_hot) == 15
    # Top hotspot has 3 epics (src/mod_05.py); second has 2 epics & 3 cards (src/mod_02.py)
    assert pub_hot[0]["path"] == "src/mod_05.py"
    assert pub_hot[0]["epic_count"] == 3
    assert pub_hot[0]["card_count"] == 3
    assert pub_hot[1]["path"] == "src/mod_02.py"
    assert pub_hot[1]["epic_count"] == 2
    assert pub_hot[1]["card_count"] == 3
    hot_paths = {h["path"] for h in pub_hot}
    assert "src/only_one_epic.py" not in hot_paths
    assert ".cns-local/secret.json" not in hot_paths
    assert ".eos-local/legacy_secret.json" not in hot_paths
    assert "internal/private/plan.md" not in hot_paths
    assert "internal/roadmap.md" not in hot_paths
    assert ".private-provenance/origin.md" not in hot_paths
    assert "src/priv_only_shared.py" not in hot_paths
    for h in pub_hot:
        assert set(h.keys()) == {"path", "epic_count", "card_count", "epics", "sample_node_ids"}


def test_sharded_backfill_records_backfill_source_and_preserves_live_edges(tmp_path: Path) -> None:
    store = cns_recall_shards.InMemoryOpaqueShardStore()
    lattice = cns_storage.ScopeLattice(extra_edges=(("public", "tenant:alpha"),))
    provider = cns_recall_shards.SqliteRecallShardProvider(
        opaque_store=store,
        allow_plaintext_disk_index=False,
        default_mode="opaque",
        lattice=lattice,
        unlocked_scopes=("public", "tenant:alpha"),
    )
    pub_conn = provider.open_shard("public")
    pub_conn.execute(
        "INSERT INTO docs(doc_id, kind, epic_id, card_id, status, visibility, is_private, scope_id, updated_epoch, title, body) "
        "VALUES ('card:E1/P1', 'card', 'E1', 'P1', 'done', 'public', 0, 'public', 1700000000.0, 'Pub', 'pub')"
    )
    pub_conn.commit()
    provider.flush("public")

    alpha_conn = provider.open_shard("tenant:alpha")
    alpha_conn.execute(
        "INSERT INTO docs(doc_id, kind, epic_id, card_id, status, visibility, is_private, scope_id, updated_epoch, title, body) "
        "VALUES ('card:E2/A1', 'card', 'E2', 'A1', 'done', 'public', 1, 'tenant:alpha', 1700000000.0, 'Alpha', 'alpha')"
    )
    alpha_conn.execute(
        "INSERT INTO shard_edges(src_id, dst_id, rel, weight, target_scope) "
        "VALUES ('card:E2/A1', 'card:E1/P1', 'depends_on', 0.85, 'public')"
    )
    alpha_conn.commit()
    provider.flush("tenant:alpha")

    viewer = cns_storage.ViewerContext.create("t", visible=frozenset({"public", "tenant:alpha"}))
    bf = cns_recall.backfill_verified_card_citations(
        tmp_path,
        viewer=viewer,
        shard_provider=provider,
        lattice=lattice,
        now_epoch=1700001000.0,
    )
    assert bf["sharded_edges_seeded"] == 1
    rows = provider.get_hebbian_reinforcement("tenant:alpha")
    assert rows[0]["source"] == "backfill"
    assert rows[0]["organic_hits"] == 0.0

    # Live upsert promotes it; subsequent backfill never downgrades it
    provider.upsert_hebbian_reinforcement(
        "tenant:alpha",
        "card:E2/A1",
        "card:E1/P1",
        "depends_on",
        delta_hits=1.0,
        now_epoch=1700002000.0,
        source="anchor_coactivation",
    )
    provider.flush("tenant:alpha")
    bf2 = cns_recall.backfill_verified_card_citations(
        tmp_path,
        viewer=viewer,
        shard_provider=provider,
        lattice=lattice,
        now_epoch=1700003000.0,
    )
    assert bf2["sharded_edges_seeded"] == 0
    assert bf2["edges_skipped_existing"] == 1
    rows2 = provider.get_hebbian_reinforcement("tenant:alpha")
    assert rows2[0]["source"] == "anchor_coactivation"
    assert rows2[0]["organic_hits"] == 1.0


def test_graph_export_excludes_body_column_from_docs_select() -> None:
    src_export = inspect.getsource(cns_recall.export_recall_graph)
    src_shard = inspect.getsource(cns_recall._export_recall_graph_via_shard_provider)
    assert "SELECT * FROM docs" not in src_export
    assert "SELECT * FROM docs" not in src_shard
    assert "body" not in cns_recall._GRAPH_DOC_COLUMNS
    assert "tokens_meta" not in cns_recall._GRAPH_DOC_COLUMNS


def test_http_recall_graph_viewer_isolated_cache_and_invalidation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_repo(tmp_path, "cache_repo")
    ep = repo / "specs" / "EPIC_001_CAC"
    epic_mod.init_epic(ep, "EPIC_001_CAC", "Cache", light=True)
    _write_card(ep, "S1-01", "Public Card", status="done")
    _write_card(ep, "S1-99", "SECRET_CACHE_ITEM", status="done", visibility="local_private")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init cache repo")
    cns_recall.build_or_refresh_recall_index(repo, force=True)

    calls = 0
    orig_export = cns_recall.export_recall_graph

    def _counting_export(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return orig_export(*args, **kwargs)

    monkeypatch.setattr(cns_recall, "export_recall_graph", _counting_export)

    srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=False, epic_mod=epic_mod)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    host, port = srv.server_address[:2]
    try:
        # First local request computes once
        st1, hdrs1, body1 = _http_get(host, port, "/api/recall/graph")
        assert st1 == 200
        assert calls == 1
        etag_full = hdrs1["etag"]
        assert "SECRET_CACHE_ITEM" in body1.decode("utf-8")

        # Second local request with If-None-Match hits cache -> 304 without re-running export_recall_graph
        st2, _, body2 = _http_get(host, port, "/api/recall/graph", headers={"If-None-Match": etag_full})
        assert st2 == 304
        assert body2 == b""
        assert calls == 1

        # Public viewer gets distinct ETag and zero private content (never served from full cache)
        st3, hdrs3, body3 = _http_get(host, port, "/api/recall/graph?exclude_private=1")
        assert st3 == 200
        assert calls == 2
        etag_pub = hdrs3["etag"]
        assert etag_pub != etag_full
        assert "SECRET_CACHE_ITEM" not in body3.decode("utf-8")

        # Passing full ETag with exclude_private=1 must NOT return 304
        st4, _, _ = _http_get(
            host,
            port,
            "/api/recall/graph?exclude_private=1",
            headers={"If-None-Match": etag_full},
        )
        assert st4 == 200
        assert calls == 2  # still hits public cache!

        # ?refresh=1 bypasses cache
        st5, _, _ = _http_get(host, port, "/api/recall/graph?refresh=1")
        assert st5 == 200
        assert calls == 3

        # Bumping recall DB mtime invalidates cache automatically without growing _endpoint_cache keys
        repo_ctx = next(iter(srv.cns_repo_registry.values()))
        cache_keys_before = len(repo_ctx._endpoint_cache)
        db_path = cns_recall.recall_index_path(repo)
        st_db = db_path.stat()
        os.utime(db_path, ns=(st_db.st_atime_ns, st_db.st_mtime_ns + 5_000_000))
        st6, _, _ = _http_get(host, port, "/api/recall/graph", headers={"If-None-Match": etag_full})
        assert st6 == 304 or st6 == 200
        assert calls == 4
        assert len(repo_ctx._endpoint_cache) == cache_keys_before

        # Unindexed disk privatization invalidates exclude_private=1 cache immediately (0s stale window)
        s1_path = ep / "_cns" / "work" / "S1-01.md"
        s1_txt = s1_path.read_text(encoding="utf-8")
        s1_path.write_text(s1_txt.replace("status: done", "status: done\nvisibility: local_private", 1), encoding="utf-8")
        st7, _, body7 = _http_get(
            host,
            port,
            "/api/recall/graph?exclude_private=1",
            headers={"If-None-Match": etag_pub},
        )
        assert st7 == 200
        assert calls == 5
        assert "Public Card" not in body7.decode("utf-8")
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_recall_graph_cold_start_caches_immediately_for_304(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_repo(tmp_path, "cold_cache_repo")
    ep = repo / "specs" / "EPIC_001_CLD"
    epic_mod.init_epic(ep, "EPIC_001_CLD", "Cold", light=True)
    _write_card(ep, "S1-01", "Cold Start Card", status="done")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init cold repo")
    # Deliberately do NOT pre-build recall_index.sqlite before request 1!
    assert not cns_recall.recall_index_path(repo).exists()

    calls = 0
    orig_export = cns_recall.export_recall_graph

    def _counting_export(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return orig_export(*args, **kwargs)

    monkeypatch.setattr(cns_recall, "export_recall_graph", _counting_export)
    srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=False, epic_mod=epic_mod)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    host, port = srv.server_address[:2]
    try:
        st1, hdrs1, _ = _http_get(host, port, "/api/recall/graph?exclude_private=1")
        assert st1 == 200
        assert calls == 1
        st2, _, body2 = _http_get(
            host,
            port,
            "/api/recall/graph?exclude_private=1",
            headers={"If-None-Match": hdrs1["etag"]},
        )
        assert st2 == 304
        assert body2 == b""
        assert calls == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_top_shared_paths_strips_custom_private_root_sidecar_and_mixed_case_internal(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "priv_paths_repo")
    cfg_p = repo / "cns" / "cns_repo_config.yaml"
    cfg_p.write_text(
        cfg_p.read_text(encoding="utf-8")
        + "privacy:\n  repo_posture: public\n  private_storage_root: secret_vault\n",
        encoding="utf-8",
    )
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({"version": 1, "scopes": {"docs/sidecar_priv.md": "local_private"}}),
        encoding="utf-8",
    )
    shared_owns = [
        "src/public_ok.py",
        "secret_vault/deal.md",
        "Internal/MixedCase.md",
        ".Private-Provenance/trace.md",
        "docs/sidecar_priv.md",
    ]
    for eid in ("EPIC_001_PUB", "EPIC_002_PUB"):
        ep = repo / "specs" / eid
        epic_mod.init_epic(ep, eid, eid, light=True)
        _write_card(ep, "S1-01", f"Card {eid}", status="done", owns_paths=shared_owns)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init priv paths repo")

    cns_recall.build_or_refresh_recall_index(repo, force=True)
    g_pub = cns_recall.export_recall_graph(repo, exclude_private=True)
    paths_pub = {row["path"] for row in g_pub["stats"]["top_shared_paths"]}
    assert paths_pub == {"src/public_ok.py"}
