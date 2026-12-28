"""Unit, integration, determinism, and complexity-slope tests for ``cns sim-scale``."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_sim_scale  # noqa: E402


def test_no_top_level_sqlite3_or_tcp_socket_in_sim_scale() -> None:
    src = (FRAMEWORK_DIR / "cns_sim_scale.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != "sqlite3", "Top-level sqlite3 import forbidden"
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "sqlite3", "Top-level sqlite3 import forbidden"
    assert "AF_INET" not in src, "TCP loopback binds forbidden"
    assert "AF_INET6" not in src, "TCP loopback binds forbidden"
    assert "import socket" not in src, "socket import forbidden under v1.9.0 network-isolation"


def test_tier_c_deterministic_and_non_quadratic() -> None:
    r1 = cns_sim_scale.run_tier_c(agents=2000, seed=42)
    r2 = cns_sim_scale.run_tier_c(agents=2000, seed=42)
    assert r1["ok"], r1["violations"]
    assert r2["ok"], r2["violations"]
    assert r1["cpu_scaling_slope"] <= cns_sim_scale.TIER_C_SLOPE_LIMIT
    assert r1["mem_scaling_slope"] <= cns_sim_scale.TIER_C_SLOPE_LIMIT
    assert r1["root_coordinator_tokens"] <= cns_sim_scale.TIER_C_ROOT_TOKEN_LIMIT
    assert r1["priv06_scope_leaks"] == 0
    eff_trie_limit = (
        cns_sim_scale.TIER_C_TRIE_P99_MS_LIMIT_CI
        if os.environ.get("CI")
        else cns_sim_scale.TIER_C_TRIE_P99_MS_LIMIT
    )
    assert r1["trie_overlap_p99_ms"] < eff_trie_limit
    # Deterministic event counts & non-empty escape coalescing across identical seeds
    assert [p["events_processed"] for p in r1["points"]] == [p["events_processed"] for p in r2["points"]]
    assert [p["coalesced_escapes"] for p in r1["points"]] == [p["coalesced_escapes"] for p in r2["points"]]
    assert all(p["coalesced_escapes"] > 0 for p in r1["points"])


def test_tier_a_small_real_subprocesses() -> None:
    res = cns_sim_scale.run_tier_a(agents=8, seed=42)
    assert res["ok"], res["violations"]
    assert res["distinct_pids"] == 8
    assert res["double_claims"] == 0
    assert res["lost_criticals"] == 0
    assert res["corrupt_files"] == 0
    assert res["overlapping_active_leases"] == 0
    assert res["rogue_flood_quarantined"] >= 5


def test_tier_a_ci_p99_and_wall_headroom(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify CI runner headroom applies under CI=true while strict local limits stay enforced."""
    assert cns_sim_scale.TIER_A_P99_CLAIM_MS_LIMIT == 50.0
    assert cns_sim_scale.TIER_A_P99_CLAIM_MS_LIMIT_CI >= 250.0
    monkeypatch.delenv("CI", raising=False)
    r_local = cns_sim_scale.run_tier_a(agents=4, seed=42)
    assert r_local["ok"], r_local["violations"]
    assert r_local["target_wall_seconds"] == cns_sim_scale.TIER_A_TARGET_WALL_S
    monkeypatch.setenv("CI", "true")
    r_ci = cns_sim_scale.run_tier_a(agents=4, seed=42)
    assert r_ci["ok"], r_ci["violations"]
    assert r_ci["target_wall_seconds"] == cns_sim_scale.TIER_A_TARGET_WALL_S_CI


def test_tier_b_small_hybrid_pool() -> None:
    res = cns_sim_scale.run_tier_b(agents=40, seed=42, with_miniflare=True)
    assert res["ok"], res["violations"]
    assert res["distinct_worker_pids"] == res["worker_pool_size"]
    assert res["corrupt_files"] == 0
    assert res["overlapping_active_leases"] == 0
    assert res["priv06_leaks"] == 0
    assert res["dashboard_pagination"]["ok"] is True
    assert res["dashboard_pagination"]["seen_unique"] == 40
    assert res["merge_train"]["ok"] is True
    assert res["merge_train"]["evicted_count"] >= 1
    assert res["miniflare_driver"] == {
        "status": "skipped_no_hub_repo",
        "note": "Pass --hub-repo <path> to execute Miniflare Tier-B benchmark",
    }


def test_sim_scale_repo_config_and_no_internal_epic_refs(tmp_path: Path) -> None:
    src = (FRAMEWORK_DIR / "cns_sim_scale.py").read_text(encoding="utf-8")
    assert "EPIC_066" not in src
    assert "hub_scale_receipt" not in src
    assert "channel_segment_max_lines" not in src
    assert "S2-02" not in src

    repo = tmp_path / "cfg_repo"
    cns_sim_scale._init_sim_repo(repo)
    cfg_txt = (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    assert "segment_max_lines: 500" in cfg_txt
    assert "channel_segment_max_lines" not in cfg_txt


def test_chaos_plane_small() -> None:
    res = cns_sim_scale.run_chaos_plane(seed=42, herd_size=12)
    assert res["ok"], res["violations"]
    assert res["sigkill_mid_commit"]["ok"] is True
    assert res["sigkill_mid_commit"]["duplicate_card_uids"] == 0
    assert res["clock_skew_boundary"]["ok"] is True
    assert res["clock_skew_boundary"]["premature_steals"] == 0
    assert res["corrupt_jsonl_tail"]["ok"] is True
    assert res["corrupt_jsonl_tail"]["valid_and_critical_preserved"] is True
    assert res["corrupt_jsonl_tail"]["corrupt_tail_lines_reported"] > 0
    assert res["thundering_herd_and_flood"]["ok"] is True
    assert res["thundering_herd_and_flood"]["winners"] == 1
    assert res["thundering_herd_and_flood"]["owner_critical_intact"] is True


def test_cli_wiring_and_receipts(tmp_path: Path) -> None:
    out_json = tmp_path / "sim_receipt.json"
    out_md = tmp_path / "sim_receipt.md"
    proc = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK_DIR / "epic.py"),
            "sim-scale",
            "--tier",
            "c",
            "--agents",
            "1000",
            "--seed",
            "42",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["ok"] is True
    assert data["cost_usd"] == 0.0
    assert "c" in data["tiers"]
    md = out_md.read_text(encoding="utf-8")
    assert "Tier C" in md
    assert "PASS" in md


def test_scale_sim_example_delegation() -> None:
    example_script = REPO_ROOT / "examples" / "advanced-test-lab" / "scale_sim.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(example_script),
            "--tier",
            "c",
            "--agents",
            "1000",
            "--seed",
            "42",
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["tiers"]["c"]["priv06_scope_leaks"] == 0


def test_markdown_receipt_includes_all_planes() -> None:
    fake = {
        "ok": True,
        "generated_at": "2026-12-27T06:00:00Z",
        "seed": 42,
        "total_wall_seconds": 1.23,
        "tiers": {
            "c": {
                "ok": True,
                "agents": 1000,
                "wall_seconds": 0.5,
                "target_wall_seconds": 20.0,
                "cpu_scaling_slope": 1.05,
                "mem_scaling_slope": 0.98,
                "trie_overlap_p99_ms": 0.12,
                "root_coordinator_tokens": 120,
                "priv06_scope_leaks": 0,
                "points": [],
            }
        },
        "chaos": None,
        "violations": [],
    }
    md = cns_sim_scale.build_markdown_receipt(fake)
    assert "# SwarmCNS" in md
    assert "PASS" in md
    assert "cpu_slope=`1.05`" in md
