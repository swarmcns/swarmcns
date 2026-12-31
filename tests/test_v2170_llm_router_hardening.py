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


def test_explicit_max_tokens_not_inflated_and_enable_thinking_false_honored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_payloads: list[dict[str, Any]] = []

    def _fake_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeResp:
        body = json.loads(req.data.decode("utf-8"))
        captured_payloads.append(body)
        if "anthropic" in req.full_url:
            return _FakeResp(
                json.dumps(
                    {
                        "stop_reason": "end_turn",
                        "content": [{"type": "text", "text": "ok"}],
                        "usage": {"input_tokens": 5, "output_tokens": 2},
                    }
                ).encode("utf-8")
            )
        if "generativelanguage" in req.full_url:
            return _FakeResp(
                json.dumps(
                    {
                        "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "ok"}]}}],
                        "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2, "totalTokenCount": 7},
                    }
                ).encode("utf-8")
            )
        return _FakeResp(
            json.dumps(
                {
                    "choices": [{"finish_reason": "stop", "message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                }
            ).encode("utf-8")
        )

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-ant-key")

    # vLLM with explicit max_tokens=128 + min_response_tokens=1024 + enable_thinking=False must NOT inflate to 4096.
    out_vllm = cns_llm_router._dispatch_provider_http(
        {"provider": "vllm", "model": "qwen-7b", "base_url": "http://127.0.0.1:8000/v1", "api_key_env": ""},
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=128,
        min_response_tokens=1024,
        enable_thinking=False,
        resolve_dns=False,
    )
    assert out_vllm["ok"] is True
    assert captured_payloads[-1]["max_tokens"] == 128

    # Gemini with enable_thinking=False sets thinkingBudget=0 and respects maxOutputTokens=128.
    out_gem = cns_llm_router._dispatch_provider_http(
        {"provider": "gemini", "model": "gemini-2.5-flash", "base_url": "https://generativelanguage.googleapis.com/v1beta", "api_key_env": "GEMINI_API_KEY"},
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=128,
        min_response_tokens=1024,
        effort="high",
        enable_thinking=False,
        resolve_dns=False,
    )
    assert out_gem["ok"] is True
    gen_cfg = captured_payloads[-1]["generationConfig"]
    assert gen_cfg["maxOutputTokens"] == 128
    assert gen_cfg["thinkingConfig"] == {"thinkingBudget": 0}

    # Anthropic with enable_thinking=False skips thinking & output_config and respects max_tokens=128.
    out_ant = cns_llm_router._dispatch_provider_http(
        {"provider": "anthropic", "model": "claude-sonnet-4-5", "base_url": "https://api.anthropic.com/v1", "api_key_env": "ANTHROPIC_API_KEY"},
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=128,
        min_response_tokens=1024,
        effort="high",
        enable_thinking=False,
        resolve_dns=False,
    )
    assert out_ant["ok"] is True
    ant_payload = captured_payloads[-1]
    assert ant_payload["max_tokens"] == 128
    assert "thinking" not in ant_payload
    assert "output_config" not in ant_payload


def test_private_lan_pin_roundtrip_and_1hop_retry_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cns_replica_router

    repo = _init_git_repo(tmp_path)
    local_dir = repo / ".cns-local"
    local_dir.mkdir(exist_ok=True)
    models_path = local_dir / "models.json"
    initial_doc = {
        "version": 1,
        "allow_private_lan_replicas": True,
        "allowed_lan_cidrs": ["192.168.1.0/24"],
        "allowed_lan_hosts": ["gpu-box.lan"],
        "replica_pool": {
            "replicas": [
                {"replica_id": "lan-r1", "provider": "vllm", "model": "qwen-7b", "base_url": "https://192.168.1.50:8000/v1"}
            ]
        },
        "profiles": {
            "lan1": {
                "provider": "vllm",
                "model": "qwen-7b",
                "base_url": "https://192.168.1.50:8000/v1",
                "api_key_env": "",
                "replica_id": "lan-r1",
            }
        },
        "surfaces": {"micro_swarm": {"profile": "lan1", "fallbacks": []}},
    }
    models_path.write_text(json.dumps(initial_doc), encoding="utf-8")
    os.chmod(models_path, 0o600)

    # 1. load_effective_models_config succeeds with 0o600 private-LAN pin.
    eff = cns_llm_router.load_effective_models_config(repo, surface="micro_swarm")
    assert eff["profiles"]["lan1"]["base_url"] == "https://192.168.1.50:8000/v1"
    assert eff["profiles"]["lan1"]["replica_id"] == "lan-r1"

    # 2. save_models_config preserves replica_pool, LAN pin keys, and per-profile replica_id across merge & replace!
    cns_llm_router.save_models_config(repo, {"caps": {"max_tokens_per_call": 2048}}, merge=True)
    on_disk = json.loads(models_path.read_text(encoding="utf-8"))
    assert on_disk["allow_private_lan_replicas"] is True
    assert on_disk["allowed_lan_cidrs"] == ["192.168.1.0/24"]
    assert on_disk["allowed_lan_hosts"] == ["gpu-box.lan"]
    assert on_disk["replica_pool"]["replicas"][0]["replica_id"] == "lan-r1"
    assert on_disk["profiles"]["lan1"]["replica_id"] == "lan-r1"

    cns_llm_router.save_models_config(
        repo,
        {
            "profiles": {
                "lan1": {
                    "provider": "vllm",
                    "model": "qwen-7b",
                    "base_url": "https://192.168.1.50:8000/v1",
                    "api_key_env": "",
                }
            },
            "surfaces": {"micro_swarm": {"profile": "lan1", "fallbacks": []}},
        },
        merge=False,
    )
    on_disk2 = json.loads(models_path.read_text(encoding="utf-8"))
    assert on_disk2["allow_private_lan_replicas"] is True
    assert on_disk2["allowed_lan_cidrs"] == ["192.168.1.0/24"]
    assert on_disk2["replica_pool"]["replicas"][0]["replica_id"] == "lan-r1"
    assert on_disk2["profiles"]["lan1"]["replica_id"] == "lan-r1"

    # 3. save_global_models_config rejects private-LAN pin keys unconditionally.
    monkeypatch.setenv("CNS_GLOBAL_SETTINGS_PATH", str(tmp_path / "global_settings.json"))
    with pytest.raises(cns_replica_router.ReplicaSecurityError):
        cns_llm_router.save_global_models_config({"allow_private_lan_replicas": True})

    # 4. route_llm_call and test_model_connection succeed against pinned LAN URL.
    seen_urls: list[str] = []

    def _fake_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeResp:
        seen_urls.append(req.full_url)
        return _FakeResp(
            json.dumps(
                {
                    "choices": [{"finish_reason": "stop", "message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                }
            ).encode("utf-8")
        )

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    r_call = cns_llm_router.route_llm_call(repo, surface="micro_swarm", prompt="hi", resolve_dns=False)
    assert r_call.ok is True
    assert seen_urls[-1] == "https://192.168.1.50:8000/v1/chat/completions"

    t_res = cns_llm_router.test_model_connection(repo, profile_name="lan1", resolve_dns=False)
    assert t_res["ok"] is True

    # 5. 1-hop 400 retry preserves json_schema, structured_outputs, grammar, enable_thinking, and LAN CIDRs.
    retry_payloads: list[dict[str, Any]] = []
    call_n = {"n": 0}

    def _fake_retry_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeResp:
        call_n["n"] += 1
        retry_payloads.append(json.loads(req.data.decode("utf-8")))
        if call_n["n"] == 1:
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "Bad Request",
                {},
                fp=None,
            )
        return _FakeResp(
            json.dumps(
                {
                    "choices": [{"finish_reason": "stop", "message": {"content": '{"x":1}'}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                }
            ).encode("utf-8")
        )

    monkeypatch.setattr(urllib.request, "urlopen", _fake_retry_urlopen)
    monkeypatch.setattr(cns_llm_router, "_extract_http_error_detail", lambda _exc: "HTTP 400: unsupported parameter max_tokens; use max_completion_tokens")
    schema = {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"], "additionalProperties": False}
    out_retry = cns_llm_router._dispatch_provider_http(
        {"provider": "openai_compat", "model": "lan-reasoner", "base_url": "https://192.168.1.50:8000/v1", "api_key_env": ""},
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=128,
        json_schema=schema,
        structured_outputs={"json": schema},
        grammar='root ::= "x"',
        enable_thinking=False,
        resolve_dns=False,
        allow_private_lan_cidrs=("192.168.1.0/24",),
    )
    assert out_retry["ok"] is True
    assert len(retry_payloads) == 2
    assert retry_payloads[1]["response_format"]["type"] == "json_schema"
    assert retry_payloads[1]["structured_outputs"] == {"json": schema}
    assert retry_payloads[1]["grammar"] == 'root ::= "x"'


def test_caller_timeout_seconds_and_dry_run_fail_closed_ledger_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cns_device

    repo = _init_git_repo(tmp_path)
    captured_timeouts: list[int] = []

    def _fake_urlopen(req: urllib.request.Request, timeout: int = 30) -> _FakeResp:
        captured_timeouts.append(int(timeout))
        return _FakeResp(
            json.dumps(
                {
                    "choices": [{"finish_reason": "stop", "message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                }
            ).encode("utf-8")
        )

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    cns_llm_router.save_models_config(
        repo,
        {
            "profiles": {
                "vllm_fast": {
                    "provider": "vllm",
                    "model": "qwen-7b",
                    "base_url": "http://127.0.0.1:8000/v1",
                    "api_key_env": "",
                }
            },
            "surfaces": {"micro_swarm": {"profile": "vllm_fast", "fallbacks": []}},
        },
    )
    # Caller tighter timeout=3 beats profile default timeout_seconds=60!
    r = cns_llm_router.route_llm_call(repo, surface="micro_swarm", prompt="hi", timeout_seconds=3, resolve_dns=False)
    assert r.ok is True
    assert captured_timeouts[-1] == 3

    # test_model_connection timeout_seconds=12 beats profile default timeout_seconds=60!
    tc = cns_llm_router.test_model_connection(repo, profile_name="vllm_fast", timeout_seconds=12, resolve_dns=False)
    assert tc["ok"] is True
    assert captured_timeouts[-1] == 12

    # route_llm_call(..., dry_run=True, fail_closed_on_ledger_error=True) fails closed on ledger error!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-fake-key-1234567890")
    cns_llm_router.save_models_config(
        repo,
        {
            "profiles": {
                "paid_p": {
                    "provider": "openai",
                    "model": "gpt-4o-mini",
                    "base_url": "https://api.openai.com/v1",
                    "api_key_env": "OPENAI_API_KEY",
                    "cost_tier": "low",
                }
            },
            "surfaces": {"micro_swarm": {"profile": "paid_p", "fallbacks": []}},
        },
    )

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("corrupted ledger")

    monkeypatch.setattr(cns_device, "summarize_rolling_24h_usage", _boom)
    dry_res = cns_llm_router.route_llm_call(
        repo,
        surface="micro_swarm",
        prompt="hi",
        dry_run=True,
        fail_closed_on_ledger_error=True,
    )
    assert dry_res.ok is False
    assert dry_res.gate_decision == "downgrade_zero_cost_cap_breach"
