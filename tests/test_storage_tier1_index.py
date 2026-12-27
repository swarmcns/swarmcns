"""Tests for EPIC_066_HSC S1-03: Tier-1 3-DB WAL pooled index, O_APPEND sharded card events, wave-boundary render & cns scale CLI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_config
import cns_scale
import cns_storage_git
import cns_storage_sqlite
from cns_storage import ObjRef, SCOPE_REPO_PRIVATE


def _make_minimal_repo(tmp_path: Path, *, mode: str = "git_plain", fsync_mode: str = "batch") -> Path:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    cfg = repo / "cns" / "cns_repo_config.yaml"
    cfg.write_text(
        f"storage:\n  mode: {mode}\n  fsync_mode: {fsync_mode}\n",
        encoding="utf-8",
    )
    ep = repo / "specs" / "EPIC_001_TST" / "_cns"
    (ep / "work").mkdir(parents=True)
    (ep / "generated").mkdir(parents=True)
    (ep / "EPIC.md").write_text(
        "---\nid: EPIC_001_TST\ntitle: Test Epic\nstatus: active\n---\n# Test Epic\n",
        encoding="utf-8",
    )
    (ep / "STATE.md").write_text(
        "# State\nLast checkpoint: **2026-12-26 12:00 ET**\n<!-- eos:auto:start -->\nplaceholder\n<!-- eos:auto:end -->\n",
        encoding="utf-8",
    )
    (ep / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        "title: Card One\n"
        "stage: S1\n"
        "status: todo\n"
        "owner: null\n"
        "owns_paths: [\"src/alpha.py\"]\n"
        "depends_on: []\n"
        "---\n# S1-01\n",
        encoding="utf-8",
    )
    (ep / "work" / "S1-02.md").write_text(
        "---\n"
        "id: S1-02\n"
        "title: Card Two\n"
        "stage: S1\n"
        "status: in_progress\n"
        "owner: worker-a\n"
        "claim_epoch: 2\n"
        "owns_paths: [\"src/beta/**\"]\n"
        "depends_on: [S1-01]\n"
        "---\n# S1-02\n",
        encoding="utf-8",
    )
    return repo


def test_tier0_zero_sqlite3_import_on_startup() -> None:
    """Default git_plain startup + cns_scale/cns_storage_git/cns_path_trie imports must NOT load sqlite3."""
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(FRAMEWORK_DIR)!r}); "
        "import cns_config, cns_storage_git, cns_scale, cns_path_trie; "
        "assert 'sqlite3' not in sys.modules, 'sqlite3 imported in Tier-0 path!'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_storage_config_validator() -> None:
    assert cns_config.validate_storage_config({}) == []
    assert cns_config.validate_storage_config({"storage": {"mode": "git_plain", "fsync_mode": "strict"}}) == []
    assert cns_config.validate_storage_config({"storage": {"mode": "git_indexed", "fsync_mode": "batch"}}) == []
    assert cns_config.validate_storage_config({"storage": {"mode": "git_indexed", "fsync_mode": "checkpoint"}}) == []
    assert cns_config.validate_storage_config({"storage": {"mode": "bad_mode"}})
    assert cns_config.validate_storage_config({"storage": {"fsync_mode": "bogus"}})
    assert cns_config.validate_storage_config({"storage": {"sqlite_max_retry_attempts": 999}})
    assert cns_config.validate_storage_config({"storage": {"sqlite_retry_min_ms": 200, "sqlite_retry_max_ms": 50}})
    assert cns_config.validate_storage_config({"storage": {"unknown_key": 1}})

    # Tier-aware auto_reclaim_enabled default
    assert cns_config.load_reclaim_config({"storage": {"mode": "git_plain"}})["auto_reclaim_enabled"] is False
    assert cns_config.load_reclaim_config({"storage": {"mode": "git_indexed"}})["auto_reclaim_enabled"] is True
    assert cns_config.load_leases_config({"storage": {"mode": "git_plain"}})["auto_reclaim_enabled"] is False
    assert cns_config.load_leases_config({"storage": {"mode": "git_indexed"}})["auto_reclaim_enabled"] is True
    assert cns_config.load_leases_config({"storage": {"mode": "git_indexed"}, "leases": {"auto_reclaim_enabled": False}})["auto_reclaim_enabled"] is False
    assert cns_config.load_leases_config({})["default_ttl_seconds"] == 1800


def test_o_append_fast_path_for_sharded_card_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    store = cns_storage_git.GitPlainStore(repo, fsync_mode="batch")
    rel = cns_scale.card_event_log_relpath("_cns", "S1-01")
    full_rel = f"specs/EPIC_001_TST/{rel}"
    ref = ObjRef("git_plain", "default", full_rel)

    # Ensure atomic full-file rewrite is NEVER called on O_APPEND fast path
    import _atomic

    def _forbid_rewrite(*args, **kwargs):
        raise AssertionError("O_APPEND fast path must not perform full-file rewrite!")

    monkeypatch.setattr(_atomic, "atomic_write_bytes", _forbid_rewrite)

    for i in range(25):
        res = store.append_record(
            ref,
            {"event": "claim", "seq": i, "card_id": "S1-01"},
            scope_id=SCOPE_REPO_PRIVATE,
        )
        assert res.deduplicated is False

    ev_path = repo / full_rel
    assert ev_path.is_file()
    lines = ev_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 25
    assert json.loads(lines[-1])["seq"] == 24

    # Check missing trailing newline recovery without full-file read
    with open(ev_path, "ab") as fh:
        fh.write(b'{"event":"raw"}')
    cns_storage_git.fast_o_append_line(ev_path, b'{"event":"after_raw"}\n', fsync_mode="checkpoint")
    lines2 = ev_path.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines2[-2])["event"] == "raw"
    assert json.loads(lines2[-1])["event"] == "after_raw"


def test_sqlite_pooled_wal_connections_and_tier1_tables(tmp_path: Path) -> None:
    db_dir = tmp_path / "tier1"
    store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="tier1_index",
        repo_root=tmp_path,
        db_dir=db_dir,
        max_retry_attempts=6,
        retry_min_s=0.01,
        retry_max_s=0.05,
        fsync_mode="batch",
    )
    try:
        assert store.state_db_path is not None and store.state_db_path.is_file()
        assert store.leases_db_path is not None and store.leases_db_path.is_file()
        assert (db_dir / "board.sqlite").is_file()

        opens_before = store._state_db.open_count
        for i in range(30):
            store.upsert_card_index(
                epic_id="EPIC_001_TST",
                card_id=f"S1-{i:02d}",
                card_uid=f"EPIC_001_TST/S1-{i:02d}",
                status="todo",
            )
        # Same thread must reuse its pooled WAL connection (0 new connects!)
        assert store._state_db.open_count == opens_before

        # Exercise all Tier-1 tables from 066_001_HSC §3.1 & §5.5
        store.upsert_path_trie_lease(
            pattern="symbol:Math.Nat.add_comm",
            card_uid="EPIC_001_TST/S1-01",
            holder="worker-1",
            claim_epoch=1,
            lease_mode="exclusive",
        )
        assert len(store.list_path_trie_leases(namespace="symbol")) == 1

        store.upsert_worktree_lineage("/tmp/wt-1", {"card_uid": "EPIC_001_TST/S1-01", "base_commit": "abc"})
        assert store.get_worktree_lineage("/tmp/wt-1")["base_commit"] == "abc"
        assert store.delete_worktree_lineage("/tmp/wt-1") is True

        store.upsert_presence(agent_uid="worker-1", status="active", payload={"epic": "EPIC_001_TST"})
        assert len(store.list_presence(active_only=True)) == 1

        store.set_cursor(agent_uid="worker-1", channel="squad/a", last_seq=42, byte_offset=1024)
        cur = store.get_cursor(agent_uid="worker-1", channel="squad/a")
        assert cur is not None and cur["last_seq"] == 42

        digest_hash = store.upsert_digest(scope_id="public", channel="global", since_seq=0, payload={"ok": True})
        assert len(digest_hash) == 64

        fact_seq = store.append_cortex_fact(
            scope_id="public",
            fact_type="PROVED",
            target_key="subgoal:L1",
            payload={"lemma": "add_comm"},
            verify_receipt_sha="deadbeef",
        )
        assert fact_seq > 0
        assert len(store.query_cortex_facts(fact_type="PROVED")) == 1

        # Concurrent multi-thread writes succeed with thread-local pooled connections
        errors: list[Exception] = []

        def _worker(tid: int) -> None:
            try:
                for j in range(10):
                    store.upsert_presence(agent_uid=f"w-{tid}-{j}", status="active")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(t,)) for t in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert not errors
        counts = store.tier1_counts()
        assert counts["cards"] == 30
        assert counts["presence"] == 41
    finally:
        store.close()


def test_scale_enable_rebuild_wave_render_and_export_plain(tmp_path: Path) -> None:
    repo = _make_minimal_repo(tmp_path, mode="git_plain")
    # Tier-0 status emits no error and reports git_plain
    st0 = cns_scale.scale_status(repo)
    assert st0["storage_mode"] == "git_plain"

    # Enable Tier 1
    en = cns_scale.enable_tier1(repo, tier="git_indexed", fsync_mode="batch")
    assert en["ok"] is True
    assert en["mode"] == "git_indexed"
    assert en["rebuild"]["cards_indexed"] == 2
    assert en["rebuild"]["edges_indexed"] == 1
    assert en["rebuild"]["leases_indexed"] == 1

    # Wave-boundary render skips global LEDGER/DAG/STATE rewrites when force=False
    import epic as _epic

    ep = _epic.load_epic(repo / "specs" / "EPIC_001_TST")
    lines = _epic.render_epic(ep)
    assert any("deferred render" in ln for ln in lines)
    assert not (ep.generated / "LEDGER.md").exists()

    # Record a card transition -> O_APPEND event log + index updated
    res = cns_scale.index_card_transition(
        repo,
        ep.root,
        epic_id=ep.name,
        card_id="S1-01",
        scope_id="repo_private",
        status="in_progress",
        owner="worker-z",
        claim_epoch=1,
        owns_paths=["src/alpha.py"],
        event_type="claim",
    )
    assert res is not None and Path(res["event_path"]).is_file()

    # Rebuild index deterministically from Git files + events
    rb = cns_scale.rebuild_index(repo)
    assert rb["cards_indexed"] == 2
    assert rb["events_indexed"] == 1

    # Export plain materializes LEDGER.md, DAG.md, STATE.md and can revert to git_plain
    exp = cns_scale.export_plain(repo, revert_mode=True)
    assert exp["ok"] is True
    assert exp["reverted_to_git_plain"] is True
    assert (ep.generated / "LEDGER.md").is_file()
    assert (ep.generated / "DAG.md").is_file()
    assert cns_scale.is_tier1_indexed(repo) is False


def test_tier1_hint_thresholds(tmp_path: Path) -> None:
    repo = _make_minimal_repo(tmp_path, mode="git_plain")
    assert cns_scale.should_emit_tier1_hint(repo, active_worktrees=5, card_count=10, lock_wait_ms=10.0) is None
    hint = cns_scale.should_emit_tier1_hint(
        repo, active_worktrees=25, card_count=10, lock_wait_ms=10.0, once_per_process=False
    )
    assert hint is not None and "cns scale enable --tier git_indexed" in hint
    hint2 = cns_scale.should_emit_tier1_hint(
        repo, active_worktrees=1, card_count=300, lock_wait_ms=10.0, once_per_process=False
    )
    assert hint2 is not None and "300 cards" in hint2
    hint3 = cns_scale.should_emit_tier1_hint(
        repo, active_worktrees=1, card_count=1, lock_wait_ms=750.0, once_per_process=False
    )
    assert hint3 is not None and "750ms lock wait" in hint3


def test_sqlite_pool_reaps_dead_ephemeral_threads(tmp_path: Path) -> None:
    db_dir = tmp_path / "tier1_reap"
    store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="tier1_index",
        repo_root=tmp_path,
        db_dir=db_dir,
    )
    try:
        for i in range(45):
            def _ephemeral(idx: int = i) -> None:
                store.upsert_presence(agent_uid=f"eph-{idx}", status="active")

            th = threading.Thread(target=_ephemeral)
            th.start()
            th.join()

        # After dead threads are reaped, live pooled connections must stay tiny (<=2).
        assert len(store._leases_db._pooled_conns) <= 2
        assert len(store._board_db._pooled_conns) <= 2
        assert len(store._state_db._pooled_conns) <= 2
    finally:
        store.close()


def test_infer_card_scope_preserves_privacy_and_isolated_scopes() -> None:
    assert cns_scale._infer_card_scope({"visibility": "private"}) == "local_private"
    assert cns_scale._infer_card_scope({"visibility": "local_private"}) == "local_private"
    assert cns_scale._infer_card_scope({"local_private": True}) == "local_private"
    assert cns_scale._infer_card_scope({"scope_id": "tenant:acme"}) == "tenant:acme"
    assert cns_scale._infer_card_scope({"scope_id": "mount:m1"}) == "mount:m1"
    assert cns_scale._infer_card_scope({"visibility": "public"}, epic_is_private=True) == "local_private"
    assert cns_scale._infer_card_scope({"visibility": "public"}, epic_meta={"scope_id": "tenant:beta"}) == "tenant:beta"


def test_scale_status_never_imports_sqlite3_after_revert_with_stale_dbs(tmp_path: Path) -> None:
    repo = _make_minimal_repo(tmp_path, mode="git_plain")
    stale_dir = repo / ".cns-local" / "tier1"
    stale_dir.mkdir(parents=True)
    (stale_dir / "state.sqlite").write_bytes(b"stale")
    (stale_dir / "leases.sqlite").write_bytes(b"stale")
    (stale_dir / "board.sqlite").write_bytes(b"stale")

    code = (
        "import sys; "
        f"sys.path.insert(0, {str(FRAMEWORK_DIR)!r}); "
        "import cns_scale; "
        f"st = cns_scale.scale_status({str(repo)!r}); "
        "assert st['storage_mode'] == 'git_plain'; "
        "assert 'sqlite3' not in sys.modules, 'sqlite3 imported in git_plain scale_status!'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout
