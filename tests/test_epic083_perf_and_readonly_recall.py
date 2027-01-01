"""Regression tests for EPIC_083_FIX card S1-02-01.

Covers:
1. N-1 Perf fix: cold cns_overview and cns_search never run full cns_doctor.run_doctor
   (or check_post_upgrade_notice) and complete well under 3s; _get_cached_post_upgrade_notice
   uses a cheap version-watermark check (<50ms) when last_seen is absent.
2. N-2 Read-only recall: under readonly/owner_readonly MCP profiles OR non-writable (0o555)
   repos (with and without pre-existing recall_index.sqlite), recall never opens/creates
   recall_index.lock or recall_index.sqlite, never writes Hebbian weights, never raises
   PermissionError, and preserves ViewerContext / PRIV-06 isolation.
3. N-3 cns_search body text & metadata: finds terms appearing only in card body text,
   respects privacy isolation, avoids writes in readonly/owner_readonly mode, and always
   returns searched_fields + a hint pointing to cns_recall_related.
"""

from __future__ import annotations

import hashlib
import json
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

import cns_doctor  # noqa: E402
import cns_mcp  # noqa: E402
import cns_recall  # noqa: E402
import cns_storage  # noqa: E402
import cns_version  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams as streams_mod  # noqa: E402


def _seed_test_repo(tmp_path: Path, *, with_cns_marker: bool = True, with_private_card: bool = True) -> Path:
    """Create a minimal synthetic repo with public and optional private cards."""
    repo = tmp_path / "epic083_repo"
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
    if with_cns_marker:
        (repo / "cns" / "epic.py").write_text("# stub marker for version notice tests\n", encoding="utf-8")
        (repo / "cns" / "cns_version.py").write_text(
            f'CNS_VERSION = "{cns_version.CNS_VERSION}"\n',
            encoding="utf-8",
        )

    ep_dir = repo / "specs" / "EPIC_001_TST"
    epic_mod.init_epic(ep_dir, "EPIC_001_TST", "Test Epic One")
    ep = epic_mod.load_epic(ep_dir, repo_root=repo)
    with epic_mod.epic_lock(ep):
        epic_mod.new_card(
            ep,
            "S1-01",
            "Alpha public task",
            "S1",
            scope="Implement public_body_zebra_token verification flow.",
            _locked=True,
        )
        epic_mod.new_card(
            ep,
            "S1-02",
            "Beta linked task",
            "S1",
            scope="Follow-up referencing public_body_zebra_token and S1-01.",
            depends_on=["S1-01"],
            _locked=True,
        )
        epic_mod.render_epic(ep)

    if with_private_card:
        priv_dir = repo / ".cns-local" / "private" / "EPIC_099_PRV"
        epic_mod.init_epic(priv_dir, "EPIC_099_PRV", "Private Test Epic")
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
                "Hidden private item",
                "S1",
                visibility="private",
                scope="Contains secret_body_orchid_token only inside private body.",
                _locked=True,
            )
            epic_mod.render_epic(priv_ep)

    cns_mcp.invalidate_mcp_caches(repo)
    return repo


