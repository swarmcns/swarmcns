# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Comprehensive verification suite for EPIC_070_ADP / S1-03:
  1. Exhaustive 2^8 = 256-state Python-to-Lean 1:1 table parity with
     ``formal/lean/CnsFormal/RaceRollUpCommitGateMatrix.lean`` (#110), proving
     ``unverified_fact_never_supersedes_siblings``, ``statement_sha_drift_rejected``,
     ``loser_branch_deletion_denied``, and ``allow_iff_all_8_hold``.
  2. Receipt-gated ``race:<K>`` roll-up supersession in ``cns_cortex.publish_fact``
     and default ``post_board_message=False`` behavior.
  3. Cross-pod receipt-gated ``race:<K>`` roll-up supersession across
     ``GitRefCortexSync``, ``HttpCortexDeltaSync``, and ``sync_cortex_wave``
     (including ``PRIV-06`` ``local_private`` receipt isolation).
  4. Rank-monotonic ``cns_cortex.invalidate_dead_end`` (``rank(overturn) >= rank(original)``)
     with verified on-disk receipt parity across the 4-tier epistemic lattice.
  5. Independent on-disk verification receipt & bake-off hash verification in
     ``cns_skills.admit_skill`` (``local_only=True`` and explicit hash validation
     under ``human_approved=True``) + ``verify_admitted_skills`` tamper detection.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Mapping

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO_ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_cortex  # noqa: E402
import cns_cortex_sync  # noqa: E402
import cns_frontier  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_config._REPO_CONFIG_CACHE.clear()
    cns_board.clear_caches()
    cns_storage.clear_lazy_storage_config_cache()
    return fake_home


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )


