"""Tests for S2-01 (v2.14.0): model-agnostic declarative effort routing,
de-hardcoded thinking budgets, worker wall-clock envelopes & L_exec trigger gating.
"""

from __future__ import annotations

import json
import logging
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
AUTOPILOT = ROOT / "modules" / "autopilot"
SCRIPTS = ROOT / "scripts"
for _p in (FRAMEWORK, AUTOPILOT, SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_autopilot_kernel  # noqa: E402
import cns_device  # noqa: E402
import cns_llm_router  # noqa: E402
import cns_models  # noqa: E402
import runners  # noqa: E402


def _init_min_repo(tmp_path: Path, name: str, *, extra_cfg: dict[str, Any] | None = None) -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {"version": 1}
    if extra_cfg:
        cfg.update(extra_cfg)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    return repo


# ---------------------------------------------------------------------------
# 1. Zero hardcoded model-version regexes or fixed 2048 thinking caps
# ---------------------------------------------------------------------------


def test_zero_hardcoded_thinking_version_regexes_or_2048_cap() -> None:
    assert not hasattr(cns_llm_router, "_GEMINI_THINKING_MODEL_RE")
    assert not hasattr(cns_llm_router, "_REASONING_MODEL_RE")
    src = (FRAMEWORK / "cns_llm_router.py").read_text(encoding="utf-8")
    assert "thinkingBudget\": 2048" not in src
    assert "thinkingBudget: 2048" not in src
    assert "gemini-2\\.5|gemini-[3-9]" not in src


def test_unrecognized_future_model_falls_back_with_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="cns_llm_router"):
        caps = cns_llm_router.resolve_model_capabilities(
            "gemini-99-quantum-ultra",
            provider="gemini",
        )
    assert caps["fallback_used"] is True
    assert "fallback" in caps["source"]
    assert caps["supports_effort"] is True
    assert caps["max_tokens_param"] == "maxOutputTokens"
    assert any("PROVIDER_CAPABILITIES_FALLBACK" in r.message for r in caplog.records)


