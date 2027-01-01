"""Hyperscale tree walker, SQLite/FTS5 index, <300ms tools/list, Brownfield & batched recall tests.

Covers Wave C card DEC-04-01:
1. Canonical COMMON_SCAN_SKIP_DIRS & OPERATIONAL_PRUNE_SUBTREES shared across core scanners.
2. Synthetic 20,000-dir + .lake + specs/archive/ benchmark:
   - cold walk_count <= 1
   - warm walk_count == 0 and < 200 ms (both in-memory and fresh-process SQLite warm hit)
   - request_tree_memo shares a single structural snapshot across callers
3. Sub-300ms MCP tools/list (C-05) with trust-anchor & active-manifest cache invalidation,
   plus addons_refused visibility (C-02 MCP half) in cns_overview and cns_trust_status.
4. O(1) epic-scoped cns_overview(epic=<ID>) lookup without scanning sibling epics.
5. Strict ViewerContext / PRIV-06 fail-closed FTS5 partitioning (fts_public vs fts_private)
   and immediate invalidation on posture / privacy config / ACL sidecar changes.
6. Zero writes in readonly MCP mode and graceful in-memory fallback when .cns-local is unwritable.
7. Permanent Brownfield Retrofit E2E test (host specs/, .lake/, custom rules, custom wrapper,
   and SOP-card extraction pruning .lake/archive/evidence).
8. >256-doc batched resumable semantic recall without 2 MiB overflow, auto-halving on oversize/timeout,
   immediate per-batch resume commit, hits beyond char 4,000, vector_coverage_pct & lexical_fallback,
   and .cns-local/recall.yaml preference with .eos-local/recall.yaml fallback.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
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

import cns_board  # noqa: E402
import cns_mandates  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_recall  # noqa: E402
import cns_storage  # noqa: E402
import cns_tree_index  # noqa: E402
import cns_trust  # noqa: E402
import epic as epic_mod  # noqa: E402
import knowledge  # noqa: E402
import streams  # noqa: E402


EXPECTED_SKIP_DIRS = frozenset({
    ".git",
    ".lake",
    "lake-packages",
    ".elan",
    "build",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "target",
    "dist",
    ".next",
    ".nuxt",
    ".turbo",
    ".cache",
    ".cns-worktrees",
    ".eos-worktrees",
})


def _is_ci_runner() -> bool:
    return os.environ.get("CI", "").strip().lower() in ("1", "true", "yes")


def _init_minimal_epic(repo: Path, rel_path: str, epic_id: str, title: str, *, private: bool = False) -> Path:
    ep_dir = repo / rel_path
    epic_mod.init_epic(ep_dir, epic_id, title)
    meta_dir = ep_dir / "_cns"
    if private:
        epic_md = meta_dir / "EPIC.md"
        txt = epic_md.read_text(encoding="utf-8")
        if txt.startswith("---\n"):
            txt = txt.replace("---\n", "---\nvisibility: local_private\nprivate: true\n", 1)
        else:
            txt = f"---\nid: {epic_id}\ntitle: {title}\nvisibility: local_private\nprivate: true\n---\n\n{txt}"
        epic_md.write_text(txt, encoding="utf-8")
    return ep_dir


def test_common_scan_skip_dirs_shared_across_modules() -> None:
    """All core scanners must inherit the exact canonical COMMON_SCAN_SKIP_DIRS set."""
    assert EXPECTED_SKIP_DIRS == cns_tree_index.COMMON_SCAN_SKIP_DIRS
    assert EXPECTED_SKIP_DIRS.issubset(cns_board._SCAN_SKIP_DIRS)
    assert EXPECTED_SKIP_DIRS.issubset(cns_privacy._SCAN_SKIP_DIRS)
    assert EXPECTED_SKIP_DIRS.issubset(cns_mcp._MCP_SIG_SKIP_DIRS)
    assert EXPECTED_SKIP_DIRS.issubset(streams.SKIP_DIRS)
    assert EXPECTED_SKIP_DIRS.issubset(knowledge._COVERAGE_SKIP_DIRS)
    assert EXPECTED_SKIP_DIRS.issubset(cns_recall._CARD_INDEX_SKIP_DIRS)
    assert {
        "evidence",
        "archive",
        "archived",
        "reports",
        "artifacts",
        "snapshots",
    } == cns_tree_index.OPERATIONAL_PRUNE_SUBTREES


def test_synthetic_20k_dir_lake_archive_benchmark_and_request_memo(tmp_path: Path) -> None:
    """Synthetic 20,000-dir repo with .lake & archive trees: <=1 walk cold, 0 warm <200ms."""
    repo = tmp_path / "hyperscale_repo"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    ep = _init_minimal_epic(repo, "specs/EPIC_001_HYP", "EPIC_001_HYP", "Hyperscale Benchmark Epic")
    (ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Fast Index Benchmark Card\nstatus: active\nlane: S1\n---\n\n"
        "Body mentions quantum_tree_needle.\n",
        encoding="utf-8",
    )

    # Create 20,000 directories inside skipped trees (.lake, node_modules, build) and epic archive/evidence
    # (plus host subdirs) so any unpruned walk explodes immediately.
    lake_root = repo / ".lake" / "packages"
    for i in range(100):
        parent = lake_root / f"pkg_{i:03d}"
        parent.mkdir(parents=True, exist_ok=True)
        for j in range(100):
            (parent / f"sub_{j:03d}").mkdir(exist_ok=True)
    # 10,000 dirs inside .lake/packages above + 5,000 inside node_modules + 5,000 inside epic archive/evidence
    nm_root = repo / "node_modules"
    for i in range(50):
        parent = nm_root / f"mod_{i:03d}"
        parent.mkdir(parents=True, exist_ok=True)
        for j in range(100):
            (parent / f"d_{j:03d}").mkdir(exist_ok=True)
    ev_root = ep / "evidence"
    ar_root = ep / "archive"
    for root_d in (ev_root, ar_root):
        for i in range(25):
            parent = root_d / f"bucket_{i:03d}"
            parent.mkdir(parents=True, exist_ok=True)
            for j in range(100):
                (parent / f"leaf_{j:03d}").mkdir(exist_ok=True)
    # Poison lakefile inside .lake and archive to ensure pruning skips them
    (lake_root / "pkg_000" / "lakefile.lean").write_text('require evil from git "https://example.invalid/x"\n', encoding="utf-8")
    (ar_root / "bucket_000" / "SOP-BAD.md").write_text("---\nid: SOP-BAD\nrules: [bad]\n---\n", encoding="utf-8")

    cns_tree_index.clear_memory_cache(repo)
    cns_tree_index.reset_scan_stats()

    # Cold scan inside request_tree_memo shared by multiple callers
    with cns_tree_index.request_tree_memo(repo, read_only=False):
        snap1 = cns_tree_index.get_repo_tree_snapshot(repo)
        snap2 = cns_tree_index.get_repo_tree_snapshot(repo)
        stats_cold = cns_tree_index.get_scan_stats()

    assert snap1.cache_source == "cold_scan"
    assert snap1.walk_count == 1
    assert snap1.persisted is True
    assert snap2.cache_source == "request_memo"
    assert stats_cold["walk_count"] == 1
    assert stats_cold["dirs_visited"] < 50, f"Pruned walk visited too many dirs: {stats_cold['dirs_visited']}"
    assert [e.epic_id for e in snap1.epics] == ["EPIC_001_HYP"]

    db_path = repo / ".cns-local" / cns_tree_index.TREE_INDEX_FILENAME
    assert db_path.is_file()
    mode = stat.S_IMODE(db_path.stat().st_mode)
    assert mode == 0o600, f"Expected 0o600 on tree_index.sqlite, got {oct(mode)}"

    # Warm in-memory call: 0 walks and < 200ms
    cns_tree_index.reset_scan_stats()
    t0 = time.perf_counter()
    snap_mem = cns_tree_index.get_repo_tree_snapshot(repo)
    mem_ms = (time.perf_counter() - t0) * 1000.0
    assert snap_mem.cache_source == "memory"
    assert snap_mem.walk_count == 0
    assert cns_tree_index.get_scan_stats()["walk_count"] == 0
    assert mem_ms < (400.0 if _is_ci_runner() else 200.0), f"Warm memory snapshot took {mem_ms:.1f}ms"

    # Warm SQLite call (simulating a fresh stdio subprocess with empty memory cache)
    cns_tree_index.clear_memory_cache(repo)
    cns_tree_index.reset_scan_stats()
    t0 = time.perf_counter()
    snap_sql = cns_tree_index.get_repo_tree_snapshot(repo)
    sql_ms = (time.perf_counter() - t0) * 1000.0
    assert snap_sql.cache_source == "sqlite_warm"
    assert snap_sql.walk_count == 0
    assert cns_tree_index.get_scan_stats()["walk_count"] == 0
    assert sql_ms < (400.0 if _is_ci_runner() else 200.0), f"Warm SQLite snapshot took {sql_ms:.1f}ms"

    # SOP policy extractor must prune .lake/evidence/archive and not load SOP-BAD
    sop_layers, sop_errs = cns_mandates._extract_sop_policies(repo)
    assert sop_errs == []
    assert not any(layer.get("_layer_source") == "sop_card:SOP-BAD" for layer in sop_layers)


def test_fts5_priv06_partitioning_and_immediate_invalidation(tmp_path: Path) -> None:
    """fts_public/fts_private stay isolated and invalidate immediately on posture/ACL changes."""
    repo = tmp_path / "priv_fts_repo"
    repo.mkdir()
    (repo / "cns").mkdir()
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg_path.write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")

    pub_ep = _init_minimal_epic(repo, "specs/EPIC_001_PUB", "EPIC_001_PUB", "Public Epic")
    (pub_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Shared alpha_beacon roadmap\nstatus: active\nvisibility: public\n---\n\n"
        "Public alpha_beacon details.\n",
        encoding="utf-8",
    )
    priv_ep = _init_minimal_epic(
        repo, ".cns-local/private/EPIC_002_SEC", "EPIC_002_SEC", "Secret Epic", private=True
    )
    (priv_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Confidential alpha_beacon launch\nstatus: active\nvisibility: local_private\n---\n\n"
        "Secret alpha_beacon vault details.\n",
        encoding="utf-8",
    )

    cns_tree_index.clear_memory_cache(repo)
    pub_viewer = cns_storage.ViewerContext.public_only()
    priv_viewer = cns_storage.ViewerContext.local_cli()

    # Build persistent SQLite index as local writer
    cns_tree_index.get_repo_tree_snapshot(repo, read_only=False)

    pub_hits = cns_tree_index.search_fts(repo, "alpha_beacon", viewer=pub_viewer, exclude_private=True)
    assert [h["epic_id"] for h in pub_hits] == ["EPIC_001_PUB"]

    priv_hits = cns_tree_index.search_fts(repo, "alpha_beacon", viewer=priv_viewer, exclude_private=False)
    assert {h["epic_id"] for h in priv_hits} == {"EPIC_001_PUB", "EPIC_002_SEC"}

    # Verify SQLite table-level partition isolation: fts_public holds ZERO private rows
    conn = sqlite3.connect(str(repo / ".cns-local" / cns_tree_index.TREE_INDEX_FILENAME))
    try:
        pub_epics = {r[0] for r in conn.execute("SELECT epic_id FROM fts_public").fetchall()}
        priv_epics = {r[0] for r in conn.execute("SELECT epic_id FROM fts_private").fetchall()}
    finally:
        conn.close()
    assert pub_epics == {"EPIC_001_PUB"}
    assert priv_epics == {"EPIC_002_SEC"}

    # Change ACL / privacy config -> immediate invalidation!
    old_sig = cns_tree_index.compute_privacy_acl_sig(repo)
    cfg_path.write_text("privacy:\n  repo_posture: private_team\n", encoding="utf-8")
    new_sig = cns_tree_index.compute_privacy_acl_sig(repo)
    assert new_sig != old_sig
    refreshed = cns_tree_index.get_repo_tree_snapshot(repo, read_only=False)
    assert refreshed.cache_source == "cold_scan"
    assert refreshed.privacy_acl_sig == new_sig

    # ACL sidecar edit also invalidates immediately
    sc_path = repo / ".cns-local" / "storage_scopes_default.json"
    sc_path.write_text(json.dumps({"specs/EPIC_001_PUB/_cns/work/S1-01.md": "local_private"}), encoding="utf-8")
    acl_sig = cns_tree_index.compute_privacy_acl_sig(repo)
    assert acl_sig != new_sig
    refreshed2 = cns_tree_index.get_repo_tree_snapshot(repo, read_only=False)
    assert refreshed2.cache_source == "cold_scan"


def test_readonly_mode_zero_writes_and_unwritable_fallback(tmp_path: Path) -> None:
    """Readonly MCP profile and read_only=True MUST perform zero writes to the target repo."""
    repo = tmp_path / "ro_repo"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")
    ep = _init_minimal_epic(repo, "specs/EPIC_001_ROE", "EPIC_001_ROE", "Readonly Epic")
    (ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Zero Write Card\nstatus: active\n---\n\nBody.\n",
        encoding="utf-8",
    )

    cns_tree_index.clear_memory_cache(repo)
    srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)
    resp_list = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert resp_list is not None and "tools" in resp_list["result"]

    resp_ov = srv.handle_message(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "cns_overview", "arguments": {}}}
    )
    assert resp_ov is not None and not resp_ov["result"].get("isError")

    snap = cns_tree_index.get_repo_tree_snapshot(repo, read_only=True)
    assert snap.persisted is False
    assert not (repo / ".cns-local" / cns_tree_index.TREE_INDEX_FILENAME).exists()
    assert not (repo / ".cns-local").exists()

    # FTS search in readonly mode falls back cleanly to in-memory search with zero writes
    ro_hits = cns_tree_index.search_fts(
        repo, "Zero Write", viewer=cns_storage.ViewerContext.public_only(), exclude_private=True, read_only=True
    )
    assert [h["item_id"] for h in ro_hits] == ["S1-01"]
    assert not (repo / ".cns-local").exists()

    # Symlinked .cns-local must never be followed or written into
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / ".cns-local").symlink_to(outside)
    snap_sym = cns_tree_index.get_repo_tree_snapshot(repo, read_only=False)
    assert snap_sym.persisted is False
    assert list(outside.iterdir()) == []


def test_sub_300ms_tools_list_cache_and_addons_refused_visibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tools/list must return <300ms and cache verify_repo_security; addons_refused surfaced."""
    repo = tmp_path / "mcp_fast_repo"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")
    (repo / ".lake" / "build").mkdir(parents=True)
    (repo / ".lake" / "build" / "lakefile.lean").write_text('require bad from git "https://x"\n', encoding="utf-8")
    _init_minimal_epic(repo, "specs/EPIC_001_MCP", "EPIC_001_MCP", "MCP Perf Epic")

    verify_calls = 0
    orig_verify = cns_trust.verify_repo_security

    def _spy_verify(root_arg: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal verify_calls
        verify_calls += 1
        return orig_verify(root_arg, *args, **kwargs)

    monkeypatch.setattr(cns_trust, "verify_repo_security", _spy_verify)
    cns_mcp._MCP_TRUST_SECURITY_CACHE.clear()

    srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)
    # First call warms cache
    t0 = time.perf_counter()
    r1 = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    cold_ms = (time.perf_counter() - t0) * 1000.0
    assert r1 is not None and len(r1["result"]["tools"]) > 0
    assert cold_ms < (600.0 if _is_ci_runner() else 300.0), f"tools/list cold took {cold_ms:.1f}ms"

    # Repeated tools/list calls stay well under 300ms
    t1 = time.perf_counter()
    r2 = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    warm_ms = (time.perf_counter() - t1) * 1000.0
    assert r2 is not None and len(r2["result"]["tools"]) == len(r1["result"]["tools"])
    assert warm_ms < 300.0, f"tools/list warm took {warm_ms:.1f}ms"

    # cns_verify_repo caches verify_repo_security keyed by (trust_anchor_sha256, active_manifest_mtimes)
    v1 = cns_mcp._tool_verify_repo(srv, {})
    v2 = cns_mcp._tool_verify_repo(srv, {})
    assert v1["status"] == v2["status"]
    assert verify_calls == 1, f"Expected verify_repo_security cached once, called {verify_calls} times"

    # Touch active manifest -> invalidates cache cleanly
    (repo / "lakefile.lean").write_text("-- updated active manifest\n", encoding="utf-8")
    cns_mcp._tool_verify_repo(srv, {})
    assert verify_calls == 2

    # addons_refused visibility in cns_overview and cns_trust_status (C-02 MCP half)
    srv._ext_rejections = [
        {"name": "example_addon", "status": "deny_trust_pin", "reason": "trust pin mismatch"}
    ]
    ov = cns_mcp._tool_overview(srv, {})
    assert ov["addons_refused"] == 1
    assert ov["addons_refused_reasons"][0]["name"] == "example_addon"
    assert ov["addons_refused_reasons"][0]["status"] == "deny_trust_pin"

    ts = cns_mcp._tool_trust_status(srv, {})
    assert ts["addons_refused"] == 1
    assert ts["addons_refused_reasons"][0]["reason"] == "trust pin mismatch"

    # Verify recall tool description prefers .cns-local/recall.yaml
    rec_spec = cns_mcp.TOOL_REGISTRY["cns_recall_related"]
    sem_desc = rec_spec.input_schema["properties"]["semantic"]["description"]
    assert ".cns-local/recall.yaml" in sem_desc
    assert ".eos-local/recall.yaml" in sem_desc


