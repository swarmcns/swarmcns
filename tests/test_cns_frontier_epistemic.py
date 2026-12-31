"""Tests for EPIC_067_LNS/S1-02: 4-Tier Epistemic Verification Marks & cns_frontier_status MCP Tool."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_frontier  # noqa: E402
import cns_mcp  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _init_repo(tmp_path: Path, *, with_config: str = "") -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg = with_config or "modules: []\n"
    (repo / "cns" / "cns_repo_config.yaml").write_text(cfg, encoding="utf-8")
    return repo


def _call_tool(
    server: cns_mcp.CnsMcpServer,
    name: str,
    arguments: dict[str, object],
    *,
    req_id: int = 1,
) -> tuple[bool, dict[str, object]]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    res = resp["result"]
    payload = json.loads(res["content"][0]["text"])
    return bool(res.get("isError")), payload


def _valid_roundtrip_receipt(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "schema": cns_frontier.ROUNDTRIP_RECEIPT_SCHEMA,
        "subject_id": "lean:Main.theorem_a",
        "direction": "formal_to_natural_to_formal",
        "translator_model": "claude-3-7-sonnet",
        "checker_model": "gemini-2.5-pro",
        "blind": True,
        "deterministic_verifier": "lean4-ast-eq",
        "equivalence_verdict": "equivalent",
        "source_sha256": "a" * 64,
        "backtranslated_sha256": "a" * 64,
    }
    base.update(overrides)
    return base


def _write_verify_receipt_log(
    path: Path,
    *,
    card: str = "S1-02",
    epic_name: str = "EPIC_067_LNS",
    status: str = "PASS",
    exit_code: int = 0,
    owned_sha: str = "b" * 64,
) -> str:
    content = "\n".join(
        [
            "EOS Verification Receipt",
            "Receipt Schema: v2",
            f"Card: {card}",
            f"Epic: {epic_name}",
            "Agent: verifier",
            "Claim Epoch: 1",
            "Git HEAD: " + "c" * 40,
            f"Owned Files SHA-256: {owned_sha}",
            'Command Argv JSON: ["pytest", "-q"]',
            "Command: pytest -q",
            f"Status: {status}",
            f"Exit Code: {exit_code}",
            "Finished (UTC): 2026-12-27T16:00:00Z",
            "Duration (s): 1.25",
            "--- STDOUT ---",
            "1 passed in 1.25s",
            "",
        ]
    )
    path.write_text(content, encoding="utf-8")
    return epic.hash_evidence_target(path)


# ---------------------------------------------------------------------------
# 1. Complete 4-tier epistemic lattice algebra
# ---------------------------------------------------------------------------


def test_epistemic_lattice_full_algebra_and_monotonicity() -> None:
    marks = ("claim", "agreement", "roundtrip", "kernel")

    # Rank order & glyphs
    assert [cns_frontier.epistemic_rank(m) for m in marks] == [0, 1, 2, 3]
    assert cns_frontier.epistemic_glyph("kernel") == "\u26d3"
    assert cns_frontier.epistemic_glyph("roundtrip") == "\u2713"
    assert cns_frontier.epistemic_glyph("agreement") == "\u2248"
    assert cns_frontier.epistemic_glyph("claim") == ""
    assert cns_frontier.epistemic_rank("bogus") == 0
    assert cns_frontier.epistemic_glyph("bogus") == ""

    # Partial order checks
    for i, a in enumerate(marks):
        for j, b in enumerate(marks):
            assert cns_frontier.epistemic_at_least(a, b) is (i >= j)
            assert cns_frontier.can_promote_epistemic_mark(b, a) is (i >= j)
            assert cns_frontier.can_promote_epistemic_mark(b, a, allow_downgrade=True) is True
            # Commutativity & idempotence of join/meet
            assert cns_frontier.strongest_epistemic_mark(a, b) == cns_frontier.strongest_epistemic_mark(b, a)
            assert cns_frontier.weakest_epistemic_mark(a, b) == cns_frontier.weakest_epistemic_mark(b, a)
        assert cns_frontier.strongest_epistemic_mark(a, a) == a
        assert cns_frontier.weakest_epistemic_mark(a, a) == a
        assert cns_frontier.strongest_epistemic_mark(a, "claim") == a
        assert cns_frontier.strongest_epistemic_mark(a, "kernel") == "kernel"
        assert cns_frontier.weakest_epistemic_mark(a, "kernel") == a
        assert cns_frontier.weakest_epistemic_mark(a, "claim") == "claim"

    # Associativity across all triples
    for a in marks:
        for b in marks:
            for c in marks:
                assert cns_frontier.strongest_epistemic_mark(
                    cns_frontier.strongest_epistemic_mark(a, b), c
                ) == cns_frontier.strongest_epistemic_mark(
                    a, cns_frontier.strongest_epistemic_mark(b, c)
                )
                assert cns_frontier.weakest_epistemic_mark(
                    cns_frontier.weakest_epistemic_mark(a, b), c
                ) == cns_frontier.weakest_epistemic_mark(
                    a, cns_frontier.weakest_epistemic_mark(b, c)
                )

    # Fold helpers & fail-closed empty handling
    assert cns_frontier.fold_strongest_epistemic_mark([]) == "claim"
    assert cns_frontier.fold_weakest_epistemic_mark([]) == "claim"
    assert cns_frontier.fold_strongest_epistemic_mark(["claim", "agreement", "roundtrip"]) == "roundtrip"
    assert cns_frontier.fold_weakest_epistemic_mark(["kernel", "roundtrip", "agreement"]) == "agreement"


# ---------------------------------------------------------------------------
# 2. Blind cross-vendor round-trip receipt contract & parser
# ---------------------------------------------------------------------------


def test_roundtrip_receipt_validator_and_downgrades(tmp_path: Path) -> None:
    # Valid blind cross-vendor receipt earns roundtrip (✓)
    ok = cns_frontier.validate_roundtrip_receipt(_valid_roundtrip_receipt())
    assert ok["valid"] is True
    assert ok["epistemic_mark"] == "roundtrip"
    assert ok["epistemic_glyph"] == "\u2713"
    assert ok["translator_family"] == "anthropic_claude"
    assert ok["checker_family"] == "google_gemini"
    assert ok["cross_vendor"] is True
    assert ok["blind"] is True
    assert ok["reasons"] == []

    # Same vendor family (two Claude models) -> rejected & downgraded to claim
    same_vendor = cns_frontier.validate_roundtrip_receipt(
        _valid_roundtrip_receipt(translator_model="claude-3-7-sonnet", checker_model="claude-opus-4")
    )
    assert same_vendor["valid"] is False
    assert same_vendor["epistemic_mark"] == "claim"
    assert "same_vendor_family" in same_vendor["reasons"]

    # Distinct open-weight vendor labs (DeepSeek vs Qwen) pass cross-vendor verification
    diff_open = cns_frontier.validate_roundtrip_receipt(
        _valid_roundtrip_receipt(translator_model="deepseek-r1", checker_model="qwen-2.5")
    )
    assert diff_open["valid"] is True
    assert diff_open["translator_family"] == "deepseek"
    assert diff_open["checker_family"] == "alibaba_qwen"
    assert diff_open["cross_vendor"] is True

    # Same open-weight vendor family (two DeepSeek models) -> rejected & downgraded to claim
    same_open = cns_frontier.validate_roundtrip_receipt(
        _valid_roundtrip_receipt(translator_model="deepseek-r1", checker_model="deepseek-chat")
    )
    assert same_open["valid"] is False
    assert same_open["epistemic_mark"] == "claim"
    assert "same_vendor_family" in same_open["reasons"]

    # Non-blind cross-vendor agreement -> honestly downgraded to agreement (≈)
    non_blind = cns_frontier.validate_roundtrip_receipt(_valid_roundtrip_receipt(blind=False))
    assert non_blind["valid"] is False
    assert non_blind["epistemic_mark"] == "agreement"
    assert non_blind["epistemic_glyph"] == "\u2248"
    assert "checker_not_blind" in non_blind["reasons"]

    # Missing deterministic verifier on cross-vendor receipt -> downgraded to agreement
    no_det = cns_frontier.validate_roundtrip_receipt(_valid_roundtrip_receipt(deterministic_verifier=""))
    assert no_det["valid"] is False
    assert no_det["epistemic_mark"] == "agreement"
    assert "missing_deterministic_verifier" in no_det["reasons"]

    # Explicit non-equivalence -> claim
    not_eq = cns_frontier.validate_roundtrip_receipt(_valid_roundtrip_receipt(equivalence_verdict="not_equivalent"))
    assert not_eq["valid"] is False
    assert not_eq["epistemic_mark"] == "claim"
    assert "equivalence_not_equivalent" in not_eq["reasons"]

    # Hash mismatch -> claim
    mismatch = cns_frontier.validate_roundtrip_receipt(
        _valid_roundtrip_receipt(source_sha256="a" * 64, backtranslated_sha256="b" * 64)
    )
    assert mismatch["valid"] is False
    assert mismatch["epistemic_mark"] == "claim"
    assert "roundtrip_hash_mismatch" in mismatch["reasons"]

    # Invalidated receipt -> claim
    inv = cns_frontier.validate_roundtrip_receipt(_valid_roundtrip_receipt(invalidated=True))
    assert inv["valid"] is False
    assert inv["epistemic_mark"] == "claim"
    assert "receipt_invalidated" in inv["reasons"]

    # Invalid schema -> claim
    bad_schema = cns_frontier.validate_roundtrip_receipt(_valid_roundtrip_receipt(schema="other.v0"))
    assert bad_schema["valid"] is False
    assert bad_schema["epistemic_mark"] == "claim"
    assert "invalid_schema" in bad_schema["reasons"]

    # Unknown vendor -> claim
    unk_vendor = cns_frontier.validate_roundtrip_receipt(_valid_roundtrip_receipt(checker_model="mystery-llm-9"))
    assert unk_vendor["valid"] is False
    assert unk_vendor["epistemic_mark"] == "claim"
    assert "unknown_checker_family" in unk_vendor["reasons"]

    # File path & JSON string parsing + symlink refusal + oversized refusal
    good_file = tmp_path / "rt.json"
    good_file.write_text(json.dumps(_valid_roundtrip_receipt()), encoding="utf-8")
    parsed_file = cns_frontier.parse_roundtrip_receipt(good_file)
    assert parsed_file["valid"] is True and parsed_file["epistemic_mark"] == "roundtrip"

    parsed_str = cns_frontier.parse_roundtrip_receipt(json.dumps(_valid_roundtrip_receipt()))
    assert parsed_str["valid"] is True and parsed_str["epistemic_mark"] == "roundtrip"

    bad_json = cns_frontier.parse_roundtrip_receipt("{not-json")
    assert bad_json["valid"] is False and "invalid_json" in bad_json["reasons"]

    sym = tmp_path / "rt-link.json"
    os.symlink(good_file, sym)
    sym_res = cns_frontier.parse_roundtrip_receipt(sym)
    assert sym_res["valid"] is False and "symlink_refused" in sym_res["reasons"]

    big_file = tmp_path / "rt-big.json"
    big_file.write_bytes(b" " * (cns_frontier.MAX_ROUNDTRIP_RECEIPT_BYTES + 1))
    big_res = cns_frontier.parse_roundtrip_receipt(big_file)
    assert big_res["valid"] is False and "receipt_too_large" in big_res["reasons"]


# ---------------------------------------------------------------------------
# 3. Read-only constitutional cns_proof receipt inspection & evidence grading
# ---------------------------------------------------------------------------


def test_read_only_proof_verify_receipt_and_evidence_classification(tmp_path: Path) -> None:
    log_path = tmp_path / "verify-S1-02-20261227.log"
    recorded_hash = _write_verify_receipt_log(log_path)

    ok = cns_frontier.inspect_proof_verify_receipt(
        log_path,
        recorded_hash=recorded_hash,
        expected_card_id="S1-02",
        expected_epic_name="EPIC_067_LNS",
    )
    assert ok["valid"] is True
    assert ok["epistemic_mark"] == "kernel"
    assert ok["epistemic_glyph"] == "\u26d3"
    assert ok["hash_matches"] is True
    assert ok["reasons"] == []

    # Tampered hash -> rejected to claim
    bad_hash = cns_frontier.inspect_proof_verify_receipt(
        log_path,
        recorded_hash="0" * 64,
        expected_card_id="S1-02",
        expected_epic_name="EPIC_067_LNS",
    )
    assert bad_hash["valid"] is False
    assert bad_hash["epistemic_mark"] == "claim"
    assert "hash_mismatch" in bad_hash["reasons"]

    # Card mismatch -> rejected to claim
    bad_card = cns_frontier.inspect_proof_verify_receipt(
        log_path,
        recorded_hash=recorded_hash,
        expected_card_id="S9-99",
        expected_epic_name="EPIC_067_LNS",
    )
    assert bad_card["valid"] is False
    assert bad_card["epistemic_mark"] == "claim"
    assert "card_mismatch" in bad_card["reasons"]

    # Non-zero exit code -> rejected to claim
    fail_log = tmp_path / "verify-fail.log"
    fail_hash = _write_verify_receipt_log(fail_log, status="FAIL", exit_code=1)
    bad_exit = cns_frontier.inspect_proof_verify_receipt(fail_log, recorded_hash=fail_hash)
    assert bad_exit["valid"] is False
    assert bad_exit["epistemic_mark"] == "claim"
    assert "status_not_pass" in bad_exit["reasons"]
    assert "nonzero_exit_code" in bad_exit["reasons"]

    # Symlink refused
    sym = tmp_path / "verify-sym.log"
    os.symlink(log_path, sym)
    sym_res = cns_frontier.inspect_proof_verify_receipt(sym, recorded_hash=recorded_hash)
    assert sym_res["valid"] is False and "symlink_refused" in sym_res["reasons"]

    # classify_epistemic_evidence enforces honest lattice grading
    c_kernel = cns_frontier.classify_epistemic_evidence(
        verify_receipt={"valid": True, "status": "PASS", "exit_code": 0, "hash_matches": True},
        roundtrip_receipt=_valid_roundtrip_receipt(),
        independent_models=["claude", "gemini"],
    )
    assert c_kernel["epistemic_mark"] == "kernel"
    assert "verify_receipt" in c_kernel["evidence_sources"]

    c_rt = cns_frontier.classify_epistemic_evidence(
        roundtrip_receipt=_valid_roundtrip_receipt(),
        independent_models=["claude", "gemini"],
    )
    assert c_rt["epistemic_mark"] == "roundtrip"

    c_agg = cns_frontier.classify_epistemic_evidence(
        roundtrip_receipt=_valid_roundtrip_receipt(blind=False),
    )
    assert c_agg["epistemic_mark"] == "agreement"

    c_inv = cns_frontier.classify_epistemic_evidence(
        verify_receipt={"valid": True, "status": "PASS", "exit_code": 0, "hash_matches": True},
        invalidate_mark=True,
    )
    assert c_inv["epistemic_mark"] == "claim"
    assert c_inv["reasons"] == ["mark_invalidated"]


def test_stream_receipt_honesty_and_delivery_roundtrip_summary(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="epistemic-check",
        node_id="n:valid-rt",
        state="solved",
        epistemic_mark="roundtrip",
        outcome="pass",
        scope_id="public",
        meta={"roundtrip_receipt": _valid_roundtrip_receipt()},
    )
    # Attach an INVALID roundtrip receipt claiming roundtrip -> MUST downgrade to claim!
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="epistemic-check",
        node_id="n:forged-rt",
        state="solved",
        epistemic_mark="roundtrip",
        outcome="pass",
        scope_id="public",
        meta={"roundtrip_receipt": _valid_roundtrip_receipt(translator_model="gpt-4o", checker_model="gpt-4.1")},
    )
    # Attach a valid kernel receipt dict -> stays kernel
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="epistemic-check",
        node_id="n:valid-kernel",
        state="solved",
        epistemic_mark="kernel",
        outcome="pass",
        scope_id="public",
        meta={"verify_receipt": {"valid": True, "status": "PASS", "exit_code": 0, "hash_matches": True}},
    )
    # Attach an INVALID kernel receipt dict claiming kernel -> MUST downgrade to claim!
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="epistemic-check",
        node_id="n:forged-kernel",
        state="solved",
        epistemic_mark="kernel",
        outcome="pass",
        scope_id="public",
        meta={"verify_receipt": {"valid": False, "status": "FAIL", "exit_code": 1}},
    )

    pub = cns_storage.ViewerContext.public_only()
    lens = cns_frontier.build_lens(repo, "epistemic-check", viewer=pub)
    by_id = {n["node_id"]: n for n in lens["nodes"]}
    assert by_id["n:valid-rt"]["epistemic_mark"] == "roundtrip"
    assert by_id["n:forged-rt"]["epistemic_mark"] == "claim"
    assert by_id["n:valid-kernel"]["epistemic_mark"] == "kernel"
    assert by_id["n:forged-kernel"]["epistemic_mark"] == "claim"

    summ = lens["epistemic_summary"]
    assert summ["total"] == 4
    assert summ["counts"] == {"claim": 2, "agreement": 0, "roundtrip": 1, "kernel": 1}
    assert summ["verified_count"] == 2
    assert summ["verified_rate"] == 0.5
    assert summ["kernel_rate"] == 0.25
    assert summ["highest_mark"] == "kernel"
    assert summ["weakest_solved_mark"] == "claim"
    assert summ["lattice_order"] == ["kernel", "roundtrip", "agreement", "claim"]

    # Delivery fallback card with valid roundtrip receipt gets roundtrip mark
    del_repo = _init_repo(tmp_path / "del")
    work_dir = del_repo / "specs" / "EPIC_099_DEL" / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (del_repo / "specs" / "EPIC_099_DEL" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_099_DEL\ntitle: Delivery\nstatus: active\n---\n",
        encoding="utf-8",
    )
    (work_dir / "R-01.md").write_text(
        "\n".join(
            [
                "---",
                "id: R-01",
                'title: "Roundtrip card"',
                'status: "done"',
                f"roundtrip_receipt: {json.dumps(_valid_roundtrip_receipt())}",
                "---",
                "",
                "# R-01",
            ]
        ),
        encoding="utf-8",
    )
    del_lens = cns_frontier.build_lens(del_repo, "delivery", viewer=pub)
    assert del_lens["nodes"][0]["epistemic_mark"] == "roundtrip"
    assert del_lens["epistemic_summary"]["counts"]["roundtrip"] == 1


# ---------------------------------------------------------------------------
# 4. MCP tool cns_frontier_status: profile matrix, PRIV-06 & scope isolation
# ---------------------------------------------------------------------------


def test_mcp_frontier_status_profile_matrix_and_core_20_unchanged(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    spec = cns_mcp.TOOL_REGISTRY["cns_frontier_status"]
    assert spec.tier == "read"
    assert spec.effect_class == "read"
    assert spec.idempotent_hint is True
    assert spec.open_world_hint is False
    assert spec.input_schema["additionalProperties"] is False
    assert "cns_frontier_status" not in cns_mcp.CORE_PROFILE_TOOLS
    assert "cns_frontier_status" not in cns_mcp.CLOUD_WORKER_PROFILE_TOOLS
    assert len(cns_mcp.CORE_PROFILE_TOOLS) == 20
    assert len(cns_mcp.CLOUD_WORKER_PROFILE_TOOLS) == 14
    assert len(cns_mcp.TOOL_REGISTRY) == 96

    expected_counts = {
        "readonly": 51,
        "owner_readonly": 51,
        "inbox_only": 2,
        "cloud_worker": 14,
        "core": 20,
        "cos": 93,
        "full": 96,
    }
    for prof, exp_n in expected_counts.items():
        srv = cns_mcp.CnsMcpServer(repo, profile=prof)
        listed = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        names = {t["name"] for t in listed}
        assert len(names) == exp_n, f"profile={prof} expected={exp_n} got={len(names)}"
        if prof in ("readonly", "owner_readonly", "cos", "full"):
            assert "cns_frontier_status" in names
        else:
            assert "cns_frontier_status" not in names


def test_mcp_frontier_status_priv06_and_viewer_scope_isolation(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)

    # Public node with valid roundtrip receipt
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="mcp-lens",
        node_id="pub:rt-1",
        state="solved",
        epistemic_mark="roundtrip",
        outcome="pass",
        scope_id="public",
        meta={"roundtrip_receipt": _valid_roundtrip_receipt()},
    )
    # Private failing nodes (trigger Gap Ledger if leaked!)
    for i in range(3):
        cns_frontier.emit_frontier_event(
            repo,
            lens_id="mcp-lens",
            node_id="priv:gap-secret",
            state="testing",
            outcome="fail",
            error_signature=f"SECRET_PRIV_CANARY_{i}",
            scope_id="local_private",
        )
    # Uncleared custom scope failing nodes (must never leak counts!)
    for i in range(3):
        cns_frontier.emit_frontier_event(
            repo,
            lens_id="mcp-lens",
            node_id="tenant:hidden-gap",
            state="testing",
            outcome="fail",
            error_signature=f"TENANT_SECRET_CANARY_{i}",
            scope_id="tenant:hidden",
        )

    ro_srv = cns_mcp.CnsMcpServer(repo, profile="readonly")
    oro_srv = cns_mcp.CnsMcpServer(repo, profile="owner_readonly")
    cos_srv = cns_mcp.CnsMcpServer(repo, profile="cos")
    full_srv = cns_mcp.CnsMcpServer(repo, profile="full")

    # 1. readonly strictly hides local_private and tenant:hidden with zero count leakage
    is_err, ro_res = _call_tool(ro_srv, "cns_frontier_status", {"exclude_private": False})
    assert is_err is False and ro_res["ok"] is True
    assert ro_res["exclude_private"] is True
    assert ro_res["counts"]["total"] == 1
    assert ro_res["counts"]["stuck"] == 0
    assert ro_res["gap_ledger"] == []
    assert ro_res["epistemic_summary"]["counts"]["roundtrip"] == 1
    assert sum(b["total"] for b in ro_res["sparkline"]) == 1
    ro_txt = json.dumps(ro_res)
    assert "SECRET_PRIV_CANARY" not in ro_txt
    assert "TENANT_SECRET_CANARY" not in ro_txt
    assert "hidden_count" not in ro_res
    assert "locked_count" not in ro_res

    # 2. owner_readonly enforces exclude_private=True when requested, and solo owner sees local_private (never tenant:hidden)
    is_err, oro_pub = _call_tool(oro_srv, "cns_frontier_status", {"lens_id": "mcp-lens", "exclude_private": True})
    assert is_err is False and oro_pub["ok"] is True
    assert oro_pub["exclude_private"] is True
    assert oro_pub["counts"]["total"] == 1
    assert len(oro_pub["nodes"]) == 1
    assert oro_pub["nodes"][0]["node_id"] == "pub:rt-1"

    is_err, oro_local = _call_tool(oro_srv, "cns_frontier_status", {"lens_id": "mcp-lens"})
    assert is_err is False and oro_local["ok"] is True
    assert oro_local["exclude_private"] is False
    assert oro_local["counts"]["total"] == 2
    assert "TENANT_SECRET_CANARY" not in json.dumps(oro_local)

    # 3. cos with exclude_private=True filters local_private cleanly
    is_err, cos_pub = _call_tool(cos_srv, "cns_frontier_status", {"exclude_private": True})
    assert is_err is False and cos_pub["counts"]["total"] == 1
    assert "SECRET_PRIV_CANARY" not in json.dumps(cos_pub)

    # 4. solo local cos sees public + local_private (2 total, 1 gap), still NOT uncleared tenant:hidden!
    is_err, cos_local = _call_tool(cos_srv, "cns_frontier_status", {"exclude_private": False})
    assert is_err is False and cos_local["counts"]["total"] == 2
    assert cos_local["counts"]["stuck"] == 1
    assert len(cos_local["gap_ledger"]) == 1
    assert cos_local["gap_ledger"][0]["node_id"] == "priv:gap-secret"
    assert "TENANT_SECRET_CANARY" not in json.dumps(cos_local)

    # 5. scopes filter narrows without ever widening
    is_err, narrowed = _call_tool(
        full_srv,
        "cns_frontier_status",
        {"scopes": ["public", "tenant:hidden"], "lens_id": "mcp-lens"},
    )
    assert is_err is False and narrowed["counts"]["total"] == 1
    assert "TENANT_SECRET_CANARY" not in json.dumps(narrowed)

    # 6. gaps_only=True returns only stuck nodes
    is_err, gaps_res = _call_tool(full_srv, "cns_frontier_status", {"gaps_only": True})
    assert is_err is False and gaps_res["ok"] is True
    assert [n["node_id"] for n in gaps_res["nodes"]] == ["priv:gap-secret"]

    # 7. Invalid lens_id and nonexistent custom lens refused cleanly
    _is_err, bad_lens = _call_tool(ro_srv, "cns_frontier_status", {"lens_id": "../evil"})
    assert bad_lens["ok"] is False and bad_lens["error"] == "invalid_lens_id"
    assert bad_lens["outcome_state"] == "refused"

    _is_err, miss_lens = _call_tool(ro_srv, "cns_frontier_status", {"lens_id": "does-not-exist"})
    assert miss_lens["ok"] is False and miss_lens["error"] == "lens_not_found"
    assert miss_lens["outcome_state"] == "refused"


def test_frontier_epistemic_zero_sqlite_import() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(FRAMEWORK_DIR)!r}); "
                "import cns_frontier; "
                "cns_frontier.strongest_epistemic_mark('claim', 'roundtrip'); "
                "cns_frontier.validate_roundtrip_receipt({}); "
                "assert 'sqlite3' not in sys.modules, 'sqlite3 imported!'"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0