def _snapshot_tree(root: Path) -> dict[str, tuple[int, str]]:
    """Return relative path -> (size, sha256) for all files under root."""
    out: dict[str, tuple[int, str]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.is_symlink():
                continue
            rel = fpath.relative_to(root).as_posix()
            data = fpath.read_bytes()
            out[rel] = (len(data), hashlib.sha256(data).hexdigest())
    return out


def _chmod_tree(root: Path, dir_mode: int, file_mode: int) -> None:
    """Apply permissions recursively (dirs bottom-up when tightening, top-down when loosening)."""
    is_tightening = (dir_mode & 0o200) == 0
    if is_tightening:
        for dirpath, dirnames, filenames in os.walk(root, topdown=False):
            for fname in filenames:
                p = Path(dirpath) / fname
                if not p.is_symlink():
                    os.chmod(p, file_mode)
            os.chmod(dirpath, dir_mode)
    else:
        for dirpath, dirnames, filenames in os.walk(root, topdown=True):
            os.chmod(dirpath, dir_mode)
            for fname in filenames:
                p = Path(dirpath) / fname
                if not p.is_symlink():
                    os.chmod(p, file_mode)


def _snapshot_local_state(repo: Path) -> dict[str, tuple[int, str]]:
    local_dir = repo / ".cns-local"
    if not local_dir.exists():
        return {}
    return _snapshot_tree(local_dir)


# ---------------------------------------------------------------------------
# N-1: Cold cns_overview & cns_search never run full cns_doctor.run_doctor
# ---------------------------------------------------------------------------


def test_n1_cold_overview_and_search_skip_full_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_test_repo(tmp_path, with_cns_marker=True)

    # Ensure last_seen watermark is absent (cold post-upgrade state).
    wm_path = repo / ".cns-local" / "last_seen_eos_version.json"
    assert not wm_path.exists()

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Full cns_doctor must not run during MCP overview/search")

    monkeypatch.setattr(cns_doctor, "run_doctor", _boom)
    monkeypatch.setattr(cns_doctor, "check_post_upgrade_notice", _boom)

    # Verify _get_cached_post_upgrade_notice itself is <50ms even with absent watermark.
    t_notice = time.perf_counter()
    notice = cns_mcp._get_cached_post_upgrade_notice(repo, read_only=True)
    notice_ms = (time.perf_counter() - t_notice) * 1000.0
    assert notice_ms < 50.0, f"Lightweight notice check took {notice_ms:.1f}ms (>= 50ms)"
    assert isinstance(notice, dict)
    assert notice["installed_version"] == cns_version.CNS_VERSION
    assert notice["previous_seen_version"] is None
    assert "doctor" in notice["command"]
    assert "--ack" in notice["ack_command"]

    # Confirm cold cns_overview and cns_search complete well under 3s without calling run_doctor.
    cns_mcp.invalidate_mcp_caches(repo)
    srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)

    t0 = time.perf_counter()
    ov = cns_mcp._tool_overview(srv, {"lite": True})
    ov_s = time.perf_counter() - t0
    assert ov_s < 3.0, f"Cold cns_overview took {ov_s:.2f}s (>= 3s)"
    assert "post_upgrade_notice" in ov
    assert ov["post_upgrade_notice"]["installed_version"] == cns_version.CNS_VERSION

    t1 = time.perf_counter()
    sr = cns_mcp._tool_search(srv, {"query": "Alpha", "scope": "cards"})
    sr_s = time.perf_counter() - t1
    assert sr_s < 3.0, f"Cold cns_search took {sr_s:.2f}s (>= 3s)"
    assert len(sr["cards"]) == 1

    # When collect_repo_snapshot is invoked through _get_cached_repo_snapshot, deferred must be True.
    snap, _ = cns_mcp._get_cached_repo_snapshot(
        repo,
        eff_viewer=cns_storage.ViewerContext.public_only(),
        exclude_private=True,
        lite=True,
    )
    assert snap["meta"]["post_upgrade_notice"] is None
    assert snap["meta"]["post_upgrade_notice_deferred"] is True


def test_n1_post_upgrade_notice_none_when_seen_matches_or_non_cns(tmp_path: Path) -> None:
    # Matching watermark returns None.
    repo = _seed_test_repo(tmp_path, with_cns_marker=True)
    wm = repo / ".cns-local" / "last_seen_eos_version.json"
    wm.parent.mkdir(parents=True, exist_ok=True)
    wm.write_text(
        json.dumps({"seen_version": cns_version.CNS_VERSION}),
        encoding="utf-8",
    )
    cns_mcp.invalidate_mcp_caches(repo)
    assert cns_mcp._get_cached_post_upgrade_notice(repo, read_only=True) is None

    # Non-CNS repo (no cns/epic.py, eos/epic.py, or thin cli mode) returns None.
    plain = tmp_path / "plain_dir"
    plain.mkdir()
    assert cns_mcp._get_cached_post_upgrade_notice(plain, read_only=True) is None


