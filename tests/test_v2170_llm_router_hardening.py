"""Unit & adversarial tests for S1-01: LLM Router SSRF pinning, atomic spend reservation & self-hosted wire traits."""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_finops  # noqa: E402
import cns_hub_client  # noqa: E402
import cns_llm_router  # noqa: E402
import cns_models  # noqa: E402
import cns_secret_patterns  # noqa: E402
import cns_webhooks  # noqa: E402


def _init_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    return repo


class _FakeResp:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status
        self.headers = {"Content-Type": "application/json"}

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args: Any) -> None:
        return None


def test_ssrf_ip_pinning_handlers_and_no_env_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://evil-proxy.example.com:8080")
    monkeypatch.setenv("HTTPS_PROXY", "http://evil-proxy.example.com:8080")

    # Remote HTTPS opener installs _PinnedSSRFHTTPSHandler and _NoRedirectHandler and bypasses ambient proxies.
    # Note: OpenerDirector.add_handler(ProxyHandler({})) drops empty proxy handlers (zero proxy_*_open hooks),
    # guaranteeing ambient HTTP_PROXY/HTTPS_PROXY are never consulted.
    https_opener = cns_llm_router._build_llm_opener(
        is_loopback=False,
        pinned_ips={"api.example.com": "93.184.216.34"},
        disable_env_proxy=True,
    )
    handler_types = [type(h) for h in https_opener.handlers]
    assert cns_webhooks._PinnedSSRFHTTPSHandler in handler_types
    assert cns_llm_router._NoRedirectHandler in handler_types
    for h in https_opener.handlers:
        if isinstance(h, urllib.request.ProxyHandler):
            assert h.proxies == {}
    assert "http" not in https_opener.handle_open
    pinned_https = next(h for h in https_opener.handlers if isinstance(h, cns_webhooks._PinnedSSRFHTTPSHandler))
    assert pinned_https._pinned_ips == {"api.example.com": "93.184.216.34"}

    # Loopback opener installs _PinnedLoopbackHTTPHandler with pinned IP and no ambient proxies.
    lb_opener = cns_llm_router._build_llm_opener(
        is_loopback=True,
        pinned_ips={"localhost": "127.0.0.1"},
        disable_env_proxy=True,
    )
    lb_types = [type(h) for h in lb_opener.handlers]
    assert cns_hub_client._PinnedLoopbackHTTPHandler in lb_types
    assert cns_llm_router._NoRedirectHandler in lb_types
    for h in lb_opener.handlers:
        if isinstance(h, urllib.request.ProxyHandler):
            assert h.proxies == {}
    pinned_lb = next(h for h in lb_opener.handlers if isinstance(h, cns_hub_client._PinnedLoopbackHTTPHandler))
    assert pinned_lb._pinned_ips == {"localhost": "127.0.0.1"}


