# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Permanent $0.00 Digital-Twin Sim-Lab tests for SwarmCNS v2.17.0 micro_swarm suite."""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_sim  # noqa: E402


def test_sim_lab_micro_swarm_suite_passes_zero_cost() -> None:
    res = cns_sim.run_sim_lab(suite="micro_swarm")
    assert res["suite"] == "micro_swarm"
    assert res["total_count"] == 6
    assert res["passed_count"] == 6, res
    assert res["all_passed"] is True, res
    assert res["token_cost_usd"] == 0.0
    assert res["rubric_grade"]["passed"] is True
    ids = {sc["id"] for sc in res["scenarios"]}
    assert {
        "micro_swarm_burst_quarantine_and_budget",
        "topology_enforcement_and_replica_affinity",
    }.issubset(ids)


def test_sim_lab_core_suite_remains_seven_scenarios() -> None:
    res = cns_sim.run_sim_lab(suite="core")
    assert res["suite"] == "core"
    assert res["total_count"] == 7
    assert res["passed_count"] == 7, res
    assert res["all_passed"] is True, res
    assert res["token_cost_usd"] == 0.0
    assert res["rubric_grade"]["passed"] is True