# ---------------------------------------------------------------------------
# N-2: Read-only recall (profiles + chmod 0o555 non-writable repo)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile", ["readonly", "owner_readonly"])
def test_n2_readonly_profiles_no_index_writes_when_missing(tmp_path: Path, profile: str) -> None:
    repo = _seed_test_repo(tmp_path, with_private_card=True)
    db_path = repo / ".cns-local" / "recall_index.sqlite"
    lock_path = repo / ".cns-local" / "recall_index.lock"
    assert not db_path.exists()
    assert not lock_path.exists()

    srv = cns_mcp.CnsMcpServer(repo, profile=profile, is_http=False)
    res = cns_mcp._tool_recall_related(srv, {"query": "public_body_zebra_token", "limit": 5})

    assert not db_path.exists(), f"{profile} created recall_index.sqlite"
    assert not lock_path.exists(), f"{profile} created recall_index.lock"
    assert res["meta"]["read_only"] is True
    assert res["meta"]["reinforce_enabled"] is False
    assert res["meta"]["in_memory_fallback"] is True
    assert res["meta"]["hebbian_edges_reinforced"] == 0
    assert any(a["card_id"] == "S1-01" for a in res["anchors"])

    # PRIV-06: public readonly MUST NOT see private card body token.
    if profile == "readonly":
        priv_res = cns_mcp._tool_recall_related(srv, {"query": "secret_body_orchid_token", "limit": 5})
        assert priv_res["anchors"] == []
        assert not db_path.exists()
        assert not lock_path.exists()


@pytest.mark.parametrize("profile", ["readonly", "owner_readonly"])
def test_n2_readonly_profiles_no_writes_when_index_exists(tmp_path: Path, profile: str) -> None:
    repo = _seed_test_repo(tmp_path, with_private_card=True)
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = repo / ".cns-local" / "recall_index.sqlite"
    assert db_path.exists()

    # Snapshot DB contents and edge_reinforcement_public row count before read-only recall.
    conn = sqlite3.connect(str(db_path))
    try:
        before_hebb = conn.execute("SELECT COUNT(*) FROM edge_reinforcement_public").fetchone()[0]
    finally:
        conn.close()
    before_snap = _snapshot_local_state(repo)

    srv = cns_mcp.CnsMcpServer(repo, profile=profile, is_http=False)
    res = cns_mcp._tool_recall_related(srv, {"query": "public_body_zebra_token", "limit": 5})

    assert res["meta"]["read_only"] is True
    assert res["meta"]["reinforce_enabled"] is False
    assert res["meta"]["hebbian_edges_reinforced"] == 0
    assert any(a["card_id"] == "S1-01" for a in res["anchors"])

    after_snap = _snapshot_local_state(repo)
    assert after_snap == before_snap, f"{profile} mutated .cns-local state during recall"
    conn = sqlite3.connect(str(db_path))
    try:
        after_hebb = conn.execute("SELECT COUNT(*) FROM edge_reinforcement_public").fetchone()[0]
    finally:
        conn.close()
    assert after_hebb == before_hebb