def test_localhost_non_loopback_dns_and_metadata_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fake_bad_localhost(host: str, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", int(port or 8000)))]

    monkeypatch.setattr(cns_llm_router.socket, "getaddrinfo", _fake_bad_localhost)
    with pytest.raises(cns_llm_router.LlmRouterSSRFError) as exc_info:
        cns_llm_router.validate_outbound_llm_url("http://localhost:8000/v1", provider="vllm")
    assert exc_info.value.code == "ssrf_non_loopback_resolution"

    # Good localhost resolves strictly to 127.0.0.1 and returns pinned IP.
    def _fake_good_localhost(host: str, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", int(port or 8000)))]

    monkeypatch.setattr(cns_llm_router.socket, "getaddrinfo", _fake_good_localhost)
    url, ips = cns_llm_router.resolve_and_validate_outbound_llm_url("http://localhost:8000/v1", provider="vllm")
    assert url == "http://localhost:8000/v1"
    assert ips == ["127.0.0.1"]

    # Cloud metadata IPs blocked forever even when allow_private_lan_cidrs includes broad space.
    for meta_url in (
        "https://169.254.169.254/latest/meta-data/",
        "https://100.100.100.200/latest/meta-data/",
        "https://[fe80::1]/v1",
        "https://[fd00:ec2::254]/v1",
        "https://metadata.google.internal/v1",
    ):
        with pytest.raises(cns_llm_router.LlmRouterSSRFError):
            cns_llm_router.validate_outbound_llm_url(
                meta_url,
                provider="vllm",
                allow_private_lan_cidrs=("10.0.0.0/8", "169.254.0.0/16", "fe80::/10"),
                allow_insecure_lan_http=True,
                resolve_dns=False,
            )


def test_redirect_302_and_307_blocked() -> None:
    handler = cns_llm_router._NoRedirectHandler()
    req = urllib.request.Request("https://api.example.com/v1/chat/completions", method="POST")
    for code in (301, 302, 307, 308):
        with pytest.raises(cns_llm_router.LlmRouterSSRFError) as exc_info:
            handler.redirect_request(req, None, code, "Redirect", {}, "https://attacker.example.com/steal")
        assert exc_info.value.code == "ssrf_redirect_blocked"


def test_private_lan_cidr_pin_opt_in_requires_https_unless_explicit() -> None:
    with pytest.raises(cns_llm_router.LlmRouterSSRFError):
        cns_llm_router.validate_outbound_llm_url(
            "http://10.0.1.5:8000/v1",
            provider="vllm",
            allow_private_lan_cidrs=("10.0.1.0/24",),
            allow_insecure_lan_http=False,
            resolve_dns=False,
        )
    url, ips = cns_llm_router.resolve_and_validate_outbound_llm_url(
        "http://10.0.1.5:8000/v1",
        provider="vllm",
        allow_private_lan_cidrs=("10.0.1.0/24",),
        allow_insecure_lan_http=True,
        resolve_dns=False,
    )
    assert url == "http://10.0.1.5:8000/v1"
    assert ips == ["10.0.1.5"]
    with pytest.raises(cns_llm_router.LlmRouterSSRFError):
        cns_llm_router.validate_outbound_llm_url(
            "https://10.0.9.5:8000/v1",
            provider="vllm",
            allow_private_lan_cidrs=("10.0.1.0/24",),
            resolve_dns=False,
        )


def test_50_thread_atomic_budget_reservation_never_overshoots(tmp_path: Path) -> None:
    cns_llm_router.reset_budget_reservations()
    repo = _init_git_repo(tmp_path)
    cap_usd = 0.05
    per_call_worst = 0.01
    allowed_count = 0
    denied_count = 0
    lock = threading.Lock()
    barrier = threading.Barrier(50)

    def _worker() -> None:
        nonlocal allowed_count, denied_count
        barrier.wait()
        res_id, ev = cns_llm_router._reserve_budget_atomic(
            repo,
            caps_cfg={},
            worst_case_usd=per_call_worst,
            burst_id="burst-50",
            max_usd_per_burst=cap_usd,
            is_paid=True,
        )
        if res_id is not None and ev["within_caps"]:
            with lock:
                allowed_count += 1
            time.sleep(0.02)
            cns_llm_router._reconcile_budget_reservation(
                repo,
                res_id,
                actual_cost_usd=per_call_worst,
                committed=True,
                burst_id="burst-50",
            )
        else:
            with lock:
                denied_count += 1

    threads = [threading.Thread(target=_worker) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert allowed_count == 5, f"Expected exactly 5 allowed calls under $0.05 cap, got {allowed_count}"
    assert denied_count == 45
    assert allowed_count * per_call_worst <= cap_usd + 1e-12
    cns_llm_router.reset_budget_reservations()


def test_fail_closed_on_finops_ledger_read_error_for_paid_bursts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_llm_router.reset_budget_reservations()
    repo = _init_git_repo(tmp_path)
    import cns_device

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("corrupted usage_ledger.json")

    monkeypatch.setattr(cns_device, "summarize_rolling_24h_usage", _boom)
    res_id, ev = cns_llm_router._reserve_budget_atomic(
        repo,
        caps_cfg={},
        worst_case_usd=0.01,
        burst_id="b-err",
        max_usd_per_burst=1.0,
        fail_closed_on_ledger_error=True,
        is_paid=True,
    )
    assert res_id is None
    assert ev["within_caps"] is False
    assert any("ledger_read_error:RuntimeError" in r for r in ev["reasons"])


def test_micro_swarm_surface_and_self_hosted_presets() -> None:
    assert "micro_swarm" in cns_llm_router.TASK_SURFACES
    assert "sglang" in cns_models.LOCAL_PROVIDERS
    for pid in ("vllm", "sglang", "llamacpp"):
        assert pid in cns_llm_router.PROVIDER_MAP
        assert pid in cns_llm_router.PROVIDER_CAPABILITIES_FALLBACK
        assert cns_llm_router.PROVIDER_MAP[pid]["cost_tier"] == "zero"
        assert cns_llm_router.infer_cost_tier(pid, "Qwen/Qwen2.5-7B-Instruct") == "zero"


def test_apply_effort_wire_traits_and_max_tokens_fail_loud(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    schema = {"type": "object", "properties": {"score": {"type": "integer"}}, "required": ["score"], "additionalProperties": False}

    # vLLM: json_schema + guided_regex + structured_outputs + enable_thinking=False
    vllm_payload: dict[str, Any] = {"model": "Qwen/Qwen2.5-7B-Instruct", "messages": []}
    cns_llm_router.apply_effort_to_payload(
        vllm_payload,
        provider="vllm",
        kind="openai_compat",
        capabilities=cns_llm_router.PROVIDER_CAPABILITIES_FALLBACK["vllm"],
        eff_max_tok=1024,
        effort="high",
        json_schema=schema,
        guided_regex=r"^(yes|no)$",
        enable_thinking=False,
    )
    assert vllm_payload["response_format"]["type"] == "json_schema"
    assert vllm_payload["response_format"]["json_schema"]["strict"] is True
    assert vllm_payload["guided_regex"] == r"^(yes|no)$"
    assert vllm_payload["structured_outputs"]["regex"] == r"^(yes|no)$"
    assert vllm_payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in vllm_payload

    # llama.cpp: grammar
    llama_payload: dict[str, Any] = {"model": "local-model", "messages": []}
    cns_llm_router.apply_effort_to_payload(
        llama_payload,
        provider="llamacpp",
        kind="openai_compat",
        capabilities=cns_llm_router.PROVIDER_CAPABILITIES_FALLBACK["llamacpp"],
        eff_max_tok=512,
        grammar='root ::= "yes" | "no"',
    )
    assert llama_payload["grammar"] == 'root ::= "yes" | "no"'

    # Ollama: think=False
    ollama_payload: dict[str, Any] = {"model": "qwen2.5:14b", "messages": []}
    cns_llm_router.apply_effort_to_payload(
        ollama_payload,
        provider="ollama",
        kind="openai_compat",
        capabilities=cns_llm_router.PROVIDER_CAPABILITIES_FALLBACK["ollama"],
        eff_max_tok=512,
        enable_thinking=False,
    )
    assert ollama_payload["think"] is False

    # finish_reason="length" fails loudly
    for finish in ("length", "max_tokens"):
        def _fake_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeResp:
            return _FakeResp(
                json.dumps(
                    {
                        "choices": [{"finish_reason": finish, "message": {"content": '{"score": 1'}}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 64, "total_tokens": 74},
                    }
                ).encode("utf-8")
            )

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
        out = cns_llm_router._dispatch_provider_http(
            {"provider": "vllm", "model": "Qwen/Qwen2.5-7B-Instruct", "base_url": "http://127.0.0.1:8000/v1", "api_key_env": ""},
            system_prompt="sys",
            turns=[{"role": "user", "content": "hi"}],
            max_tokens=64,
            resolve_dns=False,
        )
        assert out["ok"] is False
        assert out["truncated"] is True
        assert out["error_code"] == "truncated_max_tokens"


def test_secret_scrubbing_and_per_replica_api_key_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    raw_err = (
        "VLLM_API_KEY=vllm-topsecret-12345 SGLANG_API_KEY=sgl-topsecret-99999 "
        "POST http://127.0.0.1:8000/v1/chat/completions?api_key=abc123secret&foo=bar failed"
    )
    scrubbed = cns_llm_router._redact_http_error_text(raw_err)
    assert "vllm-topsecret-12345" not in scrubbed
    assert "sgl-topsecret-99999" not in scrubbed
    assert "abc123secret" not in scrubbed
    assert "foo=bar" not in scrubbed
    assert "VLLM_API_KEY=[REDACTED]" in scrubbed
    assert "SGLANG_API_KEY=[REDACTED]" in scrubbed

    assert "secret123" not in cns_secret_patterns.redact_url_query_string("https://gpu.local:8000/v1?token=secret123")

    # Per-replica API key isolation: replica B with explicit api_key_env="" never inherits VLLM_API_KEY.
    monkeypatch.setenv("VLLM_API_KEY", "replica-a-only-secret")
    captured_headers: list[dict[str, str]] = []

    def _fake_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeResp:
        captured_headers.append({k.lower(): v for k, v in req.header_items()})
        return _FakeResp(
            json.dumps(
                {
                    "choices": [{"finish_reason": "stop", "message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                }
            ).encode("utf-8")
        )

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    cns_llm_router._dispatch_provider_http(
        {"provider": "vllm", "model": "m", "base_url": "http://127.0.0.1:8000/v1", "api_key_env": "VLLM_API_KEY"},
        system_prompt="",
        turns=[{"role": "user", "content": "a"}],
        max_tokens=64,
        resolve_dns=False,
    )
    cns_llm_router._dispatch_provider_http(
        {"provider": "vllm", "model": "m", "base_url": "http://127.0.0.1:8001/v1", "api_key_env": ""},
        system_prompt="",
        turns=[{"role": "user", "content": "b"}],
        max_tokens=64,
        resolve_dns=False,
    )
    assert captured_headers[0].get("authorization") == "Bearer replica-a-only-secret"
    assert "authorization" not in captured_headers[1]


def test_replica_id_passthrough_and_finops_telemetry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path)
    cns_llm_router.save_models_config(
        repo,
        {
            "profiles": {
                "vllm_r0": {
                    "provider": "vllm",
                    "model": "Qwen/Qwen2.5-7B-Instruct",
                    "base_url": "http://127.0.0.1:8000/v1",
                    "api_key_env": "",
                    "replica_id": "gpu-r0",
                }
            },
            "surfaces": {"micro_swarm": {"profile": "vllm_r0", "fallbacks": []}},
        },
    )

    def _fake_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeResp:
        return _FakeResp(
            json.dumps(
                {
                    "choices": [{"finish_reason": "stop", "message": {"content": "pong"}}],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 10,
                        "total_tokens": 110,
                        "prompt_tokens_details": {"cached_tokens": 80},
                    },
                }
            ).encode("utf-8")
        )

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    res = cns_llm_router.route_llm_call(
        repo,
        surface="micro_swarm",
        prompt="ping",
        replica_id="gpu-r0",
        resolve_dns=False,
    )
    assert res.ok is True
    assert res.replica_id == "gpu-r0"
    summary = cns_finops.summarize_replica_cache_telemetry(repo)
    assert summary["total_calls"] == 1
    assert summary["prefix_cache_hit_pct"] == 80.0
    assert summary["estimated_prompt_tokens_saved"] == 80
    assert "gpu-r0" in summary["by_replica"]