def _init_git_repo(path: Path, name: str = "repo") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@swarmcns.local")
    _git(path, "config", "user.name", name)
    (path / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (path / ".cns-board").mkdir(parents=True, exist_ok=True)
    (path / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")
    (path / ".cns-local").mkdir(parents=True, exist_ok=True)
    (path / "cns").mkdir(parents=True, exist_ok=True)
    (path / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump({"repo_id": name, "site": {"title": name}}, sort_keys=False),
        encoding="utf-8",
    )
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "init")
    return path


def _init_bare_mirror(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "--bare")
    return path


def _write_verify_receipt(
    repo: Path,
    rel_path: str = "specs/EPIC_001_TST/evidence/verify-S1-01.log",
    *,
    card_id: str = "S1-01",
    epic_id: str = "EPIC_001_TST",
    status: str = "PASS",
    exit_code: int = 0,
    holdout_gate: str = "NONE",
    extra_headers: str = "",
) -> tuple[Path, str]:
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    extra_block = (extra_headers.rstrip("\n") + "\n") if extra_headers else ""
    content = (
        "SwarmCNS Verification Receipt (v2.14.0)\n"
        f"Card: {card_id}\n"
        f"Epic: {epic_id}\n"
        "Agent: prover-a\n"
        "Git HEAD: " + "a" * 40 + "\n"
        "Command: pytest -q\n"
        f"Status: {status}\n"
        f"Exit Code: {exit_code}\n"
        "Duration (s): 0.42\n"
        "Receipt Schema: v2\n"
        "Claim Epoch: 1\n"
        f"Holdout Gate: {holdout_gate}\n"
        f"{extra_block}"
        "\n--- STDOUT ---\n"
        "1 passed in 0.12s\n"
        "\n--- STDERR ---\n"
    )
    raw = content.encode("utf-8")
    target.write_bytes(raw)
    sha = "sha256:" + hashlib.sha256(raw).hexdigest()
    return target, sha


def _write_bakeoff_report(
    repo: Path,
    bakeoff_id: str = "bo-test-001",
    *,
    winner: str = "stack_a",
    winner_passed: bool = True,
    protected_rejected: bool = False,
    delta: float | None = 0.18,
) -> tuple[Path, str]:
    bdir = repo / ".cns-local" / "bakeoffs"
    bdir.mkdir(parents=True, exist_ok=True)
    target = bdir / f"{bakeoff_id}.json"
    doc: dict[str, Any] = {
        "version": 1,
        "bakeoff_id": bakeoff_id,
        "mode": "compare",
        "winner": winner,
        "stack_a": {
            "label": "stack-a",
            "verify": {"passed": winner_passed},
            "protected_rejected": protected_rejected,
        },
        "stack_b": {
            "label": "stack-b",
            "verify": {"passed": True},
            "protected_rejected": False,
        },
    }
    if delta is not None:
        doc["bakeoff_delta"] = delta
    raw = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
    target.write_bytes(raw)
    return target, hashlib.sha256(raw).hexdigest()


def _reference_race_rollup_gate(
    receipt_present: bool,
    receipt_valid: bool,
    no_vacuity_clean: bool,
    statement_sha_matched: bool,
    scope_and_envelope_valid: bool,
    fencing_epoch_matched: bool,
    merkle_rollup_and_tiebreak_valid: bool,
    no_loser_branch_deletion: bool,
) -> str:
    if not receipt_present or not receipt_valid:
        return "deny_unverified_fact"
    if not no_vacuity_clean:
        return "deny_vacuous_proof"
    if not statement_sha_matched:
        return "deny_statement_sha_drift"
    if not scope_and_envelope_valid:
        return "deny_scope_or_envelope_violation"
    if not fencing_epoch_matched:
        return "deny_stale_epoch"
    if not merkle_rollup_and_tiebreak_valid:
        return "deny_rollup_merkle_or_tiebreak"
    if not no_loser_branch_deletion:
        return "deny_loser_branch_deletion"
    return "allow_commit_and_supersede"


# ---------------------------------------------------------------------------
# 1. Exhaustive 256-State Lean #110 Parity
# ---------------------------------------------------------------------------


def test_lean_110_race_rollup_commit_gate_exhaustive_256_state_parity() -> None:
    assert len(cns_cortex.RACE_ROLLUP_COMMIT_GATE_DECISIONS) == 8
    seen: set[str] = set()
    allow_states: list[tuple[bool, ...]] = []

    for bits in itertools.product((False, True), repeat=8):
        actual = cns_cortex.evaluate_race_rollup_commit_gate(*bits)
        expected = _reference_race_rollup_gate(*bits)
        assert actual == expected, f"Gate mismatch at {bits}: {actual} != {expected}"
        assert actual in cns_cortex.RACE_ROLLUP_COMMIT_GATE_DECISIONS
        seen.add(actual)
        if actual == "allow_commit_and_supersede":
            allow_states.append(bits)
        # Key theorem invariants across all 256 states:
        if not bits[0] or not bits[1]:
            assert actual == "deny_unverified_fact"
        if not bits[3]:
            assert actual != "allow_commit_and_supersede"
        if not bits[7]:
            assert actual != "allow_commit_and_supersede"

    assert seen == set(cns_cortex.RACE_ROLLUP_COMMIT_GATE_DECISIONS)
    assert allow_states == [(True,) * 8]

    lean_path = REPO_ROOT / "formal" / "lean" / "CnsFormal" / "RaceRollUpCommitGateMatrix.lean"
    assert lean_path.is_file()
    txt = lean_path.read_text(encoding="utf-8")
    for forbidden in ("sorry", "admit", "axiom"):
        assert not re.search(rf"\b{forbidden}\b", txt, flags=re.IGNORECASE), (
            f"Forbidden token {forbidden!r} in RaceRollUpCommitGateMatrix.lean"
        )

    required_theorems = (
        "table_matches_model",
        "unverified_fact_never_supersedes_siblings",
        "vacuous_proof_always_denied",
        "statement_sha_drift_rejected",
        "scope_or_envelope_violation_denied",
        "stale_epoch_always_denied",
        "rollup_merkle_or_tiebreak_invalid_denied",
        "loser_branch_deletion_denied",
        "allow_iff_all_8_hold",
        "safe_race_rollup_invariant",
        "gate_exhaustive_coverage",
    )
    for thm in required_theorems:
        assert re.search(rf"\btheorem\s+{re.escape(thm)}\b", txt), f"Missing theorem {thm}"

    table_block = txt.split("def evaluateRaceRollUpCommitGate", 1)[1].split(
        "theorem table_matches_model", 1
    )[0]
    arms = re.findall(
        r"^\s*\|\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*"
        r"(true|false),\s*(true|false),\s*(true|false),\s*(true|false)\s*=>\s*"
        r"RaceRollUpCommitDecision\.(\w+)\s*$",
        table_block,
        flags=re.MULTILINE,
    )
    assert len(arms) == 256
    parsed_table = {tuple(col == "true" for col in row[:8]): row[8] for row in arms}
    assert len(parsed_table) == 256
    for bits in itertools.product((False, True), repeat=8):
        assert parsed_table[bits] == cns_cortex.evaluate_race_rollup_commit_gate(*bits)


# ---------------------------------------------------------------------------
# 2. Local Receipt-Gated race:<K> Supersession & Default post_board_message=False
# ---------------------------------------------------------------------------


def test_local_race_k_rejects_unverified_forged_failing_and_drifted_claims(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "local_race")
    pub_v = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    pinned_stmt_sha = hashlib.sha256(b"theorem target_stmt : P -> Q").hexdigest()
    cns_cortex.claim_semantic_race(
        repo,
        "subgoal:SG-110",
        k=3,
        approach="spectral",
        holder="w-a",
        card_id="R-A",
        expected_statement_sha256=pinned_stmt_sha,
        viewer=pub_v,
    )
    cns_cortex.claim_semantic_race(
        repo,
        "subgoal:SG-110",
        k=3,
        approach="ergodic",
        holder="w-b",
        card_id="R-B",
        expected_statement_sha256=pinned_stmt_sha,
        viewer=pub_v,
    )

    def _active_holders() -> dict[str, str]:
        listed = cns_cortex.list_semantic_leases(repo, namespace="subgoal", viewer=pub_v)
        return {item["holder"]: item["status"] for item in listed["leases"]}

    # 1. Empty verify_receipt_sha -> never cancels siblings.
    r_empty = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-110",
        payload={"statement_sha256": pinned_stmt_sha},
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha="",
        viewer=pub_v,
    )
    assert r_empty["receipt_verified"] is False
    assert r_empty["rollup_gate_decision"] == "deny_unverified_fact"
    assert r_empty["superseded_leases"] == []
    assert _active_holders() == {"w-a": "active", "w-b": "active"}

    # 2. Forged SHA-256 not present on disk -> never cancels siblings.
    r_forged = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-110",
        payload={"statement_sha256": pinned_stmt_sha},
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha="sha256:" + "f" * 64,
        viewer=pub_v,
    )
    assert r_forged["receipt_verified"] is False
    assert r_forged["rollup_gate_decision"] == "deny_unverified_fact"
    assert r_forged["superseded_leases"] == []
    assert _active_holders() == {"w-a": "active", "w-b": "active"}

    # 3. Arbitrary non-receipt file (README.md) hashed as receipt -> rejected.
    readme_sha = "sha256:" + hashlib.sha256((repo / "README.md").read_bytes()).hexdigest()
    r_nonrcpt = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-110",
        payload={"statement_sha256": pinned_stmt_sha, "verify_receipt_path": "README.md"},
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha=readme_sha,
        viewer=pub_v,
    )
    assert r_nonrcpt["receipt_verified"] is False
    assert r_nonrcpt["rollup_gate_decision"] == "deny_unverified_fact"
    assert _active_holders() == {"w-a": "active", "w-b": "active"}

    # 4. Failing receipt (Status: FAIL / Exit Code: 1) -> rejected.
    _fail_path, fail_sha = _write_verify_receipt(
        repo,
        "specs/EPIC_001_TST/evidence/verify-fail.log",
        status="FAIL",
        exit_code=1,
    )
    r_fail = cns_cortex.publish_fact(
        repo,
        fact_type="LANDED",
        target_key="subgoal:SG-110",
        payload={"statement_sha256": pinned_stmt_sha},
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha=fail_sha,
        viewer=pub_v,
    )
    assert r_fail["receipt_verified"] is False
    assert r_fail["rollup_gate_decision"] == "deny_unverified_fact"
    assert _active_holders() == {"w-a": "active", "w-b": "active"}

    # Seed a genuine PASS receipt for testing remaining gates (#110).
    _ok_path, ok_sha = _write_verify_receipt(repo, "specs/EPIC_001_TST/evidence/verify-win.log")

    # 5. Vacuous / has_sorry proof -> deny_vacuous_proof.
    r_vac = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-110",
        payload={"statement_sha256": pinned_stmt_sha, "has_sorry": True},
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha=ok_sha,
        viewer=pub_v,
    )
    assert r_vac["rollup_gate_decision"] == "deny_vacuous_proof"
    assert r_vac["superseded_leases"] == []

    # 6. Statement SHA-256 drift -> deny_statement_sha_drift.
    drifted_stmt = hashlib.sha256(b"theorem target_stmt : True").hexdigest()
    r_drift = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-110",
        payload={"statement_sha256": drifted_stmt},
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha=ok_sha,
        viewer=pub_v,
    )
    assert r_drift["rollup_gate_decision"] == "deny_statement_sha_drift"
    assert r_drift["superseded_leases"] == []

    # 7. Stale claim_epoch -> deny_stale_epoch.
    r_stale = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-110",
        payload={"statement_sha256": pinned_stmt_sha, "claim_epoch": 99},
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha=ok_sha,
        viewer=pub_v,
    )
    assert r_stale["rollup_gate_decision"] == "deny_stale_epoch"
    assert r_stale["superseded_leases"] == []

    # 8. Invalid Merkle roll-up digest -> deny_rollup_merkle_or_tiebreak.
    r_merkle_bad = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-110",
        payload={
            "statement_sha256": pinned_stmt_sha,
            "child_receipt_shas": [ok_sha],
            "merkle_rollup_sha256": "0" * 64,
        },
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha=ok_sha,
        viewer=pub_v,
    )
    assert r_merkle_bad["rollup_gate_decision"] == "deny_rollup_merkle_or_tiebreak"
    assert r_merkle_bad["superseded_leases"] == []

    # 9. Requesting destructive loser branch deletion -> deny_loser_branch_deletion.
    good_merkle = cns_cortex.fold_rollup_merkle_sha256([ok_sha])
    r_del = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-110",
        payload={
            "statement_sha256": pinned_stmt_sha,
            "child_receipt_shas": [ok_sha],
            "merkle_rollup_sha256": good_merkle,
            "delete_loser_branches": True,
        },
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha=ok_sha,
        viewer=pub_v,
    )
    assert r_del["rollup_gate_decision"] == "deny_loser_branch_deletion"
    assert r_del["superseded_leases"] == []
    assert _active_holders() == {"w-a": "active", "w-b": "active"}

    # 10. All 8 invariants hold -> allow_commit_and_supersede!
    # Also verify default post_board_message=False emits ZERO board prose messages.
    r_win = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-110",
        payload={
            "statement_sha256": pinned_stmt_sha,
            "claim_epoch": 1,
            "child_receipt_shas": [ok_sha],
            "merkle_rollup_sha256": good_merkle,
        },
        holder="w-a",
        winner_approach="approach:spectral",
        verify_receipt_sha=ok_sha,
        viewer=pub_v,
    )
    assert r_win["receipt_verified"] is True
    assert r_win["rollup_gate_decision"] == "allow_commit_and_supersede"
    assert len(r_win["superseded_leases"]) == 1
    assert r_win["superseded_leases"][0]["holder"] == "w-b"
    assert len(r_win["superseded_wakeups"]) == 1
    assert _active_holders() == {"w-a": "completed", "w-b": "superseded"}
    assert (repo / ".cns-board" / "messages.jsonl").read_text(encoding="utf-8").strip() == ""


