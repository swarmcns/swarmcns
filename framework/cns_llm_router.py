"""Unified Optional Per-Task Model Router, OpenRouter Support & Hard FinOps Caps for EOS.

Pure Python 3.10+ standard library + sibling EOS modules (zero external runtime
dependencies). Defaults to ``$0`` built-in deterministic mode (``local``) and is
strictly decoupled from the ``v1.10.0`` Companion Node (``companion_node`` is
reserved).

Security & FinOps invariants:
- Zero-leak secrets: configs persist ONLY environment variable names
  (``OPENROUTER_API_KEY``, etc.) in ``0o600`` gitignored ``.eos-local/models.json``
  (primary repo root, strictly non-nested ``.eos-local/models.lock``) and never echo
  raw secret values.
- SSRF defense-in-depth: loopback-only HTTP (``127.0.0.1``/``localhost``/``::1``,
  proxy bypass, redirects disabled) for Ollama/LM Studio; HTTPS-only + private/
  metadata IP/DNS blocking + ``_NoRedirectHandler`` on POST + ``4 MiB`` response cap
  for remote endpoints.
- Pure 256-state ``evaluate_model_routing_budget_gate()`` (8 booleans -> Lean 4 ``#59``)
  enforces untrusted card denial, ``MAX_TOKENS`` fail-loud, OpenRouter-aware
  cross-model verifier family enforcement on every hop, anti-escalation cost guard,
  and hard USD/token caps with ``$0`` downgrade + deduplicated Owner Inbox alerting.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
from dataclasses import dataclass, field
import hmac
import http.client
import http.server
import inspect
import ipaddress
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterator, Mapping, Sequence

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    _fcntl = None  # type: ignore[assignment]

try:
    from _atomic import atomic_write_text
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import atomic_write_text

try:
    import cns_secret_patterns
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_secret_patterns  # type: ignore[no-redef]

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security  # type: ignore[no-redef]

try:
    from cns_version import CNS_VERSION
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from .cns_version import CNS_VERSION
    except ImportError:
        CNS_VERSION = "0.0.0-unknown"


# ---------------------------------------------------------------------------
# Constants, Surfaces, Cost Tiers & Provider Catalog (12 Presets)
# ---------------------------------------------------------------------------

TASK_SURFACES: tuple[str, ...] = (
    "dashboard_chat",
    "email_cos",
    "inbox_triage",
    "autopilot_reflex",
    "headless_worker",
    "cross_model_verifier",
    "summarizer_and_digest",
    "micro_swarm",
)
RESERVED_TASK_SURFACES: tuple[str, ...] = ("companion_node",)
ALL_TASK_SURFACES: tuple[str, ...] = (*TASK_SURFACES, *RESERVED_TASK_SURFACES)

COST_TIERS: tuple[str, ...] = ("zero", "low", "standard", "frontier")
COST_TIER_RANK: dict[str, int] = {tier: idx for idx, tier in enumerate(COST_TIERS)}

MAX_FALLBACK_HOPS = 5
MAX_RESPONSE_BYTES = 4 * 1024 * 1024  # 4 MiB hard response cap
CIRCUIT_BREAKER_THRESHOLD = 3
CIRCUIT_BREAKER_COOLDOWNS: tuple[int, ...] = (60, 180, 600)
DEFAULT_TIMEOUT_SECONDS = 60
DEFAULT_MAX_TOKENS_PER_CALL = 65536
DEFAULT_MAX_OUTPUT_TOKENS_FALLBACK = 65536
DEFAULT_MIN_RESPONSE_TOKENS = 4096

SURFACE_MIN_RESPONSE_TOKENS_FALLBACK: dict[str, int] = {
    "dashboard_chat": 4096,
    "email_cos": 2048,
    "inbox_triage": 1024,
    "autopilot_reflex": 1536,
    "headless_worker": 8192,
    "cross_model_verifier": 4096,
    "summarizer_and_digest": 4096,
    "micro_swarm": 1024,
}

SAFE_ENV_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
SAFE_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

_LOGGER = logging.getLogger(__name__)

# Declarative effort levels & capability fallbacks (zero hardcoded model-version regexes).
EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "max")
DEFAULT_EFFORT_FALLBACK: str = "medium"
EFFORT_THINKING_BUDGET_RATIO_FALLBACK: dict[str, float] = {
    "low": 0.125,
    "medium": 0.30,
    "high": 0.50,
    "max": 0.75,
}
VALID_EFFORT_WIRE_FORMATS: tuple[str, ...] = (
    "none",
    "gemini_thinking",
    "gemini_thinking_level",
    "anthropic_thinking",
    "anthropic_adaptive",
    "openai_reasoning_effort",
    "openrouter_reasoning",
)
VALID_MAX_TOKENS_PARAMS: tuple[str, ...] = (
    "max_tokens",
    "max_completion_tokens",
    "maxOutputTokens",
)
VALID_CEREMONY_HINTS: tuple[str, ...] = ("C0", "C1", "C2")

_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK: dict[str, Any] = {
    "supports_effort": True,
    "supports_thinking_budget": False,
    "effort_wire_format": "openai_reasoning_effort",
    "max_tokens_param": "max_tokens",
    "supports_temperature": True,
    "supports_json_mode": True,
    "default_ceremony_hint": "C1",
    "context_limit": 32768,
    "max_output_tokens": 32768,
    "effort_levels": EFFORT_LEVELS,
}

# Used ONLY when central config/Settings and dynamic catalog cache have no entry for a model.
PROVIDER_CAPABILITIES_FALLBACK: dict[str, dict[str, Any]] = {
    "local": {
        "supports_effort": False,
        "supports_thinking_budget": False,
        "effort_wire_format": "none",
        "max_tokens_param": "max_tokens",
        "supports_temperature": True,
        "supports_json_mode": False,
        "default_ceremony_hint": "C0",
        "context_limit": 0,
        "max_output_tokens": 0,
        "effort_levels": (),
    },
    "gemini": {
        "supports_effort": True,
        "supports_thinking_budget": True,
        "effort_wire_format": "gemini_thinking",
        "max_tokens_param": "maxOutputTokens",
        "supports_temperature": True,
        "supports_json_mode": True,
        "default_ceremony_hint": "C0",
        "context_limit": 1000000,
        "max_output_tokens": 65536,
        "effort_levels": EFFORT_LEVELS,
    },
    "anthropic": {
        "supports_effort": True,
        "supports_thinking_budget": True,
        "effort_wire_format": "anthropic_thinking",
        "max_tokens_param": "max_tokens",
        "supports_temperature": True,
        "supports_json_mode": False,
        "default_ceremony_hint": "C0",
        "context_limit": 200000,
        "max_output_tokens": 64000,
        "effort_levels": EFFORT_LEVELS,
    },
    "openai": {
        "supports_effort": False,
        "supports_thinking_budget": False,
        "effort_wire_format": "none",
        "max_tokens_param": "max_tokens",
        "omit_max_tokens_by_default": True,
        "supports_temperature": True,
        "supports_json_mode": True,
        "default_ceremony_hint": "C0",
        "context_limit": 128000,
        "max_output_tokens": 32768,
        "effort_levels": ("low", "medium", "high"),
        "effort_map": {"max": "high"},
    },
    "openrouter": {
        "supports_effort": True,
        "supports_thinking_budget": False,
        "effort_wire_format": "openrouter_reasoning",
        "max_tokens_param": "max_tokens",
        "supports_temperature": True,
        "supports_json_mode": True,
        "default_ceremony_hint": "C0",
        "context_limit": 128000,
        "max_output_tokens": 65536,
        "effort_levels": EFFORT_LEVELS,
    },
    "ollama": dict(_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK),
    "lmstudio": dict(_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK),
    "vllm": {
        **_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK,
        "supports_json_mode": True,
        "max_tokens_param": "max_tokens",
    },
    "sglang": {
        **_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK,
        "supports_json_mode": True,
        "max_tokens_param": "max_tokens",
    },
    "llamacpp": {
        **_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK,
        "supports_json_mode": True,
        "max_tokens_param": "max_tokens",
    },
    "deepseek": {
        **_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK,
        "default_ceremony_hint": "C0",
        "context_limit": 128000,
    },
    "xai": {
        **_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK,
        "default_ceremony_hint": "C0",
        "context_limit": 128000,
    },
    "groq": {
        **_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK,
        "context_limit": 128000,
    },
    "mistral": {
        **_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK,
        "context_limit": 128000,
    },
    "openai_compat": dict(_OPEN_WEIGHTS_COMPAT_CAPABILITY_FALLBACK),
}

_CAPABILITY_TRAIT_KEYS: tuple[str, ...] = (
    "supports_effort",
    "supports_thinking_budget",
    "supports_thinking_level",
    "effort_wire_format",
    "max_tokens_param",
    "supports_temperature",
    "supports_json_mode",
    "effort_levels",
    "effort_map",
    "thinking_budget",
    "thinking_budget_ratios",
    "default_ceremony_hint",
    "context_limit",
    "max_output_tokens",
    "min_response_tokens",
    "omit_max_tokens_by_default",
)

OPENAI_REASONING_CAPABILITIES_FALLBACK: dict[str, Any] = {
    "supports_effort": True,
    "supports_thinking_budget": False,
    "effort_wire_format": "openai_reasoning_effort",
    "max_tokens_param": "max_completion_tokens",
    "omit_max_tokens_by_default": True,
    "supports_temperature": False,
    "supports_json_mode": True,
    "default_ceremony_hint": "C0",
    "context_limit": 200000,
    "max_output_tokens": 65536,
    "effort_levels": ("low", "medium", "high"),
    "effort_map": {"max": "high"},
}

_DISCOVERED_WIRE_TRAITS_LOCK = threading.Lock()
_DISCOVERED_WIRE_TRAITS: dict[str, dict[str, Any]] = {}

_LOW_COST_TIER_TOKENS: frozenset[str] = frozenset(
    {
        "mini",
        "flash",
        "haiku",
        "nano",
        "small",
        "lite",
        "fast",
        "hydrogen",
        "spark",
        "decision",
        "chat",
        "8b",
        "7b",
        "14b",
    }
)
_STANDARD_TIER_TOKENS: frozenset[str] = frozenset({"sonnet"})
_FRONTIER_TIER_TOKENS: frozenset[str] = frozenset(
    {
        "opus",
        "pro",
        "ultra",
        "neon",
        "carbon",
        "max",
        "reasoner",
        "r1",
        "large",
        "235b",
        "405b",
        "671b",
    }
)
_BUDGET_OPEN_WEIGHTS_VENDORS: frozenset[str] = frozenset({"deepseek", "groq", "llama", "qwen"})

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
    }
)
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_METADATA_V4_NET = ipaddress.ip_network("169.254.0.0/16")

PROVIDER_CATALOG: list[dict[str, Any]] = [
    {
        "id": "local",
        "label": "Built-In Commands Only ($0, No AI)",
        "kind": "local",
        "cost_tier": "zero",
        "default_base_url": "",
        "default_model": "cns-local",
        "default_api_key_env": "",
        "requires_key": False,
        "local_detect": False,
        "supports_reasoning": False,
        "supports_streaming": False,
        "notes": "Zero API keys, zero AI inference: explicit /commands and structured repo lookup only. Choose Ollama/LM Studio ($0 local LLM) or a cloud provider for natural-language reasoning and prose drafting.",
    },
    {
        "id": "ollama",
        "label": "Ollama (Local Models, $0)",
        "kind": "openai_compat",
        "cost_tier": "zero",
        "default_base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:14b",
        "default_api_key_env": "",
        "requires_key": False,
        "local_detect": True,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Connects to local Ollama OpenAI-compatible server on 127.0.0.1:11434.",
    },
    {
        "id": "lmstudio",
        "label": "LM Studio (Local Models, $0)",
        "kind": "openai_compat",
        "cost_tier": "zero",
        "default_base_url": "http://127.0.0.1:1234/v1",
        "default_model": "local-model",
        "default_api_key_env": "",
        "requires_key": False,
        "local_detect": True,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Connects to local LM Studio OpenAI-compatible server on 127.0.0.1:1234.",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter (Any Model)",
        "kind": "openai_compat",
        "cost_tier": "standard",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": "openai/gpt-4.1-mini",
        "default_api_key_env": "OPENROUTER_API_KEY",
        "requires_key": True,
        "local_detect": False,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Route to any OpenRouter model slug (e.g. anthropic/claude-sonnet-4, google/gemini-2.5-flash, openai/gpt-4.1-mini).",
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "kind": "openai_compat",
        "cost_tier": "standard",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4.1-mini",
        "default_api_key_env": "OPENAI_API_KEY",
        "requires_key": True,
        "local_detect": False,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Standard OpenAI Chat Completions API.",
    },
    {
        "id": "anthropic",
        "label": "Anthropic Claude",
        "kind": "anthropic",
        "cost_tier": "standard",
        "default_base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-sonnet-4-20250514",
        "default_api_key_env": "ANTHROPIC_API_KEY",
        "requires_key": True,
        "local_detect": False,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Anthropic Messages API.",
    },
    {
        "id": "gemini",
        "label": "Google Gemini API",
        "kind": "gemini",
        "cost_tier": "standard",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta",
        "default_model": "gemini-2.5-flash",
        "default_api_key_env": "GEMINI_API_KEY",
        "requires_key": True,
        "local_detect": False,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Google Gemini REST API (Paid Tier recommended).",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "kind": "openai_compat",
        "cost_tier": "low",
        "default_base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "default_api_key_env": "DEEPSEEK_API_KEY",
        "requires_key": True,
        "local_detect": False,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "DeepSeek OpenAI-compatible API (deepseek-chat, deepseek-reasoner).",
    },
    {
        "id": "xai",
        "label": "xAI / Grok",
        "kind": "openai_compat",
        "cost_tier": "standard",
        "default_base_url": "https://api.x.ai/v1",
        "default_model": "grok-3-mini",
        "default_api_key_env": "XAI_API_KEY",
        "requires_key": True,
        "local_detect": False,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "xAI Grok OpenAI-compatible API (grok-3-mini, grok-3).",
    },
    {
        "id": "groq",
        "label": "Groq",
        "kind": "openai_compat",
        "cost_tier": "low",
        "default_base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "default_api_key_env": "GROQ_API_KEY",
        "requires_key": True,
        "local_detect": False,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Groq fast inference OpenAI-compatible API (llama-3.3-70b-versatile).",
    },
    {
        "id": "mistral",
        "label": "Mistral",
        "kind": "openai_compat",
        "cost_tier": "low",
        "default_base_url": "https://api.mistral.ai/v1",
        "default_model": "mistral-small-latest",
        "default_api_key_env": "MISTRAL_API_KEY",
        "requires_key": True,
        "local_detect": False,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Mistral AI OpenAI-compatible API (mistral-small-latest, mistral-large-latest).",
    },
    {
        "id": "openai_compat",
        "label": "Custom OpenAI-Compatible",
        "kind": "openai_compat",
        "cost_tier": "zero",
        "default_base_url": "http://127.0.0.1:8000/v1",
        "default_model": "custom-model",
        "default_api_key_env": "CNS_CUSTOM_API_KEY",
        "requires_key": False,
        "local_detect": True,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Any vLLM, LiteLLM, Together, Fireworks, or self-hosted /v1/chat/completions server.",
    },
]

SELF_HOSTED_PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "id": "vllm",
        "label": "vLLM (Self-Hosted OpenAI-Compatible, $0)",
        "kind": "openai_compat",
        "cost_tier": "zero",
        "default_base_url": "http://127.0.0.1:8000/v1",
        "default_model": "Qwen/Qwen2.5-7B-Instruct",
        "default_api_key_env": "VLLM_API_KEY",
        "requires_key": False,
        "local_detect": True,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Connects to local or operator-pinned vLLM OpenAI-compatible server with prefix caching and structured_outputs.",
    },
    {
        "id": "sglang",
        "label": "SGLang (Self-Hosted RadixAttention, $0)",
        "kind": "openai_compat",
        "cost_tier": "zero",
        "default_base_url": "http://127.0.0.1:30000/v1",
        "default_model": "Qwen/Qwen2.5-7B-Instruct",
        "default_api_key_env": "SGLANG_API_KEY",
        "requires_key": False,
        "local_detect": True,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Connects to local or operator-pinned SGLang server with RadixAttention KV prefix caching and guided_regex.",
    },
    {
        "id": "llamacpp",
        "label": "llama.cpp Server (Local Models, $0)",
        "kind": "openai_compat",
        "cost_tier": "zero",
        "default_base_url": "http://127.0.0.1:8080/v1",
        "default_model": "local-model",
        "default_api_key_env": "LLAMACPP_API_KEY",
        "requires_key": False,
        "local_detect": True,
        "supports_reasoning": True,
        "supports_streaming": True,
        "notes": "Connects to local llama.cpp llama-server with GBNF grammar constraints.",
    },
]

ALL_PROVIDER_CATALOG: list[dict[str, Any]] = [*PROVIDER_CATALOG, *SELF_HOSTED_PROVIDER_PRESETS]

PROVIDER_MAP: dict[str, dict[str, Any]] = {p["id"]: p for p in ALL_PROVIDER_CATALOG}

_OFFICIAL_PROVIDER_HOSTS: frozenset[str] = frozenset(
    {
        (urllib.parse.urlsplit(p["default_base_url"]).hostname or "").lower()
        for p in PROVIDER_CATALOG
        if str(p.get("default_base_url") or "").startswith("https://")
    }
    - {""}
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "provider": "local",
    "model": "cns-local",
    "base_url": "",
    "api_key_env": "",
    "context_budget_tokens": 16000,
    "auto_rollover_ratio": 0.80,
    "local_slash_fast_path": True,
}

MODEL_ROUTING_BUDGET_GATE_DECISIONS: tuple[str, ...] = (
    "deny_untrusted_card_override",
    "fail_truncated_max_tokens",
    "deny_verifier_same_family",
    "deny_unapproved_fallback_escalation",
    "downgrade_zero_cost_unconfigured",
    "downgrade_zero_cost_cap_breach",
    "deny_circuit_open",
    "allow_zero_cost_call",
    "allow_paid_call",
)

_ORIG_URLOPEN = urllib.request.urlopen
_ORIG_BUILD_OPENER = urllib.request.build_opener


# ---------------------------------------------------------------------------
# Exceptions & Result Type
# ---------------------------------------------------------------------------


class LlmRouterError(RuntimeError):
    """Base error for EOS unified LLM routing & SSRF/config validation."""

    def __init__(self, message: str, *, code: str = "llm_router_error") -> None:
        super().__init__(message)
        self.code = code


class LlmRouterConfigError(LlmRouterError, ValueError):
    """Raised when ``models.json`` or profile arguments violate security/schema rules."""


class LlmRouterSSRFError(LlmRouterError, PermissionError):
    """Raised when an outbound LLM endpoint URL violates SSRF or redirect policy."""


@dataclass
class LlmResult:
    """Structured result returned by :func:`route_llm_call`."""

    ok: bool
    text: str = ""
    status: str = "ok"
    error: str = ""
    provider: str = "local"
    model: str = "cns-local"
    profile: str = "local_default"
    model_family: str = "unknown"
    cost_tier: str = "zero"
    surface: str = "dashboard_chat"
    gate_decision: str = "allow_zero_cost_call"
    truncated: bool = False
    downgraded_to_zero_cost: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    cost_source: str = "explicit"
    latency_ms: int = 0
    hops_attempted: list[dict[str, Any]] = field(default_factory=list)
    usage_recorded: bool = False
    replica_id: str = ""


# ---------------------------------------------------------------------------
# Pure 256-State Formal Decision Gate (Lean 4 #59 Ready)
# ---------------------------------------------------------------------------


def evaluate_model_routing_budget_gate(
    provider_configured: bool,
    is_paid_provider: bool,
    within_budget_caps: bool,
    card_override_allowed: bool,
    verifier_family_ok: bool,
    fallback_tier_allowed: bool,
    circuit_breaker_closed: bool,
    not_truncated_max_tokens: bool,
) -> str:
    """Evaluate the 256-state (8-boolean) model routing, budget, and safety gate.

    Finite domain (256 states): 8 boolean predicates.
    Invariants proved by ``ModelRoutingBudgetGateMatrix.lean``:
    - ``unconfigured_never_spends``: ``not provider_configured`` never returns ``allow_paid_call``.
    - ``cap_breach_downgrades_to_zero_cost``: paid call with ``not within_budget_caps`` downgrades
      to ``downgrade_zero_cost_cap_breach`` (never ``allow_paid_call``).
    - ``verifier_same_family_denied``: ``not verifier_family_ok`` never allows a call.
    - ``unapproved_fallback_escalation_denied``: ``not fallback_tier_allowed`` never allows a call.
    - ``max_tokens_never_silent_success``: ``not not_truncated_max_tokens`` never allows a call.
    - ``untrusted_card_override_denied``: ``not card_override_allowed`` returns
      ``deny_untrusted_card_override``.
    - ``allow_paid_call_iff``: ``allow_paid_call`` iff all 8 predicates are True.
    """
    if not bool(card_override_allowed):
        return "deny_untrusted_card_override"
    if not bool(not_truncated_max_tokens):
        return "fail_truncated_max_tokens"
    if not bool(verifier_family_ok):
        return "deny_verifier_same_family"
    if not bool(fallback_tier_allowed):
        return "deny_unapproved_fallback_escalation"
    if not bool(provider_configured):
        return "downgrade_zero_cost_unconfigured"
    if bool(is_paid_provider) and not bool(within_budget_caps):
        return "downgrade_zero_cost_cap_breach"
    if not bool(circuit_breaker_closed):
        return "deny_circuit_open"
    if bool(is_paid_provider):
        return "allow_paid_call"
    return "allow_zero_cost_call"


# ---------------------------------------------------------------------------
# Unified OpenRouter-Aware Model Family & Cost Tier Helpers
# ---------------------------------------------------------------------------


_OPENROUTER_AUTO_SLUGS: frozenset[str] = frozenset(
    {
        "openrouter",
        "openrouter/auto",
        "openrouter:openrouter/auto",
        "openrouter/free",
        "openrouter:openrouter/free",
        "openrouter/horizon-alpha",
        "openrouter:openrouter/horizon-alpha",
        "auto",
    }
)
_OPENROUTER_MODIFIERS: frozenset[str] = frozenset(
    {"free", "beta", "nitro", "floor", "online", "extended", "exacto", "thinking"}
)
_OPEN_WEIGHTS_FAMILIES: frozenset[str] = frozenset(
    {
        "open_weights",
        "deepseek",
        "alibaba_qwen",
        "meta_llama",
        "mistral",
        "microsoft_phi",
        "cohere",
    }
)
_CANONICAL_FAMILIES: frozenset[str] = frozenset(
    {"anthropic_claude", "google_gemini", "openai", "xai_grok"} | _OPEN_WEIGHTS_FAMILIES
)


def is_open_weights_family(family: str) -> bool:
    """Return True when ``family`` is an open-weights vendor family token."""
    return str(family or "").strip().lower() in _OPEN_WEIGHTS_FAMILIES
_MULTI_MODEL_PLATFORMS: frozenset[str] = frozenset(
    {
        "openrouter",
        "local",
        "openai_compat",
        "antigravity",
        "antigravity-remote",
        "cursor",
        "cursor-cloud",
        "cursor-agent",
        "copilot",
        "copilot-cloud",
        "copilot-agent",
        "github-copilot",
        "github-copilot-agent",
        "devin",
        "devin-cloud",
        "openhands",
        "openhands-cloud",
        "opencode",
        "windsurf",
        "cline",
        "roo",
        "amp",
        "goose",
    }
)


def resolve_model_family(
    raw_model_or_tool: Any,
    *,
    provider: str = "",
    include_devin: bool = False,
) -> str:
    """Resolve a raw model, OpenRouter slug, or tool name to a canonical family.

    OpenRouter slugs (e.g. ``openrouter:anthropic/claude-sonnet-4``,
    ``openrouter/openai/gpt-4.1-mini:free``) resolve to the underlying vendor
    family. Dynamic meta-routers (``openrouter/auto``, ``openrouter/free``)
    fail closed as ``"unknown"`` so cross-model verification cannot be bypassed.
    """
    clean = str(raw_model_or_tool or "").strip().lower()
    clean_prov = str(provider or "").strip().lower()
    if not clean:
        if clean_prov and clean_prov not in _MULTI_MODEL_PLATFORMS:
            clean = clean_prov
        else:
            return "unknown"

    if clean in _CANONICAL_FAMILIES or (include_devin and clean == "devin"):
        return clean

    if clean in _OPENROUTER_AUTO_SLUGS:
        return "unknown"

    if clean in _MULTI_MODEL_PLATFORMS and not (include_devin and clean.startswith("devin")):
        if clean_prov and clean_prov not in _MULTI_MODEL_PLATFORMS:
            clean = ""
        else:
            return "unknown"

    # Strip leading openrouter: / openrouter/ router prefix to inspect underlying vendor slug
    work = clean
    if work.startswith("openrouter:"):
        work = work[len("openrouter:") :].strip()
    elif work.startswith("openrouter/"):
        work = work[len("openrouter/") :].strip()
    if not work or work in _OPENROUTER_AUTO_SLUGS or work.startswith("openrouter/"):
        return "unknown"

    # Strip trailing OpenRouter routing modifiers (:free, :nitro, etc.)
    if ":" in work:
        head, tail = work.rsplit(":", 1)
        if tail in _OPENROUTER_MODIFIERS:
            work = head

    # Normalize vendor alias "x-ai" -> "xai" before tokenization
    work = work.replace("x-ai/", "xai/").replace("x-ai:", "xai:")

    tokens = [tok for tok in re.split(r"[/:\s._-]+", work) if tok]
    if not tokens:
        return "unknown"

    if ("antigravity" in tokens and any(t in ("neon", "hydrogen", "carbon", "helium") for t in tokens)) or (
        tokens[0] in ("neon", "hydrogen", "carbon", "helium")
    ):
        return "google_gemini"

    for tok in tokens:
        if tok.startswith("claude") or tok.startswith("anthropic"):
            return "anthropic_claude"
    for tok in tokens:
        if tok.startswith("gemini") or tok.startswith("google") or tok.startswith("gemma"):
            return "google_gemini"
    for tok in tokens:
        if tok.startswith("gpt") or tok.startswith("codex") or tok.startswith("openai") or tok in ("o1", "o3", "o4"):
            return "openai"
    for tok in tokens:
        if tok.startswith("grok") or tok.startswith("xai"):
            return "xai_grok"
    if include_devin:
        for tok in tokens:
            if tok.startswith("devin"):
                return "devin"
    for tok in tokens:
        if tok.startswith("deepseek"):
            return "deepseek"
        if tok.startswith("qwen"):
            return "alibaba_qwen"
        if tok.startswith("llama"):
            return "meta_llama"
        if (
            tok.startswith("mistral")
            or tok.startswith("codestral")
            or tok.startswith("devstral")
            or tok.startswith("pixtral")
            or tok.startswith("mixtral")
        ):
            return "mistral"
        if tok == "phi" or re.match(r"^phi[0-9]", tok):
            return "microsoft_phi"
        if tok == "cohere" or tok.startswith("command"):
            return "cohere"

    # Provider fallback ONLY for single-vendor providers (never openrouter or multi-model platforms!)
    if clean_prov and clean_prov not in _MULTI_MODEL_PLATFORMS:
        if clean_prov in ("anthropic", "claude", "claude-cloud"):
            return "anthropic_claude"
        if clean_prov in ("gemini", "google"):
            return "google_gemini"
        if clean_prov in ("openai", "codex", "codex-cloud"):
            return "openai"
        if clean_prov == "xai":
            return "xai_grok"
        if clean_prov == "deepseek":
            return "deepseek"
        if clean_prov == "mistral":
            return "mistral"
        if clean_prov == "cohere":
            return "cohere"

    return "unknown"


def infer_cost_tier(
    provider: str,
    model: str = "",
    base_url: str = "",
    explicit_tier: str | None = None,
) -> str:
    """Infer deterministic cost tier (``zero < low < standard < frontier``)."""
    if explicit_tier is not None and str(explicit_tier).strip().lower() in COST_TIER_RANK:
        return str(explicit_tier).strip().lower()
    prov = str(provider or "local").strip().lower()
    if prov == "local":
        return "zero"
    if base_url:
        try:
            host = (urllib.parse.urlsplit(base_url).hostname or "").strip().lower()
            if host in LOOPBACK_HOSTS:
                return "zero"
        except ValueError:
            pass
    if prov in ("ollama", "lmstudio", "vllm", "sglang", "llamacpp"):
        return "zero"
    low_m = str(model or "").strip().lower()
    if low_m:
        bare_m = low_m
        if bare_m.startswith("openrouter:"):
            bare_m = bare_m[len("openrouter:") :].strip()
        elif bare_m.startswith("openrouter/"):
            bare_m = bare_m[len("openrouter/") :].strip()
        tokens = [t for t in re.split(r"[/:\s._-]+", bare_m) if t]
        # Economy tier markers (-mini, -nano, -flash, -haiku, -lite, -fast, hydrogen) win over
        # flagship family tokens so *-mini stays in "low".
        if any(t in _LOW_COST_TIER_TOKENS for t in tokens if t != "chat"):
            return "low"
        if any(t in _FRONTIER_TIER_TOKENS for t in tokens):
            return "frontier"
        if any(t in _STANDARD_TIER_TOKENS for t in tokens):
            return "standard"
        if "chat" in tokens and any(t.startswith(tuple(_BUDGET_OPEN_WEIGHTS_VENDORS)) for t in tokens):
            return "low"
        # Consult declarative central FinOps pricing catalog (zero version regexes).
        try:
            if __package__:
                from . import cns_finops as _cns_finops
            else:
                import cns_finops as _cns_finops  # type: ignore[no-redef]
            p_models = (_cns_finops.DEFAULT_PRICING_FALLBACK or {}).get("models") or {}
            cand_keys = [bare_m, bare_m.rsplit("/", 1)[-1]]
            rate_entry = next((p_models[k] for k in cand_keys if k in p_models and isinstance(p_models[k], Mapping)), None)
            if rate_entry is None:
                leaf = cand_keys[-1]
                for pk, pv in p_models.items():
                    if isinstance(pv, Mapping) and (leaf == pk or leaf.startswith(pk + "-")):
                        rate_entry = pv
                        break
            if isinstance(rate_entry, Mapping):
                in_1m = float(rate_entry.get("input_per_1m") or 0.0)
                out_1m = float(rate_entry.get("output_per_1m") or 0.0)
                if out_1m >= 12.0:
                    return "frontier"
                if (0.0 < out_1m <= 2.5) or (out_1m == 0.0 and 0.0 < in_1m <= 0.50):
                    return "low"
        except Exception:  # noqa: BLE001
            pass
        if any(t.startswith(tuple(_BUDGET_OPEN_WEIGHTS_VENDORS)) for t in tokens):
            return "low"
    spec = PROVIDER_MAP.get(prov)
    if spec and spec.get("cost_tier") in COST_TIER_RANK:
        return str(spec["cost_tier"])
    return "standard"


# ---------------------------------------------------------------------------
# SSRF Guard, Redirect Blocker & Bounded Reader
# ---------------------------------------------------------------------------


def _has_control_chars(value: str) -> bool:
    for ch in value:
        code = ord(ch)
        if code < 0x20 or (0x7F <= code <= 0x9F):
            return True
    return False


_LEGACY_IPV4_PART_RE = re.compile(r"^(?:0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)$")


def _parse_legacy_ipv4_literal(raw: str) -> ipaddress.IPv4Address | None:
    """Pure-stdlib POSIX ``inet_aton`` parser for hex/octal/decimal/short-form IPv4 literals."""
    if not raw or raw.startswith(".") or raw.endswith(".") or ".." in raw:
        return None
    parts = raw.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    vals: list[int] = []
    for part in parts:
        if not _LEGACY_IPV4_PART_RE.fullmatch(part):
            return None
        try:
            if part.startswith(("0x", "0X")):
                val = int(part, 16)
            elif part.startswith("0") and len(part) > 1:
                val = int(part, 8)
            else:
                val = int(part, 10)
        except ValueError:
            return None
        vals.append(val)
    if len(vals) == 1:
        if vals[0] > 0xFFFFFFFF:
            return None
        ip_int = vals[0]
    elif len(vals) == 2:
        if vals[0] > 0xFF or vals[1] > 0xFFFFFF:
            return None
        ip_int = (vals[0] << 24) | vals[1]
    elif len(vals) == 3:
        if vals[0] > 0xFF or vals[1] > 0xFF or vals[2] > 0xFFFF:
            return None
        ip_int = (vals[0] << 24) | (vals[1] << 16) | vals[2]
    else:
        if any(v > 0xFF for v in vals):
            return None
        ip_int = (vals[0] << 24) | (vals[1] << 16) | (vals[2] << 8) | vals[3]
    try:
        return ipaddress.IPv4Address(ip_int)
    except ValueError:
        return None


def _parse_ip_with_optional_scope(raw: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, str] | None:
    clean = str(raw or "").strip()
    if clean.startswith("[") and clean.endswith("]"):
        clean = clean[1:-1]
    if not clean:
        return None
    scope = ""
    if "%" in clean:
        clean, scope = clean.split("%", 1)
    try:
        return ipaddress.ip_address(clean), scope
    except ValueError:
        if not scope:
            legacy_v4 = _parse_legacy_ipv4_literal(clean)
            if legacy_v4 is not None:
                return legacy_v4, ""
        return None


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    if isinstance(ip_obj, ipaddress.IPv6Address):
        mapped = ip_obj.ipv4_mapped
        if mapped is not None:
            return _is_blocked_ip(mapped)
    if ip_obj.is_loopback:
        return "loopback IP"
    if isinstance(ip_obj, ipaddress.IPv4Address):
        if ip_obj in _METADATA_V4_NET:
            return "link-local/metadata IP"
        if ip_obj in _CGNAT_NET:
            return "CGNAT IP"
    if ip_obj.is_link_local:
        return "link-local/metadata IP"
    if ip_obj.is_private:
        return "private IP"
    if ip_obj.is_multicast:
        return "multicast IP"
    if ip_obj.is_reserved:
        return "reserved IP"
    if ip_obj.is_unspecified:
        return "unspecified IP"
    return None


_LOCAL_ONLY_PROVIDER_IDS: frozenset[str] = frozenset({
    "ollama",
    "lmstudio",
    "vllm",
    "sglang",
    "llamacpp",
})

_CLOUD_METADATA_V6_NETS: tuple[ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)
_ALIBABA_METADATA_V4 = ipaddress.ip_address("100.100.100.200")


def _is_strictly_loopback_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.sixtofour is not None or ip_obj.teredo is not None:
            return False
        if ip_obj.ipv4_mapped is not None:
            return bool(ip_obj.ipv4_mapped.is_loopback)
    return bool(ip_obj.is_loopback)


def _is_cloud_metadata_ip_hard(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    target: ipaddress.IPv4Address | ipaddress.IPv6Address = ip_obj
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        target = ip_obj.ipv4_mapped
    if isinstance(target, ipaddress.IPv4Address):
        return (target in _METADATA_V4_NET) or (target == _ALIBABA_METADATA_V4)
    return any(target in net for net in _CLOUD_METADATA_V6_NETS) or target.is_link_local


def _ip_in_allowed_lan_cidrs(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    allowed_lan_cidrs: Sequence[str],
) -> bool:
    if not allowed_lan_cidrs:
        return False
    target: ipaddress.IPv4Address | ipaddress.IPv6Address = ip_obj
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        target = ip_obj.ipv4_mapped
    if _is_cloud_metadata_ip_hard(target) or target.is_unspecified or target.is_multicast or target.is_reserved:
        return False
    if not target.is_private or target.is_loopback:
        return False
    for raw_cidr in allowed_lan_cidrs:
        try:
            net = ipaddress.ip_network(str(raw_cidr).strip(), strict=False)
        except ValueError:
            continue
        if net.version == target.version and target in net:
            # Never honor a CIDR that overlaps cloud metadata space.
            if isinstance(net, ipaddress.IPv4Network) and (
                net.overlaps(_METADATA_V4_NET) or _ALIBABA_METADATA_V4 in net
            ):
                continue
            if isinstance(net, ipaddress.IPv6Network) and any(net.overlaps(mn) for mn in _CLOUD_METADATA_V6_NETS):
                continue
            return True
    return False


def resolve_and_validate_outbound_llm_url(
    url: str,
    *,
    provider: str = "",
    allow_loopback_http: bool = False,
    allow_private_lan_cidrs: Sequence[str] = (),
    allow_insecure_lan_http: bool = False,
    resolve_dns: bool = True,
    _allow_official_dns_fallback_for_mocked_transport: bool = False,
) -> tuple[str, list[str]]:
    """Validate an LLM endpoint URL and return ``(cleaned_url, validated_ips)`` for IP-pinning."""
    if not isinstance(url, str):
        raise LlmRouterConfigError("Endpoint URL must be a string", code="invalid_url")
    if _has_control_chars(url):
        raise LlmRouterConfigError("Endpoint URL must not contain control characters", code="invalid_url")
    cleaned = url.strip()
    if not cleaned:
        raise LlmRouterConfigError("Endpoint URL must not be empty", code="invalid_url")
    if any(ch.isspace() for ch in cleaned):
        raise LlmRouterConfigError("Endpoint URL must not contain whitespace", code="invalid_url")

    try:
        parsed = urllib.parse.urlsplit(cleaned)
    except ValueError as exc:
        raise LlmRouterConfigError(f"Malformed endpoint URL: {exc}", code="invalid_url") from exc

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise LlmRouterSSRFError("Endpoint URL must not embed credentials", code="ssrf_credentials_denied")

    scheme = parsed.scheme.lower()
    try:
        port = parsed.port
    except ValueError as exc:
        raise LlmRouterConfigError(f"Invalid port in endpoint URL: {exc}", code="invalid_port") from exc

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise LlmRouterConfigError("Endpoint URL is missing a valid hostname", code="invalid_host")

    prov = str(provider or "").strip().lower()
    unquoted_host = urllib.parse.unquote(hostname)
    parsed_literal = _parse_ip_with_optional_scope(unquoted_host)
    is_loopback_host = hostname in LOOPBACK_HOSTS or (
        parsed_literal is not None and not parsed_literal[1] and _is_strictly_loopback_ip(parsed_literal[0])
    )
    has_lan_opt_in = bool(allow_private_lan_cidrs)

    if prov in ("ollama", "lmstudio") and not is_loopback_host and not has_lan_opt_in:
        raise LlmRouterSSRFError(
            f"Local provider {prov!r} requires a loopback URL (127.0.0.1 / localhost / ::1), got {hostname!r}",
            code="ssrf_loopback_required",
        )

    if is_loopback_host:
        if not (allow_loopback_http or prov in (*_LOCAL_ONLY_PROVIDER_IDS, "openai_compat")):
            raise LlmRouterSSRFError(
                f"Blocked loopback host {hostname!r} for remote provider {prov or 'custom'!r}",
                code="ssrf_loopback_denied",
            )
        if scheme not in ("http", "https"):
            raise LlmRouterSSRFError(
                f"Loopback URL must use http:// or https:// (got {scheme or 'none'}://)",
                code="ssrf_scheme_denied",
            )
        if parsed_literal is not None:
            ip_obj, scope = parsed_literal
            if scope or not _is_strictly_loopback_ip(ip_obj):
                raise LlmRouterSSRFError(
                    f"Blocked non-loopback literal IP {hostname!r} for loopback host",
                    code="ssrf_non_loopback_resolution",
                )
            return cleaned.rstrip("/"), [str(ip_obj)]
        if not resolve_dns:
            return cleaned.rstrip("/"), []
        target_port = port or (443 if scheme == "https" else 80)
        try:
            addr_infos = socket.getaddrinfo(hostname, target_port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise LlmRouterSSRFError(
                f"DNS resolution failed for loopback host {hostname!r}: {exc}",
                code="ssrf_dns_failed",
            ) from exc
        if not addr_infos:
            raise LlmRouterSSRFError(
                f"DNS resolution returned no addresses for loopback host {hostname!r}",
                code="ssrf_dns_empty",
            )
        loopback_ips: list[str] = []
        seen_lb: set[str] = set()
        for info in addr_infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            raw_ip = str(sockaddr[0])
            if raw_ip in seen_lb:
                continue
            seen_lb.add(raw_ip)
            parsed_res = _parse_ip_with_optional_scope(raw_ip)
            if parsed_res is None or parsed_res[1] or not _is_strictly_loopback_ip(parsed_res[0]):
                raise LlmRouterSSRFError(
                    f"Blocked non-loopback IP resolution {raw_ip!r} for loopback host {hostname!r}",
                    code="ssrf_non_loopback_resolution",
                )
            loopback_ips.append(str(parsed_res[0]))
        if not loopback_ips:
            raise LlmRouterSSRFError(
                f"DNS resolution returned no valid loopback addresses for {hostname!r}",
                code="ssrf_dns_empty",
            )
        return cleaned.rstrip("/"), loopback_ips

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith((".localhost", ".local", ".internal")):
        raise LlmRouterSSRFError(
            f"Blocked local/metadata host: {hostname}",
            code="ssrf_host_denied",
        )

    # Literal IP check (cloud metadata ALWAYS blocked; private LAN only when explicitly pinned).
    if parsed_literal is not None:
        ip_obj, scope = parsed_literal
        if scope:
            raise LlmRouterSSRFError("Blocked scoped IPv6 literal in remote LLM URL", code="ssrf_ip_denied")
        if _is_cloud_metadata_ip_hard(ip_obj):
            raise LlmRouterSSRFError("Blocked link-local/metadata IP in LLM URL", code="ssrf_ip_denied")
        if _ip_in_allowed_lan_cidrs(ip_obj, allow_private_lan_cidrs):
            if scheme == "http" and not allow_insecure_lan_http:
                raise LlmRouterSSRFError(
                    "Private-LAN replica requires https:// unless allow_insecure_lan_http=true in local 0o600 config",
                    code="ssrf_scheme_denied",
                )
            if scheme not in ("http", "https"):
                raise LlmRouterSSRFError(
                    f"Private-LAN LLM URL must use http:// or https:// (got {scheme or 'none'}://)",
                    code="ssrf_scheme_denied",
                )
            return cleaned.rstrip("/"), [str(ip_obj)]
        reason = _is_blocked_ip(ip_obj) or "direct IP literal"
        raise LlmRouterSSRFError(
            f"Blocked {reason} in remote LLM URL",
            code="ssrf_ip_denied",
        )

    if scheme != "https" and not (scheme == "http" and has_lan_opt_in and allow_insecure_lan_http):
        raise LlmRouterSSRFError(
            f"Remote LLM URL must use https:// (got {scheme or 'none'}://)",
            code="ssrf_scheme_denied",
        )

    if not resolve_dns:
        return cleaned.rstrip("/"), []

    target_port = port or (443 if scheme == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(hostname, target_port, type=socket.SOCK_STREAM)
    except OSError as exc:
        if _allow_official_dns_fallback_for_mocked_transport and hostname in _OFFICIAL_PROVIDER_HOSTS:
            return cleaned.rstrip("/"), []
        raise LlmRouterSSRFError(
            f"DNS resolution failed for LLM host {hostname!r}: {exc}",
            code="ssrf_dns_failed",
        ) from exc

    if not addr_infos:
        raise LlmRouterSSRFError(
            f"DNS resolution returned no addresses for LLM host {hostname!r}",
            code="ssrf_dns_empty",
        )

    validated_ips: list[str] = []
    seen_ips: set[str] = set()
    all_pinned_lan = True
    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        raw_ip = str(sockaddr[0])
        if raw_ip in seen_ips:
            continue
        seen_ips.add(raw_ip)
        parsed_resolved = _parse_ip_with_optional_scope(raw_ip)
        if parsed_resolved is None:
            raise LlmRouterSSRFError(
                f"Unparseable resolved IP for {hostname!r}: {raw_ip!r}",
                code="ssrf_dns_unparseable",
            )
        ip_obj, scope = parsed_resolved
        if scope:
            raise LlmRouterSSRFError(
                f"Blocked scoped IPv6 resolution for {hostname!r}",
                code="ssrf_dns_scoped",
            )
        if _is_cloud_metadata_ip_hard(ip_obj):
            raise LlmRouterSSRFError(
                f"Blocked DNS resolution to link-local/metadata IP for {hostname!r}",
                code="ssrf_dns_private_ip",
            )
        if _ip_in_allowed_lan_cidrs(ip_obj, allow_private_lan_cidrs):
            validated_ips.append(str(ip_obj))
            continue
        all_pinned_lan = False
        reason = _is_blocked_ip(ip_obj)
        if reason is not None:
            raise LlmRouterSSRFError(
                f"Blocked DNS resolution to {reason} for {hostname!r}",
                code="ssrf_dns_private_ip",
            )
        validated_ips.append(str(ip_obj))

    if scheme == "http" and not (all_pinned_lan and validated_ips and allow_insecure_lan_http):
        raise LlmRouterSSRFError(
            f"Remote LLM URL must use https:// (got http:// for {hostname!r})",
            code="ssrf_scheme_denied",
        )

    return cleaned.rstrip("/"), validated_ips


def validate_outbound_llm_url(
    url: str,
    *,
    provider: str = "",
    allow_loopback_http: bool = False,
    allow_private_lan_cidrs: Sequence[str] = (),
    allow_insecure_lan_http: bool = False,
    resolve_dns: bool = True,
    _allow_official_dns_fallback_for_mocked_transport: bool = False,
) -> str:
    """Validate an LLM endpoint URL against SSRF, scheme, loopback, and DNS rules."""
    cleaned, _ips = resolve_and_validate_outbound_llm_url(
        url,
        provider=provider,
        allow_loopback_http=allow_loopback_http,
        allow_private_lan_cidrs=allow_private_lan_cidrs,
        allow_insecure_lan_http=allow_insecure_lan_http,
        resolve_dns=resolve_dns,
        _allow_official_dns_fallback_for_mocked_transport=_allow_official_dns_fallback_for_mocked_transport,
    )
    return cleaned


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Fail-closed redirect blocker for all LLM HTTP requests (loopback + remote POST)."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        if fp is not None:
            try:
                fp.close()
            except Exception:
                pass
        raise LlmRouterSSRFError(
            f"Blocked HTTP {code} redirect on LLM request to preserve credentials and SSRF invariants",
            code="ssrf_redirect_blocked",
        )


class _PinnedLANHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection pinned strictly to an operator-authorized private-LAN IP."""

    def __init__(
        self,
        host: str,
        port: int | None = None,
        *,
        pinned_ip: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(host, port=port, **kwargs)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        connect_host = self._pinned_ip or self.host
        self.sock = socket.create_connection((connect_host, self.port), self.timeout, self.source_address)


class _PinnedLANHTTPHandler(urllib.request.HTTPHandler):
    """HTTPHandler used ONLY when operator-pinned private-LAN HTTP is explicitly authorized."""

    def __init__(self, *, pinned_ips: dict[str, str]) -> None:
        super().__init__()
        self._pinned_ips = pinned_ips

    def http_open(self, req: urllib.request.Request) -> Any:
        parsed = urllib.parse.urlsplit(req.full_url)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        pinned_ip = self._pinned_ips.get(host)
        if not pinned_ip:
            raise LlmRouterSSRFError(
                f"Refusing unpinned HTTP connection to {host!r}",
                code="ssrf_unpinned_ip",
            )

        def _make_conn(conn_host: str, timeout: float = socket._GLOBAL_DEFAULT_TIMEOUT, **kw: Any) -> _PinnedLANHTTPConnection:  # type: ignore[assignment]
            return _PinnedLANHTTPConnection(conn_host, timeout=timeout, pinned_ip=pinned_ip, **kw)

        return self.do_open(_make_conn, req)


def _build_llm_opener(
    *,
    is_loopback: bool,
    pinned_ips: dict[str, str] | None = None,
    allow_private_lan: bool = False,
    allow_insecure_lan_http: bool = False,
    disable_env_proxy: bool = True,
) -> urllib.request.OpenerDirector:
    """Build an IP-pinned ``OpenerDirector`` with ambient proxies and redirects disabled."""
    if urllib.request.build_opener is not _ORIG_BUILD_OPENER:
        # Preserve test monkeypatches on urllib.request.build_opener while keeping proxy bypass arg shape
        if is_loopback or disable_env_proxy:
            return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
        return urllib.request.build_opener(_NoRedirectHandler())

    if __package__:
        from . import cns_hub_client as _cns_hub_client
        from . import cns_webhooks as _cns_webhooks
    else:  # pragma: no cover - direct framework/ import path
        import cns_hub_client as _cns_hub_client  # type: ignore[no-redef]
        import cns_webhooks as _cns_webhooks  # type: ignore[no-redef]

    eff_pins: dict[str, str] = dict(pinned_ips or {})
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.UnknownHandler())
    if disable_env_proxy or is_loopback:
        opener.add_handler(urllib.request.ProxyHandler({}))
    if is_loopback:
        opener.add_handler(_cns_hub_client._PinnedLoopbackHTTPHandler(pinned_ips=eff_pins))
    elif allow_private_lan and allow_insecure_lan_http:
        opener.add_handler(_PinnedLANHTTPHandler(pinned_ips=eff_pins))
    opener.add_handler(
        _cns_webhooks._PinnedSSRFHTTPSHandler(
            context=ssl.create_default_context(),
            allow_private=bool(is_loopback or allow_private_lan),
            pinned_ips=eff_pins,
        )
    )
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(_NoRedirectHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    return opener


def _read_bounded_response(resp: Any, *, max_bytes: int = MAX_RESPONSE_BYTES) -> bytes:
    """Read HTTP response capped at ``max_bytes`` (fail loud on oversize)."""
    read_fn = getattr(resp, "read", None)
    if not callable(read_fn):
        raise LlmRouterError("Invalid HTTP response object (missing read())", code="invalid_response")
    accepts_size = False
    try:
        sig = inspect.signature(read_fn)
        accepts_size = any(
            p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
            for p in sig.parameters.values()
        )
    except (TypeError, ValueError):
        accepts_size = True
    raw_bytes = read_fn(max_bytes + 1) if accepts_size else read_fn()
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise LlmRouterError("Invalid HTTP response body type", code="invalid_response")
    if len(raw_bytes) > max_bytes:
        raise LlmRouterError(
            f"LLM response exceeded {max_bytes // (1024 * 1024)} MiB hard cap",
            code="response_too_large",
        )
    return bytes(raw_bytes)


_INLINE_KV_SECRET_RE = re.compile(
    r"(?i)((?:x-api-key|x-goog-api-key|api[_-]?key|access[_-]?token|secret[_-]?key|client[_-]?secret|authorization)\s*[:=]\s*['\"]?)[A-Za-z0-9._+/=-]{8,}"
)


def _redact_http_error_text(text: str) -> str:
    clean = cns_security.sanitize_untrusted_text(str(text or ""))
    clean = cns_secret_patterns.redact_secrets(clean)
    clean = cns_secret_patterns.redact_url_query_string(clean)
    clean = _INLINE_KV_SECRET_RE.sub(r"\1[REDACTED]", clean)
    return clean


def _extract_http_error_detail(exc: urllib.error.HTTPError) -> str:
    """Read and redact an ``HTTPError`` body so diagnostics never leak secrets or mask errors."""
    status = getattr(exc, "code", None)
    reason = str(getattr(exc, "reason", "") or "").strip()
    detail = ""
    try:
        raw_bytes = exc.read(2048) if hasattr(exc, "read") else b""
        if isinstance(raw_bytes, bytes) and raw_bytes:
            raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
            try:
                parsed = json.loads(raw_text)
                if isinstance(parsed, dict):
                    err_obj = parsed.get("error")
                    if isinstance(err_obj, dict) and err_obj.get("message"):
                        detail = str(err_obj["message"])
                    elif isinstance(err_obj, str):
                        detail = err_obj
                    elif parsed.get("message"):
                        detail = str(parsed["message"])
                    elif parsed.get("detail"):
                        detail = str(parsed["detail"])
            except json.JSONDecodeError:
                pass
            if not detail:
                detail = " ".join(raw_text.split())
    except Exception:
        detail = ""
    if detail:
        clean_detail = _redact_http_error_text(detail)[:360]
        return f"HTTP {status}: {clean_detail}" if status else clean_detail
    safe_reason = _redact_http_error_text(reason or str(exc))
    return f"HTTP {status} {safe_reason}".strip() if status else safe_reason


def _send_http_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    *,
    provider: str,
    timeout_seconds: int | float = DEFAULT_TIMEOUT_SECONDS,
    resolve_dns: bool = True,
    allow_private_lan_cidrs: Sequence[str] = (),
    allow_insecure_lan_http: bool = False,
    disable_env_proxy: bool = True,
) -> tuple[dict[str, Any] | None, int | None, str, str]:
    """Send SSRF-validated IP-pinned POST JSON request; return ``(data, http_status, error_code, error_msg)``."""
    mocked_urlopen = urllib.request.urlopen is not _ORIG_URLOPEN
    mocked_opener = urllib.request.build_opener is not _ORIG_BUILD_OPENER
    try:
        safe_url, validated_ips = resolve_and_validate_outbound_llm_url(
            url,
            provider=provider,
            allow_loopback_http=False,
            allow_private_lan_cidrs=allow_private_lan_cidrs,
            allow_insecure_lan_http=allow_insecure_lan_http,
            resolve_dns=resolve_dns,
            _allow_official_dns_fallback_for_mocked_transport=(mocked_urlopen or mocked_opener),
        )
    except LlmRouterError as exc:
        return None, None, exc.code, _redact_http_error_text(str(exc))

    parsed_u = urllib.parse.urlsplit(safe_url)
    host_norm = (parsed_u.hostname or "").strip().lower().rstrip(".")
    is_loopback = host_norm in LOOPBACK_HOSTS
    if not is_loopback and validated_ips:
        parsed_lit = _parse_ip_with_optional_scope(host_norm)
        if parsed_lit is not None and _is_strictly_loopback_ip(parsed_lit[0]):
            is_loopback = True
    pinned_ips = {host_norm: validated_ips[0]} if (host_norm and validated_ips) else {}
    req = urllib.request.Request(
        safe_url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    timeout_s = max(0.1, min(180.0, float(timeout_seconds)))

    try:
        if mocked_urlopen and not mocked_opener:
            # Respect tests that monkeypatch urllib.request.urlopen directly
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
                raw = _read_bounded_response(resp)
        else:
            opener = _build_llm_opener(
                is_loopback=is_loopback,
                pinned_ips=pinned_ips,
                allow_private_lan=bool(allow_private_lan_cidrs),
                allow_insecure_lan_http=bool(allow_insecure_lan_http),
                disable_env_proxy=bool(disable_env_proxy),
            )
            with opener.open(req, timeout=timeout_s) as resp:
                raw = _read_bounded_response(resp)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return None, 200, "invalid_json", f"Unexpected non-object JSON response from {provider}"
        return data, 200, "", ""
    except LlmRouterError as exc:
        return None, None, exc.code, _redact_http_error_text(str(exc))
    except urllib.error.HTTPError as exc:
        status_code = getattr(exc, "code", None)
        return None, status_code, f"http_{status_code or 'error'}", _extract_http_error_detail(exc)
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        safe_err = _redact_http_error_text(str(exc))
        return None, None, "transport_error", f"Could not reach {provider or 'provider'} ({safe_err})"


# ---------------------------------------------------------------------------
# Primary Repo Resolution, 0o600 Storage & Non-Nested Locking
# ---------------------------------------------------------------------------


def _resolve_primary_repo_root(repo_root: Path | str) -> Path:
    raw = Path(repo_root).expanduser()
    if raw.is_symlink():
        raise LlmRouterConfigError(f"Refusing symlinked repo_root: {raw}", code="symlink_refused")
    resolved = raw.resolve()
    try:
        import cns_board

        return cns_board.resolve_primary_repo_root(resolved)
    except Exception:
        return resolved


def _global_settings_path() -> Path:
    override = (
        os.environ.get("CNS_GLOBAL_SETTINGS_PATH", "").strip()
        or os.environ.get("EOS_GLOBAL_SETTINGS_PATH", "").strip()
    )
    if override:
        return Path(override).expanduser().resolve()
    env_home = (
        os.environ.get("CNS_GLOBAL_HOME", "").strip()
        or os.environ.get("EOS_GLOBAL_HOME", "").strip()
    )
    if env_home:
        return (Path(env_home).expanduser().resolve() / "settings.json").resolve()
    raw_new = Path.home() / ".cns" / "settings.json"
    try:
        cand_new = raw_new.resolve()
    except PermissionError:
        return raw_new
    try:
        if cand_new.exists():
            return cand_new
    except PermissionError:
        return cand_new
    try:
        cand_old = (Path.home() / ".eos" / "settings.json").resolve()
        if cand_old.exists():
            return cand_old
    except PermissionError:
        return cand_new
    return cand_new


def _repo_local_dir(repo_root: Path | str) -> Path:
    root = _resolve_primary_repo_root(repo_root)
    try:
        import cns_config as _mg_cfg  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_config as _mg_cfg  # type: ignore[no-redef]
    return _mg_cfg.resolve_repo_state_dir(root, ".cns-local", ".eos-local")


def models_config_path(repo_root: Path | str) -> Path:
    """Return the primary repo's gitignored ``.cns-local/models.json`` (or ``.eos-local/models.json``) path."""
    return _repo_local_dir(repo_root) / "models.json"


def model_catalog_cache_path(repo_root: Path | str) -> Path:
    """Return the primary repo's gitignored ``.cns-local/model_catalog.json`` dynamic discovery cache path."""
    return _repo_local_dir(repo_root) / "model_catalog.json"


def normalize_effort(
    raw_effort: Any,
    *,
    allow_empty: bool = True,
    default_fallback: str | None = None,
) -> str:
    """Normalize a declarative reasoning ``effort`` level (``low|medium|high|max``)."""
    if raw_effort is None or (isinstance(raw_effort, str) and not raw_effort.strip()):
        if default_fallback is not None:
            fb = str(default_fallback).strip().lower()
            if fb in EFFORT_LEVELS:
                _LOGGER.warning(
                    "Model effort unconfigured; using DEFAULT_EFFORT_FALLBACK=%r",
                    fb,
                )
                return fb
        if allow_empty:
            return ""
        _LOGGER.warning(
            "Model effort unconfigured; using DEFAULT_EFFORT_FALLBACK=%r",
            DEFAULT_EFFORT_FALLBACK,
        )
        return DEFAULT_EFFORT_FALLBACK
    if not isinstance(raw_effort, str):
        raise LlmRouterConfigError(
            f"Invalid effort value {raw_effort!r}; expected one of {', '.join(EFFORT_LEVELS)}",
            code="invalid_effort",
        )
    clean = raw_effort.strip().lower()
    if clean not in EFFORT_LEVELS:
        raise LlmRouterConfigError(
            f"Unknown effort level {raw_effort!r}; expected one of {', '.join(EFFORT_LEVELS)}",
            code="invalid_effort",
        )
    return clean


def _normalize_capability_traits(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize declarative model capability traits (zero secrets)."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    for bk in (
        "supports_effort",
        "supports_thinking_budget",
        "supports_thinking_level",
        "supports_temperature",
        "supports_json_mode",
        "omit_max_tokens_by_default",
    ):
        if bk in raw and raw[bk] is not None:
            out[bk] = bool(raw[bk])
    if raw.get("effort_wire_format") is not None and str(raw.get("effort_wire_format")).strip():
        wf = str(raw["effort_wire_format"]).strip().lower()
        if wf not in VALID_EFFORT_WIRE_FORMATS:
            raise LlmRouterConfigError(
                f"Invalid effort_wire_format {wf!r}; expected one of {', '.join(VALID_EFFORT_WIRE_FORMATS)}",
                code="invalid_capability",
            )
        out["effort_wire_format"] = wf
    if raw.get("max_tokens_param") is not None and str(raw.get("max_tokens_param")).strip():
        mtp = str(raw["max_tokens_param"]).strip()
        if mtp not in VALID_MAX_TOKENS_PARAMS:
            raise LlmRouterConfigError(
                f"Invalid max_tokens_param {mtp!r}; expected one of {', '.join(VALID_MAX_TOKENS_PARAMS)}",
                code="invalid_capability",
            )
        out["max_tokens_param"] = mtp
    if raw.get("default_ceremony_hint") is not None and str(raw.get("default_ceremony_hint")).strip():
        ch = str(raw["default_ceremony_hint"]).strip().upper()
        if ch not in VALID_CEREMONY_HINTS:
            raise LlmRouterConfigError(
                f"Invalid default_ceremony_hint {ch!r}; expected one of {', '.join(VALID_CEREMONY_HINTS)}",
                code="invalid_capability",
            )
        out["default_ceremony_hint"] = ch
    if raw.get("context_limit") not in (None, "") and not isinstance(raw.get("context_limit"), bool):
        try:
            ctx_lim = int(raw["context_limit"])
            if ctx_lim >= 0:
                out["context_limit"] = ctx_lim
        except (TypeError, ValueError):
            pass
    for int_key in ("max_output_tokens", "min_response_tokens"):
        if raw.get(int_key) not in (None, "") and not isinstance(raw.get(int_key), bool):
            try:
                iv = int(raw[int_key])
                if iv > 0:
                    out[int_key] = iv
            except (TypeError, ValueError):
                pass
    if raw.get("thinking_budget") not in (None, "") and not isinstance(raw.get("thinking_budget"), bool):
        try:
            tb = int(raw["thinking_budget"])
            if tb > 0:
                out["thinking_budget"] = tb
        except (TypeError, ValueError):
            pass
    if isinstance(raw.get("effort_levels"), (list, tuple)):
        levels = tuple(
            dict.fromkeys(
                str(x).strip().lower()
                for x in raw["effort_levels"]
                if str(x).strip().lower() in EFFORT_LEVELS
            )
        )
        out["effort_levels"] = levels
    if isinstance(raw.get("effort_map"), Mapping):
        emap: dict[str, str] = {}
        for k, v in raw["effort_map"].items():
            ck = str(k or "").strip().lower()
            cv = str(v or "").strip()
            if ck in EFFORT_LEVELS and cv:
                emap[ck] = cv
        if emap:
            out["effort_map"] = emap
    if isinstance(raw.get("thinking_budget_ratios"), Mapping):
        rmap: dict[str, float] = {}
        for k, v in raw["thinking_budget_ratios"].items():
            ck = str(k or "").strip().lower()
            if ck in EFFORT_LEVELS and not isinstance(v, bool):
                try:
                    fv = float(v)
                    if math.isfinite(fv) and 0.0 < fv < 1.0:
                        rmap[ck] = round(fv, 4)
                except (TypeError, ValueError):
                    pass
        if rmap:
            out["thinking_budget_ratios"] = rmap
    return out


def _load_catalog_cache_safe(repo_root: Path | str | None) -> dict[str, Any]:
    """Read dynamic model catalog cache from ``.cns-local/model_catalog.json`` (empty dict if absent)."""
    if not repo_root:
        return {}
    try:
        path = model_catalog_cache_path(repo_root)
        if not path.exists() or path.is_symlink() or not path.is_file():
            return {}
        data = _read_json_mapping_safe(path)
        models = data.get("models")
        return dict(models) if isinstance(models, Mapping) else {}
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("Failed to read dynamic model catalog cache: %s", exc)
        return {}


def _extract_discovered_model_traits(provider: str, entry: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Parse one provider ``/models`` entry into canonical ``(model_id, traits)``."""
    prov = str(provider or "").strip().lower()
    raw_id = str(entry.get("id") or entry.get("name") or "").strip()
    if not raw_id:
        return None
    if prov == "gemini" and raw_id.startswith("models/"):
        raw_id = raw_id[len("models/") :]
    traits: dict[str, Any] = {}
    ctx = entry.get("context_length") or entry.get("context_window") or entry.get("inputTokenLimit")
    if isinstance(ctx, int) and not isinstance(ctx, bool) and ctx > 0:
        traits["context_limit"] = ctx
    top_prov = entry.get("top_provider") if isinstance(entry.get("top_provider"), Mapping) else {}
    max_out = (
        entry.get("outputTokenLimit")
        or entry.get("max_output_tokens")
        or entry.get("max_completion_tokens")
        or top_prov.get("max_completion_tokens")
    )
    if isinstance(max_out, int) and not isinstance(max_out, bool) and max_out > 0:
        traits["max_output_tokens"] = max_out
    # OpenRouter / OpenAI-compat supported_parameters discovery
    sup_params = entry.get("supported_parameters")
    if isinstance(sup_params, (list, tuple)):
        pset = {str(p).strip().lower() for p in sup_params if str(p).strip()}
        if "reasoning" in pset or "include_reasoning" in pset or "reasoning_effort" in pset:
            traits["supports_effort"] = True
        if "temperature" in pset:
            traits["supports_temperature"] = True
        elif pset:
            traits["supports_temperature"] = False
        if "response_format" in pset:
            traits["supports_json_mode"] = True
    # Gemini API thinking flag discovery
    if prov == "gemini":
        if "thinking" in entry:
            traits["supports_thinking_budget"] = bool(entry.get("thinking"))
            traits["supports_effort"] = bool(entry.get("thinking"))
        traits["max_tokens_param"] = "maxOutputTokens"
        traits["effort_wire_format"] = "gemini_thinking"
    # Anthropic / OpenAI / OpenRouter explicit capability hints if returned by gateway
    if isinstance(entry.get("capabilities"), Mapping):
        for k, v in _normalize_capability_traits(entry["capabilities"]).items():
            traits[k] = v
    elif isinstance(entry.get("supports_effort"), bool):
        traits["supports_effort"] = entry["supports_effort"]
    if entry.get("effort_levels") and isinstance(entry.get("effort_levels"), (list, tuple)):
        norm_lvls = _normalize_capability_traits({"effort_levels": entry["effort_levels"]})
        if "effort_levels" in norm_lvls:
            traits["effort_levels"] = norm_lvls["effort_levels"]
    if not traits:
        return None
    return raw_id, traits


def discover_model_capabilities(
    repo_root: Path | str,
    *,
    provider: str = "openrouter",
    base_url: str = "",
    api_key_env: str = "",
    timeout_seconds: int = 15,
    resolve_dns: bool = True,
    persist: bool = True,
) -> dict[str, Any]:
    """Fetch and cache dynamic model capabilities from a provider ``/models`` endpoint.

    Uses the existing SSRF guard, redirect blocker, and bounded response reader.
    Logs a ``WARNING`` and returns ``source='offline_fallback'`` when offline or unreachable.
    """
    prov = str(provider or "").strip().lower()
    spec = PROVIDER_MAP.get(prov)
    if spec is None or prov == "local":
        _LOGGER.warning(
            "Dynamic model capability discovery unavailable for provider %r; using PROVIDER_CAPABILITIES_FALLBACK",
            prov,
        )
        return {"ok": False, "source": "offline_fallback", "provider": prov, "models": {}, "error": "provider_not_discoverable"}
    eff_base = str(base_url or spec.get("default_base_url") or "").rstrip("/")
    if not eff_base:
        _LOGGER.warning(
            "No base_url for capability discovery on provider %r; using PROVIDER_CAPABILITIES_FALLBACK",
            prov,
        )
        return {"ok": False, "source": "offline_fallback", "provider": prov, "models": {}, "error": "missing_base_url"}

    try:
        safe_base, validated_ips = resolve_and_validate_outbound_llm_url(
            eff_base,
            provider=prov,
            allow_loopback_http=False,
            resolve_dns=resolve_dns,
        )
    except LlmRouterError as exc:
        _LOGGER.warning(
            "Capability discovery URL rejected for %s (%s); using PROVIDER_CAPABILITIES_FALLBACK",
            prov,
            _redact_http_error_text(str(exc)),
        )
        return {"ok": False, "source": "offline_fallback", "provider": prov, "models": {}, "error": _redact_http_error_text(str(exc))}

    url = f"{safe_base}/models"
    env_var = str(api_key_env or spec.get("default_api_key_env") or "").strip()
    api_key = os.environ.get(env_var, "").strip() if env_var else ""
    headers: dict[str, str] = {"Accept": "application/json", "User-Agent": f"CNS/{CNS_VERSION}"}
    if prov == "anthropic":
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    elif prov == "gemini":
        if api_key:
            headers["x-goog-api-key"] = api_key
    elif api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    disc_host = (urllib.parse.urlsplit(url).hostname or "").strip().lower().rstrip(".")
    is_loopback = disc_host in LOOPBACK_HOSTS
    pinned_ips = {disc_host: validated_ips[0]} if (disc_host and validated_ips) else {}
    req = urllib.request.Request(url, headers=headers, method="GET")
    opener = _build_llm_opener(is_loopback=is_loopback, pinned_ips=pinned_ips, disable_env_proxy=True)
    eff_timeout = max(2, min(60, int(timeout_seconds or 15)))
    try:
        with opener.open(req, timeout=eff_timeout) as resp:
            raw_bytes = _read_bounded_response(resp)
        payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning(
            "Dynamic model catalog discovery offline/failed for %s (%s); falling back to PROVIDER_CAPABILITIES_FALLBACK",
            prov,
            exc,
        )
        return {"ok": False, "source": "offline_fallback", "provider": prov, "models": {}, "error": str(exc)}

    raw_items: list[Any] = []
    if isinstance(payload, Mapping):
        if isinstance(payload.get("data"), list):
            raw_items = payload["data"]
        elif isinstance(payload.get("models"), list):
            raw_items = payload["models"]
    discovered: dict[str, dict[str, Any]] = {}
    for item in raw_items:
        if not isinstance(item, Mapping):
            continue
        parsed = _extract_discovered_model_traits(prov, item)
        if parsed is None:
            continue
        model_id, traits = parsed
        discovered[f"{prov}/{model_id}"] = traits
        discovered[model_id] = traits

    if persist and discovered:
        primary_root = _resolve_primary_repo_root(repo_root)
        cache_path = model_catalog_cache_path(primary_root)
        with models_lock(primary_root):
            existing_doc = _read_json_mapping_safe(cache_path) if cache_path.exists() else {}
            merged_models = dict(existing_doc.get("models") or {}) if isinstance(existing_doc.get("models"), Mapping) else {}
            merged_models.update(discovered)
            _write_json_0600(
                cache_path,
                {
                    "version": 1,
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "provider": prov,
                    "models": merged_models,
                },
            )

    return {
        "ok": True,
        "source": "catalog",
        "provider": prov,
        "count": len(discovered),
        "models": discovered,
    }


def resolve_model_capabilities(
    model: str,
    *,
    provider: str = "",
    profile: Mapping[str, Any] | None = None,
    capabilities_config: Mapping[str, Any] | None = None,
    catalog_cache: Mapping[str, Any] | None = None,
    repo_root: Path | str | None = None,
    warn_on_fallback: bool = True,
) -> dict[str, Any]:
    """Resolve declarative model capability traits with ZERO model-version regexes.

    Resolution order:
    1. Dynamic catalog cache (``catalog_cache`` or ``.cns-local/model_catalog.json``)
    2. Central config / Settings ``capabilities`` mapping (``provider/model``, ``model``, ``provider``)
    3. Named ``PROVIDER_CAPABILITIES_FALLBACK`` (logs ``WARNING`` when neither catalog nor config matches)
    4. Explicit per-profile trait overrides (highest priority)
    """
    prov = str(provider or (profile or {}).get("provider") or "openai_compat").strip().lower()
    raw_model = str(model or (profile or {}).get("model") or "").strip()
    bare_model = raw_model.rsplit("/", 1)[-1].strip() if "/" in raw_model else raw_model
    lookup_keys = [k for k in dict.fromkeys((f"{prov}/{raw_model}" if raw_model else "", raw_model, bare_model)) if k]

    # 1. Dynamic catalog cache + runtime wire-probe cache
    eff_catalog = catalog_cache if catalog_cache is not None else (_load_catalog_cache_safe(repo_root) if repo_root else {})
    with _DISCOVERED_WIRE_TRAITS_LOCK:
        probed_traits = next((dict(_DISCOVERED_WIRE_TRAITS[k]) for k in lookup_keys if k in _DISCOVERED_WIRE_TRAITS), None)

    def _declares_openai_reasoning(src_map: Mapping[str, Any] | None) -> bool:
        if not isinstance(src_map, Mapping):
            return False
        return bool(
            str(src_map.get("max_tokens_param") or "").strip() == "max_completion_tokens"
            or str(src_map.get("effort_wire_format") or "").strip().lower() == "openai_reasoning_effort"
            or src_map.get("supports_effort") is True
            or str(src_map.get("effort") or "").strip()
        )

    cat_match = next(
        (eff_catalog[k] for k in lookup_keys if isinstance(eff_catalog, Mapping) and isinstance(eff_catalog.get(k), Mapping)),
        None,
    )
    cfg_prov_match = capabilities_config.get(prov) if isinstance(capabilities_config, Mapping) and isinstance(capabilities_config.get(prov), Mapping) else None
    cfg_model_match = next(
        (capabilities_config[k] for k in lookup_keys if isinstance(capabilities_config, Mapping) and isinstance(capabilities_config.get(k), Mapping)),
        None,
    )

    # Separate OpenAI reasoning vs. non-reasoning structural defaults without version regexes.
    if prov == "openai" and any(
        _declares_openai_reasoning(m) for m in (probed_traits, cat_match, cfg_prov_match, cfg_model_match, profile)
    ):
        fb_base = copy.deepcopy(OPENAI_REASONING_CAPABILITIES_FALLBACK)
    else:
        fb_base = copy.deepcopy(PROVIDER_CAPABILITIES_FALLBACK.get(prov, PROVIDER_CAPABILITIES_FALLBACK["openai_compat"]))
    merged: dict[str, Any] = dict(fb_base)
    sources: list[str] = []
    matched_model_entry = False

    if probed_traits:
        merged.update(_normalize_capability_traits(probed_traits))
        sources.append("wire_probe")
        matched_model_entry = True

    if isinstance(eff_catalog, Mapping):
        for key in lookup_keys:
            if isinstance(eff_catalog.get(key), Mapping):
                merged.update(_normalize_capability_traits(eff_catalog[key]))
                sources.append("catalog")
                matched_model_entry = True
                break

    # 2. Central declarative capabilities config (cns_repo_config.yaml / models.json)
    if isinstance(capabilities_config, Mapping):
        # Provider-level default first, then exact model override
        prov_cfg = capabilities_config.get(prov)
        if isinstance(prov_cfg, Mapping):
            merged.update(_normalize_capability_traits(prov_cfg))
            sources.append("config_provider")
            matched_model_entry = True
        for key in reversed(lookup_keys):
            if isinstance(capabilities_config.get(key), Mapping):
                merged.update(_normalize_capability_traits(capabilities_config[key]))
                sources.append("config")
                matched_model_entry = True

    # 3. Profile-level explicit capability traits (highest priority)
    prof_traits = _normalize_capability_traits(profile)
    if prof_traits:
        merged.update(prof_traits)
        sources.append("profile")
        if any(k in prof_traits for k in ("supports_effort", "supports_thinking_budget", "effort_wire_format", "max_tokens_param")):
            matched_model_entry = True

    fallback_used = not matched_model_entry
    if fallback_used and warn_on_fallback and prov != "local":
        _LOGGER.warning(
            "Using PROVIDER_CAPABILITIES_FALLBACK for %s/%s (no catalog or central config capability entry)",
            prov,
            raw_model or "<default>",
        )
    if fallback_used:
        sources.append("fallback")

    merged["provider"] = prov
    merged["model"] = raw_model
    merged["source"] = "+".join(dict.fromkeys(sources)) if sources else "fallback"
    merged["fallback_used"] = fallback_used
    return merged


def _resolve_min_response_tokens(eff_max_tok: int, min_response_tokens: int | None = None) -> int:
    """Return guaranteed visible-response token headroom so thinking never starves output."""
    if eff_max_tok <= 0:
        return 0
    if min_response_tokens is not None and min_response_tokens > 0:
        return min(int(min_response_tokens), max(64, eff_max_tok // 2))
    return min(DEFAULT_MIN_RESPONSE_TOKENS, max(256, int(round(eff_max_tok * 0.25))))


def _compute_thinking_budget(
    eff_max_tok: int,
    effort: str,
    *,
    explicit_budget: int | None = None,
    ratios: Mapping[str, float] | None = None,
    min_budget: int = 128,
    min_response_tokens: int | None = None,
) -> int | None:
    """Compute a dynamic thinking budget proportional to ``eff_max_tok`` and ``effort``.

    Never applies a hardcoded ``2048`` cap and always reserves at least
    ``_resolve_min_response_tokens(eff_max_tok, min_response_tokens)`` visible output tokens
    so thinking budgets can never starve the final response.
    """
    resp_floor = _resolve_min_response_tokens(eff_max_tok, min_response_tokens)
    max_allowed_thinking = eff_max_tok - resp_floor
    if max_allowed_thinking < min_budget:
        return None
    if explicit_budget is not None and explicit_budget > 0:
        return max(min_budget, min(int(explicit_budget), max_allowed_thinking))
    norm_eff = normalize_effort(effort, allow_empty=True)
    if not norm_eff:
        return None
    ratio_src = ratios if isinstance(ratios, Mapping) and ratios else EFFORT_THINKING_BUDGET_RATIO_FALLBACK
    ratio = float(ratio_src.get(norm_eff, EFFORT_THINKING_BUDGET_RATIO_FALLBACK[norm_eff]))
    computed = int(round(eff_max_tok * ratio))
    return max(min_budget, min(computed, max_allowed_thinking))


def apply_effort_to_payload(
    payload: dict[str, Any],
    *,
    provider: str,
    kind: str,
    capabilities: Mapping[str, Any],
    eff_max_tok: int,
    effort: str = "",
    temperature: float | None = 0.2,
    response_format_json: bool = False,
    explicit_max_tokens: bool = False,
    json_schema: Mapping[str, Any] | None = None,
    structured_outputs: Mapping[str, Any] | None = None,
    guided_regex: str | None = None,
    grammar: str | None = None,
    enable_thinking: bool | None = None,
) -> dict[str, Any]:
    """Apply declarative capability traits and ``effort`` level to a provider wire payload."""
    prov = str(provider or "").strip().lower()
    norm_effort = normalize_effort(effort, allow_empty=True)
    allowed_levels = capabilities.get("effort_levels")
    if norm_effort and isinstance(allowed_levels, (list, tuple)) and allowed_levels and norm_effort not in allowed_levels:
        norm_effort = str(allowed_levels[-1])
    effort_map = capabilities.get("effort_map") if isinstance(capabilities.get("effort_map"), Mapping) else {}
    mapped_effort = str(effort_map.get(norm_effort) or norm_effort) if norm_effort else ""
    wire_fmt = str(capabilities.get("effort_wire_format") or "none").strip().lower()
    explicit_budget = capabilities.get("thinking_budget")
    ratios = capabilities.get("thinking_budget_ratios") if isinstance(capabilities.get("thinking_budget_ratios"), Mapping) else None
    supports_temp = bool(capabilities.get("supports_temperature", True))
    supports_json = bool(capabilities.get("supports_json_mode", False))
    min_resp_cfg = capabilities.get("min_response_tokens")
    min_resp_arg = int(min_resp_cfg) if isinstance(min_resp_cfg, int) and not isinstance(min_resp_cfg, bool) and min_resp_cfg > 0 else None
    model_max_out = int(capabilities.get("max_output_tokens") or 0)
    omit_max_tok = bool(capabilities.get("omit_max_tokens_by_default", False)) and not explicit_max_tokens

    # If an explicit thinking_budget would crowd out visible response headroom and the caller
    # did not force a tighter hard max_tokens cap or disable thinking, expand eff_max_tok up to model_max_out.
    if (
        not explicit_max_tokens
        and enable_thinking is not False
        and explicit_budget is not None
        and isinstance(explicit_budget, int)
        and not isinstance(explicit_budget, bool)
        and explicit_budget > 0
    ):
        desired_floor = min_resp_arg if min_resp_arg is not None else DEFAULT_MIN_RESPONSE_TOKENS
        needed = explicit_budget + desired_floor
        if eff_max_tok < needed:
            ceiling = model_max_out if model_max_out > 0 else max(DEFAULT_MAX_OUTPUT_TOKENS_FALLBACK, needed)
            eff_max_tok = min(ceiling, needed)

    if kind == "gemini":
        gen_cfg = payload
        if not omit_max_tok:
            gen_cfg["maxOutputTokens"] = eff_max_tok
        if supports_temp and temperature is not None:
            gen_cfg["temperature"] = temperature
        if response_format_json:
            gen_cfg["responseMimeType"] = "application/json"
        if enable_thinking is False:
            if (
                bool(capabilities.get("supports_thinking_budget"))
                and wire_fmt != "gemini_thinking_level"
                and not bool(capabilities.get("supports_thinking_level"))
            ):
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        elif wire_fmt == "gemini_thinking_level" or bool(capabilities.get("supports_thinking_level")):
            if mapped_effort:
                gen_cfg["thinkingConfig"] = {"thinkingLevel": mapped_effort.upper()}
        elif bool(capabilities.get("supports_thinking_budget")) and (norm_effort or explicit_budget is not None):
            budget = _compute_thinking_budget(
                eff_max_tok,
                norm_effort or DEFAULT_EFFORT_FALLBACK,
                explicit_budget=explicit_budget,
                ratios=ratios,
                min_budget=128,
                min_response_tokens=min_resp_arg,
            )
            if budget is not None:
                gen_cfg["thinkingConfig"] = {"thinkingBudget": budget}
        return gen_cfg

    if kind == "anthropic":
        # Anthropic Messages API always requires max_tokens on the wire.
        payload["max_tokens"] = eff_max_tok
        if supports_temp and temperature is not None:
            payload["temperature"] = temperature
        if enable_thinking is not False:
            if wire_fmt == "anthropic_adaptive" and mapped_effort:
                payload["thinking"] = {"type": "adaptive"}
                payload["output_config"] = {"effort": mapped_effort}
                payload.pop("temperature", None)
            elif (bool(capabilities.get("supports_thinking_budget")) or bool(capabilities.get("supports_effort"))) and (
                norm_effort or explicit_budget is not None
            ):
                budget = _compute_thinking_budget(
                    eff_max_tok,
                    norm_effort or DEFAULT_EFFORT_FALLBACK,
                    explicit_budget=explicit_budget,
                    ratios=ratios,
                    min_budget=1024,
                    min_response_tokens=min_resp_arg,
                )
                if budget is not None and budget < eff_max_tok:
                    payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
                    # Anthropic Messages API rejects non-default temperature when thinking is enabled.
                    payload.pop("temperature", None)
        return payload

    # OpenAI-compatible (OpenAI, OpenRouter, Ollama, LM Studio, vLLM, SGLang, llama.cpp, DeepSeek, xAI, Groq, Mistral, custom)
    max_tok_param = str(capabilities.get("max_tokens_param") or "max_tokens").strip()
    if not omit_max_tok:
        if max_tok_param == "max_completion_tokens":
            payload["max_completion_tokens"] = eff_max_tok
        else:
            payload["max_tokens"] = eff_max_tok
    if supports_temp and temperature is not None and max_tok_param != "max_completion_tokens":
        payload["temperature"] = temperature
    if json_schema is not None:
        if not isinstance(json_schema, Mapping):
            raise LlmRouterConfigError("json_schema must be a mapping", code="invalid_json_schema")
        if "schema" in json_schema and isinstance(json_schema.get("schema"), Mapping):
            js_obj = {
                "name": str(json_schema.get("name") or "cns_structured_output"),
                "strict": bool(json_schema.get("strict", True)),
                "schema": dict(json_schema["schema"]),
            }
        else:
            js_obj = {
                "name": "cns_structured_output",
                "strict": True,
                "schema": dict(json_schema),
            }
        payload["response_format"] = {"type": "json_schema", "json_schema": js_obj}
    elif (
        response_format_json
        and supports_json
        and prov in ("openrouter", "openai", "vllm", "sglang", "llamacpp", "ollama", "openai_compat")
        and max_tok_param != "max_completion_tokens"
    ):
        payload["response_format"] = {"type": "json_object"}
    if structured_outputs is not None and prov in ("vllm", "sglang", "openai_compat"):
        if not isinstance(structured_outputs, Mapping):
            raise LlmRouterConfigError("structured_outputs must be a mapping", code="invalid_structured_outputs")
        payload["structured_outputs"] = dict(structured_outputs)
    if guided_regex is not None and str(guided_regex).strip():
        clean_rx = str(guided_regex)
        if len(clean_rx) > 2048:
            raise LlmRouterConfigError("guided_regex exceeds 2048 char limit", code="invalid_guided_regex")
        if prov in ("vllm", "sglang"):
            payload["guided_regex"] = clean_rx
            so_obj = dict(payload.get("structured_outputs") or {}) if isinstance(payload.get("structured_outputs"), Mapping) else {}
            so_obj.setdefault("regex", clean_rx)
            payload["structured_outputs"] = so_obj
    if grammar is not None and str(grammar).strip():
        clean_gram = str(grammar)
        if len(clean_gram) > 16384:
            raise LlmRouterConfigError("grammar exceeds 16384 char limit", code="invalid_grammar")
        if prov in ("llamacpp", "openai_compat"):
            payload["grammar"] = clean_gram
    if enable_thinking is not None:
        if prov in ("vllm", "sglang"):
            ctk = dict(payload.get("chat_template_kwargs") or {}) if isinstance(payload.get("chat_template_kwargs"), Mapping) else {}
            ctk["enable_thinking"] = bool(enable_thinking)
            payload["chat_template_kwargs"] = ctk
        elif prov == "ollama":
            payload["think"] = bool(enable_thinking)
    if mapped_effort and bool(capabilities.get("supports_effort")) and enable_thinking is not False:
        if wire_fmt == "openrouter_reasoning" or (prov == "openrouter" and wire_fmt != "none"):
            payload["reasoning"] = {"effort": mapped_effort}
        elif wire_fmt == "openai_reasoning_effort":
            oai_eff = "high" if (mapped_effort == "max" and "max" not in effort_map) else mapped_effort
            payload["reasoning_effort"] = oai_eff
    return payload


def _models_lock_path(repo_root: Path | str) -> Path:
    return _repo_local_dir(repo_root) / "models.lock"


def _legacy_repo_chat_settings_path(repo_root: Path | str) -> Path:
    root = _resolve_primary_repo_root(repo_root)
    cand_new = root / ".cns-chat" / "settings.json"
    if cand_new.exists():
        return cand_new
    return root / ".eos-chat" / "settings.json"


_MODELS_LOCK_GUARD = threading.Lock()
_MODELS_THREAD_LOCKS: dict[Path, threading.RLock] = {}
_MODELS_THREAD_STATE = threading.local()


@contextlib.contextmanager
def models_lock(repo_root: Path | str) -> Iterator[Path]:
    """Acquire strictly non-nested POSIX ``flock`` on ``.eos-local/models.lock``."""
    lock_file = _models_lock_path(repo_root).resolve()
    local_dir = lock_file.parent
    if local_dir.is_symlink() or lock_file.is_symlink():
        raise LlmRouterConfigError(f"Refusing symlinked .eos-local lock path: {lock_file}", code="symlink_refused")
    local_dir.mkdir(parents=True, exist_ok=True)
    held: set[Path] | None = getattr(_MODELS_THREAD_STATE, "held_locks", None)
    if held is None:
        held = set()
        _MODELS_THREAD_STATE.held_locks = held
    if lock_file in held:
        yield lock_file
        return
    with _MODELS_LOCK_GUARD:
        rlock = _MODELS_THREAD_LOCKS.get(lock_file)
        if rlock is None:
            rlock = threading.RLock()
            _MODELS_THREAD_LOCKS[lock_file] = rlock
    with rlock:
        with lock_file.open("a+", encoding="utf-8") as fh:
            if _fcntl is not None:
                _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX)
            held.add(lock_file)
            try:
                yield lock_file
            finally:
                held.discard(lock_file)
                if _fcntl is not None:
                    _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)


def _read_json_mapping_safe(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    if path.is_symlink() or not path.is_file():
        raise LlmRouterConfigError(f"Refusing symlinked or non-file config: {path}", code="symlink_refused")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LlmRouterConfigError(f"Invalid JSON in {path}: {exc}", code="invalid_json") from exc
    if not isinstance(data, dict):
        raise LlmRouterConfigError(f"Config {path} must be a JSON object", code="invalid_json")
    return data


def _write_json_0600(path: Path, payload: dict[str, Any]) -> None:
    if path.is_symlink() or (path.parent.exists() and path.parent.is_symlink()):
        raise LlmRouterConfigError(f"Refusing symlinked config path: {path}", code="symlink_refused")
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if "mode" in inspect.signature(atomic_write_text).parameters:
        atomic_write_text(path, text, encoding="utf-8", mode=0o600)
    else:
        atomic_write_text(path, text, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Profile & Config Sanitization, Presets & Layering
# ---------------------------------------------------------------------------


def _validate_api_key_env(raw_val: Any) -> str:
    env_name = str(raw_val or "").strip()
    if not env_name:
        return ""
    if cns_secret_patterns.has_raw_credential(env_name) or not SAFE_ENV_VAR_RE.fullmatch(env_name):
        raise LlmRouterConfigError(
            "api_key_env must be an environment variable name (e.g. OPENROUTER_API_KEY), never a raw secret.",
            code="invalid_api_key_env",
        )
    return env_name


def _load_local_lan_pin_for_repo(primary_root: Path) -> Any:
    """Load operator-pinned private-LAN config strictly from repo-local ``0o600`` ``.cns-local/models.json``."""
    if __package__:
        from . import cns_replica_router as _cns_replica_router
    else:  # pragma: no cover - direct framework/ import path
        import cns_replica_router as _cns_replica_router  # type: ignore[no-redef]
    return _cns_replica_router.load_local_lan_pin_config(primary_root)


def _validate_local_lan_pin_fields(doc: Mapping[str, Any]) -> tuple[bool, tuple[str, ...], tuple[str, ...]]:
    """Validate optional private-LAN opt-in keys for repo-local ``0o600`` ``.cns-local/models.json``."""
    if __package__:
        from . import cns_replica_router as _cns_replica_router
    else:  # pragma: no cover - direct framework/ import path
        import cns_replica_router as _cns_replica_router  # type: ignore[no-redef]

    pool_sec = doc.get("replica_pool") if isinstance(doc.get("replica_pool"), Mapping) else {}
    allow_lan = bool(doc.get("allow_private_lan_replicas", pool_sec.get("allow_private_lan_replicas", False)))
    raw_cidrs = doc.get("allowed_lan_cidrs") if "allowed_lan_cidrs" in doc else pool_sec.get("allowed_lan_cidrs")
    raw_hosts = doc.get("allowed_lan_hosts") if "allowed_lan_hosts" in doc else pool_sec.get("allowed_lan_hosts")

    safe_cidrs: list[str] = []
    if isinstance(raw_cidrs, (list, tuple)):
        for item in raw_cidrs:
            text = str(item or "").strip()
            if not text:
                continue
            try:
                net = ipaddress.ip_network(text, strict=False)
            except ValueError as exc:
                raise LlmRouterConfigError(f"Invalid allowed_lan_cidrs entry {text!r}", code="invalid_lan_cidr") from exc
            if _cns_replica_router._network_overlaps_metadata(net):
                raise LlmRouterSSRFError(
                    f"allowed_lan_cidrs entry {text!r} overlaps blocked cloud metadata/link-local space",
                    code="metadata_cidr_blocked",
                )
            safe_cidrs.append(str(net))

    safe_hosts: list[str] = []
    if isinstance(raw_hosts, (list, tuple)):
        for item in raw_hosts:
            host = str(item or "").strip().lower().rstrip(".")
            if not host:
                continue
            if host in _cns_replica_router.CLOUD_METADATA_HOSTNAMES or host.endswith(".internal"):
                raise LlmRouterSSRFError(
                    f"allowed_lan_hosts entry {host!r} is a blocked metadata/internal hostname",
                    code="metadata_host_blocked",
                )
            parsed_lit = _parse_ip_with_optional_scope(host)
            if parsed_lit is not None and _is_cloud_metadata_ip_hard(parsed_lit[0]):
                raise LlmRouterSSRFError(
                    f"allowed_lan_hosts entry {host!r} is a blocked cloud metadata IP",
                    code="metadata_ip_blocked",
                )
            safe_hosts.append(host)

    return allow_lan, tuple(dict.fromkeys(safe_cidrs)), tuple(dict.fromkeys(safe_hosts))


def sanitize_profile(
    name: str,
    raw: Mapping[str, Any],
    *,
    resolve_dns: bool = False,
    allow_private_lan_cidrs: Sequence[str] = (),
    allow_insecure_lan_http: bool = False,
) -> dict[str, Any]:
    """Validate and normalize one named model profile without ever storing raw API keys."""
    clean_name = str(name or "").strip()
    if not SAFE_PROFILE_NAME_RE.fullmatch(clean_name):
        raise LlmRouterConfigError(f"Invalid model profile name: {clean_name!r}", code="invalid_profile_name")
    if not isinstance(raw, Mapping):
        raise LlmRouterConfigError(f"Profile {clean_name!r} must be an object", code="invalid_profile")

    for forbidden_key in ("api_key", "secret", "token", "password", "raw_key"):
        if forbidden_key in raw and str(raw.get(forbidden_key) or "").strip():
            raise LlmRouterConfigError(
                f"Profile {clean_name!r} must not store raw secret field {forbidden_key!r}; use api_key_env.",
                code="raw_secret_forbidden",
            )

    provider = str(raw.get("provider") or "local").strip().lower()
    if provider not in PROVIDER_MAP:
        raise LlmRouterConfigError(f"Unknown provider {provider!r} on profile {clean_name!r}", code="invalid_provider")
    spec = PROVIDER_MAP[provider]

    model = str(raw.get("model") if raw.get("model") is not None else spec["default_model"]).strip()[:180]
    if not model:
        model = str(spec["default_model"])

    if "base_url" in raw and raw.get("base_url") is not None:
        base_url = str(raw.get("base_url") or "").strip()[:300]
    else:
        base_url = str(spec["default_base_url"])

    eff_lan_cidrs = tuple(allow_private_lan_cidrs or ())
    eff_insecure_lan_http = bool(eff_lan_cidrs) and bool(
        allow_insecure_lan_http or raw.get("allow_insecure_lan_http", False)
    )

    if base_url:
        base_url = validate_outbound_llm_url(
            base_url,
            provider=provider,
            allow_loopback_http=False,
            allow_private_lan_cidrs=eff_lan_cidrs,
            allow_insecure_lan_http=eff_insecure_lan_http,
            resolve_dns=resolve_dns,
        )
    elif provider != "local":
        base_url = str(spec["default_base_url"])

    if "api_key_env" in raw and raw.get("api_key_env") is not None:
        api_key_env = _validate_api_key_env(raw.get("api_key_env"))
    else:
        api_key_env = str(spec["default_api_key_env"])

    raw_tier = raw.get("cost_tier")
    if raw_tier is not None and str(raw_tier).strip():
        tier_clean = str(raw_tier).strip().lower()
        if tier_clean not in COST_TIER_RANK:
            raise LlmRouterConfigError(f"Invalid cost_tier {raw_tier!r} on profile {clean_name!r}", code="invalid_cost_tier")
        cost_tier = tier_clean
    else:
        cost_tier = infer_cost_tier(provider, model, base_url)

    # Frontier profiles default allow_card_override=False unless explicitly set True
    if "allow_card_override" in raw and raw.get("allow_card_override") is not None:
        allow_card_override = bool(raw.get("allow_card_override"))
    else:
        allow_card_override = cost_tier != "frontier"

    data_collection = str(raw.get("data_collection") or "").strip().lower()
    if data_collection not in ("", "deny", "allow"):
        data_collection = ""

    raw_timeout = raw.get("timeout_seconds")
    try:
        timeout_seconds = max(5, min(180, int(raw_timeout))) if raw_timeout not in (None, "") else DEFAULT_TIMEOUT_SECONDS
    except (TypeError, ValueError):
        timeout_seconds = DEFAULT_TIMEOUT_SECONDS

    raw_max_tok = raw.get("max_tokens")
    max_tokens: int | None = None
    if raw_max_tok not in (None, "") and not isinstance(raw_max_tok, bool):
        try:
            max_tokens = max(64, min(131072, int(raw_max_tok)))
        except (TypeError, ValueError):
            max_tokens = None

    enabled = bool(raw.get("enabled", True))
    env_present = bool(os.environ.get(api_key_env, "").strip()) if api_key_env else (not spec["requires_key"])

    out: dict[str, Any] = {
        "name": clean_name,
        "provider": provider,
        "provider_kind": spec["kind"],
        "provider_label": spec["label"],
        "model": model,
        "base_url": base_url,
        "api_key_env": api_key_env,
        "requires_key": bool(spec["requires_key"]),
        "api_key_present": env_present,
        "cost_tier": cost_tier,
        "allow_card_override": allow_card_override,
        "data_collection": data_collection,
        "timeout_seconds": timeout_seconds,
        "enabled": enabled,
        "model_family": resolve_model_family(model, provider=provider),
    }
    if max_tokens is not None:
        out["max_tokens"] = max_tokens
    if "effort" in raw and raw.get("effort") not in (None, ""):
        out["effort"] = normalize_effort(raw.get("effort"))
    if "replica_id" in raw and str(raw.get("replica_id") or "").strip():
        clean_rid = str(raw.get("replica_id") or "").strip()
        if not SAFE_PROFILE_NAME_RE.fullmatch(clean_rid):
            raise LlmRouterConfigError(
                f"Invalid replica_id {clean_rid!r} on profile {clean_name!r}",
                code="invalid_replica_id",
            )
        out["replica_id"] = clean_rid
    if eff_insecure_lan_http:
        out["allow_insecure_lan_http"] = True
    cap_traits = _normalize_capability_traits(raw)
    for ck, cv in cap_traits.items():
        out[ck] = cv
    return out


def _default_local_profile() -> dict[str, Any]:
    return sanitize_profile(
        "local_default",
        {
            "provider": "local",
            "model": "cns-local",
            "base_url": "",
            "api_key_env": "",
            "cost_tier": "zero",
            "allow_card_override": True,
            "enabled": True,
        },
    )


def _normalize_caps(raw_caps: Any) -> dict[str, Any]:
    caps = raw_caps if isinstance(raw_caps, Mapping) else {}

    def _opt_pos_float(val: Any) -> float | None:
        if val is None or isinstance(val, bool) or val == "":
            return None
        try:
            num = float(val)
        except (TypeError, ValueError) as exc:
            raise LlmRouterConfigError(f"Invalid USD cap {val!r}", code="invalid_cap") from exc
        if not math.isfinite(num) or num < 0.0:
            raise LlmRouterConfigError(f"USD cap must be finite non-negative, got {val!r}", code="invalid_cap")
        return round(num, 6)

    def _opt_pos_int(val: Any, default: int | None = None) -> int | None:
        if val is None or isinstance(val, bool) or val == "":
            return default
        try:
            num = int(val)
        except (TypeError, ValueError) as exc:
            raise LlmRouterConfigError(f"Invalid token cap {val!r}", code="invalid_cap") from exc
        if num <= 0:
            raise LlmRouterConfigError(f"Token cap must be positive, got {val!r}", code="invalid_cap")
        return num

    return {
        "max_usd_per_day": _opt_pos_float(caps.get("max_usd_per_day")),
        "max_usd_per_card": _opt_pos_float(caps.get("max_usd_per_card")),
        "max_tokens_per_call": _opt_pos_int(caps.get("max_tokens_per_call"), DEFAULT_MAX_TOKENS_PER_CALL),
    }


def _default_models_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "active_preset": "local_only",
        "allow_fallback_cost_escalation": False,
        "profiles": {
            "local_default": {
                "provider": "local",
                "model": "cns-local",
                "base_url": "",
                "api_key_env": "",
                "cost_tier": "zero",
                "allow_card_override": True,
                "enabled": True,
            }
        },
        "surfaces": {s: {"profile": "local_default", "fallbacks": []} for s in TASK_SURFACES},
        "caps": {
            "max_usd_per_day": None,
            "max_usd_per_card": None,
            "max_tokens_per_call": DEFAULT_MAX_TOKENS_PER_CALL,
        },
    }


def _merge_legacy_flat_settings(raw_flat: Mapping[str, Any]) -> dict[str, Any] | None:
    if not raw_flat:
        return None
    prov = str(raw_flat.get("provider") or "").strip().lower()
    if not prov or prov == "local" or prov not in PROVIDER_MAP:
        return None
    spec = PROVIDER_MAP[prov]
    return {
        "provider": prov,
        "model": str(raw_flat.get("model") or spec["default_model"]).strip(),
        "base_url": str(raw_flat.get("base_url") if "base_url" in raw_flat else spec["default_base_url"]).strip(),
        "api_key_env": str(raw_flat.get("api_key_env") if "api_key_env" in raw_flat else spec["default_api_key_env"]).strip(),
        "allow_card_override": True,
        "enabled": True,
    }


def _card_is_untrusted(card_meta: Mapping[str, Any] | None, *, is_quarantined: bool = False) -> bool:
    if is_quarantined:
        return True
    if not isinstance(card_meta, Mapping):
        return False
    if bool(card_meta.get("quarantine")):
        return True
    stream = str(card_meta.get("stream") or "").strip().lower()
    if stream in ("inbox", "triage_inbox"):
        return True
    trust_tier = str(card_meta.get("trust_tier") or "").strip().lower()
    if trust_tier in ("quarantined", "untrusted", "inbox"):
        return True
    if card_meta.get("source_channel") and not bool(card_meta.get("human_promoted")):
        return True
    return False


def load_effective_models_config(
    repo_root: Path | str,
    *,
    surface: str | None = None,
    card_meta: Mapping[str, Any] | None = None,
    is_quarantined: bool = False,
) -> dict[str, Any]:
    """Load layered model-routing config without ever exposing raw secret values.

    Precedence:
    1. Built-in ``$0`` ``local`` (``local_default``)
    2. Global ``~/.eos/settings.json`` (legacy flat keys + optional ``models`` section)
    3. Legacy repo ``.eos-chat/settings.json`` (flat keys)
    4. Primary-repo-resolved ``0o600`` ``.eos-local/models.json``
    5. Environment overrides (``CNS_ROUTER_PROFILE``, ``CNS_CHAT_PROVIDER`` / ``CNS_CHAT_MODEL`` / ...)
    6. Trust-gated card ``model_profile:`` (blocked on quarantined/inbox cards & ``frontier`` defaults)
    """
    primary_root = _resolve_primary_repo_root(repo_root)
    global_path = _global_settings_path()
    legacy_repo_path = _legacy_repo_chat_settings_path(primary_root)
    models_path = models_config_path(primary_root)

    try:
        global_raw = _read_json_mapping_safe(global_path) if global_path.exists() else {}
    except (PermissionError, LlmRouterConfigError) as exc:
        if isinstance(exc, LlmRouterConfigError) and not isinstance(exc.__cause__, PermissionError):
            raise
        global_raw = {}
    legacy_repo_raw = _read_json_mapping_safe(legacy_repo_path) if legacy_repo_path.exists() else {}
    repo_models_raw = _read_json_mapping_safe(models_path) if models_path.exists() else {}

    profiles: dict[str, dict[str, Any]] = {"local_default": _default_local_profile()}
    surfaces: dict[str, dict[str, Any]] = {
        s: {"profile": "local_default", "fallbacks": []} for s in TASK_SURFACES
    }
    caps = _normalize_caps({})
    capabilities: dict[str, dict[str, Any]] = {}
    default_effort = ""
    allow_escalation = False
    active_preset = "local_only"
    source = "default"

    # Layer 1.5: repo-tracked declarative cns_repo_config.yaml (adaptive.model_traits & models.capabilities / default_effort)
    try:
        if __package__:
            from . import cns_config as _repo_cfg_mod
        else:
            import cns_config as _repo_cfg_mod  # type: ignore[no-redef]
        repo_yaml_cfg = _repo_cfg_mod.load_repo_config(repo_root=primary_root)
    except Exception:  # noqa: BLE001
        repo_yaml_cfg = {}
    if isinstance(repo_yaml_cfg, Mapping):
        raw_adaptive_yaml = repo_yaml_cfg.get("adaptive")
        if isinstance(raw_adaptive_yaml, Mapping) and isinstance(raw_adaptive_yaml.get("model_traits"), Mapping):
            for ckey, cval in raw_adaptive_yaml["model_traits"].items():
                clean_ckey = str(ckey or "").strip()
                if clean_ckey and isinstance(cval, Mapping):
                    capabilities[clean_ckey] = {
                        **capabilities.get(clean_ckey, {}),
                        **_normalize_capability_traits(cval),
                    }
        raw_models_yaml = repo_yaml_cfg.get("models")
        if isinstance(raw_models_yaml, Mapping):
            if isinstance(raw_models_yaml.get("capabilities"), Mapping):
                for ckey, cval in raw_models_yaml["capabilities"].items():
                    clean_ckey = str(ckey or "").strip()
                    if clean_ckey and isinstance(cval, Mapping):
                        capabilities[clean_ckey] = {
                            **capabilities.get(clean_ckey, {}),
                            **_normalize_capability_traits(cval),
                        }
            raw_def_eff = raw_models_yaml.get("default_effort")
            if raw_def_eff is None and isinstance(raw_models_yaml.get("composition"), Mapping):
                raw_def_eff = raw_models_yaml["composition"].get("default_effort")
            if raw_def_eff not in (None, ""):
                try:
                    default_effort = normalize_effort(raw_def_eff, allow_empty=True)
                except LlmRouterConfigError:
                    pass

    # Layer 2: ~/.eos/settings.json (optional models sub-doc; legacy flat keys apply ONLY when "models" is absent)
    has_global_models = isinstance(global_raw.get("models"), Mapping)
    if has_global_models:
        gm = global_raw["models"]
        for pname, pcfg in (gm.get("profiles") or {}).items():
            if isinstance(pcfg, Mapping):
                profiles[str(pname)] = sanitize_profile(str(pname), pcfg)
        for sname, scfg in (gm.get("surfaces") or {}).items():
            if sname in TASK_SURFACES and isinstance(scfg, Mapping):
                prof_ref = str(scfg.get("profile") or "local_default").strip()
                fbs = [str(f).strip() for f in (scfg.get("fallbacks") or []) if str(f).strip()]
                surfaces[sname] = {"profile": prof_ref, "fallbacks": fbs[: MAX_FALLBACK_HOPS - 1]}
        if isinstance(gm.get("caps"), Mapping):
            caps = _normalize_caps(gm["caps"])
        if isinstance(gm.get("capabilities"), Mapping):
            for ckey, cval in gm["capabilities"].items():
                clean_ckey = str(ckey or "").strip()
                if clean_ckey and isinstance(cval, Mapping):
                    capabilities[clean_ckey] = {
                        **capabilities.get(clean_ckey, {}),
                        **_normalize_capability_traits(cval),
                    }
        if gm.get("default_effort") not in (None, ""):
            default_effort = normalize_effort(gm.get("default_effort"), allow_empty=True)
        if "allow_fallback_cost_escalation" in gm:
            allow_escalation = bool(gm["allow_fallback_cost_escalation"])
        if gm.get("active_preset"):
            active_preset = str(gm["active_preset"]).strip()
        source = "global"
    else:
        legacy_global_prof = _merge_legacy_flat_settings(global_raw)
        if legacy_global_prof is not None:
            profiles["legacy_default"] = sanitize_profile("legacy_default", legacy_global_prof)
            if not repo_models_raw:
                surfaces["dashboard_chat"] = {"profile": "legacy_default", "fallbacks": []}
            source = "global"

    # Layer 3: legacy repo .eos-chat/settings.json (apply ONLY when neither global models nor repo models sets dashboard_chat)
    global_sets_dashboard = has_global_models and isinstance(
        (global_raw["models"].get("surfaces") or {}).get("dashboard_chat"),
        Mapping,
    )
    repo_sets_dashboard = isinstance(repo_models_raw, Mapping) and isinstance(
        (repo_models_raw.get("surfaces") or {}).get("dashboard_chat"),
        Mapping,
    )
    if not global_sets_dashboard and not repo_sets_dashboard:
        legacy_repo_prof = _merge_legacy_flat_settings(legacy_repo_raw)
        if legacy_repo_prof is not None:
            profiles["legacy_default"] = sanitize_profile("legacy_default", legacy_repo_prof)
            if not repo_models_raw:
                surfaces["dashboard_chat"] = {"profile": "legacy_default", "fallbacks": []}
            source = "legacy_repo"

    # Layer 4: primary-repo .eos-local/models.json (0o600 local LAN pin honored strictly here)
    lan_pin = _load_local_lan_pin_for_repo(primary_root)
    repo_lan_cidrs: tuple[str, ...] = (
        lan_pin.allowed_lan_cidrs if (lan_pin.allow_private_lan_replicas and lan_pin.mode_ok) else ()
    )
    if repo_models_raw:
        if isinstance(repo_models_raw.get("profiles"), Mapping):
            for pname, pcfg in repo_models_raw["profiles"].items():
                if isinstance(pcfg, Mapping):
                    profiles[str(pname)] = sanitize_profile(
                        str(pname),
                        pcfg,
                        allow_private_lan_cidrs=repo_lan_cidrs,
                    )
        if isinstance(repo_models_raw.get("surfaces"), Mapping):
            for sname, scfg in repo_models_raw["surfaces"].items():
                if sname in TASK_SURFACES and isinstance(scfg, Mapping):
                    prof_ref = str(scfg.get("profile") or "local_default").strip()
                    fbs = [str(f).strip() for f in (scfg.get("fallbacks") or []) if str(f).strip()]
                    surfaces[sname] = {"profile": prof_ref, "fallbacks": fbs[: MAX_FALLBACK_HOPS - 1]}
        if isinstance(repo_models_raw.get("caps"), Mapping):
            caps = _normalize_caps(repo_models_raw["caps"])
        if isinstance(repo_models_raw.get("capabilities"), Mapping):
            for ckey, cval in repo_models_raw["capabilities"].items():
                clean_ckey = str(ckey or "").strip()
                if clean_ckey and isinstance(cval, Mapping):
                    capabilities[clean_ckey] = {
                        **capabilities.get(clean_ckey, {}),
                        **_normalize_capability_traits(cval),
                    }
        if repo_models_raw.get("default_effort") not in (None, ""):
            default_effort = normalize_effort(repo_models_raw.get("default_effort"), allow_empty=True)
        if "allow_fallback_cost_escalation" in repo_models_raw:
            allow_escalation = bool(repo_models_raw["allow_fallback_cost_escalation"])
        if repo_models_raw.get("active_preset"):
            active_preset = str(repo_models_raw["active_preset"]).strip()
        source = "repo"

    # Layer 5: env overrides
    env_profile = (os.environ.get("CNS_ROUTER_PROFILE") or os.environ.get("EOS_ROUTER_PROFILE") or "").strip()
    env_provider = (os.environ.get("CNS_CHAT_PROVIDER") or os.environ.get("EOS_CHAT_PROVIDER") or "").strip().lower()
    env_model = (os.environ.get("CNS_CHAT_MODEL") or os.environ.get("EOS_CHAT_MODEL") or "").strip()
    env_base = (os.environ.get("CNS_CHAT_BASE_URL") or os.environ.get("EOS_CHAT_BASE_URL") or "").strip()
    env_key_env = (os.environ.get("CNS_CHAT_API_KEY_ENV") or os.environ.get("EOS_CHAT_API_KEY_ENV") or "").strip()
    if env_provider in PROVIDER_MAP or env_model or env_base or env_key_env:
        base_prov = env_provider if env_provider in PROVIDER_MAP else "openai_compat"
        spec = PROVIDER_MAP[base_prov]
        profiles["env_override"] = sanitize_profile(
            "env_override",
            {
                "provider": base_prov,
                "model": env_model or spec["default_model"],
                "base_url": env_base or spec["default_base_url"],
                "api_key_env": env_key_env or spec["default_api_key_env"],
            },
        )
        surfaces["dashboard_chat"] = {"profile": "env_override", "fallbacks": surfaces["dashboard_chat"]["fallbacks"]}
        source = "env"

    if env_profile and env_profile in profiles:
        if surface and surface in TASK_SURFACES:
            surfaces[surface] = {"profile": env_profile, "fallbacks": surfaces[surface]["fallbacks"]}
        else:
            surfaces["dashboard_chat"] = {"profile": env_profile, "fallbacks": surfaces["dashboard_chat"]["fallbacks"]}
        source = "env"

    # Layer 6: trust-gated card model_profile: override inspection
    card_override_requested = False
    card_override_profile = ""
    card_override_allowed = True
    card_override_reason = ""
    if isinstance(card_meta, Mapping) and str(card_meta.get("model_profile") or "").strip():
        card_override_requested = True
        card_override_profile = str(card_meta.get("model_profile") or "").strip()
        if _card_is_untrusted(card_meta, is_quarantined=is_quarantined):
            card_override_allowed = False
            card_override_reason = "quarantined_or_untrusted_card_cannot_override_model_profile"
        elif card_override_profile not in profiles:
            card_override_allowed = False
            card_override_reason = f"unknown_card_model_profile:{card_override_profile}"
        elif not bool(profiles[card_override_profile].get("allow_card_override", False)):
            card_override_allowed = False
            card_override_reason = f"profile_forbids_card_override:{card_override_profile}"

    eff_surface = surface if surface in ALL_TASK_SURFACES else "dashboard_chat"
    surface_cfg = (
        dict(surfaces[eff_surface])
        if eff_surface in surfaces
        else {"profile": "local_default", "fallbacks": []}
    )
    selected_profile_name = surface_cfg["profile"]
    if card_override_requested and card_override_allowed and card_override_profile in profiles:
        selected_profile_name = card_override_profile

    if selected_profile_name not in profiles:
        selected_profile_name = "local_default"

    return {
        "version": 1,
        "repo_root": str(primary_root),
        "models_config_path": str(models_path),
        "global_settings_path": str(global_path),
        "source": source,
        "active_preset": active_preset,
        "allow_fallback_cost_escalation": allow_escalation,
        "profiles": profiles,
        "surfaces": surfaces,
        "caps": caps,
        "capabilities": capabilities,
        "default_effort": default_effort,
        "providers": PROVIDER_CATALOG,
        "selected_surface": eff_surface,
        "selected_profile": selected_profile_name,
        "selected_profile_config": profiles[selected_profile_name],
        "local_lan_pin": {
            "allow_private_lan_replicas": bool(lan_pin.allow_private_lan_replicas and lan_pin.mode_ok),
            "allowed_lan_cidrs": list(repo_lan_cidrs),
            "allowed_lan_hosts": list(lan_pin.allowed_lan_hosts) if (lan_pin.allow_private_lan_replicas and lan_pin.mode_ok) else [],
            "mode_ok": bool(lan_pin.mode_ok),
        },
        "card_override": {
            "requested": card_override_requested,
            "profile": card_override_profile,
            "allowed": card_override_allowed,
            "reason": card_override_reason,
        },
    }


def apply_preset_config(preset_name: str, existing: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Build a preset configuration (``local_only`` or ``local_first_3_tier``)."""
    clean_preset = str(preset_name or "").strip().lower()
    base = copy.deepcopy(dict(existing or _default_models_doc()))
    profiles = dict(base.get("profiles") or {})
    if "local_default" not in profiles:
        profiles["local_default"] = _default_models_doc()["profiles"]["local_default"]

    if clean_preset in ("local_only", "local", "zero_cost"):
        base["active_preset"] = "local_only"
        base["allow_fallback_cost_escalation"] = False
        base["profiles"] = profiles
        base["surfaces"] = {s: {"profile": "local_default", "fallbacks": []} for s in TASK_SURFACES}
        return base

    if clean_preset in ("local_first_3_tier", "3_tier", "three_tier"):
        profiles.setdefault(
            "local_ollama",
            {
                "provider": "ollama",
                "model": "qwen2.5:14b",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key_env": "",
                "cost_tier": "zero",
                "allow_card_override": True,
                "enabled": True,
            },
        )
        profiles.setdefault(
            "low_tier",
            {
                "provider": "openrouter",
                "model": "openai/gpt-4.1-mini",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key_env": "OPENROUTER_API_KEY",
                "cost_tier": "low",
                "allow_card_override": True,
                "data_collection": "deny",
                "enabled": True,
            },
        )
        profiles.setdefault(
            "standard_tier",
            {
                "provider": "openrouter",
                "model": "anthropic/claude-sonnet-4",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key_env": "OPENROUTER_API_KEY",
                "cost_tier": "standard",
                "allow_card_override": True,
                "data_collection": "deny",
                "enabled": True,
            },
        )
        profiles.setdefault(
            "verifier_tier",
            {
                "provider": "gemini",
                "model": "gemini-2.5-flash",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "api_key_env": "GEMINI_API_KEY",
                "cost_tier": "low",
                "allow_card_override": False,
                "enabled": True,
            },
        )
        base["active_preset"] = "local_first_3_tier"
        base["profiles"] = profiles
        base["surfaces"] = {
            "dashboard_chat": {"profile": "low_tier", "fallbacks": ["local_ollama", "local_default"]},
            "email_cos": {"profile": "low_tier", "fallbacks": ["local_ollama", "local_default"]},
            "inbox_triage": {"profile": "local_ollama", "fallbacks": ["local_default"]},
            "autopilot_reflex": {"profile": "local_ollama", "fallbacks": ["local_default"]},
            "headless_worker": {"profile": "standard_tier", "fallbacks": ["low_tier", "local_default"]},
            "cross_model_verifier": {"profile": "verifier_tier", "fallbacks": ["local_default"]},
            "summarizer_and_digest": {"profile": "local_ollama", "fallbacks": ["local_default"]},
        }
        return base

    raise LlmRouterConfigError(
        f"Unknown model router preset {preset_name!r} (expected 'local_only' or 'local_first_3_tier')",
        code="invalid_preset",
    )


_LOCAL_ONLY_REPLICA_TOP_KEYS: tuple[str, ...] = (
    "replica_pool",
    "allow_private_lan_replicas",
    "allowed_lan_cidrs",
    "allowed_lan_hosts",
)


def build_updated_models_doc(
    current: Mapping[str, Any] | None,
    payload: Mapping[str, Any],
    *,
    merge: bool = True,
    existing_before_replace: Mapping[str, Any] | None = None,
    allow_local_replica_fields: bool = False,
    allow_private_lan_cidrs: Sequence[str] = (),
) -> dict[str, Any]:
    """Build and validate a normalized ``models`` document preserving ``effort`` & capability traits.

    Shared by repo-scoped :func:`save_models_config` and global-scoped
    :func:`save_global_models_config` so profile ``effort``, ``max_tokens``,
    ``timeout_seconds``, ``_CAPABILITY_TRAIT_KEYS``, ``default_effort``, and
    top-level ``capabilities`` round-trip identically across scopes.
    Repo-local private-LAN pin keys & ``replica_pool`` are persisted ONLY when
    ``allow_local_replica_fields=True`` (never in global or tracked files).
    """
    if not isinstance(payload, Mapping):
        raise LlmRouterConfigError("models config payload must be an object", code="invalid_payload")

    if not allow_local_replica_fields:
        if __package__:
            from . import cns_replica_router as _cns_replica_router
        else:  # pragma: no cover - direct framework/ import path
            import cns_replica_router as _cns_replica_router  # type: ignore[no-redef]
        _cns_replica_router.reject_untrusted_lan_pin_fields(payload, source="global_settings_json")

    prior = dict(existing_before_replace or current or {})
    prior_profiles = prior.get("profiles") if isinstance(prior.get("profiles"), Mapping) else {}
    base_src = dict(current) if (merge and isinstance(current, Mapping) and current) else _default_models_doc()

    doc: dict[str, Any] = {
        "version": 1,
        "active_preset": str(base_src.get("active_preset") or "local_only"),
        "allow_fallback_cost_escalation": bool(base_src.get("allow_fallback_cost_escalation", False)),
        "profiles": dict(base_src.get("profiles") or _default_models_doc()["profiles"]),
        "surfaces": dict(base_src.get("surfaces") or _default_models_doc()["surfaces"]),
        "caps": dict(base_src.get("caps") or _default_models_doc()["caps"]),
        "capabilities": (
            dict(base_src.get("capabilities") or {})
            if isinstance(base_src.get("capabilities"), Mapping)
            else (
                dict(prior.get("capabilities") or {})
                if ("capabilities" not in payload and isinstance(prior.get("capabilities"), Mapping))
                else {}
            )
        ),
    }
    if base_src.get("default_effort") not in (None, ""):
        doc["default_effort"] = normalize_effort(base_src.get("default_effort"), allow_empty=True)
    elif "default_effort" not in payload and prior.get("default_effort") not in (None, ""):
        doc["default_effort"] = normalize_effort(prior.get("default_effort"), allow_empty=True)

    # Preserve or update repo-local-only replica_pool & private-LAN pin keys (strictly .cns-local/models.json).
    eff_lan_cidrs = tuple(allow_private_lan_cidrs or ())
    if allow_local_replica_fields:
        for lkey in _LOCAL_ONLY_REPLICA_TOP_KEYS:
            if lkey in payload:
                val = payload[lkey]
                if val is not None:
                    doc[lkey] = copy.deepcopy(val)
            elif lkey in base_src and base_src[lkey] is not None:
                doc[lkey] = copy.deepcopy(base_src[lkey])
            elif lkey in prior and prior[lkey] is not None:
                doc[lkey] = copy.deepcopy(prior[lkey])
        allow_lan_eff, safe_cidrs, safe_hosts = _validate_local_lan_pin_fields(doc)
        if "allowed_lan_cidrs" in doc:
            doc["allowed_lan_cidrs"] = list(safe_cidrs)
        if "allowed_lan_hosts" in doc:
            doc["allowed_lan_hosts"] = list(safe_hosts)
        if allow_lan_eff and safe_cidrs and not eff_lan_cidrs:
            eff_lan_cidrs = safe_cidrs

    if payload.get("preset"):
        doc = apply_preset_config(str(payload["preset"]), doc)

    if "allow_fallback_cost_escalation" in payload:
        doc["allow_fallback_cost_escalation"] = bool(payload["allow_fallback_cost_escalation"])

    if "active_preset" in payload and payload["active_preset"]:
        doc["active_preset"] = str(payload["active_preset"]).strip()[:64]

    if "default_effort" in payload:
        eff_def = normalize_effort(payload.get("default_effort"), allow_empty=True)
        if eff_def:
            doc["default_effort"] = eff_def
        else:
            doc.pop("default_effort", None)

    if "profiles" in payload:
        raw_profiles = payload["profiles"]
        if not isinstance(raw_profiles, Mapping):
            raise LlmRouterConfigError("'profiles' must be an object", code="invalid_profiles")
        new_profiles = dict(doc["profiles"]) if merge else {"local_default": _default_models_doc()["profiles"]["local_default"]}
        for pname, pcfg in raw_profiles.items():
            if pcfg is None:
                if str(pname) != "local_default":
                    new_profiles.pop(str(pname), None)
                continue
            if not isinstance(pcfg, Mapping):
                raise LlmRouterConfigError(f"Profile {pname!r} must be an object", code="invalid_profile")
            # Preserve existing effort/max_tokens/replica_id/capability traits when partial UI projections omit them,
            # unless the caller explicitly clears them or changes model/provider.
            merged_pcfg = dict(pcfg)
            prev_prof = prior_profiles.get(str(pname)) if isinstance(prior_profiles, Mapping) else None
            if isinstance(prev_prof, Mapping):
                same_target = (
                    str(pcfg.get("provider") or prev_prof.get("provider") or "").strip().lower()
                    == str(prev_prof.get("provider") or "").strip().lower()
                    and str(pcfg.get("model") or prev_prof.get("model") or "").strip()
                    == str(prev_prof.get("model") or "").strip()
                )
                if same_target:
                    preserve_keys: tuple[str, ...] = ("effort", "max_tokens", "timeout_seconds", "replica_id", *_CAPABILITY_TRAIT_KEYS)
                    if allow_local_replica_fields:
                        preserve_keys = (*preserve_keys, "allow_insecure_lan_http")
                    for preserve_key in preserve_keys:
                        if preserve_key not in merged_pcfg and preserve_key in prev_prof:
                            merged_pcfg[preserve_key] = prev_prof[preserve_key]
            sanitized = sanitize_profile(
                str(pname),
                merged_pcfg,
                allow_private_lan_cidrs=(eff_lan_cidrs if allow_local_replica_fields else ()),
            )
            stored: dict[str, Any] = {
                "provider": sanitized["provider"],
                "model": sanitized["model"],
                "base_url": sanitized["base_url"],
                "api_key_env": sanitized["api_key_env"],
                "cost_tier": sanitized["cost_tier"],
                "allow_card_override": sanitized["allow_card_override"],
                "data_collection": sanitized["data_collection"],
                "timeout_seconds": sanitized["timeout_seconds"],
                "enabled": sanitized["enabled"],
            }
            if "max_tokens" in sanitized:
                stored["max_tokens"] = sanitized["max_tokens"]
            if "effort" in sanitized:
                stored["effort"] = sanitized["effort"]
            if "replica_id" in sanitized:
                stored["replica_id"] = sanitized["replica_id"]
            if allow_local_replica_fields and sanitized.get("allow_insecure_lan_http"):
                stored["allow_insecure_lan_http"] = True
            for ck in _CAPABILITY_TRAIT_KEYS:
                if ck in sanitized:
                    val = sanitized[ck]
                    stored[ck] = list(val) if isinstance(val, tuple) else val
            new_profiles[sanitized["name"]] = stored
        doc["profiles"] = new_profiles

    if "surfaces" in payload:
        raw_surfaces = payload["surfaces"]
        if not isinstance(raw_surfaces, Mapping):
            raise LlmRouterConfigError("'surfaces' must be an object", code="invalid_surfaces")
        for sname, scfg in raw_surfaces.items():
            if sname not in TASK_SURFACES:
                if sname in RESERVED_TASK_SURFACES:
                    raise LlmRouterConfigError(
                        f"Surface {sname!r} is reserved for v1.10.0 Companion Node",
                        code="reserved_surface",
                    )
                raise LlmRouterConfigError(f"Unknown task surface {sname!r}", code="invalid_surface")
            if not isinstance(scfg, Mapping):
                raise LlmRouterConfigError(f"Surface {sname!r} config must be an object", code="invalid_surface")
            prof_ref = str(scfg.get("profile") or "local_default").strip()
            if prof_ref not in doc["profiles"]:
                raise LlmRouterConfigError(
                    f"Surface {sname!r} references unknown profile {prof_ref!r}",
                    code="unknown_profile",
                )
            raw_fbs = scfg.get("fallbacks") or []
            if not isinstance(raw_fbs, (list, tuple)):
                raise LlmRouterConfigError(f"Surface {sname!r} fallbacks must be a list", code="invalid_fallbacks")
            clean_fbs: list[str] = []
            for fb in raw_fbs:
                fb_name = str(fb or "").strip()
                if not fb_name or fb_name == prof_ref:
                    continue
                if fb_name not in doc["profiles"]:
                    raise LlmRouterConfigError(
                        f"Surface {sname!r} fallback references unknown profile {fb_name!r}",
                        code="unknown_profile",
                    )
                if fb_name not in clean_fbs:
                    clean_fbs.append(fb_name)
            if len(clean_fbs) > MAX_FALLBACK_HOPS - 1:
                raise LlmRouterConfigError(
                    f"Surface {sname!r} allows at most {MAX_FALLBACK_HOPS - 1} fallbacks ({MAX_FALLBACK_HOPS} total hops)",
                    code="too_many_fallbacks",
                )
            doc["surfaces"][sname] = {"profile": prof_ref, "fallbacks": clean_fbs}

    if "caps" in payload:
        doc["caps"] = _normalize_caps(payload["caps"])

    if "capabilities" in payload:
        raw_capabilities = payload["capabilities"]
        if not isinstance(raw_capabilities, Mapping):
            raise LlmRouterConfigError("'capabilities' must be an object", code="invalid_capability")
        new_caps_map = dict(doc.get("capabilities") or {}) if merge else {}
        for ckey, cval in raw_capabilities.items():
            clean_ckey = str(ckey or "").strip()
            if not clean_ckey:
                continue
            if cval is None:
                new_caps_map.pop(clean_ckey, None)
                continue
            if not isinstance(cval, Mapping):
                raise LlmRouterConfigError(
                    f"Capability entry {clean_ckey!r} must be an object",
                    code="invalid_capability",
                )
            norm = _normalize_capability_traits(cval)
            new_caps_map[clean_ckey] = {k: (list(v) if isinstance(v, tuple) else v) for k, v in norm.items()}
        doc["capabilities"] = new_caps_map

    for sname in TASK_SURFACES:
        scfg = doc["surfaces"].get(sname) or {"profile": "local_default", "fallbacks": []}
        if scfg.get("profile") not in doc["profiles"]:
            scfg["profile"] = "local_default"
        scfg["fallbacks"] = [fb for fb in (scfg.get("fallbacks") or []) if fb in doc["profiles"]][: MAX_FALLBACK_HOPS - 1]
        doc["surfaces"][sname] = scfg

    return doc


def save_models_config(
    repo_root: Path | str,
    payload: Mapping[str, Any],
    *,
    merge: bool = True,
) -> dict[str, Any]:
    """Validate and atomically save ``0o600`` ``.eos-local/models.json`` under non-nested lock."""
    if not isinstance(payload, Mapping):
        raise LlmRouterConfigError("models config payload must be an object", code="invalid_payload")
    primary_root = _resolve_primary_repo_root(repo_root)
    target = models_config_path(primary_root)

    with models_lock(primary_root):
        existing_on_disk = _read_json_mapping_safe(target) if target.exists() else {}
        current = existing_on_disk if (merge and existing_on_disk) else _default_models_doc()
        eff_save_lan_cidrs: tuple[str, ...] = ()
        if existing_on_disk and target.exists():
            lan_pin = _load_local_lan_pin_for_repo(primary_root)
            if lan_pin.allow_private_lan_replicas and lan_pin.mode_ok:
                eff_save_lan_cidrs = lan_pin.allowed_lan_cidrs
        doc = build_updated_models_doc(
            current,
            payload,
            merge=merge,
            existing_before_replace=existing_on_disk,
            allow_local_replica_fields=True,
            allow_private_lan_cidrs=eff_save_lan_cidrs,
        )
        _write_json_0600(target, doc)

    return load_effective_models_config(primary_root)


def save_global_models_config(
    payload: Mapping[str, Any],
    *,
    merge: bool = True,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Validate and atomically save the ``models`` block in ``~/.cns/settings.json`` (``0o600``)."""
    if not isinstance(payload, Mapping):
        raise LlmRouterConfigError("models config payload must be an object", code="invalid_payload")
    global_path = _global_settings_path()
    global_raw = _read_json_mapping_safe(global_path) if global_path.exists() else {}
    existing_models = global_raw.get("models") if isinstance(global_raw.get("models"), Mapping) else {}
    current = dict(existing_models) if (merge and existing_models) else _default_models_doc()
    doc = build_updated_models_doc(
        current,
        payload,
        merge=merge,
        existing_before_replace=existing_models,
    )
    updated_global = dict(global_raw)
    updated_global["models"] = doc
    _write_json_0600(global_path, updated_global)
    if repo_root is not None:
        return load_effective_models_config(repo_root)
    return doc


# ---------------------------------------------------------------------------
# Per-Profile Circuit Breaker (3 failures -> 60s -> 180s -> 600s)
# ---------------------------------------------------------------------------

_CB_LOCK = threading.Lock()
_CIRCUIT_BREAKER_STATE: dict[str, dict[str, Any]] = {}


def reset_circuit_breakers() -> None:
    """Clear all in-process circuit breaker states (for tests & human reset)."""
    with _CB_LOCK:
        _CIRCUIT_BREAKER_STATE.clear()


def _cb_key(repo_root: Path, profile_name: str) -> str:
    return f"{repo_root}::{profile_name}"


def _is_circuit_closed(repo_root: Path, profile_name: str, *, now_ts: float) -> tuple[bool, float]:
    key = _cb_key(repo_root, profile_name)
    with _CB_LOCK:
        st = _CIRCUIT_BREAKER_STATE.get(key)
        if not st:
            return True, 0.0
        open_until = float(st.get("open_until") or 0.0)
        if open_until > now_ts:
            return False, round(open_until - now_ts, 2)
        return True, 0.0


def _record_circuit_success(repo_root: Path, profile_name: str) -> None:
    key = _cb_key(repo_root, profile_name)
    with _CB_LOCK:
        _CIRCUIT_BREAKER_STATE.pop(key, None)


def _record_circuit_failure(repo_root: Path, profile_name: str, *, now_ts: float) -> dict[str, Any]:
    key = _cb_key(repo_root, profile_name)
    with _CB_LOCK:
        st = _CIRCUIT_BREAKER_STATE.get(key) or {"failures": 0, "cooldown_level": 0, "open_until": 0.0}
        failures = int(st.get("failures") or 0) + 1
        level = int(st.get("cooldown_level") or 0)
        open_until = float(st.get("open_until") or 0.0)
        if failures >= CIRCUIT_BREAKER_THRESHOLD:
            idx = min(level, len(CIRCUIT_BREAKER_COOLDOWNS) - 1)
            cooldown = CIRCUIT_BREAKER_COOLDOWNS[idx]
            open_until = now_ts + float(cooldown)
            level = min(level + 1, len(CIRCUIT_BREAKER_COOLDOWNS) - 1)
            failures = 0
        new_st = {"failures": failures, "cooldown_level": level, "open_until": open_until}
        _CIRCUIT_BREAKER_STATE[key] = new_st
        return dict(new_st)


# ---------------------------------------------------------------------------
# Hard FinOps Caps & Deduplicated Owner Inbox Alerts
# ---------------------------------------------------------------------------


def _positive_float_or_none(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if math.isfinite(num) and num > 0.0:
        return num
    return None


WORST_CASE_USD_PER_1M_TOKENS_FALLBACK: dict[str, tuple[float, float]] = {
    "zero": (0.0, 0.0),
    "low": (0.50, 2.00),
    "standard": (5.00, 15.00),
    "frontier": (15.00, 75.00),
}

_BUDGET_RESERVATION_LOCK = threading.RLock()
_ACTIVE_DAILY_RESERVATIONS: dict[str, dict[str, float]] = {}
_ACTIVE_BURST_RESERVATIONS: dict[tuple[str, str], dict[str, float]] = {}
_BURST_COMMITTED_SPEND: dict[tuple[str, str], float] = {}
_ACTIVE_CARD_RESERVATIONS: dict[tuple[str, str], dict[str, float]] = {}


def reset_budget_reservations() -> None:
    """Clear in-process atomic spend reservations (test helper)."""
    with _BUDGET_RESERVATION_LOCK:
        _ACTIVE_DAILY_RESERVATIONS.clear()
        _ACTIVE_BURST_RESERVATIONS.clear()
        _BURST_COMMITTED_SPEND.clear()
        _ACTIVE_CARD_RESERVATIONS.clear()


def _estimate_worst_case_call_usd(
    repo_root: Path,
    profile: Mapping[str, Any],
    *,
    estimated_prompt_tokens: int,
    max_output_tokens: int,
    now_ts: float | None = None,
) -> float:
    """Compute a conservative upper-bound USD estimate for pre-flight atomic spend reservation."""
    provider = str(profile.get("provider") or "local").strip().lower()
    cost_tier = str(profile.get("cost_tier") or "zero").strip().lower()
    if provider == "local" or cost_tier == "zero":
        return 0.0
    in_tok = max(0, int(estimated_prompt_tokens))
    out_tok = max(1, int(max_output_tokens))
    model = str(profile.get("model") or "").strip()
    try:
        if __package__:
            from . import cns_finops as _cns_finops
        else:
            import cns_finops as _cns_finops  # type: ignore[no-redef]
        est = _cns_finops.estimate_event_cost(
            repo_root,
            model=model,
            tool=provider,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=0,
            total_tokens=in_tok + out_tok,
            now_epoch=now_ts,
        )
        est_usd = float(est.get("cost_usd") or 0.0)
        if math.isfinite(est_usd) and est_usd > 0.0:
            return round(est_usd, 8)
    except Exception:
        pass
    in_rate, out_rate = WORST_CASE_USD_PER_1M_TOKENS_FALLBACK.get(
        cost_tier, WORST_CASE_USD_PER_1M_TOKENS_FALLBACK["standard"]
    )
    fallback_usd = ((in_tok * in_rate) + (out_tok * out_rate)) / 1_000_000.0
    _LOGGER.warning(
        "Using WORST_CASE_USD_PER_1M_TOKENS_FALLBACK for %s/%s (tier=%s): $%.6f",
        provider,
        model,
        cost_tier,
        fallback_usd,
    )
    return round(max(0.0, fallback_usd), 8)


def _evaluate_effective_budget_caps(
    repo_root: Path,
    *,
    caps_cfg: Mapping[str, Any],
    card_uid: str = "",
    card_meta: Mapping[str, Any] | None = None,
    estimated_prompt_tokens: int = 0,
    requested_max_tokens: int | None = None,
    fail_closed_on_ledger_error: bool = True,
    is_paid: bool = True,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Compute monotonic FinOps caps across ``models.json``, Policy Studio, autopilot reservations, and card limits."""
    reasons: list[str] = []
    daily_caps: list[float] = []
    router_daily = _positive_float_or_none(caps_cfg.get("max_usd_per_day"))
    if router_daily is not None:
        daily_caps.append(router_daily)
    # Zero explicitly means $0 budget (hard cap = 0.0)
    if caps_cfg.get("max_usd_per_day") == 0 or caps_cfg.get("max_usd_per_day") == 0.0:
        daily_caps.append(0.0)

    daily_spent = 0.0
    active_reserved = 0.0
    kill_switch_active = False

    try:
        import cns_device

        usage_24h = cns_device.summarize_rolling_24h_usage(repo_root, now_epoch=now_ts)
        daily_spent = float(usage_24h.get("cost_usd_24h") or 0.0)
        band = cns_device.get_current_budget_band(repo_root, spent_usd=daily_spent)
        kill_switch_active = bool(band.get("kill_switch_active", False))
        band_cap = _positive_float_or_none(band.get("cap_usd"))
        if band_cap is not None:
            daily_caps.append(band_cap)
        if bool(band.get("hard_cap_breached", False)):
            reasons.append(f"policy_studio_daily_cap_breached:{band.get('reason') or 'hard_cap_breached'}")
    except ImportError:
        if fail_closed_on_ledger_error and is_paid:
            _LOGGER.warning("FinOps ledger module cns_device unavailable; failing closed for paid call")
            reasons.append("ledger_read_error:cns_device_unavailable")
    except Exception as exc:
        if fail_closed_on_ledger_error and is_paid:
            _LOGGER.warning("FinOps ledger read failed (%s); failing closed for paid call", type(exc).__name__)
            reasons.append(f"ledger_read_error:{type(exc).__name__}")

    try:
        import cns_autopilot_kernel

        res_sum = cns_autopilot_kernel.get_budget_reservation_summary(repo_root, now_ts=now_ts)
        active_reserved = float(res_sum.get("active_reserved_usd") or 0.0)
        mp = cns_autopilot_kernel._effective_master_policy_dict()
        mp_ap = cns_autopilot_kernel._extract_master_autopilot_section(mp)
        for src in (mp_ap, mp.get("budget_pacing") if isinstance(mp, dict) else None, mp if isinstance(mp, dict) else None):
            if not isinstance(src, Mapping):
                continue
            for key in ("daily_cap_usd", "max_daily_cap_usd", "max_daily_cost_usd"):
                cand = _positive_float_or_none(src.get(key))
                if cand is not None:
                    daily_caps.append(cand)
    except ImportError:
        pass
    except Exception as exc:
        if fail_closed_on_ledger_error and is_paid:
            _LOGGER.warning("Autopilot budget policy read failed (%s); failing closed for paid call", type(exc).__name__)
            reasons.append(f"ledger_read_error:autopilot_{type(exc).__name__}")

    if kill_switch_active:
        reasons.append("kill_switch_active")

    root_key = str(Path(repo_root).expanduser().resolve())
    with _BUDGET_RESERVATION_LOCK:
        inproc_daily_reserved = sum(_ACTIVE_DAILY_RESERVATIONS.get(root_key, {}).values())

    eff_daily_cap = min(daily_caps) if daily_caps else None
    eff_daily_used = round(daily_spent + active_reserved + inproc_daily_reserved, 6)
    if eff_daily_cap is not None and eff_daily_used >= eff_daily_cap:
        reasons.append(
            f"daily_usd_cap_reached(used_plus_reserved=${eff_daily_used:.4f}>=cap=${eff_daily_cap:.4f})"
        )

    # Per-card cap
    card_caps: list[float] = []
    router_card_cap = _positive_float_or_none(caps_cfg.get("max_usd_per_card"))
    if router_card_cap is not None:
        card_caps.append(router_card_cap)
    if caps_cfg.get("max_usd_per_card") == 0 or caps_cfg.get("max_usd_per_card") == 0.0:
        card_caps.append(0.0)
    card_spent = 0.0
    if card_uid:
        try:
            import cns_device

            cb_raw = card_meta.get("budget") if isinstance(card_meta, Mapping) and isinstance(card_meta.get("budget"), dict) else None
            c_eval = cns_device.evaluate_card_budget(repo_root, card_uid, card_budget=cb_raw, now_epoch=now_ts)
            card_spent = float((c_eval.get("usage") or {}).get("cost_usd") or 0.0)
            lim_cost = _positive_float_or_none((c_eval.get("limits") or {}).get("max_cost_usd"))
            if lim_cost is not None:
                card_caps.append(lim_cost)
            if bool(c_eval.get("should_block", False)):
                reasons.append("card_budget_blocked")
        except ImportError:
            if fail_closed_on_ledger_error and is_paid:
                reasons.append("ledger_read_error:card_cns_device_unavailable")
        except Exception as exc:
            if fail_closed_on_ledger_error and is_paid:
                _LOGGER.warning("Card budget read failed (%s); failing closed for paid call", type(exc).__name__)
                reasons.append(f"ledger_read_error:card_{type(exc).__name__}")
    with _BUDGET_RESERVATION_LOCK:
        inproc_card_reserved = sum(_ACTIVE_CARD_RESERVATIONS.get((root_key, card_uid), {}).values()) if card_uid else 0.0
    eff_card_cap = min(card_caps) if card_caps else None
    if eff_card_cap is not None and (card_spent + inproc_card_reserved) >= eff_card_cap:
        reasons.append(
            f"card_usd_cap_reached(spent=${card_spent + inproc_card_reserved:.4f}>=cap=${eff_card_cap:.4f})"
        )

    # Per-call token cap
    max_tokens_cap = caps_cfg.get("max_tokens_per_call")
    eff_tok_cap = int(max_tokens_cap) if isinstance(max_tokens_cap, int) and max_tokens_cap > 0 else DEFAULT_MAX_TOKENS_PER_CALL
    if requested_max_tokens is not None and requested_max_tokens > 0:
        eff_tok_cap = min(eff_tok_cap, int(requested_max_tokens))
    if estimated_prompt_tokens > eff_tok_cap:
        reasons.append(f"max_tokens_per_call_exceeded(prompt_est={estimated_prompt_tokens}>cap={eff_tok_cap})")

    return {
        "within_caps": len(reasons) == 0,
        "reasons": list(dict.fromkeys(reasons)),
        "effective_daily_cap_usd": eff_daily_cap,
        "daily_spent_usd": round(daily_spent, 6),
        "active_reserved_usd": round(active_reserved + inproc_daily_reserved, 6),
        "effective_daily_used_usd": eff_daily_used,
        "effective_card_cap_usd": eff_card_cap,
        "card_spent_usd": round(card_spent, 6),
        "effective_card_used_usd": round(card_spent + inproc_card_reserved, 6),
        "effective_max_tokens_per_call": eff_tok_cap,
        "kill_switch_active": kill_switch_active,
    }


def _reserve_budget_atomic(
    repo_root: Path,
    *,
    caps_cfg: Mapping[str, Any],
    worst_case_usd: float,
    burst_id: str = "",
    max_usd_per_burst: float | None = None,
    card_uid: str = "",
    card_meta: Mapping[str, Any] | None = None,
    estimated_prompt_tokens: int = 0,
    requested_max_tokens: int | None = None,
    fail_closed_on_ledger_error: bool = True,
    is_paid: bool = True,
    now_ts: float | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """Atomically reserve worst-case spend under ``_BUDGET_RESERVATION_LOCK`` before outbound HTTP."""
    root_key = str(Path(repo_root).expanduser().resolve())
    eff_worst = max(0.0, float(worst_case_usd)) if math.isfinite(float(worst_case_usd)) else 0.0
    burst_caps: list[float] = []
    if max_usd_per_burst is not None:
        if max_usd_per_burst == 0 or max_usd_per_burst == 0.0:
            burst_caps.append(0.0)
        else:
            pos_b = _positive_float_or_none(max_usd_per_burst)
            if pos_b is not None:
                burst_caps.append(pos_b)
    cfg_burst = caps_cfg.get("max_usd_per_burst")
    if cfg_burst == 0 or cfg_burst == 0.0:
        burst_caps.append(0.0)
    else:
        pos_cb = _positive_float_or_none(cfg_burst)
        if pos_cb is not None:
            burst_caps.append(pos_cb)
    eff_burst_cap = min(burst_caps) if burst_caps else None

    with _BUDGET_RESERVATION_LOCK:
        ev = _evaluate_effective_budget_caps(
            repo_root,
            caps_cfg=caps_cfg,
            card_uid=card_uid,
            card_meta=card_meta,
            estimated_prompt_tokens=estimated_prompt_tokens,
            requested_max_tokens=requested_max_tokens,
            fail_closed_on_ledger_error=fail_closed_on_ledger_error,
            is_paid=is_paid,
            now_ts=now_ts,
        )
        reasons = list(ev["reasons"])
        if is_paid:
            eff_daily_cap = ev.get("effective_daily_cap_usd")
            if eff_daily_cap is not None and (ev["effective_daily_used_usd"] + eff_worst) > (eff_daily_cap + 1e-12):
                reasons.append(
                    f"daily_usd_reservation_exceeded(projected=${ev['effective_daily_used_usd'] + eff_worst:.4f}>cap=${eff_daily_cap:.4f})"
                )
            eff_card_cap = ev.get("effective_card_cap_usd")
            if eff_card_cap is not None and (ev["effective_card_used_usd"] + eff_worst) > (eff_card_cap + 1e-12):
                reasons.append(
                    f"card_usd_reservation_exceeded(projected=${ev['effective_card_used_usd'] + eff_worst:.4f}>cap=${eff_card_cap:.4f})"
                )
            if eff_burst_cap is not None:
                bkey = (root_key, str(burst_id or "__default_burst__"))
                b_used = _BURST_COMMITTED_SPEND.get(bkey, 0.0) + sum(_ACTIVE_BURST_RESERVATIONS.get(bkey, {}).values())
                if (b_used + eff_worst) > (eff_burst_cap + 1e-12):
                    reasons.append(
                        f"burst_usd_cap_reached(projected=${b_used + eff_worst:.4f}>cap=${eff_burst_cap:.4f})"
                    )
        ev["reasons"] = list(dict.fromkeys(reasons))
        ev["within_caps"] = len(ev["reasons"]) == 0
        if not ev["within_caps"]:
            return None, ev
        if not is_paid or eff_worst <= 0.0:
            return None, ev
        res_id = secrets.token_hex(8)
        _ACTIVE_DAILY_RESERVATIONS.setdefault(root_key, {})[res_id] = eff_worst
        if eff_burst_cap is not None or burst_id:
            bkey = (root_key, str(burst_id or "__default_burst__"))
            _ACTIVE_BURST_RESERVATIONS.setdefault(bkey, {})[res_id] = eff_worst
        if card_uid:
            _ACTIVE_CARD_RESERVATIONS.setdefault((root_key, card_uid), {})[res_id] = eff_worst
        ev["reservation_id"] = res_id
        ev["reserved_usd"] = round(eff_worst, 8)
        return res_id, ev


def _reconcile_budget_reservation(
    repo_root: Path,
    reservation_id: str | None,
    *,
    actual_cost_usd: float = 0.0,
    committed: bool = False,
    burst_id: str = "",
    card_uid: str = "",
) -> None:
    """Release an atomic pre-flight reservation and commit actual burst spend."""
    if not reservation_id:
        return
    root_key = str(Path(repo_root).expanduser().resolve())
    eff_actual = max(0.0, float(actual_cost_usd)) if math.isfinite(float(actual_cost_usd)) else 0.0
    with _BUDGET_RESERVATION_LOCK:
        daily_map = _ACTIVE_DAILY_RESERVATIONS.get(root_key)
        if daily_map is not None:
            daily_map.pop(reservation_id, None)
            if not daily_map:
                _ACTIVE_DAILY_RESERVATIONS.pop(root_key, None)
        bkey = (root_key, str(burst_id or "__default_burst__"))
        b_map = _ACTIVE_BURST_RESERVATIONS.get(bkey)
        had_burst = False
        if b_map is not None and reservation_id in b_map:
            b_map.pop(reservation_id, None)
            had_burst = True
            if not b_map:
                _ACTIVE_BURST_RESERVATIONS.pop(bkey, None)
        if committed and (had_burst or burst_id):
            _BURST_COMMITTED_SPEND[bkey] = round(_BURST_COMMITTED_SPEND.get(bkey, 0.0) + eff_actual, 8)
        if card_uid:
            ckey = (root_key, card_uid)
            c_map = _ACTIVE_CARD_RESERVATIONS.get(ckey)
            if c_map is not None:
                c_map.pop(reservation_id, None)
                if not c_map:
                    _ACTIVE_CARD_RESERVATIONS.pop(ckey, None)


def _select_alert_target_epic(epic_mod: Any, epics: Sequence[Any], card_uid: str = "") -> Any | None:
    """Deterministically pick the best epic for an Owner Inbox cap-breach alert.

    Preference order (OS-independent):
    1. Exact epic matching ``card_uid`` prefix (``<EPIC_NAME>/<CARD_ID>``).
    2. Active (non-completed/non-archived) non-starter epics (excluding ``EPIC_000_EOS``).
    3. Any active epic (including ``EPIC_000_EOS`` when no other active epic exists).
    4. Deterministic path-sorted fallback.
    """
    if not epics:
        return None
    want_epic = card_uid.split("/", 1)[0].strip() if "/" in card_uid else ""
    if want_epic:
        for ep in epics:
            if str(getattr(ep, "name", "") or "") == want_epic:
                return ep

    def _sort_key(ep: Any) -> tuple[int, int, str]:
        root_path = Path(getattr(ep, "root", ""))
        parts_upper = {p.upper() for p in root_path.parts}
        is_completed = 1 if ("COMPLETE" in parts_upper or "ARCHIVE" in parts_upper) else 0
        if not is_completed:
            try:
                epic_md = Path(getattr(ep, "eos", root_path / "_eos")) / "EPIC.md"
                if epic_md.is_file():
                    fm, _ = epic_mod.parse_frontmatter(epic_md.read_text(encoding="utf-8", errors="replace"))
                    st = str(fm.get("status") or "").strip().lower()
                    if st in ("complete", "completed", "archived", "done"):
                        is_completed = 1
            except Exception:
                pass
        ep_name = str(getattr(ep, "name", "") or root_path.name)
        is_starter = 1 if ep_name in ("EPIC_000_CNS", "EPIC_000_EOS") else 0
        return (is_completed, is_starter, str(root_path))

    return sorted(epics, key=_sort_key)[0]


def _emit_deduplicated_cap_breach_alert(
    repo_root: Path,
    *,
    surface: str,
    reasons: Sequence[str],
    card_uid: str = "",
) -> dict[str, Any] | None:
    """Emit a deduplicated ``[Model Router Cap Breach]`` Owner Inbox alert."""
    marker = "[Model Router Cap Breach]"
    msg = (
        f"{marker} Paid LLM calls on surface '{surface}' downgraded to $0 deterministic mode: "
        f"{'; '.join(str(r) for r in reasons)}."
    )
    alerts_path = _repo_local_dir(repo_root) / "models_alerts.json"
    alert_key = f"{surface}|{'|'.join(sorted(str(r) for r in reasons))}"

    # Check Owner Inbox first if an epic exists
    try:
        import epic as epic_mod

        epics = epic_mod._iter_repo_epics_for_board(repo_root)
        target_ep = _select_alert_target_epic(epic_mod, epics, card_uid=card_uid)
        if target_ep is not None:
            existing = epic_mod.load_effective_owner_inbox(target_ep, repo_root=repo_root)
            for item in existing:
                if (
                    str(item.get("status") or "").strip().lower() == "pending"
                    and marker in str(item.get("message") or "")
                    and surface in str(item.get("message") or "")
                ):
                    return item
            cid = card_uid.rsplit("/", 1)[-1] if "/" in card_uid else (card_uid or None)
            return epic_mod.append_owner_inbox(
                target_ep,
                message=msg,
                kind="decision",
                card_id=cid,
                author="eos-llm-router",
            )
    except Exception:
        pass

    # Fallback local dedup alert file when repo has no epics yet
    try:
        with models_lock(repo_root):
            existing_doc = _read_json_mapping_safe(alerts_path) if alerts_path.exists() else {"alerts": []}
            alerts = list(existing_doc.get("alerts") or [])
            for item in alerts:
                if isinstance(item, dict) and item.get("key") == alert_key and item.get("status") == "pending":
                    return item
            entry = {
                "key": alert_key,
                "status": "pending",
                "surface": surface,
                "message": msg,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            alerts.append(entry)
            _write_json_0600(alerts_path, {"version": 1, "alerts": alerts[-50:]})
            return entry
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Wire-Format Builders & Usage/Truncation Parsers
# ---------------------------------------------------------------------------


def _is_openai_reasoning_model(
    model: str,
    *,
    capabilities: Mapping[str, Any] | None = None,
    provider: str = "openai",
    profile: Mapping[str, Any] | None = None,
) -> bool:
    """Return True when declarative capability traits specify ``max_completion_tokens``.

    Uses zero hardcoded model-version regexes.
    """
    caps = (
        capabilities
        if capabilities is not None
        else resolve_model_capabilities(
            model,
            provider=provider,
            profile=profile,
            warn_on_fallback=False,
        )
    )
    return str(caps.get("max_tokens_param") or "max_tokens").strip() == "max_completion_tokens"


def _normalize_alternating_turns(
    turns: Sequence[Mapping[str, Any]],
    *,
    require_leading_user: bool = False,
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for turn in turns:
        role = str(turn.get("role") or "").strip()
        content = str(turn.get("content") or "").strip()
        if role not in ("user", "assistant") or not content:
            continue
        if not normalized:
            if require_leading_user and role == "assistant":
                normalized.append({"role": "user", "content": "(continued conversation)"})
            normalized.append({"role": role, "content": content})
            continue
        if normalized[-1]["role"] == role:
            normalized[-1] = {"role": role, "content": f"{normalized[-1]['content']}\n\n{content}"}
        else:
            normalized.append({"role": role, "content": content})
    return normalized


def _extract_nonneg_int(val: Any) -> int:
    if isinstance(val, bool) or val is None:
        return 0
    try:
        n = int(val)
        return n if n > 0 else 0
    except (TypeError, ValueError):
        return 0


def _extract_nonneg_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        n = float(val)
        return round(n, 8) if (math.isfinite(n) and n >= 0.0) else None
    except (TypeError, ValueError):
        return None


def _dispatch_provider_http(
    profile: Mapping[str, Any],
    *,
    system_prompt: str,
    turns: Sequence[Mapping[str, str]],
    max_tokens: int,
    min_response_tokens: int | None = None,
    temperature: float = 0.2,
    response_format_json: bool = False,
    json_schema: Mapping[str, Any] | None = None,
    structured_outputs: Mapping[str, Any] | None = None,
    guided_regex: str | None = None,
    grammar: str | None = None,
    enable_thinking: bool | None = None,
    effort: str | None = None,
    capabilities_config: Mapping[str, Any] | None = None,
    catalog_cache: Mapping[str, Any] | None = None,
    repo_root: Path | str | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    resolve_dns: bool = True,
    allow_private_lan_cidrs: Sequence[str] = (),
    allow_insecure_lan_http: bool = False,
    disable_env_proxy: bool = True,
) -> dict[str, Any]:
    """Execute one HTTP request against OpenAI-compat, OpenRouter, Anthropic, or Gemini wire format."""
    provider = str(profile.get("provider") or "local").strip().lower()
    kind = str(profile.get("provider_kind") or PROVIDER_MAP.get(provider, {}).get("kind") or "openai_compat")
    model = str(profile.get("model") or "").strip()
    base_url = str(profile.get("base_url") or PROVIDER_MAP.get(provider, {}).get("default_base_url") or "").rstrip("/")
    # Strict per-replica API key env isolation: if api_key_env is explicitly set (even ""),
    # never fall back to another replica's or provider default env var.
    if "api_key_env" in profile and profile.get("api_key_env") is not None:
        env_var = str(profile.get("api_key_env") or "").strip()
    else:
        env_var = str(PROVIDER_MAP.get(provider, {}).get("default_api_key_env") or "").strip()
    requires_key = bool(profile.get("requires_key", PROVIDER_MAP.get(provider, {}).get("requires_key", False)))
    api_key = os.environ.get(env_var, "").strip() if env_var else ""

    if requires_key and not api_key:
        return {
            "ok": False,
            "error_code": "missing_api_key",
            "error": f"Environment variable `{env_var}` is not set",
            "http_status": None,
            "circuit_eligible": False,
            "truncated": False,
        }
    if not base_url:
        return {
            "ok": False,
            "error_code": "missing_base_url",
            "error": "No base_url configured",
            "http_status": None,
            "circuit_eligible": False,
            "truncated": False,
        }

    prof_timeout_raw = profile.get("timeout_seconds")
    prof_timeout = int(prof_timeout_raw) if prof_timeout_raw not in (None, "") else DEFAULT_TIMEOUT_SECONDS
    caller_timeout = int(timeout_seconds) if timeout_seconds not in (None, "") else DEFAULT_TIMEOUT_SECONDS
    if caller_timeout < DEFAULT_TIMEOUT_SECONDS:
        raw_eff_timeout = min(prof_timeout, caller_timeout)
    elif caller_timeout == DEFAULT_TIMEOUT_SECONDS:
        raw_eff_timeout = prof_timeout
    else:
        raw_eff_timeout = min(prof_timeout, caller_timeout) if prof_timeout != DEFAULT_TIMEOUT_SECONDS else caller_timeout
    eff_timeout = max(1, min(180, raw_eff_timeout))
    eff_effort = normalize_effort(effort if effort is not None else profile.get("effort"), allow_empty=True)
    model_caps = resolve_model_capabilities(
        model,
        provider=provider,
        profile=profile,
        capabilities_config=capabilities_config,
        catalog_cache=catalog_cache,
        repo_root=repo_root,
        warn_on_fallback=True,
    )
    if min_response_tokens is not None and min_response_tokens > 0 and "min_response_tokens" not in model_caps:
        model_caps = {**model_caps, "min_response_tokens": int(min_response_tokens)}
    eff_min_resp = int(model_caps.get("min_response_tokens") or 0)
    prof_max_tok = profile.get("max_tokens")
    model_max_out = int(model_caps.get("max_output_tokens") or 0)
    explicit_max_tokens = bool(prof_max_tok) or (max_tokens < DEFAULT_MAX_TOKENS_PER_CALL)
    if prof_max_tok:
        eff_max_tok = max(64, min(int(prof_max_tok), max_tokens))
    elif model_max_out > 0 and max_tokens >= DEFAULT_MAX_TOKENS_PER_CALL:
        eff_max_tok = max(64, min(model_max_out, max_tokens))
    else:
        eff_max_tok = max(64, max_tokens)

    # Guarantee visible-response headroom on thinking-capable models ONLY when caller did not
    # explicitly bound max_tokens and did not disable thinking.
    is_thinking_capable = bool(
        model_caps.get("supports_effort")
        or model_caps.get("supports_thinking_budget")
        or model_caps.get("supports_thinking_level")
    )
    if eff_min_resp > 0 and not explicit_max_tokens and enable_thinking is not False and is_thinking_capable:
        needed_total = max(eff_min_resp * 4, eff_min_resp + 2048, 4096)
        hard_ceiling = model_max_out if model_max_out > 0 else DEFAULT_MAX_TOKENS_PER_CALL
        if eff_max_tok < needed_total:
            eff_max_tok = min(hard_ceiling, needed_total)

    if kind == "anthropic":
        messages = _normalize_alternating_turns(turns, require_leading_user=True)
        payload: dict[str, Any] = {
            "model": model,
            "system": system_prompt,
            "messages": messages,
        }
        apply_effort_to_payload(
            payload,
            provider=provider,
            kind="anthropic",
            capabilities=model_caps,
            eff_max_tok=eff_max_tok,
            effort=eff_effort,
            temperature=temperature,
            response_format_json=response_format_json,
            explicit_max_tokens=explicit_max_tokens,
            enable_thinking=enable_thinking,
        )
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"EOS/{CNS_VERSION}",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
        url = f"{base_url}/messages"
        data, http_status, err_code, err_msg = _send_http_json(
            url,
            payload,
            headers,
            provider="anthropic",
            timeout_seconds=eff_timeout,
            resolve_dns=resolve_dns,
            allow_private_lan_cidrs=allow_private_lan_cidrs,
            allow_insecure_lan_http=allow_insecure_lan_http,
            disable_env_proxy=disable_env_proxy,
        )
        if data is None:
            circ = err_code == "transport_error" or http_status == 429 or (http_status is not None and 500 <= http_status < 600)
            return {
                "ok": False,
                "error_code": err_code,
                "error": f"Anthropic error ({err_msg})" if http_status else err_msg,
                "http_status": http_status,
                "circuit_eligible": circ,
                "truncated": False,
            }
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        in_tok = _extract_nonneg_int(usage.get("input_tokens"))
        out_tok = _extract_nonneg_int(usage.get("output_tokens"))
        cache_tok = _extract_nonneg_int(usage.get("cache_read_input_tokens"))
        tot_tok = in_tok + out_tok + cache_tok
        stop_reason = str(data.get("stop_reason") or "").strip()
        if stop_reason.lower() in ("max_tokens", "length"):
            return {
                "ok": False,
                "error_code": "truncated_max_tokens",
                "error": f"Anthropic response truncated ({stop_reason})",
                "http_status": 200,
                "circuit_eligible": False,
                "truncated": True,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "cache_read_tokens": cache_tok,
                "total_tokens": tot_tok,
                "explicit_cost_usd": None,
            }
        parts = [p.get("text", "") for p in (data.get("content") or []) if isinstance(p, dict) and p.get("type") == "text"]
        raw_text = "".join(parts).strip()
        if not raw_text:
            return {
                "ok": False,
                "error_code": "empty_response",
                "error": "Empty response from Anthropic",
                "http_status": 200,
                "circuit_eligible": False,
                "truncated": False,
            }
        return {
            "ok": True,
            "text": raw_text,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cache_read_tokens": cache_tok,
            "total_tokens": tot_tok,
            "explicit_cost_usd": None,
            "truncated": False,
        }

    if kind == "gemini":
        alt_turns = _normalize_alternating_turns(turns)
        contents = [
            {
                "role": "model" if t["role"] == "assistant" else "user",
                "parts": [{"text": t["content"]}],
            }
            for t in alt_turns
        ]
        gen_cfg: dict[str, Any] = {}
        apply_effort_to_payload(
            gen_cfg,
            provider=provider,
            kind="gemini",
            capabilities=model_caps,
            eff_max_tok=eff_max_tok,
            effort=eff_effort,
            temperature=temperature,
            response_format_json=response_format_json,
            explicit_max_tokens=explicit_max_tokens,
            enable_thinking=enable_thinking,
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        quoted_model = urllib.parse.quote(model, safe="")
        url = f"{base_url}/models/{quoted_model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"EOS/{CNS_VERSION}",
            "x-goog-api-key": api_key,
        }
        data, http_status, err_code, err_msg = _send_http_json(
            url,
            payload,
            headers,
            provider="gemini",
            timeout_seconds=eff_timeout,
            resolve_dns=resolve_dns,
            allow_private_lan_cidrs=allow_private_lan_cidrs,
            allow_insecure_lan_http=allow_insecure_lan_http,
            disable_env_proxy=disable_env_proxy,
        )
        if data is None:
            circ = err_code == "transport_error" or http_status == 429 or (http_status is not None and 500 <= http_status < 600)
            return {
                "ok": False,
                "error_code": err_code,
                "error": f"Gemini error ({err_msg})" if http_status else err_msg,
                "http_status": http_status,
                "circuit_eligible": circ,
                "truncated": False,
            }
        umeta = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
        in_tok = _extract_nonneg_int(umeta.get("promptTokenCount"))
        out_tok = _extract_nonneg_int(umeta.get("candidatesTokenCount"))
        cache_tok = _extract_nonneg_int(umeta.get("cachedContentTokenCount"))
        tot_tok = _extract_nonneg_int(umeta.get("totalTokenCount")) or (in_tok + out_tok + cache_tok)
        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates[0], dict):
            return {
                "ok": False,
                "error_code": "empty_response",
                "error": "No candidates returned by Gemini",
                "http_status": 200,
                "circuit_eligible": False,
                "truncated": False,
            }
        cand = candidates[0]
        finish_reason = str(cand.get("finishReason") or "").strip()
        if finish_reason.upper() in ("MAX_TOKENS", "LENGTH"):
            return {
                "ok": False,
                "error_code": "truncated_max_tokens",
                "error": f"Gemini response truncated ({finish_reason})",
                "http_status": 200,
                "circuit_eligible": False,
                "truncated": True,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "cache_read_tokens": cache_tok,
                "total_tokens": tot_tok,
                "explicit_cost_usd": None,
            }
        raw_text = "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or []) if isinstance(p, dict))
        if not raw_text.strip():
            return {
                "ok": False,
                "error_code": "empty_response",
                "error": "Empty response from Gemini",
                "http_status": 200,
                "circuit_eligible": False,
                "truncated": False,
            }
        return {
            "ok": True,
            "text": raw_text,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cache_read_tokens": cache_tok,
            "total_tokens": tot_tok,
            "explicit_cost_usd": None,
            "truncated": False,
        }

    # OpenAI-compatible (Ollama, LM Studio, OpenRouter, OpenAI, DeepSeek, xAI, Groq, Mistral, custom)
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    for t in turns:
        role = str(t.get("role") or "").strip()
        content = str(t.get("content") or "")
        if role in ("system", "user", "assistant") and content:
            messages.append({"role": role, "content": content})

    payload = {
        "model": model,
        "messages": messages,
    }
    apply_effort_to_payload(
        payload,
        provider=provider,
        kind="openai_compat",
        capabilities=model_caps,
        eff_max_tok=eff_max_tok,
        effort=eff_effort,
        temperature=temperature,
        response_format_json=response_format_json,
        explicit_max_tokens=explicit_max_tokens,
        json_schema=json_schema,
        structured_outputs=structured_outputs,
        guided_regex=guided_regex,
        grammar=grammar,
        enable_thinking=enable_thinking,
    )

    if provider == "openrouter" and str(profile.get("data_collection") or "").strip().lower() == "deny":
        payload["provider"] = {"data_collection": "deny"}

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"EOS/{CNS_VERSION}",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if provider == "openrouter":
        headers["HTTP-Referer"] = "http://127.0.0.1"
        headers["X-Title"] = "EOS"

    url = f"{base_url}/chat/completions"
    data, http_status, err_code, err_msg = _send_http_json(
        url,
        payload,
        headers,
        provider=provider,
        timeout_seconds=eff_timeout,
        resolve_dns=resolve_dns,
        allow_private_lan_cidrs=allow_private_lan_cidrs,
        allow_insecure_lan_http=allow_insecure_lan_http,
        disable_env_proxy=disable_env_proxy,
    )
    # 1-hop version-regex-free wire-compatibility probe for OpenAI reasoning vs non-reasoning models
    if data is None and http_status == 400 and provider in ("openai", "openai_compat") and model:
        low_err = str(err_msg or "").lower()
        retry_caps: dict[str, Any] | None = None
        discovered_patch: dict[str, Any] | None = None
        if "max_completion_tokens" in low_err or ("temperature" in low_err and "unsupported" in low_err):
            retry_caps = {**model_caps, **OPENAI_REASONING_CAPABILITIES_FALLBACK}
            discovered_patch = dict(OPENAI_REASONING_CAPABILITIES_FALLBACK)
        elif "reasoning_effort" in low_err and ("unrecognized" in low_err or "unsupported" in low_err or "unknown" in low_err):
            retry_caps = {**model_caps, "supports_effort": False, "effort_wire_format": "none"}
            discovered_patch = {"supports_effort": False, "effort_wire_format": "none"}
        if retry_caps is not None:
            retry_payload: dict[str, Any] = {"model": model, "messages": messages}
            apply_effort_to_payload(
                retry_payload,
                provider=provider,
                kind="openai_compat",
                capabilities=retry_caps,
                eff_max_tok=eff_max_tok,
                effort=eff_effort,
                temperature=temperature,
                response_format_json=response_format_json,
                explicit_max_tokens=explicit_max_tokens,
                json_schema=json_schema,
                structured_outputs=structured_outputs,
                guided_regex=guided_regex,
                grammar=grammar,
                enable_thinking=enable_thinking,
            )
            data, http_status, err_code, err_msg = _send_http_json(
                url,
                retry_payload,
                headers,
                provider=provider,
                timeout_seconds=eff_timeout,
                resolve_dns=resolve_dns,
                allow_private_lan_cidrs=allow_private_lan_cidrs,
                allow_insecure_lan_http=allow_insecure_lan_http,
                disable_env_proxy=disable_env_proxy,
            )
            if data is not None and discovered_patch is not None:
                with _DISCOVERED_WIRE_TRAITS_LOCK:
                    _DISCOVERED_WIRE_TRAITS[f"{provider}/{model}"] = discovered_patch
                    _DISCOVERED_WIRE_TRAITS[model] = discovered_patch
    if data is None:
        circ = err_code == "transport_error" or http_status == 429 or (http_status is not None and 500 <= http_status < 600)
        return {
            "ok": False,
            "error_code": err_code,
            "error": f"{provider or 'provider'} error ({err_msg})" if http_status else err_msg,
            "http_status": http_status,
            "circuit_eligible": circ,
            "truncated": False,
        }

    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    in_tok = _extract_nonneg_int(usage.get("prompt_tokens") or usage.get("input_tokens"))
    out_tok = _extract_nonneg_int(usage.get("completion_tokens") or usage.get("output_tokens"))
    prompt_details = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
    cache_tok = _extract_nonneg_int(prompt_details.get("cached_tokens") or usage.get("cache_read_tokens"))
    tot_tok = _extract_nonneg_int(usage.get("total_tokens")) or (in_tok + out_tok + cache_tok)
    explicit_cost = _extract_nonneg_float(usage.get("cost"))
    if explicit_cost is None:
        explicit_cost = _extract_nonneg_float(usage.get("total_cost"))

    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return {
            "ok": False,
            "error_code": "empty_response",
            "error": f"Empty response from {provider}",
            "http_status": 200,
            "circuit_eligible": False,
            "truncated": False,
        }
    finish_reason = str(choices[0].get("finish_reason") or "").strip()
    if finish_reason.lower() in ("length", "max_tokens"):
        return {
            "ok": False,
            "error_code": "truncated_max_tokens",
            "error": f"Response truncated ({finish_reason}) from {provider}",
            "http_status": 200,
            "circuit_eligible": False,
            "truncated": True,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cache_read_tokens": cache_tok,
            "total_tokens": tot_tok,
            "explicit_cost_usd": explicit_cost,
        }
    content = (choices[0].get("message") or {}).get("content")
    if not isinstance(content, str) or not content.strip():
        return {
            "ok": False,
            "error_code": "empty_response",
            "error": f"No text returned by {provider}",
            "http_status": 200,
            "circuit_eligible": False,
            "truncated": False,
        }
    return {
        "ok": True,
        "text": content,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cache_read_tokens": cache_tok,
        "total_tokens": tot_tok,
        "explicit_cost_usd": explicit_cost,
        "truncated": False,
    }


# ---------------------------------------------------------------------------
# Public Routing, FinOps Recording, Connection Test & Status Helpers
# ---------------------------------------------------------------------------


def _record_router_finops_usage(
    repo_root: Path,
    *,
    surface: str,
    profile: Mapping[str, Any],
    call_out: Mapping[str, Any],
    card_uid: str = "",
    actor: str = "",
    stage: str = "",
    session_id: str = "",
    wall_seconds: float = 0.0,
    replica_id: str = "",
    affinity_hit: bool = True,
    failover: bool = False,
    now_ts: float | None = None,
) -> tuple[float, str, bool]:
    in_tok = int(call_out.get("input_tokens") or 0)
    out_tok = int(call_out.get("output_tokens") or 0)
    cache_tok = int(call_out.get("cache_read_tokens") or 0)
    tot_tok = int(call_out.get("total_tokens") or (in_tok + out_tok + cache_tok))
    provider = str(profile.get("provider") or "local")
    model = str(profile.get("model") or "")
    family = resolve_model_family(model, provider=provider)
    explicit_cost = call_out.get("explicit_cost_usd")
    eff_replica_id = str(replica_id or profile.get("replica_id") or "").strip()

    if provider == "local" or profile.get("cost_tier") == "zero":
        cost_usd = 0.0
        cost_source = "explicit"
    elif explicit_cost is not None:
        cost_usd = float(explicit_cost)
        cost_source = "explicit"
    else:
        try:
            import cns_finops

            est = cns_finops.estimate_event_cost(
                repo_root,
                model=model,
                tool=provider,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cache_read_tokens=cache_tok,
                total_tokens=tot_tok,
                now_epoch=now_ts,
            )
            cost_usd = float(est.get("cost_usd") or 0.0)
            cost_source = str(est.get("cost_source") or "unattributed")
        except Exception:
            cost_usd = 0.0
            cost_source = "unattributed"

    recorded = False
    try:
        import cns_device

        cns_device.record_usage_event(
            repo_root,
            kind="llm_call",
            card_uid=card_uid,
            tokens=tot_tok,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_tok,
            cost_usd=cost_usd,
            cost_source=cost_source,
            actor=actor or "eos-llm-router",
            tool=f"cns_llm_router:{surface}",
            model=model,
            model_family=family,
            runner=provider,
            wall_seconds=max(0.0, float(wall_seconds)),
            stage=stage or surface,
            session_id=session_id,
            now_epoch=now_ts,
        )
        recorded = True
    except Exception:
        recorded = False

    if eff_replica_id:
        try:
            if __package__:
                from . import cns_finops as _cns_finops
            else:
                import cns_finops as _cns_finops  # type: ignore[no-redef]
            if hasattr(_cns_finops, "record_replica_telemetry"):
                _cns_finops.record_replica_telemetry(
                    repo_root,
                    replica_id=eff_replica_id,
                    model=model,
                    provider=provider,
                    surface=surface,
                    prompt_tokens=in_tok,
                    cached_tokens=cache_tok,
                    affinity_hit=affinity_hit,
                    failover=failover,
                    latency_ms=int(round(max(0.0, float(wall_seconds)) * 1000)),
                    cost_usd=cost_usd,
                    card_uid=card_uid,
                    session_id=session_id,
                    now_epoch=now_ts,
                )
        except Exception:
            pass
    return round(cost_usd, 8), cost_source, recorded


DECISION_ENDPOINT_URL: str = "https://generativelanguage.googleapis.com/v1beta/decisions"
DECISION_ALLOWED_HOST: str = "generativelanguage.googleapis.com"
DECISION_DEFAULT_MODEL: str = "gemini-decision-2"
DECISION_MAX_INPUT_TOKENS: int = 262_144
DECISION_INPUT_PER_1M_FALLBACK: float = 0.10
DECISION_INTERACTIVE_TIMEOUT_S: float = 2.0
DECISION_BATCH_TIMEOUT_S: float = 10.0
DECISION_MIN_QUESTIONS: int = 1
DECISION_MAX_QUESTIONS: int = 1_000


class DecisionInputTooLargeError(LlmRouterError, ValueError):
    """Raised locally when UTF-8-estimated decision input exceeds context limit."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="decision_input_too_large")


def _resolve_decision_input_per_1m(
    model: str,
    repo_root: Path | str | None = None,
    explicit_input_per_1m: float | None = None,
) -> float:
    if explicit_input_per_1m is not None:
        val = float(explicit_input_per_1m)
        if math.isfinite(val) and val >= 0.0:
            return val
    try:
        if __package__:
            from . import cns_finops as _cns_finops
        else:
            import cns_finops as _cns_finops  # type: ignore[no-redef]
        if repo_root is not None:
            table = _cns_finops.load_pricing_table(repo_root)
            resolved = _cns_finops.resolve_model_pricing(model, pricing_table=table)
            if isinstance(resolved, Mapping):
                rates = resolved.get("rates")
                raw_rate = (
                    rates.get("input_per_1m")
                    if isinstance(rates, Mapping) and rates.get("input_per_1m") is not None
                    else resolved.get("input_per_1m")
                )
                if raw_rate is not None:
                    val = float(raw_rate)
                    if math.isfinite(val) and val >= 0.0:
                        return val
        models_fb = (_cns_finops.DEFAULT_PRICING_FALLBACK or {}).get("models") or {}
        entry = models_fb.get(model)
        if isinstance(entry, Mapping) and entry.get("input_per_1m") is not None:
            val = float(entry["input_per_1m"])
            if math.isfinite(val) and val >= 0.0:
                return val
    except Exception:  # noqa: BLE001
        pass
    return DECISION_INPUT_PER_1M_FALLBACK


def estimate_decision_micro_reserve(
    payload_utf8_bytes: bytes,
    num_questions: int,
    *,
    model: str = DECISION_DEFAULT_MODEL,
    repo_root: Path | str | None = None,
    model_max_input_tokens: int = DECISION_MAX_INPUT_TOKENS,
    input_per_1m: float | None = None,
) -> dict[str, Any]:
    """Compute exact UTF-8-byte dynamic micro-reserve for calibrated decision calls."""
    q_count = int(num_questions)
    if q_count < DECISION_MIN_QUESTIONS or q_count > DECISION_MAX_QUESTIONS:
        raise LlmRouterConfigError(
            f"Decision questions count must be in [{DECISION_MIN_QUESTIONS}, {DECISION_MAX_QUESTIONS}]; got {q_count}",
            code="invalid_decision_questions",
        )
    max_tok = max(1, int(model_max_input_tokens))
    est_input_tokens = math.ceil(len(payload_utf8_bytes) / 2.5) + (q_count * 32)
    if est_input_tokens > max_tok:
        raise DecisionInputTooLargeError(
            f"Estimated decision input ({est_input_tokens} tokens) exceeds model max ({max_tok} tokens)"
        )
    eff_in_per_1m = _resolve_decision_input_per_1m(model, repo_root=repo_root, explicit_input_per_1m=input_per_1m)
    input_rate_per_token = eff_in_per_1m / 1_000_000.0
    max_window_ceiling_usd = math.ceil(max_tok * input_rate_per_token * 1_000_000) / 1_000_000
    reserve_usd = min(
        math.ceil(est_input_tokens * 1.15) * input_rate_per_token + 0.0001,
        max_window_ceiling_usd,
    )
    return {
        "est_input_tokens": int(est_input_tokens),
        "model_max_input_tokens": int(max_tok),
        "input_per_1m": float(eff_in_per_1m),
        "max_window_ceiling_usd": float(max_window_ceiling_usd),
        "reserve_usd": round(float(reserve_usd), 8),
    }


def call_decision_api(
    *,
    shared_input: str,
    questions: Sequence[Mapping[str, Any]],
    repo_root: Path | str | None = None,
    model: str = DECISION_DEFAULT_MODEL,
    api_key_env: str = "GEMINI_API_KEY",
    timeout_s: float | None = None,
    is_batch: bool = False,
    max_usd_per_batch: float | None = None,
    burst_id: str = "",
    card_uid: str = "",
    caps_cfg: Mapping[str, Any] | None = None,
    profile_name: str = "decisions:gemini-decision-2",
    base_url: str = DECISION_ENDPOINT_URL,
    resolve_dns: bool = True,
    disable_env_proxy: bool = True,
    allow_private_lan_cidrs: Sequence[str] = (),
    allow_insecure_lan_http: bool = False,
) -> dict[str, Any]:
    """Call ``POST /v1beta/decisions`` via IP-pinned SSRF, redirect blocker & micro-reserve.

    Reuses ``_send_http_json``, ``_NoRedirectHandler``, 4 MiB response cap,
    circuit breaker (``CIRCUIT_BREAKER_THRESHOLD = 3``), and atomic budget
    reservations. Fails closed locally above 262,144 UTF-8-estimated tokens.
    """
    t0 = time.monotonic()
    q_list = list(questions or ())
    if len(q_list) < DECISION_MIN_QUESTIONS or len(q_list) > DECISION_MAX_QUESTIONS:
        return {
            "ok": False,
            "status": "error",
            "error_code": "invalid_decision_questions",
            "error": f"Expected {DECISION_MIN_QUESTIONS}..{DECISION_MAX_QUESTIONS} questions; got {len(q_list)}",
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 3),
        }

    # Strict endpoint validation: HTTPS + generativelanguage.googleapis.com only.
    parsed_url = urllib.parse.urlsplit(str(base_url or DECISION_ENDPOINT_URL).strip())
    host_norm = (parsed_url.hostname or "").strip().lower().rstrip(".")
    if parsed_url.scheme.lower() != "https" or host_norm != DECISION_ALLOWED_HOST:
        return {
            "ok": False,
            "status": "deny_ssrf",
            "error_code": "disallowed_decision_endpoint",
            "error": f"Decision endpoint must use https://{DECISION_ALLOWED_HOST}",
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 3),
        }

    try:
        clean_env_var = _validate_api_key_env(api_key_env)
    except LlmRouterError as exc:
        return {
            "ok": False,
            "status": "error",
            "error_code": exc.code,
            "error": str(exc),
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 3),
        }

    payload = {
        "model": str(model or DECISION_DEFAULT_MODEL).strip(),
        "input": str(shared_input or ""),
        "questions": q_list,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    # Local fail-closed token limit check & UTF-8 dynamic micro-reserve (raises DecisionInputTooLargeError).
    reserve_info = estimate_decision_micro_reserve(
        payload_bytes,
        len(q_list),
        model=payload["model"],
        repo_root=repo_root,
    )

    eff_timeout = float(
        (DECISION_BATCH_TIMEOUT_S if is_batch else DECISION_INTERACTIVE_TIMEOUT_S)
        if timeout_s is None
        else timeout_s
    )
    eff_timeout = max(0.1, min(30.0, eff_timeout))
    eff_root = _resolve_primary_repo_root(repo_root) if repo_root is not None else Path("__decisions_global__")

    now_ts = time.time()
    cb_closed, retry_after_s = _is_circuit_closed(eff_root, profile_name, now_ts=now_ts)
    if not cb_closed:
        return {
            "ok": False,
            "status": "circuit_open",
            "error_code": "circuit_open",
            "error": f"Decision circuit breaker open; retry after {retry_after_s}s",
            "retry_after_s": retry_after_s,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "reserve_usd": reserve_info["reserve_usd"],
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 3),
        }

    api_key = str(os.environ.get(clean_env_var) or "").strip()
    if not api_key:
        return {
            "ok": False,
            "status": "missing_api_key",
            "error_code": "missing_api_key",
            "error": f"API key environment variable {clean_env_var} is not set",
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "reserve_usd": reserve_info["reserve_usd"],
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 3),
        }

    if isinstance(caps_cfg, Mapping):
        eff_caps = dict(caps_cfg)
        if eff_caps.get("max_tokens_per_call") is None:
            eff_caps["max_tokens_per_call"] = max(DEFAULT_MAX_TOKENS_PER_CALL, DECISION_MAX_INPUT_TOKENS)
    elif repo_root is not None:
        loaded_cfg = load_effective_models_config(eff_root)
        loaded_caps = loaded_cfg.get("caps") if isinstance(loaded_cfg, Mapping) else {}
        eff_caps = dict(loaded_caps) if isinstance(loaded_caps, Mapping) else {}
        loaded_tok_cap = eff_caps.get("max_tokens_per_call")
        if loaded_tok_cap is None or loaded_tok_cap == DEFAULT_MAX_TOKENS_PER_CALL:
            eff_caps["max_tokens_per_call"] = max(DEFAULT_MAX_TOKENS_PER_CALL, DECISION_MAX_INPUT_TOKENS)
    else:
        eff_caps = {"max_tokens_per_call": max(DEFAULT_MAX_TOKENS_PER_CALL, DECISION_MAX_INPUT_TOKENS)}
    reservation_id: str | None = None
    committed = False
    actual_cost_usd = 0.0
    committed_input_tokens = 0
    committed_model = payload["model"]
    do_reserve = (repo_root is not None) or isinstance(caps_cfg, Mapping) or (max_usd_per_batch is not None)
    if do_reserve:
        reservation_id, budget_ev = _reserve_budget_atomic(
            eff_root,
            caps_cfg=eff_caps,
            worst_case_usd=reserve_info["reserve_usd"],
            burst_id=burst_id or "decisions",
            max_usd_per_burst=max_usd_per_batch,
            card_uid=card_uid,
            estimated_prompt_tokens=reserve_info["est_input_tokens"],
            requested_max_tokens=0,
            fail_closed_on_ledger_error=False if repo_root is None else True,
            is_paid=True,
            now_ts=now_ts,
        )
        if not budget_ev.get("within_caps"):
            return {
                "ok": False,
                "status": "deny_budget",
                "error_code": "budget_cap_exceeded",
                "error": "; ".join(str(r) for r in (budget_ev.get("reasons") or [])),
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "reserve_usd": reserve_info["reserve_usd"],
                "max_window_ceiling_usd": reserve_info["max_window_ceiling_usd"],
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 3),
            }

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"SwarmCNS/{CNS_VERSION}",
        "x-goog-api-key": api_key,
    }
    try:
        data, http_status, err_code, err_msg = _send_http_json(
            str(base_url),
            payload,
            headers,
            provider="gemini",
            timeout_seconds=eff_timeout,
            resolve_dns=resolve_dns,
            allow_private_lan_cidrs=allow_private_lan_cidrs,
            allow_insecure_lan_http=allow_insecure_lan_http,
            disable_env_proxy=disable_env_proxy,
        )
        if data is None:
            low_err = str(err_msg or "").lower()
            is_timeout = ("timed out" in low_err) or ("timeout" in low_err)
            circ_eligible = (
                is_timeout
                or err_code == "transport_error"
                or http_status == 429
                or (http_status is not None and 500 <= http_status < 600)
            )
            if circ_eligible:
                _record_circuit_failure(eff_root, profile_name, now_ts=time.time())
            return {
                "ok": False,
                "status": "timeout_abstain" if is_timeout else "error",
                "error_code": err_code or "decision_api_error",
                "error": _redact_http_error_text(err_msg),
                "http_status": http_status,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "reserve_usd": reserve_info["reserve_usd"],
                "max_window_ceiling_usd": reserve_info["max_window_ceiling_usd"],
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 3),
            }

        _record_circuit_success(eff_root, profile_name)
        usage = data.get("usage") if isinstance(data.get("usage"), Mapping) else {}
        input_tokens = _extract_nonneg_int(
            usage.get("input_tokens")
            if usage.get("input_tokens") is not None
            else usage.get("promptTokenCount", reserve_info["est_input_tokens"])
        )
        actual_cost_usd = round((input_tokens / 1_000_000.0) * reserve_info["input_per_1m"], 8)
        committed_input_tokens = input_tokens
        committed_model = str(data.get("model") or payload["model"])
        committed = True
        return {
            "ok": True,
            "status": "ok",
            "model": committed_model,
            "calibrated": bool(data.get("calibrated", True)),
            "calibration_version": str(data.get("calibration_version") or ""),
            "answers": data.get("answers") if data.get("answers") is not None else {},
            "input_tokens": input_tokens,
            "output_tokens": 0,
            "cost_usd": actual_cost_usd,
            "reserve_usd": reserve_info["reserve_usd"],
            "max_window_ceiling_usd": reserve_info["max_window_ceiling_usd"],
            "http_status": http_status,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 3),
        }
    finally:
        if committed and repo_root is not None:
            try:
                if __package__:
                    from . import cns_device as _cns_device
                else:
                    import cns_device as _cns_device  # type: ignore[no-redef]
                _cns_device.record_usage_event(
                    eff_root,
                    kind="llm_call",
                    card_uid=card_uid,
                    tokens=committed_input_tokens,
                    input_tokens=committed_input_tokens,
                    output_tokens=0,
                    cache_read_tokens=0,
                    cost_usd=actual_cost_usd,
                    cost_source="explicit",
                    actor="cns-llm-router",
                    tool=f"cns_llm_router:{profile_name}",
                    model=committed_model,
                    model_family="gemini",
                    runner="gemini",
                    wall_seconds=max(0.0, time.monotonic() - t0),
                    stage="decisions",
                    session_id=burst_id or "",
                    now_epoch=time.time(),
                )
            except Exception:  # noqa: BLE001
                _LOGGER.warning("Failed to record decision usage event for %s", profile_name)
        if reservation_id:
            _reconcile_budget_reservation(
                eff_root,
                reservation_id,
                actual_cost_usd=actual_cost_usd if committed else 0.0,
                committed=committed,
                burst_id=burst_id or "decisions",
                card_uid=card_uid,
            )


def route_llm_call(
    repo_root: Path | str,
    *,
    surface: str,
    prompt: str = "",
    system_prompt: str = "",
    turns: Sequence[Mapping[str, str]] | None = None,
    card_meta: Mapping[str, Any] | None = None,
    card_uid: str = "",
    is_quarantined: bool = False,
    writer_model: str = "",
    writer_model_family: str = "",
    profile_override: str | None = None,
    max_tokens: int | None = None,
    min_response_tokens: int | None = None,
    temperature: float = 0.2,
    response_format_json: bool = False,
    json_schema: Mapping[str, Any] | None = None,
    structured_outputs: Mapping[str, Any] | None = None,
    guided_regex: str | None = None,
    grammar: str | None = None,
    enable_thinking: bool | None = None,
    effort: str | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    session_id: str = "",
    actor: str = "",
    stage: str = "",
    replica_id: str = "",
    replica_spec: Any | None = None,
    affinity_hit: bool = True,
    failover: bool = False,
    local_lan_pin: Any | None = None,
    burst_id: str = "",
    max_usd_per_burst: float | None = None,
    fail_closed_on_ledger_error: bool = True,
    dry_run: bool = False,
    resolve_dns: bool = True,
    now_ts: float | None = None,
) -> LlmResult:
    """Route one LLM call across ordered fallback hops with FinOps caps & safety gates."""
    eff_surface = str(surface or "").strip()
    if eff_surface == "companion_node":
        return LlmResult(
            ok=False,
            status="companion_node_reserved_v1100",
            error="companion_node surface is reserved for EOS v1.10.0",
            surface=eff_surface,
            gate_decision="downgrade_zero_cost_unconfigured",
            downgraded_to_zero_cost=True,
        )
    if eff_surface not in TASK_SURFACES:
        raise LlmRouterConfigError(f"Unknown task surface {eff_surface!r}", code="invalid_surface")

    primary_root = _resolve_primary_repo_root(repo_root)
    eff_now = float(now_ts) if now_ts is not None else time.time()

    cfg = load_effective_models_config(
        primary_root,
        surface=eff_surface,
        card_meta=card_meta,
        is_quarantined=is_quarantined,
    )
    profiles = cfg["profiles"]
    card_ov = cfg["card_override"]

    # Enforce untrusted/disallowed card model_profile override via pure 256-state gate
    if card_ov["requested"] and not card_ov["allowed"]:
        gate_dec = evaluate_model_routing_budget_gate(
            provider_configured=True,
            is_paid_provider=True,
            within_budget_caps=True,
            card_override_allowed=False,
            verifier_family_ok=True,
            fallback_tier_allowed=True,
            circuit_breaker_closed=True,
            not_truncated_max_tokens=True,
        )
        return LlmResult(
            ok=False,
            status="deny_untrusted_card_override",
            error=f"Card model_profile override denied ({card_ov['reason']})",
            surface=eff_surface,
            gate_decision=gate_dec,
            profile=card_ov["profile"] or "local_default",
        )

    # Resolve repo-local 0o600 private-LAN pin (never from global/tracked config).
    eff_lan_pin = local_lan_pin if (
        local_lan_pin is not None
        and bool(getattr(local_lan_pin, "allow_private_lan_replicas", False))
        and bool(getattr(local_lan_pin, "mode_ok", False))
    ) else _load_local_lan_pin_for_repo(primary_root)
    eff_lan_cidrs: tuple[str, ...] = (
        tuple(getattr(eff_lan_pin, "allowed_lan_cidrs", ()) or ())
        if (
            bool(getattr(eff_lan_pin, "allow_private_lan_replicas", False))
            and bool(getattr(eff_lan_pin, "mode_ok", False))
        )
        else ()
    )

    surface_cfg = cfg["surfaces"].get(eff_surface) or {"profile": "local_default", "fallbacks": []}
    primary_name = str(profile_override or cfg["selected_profile"] or "local_default").strip()
    if primary_name not in profiles:
        primary_name = "local_default"

    human_fallbacks = [fb for fb in (surface_cfg.get("fallbacks") or []) if fb in profiles and fb != primary_name]
    eff_replica_id = str(replica_id or "").strip()

    if replica_spec is not None:
        if isinstance(replica_spec, Mapping):
            rep_id = str(replica_spec.get("replica_id") or eff_replica_id or "replica").strip()
            rep_provider = str(replica_spec.get("provider") or "vllm").strip().lower()
            rep_model = str(replica_spec.get("model") or "").strip()
            rep_base_url = str(replica_spec.get("base_url") or "").strip()
            rep_api_key_env = str(replica_spec.get("api_key_env") or "").strip()
            rep_insecure_lan = bool(replica_spec.get("allow_insecure_lan_http", False))
            rep_cost_tier = str(replica_spec.get("cost_tier") or "zero").strip().lower()
            rep_enabled = bool(replica_spec.get("enabled", True))
        else:
            rep_id = str(getattr(replica_spec, "replica_id", "") or eff_replica_id or "replica").strip()
            rep_provider = str(getattr(replica_spec, "provider", "vllm") or "vllm").strip().lower()
            rep_model = str(getattr(replica_spec, "model", "") or "").strip()
            rep_base_url = str(getattr(replica_spec, "base_url", "") or "").strip()
            rep_api_key_env = str(getattr(replica_spec, "api_key_env", "") or "").strip()
            rep_insecure_lan = bool(getattr(replica_spec, "allow_insecure_lan_http", False))
            rep_cost_tier = str(getattr(replica_spec, "cost_tier", "zero") or "zero").strip().lower()
            rep_enabled = bool(getattr(replica_spec, "enabled", True))
        if not eff_replica_id:
            eff_replica_id = rep_id
        # Preserve strict per-replica api_key_env isolation (explicit "" never falls back to default env var).
        safe_hop_name = re.sub(r"[^A-Za-z0-9._-]", "_", f"replica_{rep_id}")[:64]
        raw_rep_prof: dict[str, Any] = {
            "provider": rep_provider,
            "model": rep_model or str(profiles[primary_name].get("model") or ""),
            "base_url": rep_base_url,
            "api_key_env": rep_api_key_env,
            "cost_tier": rep_cost_tier,
            "allow_insecure_lan_http": rep_insecure_lan,
            "enabled": rep_enabled,
        }
        if eff_replica_id and SAFE_PROFILE_NAME_RE.fullmatch(eff_replica_id):
            raw_rep_prof["replica_id"] = eff_replica_id
        profiles = dict(profiles)
        profiles[safe_hop_name] = sanitize_profile(
            safe_hop_name,
            raw_rep_prof,
            resolve_dns=False,
            allow_private_lan_cidrs=eff_lan_cidrs,
            allow_insecure_lan_http=(bool(eff_lan_cidrs) and rep_insecure_lan),
        )
        primary_name = safe_hop_name
        hop_names = [safe_hop_name]
    elif profile_override and profile_override != surface_cfg.get("profile"):
        # Explicit caller override uses primary only unless surface fallbacks apply
        hop_names = [primary_name, *human_fallbacks][:MAX_FALLBACK_HOPS]
    else:
        hop_names = [primary_name, *human_fallbacks][:MAX_FALLBACK_HOPS]

    primary_prof = profiles[primary_name]
    primary_tier = str(primary_prof.get("cost_tier") or "zero")

    eff_turns: list[dict[str, str]] = []
    if turns:
        for t in turns:
            eff_turns.append({"role": str(t.get("role") or "user"), "content": str(t.get("content") or "")})
    if prompt:
        eff_turns.append({"role": "user", "content": str(prompt)})
    prompt_chars = len(system_prompt) + sum(len(t["content"]) for t in eff_turns)
    est_prompt_tokens = max(1, (prompt_chars + 3) // 4) if prompt_chars else 0

    budget_eval = _evaluate_effective_budget_caps(
        primary_root,
        caps_cfg=cfg["caps"],
        card_uid=card_uid,
        card_meta=card_meta,
        estimated_prompt_tokens=est_prompt_tokens,
        requested_max_tokens=max_tokens,
        fail_closed_on_ledger_error=fail_closed_on_ledger_error,
        is_paid=(primary_prof.get("provider") != "local" and primary_tier != "zero"),
        now_ts=eff_now,
    )
    within_budget_caps = bool(budget_eval["within_caps"])
    allow_escalation = bool(cfg.get("allow_fallback_cost_escalation", False))
    writer_fam = resolve_model_family(writer_model_family or writer_model)

    hops_attempted: list[dict[str, Any]] = []
    last_error = ""
    last_status = "no_configured_provider"
    last_gate = "downgrade_zero_cost_unconfigured"

    for hop_idx, hop_name in enumerate(hop_names):
        prof = profiles[hop_name]
        provider = str(prof.get("provider") or "local").strip().lower()
        model = str(prof.get("model") or "cns-local").strip()
        hop_tier = str(prof.get("cost_tier") or "zero")
        hop_fam = resolve_model_family(model, provider=provider)
        is_configured = bool(prof.get("enabled", True)) and provider != "local"
        is_paid = provider != "local" and hop_tier != "zero"

        # Verifier family check on EVERY hop (primary + fallbacks)
        verifier_ok = True
        if eff_surface == "cross_model_verifier":
            verifier_ok = (
                writer_fam != "unknown"
                and hop_fam != "unknown"
                and hop_fam != writer_fam
            )

        # Anti-escalation check on fallback hops
        fallback_tier_ok = True
        if hop_idx > 0 and COST_TIER_RANK.get(hop_tier, 2) > COST_TIER_RANK.get(primary_tier, 0):
            fallback_tier_ok = bool(
                (hop_name in human_fallbacks) and allow_escalation and within_budget_caps
            )

        circuit_closed, retry_after_s = _is_circuit_closed(primary_root, hop_name, now_ts=eff_now)

        pre_gate = evaluate_model_routing_budget_gate(
            provider_configured=is_configured,
            is_paid_provider=is_paid,
            within_budget_caps=within_budget_caps,
            card_override_allowed=True,
            verifier_family_ok=verifier_ok,
            fallback_tier_allowed=fallback_tier_ok,
            circuit_breaker_closed=circuit_closed,
            not_truncated_max_tokens=True,
        )

        # Built-in $0 local provider (no HTTP call)
        if pre_gate == "downgrade_zero_cost_unconfigured" and provider == "local" and verifier_ok and fallback_tier_ok:
            hops_attempted.append({"profile": hop_name, "provider": "local", "model": model, "status": "local_deterministic"})
            return LlmResult(
                ok=True,
                text="",
                status="local_deterministic",
                provider="local",
                model=model,
                profile=hop_name,
                model_family=hop_fam,
                cost_tier="zero",
                surface=eff_surface,
                gate_decision="allow_zero_cost_call",
                downgraded_to_zero_cost=(hop_idx > 0 or not within_budget_caps),
                hops_attempted=hops_attempted,
            )

        if pre_gate not in ("allow_paid_call", "allow_zero_cost_call"):
            reason_msg = pre_gate
            if pre_gate == "downgrade_zero_cost_cap_breach":
                _emit_deduplicated_cap_breach_alert(
                    primary_root,
                    surface=eff_surface,
                    reasons=budget_eval["reasons"],
                    card_uid=card_uid,
                )
                reason_msg = f"cap_breach:{';'.join(budget_eval['reasons'])}"
            elif pre_gate == "deny_circuit_open":
                reason_msg = f"circuit_open({retry_after_s}s)"
            elif pre_gate == "deny_verifier_same_family":
                reason_msg = f"verifier_family_denied(writer={writer_fam},verifier={hop_fam})"
            elif pre_gate == "deny_unapproved_fallback_escalation":
                reason_msg = f"unapproved_escalation({primary_tier}->{hop_tier})"

            hops_attempted.append(
                {
                    "profile": hop_name,
                    "provider": provider,
                    "model": model,
                    "cost_tier": hop_tier,
                    "model_family": hop_fam,
                    "status": pre_gate,
                    "reason": reason_msg,
                }
            )
            last_error = reason_msg
            last_status = pre_gate
            last_gate = pre_gate
            continue

        if dry_run:
            hops_attempted.append(
                {
                    "profile": hop_name,
                    "provider": provider,
                    "model": model,
                    "cost_tier": hop_tier,
                    "model_family": hop_fam,
                    "status": "dry_run_allowed",
                }
            )
            return LlmResult(
                ok=True,
                text="",
                status="dry_run",
                provider=provider,
                model=model,
                profile=hop_name,
                model_family=hop_fam,
                cost_tier=hop_tier,
                surface=eff_surface,
                gate_decision=pre_gate,
                hops_attempted=hops_attempted,
            )

        eff_call_effort = effort if effort is not None else (prof.get("effort") or cfg.get("default_effort") or None)
        eff_min_resp_tok = (
            int(min_response_tokens)
            if min_response_tokens is not None and min_response_tokens > 0
            else SURFACE_MIN_RESPONSE_TOKENS_FALLBACK.get(eff_surface)
        )
        hop_replica_id = str(eff_replica_id or prof.get("replica_id") or "").strip()
        # Atomic pre-flight worst-case spend reservation (Seam S2) for paid calls / bursts.
        reservation_id: str | None = None
        if is_paid:
            eff_max_out = int(prof.get("max_tokens") or budget_eval["effective_max_tokens_per_call"])
            worst_case_usd = _estimate_worst_case_call_usd(
                primary_root,
                prof,
                estimated_prompt_tokens=est_prompt_tokens,
                max_output_tokens=eff_max_out,
                now_ts=eff_now,
            )
            reservation_id, res_eval = _reserve_budget_atomic(
                primary_root,
                caps_cfg=cfg["caps"],
                worst_case_usd=worst_case_usd,
                burst_id=burst_id,
                max_usd_per_burst=max_usd_per_burst,
                card_uid=card_uid,
                card_meta=card_meta,
                estimated_prompt_tokens=est_prompt_tokens,
                requested_max_tokens=max_tokens,
                fail_closed_on_ledger_error=fail_closed_on_ledger_error,
                is_paid=True,
                now_ts=eff_now,
            )
            if not res_eval["within_caps"]:
                _emit_deduplicated_cap_breach_alert(
                    primary_root,
                    surface=eff_surface,
                    reasons=res_eval["reasons"],
                    card_uid=card_uid,
                )
                reason_msg = f"cap_breach:{';'.join(res_eval['reasons'])}"
                hops_attempted.append(
                    {
                        "profile": hop_name,
                        "provider": provider,
                        "model": model,
                        "cost_tier": hop_tier,
                        "model_family": hop_fam,
                        "status": "downgrade_zero_cost_cap_breach",
                        "reason": reason_msg,
                    }
                )
                last_error = reason_msg
                last_status = "downgrade_zero_cost_cap_breach"
                last_gate = "downgrade_zero_cost_cap_breach"
                within_budget_caps = False
                continue

        t0 = time.monotonic()
        reconciled = False
        try:
            call_out = _dispatch_provider_http(
                prof,
                system_prompt=system_prompt,
                turns=eff_turns,
                max_tokens=budget_eval["effective_max_tokens_per_call"],
                min_response_tokens=eff_min_resp_tok,
                temperature=temperature,
                response_format_json=response_format_json,
                json_schema=json_schema,
                structured_outputs=structured_outputs,
                guided_regex=guided_regex,
                grammar=grammar,
                enable_thinking=enable_thinking,
                effort=eff_call_effort,
                capabilities_config=cfg.get("capabilities"),
                repo_root=primary_root,
                timeout_seconds=timeout_seconds,
                resolve_dns=resolve_dns,
                allow_private_lan_cidrs=eff_lan_cidrs,
                allow_insecure_lan_http=(bool(eff_lan_cidrs) and bool(prof.get("allow_insecure_lan_http", False))),
            )
            elapsed_s = max(0.0, time.monotonic() - t0)
            latency_ms = int(round(elapsed_s * 1000))

            # MAX_TOKENS fail-loud: NEVER mask, NEVER parse partial output, NEVER silently continue!
            if call_out.get("truncated"):
                trunc_gate = evaluate_model_routing_budget_gate(
                    provider_configured=is_configured,
                    is_paid_provider=is_paid,
                    within_budget_caps=within_budget_caps,
                    card_override_allowed=True,
                    verifier_family_ok=verifier_ok,
                    fallback_tier_allowed=fallback_tier_ok,
                    circuit_breaker_closed=circuit_closed,
                    not_truncated_max_tokens=False,
                )
                cost_usd, cost_src, recorded = _record_router_finops_usage(
                    primary_root,
                    surface=eff_surface,
                    profile=prof,
                    call_out=call_out,
                    card_uid=card_uid,
                    actor=actor,
                    stage=stage,
                    session_id=session_id,
                    wall_seconds=elapsed_s,
                    replica_id=hop_replica_id,
                    affinity_hit=affinity_hit,
                    failover=failover,
                    now_ts=eff_now,
                )
                _reconcile_budget_reservation(
                    primary_root,
                    reservation_id,
                    actual_cost_usd=cost_usd,
                    committed=True,
                    burst_id=burst_id,
                    card_uid=card_uid,
                )
                reconciled = True
                hops_attempted.append(
                    {
                        "profile": hop_name,
                        "provider": provider,
                        "model": model,
                        "status": "truncated_max_tokens",
                        "error": call_out.get("error") or "MAX_TOKENS",
                        "latency_ms": latency_ms,
                    }
                )
                return LlmResult(
                    ok=False,
                    text="",
                    status="truncated_max_tokens",
                    error=str(call_out.get("error") or "Response truncated (MAX_TOKENS)"),
                    provider=provider,
                    model=model,
                    profile=hop_name,
                    model_family=hop_fam,
                    cost_tier=hop_tier,
                    surface=eff_surface,
                    gate_decision=trunc_gate,
                    truncated=True,
                    input_tokens=int(call_out.get("input_tokens") or 0),
                    output_tokens=int(call_out.get("output_tokens") or 0),
                    cache_read_tokens=int(call_out.get("cache_read_tokens") or 0),
                    total_tokens=int(call_out.get("total_tokens") or 0),
                    cost_usd=cost_usd,
                    cost_source=cost_src,
                    latency_ms=latency_ms,
                    hops_attempted=hops_attempted,
                    usage_recorded=recorded,
                    replica_id=hop_replica_id,
                )

            if call_out.get("ok"):
                _record_circuit_success(primary_root, hop_name)
                cost_usd, cost_src, recorded = _record_router_finops_usage(
                    primary_root,
                    surface=eff_surface,
                    profile=prof,
                    call_out=call_out,
                    card_uid=card_uid,
                    actor=actor,
                    stage=stage,
                    session_id=session_id,
                    wall_seconds=elapsed_s,
                    replica_id=hop_replica_id,
                    affinity_hit=affinity_hit,
                    failover=failover,
                    now_ts=eff_now,
                )
                _reconcile_budget_reservation(
                    primary_root,
                    reservation_id,
                    actual_cost_usd=cost_usd,
                    committed=True,
                    burst_id=burst_id,
                    card_uid=card_uid,
                )
                reconciled = True
                hops_attempted.append(
                    {
                        "profile": hop_name,
                        "provider": provider,
                        "model": model,
                        "status": "ok",
                        "latency_ms": latency_ms,
                    }
                )
                return LlmResult(
                    ok=True,
                    text=str(call_out.get("text") or ""),
                    status="ok",
                    provider=provider,
                    model=model,
                    profile=hop_name,
                    model_family=hop_fam,
                    cost_tier=hop_tier,
                    surface=eff_surface,
                    gate_decision=pre_gate,
                    downgraded_to_zero_cost=(not is_paid and hop_idx > 0),
                    input_tokens=int(call_out.get("input_tokens") or 0),
                    output_tokens=int(call_out.get("output_tokens") or 0),
                    cache_read_tokens=int(call_out.get("cache_read_tokens") or 0),
                    total_tokens=int(call_out.get("total_tokens") or 0),
                    cost_usd=cost_usd,
                    cost_source=cost_src,
                    latency_ms=latency_ms,
                    hops_attempted=hops_attempted,
                    usage_recorded=recorded,
                    replica_id=hop_replica_id,
                )

            # Call failed
            if call_out.get("circuit_eligible"):
                _record_circuit_failure(primary_root, hop_name, now_ts=eff_now)
            err_msg = str(call_out.get("error") or "Provider call failed")
            err_code = str(call_out.get("error_code") or "provider_error")
            hops_attempted.append(
                {
                    "profile": hop_name,
                    "provider": provider,
                    "model": model,
                    "status": err_code,
                    "error": err_msg,
                    "latency_ms": latency_ms,
                }
            )
            last_error = err_msg
            last_status = err_code
            last_gate = pre_gate
        finally:
            if not reconciled:
                _reconcile_budget_reservation(
                    primary_root,
                    reservation_id,
                    actual_cost_usd=0.0,
                    committed=False,
                    burst_id=burst_id,
                    card_uid=card_uid,
                )

    return LlmResult(
        ok=False,
        text="",
        status=last_status,
        error=last_error,
        provider=str(primary_prof.get("provider") or "local"),
        model=str(primary_prof.get("model") or "cns-local"),
        profile=primary_name,
        model_family=resolve_model_family(primary_prof.get("model"), provider=primary_prof.get("provider", "")),
        cost_tier=primary_tier,
        surface=eff_surface,
        gate_decision=last_gate,
        downgraded_to_zero_cost=(last_gate == "downgrade_zero_cost_cap_breach"),
        hops_attempted=hops_attempted,
    )


def test_model_connection(
    repo_root: Path | str,
    *,
    profile_name: str | None = None,
    profile_config: Mapping[str, Any] | None = None,
    surface: str | None = None,
    timeout_seconds: int = 12,
    resolve_dns: bool = True,
) -> dict[str, Any]:
    """Run a 1-click connection/SSRF/auth check for a profile without echoing raw secrets."""
    primary_root = _resolve_primary_repo_root(repo_root)
    cfg = load_effective_models_config(primary_root, surface=surface)
    lan_pin = _load_local_lan_pin_for_repo(primary_root)
    eff_lan_cidrs: tuple[str, ...] = (
        lan_pin.allowed_lan_cidrs if (lan_pin.allow_private_lan_replicas and lan_pin.mode_ok) else ()
    )
    if profile_config is not None:
        prof = sanitize_profile(
            profile_name or "preview",
            profile_config,
            resolve_dns=False,
            allow_private_lan_cidrs=eff_lan_cidrs,
        )
    else:
        target_name = str(profile_name or cfg["selected_profile"] or "local_default").strip()
        if target_name not in cfg["profiles"]:
            return {
                "ok": False,
                "profile": target_name,
                "provider": "",
                "model": "",
                "status": "unknown_profile",
                "error": f"Unknown model profile {target_name!r}",
                "latency_ms": 0,
            }
        prof = cfg["profiles"][target_name]

    provider = prof["provider"]
    model = prof["model"]
    if provider == "local":
        return {
            "ok": True,
            "profile": prof["name"],
            "provider": "local",
            "model": "cns-local",
            "cost_tier": "zero",
            "model_family": "unknown",
            "api_key_present": True,
            "status": "ok",
            "error": "",
            "latency_ms": 0,
        }

    ping_max_tokens = max(1024, int(prof.get("max_tokens") or 1024))
    t0 = time.monotonic()
    out = _dispatch_provider_http(
        prof,
        system_prompt="Reply with OK.",
        turns=[{"role": "user", "content": "ping"}],
        max_tokens=ping_max_tokens,
        min_response_tokens=256,
        temperature=0.0,
        response_format_json=False,
        effort="low",
        capabilities_config=cfg.get("capabilities"),
        repo_root=primary_root,
        timeout_seconds=timeout_seconds,
        resolve_dns=resolve_dns,
        allow_private_lan_cidrs=eff_lan_cidrs,
        allow_insecure_lan_http=(bool(eff_lan_cidrs) and bool(prof.get("allow_insecure_lan_http", False))),
    )
    latency_ms = int(round(max(0.0, time.monotonic() - t0) * 1000))
    return {
        "ok": bool(out.get("ok")),
        "profile": prof["name"],
        "provider": provider,
        "model": model,
        "cost_tier": prof["cost_tier"],
        "model_family": prof["model_family"],
        "api_key_env": prof["api_key_env"],
        "api_key_present": prof["api_key_present"],
        "status": "ok" if out.get("ok") else str(out.get("error_code") or "error"),
        "error": "" if out.get("ok") else str(out.get("error") or "Connection test failed"),
        "latency_ms": latency_ms,
    }


def summarize_models_status(
    repo_root: Path | str,
    *,
    surface: str | None = None,
) -> dict[str, Any]:
    """Return read-only model-routing, surface, cap, and circuit-breaker status (zero raw secrets)."""
    primary_root = _resolve_primary_repo_root(repo_root)
    cfg = load_effective_models_config(primary_root, surface=surface)
    budget_eval = _evaluate_effective_budget_caps(primary_root, caps_cfg=cfg["caps"])
    now_ts = time.time()

    safe_profiles: dict[str, dict[str, Any]] = {}
    for pname, pcfg in cfg["profiles"].items():
        closed, retry_after = _is_circuit_closed(primary_root, pname, now_ts=now_ts)
        p_entry: dict[str, Any] = {
            "name": pcfg["name"],
            "provider": pcfg["provider"],
            "provider_label": pcfg["provider_label"],
            "provider_kind": pcfg["provider_kind"],
            "model": pcfg["model"],
            "base_url": pcfg["base_url"],
            "api_key_env": pcfg["api_key_env"],
            "requires_key": pcfg["requires_key"],
            "api_key_present": pcfg["api_key_present"],
            "cost_tier": pcfg["cost_tier"],
            "allow_card_override": pcfg["allow_card_override"],
            "data_collection": pcfg["data_collection"],
            "timeout_seconds": pcfg["timeout_seconds"],
            "max_tokens": pcfg.get("max_tokens"),
            "effort": pcfg.get("effort", ""),
            "replica_id": pcfg.get("replica_id", ""),
            "model_family": pcfg["model_family"],
            "enabled": pcfg["enabled"],
            "circuit_closed": closed,
            "circuit_retry_after_seconds": retry_after,
        }
        for ck in _CAPABILITY_TRAIT_KEYS:
            if ck in pcfg:
                val = pcfg[ck]
                p_entry[ck] = list(val) if isinstance(val, tuple) else val
        safe_profiles[pname] = p_entry

    safe_capabilities: dict[str, dict[str, Any]] = {}
    for ckey, cval in (cfg.get("capabilities") or {}).items():
        if isinstance(cval, Mapping):
            safe_capabilities[str(ckey)] = {
                tk: (list(tv) if isinstance(tv, tuple) else tv)
                for tk, tv in cval.items()
            }

    return {
        "ok": True,
        "repo_root": str(primary_root),
        "models_config_path": cfg["models_config_path"],
        "models_config_exists": Path(cfg["models_config_path"]).is_file(),
        "source": cfg["source"],
        "active_preset": cfg["active_preset"],
        "default_effort": cfg.get("default_effort", ""),
        "default_max_tokens_per_call": DEFAULT_MAX_TOKENS_PER_CALL,
        "allow_fallback_cost_escalation": cfg["allow_fallback_cost_escalation"],
        "task_surfaces": list(TASK_SURFACES),
        "reserved_surfaces": list(RESERVED_TASK_SURFACES),
        "surfaces": cfg["surfaces"],
        "profiles": safe_profiles,
        "caps": cfg["caps"],
        "capabilities": safe_capabilities,
        "budget": budget_eval,
        "selected_surface": cfg["selected_surface"],
        "selected_profile": cfg["selected_profile"],
    }


# ---------------------------------------------------------------------------
# Opt-In Parent-Process Loopback Token-Isolated LLM Proxy (D-20261213-05)
# ---------------------------------------------------------------------------

_PROXY_STRIP_REQ_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "x-api-key",
        "x-cns-run-token",
        "x-goog-api-key",
        "host",
        "content-length",
        "connection",
        "accept-encoding",
        "transfer-encoding",
    }
)
_PROXY_SAFE_FWD_HEADERS: frozenset[str] = frozenset(
    {
        "content-type",
        "accept",
        "anthropic-version",
        "anthropic-beta",
        "openai-beta",
        "openai-organization",
        "openai-project",
    }
)


def _extract_proxy_auth_token(headers: Mapping[str, str]) -> str:
    """Extract ephemeral ``CNS_RUN_TOKEN`` from Authorization Bearer, x-api-key, or x-cns-run-token."""
    for hkey, hval in headers.items():
        low = str(hkey).lower()
        if low == "authorization":
            raw = str(hval or "").strip()
            if raw.lower().startswith("bearer "):
                return raw[7:].strip()
            if raw:
                return raw
    for target_hdr in ("x-cns-run-token", "x-api-key"):
        for hkey, hval in headers.items():
            if str(hkey).lower() == target_hdr:
                val = str(hval or "").strip()
                if val:
                    return val
    return ""


def _extract_proxy_response_usage(raw_bytes: bytes, *, model: str = "", provider: str = "") -> tuple[int, float]:
    """Parse ``(total_tokens, cost_usd)`` from an upstream JSON response (0 on non-JSON/missing)."""
    if not raw_bytes:
        return 0, 0.0
    try:
        data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return 0, 0.0
    if not isinstance(data, dict):
        return 0, 0.0

    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    in_tok = _extract_nonneg_int(usage.get("prompt_tokens") or usage.get("input_tokens"))
    out_tok = _extract_nonneg_int(usage.get("completion_tokens") or usage.get("output_tokens"))
    tot_tok = _extract_nonneg_int(usage.get("total_tokens")) or (in_tok + out_tok)

    explicit_cost: float | None = None
    for container in (usage, data):
        if not isinstance(container, dict):
            continue
        for ckey in ("total_cost_usd", "cost_usd", "cost"):
            cand = _extract_nonneg_float(container.get(ckey))
            if cand is not None:
                explicit_cost = cand
                break
        if explicit_cost is not None:
            break

    if explicit_cost is not None:
        return tot_tok, float(explicit_cost)

    if tot_tok <= 0:
        return 0, 0.0

    # Conservative fallback estimate when upstream omits explicit USD cost
    try:
        import cns_finops

        est = cns_finops.estimate_event_cost(
            None,
            model=model or str(data.get("model") or ""),
            tool=provider or "openai",
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=tot_tok,
        )
        est_cost = _extract_nonneg_float(est.get("cost_usd"))
        if est_cost is not None and est_cost > 0.0:
            return tot_tok, float(est_cost)
    except Exception:
        pass
    # Minimal per-token floor ($1 / 1M tokens) when pricing table has no entry
    return tot_tok, round(tot_tok * 1e-6, 8)


class LoopbackLlmProxy:
    """Short-lived parent-process loopback HTTP proxy (`127.0.0.1:0`) with ``CNS_RUN_TOKEN`` isolation.

    Child workers receive ONLY ``OPENAI_BASE_URL`` / ``ANTHROPIC_BASE_URL`` pointing to
    ``127.0.0.1:<port>`` and a non-secret ephemeral ``CNS_RUN_TOKEN``. Real vendor API keys
    remain strictly inside the parent process and are injected only on outbound upstream calls.
    """

    def __init__(
        self,
        *,
        run_token: str | None = None,
        upstream_base_url: str | None = None,
        upstream_api_key_env: str | None = None,
        upstream_api_key: str | None = None,
        provider: str = "openai",
        budget_cap_usd: float | None = None,
        max_tokens: int | None = DEFAULT_MAX_TOKENS_PER_CALL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        allow_loopback_upstream: bool = False,
        resolve_dns: bool = True,
    ) -> None:
        clean_tok = str(run_token or "").strip()
        if not clean_tok:
            clean_tok = secrets.token_hex(24)
        self.run_token = clean_tok
        self.provider = str(provider or "openai").strip().lower()
        prov_meta = PROVIDER_MAP.get(self.provider, {})
        raw_base = str(upstream_base_url or prov_meta.get("default_base_url") or "").strip()
        if not raw_base:
            raise LlmRouterConfigError(
                f"LoopbackLlmProxy requires an upstream_base_url (provider={self.provider!r})",
                code="missing_base_url",
            )
        self.upstream_base_url, validated_ips = resolve_and_validate_outbound_llm_url(
            raw_base,
            provider=self.provider,
            allow_loopback_http=bool(allow_loopback_upstream),
            resolve_dns=resolve_dns,
        )
        parsed_up = urllib.parse.urlsplit(self.upstream_base_url)
        up_host = (parsed_up.hostname or "").strip().lower().rstrip(".")
        self._upstream_is_loopback = up_host in LOOPBACK_HOSTS
        self._upstream_pinned_ips: dict[str, str] = {up_host: validated_ips[0]} if (up_host and validated_ips) else {}
        self.upstream_api_key_env = str(
            upstream_api_key_env if upstream_api_key_env is not None else (prov_meta.get("default_api_key_env") or "")
        ).strip()
        if upstream_api_key is not None:
            self._upstream_api_key = str(upstream_api_key).strip()
        elif self.upstream_api_key_env:
            self._upstream_api_key = os.environ.get(self.upstream_api_key_env, "").strip()
        else:
            self._upstream_api_key = ""

        if budget_cap_usd is not None:
            if isinstance(budget_cap_usd, bool) or not math.isfinite(float(budget_cap_usd)) or float(budget_cap_usd) < 0.0:
                raise LlmRouterConfigError(f"Invalid budget_cap_usd {budget_cap_usd!r}", code="invalid_budget_cap")
            self.budget_cap_usd: float | None = float(budget_cap_usd)
        else:
            self.budget_cap_usd = None

        if max_tokens is not None:
            if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
                raise LlmRouterConfigError(f"Invalid max_tokens ceiling {max_tokens!r}", code="invalid_max_tokens")
            self.max_tokens: int | None = int(max_tokens)
        else:
            self.max_tokens = None

        self.timeout_seconds = max(1.0, min(300.0, float(timeout_seconds)))
        self._lock = threading.Lock()
        self._spent_usd = 0.0
        self._request_count = 0
        self._rejected_count = 0
        self._total_tokens = 0
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port = 0

    @property
    def port(self) -> int:
        return self._port

    @property
    def base_url(self) -> str:
        if self._port <= 0:
            raise LlmRouterError("LoopbackLlmProxy is not started", code="proxy_not_started")
        return f"http://127.0.0.1:{self._port}/v1"

    @property
    def anthropic_base_url(self) -> str:
        if self._port <= 0:
            raise LlmRouterError("LoopbackLlmProxy is not started", code="proxy_not_started")
        return f"http://127.0.0.1:{self._port}"

    @property
    def spent_usd(self) -> float:
        with self._lock:
            return round(self._spent_usd, 8)

    @property
    def request_count(self) -> int:
        with self._lock:
            return self._request_count

    @property
    def rejected_count(self) -> int:
        with self._lock:
            return self._rejected_count

    @property
    def total_tokens(self) -> int:
        with self._lock:
            return self._total_tokens

    def record_spend(self, usd: float) -> float:
        """Manually attribute USD spend against the proxy's budget ceiling."""
        val = float(usd)
        if not math.isfinite(val) or val < 0.0:
            raise LlmRouterConfigError(f"Invalid spend delta {usd!r}", code="invalid_spend")
        with self._lock:
            self._spent_usd = round(self._spent_usd + val, 8)
            return self._spent_usd

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active": self._server is not None,
                "port": self._port,
                "provider": self.provider,
                "budget_cap_usd": self.budget_cap_usd,
                "max_tokens": self.max_tokens,
                "spent_usd": round(self._spent_usd, 8),
                "request_count": self._request_count,
                "rejected_count": self._rejected_count,
                "total_tokens": self._total_tokens,
            }

    def child_env_overrides(self) -> dict[str, str]:
        """Return safe non-secret child env overrides pointing at the loopback proxy."""
        return {
            "OPENAI_BASE_URL": self.base_url,
            "OPENAI_API_BASE": self.base_url,
            "ANTHROPIC_BASE_URL": self.anthropic_base_url,
            "CNS_LLM_PROXY_URL": self.base_url,
            "CNS_RUN_TOKEN": self.run_token,
            "NO_PROXY": "127.0.0.1,localhost",
        }

    def _build_upstream_url(self, raw_request_path: str) -> str:
        parsed = urllib.parse.urlsplit(raw_request_path)
        req_path = parsed.path or "/"
        if "\x00" in req_path or ".." in Path(req_path).parts:
            raise LlmRouterConfigError(f"Unsafe proxy request path {req_path!r}", code="invalid_proxy_path")
        base = self.upstream_base_url.rstrip("/")
        if base.endswith("/v1") and (req_path == "/v1" or req_path.startswith("/v1/")):
            req_path = req_path[3:] or ""
        if req_path and not req_path.startswith("/"):
            req_path = "/" + req_path
        target = f"{base}{req_path}"
        if parsed.query:
            target = f"{target}?{parsed.query}"
        return target

    def _forward_request(
        self,
        *,
        method: str,
        raw_path: str,
        req_headers: Mapping[str, str],
        body_bytes: bytes,
    ) -> tuple[int, dict[str, str], bytes]:
        cand_tok = _extract_proxy_auth_token(req_headers)
        if not cand_tok or not hmac.compare_digest(cand_tok.encode("utf-8"), self.run_token.encode("utf-8")):
            with self._lock:
                self._rejected_count += 1
            err_body = json.dumps(
                {
                    "error": {
                        "message": "Unauthorized: invalid or missing CNS_RUN_TOKEN",
                        "type": "authentication_error",
                        "code": "invalid_run_token",
                    }
                }
            ).encode("utf-8")
            return 401, {"Content-Type": "application/json"}, err_body

        with self._lock:
            if self.budget_cap_usd is not None and self._spent_usd >= self.budget_cap_usd:
                self._rejected_count += 1
                err_body = json.dumps(
                    {
                        "error": {
                            "message": f"Loopback proxy budget_cap_usd ({self.budget_cap_usd:.4f}) exceeded",
                            "type": "budget_cap_exceeded",
                            "code": "budget_cap_exceeded",
                        }
                    }
                ).encode("utf-8")
                return 429, {"Content-Type": "application/json"}, err_body

        try:
            target_url = self._build_upstream_url(raw_path)
        except LlmRouterConfigError as exc:
            with self._lock:
                self._rejected_count += 1
            err_body = json.dumps({"error": {"message": str(exc), "type": "invalid_request_error"}}).encode("utf-8")
            return 400, {"Content-Type": "application/json"}, err_body

        eff_body = body_bytes
        req_model = ""
        if eff_body:
            try:
                parsed_json = json.loads(eff_body.decode("utf-8"))
                if isinstance(parsed_json, dict):
                    req_model = str(parsed_json.get("model") or "")
                    if self.max_tokens is not None:
                        mutated = False
                        is_gemini_req = (
                            self.provider == "gemini"
                            or ":generateContent" in raw_path
                            or ":streamGenerateContent" in raw_path
                            or isinstance(parsed_json.get("generationConfig"), dict)
                        )
                        is_anthropic_req = self.provider == "anthropic" or "/messages" in raw_path
                        for tok_key in ("max_tokens", "max_completion_tokens", "max_output_tokens"):
                            raw_mt = parsed_json.get(tok_key)
                            if isinstance(raw_mt, int) and not isinstance(raw_mt, bool) and raw_mt > self.max_tokens:
                                parsed_json[tok_key] = self.max_tokens
                                mutated = True
                        if is_gemini_req:
                            gen_cfg = parsed_json.get("generationConfig")
                            if not isinstance(gen_cfg, dict):
                                gen_cfg = {}
                                parsed_json["generationConfig"] = gen_cfg
                                mutated = True
                            raw_g_mt = gen_cfg.get("maxOutputTokens")
                            if not (isinstance(raw_g_mt, int) and not isinstance(raw_g_mt, bool)) or raw_g_mt > self.max_tokens:
                                gen_cfg["maxOutputTokens"] = self.max_tokens
                                mutated = True
                            eff_g_mt = int(gen_cfg["maxOutputTokens"])
                            t_cfg = gen_cfg.get("thinkingConfig")
                            if isinstance(t_cfg, dict) and isinstance(t_cfg.get("thinkingBudget"), int) and not isinstance(t_cfg.get("thinkingBudget"), bool):
                                raw_tb = int(t_cfg["thinkingBudget"])
                                if eff_g_mt <= 128:
                                    t_cfg.pop("thinkingBudget", None)
                                    if not t_cfg:
                                        gen_cfg.pop("thinkingConfig", None)
                                    mutated = True
                                elif raw_tb >= eff_g_mt:
                                    t_cfg["thinkingBudget"] = max(128, eff_g_mt - max(64, eff_g_mt // 4))
                                    if t_cfg["thinkingBudget"] >= eff_g_mt:
                                        t_cfg["thinkingBudget"] = eff_g_mt - 1
                                    mutated = True
                        elif is_anthropic_req:
                            raw_a_mt = parsed_json.get("max_tokens")
                            if not (isinstance(raw_a_mt, int) and not isinstance(raw_a_mt, bool)) or raw_a_mt > self.max_tokens:
                                parsed_json["max_tokens"] = self.max_tokens
                                mutated = True
                            eff_a_mt = int(parsed_json["max_tokens"])
                            th_obj = parsed_json.get("thinking")
                            if isinstance(th_obj, dict) and isinstance(th_obj.get("budget_tokens"), int) and not isinstance(th_obj.get("budget_tokens"), bool):
                                raw_bt = int(th_obj["budget_tokens"])
                                if eff_a_mt <= 1024:
                                    parsed_json.pop("thinking", None)
                                    mutated = True
                                elif raw_bt >= eff_a_mt:
                                    clamped_bt = max(1024, eff_a_mt - max(64, eff_a_mt // 4))
                                    if clamped_bt >= eff_a_mt:
                                        clamped_bt = eff_a_mt - 1
                                    th_obj["budget_tokens"] = clamped_bt
                                    mutated = True
                        elif method == "POST" and not any(k in parsed_json for k in ("max_tokens", "max_completion_tokens", "max_output_tokens")):
                            if "reasoning_effort" in parsed_json:
                                parsed_json["max_completion_tokens"] = self.max_tokens
                            else:
                                parsed_json["max_tokens"] = self.max_tokens
                            mutated = True
                        if mutated:
                            eff_body = json.dumps(parsed_json, ensure_ascii=False).encode("utf-8")
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass

        out_headers: dict[str, str] = {}
        for hk, hv in req_headers.items():
            low = str(hk).lower()
            if low in _PROXY_STRIP_REQ_HEADERS:
                continue
            if low in _PROXY_SAFE_FWD_HEADERS:
                out_headers[hk] = str(hv)
        out_headers.setdefault("Accept", "application/json")
        out_headers.setdefault("User-Agent", f"SwarmCNS-LoopbackProxy/{CNS_VERSION}")

        is_anthropic = self.provider == "anthropic" or "/messages" in raw_path
        if is_anthropic:
            if self._upstream_api_key:
                out_headers["x-api-key"] = self._upstream_api_key
            out_headers.setdefault("anthropic-version", "2023-06-01")
        else:
            if self._upstream_api_key:
                out_headers["Authorization"] = f"Bearer {self._upstream_api_key}"

        req = urllib.request.Request(
            target_url,
            data=eff_body if method in ("POST", "PUT", "PATCH") else None,
            headers=out_headers,
            method=method,
        )
        opener = _build_llm_opener(
            is_loopback=self._upstream_is_loopback,
            pinned_ips=self._upstream_pinned_ips,
            disable_env_proxy=True,
        )
        try:
            with opener.open(req, timeout=self.timeout_seconds) as resp:
                resp_status = int(getattr(resp, "status", None) or resp.getcode() or 200)
                resp_bytes = _read_bounded_response(resp, max_bytes=MAX_RESPONSE_BYTES)
                resp_ct = str(resp.headers.get("Content-Type") or "application/json")
        except urllib.error.HTTPError as exc:
            resp_status = int(getattr(exc, "code", 502) or 502)
            try:
                resp_bytes = exc.read(MAX_RESPONSE_BYTES) if hasattr(exc, "read") else b""
            except Exception:
                resp_bytes = b""
            if not resp_bytes:
                resp_bytes = json.dumps({"error": {"message": _extract_http_error_detail(exc)}}).encode("utf-8")
            resp_ct = "application/json"
        except LlmRouterSSRFError as exc:
            err_body = json.dumps({"error": {"message": str(exc), "type": "ssrf_blocked"}}).encode("utf-8")
            return 502, {"Content-Type": "application/json"}, err_body
        except Exception as exc:  # noqa: BLE001
            err_body = json.dumps(
                {"error": {"message": _redact_http_error_text(f"Upstream proxy error: {exc}")}}
            ).encode("utf-8")
            return 502, {"Content-Type": "application/json"}, err_body

        tok_delta, cost_delta = _extract_proxy_response_usage(
            resp_bytes, model=req_model, provider=self.provider
        )
        with self._lock:
            self._request_count += 1
            self._total_tokens += tok_delta
            self._spent_usd = round(self._spent_usd + cost_delta, 8)

        return resp_status, {"Content-Type": resp_ct}, resp_bytes

    def start(self) -> "LoopbackLlmProxy":
        if self._server is not None:
            return self
        proxy = self

        class _ProxyHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _handle_method(self, method: str) -> None:
                raw_cl = self.headers.get("Content-Length")
                body = b""
                if raw_cl is not None:
                    try:
                        cl = int(raw_cl)
                    except ValueError:
                        self.send_error(400, "Invalid Content-Length")
                        return
                    if cl < 0 or cl > MAX_RESPONSE_BYTES:
                        self.send_error(413, "Request body too large")
                        return
                    if cl > 0:
                        body = self.rfile.read(cl)
                hdr_map = {str(k): str(v) for k, v in self.headers.items()}
                status, resp_hdrs, resp_body = proxy._forward_request(
                    method=method,
                    raw_path=self.path,
                    req_headers=hdr_map,
                    body_bytes=body,
                )
                self.send_response(status)
                for hk, hv in resp_hdrs.items():
                    self.send_header(hk, hv)
                self.send_header("Content-Length", str(len(resp_body)))
                self.send_header("Connection", "close")
                self.end_headers()
                if method != "HEAD" and resp_body:
                    self.wfile.write(resp_body)

            def do_POST(self) -> None:  # noqa: N802
                self._handle_method("POST")

            def do_GET(self) -> None:  # noqa: N802
                self._handle_method("GET")

        class _LoopbackServer(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._server = _LoopbackServer(("127.0.0.1", 0), _ProxyHandler)
        self._port = int(self._server.server_address[1])
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name=f"cns-llm-proxy-{self._port}",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        srv = self._server
        thr = self._thread
        self._server = None
        self._thread = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if thr is not None and thr.is_alive():
            thr.join(timeout=5.0)
        self._port = 0

    def close(self) -> None:
        self.stop()

    def __enter__(self) -> "LoopbackLlmProxy":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


__all__ = [
    "ALL_PROVIDER_CATALOG",
    "ALL_TASK_SURFACES",
    "CIRCUIT_BREAKER_COOLDOWNS",
    "CIRCUIT_BREAKER_THRESHOLD",
    "COST_TIERS",
    "COST_TIER_RANK",
    "DECISION_ALLOWED_HOST",
    "DECISION_BATCH_TIMEOUT_S",
    "DECISION_DEFAULT_MODEL",
    "DECISION_ENDPOINT_URL",
    "DECISION_INPUT_PER_1M_FALLBACK",
    "DECISION_INTERACTIVE_TIMEOUT_S",
    "DECISION_MAX_INPUT_TOKENS",
    "DECISION_MAX_QUESTIONS",
    "DECISION_MIN_QUESTIONS",
    "DEFAULT_EFFORT_FALLBACK",
    "DEFAULT_MAX_OUTPUT_TOKENS_FALLBACK",
    "DEFAULT_MAX_TOKENS_PER_CALL",
    "DEFAULT_MIN_RESPONSE_TOKENS",
    "DEFAULT_SETTINGS",
    "DEFAULT_TIMEOUT_SECONDS",
    "DecisionInputTooLargeError",
    "EFFORT_LEVELS",
    "EFFORT_THINKING_BUDGET_RATIO_FALLBACK",
    "LOOPBACK_HOSTS",
    "MAX_FALLBACK_HOPS",
    "MAX_RESPONSE_BYTES",
    "MODEL_ROUTING_BUDGET_GATE_DECISIONS",
    "OPENAI_REASONING_CAPABILITIES_FALLBACK",
    "PROVIDER_CAPABILITIES_FALLBACK",
    "PROVIDER_CATALOG",
    "PROVIDER_MAP",
    "RESERVED_TASK_SURFACES",
    "SAFE_ENV_VAR_RE",
    "SAFE_PROFILE_NAME_RE",
    "SELF_HOSTED_PROVIDER_PRESETS",
    "SURFACE_MIN_RESPONSE_TOKENS_FALLBACK",
    "TASK_SURFACES",
    "VALID_CEREMONY_HINTS",
    "VALID_EFFORT_WIRE_FORMATS",
    "VALID_MAX_TOKENS_PARAMS",
    "WORST_CASE_USD_PER_1M_TOKENS_FALLBACK",
    "LlmResult",
    "LlmRouterConfigError",
    "LlmRouterError",
    "LlmRouterSSRFError",
    "LoopbackLlmProxy",
    "apply_effort_to_payload",
    "apply_preset_config",
    "build_updated_models_doc",
    "call_decision_api",
    "discover_model_capabilities",
    "estimate_decision_micro_reserve",
    "evaluate_model_routing_budget_gate",
    "infer_cost_tier",
    "load_effective_models_config",
    "model_catalog_cache_path",
    "models_config_path",
    "models_lock",
    "normalize_effort",
    "reset_budget_reservations",
    "reset_circuit_breakers",
    "resolve_and_validate_outbound_llm_url",
    "resolve_model_capabilities",
    "resolve_model_family",
    "route_llm_call",
    "sanitize_profile",
    "save_global_models_config",
    "save_models_config",
    "summarize_models_status",
    "test_model_connection",
    "validate_outbound_llm_url",
]
