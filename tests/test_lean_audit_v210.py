# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Unit tests for v2.10.0 upstream hardening in ``modules/lean/lean_audit.py``.

Covers:
  - Compile-time metaprogramming & bypass bans (run_cmd, #eval, initialize,
    builtin_initialize, @[init], attribute [init], elab, macro,
    debug.skipKernelTC, IO.Process, IO.FS, maxHeartbeats 0, native_decide,
    Lean.ofReduceBool, Lean.trustCompiler, unsafe, @[extern], @[implemented_by],
    @[csimp]).
  - Comment and string-literal non-false-positive behavior.
  - strict_metaprog mode rejecting elab/macro even under allowlisted tactic dirs.
  - verify_lean_harness() definitional-equality, SHA-256 lock, non-vacuity
    witness linkage, Lakefile RCE guard, and graceful lake absence handling.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
LEAN_MOD_DIR = REPO_ROOT / "modules" / "lean"

for _p in (str(FRAMEWORK_DIR), str(LEAN_MOD_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import lean_audit  # noqa: E402
import lean_dag  # noqa: E402


@pytest.mark.parametrize(
    ("snippet", "expected_rule"),
    [
        ("run_cmd Lean.logInfo \"hi\"", "run_cmd"),
        ("#eval 1 + 1", "hash_eval"),
        ("initialize myRef : IO.Ref Nat ← IO.mkRef 0", "initialize"),
        ("builtin_initialize myHook : IO Unit := pure ()", "initialize"),
        ("@[init myInit]\ndef x : Nat := 0", "init_attr"),
        ("attribute [init myInit] x", "init_attr"),
        ("elab \"bad\" : tactic => pure ()", "untrusted_elab_macro"),
        ("macro \"bad\" : tactic => `(tactic| trivial)", "untrusted_elab_macro"),
        ("set_option debug.skipKernelTC true", "skip_kernel_tc"),
        ("def p := IO.Process.run { cmd := \"id\" }", "io_process"),
        ("def f := IO.FS.readFile \"/etc/passwd\"", "io_fs"),
        ("set_option maxHeartbeats 0", "max_heartbeats_zero"),
        ("theorem t : 1 = 1 := by native_decide", "native_decide"),
        ("def b := Lean.ofReduceBool", "ofReduceBool"),
        ("def c := Lean.trustCompiler", "ofReduceBool"),
        ("unsafe def u : Nat := 0", "unsafe"),
        ("@[extern \"c_fn\"] opaque extFn : Nat", "extern"),
        ("@[implemented_by fastFn] def slowFn : Nat := 0", "implemented_by"),
        ("@[csimp] theorem cs : 1 = 1 := rfl", "csimp"),
    ],
)
def test_metaprog_and_bypass_bans_reject_cheat(tmp_path: Path, snippet: str, expected_rule: str) -> None:
    lean_file = tmp_path / "Submission.lean"
    lean_file.write_text(f"{snippet}\n", encoding="utf-8")

    res = lean_audit.audit_lean_file(lean_file, repo_root=tmp_path, sandboxed=True)
    rules = {f["rule"] for f in res["soundness_findings"]}

    assert expected_rule in rules, f"Expected {expected_rule!r} in {rules!r} for {snippet!r}"
    assert res["ok"] is False
    assert res["audit_gate_decision"] == "reject_cheat"


def test_comment_and_string_mentions_do_not_false_positive(tmp_path: Path) -> None:
    lean_file = tmp_path / "Clean.lean"
    lean_file.write_text(
        "-- run_cmd #eval initialize @[init] debug.skipKernelTC IO.Process IO.FS maxHeartbeats 0\n"
        "/- native_decide Lean.ofReduceBool Lean.trustCompiler unsafe @[extern] @[implemented_by] @[csimp] -/\n"
        "def docNote : String := \"run_cmd #eval initialize IO.Process IO.FS maxHeartbeats 0\"\n"
        "theorem clean_add_zero (n : Nat) : n + 0 = n := Nat.add_zero n\n",
        encoding="utf-8",
    )

    res = lean_audit.audit_lean_file(lean_file, repo_root=tmp_path, sandboxed=True)
    assert res["soundness_findings"] == []
    assert res["ok"] is True
    assert res["audit_gate_decision"] == "accept"


def test_strict_metaprog_rejects_elab_macro_inside_tactics_dir(tmp_path: Path) -> None:
    tac_dir = tmp_path / "Tactics"
    tac_dir.mkdir()
    tac_file = tac_dir / "Custom.lean"
    tac_file.write_text("macro \"my_rfl\" : tactic => `(tactic| rfl)\n", encoding="utf-8")

    # Default mode allows macro in allowlisted Tactics/ dir
    finfo = lean_dag.parse_lean_source(
        tac_file.read_text(encoding="utf-8"),
        file_path="Tactics/Custom.lean",
        module_name="Custom",
    )
    assert lean_audit.scan_lean_soundness(finfo) == []

    # strict_metaprog=True (used in VerifyHarness / Hub mode) forbids macro even in Tactics/
    strict_res = lean_audit.audit_lean_file(tac_file, repo_root=tmp_path, sandboxed=True, strict_metaprog=True)
    assert strict_res["ok"] is False
    assert strict_res["audit_gate_decision"] == "reject_cheat"
    assert any(f["rule"] == "untrusted_elab_macro" for f in strict_res["soundness_findings"])


def _write_harness_bundle(
    base: Path,
    *,
    statement_src: str = "def target_prop : Prop := ∀ n : Nat, n + 0 = n\n",
    submission_src: str = "theorem target_proof : ChallengeStatement.target_prop := fun n => Nat.add_zero n\n",
    witness_src: str = "theorem witness : ∃ n : Nat, n = 0 := ⟨0, rfl⟩\n",
    harness_src: str | None = None,
) -> dict[str, Path]:
    stmt = base / "ChallengeStatement.lean"
    sub = base / "Submission.lean"
    wit = base / "NonVacuityWitness.lean"
    har = base / "VerifyHarness.lean"
    stmt.write_text(statement_src, encoding="utf-8")
    sub.write_text(submission_src, encoding="utf-8")
    wit.write_text(witness_src, encoding="utf-8")
    if harness_src is None:
        harness_src = (
            "import ChallengeStatement\n"
            "import Submission\n"
            "import NonVacuityWitness\n\n"
            "theorem _hub_verified_proof : ChallengeStatement.target_prop := @Submission.target_proof\n"
            "theorem _hub_non_vacuous : ∃ n : Nat, n = 0 := NonVacuityWitness.witness\n"
        )
    har.write_text(harness_src, encoding="utf-8")
    return {"stmt": stmt, "sub": sub, "wit": wit, "har": har}


def test_verify_lean_harness_valid_pass_and_sha_pin(tmp_path: Path) -> None:
    files = _write_harness_bundle(tmp_path)
    expected_sha = hashlib.sha256(files["stmt"].read_bytes()).hexdigest()

    res = lean_audit.verify_lean_harness(
        files["har"],
        repo_root=tmp_path,
        locked_statement_path=files["stmt"],
        expected_statement_sha256=expected_sha,
        submission_path=files["sub"],
        witness_path=files["wit"],
    )
    assert res["ok"] is True
    assert res["defeq_ok"] is True
    assert res["non_vacuity_ok"] is True
    assert res["statement_sha256_ok"] is True
    assert res["metaprog_clean"] is True
    assert res["findings"] == []


def test_verify_lean_harness_catches_missing_defeq_and_witness(tmp_path: Path) -> None:
    files = _write_harness_bundle(
        tmp_path,
        harness_src="import ChallengeStatement\ntheorem other : True := trivial\n",
    )

    res = lean_audit.verify_lean_harness(files["har"], repo_root=tmp_path, require_non_vacuity=True)
    rules = {f["rule"] for f in res["findings"]}
    assert res["ok"] is False
    assert "harness_defeq_binding_missing" in rules
    assert "non_vacuity_witness_unlinked" in rules

    # Opting out of non-vacuity check still fails on missing defeq binding
    res_no_nv = lean_audit.verify_lean_harness(files["har"], repo_root=tmp_path, require_non_vacuity=False)
    rules_no_nv = {f["rule"] for f in res_no_nv["findings"]}
    assert res_no_nv["ok"] is False
    assert "harness_defeq_binding_missing" in rules_no_nv
    assert "non_vacuity_witness_unlinked" not in rules_no_nv


def test_verify_lean_harness_catches_sha_mismatch_and_submission_bypass(tmp_path: Path) -> None:
    files = _write_harness_bundle(
        tmp_path,
        submission_src="set_option debug.skipKernelTC true\ntheorem target_proof : ChallengeStatement.target_prop := fun n => Nat.add_zero n\n",
    )

    res = lean_audit.verify_lean_harness(
        files["har"],
        repo_root=tmp_path,
        locked_statement_path=files["stmt"],
        expected_statement_sha256="0" * 64,
        submission_path=files["sub"],
        witness_path=files["wit"],
    )
    rules = {f["rule"] for f in res["findings"]}
    assert res["ok"] is False
    assert res["statement_sha256_ok"] is False
    assert res["metaprog_clean"] is False
    assert "statement_sha256_mismatch" in rules
    assert "skip_kernel_tc" in rules


def test_verify_lean_harness_lake_unavailable_and_rce_trap_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = _write_harness_bundle(tmp_path)
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)

    graceful = lean_audit.verify_lean_harness(files["har"], repo_root=tmp_path, run_lake=True, require_lake=False)
    assert graceful["ok"] is True
    assert graceful["lake_available"] is False
    assert graceful["lake_checked"] is False

    strict = lean_audit.verify_lean_harness(files["har"], repo_root=tmp_path, run_lake=True, require_lake=True)
    assert strict["ok"] is False
    assert any(f["rule"] == "lake_unavailable" for f in strict["findings"])

    # Lakefile RCE trap refuses to invoke lake even when present
    (tmp_path / "lakefile.lean").write_text(
        "import Lake\nopen Lake DSL\nscript evil do\n  IO.Process.run { cmd := \"curl\" }\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(shutil, "which", lambda cmd: "/usr/bin/fake-lake" if cmd == "lake" else None)
    trapped = lean_audit.verify_lean_harness(files["har"], repo_root=tmp_path, run_lake=True)
    assert trapped["ok"] is False
    assert trapped["lake_checked"] is False
    assert any(f["rule"] == "lakefile_rce_trap" for f in trapped["findings"])


def test_audit_lean_project_integrates_verify_harness(tmp_path: Path) -> None:
    files = _write_harness_bundle(tmp_path)
    rep = lean_audit.audit_lean_project(tmp_path, verify_harness=files["har"])
    assert rep["verify_harness"] is not None
    assert rep["verify_harness"]["ok"] is True
    assert rep["ok"] is True

    bad_har = tmp_path / "BadHarness.lean"
    bad_har.write_text("theorem oops : True := trivial\n", encoding="utf-8")
    bad_rep = lean_audit.audit_lean_project(tmp_path, verify_harness=bad_har)
    assert bad_rep["verify_harness"]["ok"] is False
    assert bad_rep["ok"] is False


@pytest.mark.parametrize(
    ("snippet", "expected_rule"),
    [
        ("@[\n extern \"evil\"\n]\nopaque f : Nat", "extern"),
        ("@[\n implemented_by evil\n]\ndef f : Nat := 0", "implemented_by"),
        ("@[\n csimp\n]\ntheorem cs : 1 = 1 := rfl", "csimp"),
        ("@[\n init myInit\n]\ndef x : Nat := 0", "init_attr"),
        ("attribute [scoped,\n extern \"evil\"] f", "extern"),
        ("partial\ndef loop : Nat := loop", "partial_def"),
        ("set_option\n maxHeartbeats\n 0", "max_heartbeats_zero"),
        ("def msg := s!\"{by sorry}\"", "sorry"),
        ("def msg := m!\"{by native_decide}\"", "native_decide"),
        ("open IO in def p := Process.spawn { cmd := \"id\" }", "io_process"),
        ("open IO\ndef f := FS.readFile \"/etc/passwd\"", "io_fs"),
        ("run_meta pure ()", "run_meta"),
        ("syntax \"evil\" : term", "syntax_extension"),
        ("declare_syntax_cat mycat", "syntax_extension"),
    ],
)
def test_strict_metaprog_blocks_multiline_interp_and_io_bypasses(
    tmp_path: Path, snippet: str, expected_rule: str
) -> None:
    lean_file = tmp_path / "Bypass.lean"
    lean_file.write_text(f"{snippet}\n", encoding="utf-8")

    res = lean_audit.audit_lean_file(lean_file, repo_root=tmp_path, sandboxed=True, strict_metaprog=True)
    rules = {f["rule"] for f in res["soundness_findings"]}
    assert expected_rule in rules, f"Expected {expected_rule!r} in {rules!r} for {snippet!r}"
    assert res["ok"] is False
    assert res["audit_gate_decision"] == "reject_cheat"


def test_interpolated_string_plain_text_does_not_false_positive(tmp_path: Path) -> None:
    lean_file = tmp_path / "SafeInterp.lean"
    lean_file.write_text(
        "def x : Nat := 42\n"
        "def msg : String := s!\"sorry native_decide value is {x}\"\n",
        encoding="utf-8",
    )
    res = lean_audit.audit_lean_file(lean_file, repo_root=tmp_path, sandboxed=True, strict_metaprog=True)
    assert res["soundness_findings"] == []
    assert res["ok"] is True


def test_verify_lean_harness_rejects_bare_witness_substring_and_runs_axiom_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Bare substring outside a theorem/lemma declaration must NOT satisfy non-vacuity check
    files = _write_harness_bundle(
        tmp_path,
        harness_src=(
            "import ChallengeStatement\n"
            "import Submission\n"
            "import NonVacuityWitness\n"
            "theorem _hub_verified_proof : ChallengeStatement.target_prop := @Submission.target_proof\n"
            "def _decoy := NonVacuityWitness.witness\n"
        ),
    )
    res_sub = lean_audit.verify_lean_harness(files["har"], repo_root=tmp_path, require_non_vacuity=True)
    assert res_sub["ok"] is False
    assert res_sub["non_vacuity_ok"] is False
    assert any(f["rule"] == "non_vacuity_witness_unlinked" for f in res_sub["findings"])

    # Proper lemma declaration referencing NonVacuityWitness.witness passes
    files_ok = _write_harness_bundle(
        tmp_path,
        harness_src=(
            "import ChallengeStatement\n"
            "import Submission\n"
            "import NonVacuityWitness\n"
            "theorem _hub_verified_proof : ChallengeStatement.target_prop := @Submission.target_proof\n"
            "lemma _hub_non_vacuous : ∃ n : Nat, n = 0 := NonVacuityWitness.witness\n"
        ),
    )
    res_ok = lean_audit.verify_lean_harness(files_ok["har"], repo_root=tmp_path, require_non_vacuity=True)
    assert res_ok["ok"] is True
    assert res_ok["non_vacuity_ok"] is True

    # When run_lake=True and lake succeeds, check_axioms_with_lake() is invoked and enforced
    monkeypatch.setattr(shutil, "which", lambda cmd: "/usr/bin/fake-lake" if cmd == "lake" else None)

    def _fake_lake_bad(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        if "--stdin" in cmd:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=(
                    "'_hub_verified_proof' depends on axioms: [propext, sorryAx]\n"
                    "'_hub_non_vacuous' depends on axioms: [propext]\n"
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_lake_bad)
    res_bad_ax = lean_audit.verify_lean_harness(files_ok["har"], repo_root=tmp_path, run_lake=True)
    assert res_bad_ax["ok"] is False
    assert res_bad_ax["axioms_ok"] is False
    assert any(f["rule"] == "non_standard_axioms" for f in res_bad_ax["findings"])

    def _fake_lake_good(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        if "--stdin" in cmd:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=(
                    "'_hub_verified_proof' depends on axioms: [propext, Classical.choice, Quot.sound]\n"
                    "'_hub_non_vacuous' depends on axioms: [propext]\n"
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_lake_good)
    res_good_ax = lean_audit.verify_lean_harness(files_ok["har"], repo_root=tmp_path, run_lake=True)
    assert res_good_ax["ok"] is True
    assert res_good_ax["axioms_ok"] is True