def test_configured_or_catalog_capability_avoids_fallback_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cfg = {
        "acme/zenith-9000": {
            "supports_effort": True,
            "supports_thinking_budget": True,
            "effort_wire_format": "gemini_thinking_level",
            "max_tokens_param": "maxOutputTokens",
            "default_ceremony_hint": "C0",
        }
    }
    with caplog.at_level(logging.WARNING, logger="cns_llm_router"):
        caps = cns_llm_router.resolve_model_capabilities(
            "acme/zenith-9000",
            provider="gemini",
            capabilities_config=cfg,
        )
    assert caps["fallback_used"] is False
    assert caps["effort_wire_format"] == "gemini_thinking_level"
    assert caps["source"] == "config"
    assert not any("PROVIDER_CAPABILITIES_FALLBACK" in r.message for r in caplog.records)

    caplog.clear()
    catalog = {
        "openrouter/future-lab/nova-7": {
            "supports_effort": True,
            "effort_wire_format": "openrouter_reasoning",
            "max_tokens_param": "max_tokens",
            "context_limit": 256000,
        }
    }
    with caplog.at_level(logging.WARNING, logger="cns_llm_router"):
        cat_caps = cns_llm_router.resolve_model_capabilities(
            "future-lab/nova-7",
            provider="openrouter",
            catalog_cache=catalog,
        )
    assert cat_caps["fallback_used"] is False
    assert cat_caps["source"] == "catalog"
    assert cat_caps["context_limit"] == 256000
    assert not any("PROVIDER_CAPABILITIES_FALLBACK" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# 2. Declarative effort routing across Gemini, Anthropic, OpenAI & open-weights
# ---------------------------------------------------------------------------


def test_effort_normalization_rejects_invalid_values() -> None:
    for valid in ("low", "medium", "high", "max", " HIGH "):
        assert cns_llm_router.normalize_effort(valid) in cns_llm_router.EFFORT_LEVELS
    assert cns_llm_router.normalize_effort(None, allow_empty=True) == ""
    with pytest.raises(cns_llm_router.LlmRouterConfigError) as exc:
        cns_llm_router.normalize_effort("turbo")
    assert exc.value.code == "invalid_effort"


def test_dispatch_effort_across_all_providers_no_fixed_2048_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[str, dict[str, Any]]] = []

    def _fake_send(url: str, payload: dict[str, Any], headers: dict[str, str], **kwargs: Any):
        captured.append((url, json.loads(json.dumps(payload))))
        if "generativelanguage" in url:
            return (
                {
                    "candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2},
                },
                200,
                "",
                "",
            )
        if "anthropic" in url:
            return (
                {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": {}},
                200,
                "",
                "",
            )
        return (
            {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {}},
            200,
            "",
            "",
        )

    monkeypatch.setattr(cns_llm_router, "_send_http_json", _fake_send)
    monkeypatch.setenv("CNS_TEST_GEM_KEY", "test-gem")
    monkeypatch.setenv("CNS_TEST_ANT_KEY", "test-ant")
    monkeypatch.setenv("CNS_TEST_OAI_KEY", "test-oai")
    monkeypatch.setenv("CNS_TEST_OR_KEY", "test-or")

    # Gemini: unset effort omits fixed 2048 thinkingBudget
    res_g_none = cns_llm_router._dispatch_provider_http(
        {
            "provider": "gemini",
            "model": "gemini-99-future",
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "api_key_env": "CNS_TEST_GEM_KEY",
            "max_tokens": 16384,
        },
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=16384,
        resolve_dns=False,
    )
    assert res_g_none["ok"] is True
    assert "thinkingConfig" not in captured[-1][1]["generationConfig"]

    # Gemini: effort="max" scales proportionally above 2048
    res_g_max = cns_llm_router._dispatch_provider_http(
        {
            "provider": "gemini",
            "model": "gemini-99-future",
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "api_key_env": "CNS_TEST_GEM_KEY",
            "max_tokens": 16384,
        },
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=16384,
        effort="max",
        resolve_dns=False,
    )
    assert res_g_max["ok"] is True
    tcfg = captured[-1][1]["generationConfig"]["thinkingConfig"]
    assert tcfg["thinkingBudget"] == 12288
    assert tcfg["thinkingBudget"] > 2048

    # Gemini: thinkingLevel wire format declared via capability traits
    cns_llm_router._dispatch_provider_http(
        {
            "provider": "gemini",
            "model": "gemini-100-future",
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "api_key_env": "CNS_TEST_GEM_KEY",
            "max_tokens": 16384,
            "effort_wire_format": "gemini_thinking_level",
        },
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=16384,
        effort="high",
        resolve_dns=False,
    )
    assert captured[-1][1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "HIGH"}

    # Anthropic: budget thinking scales with effort and drops temperature
    cns_llm_router._dispatch_provider_http(
        {
            "provider": "anthropic",
            "model": "claude-omega-9",
            "base_url": "https://api.anthropic.com/v1",
            "api_key_env": "CNS_TEST_ANT_KEY",
            "max_tokens": 16384,
        },
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=16384,
        effort="high",
        resolve_dns=False,
    )
    ant_payload = captured[-1][1]
    assert ant_payload["thinking"] == {"type": "enabled", "budget_tokens": 8192}
    assert "temperature" not in ant_payload

    # Anthropic adaptive wire format
    cns_llm_router._dispatch_provider_http(
        {
            "provider": "anthropic",
            "model": "claude-omega-10",
            "base_url": "https://api.anthropic.com/v1",
            "api_key_env": "CNS_TEST_ANT_KEY",
            "max_tokens": 16384,
            "effort_wire_format": "anthropic_adaptive",
        },
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=16384,
        effort="max",
        resolve_dns=False,
    )
    ant_adapt = captured[-1][1]
    assert ant_adapt["thinking"] == {"type": "adaptive"}
    assert ant_adapt["output_config"] == {"effort": "max"}
    assert "temperature" not in ant_adapt

    # OpenAI: reasoning_effort + declarative max_completion_tokens
    cns_llm_router._dispatch_provider_http(
        {
            "provider": "openai",
            "model": "gpt-42-hyper",
            "base_url": "https://api.openai.com/v1",
            "api_key_env": "CNS_TEST_OAI_KEY",
            "max_tokens": 16384,
            "max_tokens_param": "max_completion_tokens",
        },
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=16384,
        effort="high",
        resolve_dns=False,
    )
    oai_payload = captured[-1][1]
    assert oai_payload["max_completion_tokens"] == 16384
    assert oai_payload["reasoning_effort"] == "high"
    assert "temperature" not in oai_payload

    # OpenRouter: reasoning.effort + effort_map
    cns_llm_router._dispatch_provider_http(
        {
            "provider": "openrouter",
            "model": "acme/model-z",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key_env": "CNS_TEST_OR_KEY",
            "max_tokens": 16384,
            "effort_map": {"max": "high"},
        },
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=16384,
        effort="max",
        resolve_dns=False,
    )
    assert captured[-1][1]["reasoning"] == {"effort": "high"}

    # Open-weights (Ollama): reasoning_effort
    cns_llm_router._dispatch_provider_http(
        {
            "provider": "ollama",
            "model": "future-open:70b",
            "base_url": "http://127.0.0.1:11434/v1",
            "max_tokens": 8192,
        },
        system_prompt="sys",
        turns=[{"role": "user", "content": "hi"}],
        max_tokens=8192,
        effort="medium",
        resolve_dns=False,
    )
    assert captured[-1][1]["reasoning_effort"] == "medium"


def test_truncated_max_tokens_still_fails_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fake_trunc(url: str, payload: dict[str, Any], headers: dict[str, str], **kwargs: Any):
        if "generativelanguage" in url:
            return (
                {"candidates": [{"content": {"parts": [{"text": "part"}]}, "finishReason": "MAX_TOKENS"}], "usageMetadata": {}},
                200,
                "",
                "",
            )
        if "anthropic" in url:
            return ({"content": [{"type": "text", "text": "part"}], "stop_reason": "max_tokens", "usage": {}}, 200, "", "")
        return ({"choices": [{"message": {"content": "part"}, "finish_reason": "length"}], "usage": {}}, 200, "", "")

    monkeypatch.setattr(cns_llm_router, "_send_http_json", _fake_trunc)
    monkeypatch.setenv("CNS_TEST_KEY", "sk-test")

    for prof in (
        {"provider": "gemini", "model": "gemini-99", "base_url": "https://generativelanguage.googleapis.com/v1beta", "api_key_env": "CNS_TEST_KEY"},
        {"provider": "anthropic", "model": "claude-99", "base_url": "https://api.anthropic.com/v1", "api_key_env": "CNS_TEST_KEY"},
        {"provider": "openai", "model": "gpt-99", "base_url": "https://api.openai.com/v1", "api_key_env": "CNS_TEST_KEY"},
    ):
        out = cns_llm_router._dispatch_provider_http(
            prof, system_prompt="sys", turns=[{"role": "user", "content": "hi"}], max_tokens=4096, effort="high", resolve_dns=False
        )
        assert out["ok"] is False
        assert out["truncated"] is True
        assert out["error_code"] == "truncated_max_tokens"


# ---------------------------------------------------------------------------
# 3. Dynamic discovery cache + cns_models integration + persistence
# ---------------------------------------------------------------------------


def test_discover_model_capabilities_persists_cache_and_warns_offline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repo = _init_min_repo(tmp_path, "disc_repo")

    class _FakeResp:
        def __init__(self, body: bytes) -> None:
            self._body = body

        def read(self, amt: int = -1) -> bytes:
            return self._body if amt < 0 else self._body[:amt]

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: Any) -> bool:
            return False

    class _FakeOpener:
        def open(self, req: Any, timeout: int = 15) -> _FakeResp:
            data = {
                "data": [
                    {
                        "id": "acme/ultra-next",
                        "context_length": 512000,
                        "supported_parameters": ["reasoning", "temperature", "response_format"],
                    }
                ]
            }
            return _FakeResp(json.dumps(data).encode("utf-8"))

    monkeypatch.setattr(cns_llm_router, "_build_llm_opener", lambda **kw: _FakeOpener())
    disc = cns_llm_router.discover_model_capabilities(
        repo,
        provider="openrouter",
        resolve_dns=False,
        persist=True,
    )
    assert disc["ok"] is True
    assert disc["source"] == "catalog"
    cache_path = cns_llm_router.model_catalog_cache_path(repo)
    assert cache_path.is_file()
    assert stat.S_IMODE(cache_path.stat().st_mode) == 0o600

    caps = cns_llm_router.resolve_model_capabilities("acme/ultra-next", provider="openrouter", repo_root=repo)
    assert caps["fallback_used"] is False
    assert caps["source"] == "catalog"
    assert caps["context_limit"] == 512000
    assert caps["supports_effort"] is True

    # Offline discovery warns and returns offline_fallback
    class _BoomOpener:
        def open(self, req: Any, timeout: int = 15) -> Any:
            raise OSError("network unreachable")

    monkeypatch.setattr(cns_llm_router, "_build_llm_opener", lambda **kw: _BoomOpener())
    with caplog.at_level(logging.WARNING, logger="cns_llm_router"):
        off = cns_llm_router.discover_model_capabilities(repo, provider="openrouter", resolve_dns=False, persist=False)
    assert off["ok"] is False
    assert off["source"] == "offline_fallback"
    assert any("offline/failed" in r.message for r in caplog.records)


