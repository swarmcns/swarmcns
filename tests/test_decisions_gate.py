"""Exhaustive tests for DEC-00-01 pure 3,072-state evaluate_decision_gate() & Lean 4 export."""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cns_decisions  # noqa: E402
import export_cns_tables_to_lean  # noqa: E402


def _all_states():
    return itertools.product(
        cns_decisions.DET_VERDICTS,
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        cns_decisions.DECISION_BANDS,
        (False, True),
        (False, True),
    )


def test_decision_gate_state_space_is_3072() -> None:
    states = list(_all_states())
    assert len(states) == 3072
    seen_verdicts = set()
    for st in states:
        verdict = cns_decisions.evaluate_decision_gate(*st)
        assert verdict in cns_decisions.DECISION_GATE_VERDICTS
        seen_verdicts.add(verdict)
    assert seen_verdicts == set(cns_decisions.DECISION_GATE_VERDICTS)


def test_decision_gate_five_formal_invariants_across_all_3072_states() -> None:
    for det_v, k_ok, p_ok, b_ok, e_ok, c_ok, s_mode, band, cf_ok, auto in _all_states():
        verdict = cns_decisions.evaluate_decision_gate(
            det_v, k_ok, p_ok, b_ok, e_ok, c_ok, s_mode, band, cf_ok, auto
        )
        # Theorem 1: det_verdict == deny always returns deny_hard_det.
        if det_v == "deny":
            assert verdict == "deny_hard_det"
        # Theorem 2: not kill_switch_clear always returns deny_*.
        if not k_ok:
            assert verdict.startswith("deny_")
        # Theorem 3: det_verdict == hold never allows or shadow-skips/logs as allow.
        if det_v == "hold":
            assert verdict not in ("allow_advisory_pass", "shadow_log_only", "shadow_skip_no_egress")
            assert verdict.startswith("hold_") or verdict == "escalate_reject" or verdict.startswith("deny_")
        # Theorem 4a & 4b: unreliable signal never allows; active + pre-gates pass -> deny_* / hold_*.
        unreliable = (not e_ok) or (not c_ok) or (not cf_ok) or (band == "abstain")
        if unreliable:
            assert verdict != "allow_advisory_pass"
            if det_v != "deny" and k_ok and p_ok and b_ok and (not s_mode):
                if auto:
                    assert verdict.startswith("deny_")
                else:
                    assert verdict.startswith("hold_")
        # Theorem 5: shadow mode never returns active pass/reject/egress-deny/budget-deny.
        if s_mode:
            assert verdict not in (
                "allow_advisory_pass",
                "escalate_reject",
                "deny_priv06_egress",
                "deny_budget",
            )


def test_decision_gate_rejects_invalid_enums() -> None:
    with pytest.raises(ValueError):
        cns_decisions.evaluate_decision_gate("maybe", True, True, True, True, True, False, "pass", True, False)
    with pytest.raises(ValueError):
        cns_decisions.evaluate_decision_gate("allow", True, True, True, True, True, False, "unknown", True, False)


def test_decision_gate_lean_file_registered_and_zero_sorry_axiom() -> None:
    lean_path = REPO_ROOT / "formal" / "lean" / "CnsFormal" / "DecisionGateMatrix.lean"
    assert lean_path.is_file()
    actual = lean_path.read_text(encoding="utf-8")
    expected = export_cns_tables_to_lean.render_decision_gate_matrix_lean()
    assert actual == expected
    for forbidden in ("sorry", "axiom ", "admit", "native_decide"):
        assert forbidden not in actual
    for thm in (
        "theorem det_deny_always_deny_hard_det",
        "theorem kill_switch_blocked_always_denies",
        "theorem det_hold_never_allows_or_shadow_skips",
        "theorem unreliable_signal_never_allows",
        "theorem unreliable_signal_active_fail_closed",
        "theorem shadow_mode_zero_behavior_change",
    ):
        assert thm in actual
    root_lean = (REPO_ROOT / "formal" / "lean" / "CnsFormal.lean").read_text(encoding="utf-8")
    assert "import CnsFormal.DecisionGateMatrix" in root_lean
