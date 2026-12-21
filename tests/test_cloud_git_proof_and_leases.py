"""Tests for EPIC_059_CLD S1-04: Squash/Rebase v2 receipt equivalence, remote lease fencing,
4h cloud lease TTL / dead-VM inspection, and cloud provider Writer != Auditor attribution.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_llm_router  # noqa: E402
import cns_orchestrator  # noqa: E402
import cns_proof  # noqa: E402
import cns_remote_leases  # noqa: E402
import epic as epic_mod  # noqa: E402


def _git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
        )
    return proc.stdout.strip()


def _init_epic_repo(
    tmp_path: Path,
    name: str,
    *,
    epic_name: str = "EPIC_059_CLD",
    extra_config: str = "",
) -> tuple[Path, Path]:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@swarmcns.local")
    _git(repo, "config", "user.name", "Test Agent")

    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        f"repo_id: {name}\n"
        "pr_proof:\n"
        "  strict_scope: false\n"
        "  require_head_match: true\n"
        + extra_config,
        encoding="utf-8",
    )
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "a.py").write_text("VALUE = 0\n", encoding="utf-8")
    (repo / "src" / "b.py").write_text("VALUE = 0\n", encoding="utf-8")

    ep_dir = repo / "specs" / epic_name
    (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_dir / "evidence").mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        f"---\nid: {epic_name}\ntitle: Test Epic\nstatus: in_progress\n---\n\n# {epic_name}\n",
        encoding="utf-8",
    )
    (ep_dir / "_cns" / "STATE.md").write_text("# State\n", encoding="utf-8")

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return repo, ep_dir


def _write_card(
    ep_dir: Path,
    card_id: str,
    *,
    status: str = "todo",
    owns_paths: list[str] | None = None,
    evidence: list[str] | None = None,
    evidence_hashes: dict[str, str] | None = None,
    claim_intent_token: str | None = None,
    agent: str = "cloud-vm-1",
    writer_tool: str = "codex-cloud",
    writer_model: str = "gpt-5",
) -> Path:
    owns = owns_paths or ["src/b.py"]
    lines = [
        "---",
        f"id: {card_id}",
        f'title: "Task {card_id}"',
        "kind: task",
        "severity: P1",
        "stage: S1",
        "gate: G1",
        f"status: {status}",
        f"agent: {agent}",
        f"writer_tool: {writer_tool}",
        f"writer_model: {writer_model}",
        f"owns_paths: {json.dumps(owns)}",
    ]
    if claim_intent_token is not None:
        lines.append(f'claim_intent_token: "{claim_intent_token}"')
    if evidence is not None:
        lines.append(f"evidence: {json.dumps(evidence)}")
    else:
        lines.append("evidence: []")
    if evidence_hashes:
        lines.append("evidence_hashes:")
        for k, v in evidence_hashes.items():
            lines.append(f'  "{k}": "{v}"')
    lines.extend([
        "---",
        "",
        f"# {card_id}",
        "",
        "## Acceptance",
        "- [x] Works cleanly.",
        "",
        "## Remaining",
        "none",
        "",
        "## History",
        f"- 2026-12-20 — {agent} worked on {card_id}.",
        "",
    ])
    card_path = ep_dir / "_cns" / "work" / f"{card_id}.md"
    card_path.write_text("\n".join(lines), encoding="utf-8")
    return card_path


def _write_v2_receipt(
    repo: Path,
    ep_dir: Path,
    card_id: str,
    *,
    epic_name: str = "EPIC_059_CLD",
    git_head: str,
    owns_paths: list[str],
    owned_sha256: str | None = None,
    include_owned_sha: bool = True,
    receipt_filename: str | None = None,
    agent: str = "cloud-vm-1",
    note: str = "",
) -> tuple[str, Path, str]:
    rel_name = receipt_filename or f"verify-{card_id}.log"
    rec_path = ep_dir / "evidence" / rel_name
    rec_path.parent.mkdir(parents=True, exist_ok=True)
    ep_rel = ep_dir.relative_to(repo).as_posix()
    if owned_sha256 is None and include_owned_sha:
        owned_sha256 = cns_proof.compute_owned_files_sha256(
            repo,
            owns_paths,
            epic_rel_dir=ep_rel,
            card_id=card_id,
        )
    lines = [
        "SwarmCNS Verification Receipt (v2.7.0)",
        "Receipt Schema: v2",
        f"Card: {card_id}",
        f"Epic: {epic_name}",
        f"Agent: {agent}",
        f"Git HEAD: {git_head}",
    ]
    if include_owned_sha and owned_sha256:
        lines.append(f"Owned Files SHA-256: {owned_sha256}")
    lines.extend([
        "Command: pytest -q",
        "Status: PASS",
        "Exit Code: 0",
        "Finished (UTC): 2026-12-20T23:55:00Z",
        "Duration (s): 0.42",
    ])
    if note:
        lines.append(f"Note: {note}")
    rec_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rec_sha = epic_mod.hash_evidence_target(rec_path)
    return f"evidence/{rel_name}", rec_path, rec_sha


def _init_remote_and_clone(tmp_path: Path, name: str) -> tuple[Path, Path, Path]:
    bare = tmp_path / f"{name}.git"
    bare.mkdir(parents=True, exist_ok=True)
    _git(bare, "init", "--bare", "-b", "main")
    repo, ep_dir = _init_epic_repo(
        tmp_path,
        name,
        extra_config=(
            "leases:\n"
            "  remote_enabled: true\n"
            "  require_remote_lease: false\n"
            "  remote: origin\n"
        ),
    )
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "push", "-u", "origin", "main")
    return bare, repo, ep_dir


# ---------------------------------------------------------------------------
# 1. Pure Gate Signature Unchanged & Squash/Rebase v2 Receipt Equivalence
# ---------------------------------------------------------------------------


def test_evaluate_pr_proof_gate_signature_unchanged_8_booleans() -> None:
    sig = inspect.signature(cns_proof.evaluate_pr_proof_gate)
    params = list(sig.parameters.keys())
    assert params == [
        "has_linked_cards",
        "all_cards_done",
        "receipts_valid_and_fresh",
        "protected_outside_owns",
        "non_protected_creep",
        "strict_scope",
        "require_cross_model",
        "cross_model_distinct",
    ]
    assert len(params) == 8


def test_parallel_cloud_prs_squash_merge_1commit_onto_advanced_main(tmp_path: Path) -> None:
    repo, ep_dir = _init_epic_repo(tmp_path, "squash_1commit")
    _write_card(ep_dir, "S1-01", status="todo", owns_paths=["src/a.py"])
    _write_card(ep_dir, "S1-02", status="todo", owns_paths=["src/b.py"])
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed cards")
    m0 = _git(repo, "rev-parse", "HEAD")

    # PR #1 branches from M0 and merges to main -> M1
    _git(repo, "checkout", "-b", "cns/cloud/S1-01-e1", m0)
    (repo / "src" / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
    ev1, _, sha1 = _write_v2_receipt(repo, ep_dir, "S1-01", git_head=m0, owns_paths=["src/a.py"])
    _write_card(ep_dir, "S1-01", status="done", owns_paths=["src/a.py"], evidence=[ev1], evidence_hashes={ev1: sha1})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "[EPIC_059_CLD/S1-01] implement a")
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--squash", "cns/cloud/S1-01-e1")
    _git(repo, "commit", "-m", "[EPIC_059_CLD/S1-01] squash PR 1")
    m1 = _git(repo, "rev-parse", "HEAD")

    # PR #2 branched from M0 in parallel, verified at M0 (v2 receipt)
    _git(repo, "checkout", "-b", "cns/cloud/S1-02-e1", m0)
    (repo / "src" / "b.py").write_text("VALUE = 2\n", encoding="utf-8")
    ev2, _, sha2 = _write_v2_receipt(repo, ep_dir, "S1-02", git_head=m0, owns_paths=["src/b.py"])
    _write_card(ep_dir, "S1-02", status="done", owns_paths=["src/b.py"], evidence=[ev2], evidence_hashes={ev2: sha2})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "[EPIC_059_CLD/S1-02] implement b")

    # Squash-merge PR #2 onto advanced M1 -> M2 (parent is M1 != M0!)
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--squash", "cns/cloud/S1-02-e1")
    _git(repo, "commit", "-m", "[EPIC_059_CLD/S1-02] squash PR 2")
    m2 = _git(repo, "rev-parse", "HEAD")

    res = cns_proof.run_pr_proof_check(
        repo,
        base=m1,
        head=m2,
        card_ids=["S1-02"],
        strict=True,
    )
    assert res["passed"] is True, res
    assert res["verdict"] == "pass_verified", res
    assert res["exit_code"] == 0
    assert res["cards"][0]["head_drifted"] is False


def test_parallel_cloud_prs_squash_merge_multicommit_and_gc_sha(tmp_path: Path) -> None:
    repo, ep_dir = _init_epic_repo(tmp_path, "squash_multi")
    _write_card(ep_dir, "S1-02", status="todo", owns_paths=["src/b.py"])
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed card")
    m0 = _git(repo, "rev-parse", "HEAD")

    # Advance main with PR #1
    (repo / "src" / "a.py").write_text("VALUE = 10\n", encoding="utf-8")
    _git(repo, "add", "src/a.py")
    _git(repo, "commit", "-m", "PR 1 merged")
    m1 = _git(repo, "rev-parse", "HEAD")

    # Multi-commit PR #2 from M0: B1 edits b.py, B2 verifies against B1 and commits receipt
    _git(repo, "checkout", "-b", "cns/cloud/S1-02-e1", m0)
    (repo / "src" / "b.py").write_text("VALUE = 20\n", encoding="utf-8")
    _git(repo, "add", "src/b.py")
    _git(repo, "commit", "-m", "B1 edit b")
    b1 = _git(repo, "rev-parse", "HEAD")
    ev2, _, sha2 = _write_v2_receipt(repo, ep_dir, "S1-02", git_head=b1, owns_paths=["src/b.py"])
    _write_card(ep_dir, "S1-02", status="done", owns_paths=["src/b.py"], evidence=[ev2], evidence_hashes={ev2: sha2})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "B2 add receipt")

    _git(repo, "checkout", "main")
    _git(repo, "merge", "--squash", "cns/cloud/S1-02-e1")
    _git(repo, "commit", "-m", "[EPIC_059_CLD/S1-02] squash multi-commit PR 2")
    m2 = _git(repo, "rev-parse", "HEAD")

    res = cns_proof.run_pr_proof_check(repo, base=m1, head=m2, card_ids=["S1-02"], strict=True)
    assert res["passed"] is True, res
    assert res["verdict"] == "pass_verified"
    assert res["cards"][0]["head_drifted"] is False

    # Even if the pre-squash branch SHA was garbage-collected (unresolvable hex SHA),
    # strict 3-way v2 receipt equivalence still passes when all 3 invariants hold.
    fake_gc_sha = "a" * 40
    rec_rel = "specs/EPIC_059_CLD/evidence/verify-S1-02.log"
    owned_sha = cns_proof.compute_owned_files_sha256(
        repo, ["src/b.py"], git_rev=m2, epic_rel_dir="specs/EPIC_059_CLD", card_id="S1-02"
    )
    drifted, dfiles, reason = cns_proof._check_git_head_drift(
        repo,
        fake_gc_sha,
        m2,
        ["src/b.py"],
        ["src/b.py", rec_rel],
        receipt_relpath=rec_rel,
        receipt_owned_sha256=owned_sha,
        epic_rel_dir="specs/EPIC_059_CLD",
        card_id="S1-02",
    )
    assert drifted is False, (dfiles, reason)


def test_parallel_cloud_prs_rebase_merge_1commit_and_multicommit(tmp_path: Path) -> None:
    repo, ep_dir = _init_epic_repo(tmp_path, "rebase_merge")
    _write_card(ep_dir, "S1-02", status="todo", owns_paths=["src/b.py"])
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed card")
    m0 = _git(repo, "rev-parse", "HEAD")

    # Advance main with PR #1
    (repo / "src" / "a.py").write_text("VALUE = 100\n", encoding="utf-8")
    _git(repo, "add", "src/a.py")
    _git(repo, "commit", "-m", "PR 1 merged")
    m1 = _git(repo, "rev-parse", "HEAD")

    # Multi-commit PR #2: B1 edits b.py, B2 adds receipt referencing B1, B3 touches unrelated doc
    _git(repo, "checkout", "-b", "cns/cloud/S1-02-e1", m0)
    (repo / "src" / "b.py").write_text("VALUE = 200\n", encoding="utf-8")
    _git(repo, "add", "src/b.py")
    _git(repo, "commit", "-m", "B1 edit b")
    b1 = _git(repo, "rev-parse", "HEAD")
    ev2, _, sha2 = _write_v2_receipt(repo, ep_dir, "S1-02", git_head=b1, owns_paths=["src/b.py"])
    _write_card(ep_dir, "S1-02", status="done", owns_paths=["src/b.py"], evidence=[ev2], evidence_hashes={ev2: sha2})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "B2 add receipt")
    (repo / "NOTES.md").write_text("non-owned note\n", encoding="utf-8")
    _git(repo, "add", "NOTES.md")
    _git(repo, "commit", "-m", "B3 unrelated note")

    # Rebase onto advanced M1 (B1's SHA is rewritten to R1 != B1, B1 is not an ancestor of HEAD!)
    _git(repo, "rebase", m1)
    r_head = _git(repo, "rev-parse", "HEAD")

    res = cns_proof.run_pr_proof_check(repo, base=m1, head=r_head, card_ids=["S1-02"], strict=True)
    assert res["passed"] is True, res
    assert res["verdict"] == "pass_with_scope_warning"  # NOTES.md unowned, strict_scope=false
    assert res["cards"][0]["head_drifted"] is False

    # 1-commit rebase onto M1
    _git(repo, "checkout", "-b", "cns/cloud/S1-03-e1", m0)
    _write_card(ep_dir, "S1-03", status="todo", owns_paths=["src/c.py"])
    (repo / "src" / "c.py").write_text("C = 1\n", encoding="utf-8")
    ev3, _, sha3 = _write_v2_receipt(repo, ep_dir, "S1-03", git_head=m0, owns_paths=["src/c.py"])
    _write_card(ep_dir, "S1-03", status="done", owns_paths=["src/c.py"], evidence=[ev3], evidence_hashes={ev3: sha3})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "[EPIC_059_CLD/S1-03] 1-commit PR")
    _git(repo, "rebase", m1)
    r1_head = _git(repo, "rev-parse", "HEAD")

    res3 = cns_proof.run_pr_proof_check(repo, base=m1, head=r1_head, card_ids=["S1-03"], strict=True)
    assert res3["passed"] is True, res3
    assert res3["verdict"] == "pass_verified"
    assert res3["cards"][0]["head_drifted"] is False


def test_squash_rebase_tamper_post_verify_edit_and_revert_fail_closed(tmp_path: Path) -> None:
    repo, ep_dir = _init_epic_repo(tmp_path, "tamper_fail")
    _write_card(ep_dir, "S1-02", status="todo", owns_paths=["src/b.py"])
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed card")
    m0 = _git(repo, "rev-parse", "HEAD")

    # Advance main with PR #1
    (repo / "src" / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "src/a.py")
    _git(repo, "commit", "-m", "PR 1 merged")
    m1 = _git(repo, "rev-parse", "HEAD")

    # (1) Tampered owned file inside squash commit (Owned Files SHA-256 mismatch) -> FAIL
    _git(repo, "checkout", "-b", "tamper-sha", m0)
    (repo / "src" / "b.py").write_text("VALUE = 2\n", encoding="utf-8")
    ev2, _, sha2 = _write_v2_receipt(repo, ep_dir, "S1-02", git_head=m0, owns_paths=["src/b.py"])
    # Mutate src/b.py AFTER generating the receipt!
    (repo / "src" / "b.py").write_text("VALUE = 999  # sneaky\n", encoding="utf-8")
    _write_card(ep_dir, "S1-02", status="done", owns_paths=["src/b.py"], evidence=[ev2], evidence_hashes={ev2: sha2})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "tampered squash")
    _git(repo, "rebase", m1)
    bad_sha_head = _git(repo, "rev-parse", "HEAD")
    res_sha = cns_proof.run_pr_proof_check(repo, base=m1, head=bad_sha_head, card_ids=["S1-02"], strict=True)
    assert res_sha["passed"] is False
    assert res_sha["verdict"] == "fail_stale_or_invalid_evidence"
    assert res_sha["cards"][0]["head_drifted"] is True

    # (2) Post-verify edit to owned file in a commit strictly after receipt_commit -> FAIL
    _git(repo, "checkout", "-b", "post-edit", m0)
    (repo / "src" / "b.py").write_text("VALUE = 2\n", encoding="utf-8")
    ev_p, _, sha_p = _write_v2_receipt(repo, ep_dir, "S1-02", git_head=m0, owns_paths=["src/b.py"])
    _write_card(ep_dir, "S1-02", status="done", owns_paths=["src/b.py"], evidence=[ev_p], evidence_hashes={ev_p: sha_p})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "verified commit")
    (repo / "src" / "b.py").write_text("VALUE = 3\n", encoding="utf-8")
    _git(repo, "add", "src/b.py")
    _git(repo, "commit", "-m", "post-verify edit")
    _git(repo, "rebase", m1)
    bad_post_head = _git(repo, "rev-parse", "HEAD")
    res_post = cns_proof.run_pr_proof_check(repo, base=m1, head=bad_post_head, card_ids=["S1-02"], strict=True)
    assert res_post["passed"] is False
    assert res_post["cards"][0]["head_drifted"] is True
    assert "src/b.py" in res_post["cards"][0]["drifted_files"]

    # (3) Edit-then-revert of owned file after receipt_commit -> STILL FAIL
    (repo / "src" / "b.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "src/b.py")
    _git(repo, "commit", "-m", "revert back to original")
    bad_rev_head = _git(repo, "rev-parse", "HEAD")
    res_rev = cns_proof.run_pr_proof_check(repo, base=m1, head=bad_rev_head, card_ids=["S1-02"], strict=True)
    assert res_rev["passed"] is False
    assert res_rev["cards"][0]["head_drifted"] is True
    assert "src/b.py" in res_rev["cards"][0]["drifted_files"]

    # (4) Missing Owned Files SHA-256 (v1 receipt) on squash onto advanced main -> FAIL
    _git(repo, "checkout", "-b", "v1-missing-sha", m0)
    (repo / "src" / "b.py").write_text("VALUE = 2\n", encoding="utf-8")
    ev_v1, _, sha_v1 = _write_v2_receipt(
        repo, ep_dir, "S1-02", git_head=m0, owns_paths=["src/b.py"], include_owned_sha=False
    )
    _write_card(ep_dir, "S1-02", status="done", owns_paths=["src/b.py"], evidence=[ev_v1], evidence_hashes={ev_v1: sha_v1})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "v1 receipt")
    _git(repo, "rebase", m1)
    bad_v1_head = _git(repo, "rev-parse", "HEAD")
    res_v1 = cns_proof.run_pr_proof_check(repo, base=m1, head=bad_v1_head, card_ids=["S1-02"], strict=True)
    assert res_v1["passed"] is False
    assert res_v1["cards"][0]["head_drifted"] is True


def test_base_receipt_mutation_still_fails_closed(tmp_path: Path) -> None:
    repo, ep_dir = _init_epic_repo(tmp_path, "base_mut")
    m0 = _git(repo, "rev-parse", "HEAD")
    (repo / "src" / "b.py").write_text("VALUE = 1\n", encoding="utf-8")
    ev0, _, sha0 = _write_v2_receipt(repo, ep_dir, "S1-02", git_head=m0, owns_paths=["src/b.py"], note="base")
    _write_card(ep_dir, "S1-02", status="done", owns_paths=["src/b.py"], evidence=[ev0], evidence_hashes={ev0: sha0})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base with receipt")
    m1 = _git(repo, "rev-parse", "HEAD")

    # Mutate the ALREADY-COMMITTED base receipt while keeping matching Owned Files SHA-256!
    (repo / "src" / "b.py").write_text("VALUE = 2\n", encoding="utf-8")
    ev1, _, sha1 = _write_v2_receipt(repo, ep_dir, "S1-02", git_head=m0, owns_paths=["src/b.py"], note="forged")
    _write_card(ep_dir, "S1-02", status="done", owns_paths=["src/b.py"], evidence=[ev1], evidence_hashes={ev1: sha1})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "mutate existing receipt")
    m2 = _git(repo, "rev-parse", "HEAD")

    rec_rel = "specs/EPIC_059_CLD/evidence/verify-S1-02.log"
    owned_sha_m2 = cns_proof.compute_owned_files_sha256(
        repo, ["src/b.py"], git_rev=m2, epic_rel_dir="specs/EPIC_059_CLD", card_id="S1-02"
    )
    drifted, _, reason = cns_proof._check_git_head_drift(
        repo,
        m0,
        m2,
        ["src/b.py"],
        ["src/b.py", rec_rel],
        receipt_relpath=rec_rel,
        receipt_owned_sha256=owned_sha_m2,
        epic_rel_dir="specs/EPIC_059_CLD",
        card_id="S1-02",
    )
    assert drifted is True
    assert reason and "already existed before receipt commit" in reason

    res = cns_proof.run_pr_proof_check(repo, base=m1, head=m2, card_ids=["S1-02"], strict=True)
    assert res["passed"] is False
    assert res["verdict"] == "fail_stale_or_invalid_evidence"
    assert res["cards"][0]["receipt_mutated_from_base"] is True


def test_squash_merge_respects_v263_card_self_referential_excludes(tmp_path: Path) -> None:
    repo, ep_dir = _init_epic_repo(tmp_path, "self_ref_squash")
    owns = ["specs/EPIC_059_CLD"]
    _write_card(ep_dir, "S1-02", status="todo", owns_paths=owns)
    (ep_dir / "SPEC.md").write_text("# Spec v0\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed epic")
    m0 = _git(repo, "rev-parse", "HEAD")

    # Advance main with unrelated PR #1
    (repo / "src" / "a.py").write_text("VALUE = 55\n", encoding="utf-8")
    _git(repo, "add", "src/a.py")
    _git(repo, "commit", "-m", "PR 1")
    m1 = _git(repo, "rev-parse", "HEAD")

    # PR #2 owns its own epic directory (self-referential evidence + card file excluded)
    _git(repo, "checkout", "-b", "cns/cloud/S1-02-e1", m0)
    (ep_dir / "SPEC.md").write_text("# Spec v1\n", encoding="utf-8")
    ev2, _, sha2 = _write_v2_receipt(repo, ep_dir, "S1-02", git_head=m0, owns_paths=owns)
    _write_card(ep_dir, "S1-02", status="done", owns_paths=owns, evidence=[ev2], evidence_hashes={ev2: sha2})
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "update epic spec and verify")

    _git(repo, "checkout", "main")
    _git(repo, "merge", "--squash", "cns/cloud/S1-02-e1")
    _git(repo, "commit", "-m", "squash PR 2")
    m2 = _git(repo, "rev-parse", "HEAD")

    res = cns_proof.run_pr_proof_check(
        repo, base=m1, head=m2, card_ids=["S1-02"], strict=True, actor_tier="HUMAN"
    )
    assert res["passed"] is True, res
    assert res["cards"][0]["head_drifted"] is False

    # Modifying a sibling file inside specs/EPIC_059_CLD after receipt_commit MUST fail
    (ep_dir / "SPEC.md").write_text("# Spec v2 drift\n", encoding="utf-8")
    _git(repo, "add", "specs/EPIC_059_CLD/SPEC.md")
    _git(repo, "commit", "-m", "drift sibling")
    m3 = _git(repo, "rev-parse", "HEAD")

    res_bad = cns_proof.run_pr_proof_check(
        repo, base=m1, head=m3, card_ids=["S1-02"], strict=True, actor_tier="HUMAN"
    )
    assert res_bad["passed"] is False
    assert res_bad["cards"][0]["head_drifted"] is True
    assert "specs/EPIC_059_CLD/SPEC.md" in res_bad["cards"][0]["drifted_files"]


# ---------------------------------------------------------------------------
# 2. Optional --verify-remote-lease Fencing Token Verification
# ---------------------------------------------------------------------------


def test_verify_remote_lease_matching_revoked_takeover_expired_and_offline(tmp_path: Path) -> None:
    _bare, repo, ep_dir = _init_remote_and_clone(tmp_path, "lease_proof")
    now = 1_766_300_000.0

    # Acquire token=1 on remote
    acq = cns_remote_leases.acquire_remote_lease(
        repo,
        "EPIC_059_CLD",
        "S1-02",
        holder="cloud-vm-1",
        ttl_seconds=cns_remote_leases.DEFAULT_CLOUD_LEASE_TTL_SECONDS,
    )
    assert acq["fencing_token"] == 1
    assert acq["lease"]["ttl_seconds"] == 14400

    base_sha = _git(repo, "rev-parse", "HEAD")
    (repo / "src" / "b.py").write_text("VALUE = 7\n", encoding="utf-8")
    ev, _, ev_sha = _write_v2_receipt(repo, ep_dir, "S1-02", git_head=base_sha, owns_paths=["src/b.py"])
    _write_card(
        ep_dir,
        "S1-02",
        status="done",
        owns_paths=["src/b.py"],
        evidence=[ev],
        evidence_hashes={ev: ev_sha},
        claim_intent_token="1",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "PR with token 1")
    head_sha = _git(repo, "rev-parse", "HEAD")

    # (a) Active matching token=1 -> PASS
    res_ok = cns_proof.run_pr_proof_check(
        repo, base=base_sha, head=head_sha, card_ids=["S1-02"], strict=True, verify_remote_lease=True
    )
    assert res_ok["passed"] is True, res_ok
    assert res_ok["remote_lease"]["checked"] is True
    assert res_ok["remote_lease"]["ok"] is True

    # (b) Maintainer revokes lease -> bumps fencing_token to 2 -> zombie PR fails closed
    cns_remote_leases.revoke_remote_lease(
        repo,
        "EPIC_059_CLD",
        "S1-02",
        actor="nova",
        actor_kind="human",
        reason="vm-1 hung",
    )
    res_rev = cns_proof.run_pr_proof_check(
        repo, base=base_sha, head=head_sha, card_ids=["S1-02"], strict=True, verify_remote_lease=True
    )
    assert res_rev["passed"] is False
    assert res_rev["overall_status"] == "fail_stale_remote_lease"
    assert res_rev["exit_code"] == 1
    assert res_rev["remote_lease"]["failures"][0]["code"] == "lease_revoked"

    # (c) VM #2 takes over (fencing_token=3, status=active) -> zombie PR with token=1 fails closed
    acq2 = cns_remote_leases.acquire_remote_lease(
        repo, "EPIC_059_CLD", "S1-02", holder="cloud-vm-2", ttl_seconds=14400
    )
    assert acq2["fencing_token"] == 3
    res_stale = cns_proof.run_pr_proof_check(
        repo, base=base_sha, head=head_sha, card_ids=["S1-02"], strict=True, verify_remote_lease=True
    )
    assert res_stale["passed"] is False
    assert res_stale["overall_status"] == "fail_stale_remote_lease"
    assert res_stale["remote_lease"]["failures"][0]["code"] == "stale_fencing_token"

    # (d) Expired lease -> fails closed
    cns_remote_leases.revoke_remote_lease(
        repo, "EPIC_059_CLD", "S1-02", actor="nova", actor_kind="human", reason="reset"
    )
    cns_remote_leases.acquire_remote_lease(
        repo, "EPIC_059_CLD", "S1-02", holder="cloud-vm-1", ttl_seconds=60, now_epoch=now - 500.0
    )
    res_exp = cns_proof.run_pr_proof_check(
        repo, base=base_sha, head=head_sha, card_ids=["S1-02"], strict=True, verify_remote_lease=True
    )
    assert res_exp["passed"] is False
    assert res_exp["remote_lease"]["failures"][0]["code"] == "lease_expired"

    # (e) Missing claim_intent_token when verify_remote_lease=True -> fails closed
    _write_card(
        ep_dir,
        "S1-02",
        status="done",
        owns_paths=["src/b.py"],
        evidence=[ev],
        evidence_hashes={ev: ev_sha},
        claim_intent_token=None,
    )
    _git(repo, "add", "specs/EPIC_059_CLD/_cns/work/S1-02.md")
    _git(repo, "commit", "-m", "drop token")
    no_tok_head = _git(repo, "rev-parse", "HEAD")
    cns_remote_leases.acquire_remote_lease(
        repo, "EPIC_059_CLD", "S1-02", holder="cloud-vm-1", ttl_seconds=14400
    )
    res_no_tok = cns_proof.run_pr_proof_check(
        repo, base=base_sha, head=no_tok_head, card_ids=["S1-02"], strict=True, verify_remote_lease=True
    )
    assert res_no_tok["passed"] is False
    assert res_no_tok["remote_lease"]["failures"][0]["code"] == "missing_claim_intent_token"


def test_auto_check_remote_lease_skips_offline_and_enforces_when_reachable(tmp_path: Path) -> None:
    # Offline repo with require_remote_lease: true and NO remote configured -> must NOT break!
    repo_off, ep_off = _init_epic_repo(
        tmp_path,
        "offline_mu",
        extra_config=(
            "leases:\n"
            "  remote_enabled: true\n"
            "  require_remote_lease: true\n"
            "  remote: origin\n"
        ),
    )
    b0 = _git(repo_off, "rev-parse", "HEAD")
    (repo_off / "src" / "b.py").write_text("VALUE = 1\n", encoding="utf-8")
    ev, _, ev_sha = _write_v2_receipt(repo_off, ep_off, "S1-02", git_head=b0, owns_paths=["src/b.py"])
    _write_card(
        ep_off,
        "S1-02",
        status="done",
        owns_paths=["src/b.py"],
        evidence=[ev],
        evidence_hashes={ev: ev_sha},
        claim_intent_token="1",
    )
    _git(repo_off, "add", ".")
    _git(repo_off, "commit", "-m", "offline PR")
    h0 = _git(repo_off, "rev-parse", "HEAD")

    res_off = cns_proof.run_pr_proof_check(repo_off, base=b0, head=h0, card_ids=["S1-02"], strict=True)
    assert res_off["passed"] is True, res_off
    assert res_off["remote_lease"]["checked"] is False

    # Reachable remote with require_remote_lease: true and revoked lease -> auto-check fails closed!
    _bare, repo_on, ep_on = _init_remote_and_clone(tmp_path, "online_mu")
    (repo_on / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "repo_id: online_mu\n"
        "leases:\n"
        "  remote_enabled: true\n"
        "  require_remote_lease: true\n"
        "  remote: origin\n",
        encoding="utf-8",
    )
    _git(repo_on, "add", "cns/cns_repo_config.yaml")
    _git(repo_on, "commit", "-m", "enable require_remote_lease")
    cns_remote_leases.acquire_remote_lease(repo_on, "EPIC_059_CLD", "S1-02", holder="vm-1", ttl_seconds=14400)
    cns_remote_leases.revoke_remote_lease(
        repo_on, "EPIC_059_CLD", "S1-02", actor="nova", actor_kind="human", reason="stale"
    )
    b1 = _git(repo_on, "rev-parse", "HEAD")
    (repo_on / "src" / "b.py").write_text("VALUE = 2\n", encoding="utf-8")
    ev1, _, ev1_sha = _write_v2_receipt(repo_on, ep_on, "S1-02", git_head=b1, owns_paths=["src/b.py"])
    _write_card(
        ep_on,
        "S1-02",
        status="done",
        owns_paths=["src/b.py"],
        evidence=[ev1],
        evidence_hashes={ev1: ev1_sha},
        claim_intent_token="1",
    )
    _git(repo_on, "add", ".")
    _git(repo_on, "commit", "-m", "zombie PR")
    h1 = _git(repo_on, "rev-parse", "HEAD")

    res_auto = cns_proof.run_pr_proof_check(repo_on, base=b1, head=h1, card_ids=["S1-02"], strict=True)
    assert res_auto["passed"] is False
    assert res_auto["overall_status"] == "fail_stale_remote_lease"


# ---------------------------------------------------------------------------
# 3. Cloud Lease TTL (4h) & Dead-VM Expired Lease Inspection
# ---------------------------------------------------------------------------


def test_default_cloud_lease_ttl_and_config_clamping() -> None:
    assert cns_remote_leases.DEFAULT_CLOUD_LEASE_TTL_SECONDS == 14400
    assert (
        cns_remote_leases.MIN_LEASE_TTL_SECONDS
        <= cns_remote_leases.DEFAULT_CLOUD_LEASE_TTL_SECONDS
        <= cns_remote_leases.MAX_LEASE_TTL_SECONDS
    )
    assert cns_remote_leases.DEFAULT_LEASE_TTL_SECONDS == 1800

    cfg_def = cns_remote_leases.load_remote_lease_config(cfg={}, master_policy={})
    assert cfg_def["cloud_ttl_seconds"] == 14400
    assert cfg_def["ttl_seconds"] == 1800

    cfg_over = cns_remote_leases.load_remote_lease_config(
        cfg={"leases": {"cloud_ttl_seconds": 999999}},
        master_policy={},
    )
    assert cfg_over["cloud_ttl_seconds"] == cns_remote_leases.MAX_LEASE_TTL_SECONDS

    cfg_clamped = cns_remote_leases.load_remote_lease_config(
        cfg={"leases": {"cloud_ttl_seconds": 14400}},
        master_policy={"leases": {"ttl_seconds": 3600}},
    )
    assert cfg_clamped["cloud_ttl_seconds"] == 3600


def test_list_expired_remote_leases_read_only_and_zero_deletions(tmp_path: Path) -> None:
    bare, repo, _ep_dir = _init_remote_and_clone(tmp_path, "expired_inspect")
    t0 = 1_766_300_000.0

    # Active unexpired lease (4h TTL)
    cns_remote_leases.acquire_remote_lease(
        repo, "EPIC_059_CLD", "S1-LIVE", holder="vm-live", ttl_seconds=14400, now_epoch=t0
    )
    # Expired active lease (dead VM!)
    cns_remote_leases.acquire_remote_lease(
        repo, "EPIC_059_CLD", "S1-DEAD", holder="vm-dead", ttl_seconds=14400, now_epoch=t0 - 20000.0
    )
    # Released lease
    rel = cns_remote_leases.acquire_remote_lease(
        repo, "EPIC_059_CLD", "S1-DONE", holder="vm-done", ttl_seconds=14400, now_epoch=t0
    )
    cns_remote_leases.release_remote_lease(
        repo, "EPIC_059_CLD", "S1-DONE", holder="vm-done", fencing_token=rel["fencing_token"], now_epoch=t0 + 10.0
    )
    # Revoked lease
    cns_remote_leases.acquire_remote_lease(
        repo, "EPIC_059_CLD", "S1-REV", holder="vm-rev", ttl_seconds=14400, now_epoch=t0
    )
    cns_remote_leases.revoke_remote_lease(
        repo, "EPIC_059_CLD", "S1-REV", actor="nova", actor_kind="human", reason="cancelled", now_epoch=t0 + 10.0
    )
    # Lease in another epic
    cns_remote_leases.acquire_remote_lease(
        repo, "EPIC_060_OTH", "S1-OTH", holder="vm-other", ttl_seconds=600, now_epoch=t0 - 1000.0
    )

    refs_before = _git(bare, "show-ref")

    # Disabled mode performs zero remote git ops
    dis = cns_remote_leases.list_expired_remote_leases(repo, remote_enabled=False, now_epoch=t0)
    assert dis["ok"] is True
    assert dis["remote_enabled"] is False
    assert dis["expired_leases"] == []

    # Default list_expired_remote_leases surfaces ONLY active-expired leases (dead VMs)
    exp_all = cns_remote_leases.list_expired_remote_leases(repo, now_epoch=t0)
    assert exp_all["ok"] is True
    assert exp_all["checked_count"] == 5
    assert exp_all["active_count"] == 1
    assert exp_all["expired_count"] == 2
    assert exp_all["revoked_count"] == 1
    assert exp_all["released_count"] == 1
    expired_ids = sorted(row["card_id"] for row in exp_all["expired_leases"])
    assert expired_ids == ["S1-DEAD", "S1-OTH"]
    dead_row = next(r for r in exp_all["expired_leases"] if r["card_id"] == "S1-DEAD")
    assert dead_row["overdue_seconds"] == pytest.approx(5600.0)
    assert "cns lease revoke" in dead_row["reclaim_hint"]

    # Scoped epic_id filter
    exp_ep = cns_remote_leases.list_expired_remote_leases(repo, epic_id="EPIC_059_CLD", now_epoch=t0)
    assert [r["card_id"] for r in exp_ep["expired_leases"]] == ["S1-DEAD"]

    # Optional include_revoked / include_released
    exp_inc = cns_remote_leases.list_expired_remote_leases(
        repo, epic_id="EPIC_059_CLD", include_revoked=True, include_released=True, now_epoch=t0
    )
    assert sorted(r["card_id"] for r in exp_inc["expired_leases"]) == ["S1-DEAD", "S1-DONE", "S1-REV"]

    # Zero autonomous deletions or ref mutations on remote
    assert _git(bare, "show-ref") == refs_before


# ---------------------------------------------------------------------------
# 4. Cloud Provider Writer != Auditor Attribution
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("slug", "expected_tool_family", "expected_router_family"),
    [
        ("claude-cloud", "anthropic_claude", "anthropic_claude"),
        ("codex-cloud", "openai", "openai"),
        ("antigravity-remote", None, "unknown"),
        ("cursor-cloud", None, "unknown"),
        ("copilot", None, "unknown"),
        ("copilot-cloud", None, "unknown"),
        ("github-copilot", None, "unknown"),
        ("copilot-claude-sonnet", None, "unknown"),
        ("devin", None, "unknown"),
        ("devin-cloud", None, "unknown"),
        ("openhands", None, "unknown"),
        ("openhands-cloud", None, "unknown"),
    ],
)
def test_cloud_provider_slug_family_resolution(
    slug: str,
    expected_tool_family: str | None,
    expected_router_family: str,
) -> None:
    if slug == "copilot-claude-sonnet":
        # router parses underlying model token; tool guard treats copilot-* as multi-model platform
        assert cns_orchestrator._tool_expected_model_family(slug) is None
        assert cns_llm_router.resolve_model_family(slug) == "anthropic_claude"
        return
    assert cns_orchestrator._tool_expected_model_family(slug) == expected_tool_family
    assert cns_llm_router.resolve_model_family(slug) == expected_router_family
    assert cns_llm_router.resolve_model_family("", provider=slug) == expected_router_family


def test_devin_include_devin_flag_preserved_for_finops() -> None:
    assert cns_llm_router.resolve_model_family("devin", include_devin=False) == "unknown"
    assert cns_llm_router.resolve_model_family("devin", include_devin=True) == "devin"
    assert cns_llm_router.resolve_model_family("devin-cloud", include_devin=True) == "devin"
    assert cns_llm_router.resolve_model_family("devin/anthropic/claude-sonnet-4", include_devin=True) == "anthropic_claude"


@pytest.mark.parametrize(
    "multi_slug",
    ["antigravity-remote", "cursor-cloud", "copilot", "github-copilot", "devin", "openhands"],
)
def test_explicit_model_family_overrides_multi_model_cloud_slugs(tmp_path: Path, multi_slug: str) -> None:
    _repo, ep_dir = _init_epic_repo(tmp_path, f"attr_{multi_slug}")
    card_path = _write_card(
        ep_dir,
        "S1-02",
        status="done",
        owns_paths=["src/b.py"],
        writer_tool=multi_slug,
        writer_model="anthropic_claude",
    )
    card = epic_mod.parse_card(card_path)
    sk_cfg = {**cns_orchestrator.DEFAULT_SKEPTIC_CONFIG, "require_different_model_family": True}

    # Distinct cross-model auditor passes cleanly with zero false attestation_conflict
    res_ok = cns_orchestrator.evaluate_card_cross_model_attribution(
        card,
        sk_cfg=sk_cfg,
        skeptic_by="auditor-1",
        auditor_tool="codex-cloud",
        auditor_model_family="openai",
    )
    assert res_ok["writer_family"] == "anthropic_claude"
    assert res_ok["auditor_family"] == "openai"
    assert res_ok["attestation_conflict"] is False
    assert res_ok["cm_verdict"] == "pass_cross_model"

    # Same-model auditor denied even through multi-model platform slug
    res_same = cns_orchestrator.evaluate_card_cross_model_attribution(
        card,
        sk_cfg=sk_cfg,
        skeptic_by="auditor-2",
        auditor_tool="claude-cloud",
        auditor_model_family="anthropic_claude",
    )
    assert res_same["cm_verdict"] == "deny_same_model_family"


def test_single_vendor_cloud_slugs_detect_spoofed_model_family(tmp_path: Path) -> None:
    _repo, ep_dir = _init_epic_repo(tmp_path, "single_vendor_spoof")
    sk_cfg = {**cns_orchestrator.DEFAULT_SKEPTIC_CONFIG, "require_different_model_family": True}

    # claude-cloud claiming openai -> attestation_conflict!
    c_claude = epic_mod.parse_card(
        _write_card(ep_dir, "S1-01", writer_tool="claude-cloud", writer_model="gpt-5")
    )
    res_c = cns_orchestrator.evaluate_card_cross_model_attribution(
        c_claude,
        sk_cfg=sk_cfg,
        skeptic_by="auditor",
        auditor_model_family="google_gemini",
    )
    assert res_c["attestation_conflict"] is True
    assert res_c["cm_verdict"] == "deny_attestation_conflict"

    # codex-cloud claiming anthropic_claude -> attestation_conflict!
    c_codex = epic_mod.parse_card(
        _write_card(ep_dir, "S1-02", writer_tool="codex-cloud", writer_model="claude-sonnet-4")
    )
    res_x = cns_orchestrator.evaluate_card_cross_model_attribution(
        c_codex,
        sk_cfg=sk_cfg,
        skeptic_by="auditor",
        auditor_model_family="google_gemini",
    )
    assert res_x["attestation_conflict"] is True
    assert res_x["cm_verdict"] == "deny_attestation_conflict"