def test_n2_chmod_0555_repo_without_index_zero_errors_and_zero_writes(tmp_path: Path) -> None:
    repo = _seed_test_repo(tmp_path, with_private_card=True)
    assert not (repo / ".cns-local" / "recall_index.sqlite").exists()
    assert not (repo / ".cns-local" / "recall_index.lock").exists()
    before_local = _snapshot_local_state(repo)

    _chmod_tree(repo, 0o555, 0o444)
    try:
        # Direct API with explicit read_only=True
        q_explicit = cns_recall.query_recall(
            repo,
            "public_body_zebra_token",
            exclude_private=True,
            read_only=True,
        )
        assert q_explicit["meta"]["read_only"] is True
        assert q_explicit["meta"]["in_memory_fallback"] is True
        assert q_explicit["meta"]["reinforce_enabled"] is False
        assert any(a["card_id"] == "S1-01" for a in q_explicit["anchors"])

        # Direct API auto-detecting non-writable repo (read_only=False default)
        q_auto = cns_recall.query_recall(
            repo,
            "public_body_zebra_token",
            exclude_private=True,
        )
        assert q_auto["meta"]["read_only"] is True
        assert q_auto["meta"]["reinforce_enabled"] is False
        assert any(a["card_id"] == "S1-01" for a in q_auto["anchors"])

        # Private card must NOT leak to public viewer in in-memory fallback.
        q_priv_blocked = cns_recall.query_recall(
            repo,
            "secret_body_orchid_token",
            exclude_private=True,
            read_only=True,
        )
        assert q_priv_blocked["anchors"] == []

        # MCP cns_recall_related under readonly, owner_readonly, AND full profiles.
        for prof in ("readonly", "owner_readonly", "full"):
            srv = cns_mcp.CnsMcpServer(repo, profile=prof, is_http=False)
            mres = cns_mcp._tool_recall_related(srv, {"query": "public_body_zebra_token", "limit": 5})
            assert mres["meta"]["read_only"] is True
            assert mres["meta"]["reinforce_enabled"] is False
            assert mres["meta"]["hebbian_edges_reinforced"] == 0
            assert any(a["card_id"] == "S1-01" for a in mres["anchors"])
    finally:
        _chmod_tree(repo, 0o755, 0o644)

    assert not (repo / ".cns-local" / "recall_index.sqlite").exists()
    assert not (repo / ".cns-local" / "recall_index.lock").exists()
    assert _snapshot_local_state(repo) == before_local


def test_n2_chmod_0555_repo_with_existing_index_zero_errors_and_zero_writes(tmp_path: Path) -> None:
    repo = _seed_test_repo(tmp_path, with_private_card=True)
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = repo / ".cns-local" / "recall_index.sqlite"
    assert db_path.exists()

    # Checkpoint WAL so index is clean on disk before making repo 0o555.
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        conn.close()

    before_local = _snapshot_local_state(repo)
    _chmod_tree(repo, 0o555, 0o444)
    try:
        q_ro = cns_recall.query_recall(
            repo,
            "public_body_zebra_token",
            exclude_private=True,
            read_only=True,
        )
        assert q_ro["meta"]["read_only"] is True
        assert q_ro["meta"]["in_memory_fallback"] is False
        assert q_ro["meta"]["reinforce_enabled"] is False
        assert q_ro["meta"]["hebbian_edges_reinforced"] == 0
        assert any(a["card_id"] == "S1-01" for a in q_ro["anchors"])

        for prof in ("readonly", "owner_readonly", "full"):
            srv = cns_mcp.CnsMcpServer(repo, profile=prof, is_http=False)
            mres = cns_mcp._tool_recall_related(srv, {"query": "public_body_zebra_token", "limit": 5})
            assert mres["meta"]["read_only"] is True
            assert mres["meta"]["reinforce_enabled"] is False
            assert mres["meta"]["hebbian_edges_reinforced"] == 0
            assert any(a["card_id"] == "S1-01" for a in mres["anchors"])
    finally:
        _chmod_tree(repo, 0o755, 0o644)

    assert _snapshot_local_state(repo) == before_local


# ---------------------------------------------------------------------------
# N-3: cns_search body text + privacy + searched_fields + hint
# ---------------------------------------------------------------------------


