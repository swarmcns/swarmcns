# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for EPIC_067_LNS/S3-03: cns/hub.yaml lens: config, auto-mapping,
actions/cns-hub-report cns.hub.lens.v1 validation & Stage-2 attachment.
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
REPORTER_DIR = REPO_ROOT / "actions" / "cns-hub-report"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_hub  # noqa: E402

_spec = importlib.util.spec_from_file_location("cns_hub_report_lens", REPORTER_DIR / "report.py")
assert _spec is not None and _spec.loader is not None
report = importlib.util.module_from_spec(_spec)
sys.modules["cns_hub_report_lens"] = report
_spec.loader.exec_module(report)


def _base_manifest(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema_version": 1,
        "hub_opt_in": True,
        "slug": "swarmcns/demo-swarm",
        "title": "Demo Mission Swarm",
        "summary": "Public swarm testing declarative Hub Mission Lenses.",
        "mode": "open_build",
        "status": "active",
    }
    doc.update(overrides)
    return doc


def _sample_lens(**overrides: Any) -> dict[str, Any]:
    snap: dict[str, Any] = {
        "schema_version": "cns.hub.lens.v1",
        "generated_at": "2026-12-27T12:00:00Z",
        "lens_id": "lean-proof",
        "lens_kind": "lean-proof",
        "frontier_mode": "problem_solving",
        "headline_metric": "lemmas_proved",
        "headline_label": "Kernel-Verified Lemmas",
        "headline_value": "142/200",
        "sparkline": [10, 45, 92, 142],
        "gap_count": 3,
        "counts": {"total": 200, "solved": 142, "testing": 5, "ready": 50, "stuck": 3, "backtracked": 0, "blocked": 0},
        "epistemic_counts": {"kernel": 142, "roundtrip": 0, "agreement": 0, "claim": 58},
        "truncated": False,
        "blocks": [
            {
                "type": "kpi_strip",
                "title": "Frontier KPIs",
                "items": [{"label": "Proved", "value": "142/200", "tone": "solved"}],
            },
            {
                "type": "frontier_sparkline",
                "tracks": [{"label": "Main", "points": [10, 45, 92, 142], "href": "https://github.com/swarmcns/demo"}],
            },
            {
                "type": "solution_tree",
                "nodes": [{"node_id": "n1", "title": "Lemma A", "depth": 1, "state": "solved", "epistemic_mark": "kernel"}],
                "edges": [],
            },
            {
                "type": "gap_ledger",
                "gaps": [{"node_id": "g1", "title": "Gap 1", "epistemic_mark": "claim"}],
            },
        ],
    }
    snap.update(overrides)
    return snap


def _valid_proof_v1(*, passed: bool = True) -> dict[str, Any]:
    return {
        "verdict": "pass_verified" if passed else "fail_checks",
        "passed": passed,
        "strict_scope": True,
        "cards_total": 1,
        "cards_done": 1 if passed else 0,
        "receipts_total": 1,
        "receipts_valid": 1 if passed else 0,
        "receipts_drifted": 0,
        "cross_model_required": False,
        "cross_model_distinct": False,
        "signed_commits_required": False,
        "signed_commits_verified": False,
        "blast_radius_files": 1,
        "blast_radius_lines": 12,
        "base_policy_weakening_detected": False,
        "acceptance_tampered": False,
        "skeptic_override_present": False,
    }


def test_hub_manifest_lens_schema_parity() -> None:
    schema_path = REPO_ROOT / "docs" / "schemas" / "hub-protocol-v1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    lens_props = schema["properties"]["lens"]["properties"]
    assert schema["properties"]["lens"]["additionalProperties"] is False
    assert lens_props["default"]["enum"] == list(cns_hub.HUB_LENS_DEFAULTS)
    assert lens_props["headline_metric"]["enum"] == list(cns_hub.HUB_LENS_HEADLINE_METRICS)
    assert lens_props["headline_label"]["maxLength"] == cns_hub.HUB_LENS_HEADLINE_LABEL_MAX_CHARS