def test_explicit_post_board_message_true_still_posts_directive(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "board_opt_in")
    pub_v = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))
    cns_cortex.claim_semantic_race(
        repo, "subgoal:SG-MSG", k=2, approach="a1", holder="w-1", card_id="C-1", viewer=pub_v
    )
    cns_cortex.claim_semantic_race(
        repo, "subgoal:SG-MSG", k=2, approach="a2", holder="w-2", card_id="C-2", viewer=pub_v
    )
    _p, sha = _write_verify_receipt(repo)
    res = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-MSG",
        holder="w-1",
        winner_approach="approach:a1",
        verify_receipt_sha=sha,
        viewer=pub_v,
        post_board_message=True,
    )
    assert len(res["superseded_wakeups"]) == 1
    msgs = (repo / ".cns-board" / "messages.jsonl").read_text(encoding="utf-8")
    assert "card_superseded" in msgs


# ---------------------------------------------------------------------------
# 3. Cross-Pod Receipt-Gated race:<K> Supersession (Git Mirror & HTTP Relay)
# ---------------------------------------------------------------------------


def test_cross_pod_git_and_http_sync_never_supersede_without_verified_receipt(tmp_path: Path) -> None:
    mirror = _init_bare_mirror(tmp_path / "mirror.git")
    pod_a = _init_git_repo(tmp_path / "pod-a", "pod-a")
    pod_b = _init_git_repo(tmp_path / "pod-b", "pod-b")
    pub_v = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))
    full_v = cns_storage.ViewerContext.create(
        "full",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_LOCAL_PRIVATE}),
    )

    cns_cortex.claim_semantic_race(
        pod_b,
        "subgoal:CrossPod.42",
        k=2,
        approach="combinatorial",
        holder="pod-b-w1",
        card_id="B-1",
        viewer=pub_v,
    )

    # Pod A publishes an unverified PROVED and a forged-SHA PROVED + a local_private receipt.
    _priv_rcpt_p, priv_sha = _write_verify_receipt(
        pod_a,
        ".cns-local/private/EPIC_PRIV/evidence/verify-priv.log",
        epic_id="EPIC_PRIV",
    )
    cns_cortex.publish_fact(
        pod_a,
        fact_type="PROVED",
        target_key="subgoal:CrossPod.42",
        payload={"summary": "unverified remote claim"},
        verify_receipt_sha="",
        author="pod-a-unver",
        viewer=pub_v,
    )
    cns_cortex.publish_fact(
        pod_a,
        fact_type="PROVED",
        target_key="subgoal:CrossPod.42",
        payload={"summary": "forged sha remote claim"},
        verify_receipt_sha="sha256:" + "d" * 64,
        author="pod-a-forged",
        viewer=pub_v,
    )
    # Attempt to reuse a local_private receipt SHA on a public PROVED claim -> blocked by PRIV-06!
    cns_cortex.publish_fact(
        pod_a,
        fact_type="PROVED",
        target_key="subgoal:CrossPod.42",
        payload={"summary": "private receipt on public claim"},
        verify_receipt_sha=priv_sha,
        scope_id="public",
        author="pod-a-priv-leak-try",
        viewer=full_v,
    )

    sync_a = cns_cortex_sync.GitRefCortexSync(pod_a, mirror, pod_id="pod-a")
    sync_b = cns_cortex_sync.GitRefCortexSync(pod_b, mirror, pod_id="pod-b")
    cns_cortex_sync.sync_cortex_wave(pod_a, sync_a, pod_id="pod-a", viewer=pub_v)
    wave_b_unver = cns_cortex_sync.sync_cortex_wave(pod_b, sync_b, pod_id="pod-b", viewer=pub_v)
    assert wave_b_unver["ingested"] == 3
    assert wave_b_unver["superseded_leases"] == []
    assert wave_b_unver["superseded_wakeups"] == []

    # Verify private receipt was NEVER exported to bare mirror refs.
    rcpt_refs = _git(mirror, "for-each-ref", "--format=%(refname)", "refs/cns/cortex-receipts/").stdout
    assert priv_sha.split(":", 1)[1] not in rcpt_refs

    # Pod B's lease is STILL active!
    leases_b = cns_cortex.list_semantic_leases(pod_b, namespace="subgoal", viewer=pub_v)
    assert leases_b["leases"][0]["status"] == "active"

    # Now Pod A writes a genuine public PASS receipt on disk and publishes verified PROVED.
    _pub_rcpt_p, pub_sha = _write_verify_receipt(
        pod_a,
        "specs/EPIC_001_PUB/evidence/verify-S1-42.log",
        card_id="S1-42",
        epic_id="EPIC_001_PUB",
    )
    cns_cortex.publish_fact(
        pod_a,
        fact_type="PROVED",
        target_key="subgoal:CrossPod.42",
        payload={"summary": "kernel-verified proof"},
        verify_receipt_sha=pub_sha,
        author="pod-a-verified",
        viewer=pub_v,
    )
    w_push = cns_cortex_sync.sync_cortex_wave(pod_a, sync_a, pod_id="pod-a", viewer=pub_v)
    assert w_push["pushed"] == 1
    w_pull = cns_cortex_sync.sync_cortex_wave(pod_b, sync_b, pod_id="pod-b", viewer=pub_v)
    assert w_pull["ingested"] == 1
    assert len(w_pull["superseded_leases"]) == 1
    assert w_pull["superseded_leases"][0]["status"] == "superseded"

    # Also test HTTP relay tamper resistance + verified receipt propagation.
    pod_c = _init_git_repo(tmp_path / "pod-c", "pod-c")
    cns_cortex.claim_semantic_race(
        pod_c,
        "subgoal:Http.77",
        k=2,
        approach="analytic",
        holder="pod-c-w1",
        card_id="C-77",
        viewer=pub_v,
    )
    relay_items: list[dict[str, Any]] = [
        {
            "fact_id": "CTX-000001-tampered",
            "origin_seq": 1,
            "origin_pod_id": "pod-x",
            "fact_type": "PROVED",
            "target_key": "subgoal:Http.77",
            "scope_id": "public",
            "verify_receipt_sha": pub_sha,
            "verify_receipt_blob": "TAMPERED RECEIPT BODY",
            "payload": {"summary": "tampered relay blob"},
        }
    ]

    def _http_transport(
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> tuple[int, Mapping[str, str], bytes]:
        return (
            200,
            {"content-type": "application/json"},
            json.dumps({"facts": list(relay_items)}).encode("utf-8"),
        )

    http_c = cns_cortex_sync.HttpCortexDeltaSync(
        pod_c,
        "https://relay.swarmcns.ai",
        pod_id="pod-c",
        allowed_hosts=["relay.swarmcns.ai"],
        transport=_http_transport,
    )
    hw1 = cns_cortex_sync.sync_cortex_wave(pod_c, http_c, pod_id="pod-c", export_local=False, viewer=pub_v)
    assert hw1["ingested"] == 1
    assert hw1["superseded_leases"] == []

    # Authentic receipt bytes matching pub_sha -> supersedes cleanly!
    relay_items.append(
        {
            "fact_id": "CTX-000002-authentic",
            "origin_seq": 2,
            "origin_pod_id": "pod-a",
            "fact_type": "PROVED",
            "target_key": "subgoal:Http.77",
            "scope_id": "public",
            "verify_receipt_sha": pub_sha,
            "verify_receipt_blob": _pub_rcpt_p.read_text(encoding="utf-8"),
            "payload": {"summary": "authentic relay receipt"},
        }
    )
    hw2 = cns_cortex_sync.sync_cortex_wave(pod_c, http_c, pod_id="pod-c", export_local=False, viewer=pub_v)
    assert hw2["ingested"] == 1
    assert len(hw2["superseded_leases"]) == 1
    assert hw2["superseded_leases"][0]["status"] == "superseded"


# ---------------------------------------------------------------------------
# 4. Rank-Monotonic invalidate_dead_end with Verified Receipt Parity
# ---------------------------------------------------------------------------


def test_invalidate_dead_end_enforces_rank_monotonicity_and_receipt_parity(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "dead_end_ranks")
    pub_v = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    # (a) Rank 0 (claim) dead-end: rank-0 overturn succeeds, forged receipt overturn fails.
    de_r0 = cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="subgoal:DE-0",
        payload={"blocker": "unverified worker guess"},
        viewer=pub_v,
    )["fact"]["fact_id"]
    with pytest.raises(cns_cortex.CortexError, match="Unverified"):
        cns_cortex.invalidate_dead_end(
            repo,
            de_r0,
            actor="w1",
            reason="claiming kernel without receipt",
            overturn_rank="kernel",
            viewer=pub_v,
        )
    inv_r0 = cns_cortex.invalidate_dead_end(
        repo, de_r0, actor="lead", reason="unverified claim cleared", viewer=pub_v
    )
    assert inv_r0["invalidation"]["original_rank"] == 0
    assert inv_r0["invalidation"]["overturn_rank"] == 0

    # (b) Rank 1 (agreement) dead-end: rejects rank 0, accepts >=2 independent models (rank 1).
    de_r1 = cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="subgoal:DE-1",
        payload={"blocker": "two-model agreement", "epistemic_mark": "agreement"},
        viewer=pub_v,
    )["fact"]["fact_id"]
    with pytest.raises(cns_cortex.CortexError, match="lower-rank"):
        cns_cortex.invalidate_dead_end(
            repo, de_r1, actor="w1", reason="bare claim cannot beat agreement", viewer=pub_v
        )
    inv_r1 = cns_cortex.invalidate_dead_end(
        repo,
        de_r1,
        actor="panel",
        reason="new multi-model counter-construction",
        independent_models=["model-alpha", "model-beta"],
        viewer=pub_v,
    )
    assert inv_r1["invalidation"]["original_rank"] == 1
    assert inv_r1["invalidation"]["overturn_rank"] == 1

    # (c) Rank 2 (roundtrip) dead-end: rejects rank 1, accepts valid roundtrip receipt (rank 2).
    de_r2 = cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="subgoal:DE-2",
        payload={"blocker": "roundtrip verified blocker", "epistemic_mark": "roundtrip"},
        viewer=pub_v,
    )["fact"]["fact_id"]
    with pytest.raises(cns_cortex.CortexError, match="lower-rank"):
        cns_cortex.invalidate_dead_end(
            repo,
            de_r2,
            actor="panel",
            reason="agreement cannot overturn roundtrip",
            independent_models=["model-alpha", "model-beta"],
            viewer=pub_v,
        )
    src_hash = hashlib.sha256(b"formal statement v2").hexdigest()
    valid_rt = {
        "schema": cns_frontier.ROUNDTRIP_RECEIPT_SCHEMA,
        "direction": "formal_to_natural_to_formal",
        "subject_id": "subgoal:DE-2",
        "translator_family": "gemini",
        "checker_family": "claude",
        "blind": True,
        "cross_vendor": True,
        "deterministic_verifier": True,
        "equivalence_verified": True,
        "source_sha256": src_hash,
        "backtranslated_sha256": src_hash,
    }
    inv_r2 = cns_cortex.invalidate_dead_end(
        repo,
        de_r2,
        actor="verifier",
        reason="blind cross-vendor roundtrip overturn",
        roundtrip_receipt=valid_rt,
        viewer=pub_v,
    )
    assert inv_r2["invalidation"]["original_rank"] == 2
    assert inv_r2["invalidation"]["overturn_rank"] == 2
    assert inv_r2["invalidation"]["receipt_verified"] is True

    # (d) Rank 3 (kernel receipt) dead-end: rejects roundtrip (2 < 3) and forged SHA; accepts verified kernel receipt.
    _orig_p, orig_sha = _write_verify_receipt(repo, "specs/EPIC_001_TST/evidence/verify-de3-orig.log")
    de_r3 = cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="subgoal:DE-3",
        payload={"blocker": "kernel counterexample at n=0", "epistemic_mark": "kernel"},
        verify_receipt_sha=orig_sha,
        viewer=pub_v,
    )["fact"]["fact_id"]
    with pytest.raises(cns_cortex.CortexError, match="lower-rank"):
        cns_cortex.invalidate_dead_end(
            repo,
            de_r3,
            actor="verifier",
            reason="roundtrip cannot overturn kernel",
            roundtrip_receipt=valid_rt,
            viewer=pub_v,
        )
    with pytest.raises(cns_cortex.CortexError, match="Unverified or invalid receipt"):
        cns_cortex.invalidate_dead_end(
            repo,
            de_r3,
            actor="verifier",
            reason="forged kernel sha",
            verify_receipt_sha="sha256:" + "9" * 64,
            viewer=pub_v,
        )
    _over_p, over_sha = _write_verify_receipt(
        repo,
        "specs/EPIC_001_TST/evidence/verify-de3-overturn.log",
        card_id="S1-02",
    )
    inv_r3 = cns_cortex.invalidate_dead_end(
        repo,
        de_r3,
        actor="kernel-checker",
        reason="domain hypothesis corrected and kernel-verified",
        verify_receipt_sha=over_sha,
        viewer=pub_v,
    )
    assert inv_r3["invalidation"]["original_rank"] == 3
    assert inv_r3["invalidation"]["overturn_rank"] == 3
    assert inv_r3["invalidation"]["receipt_verified"] is True
    assert inv_r3["invalidation"]["verify_receipt_sha"] == over_sha