def test_n3_search_finds_body_only_terms_and_respects_privacy(tmp_path: Path) -> None:
    repo = _seed_test_repo(tmp_path, with_private_card=True)
    pub_srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)
    priv_srv = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        allowed_scopes={"public", "repo_private", "local_private"},
        is_http=False,
    )

    # Public body-only term found by readonly server without writing tree_index.sqlite.
    res_pub = cns_mcp._tool_search(pub_srv, {"query": "public_body_zebra_token", "scope": "cards"})
    assert {c["id"] for c in res_pub["cards"]} == {"S1-01", "S1-02"}
    assert "searched_fields" in res_pub
    assert "body_head" in res_pub["searched_fields"]["cards"]
    assert "cns_recall_related" in res_pub["hint"]
    assert not (repo / ".cns-local" / "tree_index.sqlite").exists()

    # Private body-only term MUST NOT leak to readonly viewer.
    res_priv_blocked = cns_mcp._tool_search(pub_srv, {"query": "secret_body_orchid_token", "scope": "cards"})
    assert res_priv_blocked["cards"] == []
    assert "searched_fields" in res_priv_blocked
    assert "cns_recall_related" in res_priv_blocked["hint"]
    assert "No matches" in res_priv_blocked["hint"]

    # Authorized private viewer with exclude_private=False DOES find the private body-only term.
    res_priv_ok = cns_mcp._tool_search(
        priv_srv,
        {"query": "secret_body_orchid_token", "scope": "cards", "exclude_private": False},
    )
    assert len(res_priv_ok["cards"]) == 1
    assert res_priv_ok["cards"][0]["epic"] == "EPIC_099_PRV"
    assert res_priv_ok["cards"][0]["id"] == "S1-01"
    assert "cns_recall_related" in res_priv_ok["hint"]


def test_n3_search_all_scope_includes_searched_fields_and_hint_on_empty(tmp_path: Path) -> None:
    repo = _seed_test_repo(tmp_path, with_private_card=False)
    srv = cns_mcp.CnsMcpServer(repo, profile="owner_readonly", is_http=False)
    res = cns_mcp._tool_search(srv, {"query": "totally_missing_token_zzz", "scope": "all"})
    assert res["cards"] == []
    assert res["decisions"] == []
    assert res["inbox"] == []
    assert res["board"] == []
    assert set(res["searched_fields"].keys()) == {"cards", "decisions", "inbox", "board"}
    assert "body_head" in res["searched_fields"]["cards"]
    assert "cns_recall_related" in res["hint"]
    assert not (repo / ".cns-local" / "tree_index.sqlite").exists()


def test_n2_card_read_readonly_never_mutates_hebbian_or_opens_lock(tmp_path: Path) -> None:
    repo = _seed_test_repo(tmp_path, with_private_card=False)
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = repo / ".cns-local" / "recall_index.sqlite"
    assert db_path.exists()
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        conn.close()
    lock_path = repo / ".cns-local" / "recall_index.lock"
    if lock_path.exists():
        lock_path.unlink()

    before_local = _snapshot_local_state(repo)
    for prof in ("readonly", "owner_readonly"):
        srv = cns_mcp.CnsMcpServer(repo, profile=prof, is_http=False)
        out = cns_mcp._tool_card_read(srv, {"epic": "EPIC_001_TST", "card_id": "S1-01"})
        assert out.get("card_id") == "S1-01" or (isinstance(out.get("card"), dict) and out["card"].get("id") == "S1-01")
    assert not lock_path.exists()
    assert _snapshot_local_state(repo) == before_local

    # Direct confirm_hebbian_followup on a chmod 0o555 repo must not raise PermissionError.
    _chmod_tree(repo, 0o555, 0o444)
    try:
        res_cf = cns_recall.confirm_hebbian_followup(
            repo,
            epic_id="EPIC_001_TST",
            card_ids=["S1-01"],
            signal_kind="followup_open",
        )
        assert res_cf["hebbian_edges_reinforced"] == 0
    finally:
        _chmod_tree(repo, 0o755, 0o644)


def test_n2_readonly_in_memory_fallback_isolates_multiscope_shards(tmp_path: Path) -> None:
    repo = _seed_test_repo(tmp_path, with_private_card=True)
    # Remove any on-disk index so query_recall must use :memory: fallback.
    idx = repo / ".cns-local" / "recall_index.sqlite"
    if idx.exists():
        idx.unlink()
    viewer_pub = cns_storage.ViewerContext(
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}),
        viewer_id="scoped-viewer",
    )
    res = cns_recall.query_recall(
        repo,
        "secret_body_orchid_token",
        viewer=viewer_pub,
        exclude_private=False,
        read_only=True,
    )
    assert res["meta"]["read_only"] is True
    assert res["meta"]["in_memory_fallback"] is True
    assert res["anchors"] == []
    assert not idx.exists()

