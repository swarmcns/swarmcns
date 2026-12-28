# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Comprehensive deterministic $0.00 test suite for S5-01 Adaptive Sim-Lab & sim-scale."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
LEAN_LAB_DIR = REPO_ROOT / "examples" / "lean-autopilot-lab"

for _p in (str(REPO_ROOT), str(FRAMEWORK_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_sim  # noqa: E402
import cns_sim_scale  # noqa: E402


EXPECTED_ADAPTIVE_SCENARIOS = [
    "autopilot_lean4_proof_campaign",
    "pod_eviction_freeze_and_disk_wipe_chaos",
    "surge_and_12_level_subtree_1000",
    "epistemic_percolation_and_stale_contract",
    "empirical_ceremony_and_anti_gaming_bandit",
    "epic_split_claim_race_and_sigkill_chaos",
]


def test_lean_autopilot_lab_fixture_is_clean_and_toolchain_synced() -> None:
    root_tc = (REPO_ROOT / "formal" / "lean" / "lean-toolchain").read_text(encoding="utf-8").strip()
    lab_tc = (LEAN_LAB_DIR / "lean-toolchain").read_text(encoding="utf-8").strip()
    assert lab_tc == root_tc

    required_files = [
        LEAN_LAB_DIR / "lean-toolchain",
        LEAN_LAB_DIR / "lakefile.lean",
        LEAN_LAB_DIR / "ConjectureRoot.lean",
        LEAN_LAB_DIR / "VerifyHarness.lean",
        LEAN_LAB_DIR / "README.md",
        LEAN_LAB_DIR / "Subgoals" / "BaseStmt.lean",
        LEAN_LAB_DIR / "Subgoals" / "LemmaAlpha.lean",
        LEAN_LAB_DIR / "Subgoals" / "LemmaBeta.lean",
        LEAN_LAB_DIR / "Subgoals" / "LemmaGamma.lean",
        LEAN_LAB_DIR / "Subgoals" / "FalsePremise.lean",
    ]
    for fp in required_files:
        assert fp.is_file(), f"Missing {fp}"

    for lean_file in sorted(LEAN_LAB_DIR.rglob("*.lean")):
        txt = lean_file.read_text(encoding="utf-8")
        assert not re.search(r"\b(?:sorry|admit)\b", txt), f"Forbidden sorry/admit in {lean_file}"
        assert not re.search(r"^\s*axiom\b", txt, flags=re.MULTILINE), f"Forbidden axiom in {lean_file}"

    harness_txt = (LEAN_LAB_DIR / "VerifyHarness.lean").read_text(encoding="utf-8")
    assert "NonVacuityWitness" in harness_txt
    assert "theorem witness" in harness_txt


def test_sim_lab_adaptive_suite_passes_zero_cost() -> None:
    res = cns_sim.run_sim_lab(suite="adaptive", python_executable=sys.executable)
    assert res["suite"] == "adaptive"
    assert res["token_cost_usd"] == 0.0
    assert res["total_count"] == 6
    assert res["passed_count"] == 6, json.dumps(res["scenarios"], indent=2)
    assert res["all_passed"] is True
    assert [sc["id"] for sc in res["scenarios"]] == EXPECTED_ADAPTIVE_SCENARIOS
    assert res["rubric_grade"]["passed"] is True

    report = cns_sim.format_sim_lab_report(res)
    assert "PASS (6/6 scenarios" in report
    for sid in EXPECTED_ADAPTIVE_SCENARIOS:
        assert f"`{sid}`" in report


def test_sim_lab_adaptive_cli_and_live_llm_flag() -> None:
    proc = subprocess.run(
        [sys.executable, str(FRAMEWORK_DIR / "cns_sim.py"), "--suite", "adaptive", "--json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=90,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    payload = json.loads(proc.stdout)
    assert payload["suite"] == "adaptive"
    assert payload["all_passed"] is True
    assert payload["token_cost_usd"] == 0.0


def test_sim_scale_adaptive_and_chaos_plane() -> None:
    res = cns_sim_scale.run_sim_scale(
        tier="c",
        agents=10000,
        seed=42,
        adaptive=True,
        chaos=True,
    )
    assert res["ok"] is True, res["violations"]
    assert res["cost_usd"] == 0.0
    adp = res["adaptive"]
    assert adp is not None and adp["ok"] is True, adp["violations"]
    assert adp["agents_surge"] == 1000
    assert adp["surge_shifted_75pct"] == 750
    assert adp["subtasks_depth10"] == 2400
    assert adp["markdown_churn"] is False
    assert adp["stale_epoch_writes_denied"] == 5000
    assert adp["current_epoch_writes_allowed"] == 5000
    assert adp["epic_split_children"] == 2
    assert adp["tombstone_guard_denied"] is True
    assert adp["failover_gate_ok"] is True
    assert len(adp["rollup_merkle_sha256"]) == 64

    chaos = res["chaos"]
    assert chaos is not None and chaos["ok"] is True, chaos["violations"]

    md = cns_sim_scale.build_markdown_receipt(res)
    assert "Adaptive Surge, Split & Failover (`--adaptive`)" in md
    assert "Chaos Crash & Collision Fuzzing (`--chaos`)" in md


def test_sim_scale_adaptive_cli_and_static_isolation() -> None:
    src = (FRAMEWORK_DIR / "cns_sim_scale.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != "sqlite3"
                assert alias.name != "socket"
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "sqlite3"
            assert node.module != "socket"
    assert "AF_INET" not in src
    assert "EPIC_070" not in src

    proc = subprocess.run(
        [sys.executable, str(FRAMEWORK_DIR / "cns_sim_scale.py"), "--tier", "c", "--adaptive", "--json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=90,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["adaptive"]["ok"] is True
    assert data["cost_usd"] == 0.0
