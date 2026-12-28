# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Deterministic unit & integration tests for S3-03 (v2.14.0):

- Lean 4 toolchain auto-detection across PATH, $ELAN_HOME/bin, and ~/.elan/bin
- Statement-first NEEDED_LEMMA anti-vacuity admission & statement_sha256 pinning
- RollUpDecisionNode deterministic compression tie-break & helper lemma retention
- Parallel Lean 4 import-DAG antichain verification, forward-cone incremental builds,
  CoW .lake/build seeding, batched #print axioms, and optional lean4checker --fresh
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
LEAN_MOD_DIR = REPO_ROOT / "modules" / "lean"

for _p in (str(FRAMEWORK_DIR), str(LEAN_MOD_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import lean_audit  # noqa: E402
import lean_dag  # noqa: E402


def _make_exec(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _sha256_hex(data: str | bytes) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _write_diamond_project(root: Path) -> Path:
    """Create a 5-module diamond Lean project: Base -> (L1, L2) -> Assembly, plus Iso."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "lakefile.lean").write_text(
        "import Lake\nopen Lake DSL\npackage demo\nlean_lib Demo\n",
        encoding="utf-8",
    )
    (root / "BaseDefs.lean").write_text(
        "def baseVal (n : Nat) : Nat := n + 0\n"
        "theorem base_thm (n : Nat) : n + 0 = n := Nat.add_zero n\n",
        encoding="utf-8",
    )
    proofs = root / "Proofs"
    proofs.mkdir(parents=True, exist_ok=True)
    (proofs / "L1.lean").write_text(
        "import BaseDefs\n"
        "theorem l1_thm (n : Nat) : n + 0 = n := base_thm n\n",
        encoding="utf-8",
    )
    (proofs / "L2.lean").write_text(
        "import BaseDefs\n"
        "theorem l2_thm (n : Nat) : 0 + n = n := Nat.zero_add n\n",
        encoding="utf-8",
    )
    (proofs / "Iso.lean").write_text(
        "theorem iso_thm (n : Nat) : n = n := rfl\n",
        encoding="utf-8",
    )
    (root / "Assembly.lean").write_text(
        "import Proofs.L1\n"
        "import Proofs.L2\n"
        "theorem goal_thm (n : Nat) : n + 0 = 0 + n := (l1_thm n).trans (l2_thm n).symm\n",
        encoding="utf-8",
    )
    return root


# ---------------------------------------------------------------------------
# 1. Toolchain auto-detection (PATH, $ELAN_HOME/bin, ~/.elan/bin)
# ---------------------------------------------------------------------------


def test_detect_lean_toolchain_prefers_path_and_falls_back_to_elan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    elan_bin = fake_home / ".elan" / "bin"
    path_bin = tmp_path / "path_bin"
    path_bin.mkdir(parents=True)

    elan_lake = _make_exec(elan_bin / "lake")
    elan_lean = _make_exec(elan_bin / "lean")

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("ELAN_HOME", raising=False)
    monkeypatch.setenv("PATH", str(path_bin))

    tc = lean_dag.detect_lean_toolchain()
    assert tc["available"] is True
    assert tc["lake"] == {"available": True, "path": str(elan_lake), "source": "elan"}
    assert tc["lean"] == {"available": True, "path": str(elan_lean), "source": "elan"}
    assert tc["lean4checker"] == {"available": False, "path": None, "source": None}
    assert tc["elan_bin"] == str(elan_bin)
    assert lean_dag.detect_lean_executable("lake") == str(elan_lake)

    # PATH takes precedence over ~/.elan/bin
    path_lake = _make_exec(path_bin / "lake")
    tc2 = lean_dag.detect_lean_toolchain()
    assert tc2["lake"] == {"available": True, "path": str(path_lake), "source": "path"}
    assert tc2["lean"]["source"] == "elan"

    # $ELAN_HOME/bin takes precedence over default ~/.elan/bin fallback
    custom_elan = tmp_path / "custom_elan"
    custom_checker = _make_exec(custom_elan / "bin" / "lean4checker")
    monkeypatch.setenv("ELAN_HOME", str(custom_elan))
    tc3 = lean_dag.detect_lean_toolchain()
    assert tc3["lean4checker"] == {"available": True, "path": str(custom_checker), "source": "elan"}


def test_detect_lean_toolchain_respects_monkeypatched_which_and_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "empty_home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("ELAN_HOME", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)

    tc = lean_dag.detect_lean_toolchain()
    assert tc["available"] is False
    assert tc["lake"]["available"] is False
    assert tc["lean"]["available"] is False
    assert lean_dag.detect_lean_executable("lake") is None


def test_check_axioms_with_lake_discovers_elan_lake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _write_diamond_project(tmp_path / "repo")
    fake_home = tmp_path / "home"
    elan_lake = _make_exec(fake_home / ".elan" / "bin" / "lake")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("ELAN_HOME", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty_path"))

    seen_cmds: list[list[str]] = []

    def _fake_run(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        return SimpleNamespace(
            returncode=0,
            stdout="'goal_thm' depends on axioms: [propext]\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    res = lean_audit.check_axioms_with_lake(repo, ["goal_thm"])
    assert res["available"] is True
    assert res["checked"] is True
    assert res["ok"] is True
    assert seen_cmds and seen_cmds[0][0] == str(elan_lake)


# ---------------------------------------------------------------------------
# 2. Statement-first NEEDED_LEMMA admission & statement_sha256 pinning
# ---------------------------------------------------------------------------


def test_compute_statement_sha256_and_verify_statement_pin(tmp_path: Path) -> None:
    stmt = tmp_path / "TargetStmt.lean"
    src = "theorem target_lemma (n : Nat) : n + 0 = n\n"
    stmt.write_text(src, encoding="utf-8")

    expected = _sha256_hex(src)
    assert lean_audit.compute_statement_sha256(stmt) == expected
    assert lean_audit.compute_statement_sha256(src, is_file=False) == expected

    ok_pin = lean_audit.verify_statement_pin(stmt, expected.upper())
    assert ok_pin["ok"] is True
    assert ok_pin["drifted"] is False

    bad_pin = lean_audit.verify_statement_pin(stmt, "0" * 64)
    assert bad_pin["ok"] is False
    assert bad_pin["drifted"] is True

    malformed = lean_audit.verify_statement_pin(stmt, "not-a-sha")
    assert malformed["ok"] is False
    assert malformed["drifted"] is True

    missing = lean_audit.verify_statement_pin(tmp_path / "NopeStmt.lean", expected)
    assert missing["ok"] is False
    assert missing["drifted"] is True


@pytest.mark.parametrize(
    ("src", "expected_rule"),
    [
        ("theorem vac_false (h : False) : 1 = 2\n", "vacuous_false_premise"),
        ("theorem vac_empty : Empty → 1 = 2\n", "vacuous_false_premise"),
        ("theorem vac_true : True\n", "trivial_true_goal"),
        ("theorem vac_refl_hyp (h : 1 = 2) : 1 = 2\n", "conclusion_equals_hypothesis"),
        ("theorem vac_contra (h1 : P) (h2 : ¬P) : Q\n", "contradictory_hypotheses"),
        ("theorem vac_nat_lt (n : Nat) (h : n < 0) : n = 5\n", "unsatisfiable_nat_bound"),
        ("theorem vac_forall_nat : ∀ n : Nat, n < 0 → n = 5\n", "unsatisfiable_nat_bound"),
        ("def bad_prop : Prop := True\ntheorem ok_helper (n : Nat) : n + 1 = 1 + n\n", "trivial_true_goal"),
        ("def bad_imp : Prop := False → 1 = 2\ntheorem ok_helper (n : Nat) : n + 1 = 1 + n\n", "vacuous_false_premise"),
        ("theorem esc_sorry (n : Nat) : n + 0 = n := by sorry\n", "sorry"),
        ("theorem esc_admit (n : Nat) : n + 0 = n := by admit\n", "admit"),
        ("axiom esc_ax : 1 = 2\ntheorem ok_helper (n : Nat) : n + 0 = n\n", "custom_axiom"),
        ("theorem esc_nd : 1 = 1 := by native_decide\n", "native_decide"),
        ("def no_thm : Nat := 42\n", "missing_lemma_declaration"),
    ],
)
def test_admit_needed_lemma_rejects_vacuous_and_soundness_escapes(
    tmp_path: Path, src: str, expected_rule: str
) -> None:
    res = lean_audit.admit_needed_lemma(src, repo_root=tmp_path, header_typecheck=False)
    rules = {f["rule"] for f in res["findings"]}
    assert res["ok"] is False
    assert res["admitted"] is False
    assert expected_rule in rules, f"Expected {expected_rule!r} in {rules!r} for {src!r}"


def test_admit_needed_lemma_pinning_and_mocked_header_typecheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stmt = tmp_path / "LemmaStmt.lean"
    src = "theorem add_comm_stmt (a b : Nat) : a + b = b + a\n"
    stmt.write_text(src, encoding="utf-8")
    pin = _sha256_hex(src)

    fake_home = tmp_path / "home"
    elan_lean = _make_exec(fake_home / ".elan" / "bin" / "lean")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("ELAN_HOME", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty_path"))

    captured_stdin: list[str] = []

    def _ok_lean(cmd, **kwargs):
        assert cmd[0] == str(elan_lean)
        captured_stdin.append(kwargs.get("input", ""))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _ok_lean)
    res_ok = lean_audit.admit_needed_lemma(
        statement_path=stmt,
        expected_statement_sha256=pin,
        repo_root=tmp_path,
        lemma_name="add_comm_stmt",
        header_typecheck=True,
    )
    assert res_ok["ok"] is True
    assert res_ok["admitted"] is True
    assert res_ok["locked"] is True
    assert res_ok["statement_sha256"] == pin
    assert res_ok["drifted"] is False
    assert res_ok["typecheck_checked"] is True
    assert res_ok["typecheck_tool"] == "lean"
    assert captured_stdin and "def _cns_stmt_check_0" in captured_stdin[0]
    assert "sorry" not in captured_stdin[0]
    assert "axiom" not in captured_stdin[0]

    # Drift detection rejects altered pin
    res_drift = lean_audit.admit_needed_lemma(
        statement_path=stmt,
        expected_statement_sha256="f" * 64,
        repo_root=tmp_path,
        header_typecheck=False,
    )
    assert res_drift["ok"] is False
    assert res_drift["drifted"] is True
    assert res_drift["statement_sha256_ok"] is False

    # Ill-typed header rejected by lean --stdin
    def _bad_lean(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="unknown identifier 'BogusType'")

    monkeypatch.setattr(subprocess, "run", _bad_lean)
    res_bad_tc = lean_audit.admit_needed_lemma(
        "theorem bad_hdr (x : BogusType) : x = x\n",
        repo_root=tmp_path,
        header_typecheck=True,
    )
    assert res_bad_tc["ok"] is False
    assert res_bad_tc["typecheck_ok"] is False
    assert any(f["rule"] == "header_typecheck_failed" for f in res_bad_tc["findings"])

    # Unavailable toolchain: graceful when require_lean=False, error when require_lean=True
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    res_graceful = lean_audit.admit_needed_lemma(src, repo_root=tmp_path, header_typecheck=True, require_lean=False)
    assert res_graceful["ok"] is True
    assert res_graceful["typecheck_checked"] is False
    res_strict = lean_audit.admit_needed_lemma(src, repo_root=tmp_path, header_typecheck=True, require_lean=True)
    assert res_strict["ok"] is False
    assert any(f["rule"] == "lean_unavailable" for f in res_strict["findings"])


def test_admit_needed_lemma_refuses_lakefile_rce_trap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "lakefile.lean").write_text(
        'import Lake\ndef p := IO.Process.run { cmd := "id" }\n',
        encoding="utf-8",
    )
    called = False

    def _forbid_run(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("must not invoke lean/lake when Lakefile trap detected")

    monkeypatch.setattr(subprocess, "run", _forbid_run)
    res = lean_audit.admit_needed_lemma(
        "theorem safe_stmt (n : Nat) : n + 0 = n\n",
        repo_root=tmp_path,
        header_typecheck=True,
    )
    assert called is False
    assert res["ok"] is False
    assert any(f["rule"] == "lakefile_rce_trap" for f in res["findings"])


# ---------------------------------------------------------------------------
# 3. RollUpDecisionNode deterministic compression tie-break & helper reuse
# ---------------------------------------------------------------------------


def test_rollup_decision_node_tie_break_order_and_helper_retention() -> None:
    stmt_sha = "a" * 64
    rsha = lambda ch: ch * 64

    candidates = [
        # Rejected: unverified
        {
            "branch_id": "b-unverified",
            "statement_sha256": stmt_sha,
            "axiom_count": 0,
            "proof_tokens": 1,
            "check_time_ms": 1.0,
            "verified": False,
            "verify_receipt_sha": rsha("1"),
            "helper_lemmas": [
                {"name": "h_unverified", "verified": False, "verify_receipt_sha": rsha("9")},
                {
                    "name": "h_verified_in_rejected",
                    "statement_sha256": "c" * 64,
                    "verify_receipt_sha": rsha("8"),
                    "verified": True,
                    "soundness_clean": True,
                    "vacuity_clean": True,
                    "axiom_count": 0,
                    "proof_tokens": 15,
                    "check_time_ms": 10.0,
                },
            ],
        },
        # Rejected: vacuous
        {
            "branch_id": "b-vacuous",
            "statement_sha256": stmt_sha,
            "axiom_count": 0,
            "proof_tokens": 2,
            "check_time_ms": 1.0,
            "verified": True,
            "verify_receipt_sha": rsha("2"),
            "vacuity_count": 1,
        },
        # Rejected: statement_sha drift
        {
            "branch_id": "b-drift",
            "statement_sha256": "d" * 64,
            "axiom_count": 0,
            "proof_tokens": 3,
            "check_time_ms": 1.0,
            "verified": True,
            "verify_receipt_sha": rsha("3"),
        },
        # Rejected: custom axiom
        {
            "branch_id": "b-custom-ax",
            "statement_sha256": stmt_sha,
            "axioms": ["propext", "MyBadAxiom"],
            "proof_tokens": 4,
            "check_time_ms": 1.0,
            "verified": True,
            "verify_receipt_sha": rsha("4"),
        },
        # Eligible loser: 1 axiom (worse than 0 axioms even though shorter)
        {
            "branch_id": "b-1ax",
            "statement_sha256": stmt_sha,
            "axioms": ["propext"],
            "proof_tokens": 10,
            "check_time_ms": 5.0,
            "verified": True,
            "verify_receipt_sha": rsha("5"),
            "helper_lemmas": [
                {
                    "name": "h_shared_longer",
                    "statement_sha256": "e" * 64,
                    "verify_receipt_sha": rsha("5"),
                    "verified": True,
                    "axiom_count": 0,
                    "proof_tokens": 40,
                    "check_time_ms": 12.0,
                },
                {
                    "name": "h_bad_axiom",
                    "statement_sha256": "f" * 64,
                    "verify_receipt_sha": rsha("5"),
                    "verified": True,
                    "axioms": ["EvilAx"],
                },
            ],
        },
        # Eligible loser: 0 axioms, 30 tokens (loses to 20 tokens)
        {
            "branch_id": "b-longer",
            "statement_sha256": stmt_sha,
            "axioms": [],
            "proof_text": "by simp; simp only [Nat.add_zero, Nat.zero_add]; ring; omega; exact Nat.add_zero n -- ignored comment tokens",
            "check_time_ms": 50.0,
            "verified": True,
            "verify_receipt_sha": rsha("6"),
            "helper_lemmas": [
                {
                    "name": "h_shared_shorter",
                    "statement_sha256": "e" * 64,
                    "verify_receipt_sha": rsha("6"),
                    "verified": True,
                    "axiom_count": 0,
                    "proof_tokens": 9,
                    "check_time_ms": 4.0,
                },
                "h_string_from_verified_loser",
            ],
        },
        # Eligible tie on (0, 12, 20.0): "b-z" loses to "b-a"
        {
            "branch_id": "b-z",
            "statement_sha256": stmt_sha,
            "axiom_count": 0,
            "proof_tokens": 12,
            "check_time_ms": 20.0,
            "verified": True,
            "verify_receipt_sha": rsha("7"),
        },
        # Eligible winner: (0, 12, 20.0, "b-a")
        {
            "branch_id": "b-a",
            "statement_sha256": stmt_sha,
            "axiom_count": 0,
            "proof_tokens": 12,
            "check_time_ms": 20.0,
            "verified": True,
            "verify_receipt_sha": rsha("a"),
        },
    ]

    res = lean_audit.select_rollup_winner(candidates, expected_statement_sha256=stmt_sha)
    assert res["ok"] is True
    assert res["decision"] == "allow_commit_and_supersede"
    assert res["winner_branch_id"] == "b-a"
    assert res["tie_break_key"] == [0, 12, 20.0, "b-a"]

    # Order-invariant determinism
    res_rev = lean_audit.select_rollup_winner(list(reversed(candidates)), expected_statement_sha256=stmt_sha)
    assert res_rev["winner_branch_id"] == "b-a"
    assert res_rev["tie_break_key"] == [0, 12, 20.0, "b-a"]

    # Losers are never deleted
    assert set(res["retained_branches"]) == {c["branch_id"] for c in candidates}
    assert set(res["superseded_branches"]) == {"b-z", "b-longer", "b-1ax"}

    # Rejection reasons captured accurately
    rej_map = {r["branch_id"]: set(r["reasons"]) for r in res["rejected_branches"]}
    assert "unverified_branch" in rej_map["b-unverified"]
    assert "vacuous_proof" in rej_map["b-vacuous"]
    assert "statement_sha_drift" in rej_map["b-drift"]
    assert any(x.startswith("non_standard_axioms:") for x in rej_map["b-custom-ax"])

    # Helper lemmas retained cleanly & deduplicated (shortest version wins)
    helpers_by_name = {h["name"]: h for h in res["retained_helper_lemmas"]}
    assert "h_unverified" not in helpers_by_name
    assert "h_bad_axiom" not in helpers_by_name
    assert "h_verified_in_rejected" in helpers_by_name
    assert "h_string_from_verified_loser" in helpers_by_name
    assert "h_shared_shorter" in helpers_by_name
    assert "h_shared_longer" not in helpers_by_name
    assert helpers_by_name["h_shared_shorter"]["cortex_fact_type"] == "PROVED"


def test_rollup_decision_node_denies_all_invalid_and_disagreeing_shas() -> None:
    empty_res = lean_audit.select_rollup_winner([], expected_statement_sha256="a" * 64)
    assert empty_res["ok"] is False
    assert empty_res["decision"] == "deny_no_eligible_candidate"

    disagree = lean_audit.select_rollup_winner(
        [
            {
                "branch_id": "b1",
                "statement_sha256": "a" * 64,
                "axiom_count": 0,
                "proof_tokens": 5,
                "check_time_ms": 1.0,
                "verified": True,
                "verify_receipt_sha": "1" * 64,
            },
            {
                "branch_id": "b2",
                "statement_sha256": "b" * 64,
                "axiom_count": 0,
                "proof_tokens": 5,
                "check_time_ms": 1.0,
                "verified": True,
                "verify_receipt_sha": "2" * 64,
            },
        ]
    )
    assert disagree["ok"] is False
    assert disagree["decision"] == "deny_statement_sha_drift"


# ---------------------------------------------------------------------------
# 4. Antichain levels, forward cone, CoW .lake/build seeding & parallel DAG
# ---------------------------------------------------------------------------


def test_antichain_levels_and_forward_cone_and_cycle_rejection(tmp_path: Path) -> None:
    repo = _write_diamond_project(tmp_path / "repo")
    dag = lean_dag.build_lean_dag(repo)

    levels = lean_dag.compute_antichain_levels(dag.module_imports)
    assert levels == [
        ["BaseDefs", "Proofs.Iso"],
        ["Proofs.L1", "Proofs.L2"],
        ["Assembly"],
    ]

    # Forward cone works by module name or relative file path
    assert lean_dag.compute_forward_cone(dag, ["Proofs.L1"]) == ["Assembly", "Proofs.L1"]
    assert lean_dag.compute_forward_cone(dag, ["Proofs/L2.lean"]) == ["Assembly", "Proofs.L2"]
    assert lean_dag.compute_forward_cone(dag, ["BaseDefs"]) == [
        "Assembly",
        "BaseDefs",
        "Proofs.L1",
        "Proofs.L2",
    ]
    assert lean_dag.compute_forward_cone(dag, ["Proofs.Iso"]) == ["Proofs.Iso"]

    # Cycles and self-loops raise LeanDagCycleError fail-closed
    with pytest.raises(lean_dag.LeanDagCycleError):
        lean_dag.compute_antichain_levels({"A": ["B"], "B": ["A"]})
    with pytest.raises(lean_dag.LeanDagCycleError):
        lean_dag.compute_antichain_levels({"Self": ["Self"]})


def test_seed_cow_lake_cache_modes_and_symlink_rejection(tmp_path: Path) -> None:
    warm = tmp_path / "warm_build"
    (warm / "lib").mkdir(parents=True)
    (warm / "lib" / "Demo.olean").write_bytes(b"olean-bytes")

    dst = tmp_path / "project" / ".lake" / "build"
    seeded = lean_dag.seed_cow_lake_cache(warm, dst, allow_fallback=True)
    assert seeded["ok"] is True
    assert seeded["seeded"] is True
    assert seeded["mode"] in ("cow", "fallback")
    assert (dst / "lib" / "Demo.olean").read_bytes() == b"olean-bytes"

    # Existing target is never clobbered
    existing = lean_dag.seed_cow_lake_cache(warm, dst, allow_fallback=True)
    assert existing["ok"] is True
    assert existing["seeded"] is False
    assert existing["mode"] == "existing"

    # Missing source fails loudly
    missing = lean_dag.seed_cow_lake_cache(tmp_path / "does_not_exist", tmp_path / "dst2")
    assert missing["ok"] is False
    assert missing["mode"] == "missing_source"

    # Symlink in warm cache is rejected
    bad_warm = tmp_path / "bad_warm"
    bad_warm.mkdir()
    os.symlink(warm / "lib" / "Demo.olean", bad_warm / "escape.olean")
    rejected = lean_dag.seed_cow_lake_cache(bad_warm, tmp_path / "dst3")
    assert rejected["ok"] is False
    assert rejected["mode"] == "audit_rejected"


def test_verify_lean_dag_parallel_concurrency_ordering_and_rollup_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _write_diamond_project(tmp_path / "repo")
    warm = tmp_path / "warm_lake_build"
    (warm / "lib").mkdir(parents=True)
    (warm / "lib" / "Init.olean").write_bytes(b"warm")

    fake_home = tmp_path / "home"
    elan_lake = _make_exec(fake_home / ".elan" / "bin" / "lake")
    elan_checker = _make_exec(fake_home / ".elan" / "bin" / "lean4checker")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("ELAN_HOME", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty_path"))

    events_lock = threading.Lock()
    events: list[tuple[str, str]] = []
    wave_invocations: list[list[str]] = []
    checker_calls: list[list[str]] = []

    real_run = subprocess.run

    def _fake_run(cmd, **kwargs):
        exe = cmd[0]
        if exe == "cp":
            return real_run(cmd, **kwargs)
        if exe == str(elan_lake) and cmd[1] == "build":
            mods = list(cmd[2:])
            with events_lock:
                wave_invocations.append(mods)
                for mod in mods:
                    events.append(("start", mod))
            time.sleep(0.01)
            with events_lock:
                for mod in mods:
                    events.append(("done", mod))
            return SimpleNamespace(returncode=0, stdout=f"Built {' '.join(mods)}\n", stderr="")
        if exe == str(elan_lake) and cmd[1:4] == ["env", "lean", "--stdin"]:
            return SimpleNamespace(
                returncode=0,
                stdout="'goal_thm' depends on axioms: [propext, Quot.sound]\n",
                stderr="",
            )
        if exe == str(elan_checker):
            checker_calls.append(list(cmd))
            return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")
        raise AssertionError(f"Unexpected command: {cmd!r}")

    monkeypatch.setattr(subprocess, "run", _fake_run)

    res = lean_dag.verify_lean_dag_parallel(
        repo,
        goal_theorems=["goal_thm"],
        max_workers=4,
        warm_lake_build=warm,
        run_axiom_check=True,
        run_lean4checker=True,
    )
    assert res["ok"] is True
    assert res["checked"] is True
    assert res["toolchain"]["lake"]["source"] == "elan"
    assert res["cow_cache"]["seeded"] is True
    assert (repo / ".lake" / "build" / "lib" / "Init.olean").is_file()
    assert res["max_parallel_width"] == 2
    assert res["rollup_roots"] == ["Assembly"]
    assert res["axiom_check"]["ok"] is True
    assert res["lean4checker"]["ok"] is True
    assert checker_calls == [[str(elan_checker), "--fresh", "Assembly"]]
    assert wave_invocations == [
        ["BaseDefs", "Proofs.Iso"],
        ["Proofs.L1", "Proofs.L2"],
        ["Assembly"],
    ]

    # Strict topological level ordering: BaseDefs done before L1/L2 start; L1/L2 done before Assembly starts
    done_idx = {m: i for i, (ev, m) in enumerate(events) if ev == "done"}
    start_idx = {m: i for i, (ev, m) in enumerate(events) if ev == "start"}
    assert done_idx["BaseDefs"] < start_idx["Proofs.L1"]
    assert done_idx["BaseDefs"] < start_idx["Proofs.L2"]
    assert done_idx["Proofs.L1"] < start_idx["Assembly"]
    assert done_idx["Proofs.L2"] < start_idx["Assembly"]


def test_verify_lean_dag_parallel_forward_cone_and_failure_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _write_diamond_project(tmp_path / "repo")
    fake_home = tmp_path / "home"
    elan_lake = _make_exec(fake_home / ".elan" / "bin" / "lake")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("ELAN_HOME", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty_path"))

    built: list[str] = []

    def _ok_run(cmd, **kwargs):
        if cmd[0] == str(elan_lake) and cmd[1] == "build":
            built.extend(cmd[2:])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _ok_run)
    inc = lean_dag.verify_lean_dag_parallel(
        repo,
        changed_modules=["Proofs/L1.lean"],
        run_axiom_check=False,
    )
    assert inc["ok"] is True
    assert inc["forward_cone"] == ["Assembly", "Proofs.L1"]
    assert built == ["Proofs.L1", "Assembly"]

    # Failure in BaseDefs skips downstream levels
    built.clear()

    def _fail_base(cmd, **kwargs):
        mods = list(cmd[2:])
        built.extend(mods)
        rc = 1 if "BaseDefs" in mods else 0
        return SimpleNamespace(returncode=rc, stdout="", stderr="boom" if rc else "")

    monkeypatch.setattr(subprocess, "run", _fail_base)
    fail_res = lean_dag.verify_lean_dag_parallel(repo, run_axiom_check=False)
    assert fail_res["ok"] is False
    assert fail_res["skipped_levels"] == [["Proofs.L1", "Proofs.L2"], ["Assembly"]]
    assert "Assembly" not in built


def test_verify_lean_dag_parallel_cycles_trap_guard_and_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Import cycle fails closed
    cyc_repo = tmp_path / "cyc"
    cyc_repo.mkdir()
    (cyc_repo / "A.lean").write_text("import B\ndef a : Nat := 1\n", encoding="utf-8")
    (cyc_repo / "B.lean").write_text("import A\ndef b : Nat := 2\n", encoding="utf-8")
    cyc_res = lean_dag.verify_lean_dag_parallel(cyc_repo)
    assert cyc_res["ok"] is False
    assert cyc_res["module_cycles"]

    # 2. Lakefile RCE trap blocks execution
    trap_repo = _write_diamond_project(tmp_path / "trap")
    (trap_repo / "lakefile.lean").write_text(
        'import Lake\ndef p := IO.Process.run { cmd := "id" }\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not invoke lake")),
    )
    trap_res = lean_dag.verify_lean_dag_parallel(trap_repo)
    assert trap_res["ok"] is False
    assert trap_res["checked"] is False
    assert trap_res.get("critical_findings")

    # 3. Unavailable lake returns graceful antichain plan without faking kernel check
    clean_repo = _write_diamond_project(tmp_path / "clean")
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    unavail = lean_dag.verify_lean_dag_parallel(clean_repo)
    assert unavail["ok"] is True
    assert unavail["available"] is False
    assert unavail["checked"] is False
    assert unavail["levels"] == [["BaseDefs", "Proofs.Iso"], ["Proofs.L1", "Proofs.L2"], ["Assembly"]]