def test_hub_manifest_lens_auto_mapping_defaults() -> None:
    # lean4_kernel oracle -> lean-proof
    lean_m = _base_manifest(
        mode="research",
        evaluator={
            "kind": "github_action",
            "verification_oracle": "lean4_kernel",
            "lean_audit": {
                "locked_statement_path": "Main.lean",
                "locked_statement_sha256": "a" * 64,
                "non_vacuity_witness_path": "Witness.lean",
            },
        },
    )
    res_lean = cns_hub.validate_hub_manifest(lean_m)
    assert res_lean["ok"] is True
    assert res_lean["resolved_lens"] == {
        "default": "lean-proof",
        "headline_metric": "lemmas_proved",
        "headline_label": "Kernel-Verified Lemmas",
    }

    # mode: duel -> experiments-search
    duel_res = cns_hub.validate_hub_manifest(_base_manifest(mode="duel"))
    assert duel_res["resolved_lens"]["default"] == "experiments-search"
    assert duel_res["resolved_lens"]["headline_metric"] == "best_metric"

    # oracle: empirical_repro -> experiments-search
    emp_res = cns_hub.validate_hub_manifest(
        _base_manifest(mode="open_build", evaluator={"verification_oracle": "empirical_repro"})
    )
    assert emp_res["resolved_lens"]["default"] == "experiments-search"

    # mode: research (non-Lean) -> reasoning-dialectic
    rs_res = cns_hub.validate_hub_manifest(_base_manifest(mode="research"))
    assert rs_res["resolved_lens"]["default"] == "reasoning-dialectic"
    assert rs_res["resolved_lens"]["headline_metric"] == "resolved_questions"

    # open_build / bug_hunt / catalyst -> frontier
    for mode in ("open_build", "bug_hunt", "catalyst"):
        m_res = cns_hub.validate_hub_manifest(_base_manifest(mode=mode))
        assert m_res["ok"] is True
        assert m_res["resolved_lens"]["default"] == "frontier"
        assert m_res["resolved_lens"]["headline_metric"] == "cards_done"

    # Explicit lens: overrides auto-mapping
    ovr_res = cns_hub.validate_hub_manifest(
        _base_manifest(
            mode="open_build",
            lens={
                "default": "custom-declarative",
                "headline_metric": "acceptance_rate",
                "headline_label": "Verified Pass Rate",
            },
        )
    )
    assert ovr_res["ok"] is True
    assert ovr_res["resolved_lens"] == {
        "default": "custom-declarative",
        "headline_metric": "acceptance_rate",
        "headline_label": "Verified Pass Rate",
    }


def test_hub_manifest_lens_validation_rejects_bad_inputs() -> None:
    bad_type = cns_hub.validate_hub_manifest(_base_manifest(lens="lean-proof"))
    assert bad_type["ok"] is False
    assert bad_type["decision"] == "deny_invalid_schema"

    bad_extra = cns_hub.validate_hub_manifest(
        _base_manifest(lens={"default": "frontier", "script": "alert(1)"})
    )
    assert bad_extra["ok"] is False
    assert bad_extra["decision"] == "deny_invalid_schema"

    bad_enum = cns_hub.validate_hub_manifest(_base_manifest(lens={"default": "sandboxed_iframe"}))
    assert bad_enum["ok"] is False

    bad_metric = cns_hub.validate_hub_manifest(_base_manifest(lens={"headline_metric": "arbitrary_sql"}))
    assert bad_metric["ok"] is False

    bad_html = cns_hub.validate_hub_manifest(
        _base_manifest(lens={"headline_label": "<script>alert(1)</script>"})
    )
    assert bad_html["ok"] is False

    too_long = cns_hub.validate_hub_manifest(
        _base_manifest(lens={"headline_label": "x" * 81})
    )
    assert too_long["ok"] is False

    bidi = cns_hub.validate_hub_manifest(
        _base_manifest(lens={"headline_label": "Safe\u202eLabel"})
    )
    assert bidi["ok"] is False
    assert bidi["decision"] == "deny_bidi_or_ctrl"

    priv = cns_hub.validate_hub_manifest(
        _base_manifest(lens={"headline_label": "internal/private/secret"})
    )
    assert priv["ok"] is False
    assert priv["decision"] == "deny_secret_or_priv06"