def test_save_models_config_and_cns_models_effort_capabilities(tmp_path: Path) -> None:
    repo = _init_min_repo(tmp_path, "cfg_repo")
    saved = cns_llm_router.save_models_config(
        repo,
        {
            "capabilities": {
                "gemini/gemini-next-gen": {
                    "supports_effort": True,
                    "effort_wire_format": "gemini_thinking_level",
                    "max_tokens_param": "maxOutputTokens",
                    "default_ceremony_hint": "C0",
                }
            },
            "profiles": {
                "future_gem": {
                    "provider": "gemini",
                    "model": "gemini-next-gen",
                    "effort": "max",
                    "api_key_env": "GEMINI_API_KEY",
                }
            },
        },
    )
    assert saved["profiles"]["future_gem"]["effort"] == "max"
    assert saved["capabilities"]["gemini/gemini-next-gen"]["effort_wire_format"] == "gemini_thinking_level"

    repo_cfg = {
        "models": {
            "capabilities": saved["capabilities"],
            "composition": {
                "default_effort": "high",
                "default_effort_by_step": {"implement": "max"},
                "steps": {
                    "triage_and_format": {"provider": "gemini", "model": "gemini-next-gen"},
                    "plan_and_architect": {"provider": "anthropic", "model": "claude-next-gen", "effort": "high"},
                    "implement": {"provider": "anthropic", "model": "claude-next-gen"},
                    "blind_verify": {"provider": "gemini", "model": "gemini-next-gen"},
                },
            },
        }
    }
    step_caps = cns_models.resolve_step_capabilities(
        {"provider": "gemini", "model": "gemini-next-gen"},
        repo_config=repo_cfg,
    )
    assert step_caps["fallback_used"] is False
    assert step_caps["effort_wire_format"] == "gemini_thinking_level"
    assert cns_models.resolve_step_effort({"step_class": "implement"}, repo_config=repo_cfg) == "max"
    assert cns_models.resolve_step_effort({"step_class": "blind_verify"}, repo_config=repo_cfg) == "high"


