"""Tests for DEC-01-02 cns_llm_router.call_decision_api(), finops pricing & micro-reserve."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_finops  # noqa: E402
import cns_llm_router  # noqa: E402


def test_finops_pricing_and_infer_cost_tier() -> None:
    entry = cns_finops.DEFAULT_PRICING_FALLBACK["models"]["gemini-decision-2"]
    assert entry["input_per_1m"] == 0.10
    assert entry["output_per_1m"] == 0.00
    assert cns_llm_router.infer_cost_tier("gemini", "gemini-decision-2") == "low"


def test_dynamic_micro_reserve_formula_and_oversize_rejection() -> None:
    payload = b"x" * 25_000
    q_count = 25
    info = cns_llm_router.estimate_decision_micro_reserve(payload, q_count)
    est = math.ceil(len(payload) / 2.5) + (q_count * 32)
    assert info["est_input_tokens"] == est
    assert info["max_window_ceiling_usd"] == 0.026215
    expected_reserve = min(math.ceil(est * 1.15) * (0.10 / 1_000_000.0) + 0.0001, 0.026215)
    assert abs(info["reserve_usd"] - expected_reserve) < 1e-8
    assert info["reserve_usd"] < 0.05

    # Exact ceiling clamp near max window.
    near_max = b"a" * 650_000
    info_max = cns_llm_router.estimate_decision_micro_reserve(near_max, 10)
    assert info_max["reserve_usd"] == 0.026215

    # Above 262,144 est. tokens fails closed locally.
    with pytest.raises(cns_llm_router.DecisionInputTooLargeError):
        cns_llm_router.estimate_decision_micro_reserve(b"a" * 660_000, 1)


def test_call_decision_api_success_ssrf_timeout_circuit_and_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cns_llm_router.reset_circuit_breakers()
    cns_llm_router.reset_budget_reservations()
    monkeypatch.setenv("GEMINI_API_KEY", "test-fake-key-for-unit-tests")

    # SSRF / disallowed scheme or host rejected before HTTP.
    bad = cns_llm_router.call_decision_api(
        shared_input="hi",
        questions=[{"id": "q1", "type": "noul", "instructions": "flag?"}],
        base_url="http://127.0.0.1:8080/v1beta/decisions",
    )
    assert bad["ok"] is False and bad["status"] == "deny_ssrf"

    bad_host = cns_llm_router.call_decision_api(
        shared_input="hi",
        questions=[{"id": "q1", "type": "noul", "instructions": "flag?"}],
        base_url="https://evil.example.com/v1beta/decisions",
    )
    assert bad_host["ok"] is False and bad_host["status"] == "deny_ssrf"

    # Successful mocked transport via _send_http_json (no live network).
    seen_calls: list[dict] = []

    def _ok_send(url, payload, headers, **kwargs):
        seen_calls.append({"url": url, "payload": payload, "headers": headers, "kwargs": kwargs})
        return (
            {
                "model": "gemini-decision-2",
                "calibrated": True,
                "answers": {"q1": {"noul": 0.91, "confidence": 0.94}},
                "usage": {"input_tokens": 2000, "output_tokens": 0},
            },
            200,
            "",
            "",
        )

    monkeypatch.setattr(cns_llm_router, "_send_http_json", _ok_send)
    ok = cns_llm_router.call_decision_api(
        shared_input="hello",
        questions=[{"id": "q1", "type": "noul", "instructions": "flag?"}],
        repo_root=tmp_path,
        caps_cfg={"max_usd_per_day": 0.05},  # Would fail under $0.50 flat reserve!
        max_usd_per_batch=0.05,
        resolve_dns=False,
    )
    assert ok["ok"] is True
    assert ok["output_tokens"] == 0
    assert abs(ok["cost_usd"] - 0.0002) < 1e-8
    assert seen_calls[0]["url"] == cns_llm_router.DECISION_ENDPOINT_URL
    assert seen_calls[0]["kwargs"]["timeout_seconds"] == 2.0

    # Batch timeout defaults to 10.0s.
    cns_llm_router.call_decision_api(
        shared_input="batch",
        questions=[{"id": "q1", "type": "noul", "instructions": "flag?"}],
        is_batch=True,
        resolve_dns=False,
    )
    assert seen_calls[1]["kwargs"]["timeout_seconds"] == 10.0

    # Tight budget cap blocks before HTTP.
    calls_before = len(seen_calls)
    over = cns_llm_router.call_decision_api(
        shared_input="hello",
        questions=[{"id": "q1", "type": "noul", "instructions": "flag?"}],
        repo_root=tmp_path,
        max_usd_per_batch=0.00001,
        resolve_dns=False,
    )
    assert over["ok"] is False and over["status"] == "deny_budget"
    assert len(seen_calls) == calls_before

    # Timeout -> timeout_abstain; 3 failures trip circuit breaker.
    monkeypatch.setattr(
        cns_llm_router,
        "_send_http_json",
        lambda *_a, **_kw: (None, None, "transport_error", "Could not reach gemini (timed out)"),
    )
    for _ in range(cns_llm_router.CIRCUIT_BREAKER_THRESHOLD):
        t_res = cns_llm_router.call_decision_api(
            shared_input="hello",
            questions=[{"id": "q1", "type": "noul", "instructions": "flag?"}],
            repo_root=tmp_path,
            resolve_dns=False,
        )
        assert t_res["ok"] is False and t_res["status"] == "timeout_abstain"

    cb_res = cns_llm_router.call_decision_api(
        shared_input="hello",
        questions=[{"id": "q1", "type": "noul", "instructions": "flag?"}],
        repo_root=tmp_path,
        resolve_dns=False,
    )
    assert cb_res["ok"] is False and cb_res["status"] == "circuit_open"
    cns_llm_router.reset_circuit_breakers()
    cns_llm_router.reset_budget_reservations()