def test_reporter_validates_lens_and_rejects_unsafe_payloads(tmp_path: Path) -> None:
    snap = _sample_lens()
    cleaned, raw_bytes, digest = report.validate_hub_lens_payload(snap)
    assert cleaned["schema_version"] == "cns.hub.lens.v1"
    assert len(digest) == 64
    assert len(raw_bytes) <= report.MAX_LENS_RAW_BYTES

    gz = report.gzip_lens_snapshot(raw_bytes)
    assert len(gz) <= report.MAX_LENS_GZIP_BYTES
    assert json.loads(gzip.decompress(gz).decode("utf-8"))["lens_kind"] == "lean-proof"

    # Reject wrong schema
    with pytest.raises(report.ReporterError):
        report.validate_hub_lens_payload(_sample_lens(schema_version="cns.hub.lens.v2"))

    # Reject Tier-2 sandboxed_iframe
    with pytest.raises(report.ReporterError):
        report.validate_hub_lens_payload(_sample_lens(kind="sandboxed_iframe"))

    # Reject forbidden iframe / script / HTML / event handler
    for bad_text in (
        "<iframe src='https://evil.test'></iframe>",
        "<script>alert(1)</script>",
        "javascript:alert(1)",
        "click onerror=alert(1)",
    ):
        with pytest.raises(report.ReporterError):
            report.validate_hub_lens_payload(_sample_lens(headline_label=bad_text))

    # Reject unsafe href URL
    bad_href = _sample_lens(
        blocks=[
            {
                "type": "frontier_sparkline",
                "tracks": [{"label": "Bad", "points": [1, 2], "href": "javascript:alert(1)"}],
            }
        ]
    )
    with pytest.raises(report.ReporterError):
        report.validate_hub_lens_payload(bad_href)

    # Reject unknown primitive block type
    with pytest.raises(report.ReporterError):
        report.validate_hub_lens_payload(_sample_lens(blocks=[{"type": "raw_html_widget"}]))

    # Reject PRIV-06 path leak
    with pytest.raises(report.ReporterError):
        report.validate_hub_lens_payload(_sample_lens(headline_label="See .cns-local/notes.md"))

    # Reject oversize > 512 KiB
    oversize = _sample_lens(headline_label="a" * 10, extra="x" * (report.MAX_LENS_RAW_BYTES + 10))
    with pytest.raises(report.ReporterError) as exc_info:
        report.validate_hub_lens_payload(oversize)
    assert exc_info.value.code == "lens_too_large"

    # Refuse symlinked snapshot file
    real_file = tmp_path / "lens.json"
    real_file.write_text(json.dumps(snap), encoding="utf-8")
    link_file = tmp_path / "lens-link.json"
    link_file.symlink_to(real_file)
    with pytest.raises(report.ReporterError):
        report.load_hub_lens_file(str(link_file))