def test_overview_epic_o1_lookup_skips_sibling_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """cns_overview(epic=<ID>) must resolve that epic in O(1) without scanning sibling epics."""
    repo = tmp_path / "o1_repo"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")
    ep1 = _init_minimal_epic(repo, "specs/EPIC_001_ONE", "EPIC_001_ONE", "First Epic")
    (ep1 / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Target Card\nstatus: done\n---\n\nDone.\n", encoding="utf-8"
    )
    for i in range(2, 10):
        _init_minimal_epic(repo, f"specs/EPIC_{i:03d}_SIB", f"EPIC_{i:03d}_SIB", f"Sibling Epic {i}")

    snap_calls = 0

    def _forbid_full_snapshot(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal snap_calls
        snap_calls += 1
        raise AssertionError("O(1) epic overview must not call full repo snapshot scan!")

    monkeypatch.setattr(cns_mcp, "_get_cached_repo_snapshot", _forbid_full_snapshot)
    srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)
    ov = cns_mcp._tool_overview(srv, {"epic": "EPIC_001_ONE"})
    assert snap_calls == 0
    assert len(ov["epics"]) == 1
    assert ov["epics"][0]["id"] == "EPIC_001_ONE"
    assert ov["epics"][0]["counts"]["done"] == 1


def test_brownfield_retrofit_coexistence_e2e(tmp_path: Path) -> None:
    """Pre-populated brownfield repo: host specs/, .lake/, custom rules preserved & never misclassified."""
    repo = tmp_path / "brownfield_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    # Pre-existing brownfield artifacts
    (repo / "AGENTS.md").write_text("# Host Project Rules\nKeep host rules intact.\n", encoding="utf-8")
    (repo / "CLAUDE.md").write_text("@AGENTS.md\n# Host Claude Rules\n", encoding="utf-8")
    (repo / "specs" / "legacy-rfc-001").mkdir(parents=True)
    (repo / "specs" / "legacy-rfc-001" / "DESIGN.md").write_text("# Host RFC\nNot a CNS epic.\n", encoding="utf-8")
    (repo / "specs" / "api-contracts" / "v1").mkdir(parents=True)
    (repo / "specs" / "api-contracts" / "v1" / "schema.md").write_text("# API v1\n", encoding="utf-8")
    (repo / ".lake" / "packages" / "dep").mkdir(parents=True)
    (repo / ".lake" / "packages" / "dep" / "lakefile.lean").write_text("-- cached dep\n", encoding="utf-8")
    (repo / "tools").mkdir()
    (repo / "tools" / "cns-wrap").write_text("#!/bin/sh\necho wrapper\n", encoding="utf-8")

    # Add ONE real SwarmCNS epic alongside brownfield host specs/
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")
    real_ep = _init_minimal_epic(repo, "specs/EPIC_001_RLL", "EPIC_001_RLL", "Real CNS Epic")
    (real_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Brownfield integration task\nstatus: active\n---\n\nWorks.\n",
        encoding="utf-8",
    )

    cns_tree_index.clear_memory_cache(repo)
    snap = cns_tree_index.get_repo_tree_snapshot(repo, read_only=True)
    assert [e.epic_id for e in snap.epics] == ["EPIC_001_RLL"]
    assert cns_tree_index.resolve_epic_dir_o1(repo, "legacy-rfc-001") is None
    assert cns_tree_index.resolve_epic_dir_o1(repo, "api-contracts") is None
    assert cns_tree_index.resolve_epic_dir_o1(repo, "EPIC_001_RLL") == real_ep.resolve()

    # Pre-existing host files completely untouched
    assert "Keep host rules intact." in (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "@AGENTS.md" in (repo / "CLAUDE.md").read_text(encoding="utf-8")
    assert (repo / "tools" / "cns-wrap").is_file()


def test_batched_resumable_semantic_recall_over_256_docs_and_past_4000_chars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Semantic recall chunks >256 docs into <=32-input batches, auto-halves, resumes & hits past char 4,000."""
    repo = tmp_path / "recall_batch_repo"
    repo.mkdir()
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")
    (repo / ".cns-local").mkdir()
    (repo / ".cns-local" / "recall.yaml").write_text(
        "semantic:\n"
        "  enabled: true\n"
        "  endpoint: http://127.0.0.1:11434/api/embed\n"
        "  model: test-embed\n"
        "  timeout_seconds: 2.0\n",
        encoding="utf-8",
    )

    ep = _init_minimal_epic(repo, "specs/EPIC_001_REC", "EPIC_001_REC", "Recall Batch Epic")
    work = ep / "_cns" / "work"
    # Create 270 docs; doc 265 contains a target needle past character 5,000!
    needle = "deep_horizon_beacon_xyz"
    for i in range(270):
        if i == 265:
            body = ("filler prose " * 420) + f" {needle} " + ("trailing prose " * 120)
            assert body.index(needle) > 4000
        else:
            body = f"Routine engineering note number {i} for batching."
        (work / f"S1-{i:03d}.md").write_text(
            f"---\nid: S1-{i:03d}\ntitle: Batch Card {i}\nstatus: active\n---\n\n{body}\n",
            encoding="utf-8",
        )

    assert cns_recall.MAX_EMBED_RESPONSE_BYTES == 2 * 1024 * 1024
    # Verify .cns-local/recall.yaml preference
    loaded_cfg = cns_recall._load_recall_yaml_config(repo)
    assert loaded_cfg["semantic"]["model"] == "test-embed"

    # Build lexical index first
    cns_recall.build_or_refresh_recall_index(repo)

    call_sizes: list[int] = []
    fail_once_oversize = {"done": False}
    dim = 16

    def _fake_embed(*, texts: list[str], **_kwargs: Any) -> list[list[float]]:
        call_sizes.append(len(texts))
        # Simulate one oversize 2 MiB error on a large batch to exercise auto-halving
        if not fail_once_oversize["done"] and len(texts) >= 16:
            fail_once_oversize["done"] = True
            raise cns_recall.RecallError("Embedding endpoint response exceeded 2 MiB safety limit")
        out: list[list[float]] = []
        for t in texts:
            vec = [0.0] * dim
            if needle in t:
                vec[0] = 1.0
            else:
                vec[1] = 1.0
            out.append(vec)
        return out

    monkeypatch.setattr(cns_recall, "_request_loopback_embeddings", _fake_embed)

    res = cns_recall.query_recall(repo, needle, semantic=True, limit=10)
    assert all(sz <= cns_recall.MAX_EMBED_BATCH_INPUTS for sz in call_sizes), f"Batch exceeded 32: {call_sizes}"
    assert res["meta"]["semantic_used"] is True
    assert res["meta"]["embed_batch_halvings"] >= 1
    assert res["meta"]["vector_coverage_pct"] == 100.0
    assert res["meta"]["lexical_fallback"] is False
    assert res["meta"]["eligible_doc_count"] >= 270
    assert any(needle in (a.get("title") or "") or a.get("card_id") == "S1-265" for a in res["anchors"])

    # Verify doc_chunk_vectors was committed and a second query skips re-embedding docs (resumable!)
    calls_before = len(call_sizes)
    res2 = cns_recall.query_recall(repo, needle, semantic=True, limit=5)
    new_calls = call_sizes[calls_before:]
    assert new_calls == [1], f"Expected only query embedding on warm resumable recall, got {new_calls}"
    assert res2["meta"]["vector_coverage_pct"] == 100.0

    # Simulate total endpoint outage -> graceful lexical fallback reported
    def _down_embed(**_kwargs: Any) -> list[list[float]]:
        raise cns_recall.RecallError("connection refused")

    monkeypatch.setattr(cns_recall, "_request_loopback_embeddings", _down_embed)
    res_down = cns_recall.query_recall(repo, needle, semantic=True, limit=5)
    assert res_down["meta"]["lexical_fallback"] is True
    assert res_down["meta"]["semantic_error"] is not None