# ---------------------------------------------------------------------------
# 4. Worker wall-clock envelopes & scope-clamped spend_band (no leaks/countdowns)
# ---------------------------------------------------------------------------


def test_runner_env_exposes_wall_clock_and_clamps_band_blocks_countdowns() -> None:
    env = runners.build_runner_env(
        attempt_timeout_seconds=300,
        campaign_elapsed_seconds=45.5,
        campaign_wall_cap_seconds=1800,
        spend_band="amber",
        extra_env={
            "CNS_REMAINING_TOKENS": "1234",
            "CNS_TOKEN_COUNTDOWN": "99",
            "CNS_SPENT_USD_24H": "42.50",
            "CNS_GLOBAL_SPENT_USD": "99.99",
        },
    )
    assert env["CNS_ATTEMPT_TIMEOUT_SECONDS"] == "300"
    assert env["CNS_CAMPAIGN_ELAPSED_SECONDS"] == "45.5"
    assert env["CNS_CAMPAIGN_WALL_CAP_SECONDS"] == "1800"
    assert env["CNS_SPEND_BAND"] == "yellow"
    assert "CNS_REMAINING_TOKENS" not in env
    assert "CNS_TOKEN_COUNTDOWN" not in env
    assert "CNS_SPENT_USD_24H" not in env
    assert "CNS_GLOBAL_SPENT_USD" not in env

    assert runners.normalize_worker_spend_band("orange") == "yellow"
    assert runners.normalize_worker_spend_band("green") == "green"
    assert runners.normalize_worker_spend_band("unknown_band") == "red"


def test_kernel_worker_envelope_and_redacted_status_no_global_spend_leak(tmp_path: Path) -> None:
    env = cns_autopilot_kernel.build_worker_envelope(
        attempt_timeout_seconds=120,
        campaign_elapsed_seconds=10,
        campaign_wall_cap_seconds=600,
        spend_band="red",
        scoped_spend_band="green",
    )
    assert env == {
        "CNS_ATTEMPT_TIMEOUT_SECONDS": "120",
        "CNS_CAMPAIGN_ELAPSED_SECONDS": "10",
        "CNS_CAMPAIGN_WALL_CAP_SECONDS": "600",
        "CNS_SPEND_BAND": "green",
    }

    bad_env = cns_autopilot_kernel.build_worker_envelope(
        attempt_timeout_seconds=-5,
        campaign_elapsed_seconds=float("nan"),
        campaign_wall_cap_seconds=True,
        spend_band="mystery",
    )
    assert bad_env == {"CNS_SPEND_BAND": "red"}

    md = cns_autopilot_kernel.render_autopilot_status_markdown(
        {
            "state": "running",
            "budget": {
                "spend_band": "orange",
                "spent_usd_24h": 12.34,
                "cap_usd_24h": 20.0,
                "redacted": True,
            },
        },
        exclude_private=True,
    )
    assert "12.34" not in md
    assert "20.00" not in md
    assert "`yellow`" in md


