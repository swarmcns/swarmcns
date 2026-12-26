# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for SwarmCNS Hub protocol schema, cns/hub.yaml Thin-Repo allowlist,
offline gates, submission bundle allowlist projections, and Lean 4 #90-#95 parity.
"""

from __future__ import annotations

import ast
import itertools
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
LEAN_DIR = REPO_ROOT / "formal" / "lean"
SCHEMA_PATH = REPO_ROOT / "docs" / "schemas" / "hub-protocol-v1.schema.json"

if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_hub  # noqa: E402
import cns_trust  # noqa: E402


def _base_manifest(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema_version": 1,
        "hub_opt_in": True,
        "slug": "acme/polyglot-json-repair",
        "title": "Streaming JSON Repair Gauntlet",
        "summary": "Zero-dep streaming JSON repair passing 120 blind torture cases.",
        "mode": "duel",
        "status": "active",
        "editorial_lane": "community",
        "continuous_frontier": False,
        "min_cns_version": "2.10.0",
        "tags": ["python", "rust", "json"],
        "maintainers": ["acme-maintainer"],
        "join_policy": {
            "access": "open_fork_pr",
            "accepting_contributors": True,
            "auto_eval_fork_prs": True,
            "auto_merge_mode": "none",
            "author_slot_prefix": "bots/u",
            "trusted_skeptic_source": "",
            "require_cns_proof": True,
            "require_cross_model": False,
            "require_signed_commits": False,
            "min_cred_tier": "any",
            "max_active_claims_per_contributor": 2,
            "max_diff_files": 40,
            "max_diff_lines": 2500,
        },
        "evaluator": {
            "kind": "github_action",
            "verification_oracle": "deterministic_sandbox",
            "provisional_window_days": 0,
            "workflow": ".github/workflows/cns-hub-eval.yml",
            "metric_name": "holdout_pass_rate",
            "metric_direction": "maximize",
            "deterministic_seed": True,
            "holdout_protected": True,
            "replay_artifact": False,
            "runner_metered": False,
            "tie_breaker": ["verified_cost_usd", "wall_clock_s"],
            "compute_profile": "cpu_micro",
        },
        "weight_classes": ["open", "efficiency", "local_open_weight", "bot_bracket"],
        "cred_policy": {
            "award_on": ["verified_pr_merge", "duel_podium", "skeptic_defect_catch"],
            "require_telemetry_disclosure": False,
        },
        "bounty_meta": {
            "enabled": False,
            "sponsor_name": "",
            "currency": "USD",
            "amount_display": "",
            "payout_rail": "algora",
            "payout_url": "",
            "terms_url": "",
        },
    }
    doc.update(overrides)
    return doc


def _init_thin_repo(tmp_path: Path, *, posture: str = "public", write_hub_yaml: bool = True) -> Path:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"runtime: cli\nprivacy:\n  repo_posture: {posture}\n",
        encoding="utf-8",
    )
    if write_hub_yaml:
        (repo / "cns" / "hub.yaml").write_text(
            "\n".join(
                [
                    "schema_version: 1",
                    "hub_opt_in: true",
                    "slug: acme/demo-duel",
                    "title: Demo Duel",
                    "summary: Clean thin-repo Hub duel manifest.",
                    "mode: duel",
                    "status: active",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
    return repo


# ---------------------------------------------------------------------------
# 1. Schema structure & zero-network purity
# ---------------------------------------------------------------------------


def test_hub_protocol_schema_strictness() -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert schema["additionalProperties"] is False
    props = schema["properties"]
    assert props["mode"]["enum"] == list(cns_hub.HUB_MODES)
    assert props["status"]["enum"] == list(cns_hub.HUB_STATUSES)
    assert props["editorial_lane"]["enum"] == list(cns_hub.HUB_EDITORIAL_LANES)
    assert props["weight_classes"]["items"]["enum"] == list(cns_hub.HUB_WEIGHT_CLASSES)
    assert props["evaluator"]["properties"]["verification_oracle"]["enum"] == list(
        cns_hub.HUB_VERIFICATION_ORACLES
    )
    assert props["join_policy"]["properties"]["auto_merge_mode"]["enum"] == list(
        cns_hub.HUB_AUTO_MERGE_MODES
    )
    assert props["bounty_meta"]["properties"]["payout_rail"]["enum"] == list(cns_hub.HUB_PAYOUT_RAILS)
    for key in ("join_policy", "evaluator", "external_refs", "cred_policy", "bounty_meta"):
        assert props[key]["additionalProperties"] is False
    assert props["evaluator"]["properties"]["lean_audit"]["additionalProperties"] is False


def test_cns_hub_has_zero_network_or_subprocess_imports() -> None:
    src = (FRAMEWORK_DIR / "cns_hub.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    banned_roots = {"http", "socket", "ssl", "requests", "httpx", "aiohttp", "subprocess", "ftplib", "smtplib"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in banned_roots
                assert not alias.name.startswith("urllib.request")
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in banned_roots
            assert not node.module.startswith("urllib.request")


# ---------------------------------------------------------------------------
# 2. Thin-Repo cns/hub.yaml allowlist & fail-closed checks
# ---------------------------------------------------------------------------


def test_thin_repo_hub_yaml_allowed_and_exec_or_symlink_blocked(tmp_path: Path) -> None:
    assert "hub.yaml" in cns_trust.PRESERVED_UNHASHED_EOS_FILES

    # Clean Thin-Repo with cns/hub.yaml
    clean_repo = _init_thin_repo(tmp_path / "clean", posture="public", write_hub_yaml=True)
    res_clean = cns_trust.verify_repo_security(clean_repo, include_global=False)
    assert res_clean["ok"] is True, res_clean
    assert res_clean["critical_findings"] == []
    assert res_clean["warnings"] == []
    assert res_clean.get("status") == "clean_unvendored"

    # Executable cns/hub.py fails closed as critical
    exec_repo = _init_thin_repo(tmp_path / "exec", posture="public", write_hub_yaml=True)
    (exec_repo / "cns" / "hub.py").write_text("print('hi')\n", encoding="utf-8")
    res_exec = cns_trust.verify_repo_security(exec_repo, include_global=False)
    assert res_exec["ok"] is False
    assert any("hub.py" in msg for msg in res_exec["critical_findings"])

    # Symlinked cns/hub.yaml fails closed as critical
    sym_repo = _init_thin_repo(tmp_path / "sym", posture="public", write_hub_yaml=False)
    outside = tmp_path / "outside.yaml"
    outside.write_text("schema_version: 1\n", encoding="utf-8")
    (sym_repo / "cns" / "hub.yaml").symlink_to(outside)
    res_sym = cns_trust.verify_repo_security(sym_repo, include_global=False)
    assert res_sym["ok"] is False
    assert any("symlink" in msg.lower() for msg in res_sym["critical_findings"])

    # load_and_validate_hub_manifest also rejects symlinked hub.yaml
    hub_sym = cns_hub.load_and_validate_hub_manifest(sym_repo)
    assert hub_sym["ok"] is False
    assert hub_sym["decision"] == "deny_exec_or_symlink_in_cns"


# ---------------------------------------------------------------------------
# 3. Manifest parser & validator (positive, negative, valid-pass)
# ---------------------------------------------------------------------------


def test_valid_manifest_passes_all_modes_and_lean_audit(tmp_path: Path) -> None:
    repo = _init_thin_repo(tmp_path, posture="public")
    res = cns_hub.validate_hub_manifest(_base_manifest(), repo_root=repo, cns_version="2.10.0")
    assert res["ok"] is True, res["errors"]
    assert res["decision"] == "allow_manifest"
    assert res["verified_org_pending"] is False

    # Lean 4 oracle manifest with required lean_audit
    lean_manifest = _base_manifest(mode="research", continuous_frontier=True)
    lean_manifest["evaluator"]["verification_oracle"] = "lean4_kernel"
    lean_manifest["evaluator"]["provisional_window_days"] = 7
    lean_manifest["evaluator"]["lean_audit"] = {
        "locked_statement_path": "formal/ChallengeStatement.lean",
        "locked_statement_sha256": "a" * 64,
        "non_vacuity_witness_path": "formal/NonVacuityWitness.lean",
        "non_vacuity_mode": "hyp_witness",
        "allowed_axioms": ["propext", "Classical.choice", "Quot.sound"],
        "ban_native_decide": True,
    }
    lean_manifest["external_refs"] = {
        "erdos_id": "42",
        "arxiv_query": "ti:streaming",
        "formal_conjectures_id": "fc-42",
        "doi": "10.5281/zenodo.123456",
    }
    res_lean = cns_hub.validate_hub_manifest(lean_manifest, repo_root=repo)
    assert res_lean["ok"] is True, res_lean["errors"]

    # skeptic_verified with trusted_skeptic_source
    sk_manifest = _base_manifest()
    sk_manifest["join_policy"]["auto_merge_mode"] = "skeptic_verified"
    sk_manifest["join_policy"]["trusted_skeptic_source"] = "cns-skeptic-ci"
    res_sk = cns_hub.validate_hub_manifest(sk_manifest, repo_root=repo)
    assert res_sk["ok"] is True, res_sk["errors"]


@pytest.mark.parametrize("posture", ["private_may_publish", "private_team", "local_only"])
def test_non_public_posture_fails_closed(tmp_path: Path, posture: str) -> None:
    repo = _init_thin_repo(tmp_path / posture, posture=posture)
    res = cns_hub.load_and_validate_hub_manifest(repo)
    assert res["ok"] is False
    assert res["decision"] == "deny_non_public_posture"


def test_manifest_size_line_exec_schema_and_sanitizer_rejections() -> None:
    # > 80 lines
    too_many_lines = "\n".join(f"# line {i}" for i in range(82)) + "\nschema_version: 1\n"
    _, parse_errs, _ = cns_hub.parse_hub_manifest_text(too_many_lines)
    assert any("80 line" in e for e in parse_errs)

    # > 16 KiB
    too_big = "title: " + ("x" * (16 * 1024 + 10)) + "\n"
    _, size_errs, _ = cns_hub.parse_hub_manifest_text(too_big)
    assert any("byte limit" in e for e in size_errs)

    # Executable key & unknown key rejected
    exec_doc = _base_manifest()
    exec_doc["cmd"] = "rm -rf /"
    res_exec = cns_hub.validate_hub_manifest(exec_doc)
    assert res_exec["ok"] is False
    assert res_exec["decision"] == "deny_invalid_schema"
    assert any("Executable field" in e for e in res_exec["errors"])

    # skeptic_verified without trusted_skeptic_source
    sk_bad = _base_manifest()
    sk_bad["join_policy"]["auto_merge_mode"] = "skeptic_verified"
    assert cns_hub.validate_hub_manifest(sk_bad)["ok"] is False

    # lean4_kernel missing lean_audit / bad ban_native_decide
    lean_bad = _base_manifest()
    lean_bad["evaluator"]["verification_oracle"] = "lean4_kernel"
    assert cns_hub.validate_hub_manifest(lean_bad)["decision"] == "deny_invalid_schema"

    # Secret pattern hit
    fake_gh_token = "ghp_" + ("A1b2C3d4E5f6G7h8I9j0K1l2" * 1)
    sec_doc = _base_manifest(summary=f"Do not leak {fake_gh_token}")
    res_sec = cns_hub.validate_hub_manifest(sec_doc)
    assert res_sec["ok"] is False
    assert res_sec["decision"] == "deny_secret_or_priv06"

    # Local home path hit
    home_doc = _base_manifest(summary="Built at /Users/alice/secret/repo")
    res_home = cns_hub.validate_hub_manifest(home_doc)
    assert res_home["ok"] is False
    assert res_home["decision"] == "deny_secret_or_priv06"

    # Static PRIV-06 hit
    priv_doc = _base_manifest(summary="See .cns-local/private/notes.md")
    res_priv = cns_hub.validate_hub_manifest(priv_doc)
    assert res_priv["ok"] is False
    assert res_priv["decision"] == "deny_secret_or_priv06"

    # BiDi / invisible tag character hit
    bidi_doc = _base_manifest(title="Clean\u202eTitle")
    res_bidi = cns_hub.validate_hub_manifest(bidi_doc)
    assert res_bidi["ok"] is False
    assert res_bidi["decision"] == "deny_bidi_or_ctrl"

    tag_doc = _base_manifest(title="Hidden\U000e0041Tag")
    assert cns_hub.validate_hub_manifest(tag_doc)["decision"] == "deny_bidi_or_ctrl"

    # HTML tag rejected
    html_doc = _base_manifest(title="<b>Click</b>")
    assert cns_hub.validate_hub_manifest(html_doc)["decision"] == "deny_invalid_schema"


def test_bounty_url_offline_vs_direct_verified_org_split() -> None:
    ok_named = cns_hub.validate_bounty_url("https://algora.io/acme/bounties/1", payout_rail="algora")
    assert ok_named["ok"] is True
    assert ok_named["verified_org_pending"] is False

    ok_org = cns_hub.validate_bounty_url("https://bounties.example.org/issue-1", payout_rail="direct_verified_org")
    assert ok_org["ok"] is True
    assert ok_org["verified_org_pending"] is True

    # Manifest surfaces verified_org_pending
    doc = _base_manifest()
    doc["bounty_meta"] = {
        "enabled": True,
        "sponsor_name": "Example Org",
        "currency": "USD",
        "amount_display": "$500",
        "payout_rail": "direct_verified_org",
        "payout_url": "https://bounties.example.org/issue-1",
        "terms_url": "https://example.org/terms",
    }
    res = cns_hub.validate_hub_manifest(doc)
    assert res["ok"] is True
    assert res["verified_org_pending"] is True

    # Bad URLs rejected
    bad_urls = [
        ("http://algora.io/acme", "algora"),
        ("https://evil.example.com/acme", "algora"),
        ("https://127.0.0.1/bounty", "direct_verified_org"),
        ("https://localhost/bounty", "direct_verified_org"),
        ("https://bit.ly/3xyz", "direct_verified_org"),
        ("https://user:pass@algora.io/acme", "algora"),
        ("https://example.org/pay?addr=0x" + ("a" * 40), "direct_verified_org"),
    ]
    for url, rail in bad_urls:
        bad = cns_hub.validate_bounty_url(url, payout_rail=rail)
        assert bad["ok"] is False, (url, rail, bad)


# ---------------------------------------------------------------------------
# 4. Submission bundle builder allowlist & leak gating
# ---------------------------------------------------------------------------


def test_submission_bundle_allowlist_and_telemetry_opt_in() -> None:
    proof_in = {
        "verdict": "pass_verified",
        "passed": True,
        "source_id": "EPIC_001/S1-01",
        "head_sha": "a" * 40,
        "base_sha": "b" * 40,
        "pr_number": 42,
        "raw_diff": "SECRET DIFF /Users/alice/private.txt",
        "cards": [
            {
                "id": "S1-01",
                "status": "done",
                "receipt": {
                    "status": "PASS",
                    "exit_code": 0,
                    "receipt_sha256": "sha256:" + ("c" * 64),
                    "git_head": "a" * 40,
                    "command": "pytest /Users/alice/secret",
                },
            }
        ],
        "blast_radius": {"in_scope": ["a.py"], "total_files": 1, "protected_escapes": [], "unowned_non_protected": []},
        "cross_model_distinct": True,
        "signed_commits": {"enabled": True, "ok": True},
        "merge_confidence": {"level": "HIGH"},
    }
    race_in = {
        "fork_sha": "d" * 40,
        "manifest_path": "/Users/alice/.cns-local/worktree_races/r1.json",
        "slots": [
            {
                "slot": 1,
                "label": "fast",
                "head_sha": "e" * 40,
                "worktree_path": "/Users/alice/wt/s1",
                "port_base": 4100,
                "verify_state": "verified",
                "verify_receipt": {"receipt_sha256": "sha256:" + ("f" * 64)},
            }
        ],
    }

    # Without telemetry opt-in & without full OIDC -> unranked_local, no telemetry
    res_local = cns_hub.build_hub_submission_bundle(
        slug="acme/demo",
        proof_result=proof_in,
        race_result=race_in,
        oidc_verified=True,
        head_sha_bound=False,
        pr_proof_passed=True,
    )
    assert res_local["ok"] is True
    assert res_local["decision"] == "allow_unranked_local_no_telemetry"
    assert res_local["eval_trust"] == "unranked_local"
    b = res_local["bundle"]
    assert "telemetry" not in b
    dumped = json.dumps(b)
    assert "raw_diff" not in dumped
    assert "command" not in dumped
    assert "worktree_path" not in dumped
    assert "manifest_path" not in dumped
    assert "port_base" not in dumped
    assert "/Users/alice" not in dumped

    # With telemetry opt-in & full OIDC -> ci_oidc_verified + self_reported_local telemetry
    lb_pub = {
        "filters": {"include_private": False},
        "summary": {"billing_mode": "api", "cost_basis": "estimated", "total_tokens": 1200, "total_cost_usd": 0.042},
    }
    res_ci = cns_hub.build_hub_submission_bundle(
        slug="acme/demo",
        proof_result=proof_in,
        race_result=race_in,
        include_telemetry=True,
        finops_leaderboard=lb_pub,
        oidc_verified=True,
        head_sha_bound=True,
        pr_proof_passed=True,
    )
    assert res_ci["ok"] is True
    assert res_ci["decision"] == "allow_ci_oidc_with_telemetry"
    assert res_ci["eval_trust"] == "ci_oidc_verified"
    assert res_ci["bundle"]["telemetry"]["telemetry_trust"] == "self_reported_local"
    assert res_ci["bundle"]["telemetry"]["include_private"] is False
    assert res_ci["bundle"]["telemetry"]["is_public_share"] is True

    marker = cns_hub.format_submission_comment_marker(res_ci["bundle"])
    assert marker.startswith(cns_hub.HUB_SUBMISSION_MARKER_PREFIX)
    assert marker.endswith(cns_hub.HUB_SUBMISSION_MARKER_SUFFIX)

    # Reject finops leaderboard containing private rows
    with pytest.raises(ValueError, match="include_private"):
        cns_hub.build_hub_submission_bundle(
            slug="acme/demo",
            include_telemetry=True,
            finops_leaderboard={"filters": {"include_private": True}, "summary": {}},
        )

    # Leak in raw_extra denies export via gate #91
    res_leak = cns_hub.build_hub_submission_bundle(
        slug="acme/demo",
        raw_extra={"note": "leaked .cns-local/private/key.age"},
    )
    assert res_leak["ok"] is False
    assert res_leak["decision"] == "deny_priv06_leak"
    assert res_leak["bundle"] is None


# ---------------------------------------------------------------------------
# 5. Python-vs-Lean truth-table parity (#90-#95) & auto-merge detailed gate
# ---------------------------------------------------------------------------


_LEAN_ARM_RE = re.compile(r"^\s*\|\s*([a-z,\s]+?)\s*=>\s*[A-Za-z0-9_]+\.([a-z0-9_]+)\s*$")


def _parse_lean_bool_table(module_name: str, expected_arity: int) -> dict[tuple[bool, ...], str]:
    path = LEAN_DIR / "CnsFormal" / f"{module_name}.lean"
    assert path.is_file(), f"Missing {path}"
    text = path.read_text(encoding="utf-8")
    assert "sorry" not in text
    assert not re.search(r"^\s*axiom\s+", text, re.MULTILINE)
    assert "native_decide" not in text
    assert "Lean.ofReduceBool" not in text

    table: dict[tuple[bool, ...], str] = {}
    for line in text.splitlines():
        m = _LEAN_ARM_RE.match(line)
        if not m:
            continue
        lhs_tokens = [tok.strip() for tok in m.group(1).split(",")]
        if len(lhs_tokens) != expected_arity:
            continue
        if not all(t in ("true", "false") for t in lhs_tokens):
            continue
        key = tuple(t == "true" for t in lhs_tokens)
        assert key not in table, f"Duplicate Lean arm {key} in {module_name}"
        table[key] = m.group(2)
    return table


@pytest.mark.parametrize(
    ("module_name", "arity", "expected_states", "py_fn"),
    [
        ("HubManifestPolicyGateMatrix", 6, 64, cns_hub.evaluate_hub_manifest_policy_gate),
        ("HubSubmissionExportGateMatrix", 7, 128, cns_hub.evaluate_hub_submission_export_gate),
        ("HubDuelEligibilityGateMatrix", 6, 64, cns_hub.evaluate_hub_duel_eligibility_gate),
        ("HubJoinSandboxGateMatrix", 6, 64, cns_hub.evaluate_hub_join_sandbox_gate),
        ("HubOracleCredibilityGateMatrix", 8, 256, cns_hub.evaluate_hub_oracle_credibility_gate),
        ("HubAutoMergeGateMatrix", 7, 128, cns_hub.evaluate_hub_auto_merge_gate),
    ],
)
def test_python_lean_truth_table_parity(
    module_name: str, arity: int, expected_states: int, py_fn: Any
) -> None:
    root_lean = (LEAN_DIR / "CnsFormal.lean").read_text(encoding="utf-8")
    assert f"import CnsFormal.{module_name}" in root_lean

    table = _parse_lean_bool_table(module_name, arity)
    assert len(table) == expected_states
    for args in itertools.product((False, True), repeat=arity):
        assert table[args] == py_fn(*args), f"Mismatch in {module_name} for {args}"


def test_export_cns_tables_to_lean_check_passes() -> None:
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "export_cns_tables_to_lean.py"), "--check"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_auto_merge_gate_detailed_all_eight_invariants() -> None:
    base = {
        "mode": "author_slot_dir",
        "head_sha_matches": True,
        "base_branch_is_default": True,
        "workflow_path_and_sha_ok": True,
        "protected_or_non_100644_touched": False,
        "slot_user_id_matches": True,
        "provisional_window_elapsed": True,
        "auto_merge_paused": False,
        "skeptic_self_declared_or_overridden": False,
    }
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**base)["allow"] is True

    # Mode none / pr_eval_only never auto-merges
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "mode": "none"})["allow"] is False
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "mode": "pr_eval_only"})["allow"] is False

    # Each of the 8 preconditions blocks auto-merge when violated
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "auto_merge_paused": True})["allow"] is False
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "head_sha_matches": False})["allow"] is False
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "base_branch_is_default": False})["allow"] is False
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "workflow_path_and_sha_ok": False})["allow"] is False
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "protected_or_non_100644_touched": True})["allow"] is False
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "slot_user_id_matches": False})["allow"] is False
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "mode": "lean_oracle", "provisional_window_elapsed": False})["allow"] is False
    assert cns_hub.evaluate_hub_auto_merge_gate_detailed(**{**base, "mode": "skeptic_verified", "skeptic_self_declared_or_overridden": True})["allow"] is False
