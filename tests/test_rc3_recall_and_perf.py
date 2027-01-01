"""Regression tests for RC3 micro-fixes #2 (R-1 stale read-only recall) and #3 (N-1 privacy policy cache + cold tree search)."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_privacy  # noqa: E402
import cns_recall  # noqa: E402
import cns_storage  # noqa: E402
import cns_tree_index  # noqa: E402
import epic as epic_mod  # noqa: E402


def _seed_repo(tmp_path: Path, *, with_private: bool = True, name: str = "rc3_repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n"
        "  repo_posture: public\n"
        "  private_storage_root: .cns-local/private\n"
        "streams:\n"
        "  - id: specs\n"
        "    label: Specs\n"
        "    kind: epics_dir\n"
        "    paths: ['specs']\n"
        "    visibility: public\n",
        encoding="utf-8",
    )

    ep_dir = repo / "specs" / "EPIC_001_RC3"
    epic_mod.init_epic(ep_dir, "EPIC_001_RC3", "RC3 Test Epic")
    ep = epic_mod.load_epic(ep_dir, repo_root=repo)
    with epic_mod.epic_lock(ep):
        epic_mod.new_card(
            ep,
            "S1-01",
            "Public baseline card",
            "S1",
            scope="Initial baseline_alpha_token text.",
            _locked=True,
        )
        epic_mod.new_card(
            ep,
            "S1-02",
            "Public companion card",
            "S1",
            scope="Companion referencing S1-01 baseline_beta_token.",
            depends_on=["S1-01"],
            _locked=True,
        )
        epic_mod.render_epic(ep)

    if with_private:
        priv_dir = repo / ".cns-local" / "private" / "EPIC_099_PRV"
        epic_mod.init_epic(priv_dir, "EPIC_099_PRV", "Private RC3 Epic")
        (repo / ".cns-local" / "cns_local_streams.yaml").write_text(
            "streams:\n"
            "  - id: private_notes\n"
            "    label: Private Notes\n"
            "    kind: epics_dir\n"
            "    paths: ['.cns-local/private']\n"
            "    visibility: local_private\n"
            "    local_private: true\n",
            encoding="utf-8",
        )
        priv_ep = epic_mod.load_epic(priv_dir, repo_root=repo)
        with epic_mod.epic_lock(priv_ep):
            epic_mod.new_card(
                priv_ep,
                "S1-01",
                "Private baseline card",
                "S1",
                visibility="private",
                scope="Contains private_baseline_token only.",
                _locked=True,
            )
            epic_mod.render_epic(priv_ep)

    return repo


def _snapshot_dir(path: Path) -> dict[str, tuple[int, int, str]]:
    if not path.exists():
        return {}
    out: dict[str, tuple[int, int, str]] = {}
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames.sort()
        for fname in sorted(filenames):
            fp = Path(dirpath) / fname
            if fp.is_symlink():
                continue
            data = fp.read_bytes()
            st = fp.stat()
            out[fp.relative_to(path).as_posix()] = (
                len(data),
                int(st.st_mtime_ns),
                hashlib.sha256(data).hexdigest(),
            )
    return out


def _chmod_tree(root: Path, dir_mode: int, file_mode: int) -> None:
    tightening = (dir_mode & 0o200) == 0
    for dirpath, _dirnames, filenames in os.walk(root, topdown=not tightening):
        if not tightening:
            os.chmod(dirpath, dir_mode)
        for fname in filenames:
            fp = Path(dirpath) / fname
            if not fp.is_symlink():
                os.chmod(fp, file_mode)
        if tightening:
            os.chmod(dirpath, dir_mode)


# ---------------------------------------------------------------------------
# Fix 2 (R-1): Stale read-only recall falls back to live :memory: with 0 writes
# ---------------------------------------------------------------------------


def test_r1_stale_readonly_recall_finds_new_term_with_zero_writes(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path, with_private=True)
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = repo / ".cns-local" / "recall_index.sqlite"
    assert db_path.is_file()

    # Fresh index: read-only recall uses on-disk DB.
    fresh = cns_recall.query_recall(repo, "baseline_alpha_token", exclude_private=True, read_only=True)
    assert fresh["meta"]["read_only"] is True
    assert fresh["meta"]["index_stale"] is False
    assert fresh["meta"]["in_memory_fallback"] is False
    assert any(a["card_id"] == "S1-01" for a in fresh["anchors"])

    # Modify cards AFTER index build with strictly newer mtime.
    db_mtime_ns = db_path.stat().st_mtime_ns
    pub_card = repo / "specs" / "EPIC_001_RC3" / "_cns" / "work" / "S1-01.md"
    pub_text = pub_card.read_text(encoding="utf-8") + "\nAdded stale_recall_phoenix_token_42 after index build.\n"
    pub_card.write_text(pub_text, encoding="utf-8")
    newer_ns = max(time.time_ns(), db_mtime_ns + 2_000_000_000)
    os.utime(pub_card, ns=(newer_ns, newer_ns))

    priv_card = repo / ".cns-local" / "private" / "EPIC_099_PRV" / "_cns" / "work" / "S1-01.md"
    priv_card.write_text(
        priv_card.read_text(encoding="utf-8") + "\nAdded stale_secret_orchid_99 after index build.\n",
        encoding="utf-8",
    )
    os.utime(priv_card, ns=(newer_ns, newer_ns))

    before_local = _snapshot_dir(repo / ".cns-local")

    # Public read-only query finds the brand-new public term with zero writes.
    stale_pub = cns_recall.query_recall(
        repo,
        "stale_recall_phoenix_token_42",
        exclude_private=True,
        read_only=True,
    )
    assert stale_pub["meta"]["read_only"] is True
    assert stale_pub["meta"]["index_stale"] is True
    assert stale_pub["meta"]["in_memory_fallback"] is True
    assert stale_pub["meta"]["reinforce_enabled"] is False
    assert stale_pub["meta"]["hebbian_edges_reinforced"] == 0
    assert any(a["card_id"] == "S1-01" for a in stale_pub["anchors"])

    # PRIV-06: private token added after index build MUST NOT leak to public viewer.
    stale_leak = cns_recall.query_recall(
        repo,
        "stale_secret_orchid_99",
        exclude_private=True,
        read_only=True,
    )
    assert stale_leak["anchors"] == []
    assert stale_leak["meta"]["index_stale"] is True
    assert stale_leak["meta"]["in_memory_fallback"] is True

    # Zero files/bytes/mtimes changed inside .cns-local/ (no WAL/SHM/journal/lock).
    after_local = _snapshot_dir(repo / ".cns-local")
    assert after_local == before_local

    # Also verify under chmod 0o555 read-only repo permissions.
    _chmod_tree(repo, 0o555, 0o444)
    try:
        stale_ro_perm = cns_recall.query_recall(
            repo,
            "stale_recall_phoenix_token_42",
            exclude_private=True,
            read_only=True,
        )
        assert stale_ro_perm["meta"]["read_only"] is True
        assert stale_ro_perm["meta"]["index_stale"] is True
        assert stale_ro_perm["meta"]["in_memory_fallback"] is True
        assert any(a["card_id"] == "S1-01" for a in stale_ro_perm["anchors"])
    finally:
        _chmod_tree(repo, 0o755, 0o644)

    assert _snapshot_dir(repo / ".cns-local") == before_local


def test_r1_stale_readonly_missing_corpus_sig_and_active_wal_zero_shm(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path, with_private=False, name="rc3_wal_repo")
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = repo / ".cns-local" / "recall_index.sqlite"

    # Case 1: missing corpus_stat_sig marker -> treated as stale, falls back to :memory:.
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("DELETE FROM recall_meta WHERE key = 'corpus_stat_sig'")
        conn.commit()
    finally:
        conn.close()

    pub_card = repo / "specs" / "EPIC_001_RC3" / "_cns" / "work" / "S1-01.md"
    pub_card.write_text(
        pub_card.read_text(encoding="utf-8") + "\nAdded missing_sig_kestrel_77 token.\n",
        encoding="utf-8",
    )
    before_sig = _snapshot_dir(repo / ".cns-local")
    res_nosig = cns_recall.query_recall(repo, "missing_sig_kestrel_77", exclude_private=True, read_only=True)
    assert res_nosig["meta"]["index_stale"] is True
    assert res_nosig["meta"]["in_memory_fallback"] is True
    assert any(a["card_id"] == "S1-01" for a in res_nosig["anchors"])
    assert _snapshot_dir(repo / ".cns-local") == before_sig

    # Case 2: active non-empty -wal without -shm -> MUST NOT create -shm on disk.
    wal_path = db_path.parent / "recall_index.sqlite-wal"
    shm_path = db_path.parent / "recall_index.sqlite-shm"
    wal_path.write_bytes(b"\x00" * 64)
    if shm_path.exists():
        shm_path.unlink()
    before_wal = _snapshot_dir(repo / ".cns-local")

    assert cns_recall._open_recall_db(repo, create=False, read_only=True) is None
    assert not shm_path.exists()

    res_wal = cns_recall.query_recall(repo, "missing_sig_kestrel_77", exclude_private=True, read_only=True)
    assert res_wal["meta"]["read_only"] is True
    assert res_wal["meta"]["index_stale"] is True
    assert res_wal["meta"]["in_memory_fallback"] is True
    assert any(a["card_id"] == "S1-01" for a in res_wal["anchors"])
    assert not shm_path.exists()
    assert _snapshot_dir(repo / ".cns-local") == before_wal


def test_r1_stale_readonly_autoshard_path_surfaces_index_stale(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path, with_private=True, name="rc3_shard_repo")
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = repo / ".cns-local" / "recall_index.sqlite"
    db_mtime_ns = db_path.stat().st_mtime_ns

    priv_card = repo / ".cns-local" / "private" / "EPIC_099_PRV" / "_cns" / "work" / "S1-01.md"
    priv_card.write_text(
        priv_card.read_text(encoding="utf-8") + "\nAdded autoshard_stale_falcon_88 token.\n",
        encoding="utf-8",
    )
    newer_ns = max(time.time_ns(), db_mtime_ns + 2_000_000_000)
    os.utime(priv_card, ns=(newer_ns, newer_ns))

    before_local = _snapshot_dir(repo / ".cns-local")
    viewer = cns_storage.ViewerContext.create(
        "local_owner",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    res = cns_recall.query_recall(
        repo,
        "autoshard_stale_falcon_88",
        viewer=viewer,
        read_only=True,
    )
    assert res["meta"]["read_only"] is True
    assert res["meta"]["index_stale"] is True
    assert res["meta"]["in_memory_fallback"] is True
    assert any(a["card_id"] == "S1-01" for a in res["anchors"])
    assert _snapshot_dir(repo / ".cns-local") == before_local


# ---------------------------------------------------------------------------
# Fix 3a (N-1): Thread-safe mtime-keyed privacy policy & streams caches
# ---------------------------------------------------------------------------


def test_n1_privacy_policy_cache_hits_and_invalidates_on_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_repo(tmp_path, with_private=True, name="rc3_priv_cache")
    cns_privacy.clear_privacy_policy_cache()

    calls = 0
    orig_uncached = cns_privacy._load_privacy_policy_uncached

    def _spy(root: Path, *, master_policy: dict[str, Any] | None = None) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return orig_uncached(root, master_policy=master_policy)

    monkeypatch.setattr(cns_privacy, "_load_privacy_policy_uncached", _spy)

    first = cns_privacy.load_privacy_policy(repo)
    assert calls == 1
    assert first["repo_posture"] == "public"

    # Mutating caller copy must not corrupt cached policy.
    first["force_private_categories"].append("mutated-caller-value")

    for _ in range(99):
        pol = cns_privacy.load_privacy_policy(repo)
        assert "mutated-caller-value" not in pol["force_private_categories"]
    assert calls == 1

    # Modifying cns_repo_config.yaml must invalidate immediately.
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg_path.write_text(
        "privacy:\n"
        "  repo_posture: private_team\n"
        "  private_storage_root: .cns-local/private\n"
        "  force_private_categories: ['custom-cat-a']\n",
        encoding="utf-8",
    )
    updated_cfg = cns_privacy.load_privacy_policy(repo)
    assert calls == 2
    assert updated_cfg["repo_posture"] == "private_team"
    assert "custom-cat-a" in updated_cfg["force_private_categories"]

    # Adding/modifying .cns-local/privacy_policy.yaml must invalidate immediately.
    local_pol_path = repo / ".cns-local" / "privacy_policy.yaml"
    local_pol_path.write_text(
        "force_private_tags: ['local-tag-b']\n",
        encoding="utf-8",
    )
    updated_local = cns_privacy.load_privacy_policy(repo)
    assert calls == 3
    assert "local-tag-b" in updated_local["force_private_tags"]

    # Changing CNS_MASTER_POLICY_PATH env var or master policy file must invalidate immediately.
    mp_path = tmp_path / "master_policy.yaml"
    mp_path.write_text(
        "privacy:\n"
        "  force_private_tags: ['master-tag-c']\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CNS_MASTER_POLICY_PATH", str(mp_path))
    updated_mp = cns_privacy.load_privacy_policy(repo)
    assert calls == 4
    assert "master-tag-c" in updated_mp["force_private_tags"]

    mp_path.write_text(
        "privacy:\n"
        "  force_private_tags: ['master-tag-d']\n",
        encoding="utf-8",
    )
    updated_mp2 = cns_privacy.load_privacy_policy(repo)
    assert calls == 5
    assert "master-tag-d" in updated_mp2["force_private_tags"]

    # Inside repo_scan_scope(), repeated calls return the exact cached object without re-parsing.
    with cns_privacy.repo_scan_scope():
        p1 = cns_privacy.load_privacy_policy(repo)
        p2 = cns_privacy.load_privacy_policy(repo)
        assert p1 is p2
    assert calls == 5


def test_n1_streams_cache_hits_and_invalidates_on_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_repo(tmp_path, with_private=True, name="rc3_streams_cache")
    cns_privacy.clear_privacy_policy_cache()

    calls = 0
    orig = cns_privacy._load_all_configured_streams_uncached

    def _spy(root: Path) -> list[dict[str, Any]]:
        nonlocal calls
        calls += 1
        return orig(root)

    monkeypatch.setattr(cns_privacy, "_load_all_configured_streams_uncached", _spy)
    root_res = repo.resolve()
    for _ in range(50):
        streams = cns_privacy._load_all_configured_streams(root_res)
        assert any(s.get("id") == "private_notes" for s in streams)
    assert calls == 1

    # Updating .cns-local/cns_local_streams.yaml invalidates immediately.
    ls_path = repo / ".cns-local" / "cns_local_streams.yaml"
    ls_path.write_text(
        "streams:\n"
        "  - id: private_notes\n"
        "    label: Private Notes\n"
        "    kind: epics_dir\n"
        "    paths: ['.cns-local/private']\n"
        "    visibility: local_private\n"
        "    local_private: true\n"
        "  - id: extra_private\n"
        "    label: Extra\n"
        "    kind: epics_dir\n"
        "    paths: ['.cns-local/extra']\n"
        "    visibility: local_private\n"
        "    local_private: true\n",
        encoding="utf-8",
    )
    streams2 = cns_privacy._load_all_configured_streams(root_res)
    assert calls == 2
    assert any(s.get("id") == "extra_private" for s in streams2)


# ---------------------------------------------------------------------------
# Fix 3b: Cold search_fts(..., read_only=True) uses pruned walk & cached policy
# ---------------------------------------------------------------------------


def test_cold_search_fts_readonly_pruned_cached_policy_zero_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_repo(tmp_path, with_private=True, name="rc3_tree_search")

    # Add multiple cards so redundant per-card policy loads would amplify cleanly.
    ep = epic_mod.load_epic(repo / "specs" / "EPIC_001_RC3", repo_root=repo)
    with epic_mod.epic_lock(ep):
        for i in range(3, 18):
            epic_mod.new_card(
                ep,
                f"S1-{i:02d}",
                f"Bulk card {i}",
                "S1",
                scope=f"Contains searchable_bulk_token_{i}.",
                _locked=True,
            )
        epic_mod.render_epic(ep)

    # Add large skipped subtrees (node_modules, build, .lake, evidence) that MUST be pruned.
    for skip_dir in ("node_modules/pkg_a/sub", "build/out/sub", ".lake/cache/sub", "specs/EPIC_001_RC3/evidence/run1"):
        d = repo / skip_dir
        d.mkdir(parents=True, exist_ok=True)
        (d / "noise.md").write_text("# Noise skipped_noise_token_999\n", encoding="utf-8")

    cns_tree_index.clear_memory_cache()
    cns_tree_index.reset_scan_stats()
    cns_privacy.clear_privacy_policy_cache()

    pol_calls = 0
    orig_pol = cns_privacy._load_privacy_policy_uncached

    def _pol_spy(root: Path, *, master_policy: dict[str, Any] | None = None) -> dict[str, Any]:
        nonlocal pol_calls
        pol_calls += 1
        return orig_pol(root, master_policy=master_policy)

    stream_calls = 0
    orig_streams = cns_privacy._load_all_configured_streams_uncached

    def _streams_spy(root: Path) -> list[dict[str, Any]]:
        nonlocal stream_calls
        stream_calls += 1
        return orig_streams(root)

    monkeypatch.setattr(cns_privacy, "_load_privacy_policy_uncached", _pol_spy)
    monkeypatch.setattr(cns_privacy, "_load_all_configured_streams_uncached", _streams_spy)

    before_local = _snapshot_dir(repo / ".cns-local")

    hits = cns_tree_index.search_fts(
        repo,
        "searchable_bulk_token_12",
        exclude_private=True,
        read_only=True,
    )
    assert len(hits) == 1
    assert hits[0]["item_id"] == "S1-12"

    # Skipped trees MUST not produce hits.
    assert cns_tree_index.search_fts(repo, "skipped_noise_token_999", exclude_private=True, read_only=True) == []
    # Private card MUST not leak.
    assert cns_tree_index.search_fts(repo, "private_baseline_token", exclude_private=True, read_only=True) == []

    stats = cns_tree_index.get_scan_stats()
    assert stats["cold_scans"] == 1
    assert stats["dirs_visited"] < 20
    assert stats["sqlite_writes"] == 0
    assert pol_calls == 1
    assert stream_calls == 1
    assert not (repo / ".cns-local" / "tree_index.sqlite").exists()
    assert _snapshot_dir(repo / ".cns-local") == before_local


def test_tree_index_open_sqlite_ro_avoids_shm_creation(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path, with_private=False, name="rc3_tree_ro")
    cns_tree_index.clear_memory_cache()
    snap = cns_tree_index.get_repo_tree_snapshot(repo, read_only=False)
    assert snap.persisted is True
    db_path = repo / ".cns-local" / "tree_index.sqlite"
    assert db_path.is_file()

    # Clean DB (no active WAL): _open_sqlite_ro uses immutable=1, zero sidecars.
    before = _snapshot_dir(repo / ".cns-local")
    conn = cns_tree_index._open_sqlite_ro(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] > 0
    finally:
        conn.close()
    assert _snapshot_dir(repo / ".cns-local") == before

    # Active WAL without SHM: _open_sqlite_ro raises OSError instead of creating -shm.
    wal_path = db_path.parent / "tree_index.sqlite-wal"
    shm_path = db_path.parent / "tree_index.sqlite-shm"
    wal_path.write_bytes(b"\x00" * 64)
    if shm_path.exists():
        shm_path.unlink()
    with pytest.raises(OSError):
        cns_tree_index._open_sqlite_ro(db_path)
    assert not shm_path.exists()


def test_r1_stale_readonly_detects_old_mtime_new_card_same_tick_size_and_deleted_policy(
    tmp_path: Path,
) -> None:
    repo = _seed_repo(tmp_path, with_private=False, name="rc3_r1_edges")
    policy_file = repo / ".cns-local" / "privacy_policy.yaml"
    policy_file.parent.mkdir(parents=True, exist_ok=True)
    policy_file.write_text("repo_posture: private_team\n", encoding="utf-8")

    cns_recall.build_or_refresh_recall_index(repo, force=True, backfill_hebbian=False)
    db_path = cns_recall.recall_index_path(repo)
    db_mt = int(os.lstat(str(db_path)).st_mtime_ns)

    # 1. Newly added card with mtime_ns <= db_mtime_ns (e.g. git checkout / cp -p)
    work_dir = repo / "specs" / "EPIC_001_RC3" / "_cns" / "work"
    old_card = work_dir / "S1-99.md"
    old_card.write_text(
        "---\nid: S1-99\ntitle: Backdated Card\nstatus: todo\nstage: S1\n---\n\n"
        "Body with backdated_unique_xylophone_token.\n",
        encoding="utf-8",
    )
    os.utime(str(old_card), ns=(db_mt - 10_000_000_000, db_mt - 10_000_000_000))
    before = _snapshot_dir(repo / ".cns-local")
    res_old = cns_recall.query_recall(
        repo, "backdated_unique_xylophone_token", read_only=True, reinforce=False
    )
    assert res_old["meta"]["index_stale"] is True
    assert res_old["meta"]["total_hits"] >= 1
    assert _snapshot_dir(repo / ".cns-local") == before

    # Refresh index, then test 2. Same-tick size edit (identical mtime_ns, different size)
    cns_recall.build_or_refresh_recall_index(repo, force=True, backfill_hebbian=False)
    orig_st = os.lstat(str(old_card))
    old_card.write_text(
        "---\nid: S1-99\ntitle: Backdated Card\nstatus: todo\nstage: S1\n---\n\n"
        "Body with same_tick_resized_marimba_token and extra padding.\n",
        encoding="utf-8",
    )
    os.utime(str(old_card), ns=(int(orig_st.st_atime_ns), int(orig_st.st_mtime_ns)))
    res_sz = cns_recall.query_recall(
        repo, "same_tick_resized_marimba_token", read_only=True, reinforce=False
    )
    assert res_sz["meta"]["index_stale"] is True
    assert res_sz["meta"]["total_hits"] >= 1

    # Refresh index, then test 3. Deleted privacy_policy.yaml
    cns_recall.build_or_refresh_recall_index(repo, force=True, backfill_hebbian=False)
    policy_file.unlink()
    res_pol = cns_recall.query_recall(
        repo, "same_tick_resized_marimba_token", read_only=True, reinforce=False
    )
    assert res_pol["meta"]["index_stale"] is True