# ---------------------------------------------------------------------------
# 5. Canonical `cns blueprint apply` & L_exec cognitive-panel gating
# ---------------------------------------------------------------------------


def test_startup_context_gates_panel_off_in_l_exec_and_emits_canonical_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_min_repo(tmp_path, "lexec_repo")
    monkeypatch.setattr(cns_device, "get_current_budget_band", lambda *a, **kw: {"spend_band": "green"})
    mw = cns_autopilot_kernel.StartupContextMiddleware(repo)

    # Default L_exec: panel trigger gated OFF even on panel-tagged card with rewinds;
    # persona_can_edit_code and worker_envelope are preserved!
    pkt_default = mw.build_context(
        active_card={
            "id": "S1-01",
            "uid": "EPIC_070_ADP/S1-01",
            "epic_id": "EPIC_070_ADP",
            "title": "Design review",
            "status": "todo",
            "tags": ["panel", "consensus"],
            "rewind_count": 3,
            "persona": "sec_reviewer",
            "persona_role": "auditor",
            "persona_can_edit_code": False,
        },
        active_epic={"id": "EPIC_070_ADP", "title": "Adaptive", "path": "specs/EPIC_070_ADP"},
        attempt_timeout_seconds=300,
        campaign_elapsed_seconds=60,
        campaign_wall_cap_seconds=1800,
        scoped_spend_band="amber",
    )
    trig_def = pkt_default["cognitive_methodology_trigger"]
    assert trig_def["should_recommend"] is False
    assert trig_def["should_auto_spawn"] is False
    assert trig_def["blocked_reason"] == "gated_off_in_l_exec"
    assert "## Cognitive Methodology Trigger ($0)" not in pkt_default["rendered_prompt"]
    assert pkt_default["short_term"]["card"]["persona_can_edit_code"] is False
    assert pkt_default["worker_envelope"] == {
        "CNS_ATTEMPT_TIMEOUT_SECONDS": "300",
        "CNS_CAMPAIGN_ELAPSED_SECONDS": "60",
        "CNS_CAMPAIGN_WALL_CAP_SECONDS": "1800",
        "CNS_SPEND_BAND": "yellow",
    }
    assert "## Worker Wall-Clock Envelope" in pkt_default["rendered_prompt"]
    assert "spent_usd_24h" not in pkt_default["rendered_prompt"]

    # L_meta plateau telemetry trips trigger and emits canonical `cns blueprint apply`
    pkt_plateau = mw.build_context(
        active_card={
            "id": "S1-02",
            "uid": "EPIC_070_ADP/S1-02",
            "epic_id": "EPIC_070_ADP",
            "title": "Stalled conjecture",
            "status": "todo",
            "tags": ["panel"],
        },
        active_epic={"id": "EPIC_070_ADP", "title": "Adaptive", "path": "specs/EPIC_070_ADP"},
        l_meta_plateau=True,
    )
    assert pkt_plateau["cognitive_methodology_trigger"]["should_recommend"] is True
    assert "cns blueprint apply dialectical-panel --epic specs/EPIC_070_ADP" in pkt_plateau["rendered_prompt"]
    assert "eos/epic.py blueprint apply" not in pkt_plateau["rendered_prompt"]

    # Explicit opt-in also fires with canonical CLI
    pkt_opt_in = mw.build_context(
        active_card={
            "id": "S1-03",
            "uid": "EPIC_070_ADP/S1-03",
            "epic_id": "EPIC_070_ADP",
            "title": "Opt-in panel",
            "status": "todo",
            "tags": ["panel"],
        },
        active_epic={"id": "EPIC_070_ADP", "title": "Adaptive", "path": "specs/EPIC_070_ADP"},
        enable_cognitive_panel=True,
    )
    assert pkt_opt_in["cognitive_methodology_trigger"]["should_recommend"] is True
    assert "cns blueprint apply dialectical-panel --epic specs/EPIC_070_ADP" in pkt_opt_in["rendered_prompt"]

    # Explicit mode: off blocks even when l_meta_plateau or opt-in is set
    repo_off = _init_min_repo(
        tmp_path,
        "lexec_off_repo",
        extra_cfg={"autopilot": {"cognitive_methodologies": {"mode": "off"}}},
    )
    pkt_off = cns_autopilot_kernel.StartupContextMiddleware(repo_off).build_context(
        active_card={"id": "S1-04", "uid": "EPIC_070_ADP/S1-04", "title": "Blocked", "tags": ["panel"]},
        active_epic={"id": "EPIC_070_ADP", "title": "Off"},
        l_meta_plateau=True,
        enable_cognitive_panel=True,
    )
    assert pkt_off["cognitive_methodology_trigger"]["blocked_reason"] == "mode_off"
    assert pkt_off["cognitive_methodology_trigger"]["should_recommend"] is False


