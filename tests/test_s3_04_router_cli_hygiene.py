"""Regression tests for S3-04 router, CLI lazy-import/mutating classification, trust, and assistant fixes."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_control  # noqa: E402
import cns_finops  # noqa: E402
import cns_llm_router  # noqa: E402
import cns_models  # noqa: E402
import cns_trust  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams as streams_mod  # noqa: E402


@pytest.mark.parametrize(
    ("model", "provider", "expected"),
    [
        ("deepseek-r1", "", "deepseek"),
        ("openrouter/deepseek/deepseek-reasoner:free", "openrouter", "deepseek"),
        ("ollama/qwen3:14b", "ollama", "alibaba_qwen"),
        ("llama-3.3-70b-versatile", "groq", "meta_llama"),
        ("codestral-latest", "", "mistral"),
        ("devstral-small", "", "mistral"),
        ("pixtral-12b", "", "mistral"),
        ("mixtral-8x7b", "", "mistral"),
        ("phi-4", "", "microsoft_phi"),
        ("command-r-plus", "", "cohere"),
        ("gemma-3-27b", "", "google_gemini"),
        ("gemini-4-neon", "", "google_gemini"),
        ("carbon", "", "google_gemini"),
        ("hydrogen", "", "google_gemini"),
        ("helium", "", "google_gemini"),
        ("ollama", "ollama", "unknown"),
        ("", "groq", "unknown"),
        ("", "deepseek", "deepseek"),
        ("", "mistral", "mistral"),
        ("philosophy-1b", "", "unknown"),
    ],
)
def test_resolve_model_family_distinct_open_weights_and_codenames(
    model: str, provider: str, expected: str
) -> None:
    assert cns_llm_router.resolve_model_family(model, provider=provider) == expected


def test_open_weights_helper_and_local_default_lab() -> None:
    assert cns_llm_router.is_open_weights_family("deepseek") is True
    assert cns_llm_router.is_open_weights_family("alibaba_qwen") is True
    assert cns_llm_router.is_open_weights_family("open_weights") is True
    assert cns_llm_router.is_open_weights_family("openai") is False
    assert cns_llm_router.PROVIDER_MAP["local"]["default_model"] == "cns-local"
    assert cns_llm_router.DEFAULT_SETTINGS["model"] == "cns-local"
    assert cns_models.resolve_model_lab("cns-local", provider="local") == "local_builtin"
    assert cns_models.resolve_model_lab("eos-local", provider="local") == "local_builtin"
    assert cns_models.resolve_model_lab("ollama/qwen3:14b", provider="ollama") == "qwen"
    assert cns_models.resolve_model_lab("ollama/deepseek-r1:14b", provider="ollama") == "deepseek"


@pytest.mark.parametrize(
    ("model", "provider", "expected_tier"),
    [
        ("gemini-4-pro", "gemini", "frontier"),
        ("gemini-4.1-pro", "gemini", "frontier"),
        ("gemini-4-neon", "gemini", "frontier"),
        ("gemini-4-carbon-tiered-medium", "gemini", "frontier"),
        ("deepseek-r1", "deepseek", "frontier"),
        ("deepseek-reasoner", "deepseek", "frontier"),
        ("qwen3-max", "openrouter", "frontier"),
        ("qwen3-235b-a22b", "openrouter", "frontier"),
        ("gemini-4-hydrogen", "gemini", "low"),
        ("grok-code-fast-1", "xai", "low"),
        ("gpt-5-mini", "openai", "low"),
        ("deepseek-chat", "deepseek", "low"),
        ("qwen2.5:14b", "openrouter", "low"),
    ],
)
def test_infer_cost_tier_2026_models(model: str, provider: str, expected_tier: str) -> None:
    assert cns_llm_router.infer_cost_tier(provider, model) == expected_tier


def test_reasoning_and_gemini_thinking_regexes_and_pricing_entries() -> None:
    # v2.14.0 (S2-01): Zero hardcoded model-version regexes; reasoning/thinking use declarative capability traits.
    assert not hasattr(cns_llm_router, "_GEMINI_THINKING_MODEL_RE")
    assert not hasattr(cns_llm_router, "_REASONING_MODEL_RE")
    assert cns_llm_router._is_openai_reasoning_model(
        "openai/o3:free",
        capabilities={"max_tokens_param": "max_completion_tokens"},
    ) is True
    assert cns_llm_router._is_openai_reasoning_model("gpt-4.1-mini") is False
    gem_caps = cns_llm_router.resolve_model_capabilities("gemini-5-pro", provider="gemini", warn_on_fallback=False)
    assert gem_caps["supports_effort"] is True
    assert gem_caps["supports_thinking_budget"] is True
    assert gem_caps["max_tokens_param"] == "maxOutputTokens"

    models_pricing = cns_finops.DEFAULT_PRICING_FALLBACK["models"]
    for key in (
        "qwen3-235b-a22b",
        "qwen3-coder",
        "qwen3-max",
        "qwen2.5",
        "gemini-4-pro",
        "gemini-4-flash",
        "o1",
    ):
        assert key in models_pricing, f"Missing pricing entry for {key}"


def test_dispatch_provider_http_does_not_clamp_max_tokens_to_4096(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    def _fake_send(url: str, payload: dict[str, Any], headers: dict[str, str], **kwargs: Any):
        seen.append(dict(payload))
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
    monkeypatch.setenv("CNS_TEST_ANTHROPIC_KEY", "sk-ant-test")
    monkeypatch.setenv("CNS_TEST_OPENAI_KEY", "sk-oai-test")

    anth_prof = {
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
        "base_url": "https://api.anthropic.com/v1",
        "api_key_env": "CNS_TEST_ANTHROPIC_KEY",
        "max_tokens": 16384,
    }
    res_a = cns_llm_router._dispatch_provider_http(
        anth_prof, system_prompt="sys", turns=[{"role": "user", "content": "hi"}], max_tokens=16384, resolve_dns=False
    )
    assert res_a["ok"] is True
    assert seen[-1]["max_tokens"] == 16384

    oai_prof = {
        "provider": "openai",
        "model": "gpt-4.1",
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "CNS_TEST_OPENAI_KEY",
        "max_tokens": 16384,
    }
    res_o = cns_llm_router._dispatch_provider_http(
        oai_prof, system_prompt="sys", turns=[{"role": "user", "content": "hi"}], max_tokens=16384, resolve_dns=False
    )
    assert res_o["ok"] is True
    assert seen[-1]["max_tokens"] == 16384

    reas_prof = {
        "provider": "openrouter",
        "model": "openai/o3:free",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "CNS_TEST_OPENAI_KEY",
        "max_tokens": 16384,
        "max_tokens_param": "max_completion_tokens",
        "supports_temperature": False,
    }
    res_r = cns_llm_router._dispatch_provider_http(
        reas_prof, system_prompt="sys", turns=[{"role": "user", "content": "hi"}], max_tokens=16384, resolve_dns=False
    )
    assert res_r["ok"] is True
    assert seen[-1]["max_completion_tokens"] == 16384
    assert "temperature" not in seen[-1]


def test_cap_breach_alert_uses_cns_local_not_eos_local(tmp_path: Path) -> None:
    repo = tmp_path / "clean_v2_repo"
    repo.mkdir()
    cns_llm_router._emit_deduplicated_cap_breach_alert(
        repo, surface="dashboard_chat", reasons=["daily_cap_exceeded"]
    )
    assert not (repo / ".eos-local").exists()
    alerts_file = repo / ".cns-local" / "models_alerts.json"
    assert alerts_file.is_file()
    data = json.loads(alerts_file.read_text(encoding="utf-8"))
    assert len(data["alerts"]) == 1


def test_tier0_cli_startup_avoids_eager_heavy_imports() -> None:
    script = (
        "import sys; sys.path.insert(0, 'framework'); import epic; "
        "epic.build_parser(_argv=['status']); "
        "heavy = [m for m in ('cns_a2a', 'cns_mcp', 'cns_site', 'cns_storage_relocate', 'cns_blind_review', 'cns_lane_check', 'cns_action_policy') if m in sys.modules]; "
        "assert not heavy, f'Eagerly imported: {heavy}'"
    )
    proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout

    help_text = epic_mod.build_parser(_argv=["--help"]).format_help()
    for cmd_name in ("a2a", "approve-action", "review-packet", "verify-roundtrip", "lane-check", "storage", "pod"):
        assert cmd_name in help_text, f"--help missing {cmd_name}"


def test_is_cli_command_mutating_v213_matrix() -> None:
    parser_cases = [
        (["recall", "q", "--consolidate"], True),
        (["recall", "q", "--consolidate", "--dry-run"], False),
        (["review-packet", "--epic", "EPIC_001", "S1-01"], False),
        (["review-packet", "--epic", "EPIC_001", "S1-01", "--output", "out.json"], True),
        (["verify-roundtrip", "--receipt", "r.json"], False),
        (["verify-roundtrip", "--receipt", "r.json", "--output", "out.json"], True),
        (["frontier", "status"], False),
        (["frontier", "export"], False),
        (["frontier", "export", "--output", "lens.json"], True),
        (["a2a", "card"], False),
        (["a2a", "token", "list"], False),
        (["a2a", "token", "create", "--label", "bot"], True),
        (["approve-action", "--list"], False),
        (["approve-action", "req_1"], True),
        (["models"], False),
        (["models", "status"], False),
        (["models", "--compose"], False),
        (["models", "preset", "list"], False),
        (["models", "preset", "apply", "balanced_multi_lab", "--dry-run"], False),
        (["models", "preset", "apply", "balanced_multi_lab"], True),
    ]
    for argv, expected in parser_cases:
        args = epic_mod.build_parser(_argv=argv).parse_args(argv)
        got = epic_mod._is_cli_command_mutating(args)
        assert got is expected, f"argv={argv}: expected mutating={expected}, got {got}"


def test_core_required_eos_files_includes_legacy_runtime_entrypoints() -> None:
    for mod in (
        "cns_mcp.py",
        "cns_site.py",
        "cns_control.py",
        "cns_doctor.py",
        "cns_version.py",
        "cns_webhooks.py",
        "streams.py",
    ):
        assert mod in cns_trust.CORE_REQUIRED_EOS_FILES


def test_assistant_omits_phantom_lens_yaml_and_answers_new_topics(tmp_path: Path) -> None:
    repo = tmp_path / "assistant_v213"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True, capture_output=True)
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text('runtime: cli\nprofile: light\n', encoding="utf-8")
    (repo / "specs").mkdir()
    snap = streams_mod.collect_repo_snapshot(repo, epic_mod=epic_mod)

    knowledge = (FRAMEWORK / "CNS_ASSISTANT_KNOWLEDGE.md").read_text(encoding="utf-8")
    assert "cns/lens.yaml" not in knowledge

    ml = cns_control.handle_chat_message(repo, snap, "How do Mission Lenses work?", writable=False)
    assert "cns/lens.yaml" not in ml["reply"]
    assert "register_dashboard_tabs()" in ml["reply"]

    adv = cns_control.handle_chat_message(repo, snap, "What is Adversarial Critic-Synthesizer?", writable=False)
    assert "arXiv:2612.11008" in adv["reply"]

    rel = cns_control.handle_chat_message(repo, snap, "How does cns storage relocate work?", writable=False)
    assert "--epic" not in rel["reply"]
    assert "--undo" not in rel["reply"]
    assert "cns storage relocate <EPIC> --to-mount <id>" in rel["reply"]
    assert "cns pod drain <pod-id> --to-pod default --apply" in rel["reply"]


def test_hebbian_graph_error_does_not_infinite_loop_loading() -> None:
    app_js = (FRAMEWORK / "site_assets" / "app.js").read_text(encoding="utf-8")
    assert "!state.hebbianLoading && !state.hebbianError" in app_js
    assert "hebErrorRetryBtn" in app_js
    assert "hebRunLiveRecallBtn" in app_js
    assert "hebEmptyHotRunRecallBtn" in app_js
    assert "upstreamCopyInitBtn" in app_js
    assert "cloudCopyInitBtn" in app_js
    assert "bakeoffCopyCmdBtn" in app_js