# ---------------------------------------------------------------------------
# 5. Independent On-Disk Receipt & Bakeoff Hash Verification in cns_skills
# ---------------------------------------------------------------------------


def test_admit_skill_requires_verified_on_disk_receipt_and_bakeoff_hashes(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "skills_repo")
    obs = cns_skills.record_observation(
        repo,
        "Run targeted unit checks on owned paths before full suite.",
        name="targeted-unit-checks",
        kind="skill",
        target_paths=["src/worker/runner.py"],
        epic_id="EPIC_001_TST",
        source_card_uid="EPIC_001_TST/S1-01",
    )
    obs_id = obs["observation_id"]

    # 1. Caller passes verify_receipt_ok=True, local_only=True, but NO receipt exists on disk -> DENIED!
    with pytest.raises(cns_skills.SkillsGateDeniedError) as e_no_rcpt:
        cns_skills.admit_skill(
            repo,
            obs_id,
            verify_receipt_ok=True,
            bakeoff_delta=0.20,
            local_only=True,
        )
    assert e_no_rcpt.value.reason == "deny_missing_verify_receipt"

    # 2. Failing receipt on disk -> still DENIED!
    fail_rcpt, _ = _write_verify_receipt(
        repo,
        "specs/EPIC_001_TST/evidence/verify-S1-01.log",
        status="FAIL",
        exit_code=1,
    )
    with pytest.raises(cns_skills.SkillsGateDeniedError) as e_fail_rcpt:
        cns_skills.admit_skill(
            repo,
            obs_id,
            verify_receipt_ok=True,
            bakeoff_delta=0.20,
            local_only=True,
        )
    assert e_fail_rcpt.value.reason == "deny_missing_verify_receipt"
    # Overwrite with a genuine PASS receipt (non-destructive overwrite, no deletion).
    ok_rcpt_path, ok_rcpt_sha = _write_verify_receipt(
        repo,
        "specs/EPIC_001_TST/evidence/verify-S1-01.log",
        status="PASS",
        exit_code=0,
    )

    # 3. Valid verify receipt on disk, but NO bakeoff report on disk -> DENIED!
    with pytest.raises(cns_skills.SkillsGateDeniedError) as e_no_bo:
        cns_skills.admit_skill(
            repo,
            obs_id,
            verify_receipt_ok=True,
            bakeoff_delta=0.20,
            local_only=True,
            verify_receipt_sha=ok_rcpt_sha,
        )
    assert e_no_bo.value.reason == "deny_no_bakeoff_improvement"

    # 4. Non-winning (tie) bakeoff report on disk -> DENIED!
    _write_bakeoff_report(repo, "bo-tie", winner="tie", delta=0.20)
    with pytest.raises(cns_skills.SkillsGateDeniedError) as e_tie_bo:
        cns_skills.admit_skill(
            repo,
            obs_id,
            verify_receipt_ok=True,
            bakeoff_delta=0.20,
            local_only=True,
            verify_receipt_sha=ok_rcpt_sha,
            bakeoff_report_id="bo-tie",
        )
    assert e_tie_bo.value.reason == "deny_no_bakeoff_improvement"

    # 5. Winning bakeoff report on disk, but caller supplies mismatched SHA-256 -> DENIED (even with human_approved=True)!
    bo_path, bo_sha = _write_bakeoff_report(repo, "bo-win-1", winner="stack_a", delta=0.22)
    with pytest.raises(cns_skills.SkillsGateDeniedError) as e_bad_sha:
        cns_skills.admit_skill(
            repo,
            obs_id,
            verify_receipt_ok=True,
            bakeoff_delta=0.22,
            human_approved=True,
            local_only=True,
            verify_receipt_sha="sha256:" + "0" * 64,
        )
    assert e_bad_sha.value.reason == "deny_missing_verify_receipt"

    with pytest.raises(cns_skills.SkillsGateDeniedError) as e_bad_bo_sha:
        cns_skills.admit_skill(
            repo,
            obs_id,
            verify_receipt_ok=True,
            bakeoff_delta=0.22,
            human_approved=True,
            local_only=True,
            verify_receipt_sha=ok_rcpt_sha,
            bakeoff_report_id="bo-win-1",
            bakeoff_report_sha="0" * 64,
        )
    assert e_bad_bo_sha.value.reason == "deny_no_bakeoff_improvement"

    # 6. Genuine on-disk PASS receipt + winning bakeoff report with matching hashes -> ADMITTED!
    admitted = cns_skills.admit_skill(
        repo,
        obs_id,
        verify_receipt_ok=True,
        bakeoff_delta=0.22,
        human_approved=False,
        local_only=True,
        verify_receipt_sha=ok_rcpt_sha,
        bakeoff_report_id="bo-win-1",
        bakeoff_report_sha=bo_sha,
    )
    assert admitted["status"] == "admitted"
    assert admitted["verify_receipt_sha256"] == ok_rcpt_sha.split(":", 1)[1]
    assert admitted["bakeoff_report_sha256"] == bo_sha
    assert cns_skills.verify_admitted_skills(repo)["ok"] is True

    # 7. Post-admission tampering of the on-disk bakeoff report is caught by verify_admitted_skills!
    bo_path.write_text('{"bakeoff_id": "bo-win-1", "winner": "none"}\n', encoding="utf-8")
    ver_after = cns_skills.verify_admitted_skills(repo)
    assert ver_after["ok"] is False
    assert "bakeoff_report_sha256_mismatch" in ver_after["tampered"][0]["reasons"]
    assert ok_rcpt_path.is_file()