# ---------------------------------------------------------------------------
# 6. Model-max output defaults & guaranteed visible-response headroom floor
# ---------------------------------------------------------------------------


def test_max_output_tokens_default_and_min_response_headroom_floor() -> None:
    assert cns_llm_router.DEFAULT_MAX_TOKENS_PER_CALL == 65536
    assert cns_llm_router.DEFAULT_MIN_RESPONSE_TOKENS == 4096

    # 1. Explicit thinking_budget under tight hard cap never leaves <25%/floor for visible answer
    b_tight = cns_llm_router._compute_thinking_budget(
        8192,
        "max",
        explicit_budget=8190,
        min_budget=128,
    )
    assert b_tight is not None
    assert 8192 - b_tight >= 2048  # guaranteed 25% visible output headroom

    # Tiny max_tokens (e.g. ping=64 or 512) skips thinkingBudget cleanly instead of starving response
    assert cns_llm_router._compute_thinking_budget(64, "high", min_budget=128) is None
    assert cns_llm_router._compute_thinking_budget(1024, "high", min_budget=1024) is None

    # 2. Auto-raises eff_max_tok up to model max_output_tokens when explicit thinking_budget
    # would crowd out visible response headroom and caller did not pin a tighter cap
    gem_cfg: dict[str, object] = {}
    cns_llm_router.apply_effort_to_payload(
        gem_cfg,
        provider="gemini",
        kind="gemini",
        capabilities={
            "supports_effort": True,
            "supports_thinking_budget": True,
            "effort_wire_format": "gemini_thinking",
            "thinking_budget": 16000,
            "max_output_tokens": 65536,
        },
        eff_max_tok=16384,
        effort="max",
        explicit_max_tokens=False,
    )
    assert gem_cfg["maxOutputTokens"] == 20096
    assert gem_cfg["thinkingConfig"] == {"thinkingBudget": 16000}

    # 3. omit_max_tokens_by_default omits maxOutputTokens/max_tokens when uncapped (non-Anthropic)
    uncapped: dict[str, object] = {}
    cns_llm_router.apply_effort_to_payload(
        uncapped,
        provider="gemini",
        kind="gemini",
        capabilities={
            "supports_effort": True,
            "effort_wire_format": "gemini_thinking_level",
            "supports_thinking_level": True,
            "omit_max_tokens_by_default": True,
        },
        eff_max_tok=65536,
        effort="high",
        explicit_max_tokens=False,
    )
    assert "maxOutputTokens" not in uncapped
    assert uncapped["thinkingConfig"] == {"thinkingLevel": "HIGH"}

    # Anthropic always keeps max_tokens on the wire even when omit_max_tokens_by_default=True
    anth: dict[str, object] = {}
    cns_llm_router.apply_effort_to_payload(
        anth,
        provider="anthropic",
        kind="anthropic",
        capabilities={
            "supports_effort": True,
            "effort_wire_format": "anthropic_adaptive",
            "omit_max_tokens_by_default": True,
        },
        eff_max_tok=64000,
        effort="high",
        explicit_max_tokens=False,
    )
    assert anth["max_tokens"] == 64000

    # 4. /models discovery captures outputTokenLimit / max_output_tokens
    _, gem_traits = cns_llm_router._extract_discovered_model_traits(
        "gemini",
        {"name": "models/gemini-future-ultra", "inputTokenLimit": 2000000, "outputTokenLimit": 65536, "thinking": True},
    )
    assert gem_traits["max_output_tokens"] == 65536