def test_reporter_attaches_lens_only_on_verified_stage2_attestations() -> None:
    snap = _sample_lens()
    common_kwargs: dict[str, Any] = {
        "swarm_slug": "swarmcns/demo-swarm",
        "repo_full_name": "swarmcns/demo-swarm",
        "github_repo_id": 12345,
        "default_branch": "main",
        "workflow_run_id": 2002,
        "run_attempt": 1,
        "runner_environment": "github-hosted",
        "triggering_info": {
            "triggering_run_id": 1001,
            "triggering_workflow_path": ".github/workflows/cns-hub-eval.yml",
            "head_sha": "a" * 40,
        },
        "pr_info": {
            "pr_number": 7,
            "pr_author_id": 42,
            "pr_author_handle": "alice",
            "base_sha": "b" * 40,
            "head_sha": "a" * 40,
        },
        "eval_v1": {
            "kind": "github_action",
            "verification_oracle": "lean4_kernel",
            "metric_name": "lemmas_proved",
            "metric_value": 142,
            "metric_direction": "maximize",
            "passed": True,
            "weight_class": "open",
            "provisional_window_days": 0,
            "telemetry_trust": "none",
        },
        "rig_json": {"ide": "antigravity", "models": ["gemini"], "harness_source": "local"},
        "auto_merge_mode": "pr_eval_only",
        "lens_payload": snap,
    }

    env_obj, raw_bytes, _digest = report.build_canonical_attestation(
        proof_v1=_valid_proof_v1(passed=True),
        **common_kwargs,
    )
    assert env_obj["lens"]["schema_version"] == "cns.hub.lens.v1"
    assert env_obj["lens"]["headline_value"] == "142/200"
    assert len(raw_bytes) <= report.MAX_RAW_ENVELOPE_BYTES

    # Failed Stage-1 proof MUST NOT attach a lens snapshot
    with pytest.raises(report.ReporterError) as exc_fail:
        report.build_canonical_attestation(
            proof_v1=_valid_proof_v1(passed=False),
            **common_kwargs,
        )
    assert exc_fail.value.code == "unverified_lens_rejected"

    # fast_gate / unranked MUST NOT attach a lens snapshot
    fast_kwargs = dict(common_kwargs)
    fast_kwargs["eval_v1"] = {**common_kwargs["eval_v1"], "eval_mode": "fast_gate", "ranked_eligible": False}
    with pytest.raises(report.ReporterError) as exc_fast:
        report.build_canonical_attestation(
            proof_v1=_valid_proof_v1(passed=True),
            **fast_kwargs,
        )
    assert exc_fast.value.code == "unverified_lens_rejected"


def test_action_yml_and_generate_lens_cli_invocation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    action_text = (REPORTER_DIR / "action.yml").read_text(encoding="utf-8")
    for token in ("include-lens:", "lens-id:", "lens-snapshot:", "lens-repo-root:", "lens-path:", "lens-sha256:"):
        assert token in action_text

    # Fake cns CLI binary outputting valid cns.hub.lens.v1 JSON
    fake_cns = tmp_path / "cns"
    snap = _sample_lens(lens_id="frontier", lens_kind="frontier", frontier_mode="delivery")
    fake_cns.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "assert sys.argv[1:5] == ['frontier', 'export', '--format', 'hub-lens'], sys.argv\n"
        f"print(json.dumps({snap!r}))\n",
        encoding="utf-8",
    )
    fake_cns.chmod(0o755)
    cleaned, _raw, _sha = report.generate_hub_lens_via_cli(
        tmp_path,
        lens_id="frontier",
        cns_bin=str(fake_cns),
    )
    assert cleaned["lens_kind"] == "frontier"

    # Invalid lens-id rejected before subprocess execution
    with pytest.raises(report.ReporterError):
        report.generate_hub_lens_via_cli(tmp_path, lens_id="../etc/passwd", cns_bin=str(fake_cns))

    # post_lens_snapshot posts gzipped snapshot to /api/v1/swarms/:slug/lens
    seen: dict[str, Any] = {}

    def _fake_http(url: str, *, method: str = "GET", headers: Any = None, body: Any = None, timeout: int = 20, allow_local: bool = False):
        seen["url"] = url
        seen["method"] = method
        seen["headers"] = dict(headers or {})
        seen["body"] = body
        return (201, {"ok": True}, {})

    monkeypatch.setattr(report, "_http_json", _fake_http)
    gz = report.gzip_lens_snapshot(_raw)
    status, body = report.post_lens_snapshot("https://hub.swarmcns.ai", "swarmcns/demo-swarm", gz, "oidc.jwt.tok")
    assert status == 201
    assert body["ok"] is True
    assert seen["method"] == "POST"
    assert seen["url"] == "https://hub.swarmcns.ai/api/v1/swarms/swarmcns/demo-swarm/lens"
    assert seen["headers"]["Content-Encoding"] == "gzip"
    assert seen["headers"]["Authorization"] == "Bearer oidc.jwt.tok"
