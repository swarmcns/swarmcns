# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Opt-In High-Concurrency Micro-Swarm Bulk Inference Engine for SwarmCNS.

Pure Python 3.10+ standard library + sibling SwarmCNS modules.

Standing invariants:
- ZERO direct network imports: all outbound HTTP stays strictly inside
  ``framework/cns_llm_router.py``.
- ZERO raw disk I/O: all persistence routes strictly through ``cns_storage`` /
  ``cns_storage_git.GitPlainStore``.
- Zero-network default: unconfigured or non-opted-in runs execute a ``$0``
  dry-run cost estimate with zero outbound calls.
- Pure 256-state ``evaluate_micro_swarm_dispatch_gate()`` matches
  ``formal/lean/CnsFormal/MicroSwarmDispatchGateMatrix.lean``.
- Network execution requires explicit ``opt_in=True`` AND ``ActionPolicy``
  allowance (``effect_class="spend"``).
- Hard concurrency/agent/call/token/wall-timeout/USD ceilings with atomic
  pre-flight reservation, per-replica semaphores released in ``finally:``,
  prefix-grouped KV-cache batching, and immediate kill-switch abort.
- ``PRIV-06`` egress clamping: non-loopback endpoints fail closed unless scope
  is ``public`` (or explicitly owner-authorized), and all prompts
  unconditionally strip raw credentials and concrete enclave URIs.
- Epistemic quarantine (S5): every completion is sanitized, scanned, and
  unconditionally wrapped in ``<untrusted_micro_swarm ...
  trust_tier="unverified_micro_swarm">`` even in solo mode, with zero
  autonomous mutation authority.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
from pathlib import Path
import re
try:
    import re._parser as _re_parser  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - Python 3.9/3.10 fallback
    import sre_parse as _re_parser  # type: ignore[no-redef]
import secrets
import threading
import time
from typing import Any

try:
    import cns_action_policy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_action_policy  # type: ignore[no-redef]

try:
    import cns_board
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_board  # type: ignore[no-redef]

try:
    import cns_decisions
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_decisions  # type: ignore[no-redef]

try:
    import cns_finops
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_finops  # type: ignore[no-redef]

try:
    import cns_llm_router
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_llm_router  # type: ignore[no-redef]

try:
    import cns_replica_router
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_replica_router  # type: ignore[no-redef]

try:
    import cns_secret_patterns
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_secret_patterns  # type: ignore[no-redef]

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security  # type: ignore[no-redef]

try:
    import cns_storage
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage  # type: ignore[no-redef]

try:
    import cns_storage_git
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage_git  # type: ignore[no-redef]


_LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Central Ceilings & Safe *_FALLBACK Constants
# ---------------------------------------------------------------------------

MAX_AGENTS_FALLBACK: int = 64
HARD_MAX_AGENTS_LOOPBACK: int = 10_000
HARD_MAX_AGENTS_REMOTE: int = 512

MAX_CONCURRENCY_FALLBACK: int = 16
HARD_MAX_CONCURRENCY: int = 128

MAX_CALLS_FALLBACK: int = 256
HARD_MAX_CALLS: int = 10_000

MAX_OUTPUT_TOKENS_PER_CALL_FALLBACK: int = 512
HARD_MAX_OUTPUT_TOKENS_PER_CALL: int = 4096

MAX_TOTAL_TOKENS_FALLBACK: int = 250_000
WALL_TIMEOUT_SECONDS_FALLBACK: float = 120.0
HARD_MAX_WALL_TIMEOUT_SECONDS: float = 600.0

MAX_USD_PER_BURST_FALLBACK: float = 1.0
EST_INPUT_CHARS_PER_TOKEN_FALLBACK: float = 4.0
DEFAULT_PAID_INPUT_USD_PER_1K_FALLBACK: float = 0.0005
DEFAULT_PAID_OUTPUT_USD_PER_1K_FALLBACK: float = 0.0015

MAX_REGEX_PATTERN_LEN: int = 256
MAX_SCHEMA_DEPTH: int = 6
MAX_VALIDATION_TEXT_LEN: int = 32_768
MAX_PROMPT_CHARS_FALLBACK: int = 16_000

RUN_SUMMARY_LOG_REL_KEY: str = ".cns-local/micro_swarms/runs.jsonl"
MAX_RECENT_RUN_SUMMARIES: int = 50
TRUNCATED_FINISH_REASONS: frozenset[str] = frozenset({"length", "max_tokens"})

_ENCLAVE_URI_RE = re.compile(
    r"(?:cns\+enc|enclave)://[^\s'\"`\)\]},;<>]+",
    re.IGNORECASE,
)
_NESTED_QUANTIFIER_RE = re.compile(
    r"\([^()]*[+*][^()]*\)[+*{]|\([^()]*\|[^()]*\)[+*{]{1,}"
)
_BACKREF_OR_LOOKAROUND_RE = re.compile(r"\\[1-9]|\(\?(?:=|!|<=|<!)")
_SAFE_BURST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SAFE_SCOPE_ID_RE = re.compile(r"^[a-z0-9_][a-z0-9._:-]{0,63}$")

MICRO_SWARM_DISPATCH_GATE_DECISIONS: tuple[str, ...] = (
    "dispatch_execute",
    "dry_run_only",
    "deny_kill_switch_active",
    "deny_endpoint_unpinned_ssrf",
    "deny_replica_not_allowlisted",
    "deny_priv06_remote_scope",
    "deny_action_policy",
    "deny_budget_not_reserved",
    "deny_caps_or_schema_invalid",
)


class MicroSwarmError(ValueError):
    """Base error for micro-swarm configuration, schema, or execution failures."""

    def __init__(self, message: str, *, code: str = "micro_swarm_error") -> None:
        super().__init__(message)
        self.code = code


class MicroSwarmSchemaError(MicroSwarmError):
    """Raised when a primitive schema or model output violates strict schema rules."""


class MicroSwarmTruncationError(MicroSwarmError):
    """Raised when a model response is truncated (``length`` / ``max_tokens``)."""


# ---------------------------------------------------------------------------
# Pure 256-State Formal Decision Gate (Lean 4 #117)
# ---------------------------------------------------------------------------


def evaluate_micro_swarm_dispatch_gate(
    explicit_opt_in: bool,
    endpoint_ssrf_pinned_ok: bool,
    replica_allowlisted_or_loopback: bool,
    scope_allowed_for_endpoint: bool,
    action_policy_allowed: bool,
    atomic_budget_reserved: bool,
    caps_and_schema_ok: bool,
    kill_switch_clear: bool,
) -> str:
    """Pure 256-state (8-boolean) decision gate for micro-swarm burst dispatch.

    Matches ``formal/lean/CnsFormal/MicroSwarmDispatchGateMatrix.lean`` (256 states).

    Security dominance order:
    1. Kill switch dominates all other states.
    2. Zero-network default: ``explicit_opt_in=False`` always returns ``dry_run_only``.
    3. SSRF pinning, replica allowlist/loopback, PRIV-06 scope, ActionPolicy,
       atomic budget reservation, and caps/schema must all be True to execute.
    """
    if not kill_switch_clear:
        return "deny_kill_switch_active"
    if not explicit_opt_in:
        return "dry_run_only"
    if not endpoint_ssrf_pinned_ok:
        return "deny_endpoint_unpinned_ssrf"
    if not replica_allowlisted_or_loopback:
        return "deny_replica_not_allowlisted"
    if not scope_allowed_for_endpoint:
        return "deny_priv06_remote_scope"
    if not action_policy_allowed:
        return "deny_action_policy"
    if not atomic_budget_reserved:
        return "deny_budget_not_reserved"
    if not caps_and_schema_ok:
        return "deny_caps_or_schema_invalid"
    return "dispatch_execute"


# ---------------------------------------------------------------------------
# 6 Built-In Primitives & Strict JSON Schemas
# ---------------------------------------------------------------------------

PRIMITIVE_NAMES: tuple[str, ...] = (
    "triage",
    "screen",
    "rubric_judge",
    "ensemble",
    "red_team",
    "duel_par",
)

CLOSED_ENDED_DECISION_PRIMITIVES: frozenset[str] = frozenset({
    "triage",
    "screen",
    "rubric_judge",
    "ensemble",
    "duel_par",
})
GENERATIVE_ONLY_PRIMITIVES: frozenset[str] = frozenset({"red_team"})

DECISION_PASS_CONFIDENCE_THRESHOLD_FALLBACK: float = 0.65
DEFAULT_ENSEMBLE_OPTIONS: dict[str, str] = {
    "accept": "Accept or agree with the proposal based on the provided evidence.",
    "reject": "Reject or disagree with the proposal based on the provided evidence.",
    "abstain": "Insufficient evidence in the provided context to cast a vote.",
}
_SAFE_VOTE_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

PRIMITIVE_SCHEMAS: dict[str, dict[str, Any]] = {
    "triage": {
        "type": "object",
        "required": ["label", "confidence", "rationale"],
        "additionalProperties": False,
        "properties": {
            "label": {
                "type": "string",
                "enum": ["p0", "p1", "p2", "p3", "skip", "needs_human"],
            },
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "rationale": {"type": "string", "minLength": 1, "maxLength": 500},
        },
    },
    "screen": {
        "type": "object",
        "required": ["verdict", "score", "reason"],
        "additionalProperties": False,
        "properties": {
            "verdict": {"type": "string", "enum": ["pass", "reject", "uncertain"]},
            "score": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "reason": {"type": "string", "minLength": 1, "maxLength": 500},
        },
    },
    "rubric_judge": {
        "type": "object",
        "required": ["score", "verdict", "criteria_met", "rationale"],
        "additionalProperties": False,
        "properties": {
            "score": {"type": "number", "minimum": 0.0, "maximum": 10.0},
            "verdict": {
                "type": "string",
                "enum": ["strong_accept", "accept", "borderline", "reject"],
            },
            "criteria_met": {
                "type": "array",
                "maxItems": 16,
                "items": {"type": "string", "minLength": 1, "maxLength": 120},
            },
            "rationale": {"type": "string", "minLength": 1, "maxLength": 500},
        },
    },
    "ensemble": {
        "type": "object",
        "required": ["vote", "confidence", "summary"],
        "additionalProperties": False,
        "properties": {
            "vote": {
                "type": "string",
                "minLength": 1,
                "maxLength": 64,
                "pattern": r"^[A-Za-z0-9._-]{1,64}$",
            },
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "summary": {"type": "string", "minLength": 1, "maxLength": 500},
        },
    },
    "red_team": {
        "type": "object",
        "required": ["severity", "finding", "reproduction_hint"],
        "additionalProperties": False,
        "properties": {
            "severity": {
                "type": "string",
                "enum": ["none", "low", "medium", "high", "critical"],
            },
            "finding": {"type": "string", "minLength": 1, "maxLength": 500},
            "reproduction_hint": {"type": "string", "maxLength": 500},
        },
    },
    "duel_par": {
        "type": "object",
        "required": ["verdict", "score", "summary"],
        "additionalProperties": False,
        "properties": {
            "verdict": {"type": "string", "enum": ["solved", "partial", "unsolved"]},
            "score": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "summary": {"type": "string", "minLength": 1, "maxLength": 500},
        },
    },
}

DEFAULT_SYSTEM_PREFIXES: dict[str, str] = {
    "triage": "You are a strict triage classifier. Respond only with JSON matching the schema.",
    "screen": "You are a fast hypothesis screener. Respond only with JSON matching the schema.",
    "rubric_judge": "You are an objective rubric judge. Respond only with JSON matching the schema.",
    "ensemble": "You are an independent ensemble estimator. Respond only with JSON matching the schema.",
    "red_team": "You are a defensive red-team reviewer. Respond only with JSON matching the schema.",
    "duel_par": "You are a benchmark par-bot evaluator. Respond only with JSON matching the schema.",
}


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MicroSwarmCaps:
    """Hard ceilings for a single micro-swarm burst."""

    max_agents: int = MAX_AGENTS_FALLBACK
    max_calls: int = MAX_CALLS_FALLBACK
    max_output_tokens_per_call: int = MAX_OUTPUT_TOKENS_PER_CALL_FALLBACK
    max_total_tokens: int = MAX_TOTAL_TOKENS_FALLBACK
    max_concurrency: int = MAX_CONCURRENCY_FALLBACK
    wall_timeout_seconds: float = WALL_TIMEOUT_SECONDS_FALLBACK
    max_usd_per_burst: float = MAX_USD_PER_BURST_FALLBACK
    allow_remote_over_512: bool = False


@dataclass(frozen=True)
class MicroSwarmItem:
    """Single prompt unit inside a micro-swarm burst."""

    agent_id: str
    prompt: str
    role: str = "worker"
    system_prefix: str = ""
    affinity_key: str = ""
    scope_id: str = "public"
    model_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MicroSwarmItemResult:
    """Sanitized, quarantined result for a single micro-swarm item."""

    agent_id: str
    role: str
    model: str
    replica_id: str
    batch_key: str
    ok: bool
    status: str
    parsed_output: dict[str, Any] | None
    fenced_text: str
    trust_tier: str = cns_security.MICRO_SWARM_TRUST_TIER
    mutation_authority: str = "none"
    suspicious_warnings: tuple[str, ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    error: str = ""
    affinity_hit: bool = False
    failover: bool = False
    decision_gate_verdict: str = ""
    decision_band: str = ""
    decision_shadow_mode: bool = False
    decision_calibrated: bool = False
    decision_provider: str = ""


# ---------------------------------------------------------------------------
# ReDoS-Safe Regex & Strict Typed JSON Schema Validation
# ---------------------------------------------------------------------------


_REPEAT_OPS = tuple(
    op
    for op in (
        getattr(_re_parser, "MAX_REPEAT", None),
        getattr(_re_parser, "MIN_REPEAT", None),
        getattr(_re_parser, "POSSESSIVE_REPEAT", None),
    )
    if op is not None
)
_FORBIDDEN_REGEX_OPS = tuple(
    op
    for op in (
        getattr(_re_parser, "GROUPREF", None),
        getattr(_re_parser, "GROUPREF_EXISTS", None),
        getattr(_re_parser, "GROUPREF_IGNORE", None),
        getattr(_re_parser, "ASSERT", None),
        getattr(_re_parser, "ASSERT_NOT", None),
    )
    if op is not None
)
_START_ANCHOR_AVS = tuple(
    av
    for av in (
        getattr(_re_parser, "AT_BEGINNING", None),
        getattr(_re_parser, "AT_BEGINNING_STRING", None),
    )
    if av is not None
)
_END_ANCHOR_AVS = tuple(
    av
    for av in (
        getattr(_re_parser, "AT_END", None),
        getattr(_re_parser, "AT_END_STRING", None),
    )
    if av is not None
)


def _walk_regex_ast_for_redos(subpattern: Any, *, pattern: str, inside_repeat: bool = False) -> None:
    """Walk stdlib ``re._parser`` AST rejecting nested repeats, quantified branches, backrefs & lookarounds."""
    for op, av in subpattern:
        if op in _FORBIDDEN_REGEX_OPS:
            raise MicroSwarmSchemaError(
                f"Backreference/lookaround rejected (ReDoS risk): {pattern!r}",
                code="regex_redos_risk",
            )
        if op in _REPEAT_OPS:
            _min_c, max_c, inner = av
            if inside_repeat:
                raise MicroSwarmSchemaError(
                    f"Nested quantifier rejected (ReDoS risk): {pattern!r}",
                    code="regex_redos_risk",
                )
            is_multi = (max_c is _re_parser.MAXREPEAT) or (int(max_c) > 1)
            _walk_regex_ast_for_redos(inner, pattern=pattern, inside_repeat=is_multi)
        elif op == _re_parser.BRANCH:
            if inside_repeat:
                raise MicroSwarmSchemaError(
                    f"Quantified alternation rejected (ReDoS risk): {pattern!r}",
                    code="regex_redos_risk",
                )
            for branch_sub in av[1]:
                _walk_regex_ast_for_redos(branch_sub, pattern=pattern, inside_repeat=False)
        elif op == _re_parser.SUBPATTERN:
            _walk_regex_ast_for_redos(av[3], pattern=pattern, inside_repeat=inside_repeat)


def validate_safe_regex_pattern(pattern: str) -> re.Pattern[str]:
    """Validate and compile an anchored, ReDoS-safe regex with a hard length cap."""
    if not isinstance(pattern, str) or not pattern:
        raise MicroSwarmSchemaError("Regex pattern must be a non-empty string", code="invalid_regex")
    if len(pattern) > MAX_REGEX_PATTERN_LEN:
        raise MicroSwarmSchemaError(
            f"Regex pattern exceeds MAX_REGEX_PATTERN_LEN={MAX_REGEX_PATTERN_LEN}",
            code="regex_too_long",
        )
    anchored = (pattern.startswith("^") and pattern.endswith("$")) or (
        pattern.startswith(r"\A") and pattern.endswith(r"\Z")
    )
    if not anchored:
        raise MicroSwarmSchemaError(
            f"Regex pattern must be anchored with ^...$ or \\A...\\Z: {pattern!r}",
            code="regex_unanchored",
        )
    if _NESTED_QUANTIFIER_RE.search(pattern):
        raise MicroSwarmSchemaError(
            f"Nested quantifier rejected (ReDoS risk): {pattern!r}",
            code="regex_redos_risk",
        )
    if _BACKREF_OR_LOOKAROUND_RE.search(pattern):
        raise MicroSwarmSchemaError(
            f"Backreference/lookaround rejected (ReDoS risk): {pattern!r}",
            code="regex_redos_risk",
        )
    try:
        parsed_ast = _re_parser.parse(pattern)
    except re.error as exc:
        raise MicroSwarmSchemaError(f"Invalid regex pattern: {exc}", code="invalid_regex") from exc

    # Reject ungrouped top-level alternation like `^foo|bar$` where start/end anchors bind only to one branch.
    if (
        len(parsed_ast) < 2
        or parsed_ast[0][0] != _re_parser.AT
        or parsed_ast[0][1] not in _START_ANCHOR_AVS
        or parsed_ast[-1][0] != _re_parser.AT
        or parsed_ast[-1][1] not in _END_ANCHOR_AVS
    ):
        raise MicroSwarmSchemaError(
            f"Regex pattern must anchor the entire expression (wrap alternations in ^(?:...)$): {pattern!r}",
            code="regex_unanchored",
        )

    _walk_regex_ast_for_redos(parsed_ast, pattern=pattern, inside_repeat=False)
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise MicroSwarmSchemaError(f"Invalid regex pattern: {exc}", code="invalid_regex") from exc


def validate_schema_definition(schema: Mapping[str, Any], *, _depth: int = 0) -> None:
    """Validate that a JSON schema is strict, bounded, and ReDoS-safe."""
    if _depth > MAX_SCHEMA_DEPTH:
        raise MicroSwarmSchemaError(
            f"Schema depth exceeds MAX_SCHEMA_DEPTH={MAX_SCHEMA_DEPTH}",
            code="schema_too_deep",
        )
    if not isinstance(schema, Mapping):
        raise MicroSwarmSchemaError("Schema must be a mapping", code="invalid_schema")
    stype = schema.get("type")
    if stype not in ("object", "array", "string", "number", "integer", "boolean", "null"):
        raise MicroSwarmSchemaError(f"Unsupported schema type {stype!r}", code="invalid_schema")
    if stype == "object":
        if schema.get("additionalProperties", True) is not False:
            raise MicroSwarmSchemaError(
                "Object schema must set additionalProperties: false",
                code="schema_not_strict",
            )
        props = schema.get("properties")
        if not isinstance(props, Mapping):
            raise MicroSwarmSchemaError("Object schema must define properties mapping", code="invalid_schema")
        req = schema.get("required")
        if not isinstance(req, (list, tuple)):
            raise MicroSwarmSchemaError("Object schema must define required list", code="invalid_schema")
        for key in req:
            if key not in props:
                raise MicroSwarmSchemaError(
                    f"Required key {key!r} missing from schema properties",
                    code="invalid_schema",
                )
        for sub in props.values():
            validate_schema_definition(sub, _depth=_depth + 1)
    elif stype == "array":
        items = schema.get("items")
        if not isinstance(items, Mapping):
            raise MicroSwarmSchemaError("Array schema must define items schema", code="invalid_schema")
        validate_schema_definition(items, _depth=_depth + 1)
    elif stype == "string" and "pattern" in schema:
        validate_safe_regex_pattern(str(schema["pattern"]))


def _validate_value_against_schema(
    value: Any,
    schema: Mapping[str, Any],
    path: str = "$",
    *,
    _depth: int = 0,
) -> list[str]:
    if _depth > MAX_SCHEMA_DEPTH:
        return [f"{path}: exceeded MAX_SCHEMA_DEPTH={MAX_SCHEMA_DEPTH}"]
    errors: list[str] = []
    stype = schema.get("type")
    if "enum" in schema:
        allowed = schema["enum"]
        if not isinstance(allowed, (list, tuple)) or value not in allowed:
            errors.append(f"{path}: value {value!r} not in enum")
            return errors

    if stype == "object":
        if not isinstance(value, dict):
            return [f"{path}: expected object"]
        props = schema.get("properties") or {}
        req = schema.get("required") or []
        for k in req:
            if k not in value:
                errors.append(f"{path}.{k}: missing required property")
        if schema.get("additionalProperties", True) is False:
            extra = sorted(k for k in value.keys() if k not in props)
            if extra:
                errors.append(f"{path}: unexpected additional properties {extra}")
        for k, sub in props.items():
            if k in value:
                errors.extend(_validate_value_against_schema(value[k], sub, f"{path}.{k}", _depth=_depth + 1))
        return errors

    if stype == "array":
        if not isinstance(value, list):
            return [f"{path}: expected array"]
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if isinstance(min_items, int) and len(value) < min_items:
            errors.append(f"{path}: array length {len(value)} < minItems {min_items}")
        if isinstance(max_items, int) and len(value) > max_items:
            errors.append(f"{path}: array length {len(value)} > maxItems {max_items}")
        item_schema = schema.get("items") or {}
        for idx, elem in enumerate(value):
            errors.extend(_validate_value_against_schema(elem, item_schema, f"{path}[{idx}]", _depth=_depth + 1))
        return errors

    if stype == "string":
        if not isinstance(value, str):
            return [f"{path}: expected string"]
        if len(value) > MAX_VALIDATION_TEXT_LEN:
            return [f"{path}: string length exceeds MAX_VALIDATION_TEXT_LEN={MAX_VALIDATION_TEXT_LEN}"]
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if isinstance(min_len, int) and len(value) < min_len:
            errors.append(f"{path}: string length {len(value)} < minLength {min_len}")
        if isinstance(max_len, int) and len(value) > max_len:
            errors.append(f"{path}: string length {len(value)} > maxLength {max_len}")
        if "pattern" in schema:
            compiled = validate_safe_regex_pattern(str(schema["pattern"]))
            if compiled.fullmatch(value) is None:
                errors.append(f"{path}: string does not match required pattern")
        return errors

    if stype == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return [f"{path}: expected integer"]
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")
        return errors

    if stype == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            return [f"{path}: expected finite number"]
        fval = float(value)
        if "minimum" in schema and fval < float(schema["minimum"]):
            errors.append(f"{path}: {fval} < minimum {schema['minimum']}")
        if "maximum" in schema and fval > float(schema["maximum"]):
            errors.append(f"{path}: {fval} > maximum {schema['maximum']}")
        return errors

    if stype == "boolean":
        return [] if isinstance(value, bool) else [f"{path}: expected boolean"]

    if stype == "null":
        return [] if value is None else [f"{path}: expected null"]

    return [f"{path}: unsupported schema type {stype!r}"]


def validate_structured_output(
    raw_text: str,
    schema: Mapping[str, Any],
    *,
    finish_reason: str = "",
    truncated: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    """Fail-loud parser & strict schema validator for micro-swarm completions."""
    norm_finish = str(finish_reason or "").strip().lower()
    if truncated or norm_finish in TRUNCATED_FINISH_REASONS:
        raise MicroSwarmTruncationError(
            f"Micro-swarm completion truncated (finish_reason={norm_finish or 'truncated'})",
            code="truncated_max_tokens",
        )
    validate_schema_definition(schema)
    text = str(raw_text or "").strip()
    if not text:
        raise MicroSwarmSchemaError("Empty completion cannot satisfy JSON schema", code="empty_output")
    if len(text) > MAX_VALIDATION_TEXT_LEN:
        raise MicroSwarmSchemaError(
            f"Completion exceeds MAX_VALIDATION_TEXT_LEN={MAX_VALIDATION_TEXT_LEN}",
            code="output_too_large",
        )
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise MicroSwarmSchemaError(f"Invalid JSON completion: {exc.msg}", code="invalid_json") from exc
    if not isinstance(parsed, dict):
        raise MicroSwarmSchemaError("Completion root must be a JSON object", code="invalid_json_root")
    errs = _validate_value_against_schema(parsed, schema)
    if errs:
        raise MicroSwarmSchemaError(
            f"Schema validation failed: {'; '.join(errs[:5])}",
            code="schema_validation_failed",
        )
    return parsed, errs


def resolve_primitive_schema(
    primitive: str,
    custom_schema: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any], str]:
    """Resolve built-in primitive name -> ``(primitive_id, strict_schema, default_prefix)``."""
    prim = str(primitive or "").strip().lower()
    if prim not in PRIMITIVE_SCHEMAS:
        raise MicroSwarmError(
            f"Unknown micro-swarm primitive {primitive!r}; expected one of {', '.join(PRIMITIVE_NAMES)}",
            code="invalid_primitive",
        )
    if custom_schema is not None:
        validate_schema_definition(custom_schema)
        return prim, dict(custom_schema), DEFAULT_SYSTEM_PREFIXES[prim]
    return prim, dict(PRIMITIVE_SCHEMAS[prim]), DEFAULT_SYSTEM_PREFIXES[prim]


# ---------------------------------------------------------------------------
# Calibrated Decisions SPI Helpers (Closed-Ended Primitives Only)
# ---------------------------------------------------------------------------


def is_closed_ended_decision_primitive(primitive: str) -> bool:
    """Return True iff ``primitive`` may dispatch via ``cns_decisions.DecisionsEngine``.

    ``red_team`` is strictly generative (free-text findings) and always returns False.
    """
    return str(primitive or "").strip().lower() in CLOSED_ENDED_DECISION_PRIMITIVES


def _normalize_ensemble_options(
    decision_options: Mapping[str, str] | Sequence[str] | None = None,
) -> dict[str, str]:
    if decision_options is None:
        return dict(DEFAULT_ENSEMBLE_OPTIONS)
    out: dict[str, str] = {}
    if isinstance(decision_options, Mapping):
        for k, v in decision_options.items():
            key = str(k or "").strip()
            if not _SAFE_VOTE_KEY_RE.fullmatch(key):
                raise MicroSwarmSchemaError(
                    f"Invalid ensemble option key {key!r}; must match ^[A-Za-z0-9._-]{{1,64}}$",
                    code="invalid_decision_option",
                )
            out[key] = str(v or key).strip() or key
    elif isinstance(decision_options, Sequence) and not isinstance(decision_options, (str, bytes)):
        for raw in decision_options:
            key = str(raw or "").strip()
            if not _SAFE_VOTE_KEY_RE.fullmatch(key):
                raise MicroSwarmSchemaError(
                    f"Invalid ensemble option key {key!r}; must match ^[A-Za-z0-9._-]{{1,64}}$",
                    code="invalid_decision_option",
                )
            out[key] = key
    else:
        raise MicroSwarmSchemaError(
            "decision_options must be a mapping or sequence of option names",
            code="invalid_decision_option",
        )
    if len(out) < cns_decisions.DECISION_MIN_OPTIONS or len(out) > cns_decisions.DECISION_MAX_OPTIONS:
        raise MicroSwarmSchemaError(
            f"ensemble options count must be in "
            f"[{cns_decisions.DECISION_MIN_OPTIONS}, {cns_decisions.DECISION_MAX_OPTIONS}]",
            code="invalid_decision_option",
        )
    return out


def build_decision_questions_for_primitive(
    primitive: str,
    *,
    decision_options: Mapping[str, str] | Sequence[str] | None = None,
    rubric_criteria: Sequence[str] | None = None,
) -> list[cns_decisions.DecisionQuestion]:
    """Build typed, developer-owned calibrated questions for a closed-ended primitive.

    Raises ``MicroSwarmError(code="primitive_generative_only")`` for ``red_team``
    so free-text security review findings remain strictly generative.
    """
    prim = str(primitive or "").strip().lower()
    if prim not in PRIMITIVE_SCHEMAS:
        raise MicroSwarmError(
            f"Unknown micro-swarm primitive {primitive!r}; expected one of {', '.join(PRIMITIVE_NAMES)}",
            code="invalid_primitive",
        )
    if prim not in CLOSED_ENDED_DECISION_PRIMITIVES:
        raise MicroSwarmError(
            f"Primitive {prim!r} is strictly generative (free-text findings) and cannot dispatch via DecisionsEngine",
            code="primitive_generative_only",
        )

    if prim == "triage":
        return [
            cns_decisions.ChoiceQuestion(
                id="label",
                instructions="Classify the priority or routing label for this item.",
                criteria={
                    "p0": "Critical urgent issue requiring immediate attention.",
                    "p1": "High priority issue needing prompt attention.",
                    "p2": "Normal priority work item.",
                    "p3": "Low priority or minor item.",
                    "skip": "No action needed; safe to skip.",
                    "needs_human": "Ambiguous or policy-sensitive item requiring human review.",
                },
            ),
            cns_decisions.NoulQuestion(
                id="needs_human",
                instructions="Does this item require human judgment or escalation?",
            ),
        ]

    if prim == "screen":
        return [
            cns_decisions.ChoiceQuestion(
                id="verdict",
                instructions="Screen this item and select the most accurate verdict.",
                criteria={
                    "pass": "Meets screening criteria and should advance.",
                    "reject": "Fails screening criteria and should be rejected.",
                    "uncertain": "Borderline or insufficient evidence; hold for review.",
                },
            ),
            cns_decisions.ScoreQuestion(
                id="score",
                instructions="Rate the item strength on the ordered screening scale.",
                criteria=(
                    "0 - clearly invalid or irrelevant",
                    "1 - weak signal with major gaps",
                    "2 - borderline or mixed evidence",
                    "3 - plausible and mostly sound",
                    "4 - strong and well-supported",
                ),
            ),
        ]

    if prim == "rubric_judge":
        questions: list[cns_decisions.DecisionQuestion] = [
            cns_decisions.ChoiceQuestion(
                id="verdict",
                instructions="Select the overall rubric verdict for this item.",
                criteria={
                    "strong_accept": "Exceeds rubric bar with strong evidence.",
                    "accept": "Meets rubric bar satisfactorily.",
                    "borderline": "Partially meets rubric bar; needs review.",
                    "reject": "Does not meet rubric bar.",
                },
            ),
            cns_decisions.ScoreQuestion(
                id="score",
                instructions="Score overall rubric quality on the ordered 0 to 5 scale.",
                criteria=(
                    "0 - fails core requirements",
                    "1 - severe deficiencies",
                    "2 - below bar with notable gaps",
                    "3 - borderline or mixed quality",
                    "4 - solid and meets expectations",
                    "5 - exemplary and exceeds expectations",
                ),
            ),
        ]
        if rubric_criteria:
            for idx, raw_crit in enumerate(list(rubric_criteria)[:16]):
                crit_label = str(raw_crit or "").strip()[:120]
                if crit_label:
                    questions.append(
                        cns_decisions.NoulQuestion(
                            id=f"criterion_{idx}",
                            instructions=f"Does the item satisfy rubric criterion {idx + 1}?",
                        )
                    )
        return questions

    if prim == "ensemble":
        opts = _normalize_ensemble_options(decision_options)
        return [
            cns_decisions.ChoiceQuestion(
                id="vote",
                instructions="Select the best-supported ensemble vote option.",
                criteria=opts,
            ),
            cns_decisions.NoulQuestion(
                id="evidence_sufficient",
                instructions="Is the provided context sufficient to cast an informed vote?",
            ),
        ]

    # duel_par
    return [
        cns_decisions.ChoiceQuestion(
            id="verdict",
            instructions="Evaluate whether the benchmark task is solved, partial, or unsolved.",
            criteria={
                "solved": "All task requirements are fully satisfied.",
                "partial": "Meaningful progress made, but incomplete.",
                "unsolved": "Requirements are not satisfied.",
            },
        ),
        cns_decisions.ScoreQuestion(
            id="score",
            instructions="Rate task completion on the ordered 0 to 3 scale.",
            criteria=(
                "0 - unsolved",
                "1 - minimal or partial progress",
                "2 - mostly solved with minor gaps",
                "3 - fully solved",
            ),
        ),
    ]


def _clamp_unit_score(raw_score: float, level_count: int) -> float:
    denom = max(1, int(level_count) - 1)
    return round(max(0.0, min(1.0, float(raw_score) / float(denom))), 6)


def _map_decision_answers_to_output(
    primitive: str,
    dec_res: cns_decisions.DecisionResult,
    *,
    questions: Sequence[cns_decisions.DecisionQuestion],
    rubric_criteria: Sequence[str] | None = None,
) -> tuple[dict[str, Any] | None, str, float, bool, str]:
    """Map calibrated ``DecisionResult`` answers to strict primitive schema + gate band.

    Returns ``(parsed_obj_or_none, band, confidence, valid, error_msg)``.
    Zero fabricated reasoning prose: summary/rationale carry provenance tags only.
    """
    if not dec_res.ok:
        return None, "abstain", 0.0, False, dec_res.error or dec_res.status or "decision_engine_failed"

    answers = dec_res.answers
    q_by_id = {q.id: q for q in questions}
    prov_tag = f"calibrated_decision:{dec_res.provider}/{dec_res.model}"[:500]
    parsed: dict[str, Any]
    band = "abstain"
    conf = 0.0

    if primitive == "triage":
        lbl_ans = answers.get("label")
        nh_ans = answers.get("needs_human")
        if not isinstance(lbl_ans, cns_decisions.ChoiceAnswer):
            return None, "abstain", 0.0, False, "missing_triage_label_answer"
        label = lbl_ans.choice
        conf = float(lbl_ans.confidence)
        needs_human_prob = float(nh_ans.noul) if isinstance(nh_ans, cns_decisions.NoulAnswer) else 0.0
        if isinstance(nh_ans, cns_decisions.NoulAnswer):
            conf = min(conf, float(nh_ans.confidence))
        if label == "needs_human" or needs_human_prob >= 0.5:
            band = "hold"
        elif label in ("p0", "p1"):
            band = "reject"
        elif label in ("p2", "p3", "skip"):
            band = "pass"
        else:
            band = "abstain"
        parsed = {
            "label": label,
            "confidence": round(max(0.0, min(1.0, float(lbl_ans.confidence))), 6),
            "rationale": prov_tag,
        }

    elif primitive == "screen":
        v_ans = answers.get("verdict")
        s_ans = answers.get("score")
        if not isinstance(v_ans, cns_decisions.ChoiceAnswer) or not isinstance(s_ans, cns_decisions.ScoreAnswer):
            return None, "abstain", 0.0, False, "missing_screen_answers"
        s_q = q_by_id.get("score")
        levels = len(s_q.criteria) if isinstance(s_q, cns_decisions.ScoreQuestion) else 5
        unit_score = _clamp_unit_score(s_ans.score, levels)
        conf = min(float(v_ans.confidence), float(s_ans.confidence))
        if v_ans.choice == "pass":
            band = "pass"
        elif v_ans.choice == "reject":
            band = "reject"
        elif v_ans.choice == "uncertain":
            band = "hold"
        else:
            band = "abstain"
        parsed = {
            "verdict": v_ans.choice,
            "score": unit_score,
            "reason": prov_tag,
        }

    elif primitive == "rubric_judge":
        v_ans = answers.get("verdict")
        s_ans = answers.get("score")
        if not isinstance(v_ans, cns_decisions.ChoiceAnswer) or not isinstance(s_ans, cns_decisions.ScoreAnswer):
            return None, "abstain", 0.0, False, "missing_rubric_answers"
        s_q = q_by_id.get("score")
        levels = len(s_q.criteria) if isinstance(s_q, cns_decisions.ScoreQuestion) else 6
        scaled_score = round(_clamp_unit_score(s_ans.score, levels) * 10.0, 4)
        conf = min(float(v_ans.confidence), float(s_ans.confidence))
        criteria_met: list[str] = []
        if rubric_criteria:
            for idx, raw_crit in enumerate(list(rubric_criteria)[:16]):
                crit_label = str(raw_crit or "").strip()[:120]
                if not crit_label:
                    continue
                c_ans = answers.get(f"criterion_{idx}")
                if isinstance(c_ans, cns_decisions.NoulAnswer) and c_ans.noul >= 0.5:
                    criteria_met.append(crit_label)
        if v_ans.choice in ("strong_accept", "accept"):
            band = "pass"
        elif v_ans.choice == "borderline":
            band = "hold"
        elif v_ans.choice == "reject":
            band = "reject"
        else:
            band = "abstain"
        parsed = {
            "score": scaled_score,
            "verdict": v_ans.choice,
            "criteria_met": criteria_met,
            "rationale": prov_tag,
        }

    elif primitive == "ensemble":
        vote_ans = answers.get("vote")
        ev_ans = answers.get("evidence_sufficient")
        if not isinstance(vote_ans, cns_decisions.ChoiceAnswer):
            return None, "abstain", 0.0, False, "missing_ensemble_vote_answer"
        conf = float(vote_ans.confidence)
        ev_ok = True
        if isinstance(ev_ans, cns_decisions.NoulAnswer):
            conf = min(conf, float(ev_ans.confidence))
            ev_ok = ev_ans.noul >= 0.5
        if not ev_ok:
            band = "abstain"
        elif vote_ans.choice == "reject":
            band = "reject"
        elif vote_ans.choice == "abstain":
            band = "hold"
        else:
            band = "pass"
        parsed = {
            "vote": vote_ans.choice,
            "confidence": round(max(0.0, min(1.0, float(vote_ans.confidence))), 6),
            "summary": prov_tag,
        }

    elif primitive == "duel_par":
        v_ans = answers.get("verdict")
        s_ans = answers.get("score")
        if not isinstance(v_ans, cns_decisions.ChoiceAnswer) or not isinstance(s_ans, cns_decisions.ScoreAnswer):
            return None, "abstain", 0.0, False, "missing_duel_par_answers"
        s_q = q_by_id.get("score")
        levels = len(s_q.criteria) if isinstance(s_q, cns_decisions.ScoreQuestion) else 4
        unit_score = _clamp_unit_score(s_ans.score, levels)
        conf = min(float(v_ans.confidence), float(s_ans.confidence))
        if v_ans.choice == "solved":
            band = "pass"
        elif v_ans.choice == "partial":
            band = "hold"
        elif v_ans.choice == "unsolved":
            band = "reject"
        else:
            band = "abstain"
        parsed = {
            "verdict": v_ans.choice,
            "score": unit_score,
            "summary": prov_tag,
        }
    else:
        return None, "abstain", 0.0, False, f"unsupported_decision_primitive:{primitive}"

    errs = _validate_value_against_schema(parsed, PRIMITIVE_SCHEMAS[primitive])
    if errs:
        return None, "abstain", 0.0, False, f"schema_validation_failed:{';'.join(errs[:3])}"
    return parsed, band, max(0.0, min(1.0, conf)), True, ""


def _is_decision_engine_loopback(engine: Any) -> bool:
    if engine is None:
        return True
    return cns_decisions.is_loopback_engine(engine)


def _resolve_decision_input_rate_per_1m(
    *,
    model: str = "",
    repo_root: Path | str | None = None,
) -> tuple[float, str]:
    clean_model = str(model or cns_decisions.DEFAULT_DECISION_MODEL).strip()
    try:
        priced = cns_finops.resolve_model_pricing(
            model=clean_model,
            tool="gemini",
            repo_root=repo_root,
        )
        rates = priced.get("rates") if isinstance(priced, Mapping) else None
        if priced.get("priced") and isinstance(rates, Mapping):
            raw_in = rates.get("input_per_1m")
            if raw_in is not None and math.isfinite(float(raw_in)) and float(raw_in) >= 0.0:
                return float(raw_in), "finops_pricing"
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("cns_finops decision pricing lookup failed (%s); falling back", type(exc).__name__)
    _LOGGER.warning(
        "Using DECISION_INPUT_PER_1M_FALLBACK for decision micro-reserve estimation (model=%r)",
        clean_model,
    )
    return float(cns_decisions.DECISION_INPUT_PER_1M_FALLBACK), "default_fallback"


# ---------------------------------------------------------------------------
# PRIV-06 Remote GPU Egress Clamping & Credential/Enclave URI Scrubbing
# ---------------------------------------------------------------------------


def scrub_prompt_sensitive_data(text: str | None) -> tuple[str, int]:
    """Unconditionally strip raw credentials and concrete enclave URIs from prompt text."""
    if not text:
        return "", 0
    cleaned = str(text)
    cleaned, secret_hits = cns_secret_patterns.redact_secret_tokens(cleaned, replacement="[REDACTED]")
    cleaned, replica_hits = cns_secret_patterns.redact_replica_secrets_with_count(cleaned)
    cleaned, enc_hits = _ENCLAVE_URI_RE.subn("[REDACTED_ENCLAVE_URI]", cleaned)
    return cleaned, int(secret_hits) + int(replica_hits) + int(enc_hits)


def _is_replica_loopback(replica: cns_replica_router.ReplicaSpec | None) -> bool:
    if replica is None:
        return True
    if replica.provider == "local" and not str(replica.base_url or "").strip():
        return True
    egress_ok, lan_ok, reason = cns_replica_router.validate_replica_endpoint_offline(replica)
    return bool(egress_ok and lan_ok and reason in ("loopback_ok", "builtin_local"))


def clamp_prompt_for_egress(
    prompt: str,
    *,
    system_prefix: str = "",
    scope_id: str = "public",
    is_remote: bool = False,
    owner_authorized_remote_private: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Enforce ``PRIV-06`` remote egress clamping and unconditional secret/enclave-URI stripping."""
    norm_scope = str(scope_id or "public").strip().lower() or "public"
    if not _SAFE_SCOPE_ID_RE.fullmatch(norm_scope):
        norm_scope = "local_private"

    effective_viewer = viewer
    scope_allowed = True
    denial_reason = ""

    if is_remote:
        if not owner_authorized_remote_private:
            effective_viewer = cns_storage.ViewerContext.public_only(viewer_id="micro_swarm_remote_egress")
            if norm_scope != "public":
                scope_allowed = False
                denial_reason = f"remote_endpoint_blocks_scope({norm_scope})"
            elif viewer is not None and not viewer.can_see("public"):
                scope_allowed = False
                denial_reason = "viewer_cannot_read_public"
    elif effective_viewer is None:
        effective_viewer = cns_storage.ViewerContext.local_cli()

    clean_prompt, p_redactions = scrub_prompt_sensitive_data(prompt)
    clean_prefix, s_redactions = scrub_prompt_sensitive_data(system_prefix)
    if len(clean_prompt) > MAX_PROMPT_CHARS_FALLBACK:
        clean_prompt = clean_prompt[:MAX_PROMPT_CHARS_FALLBACK]

    return {
        "scope_allowed": scope_allowed,
        "denial_reason": denial_reason,
        "effective_scope_id": norm_scope,
        "effective_viewer": effective_viewer,
        "sanitized_prompt": clean_prompt,
        "sanitized_system_prefix": clean_prefix,
        "redaction_count": p_redactions + s_redactions,
    }


# ---------------------------------------------------------------------------
# Caps Resolution, Prefix-Grouped Batching & $0 Dry-Run Cost Estimator
# ---------------------------------------------------------------------------


def resolve_micro_swarm_caps(
    repo_root: Path | str | None = None,
    overrides: MicroSwarmCaps | Mapping[str, Any] | None = None,
    *,
    is_remote: bool = False,
) -> tuple[MicroSwarmCaps, list[str]]:
    """Resolve burst caps from central config + overrides, clamping hard ceilings."""
    cfg_vals: dict[str, Any] = {}
    if repo_root is not None:
        try:
            eff_cfg = cns_llm_router.load_effective_models_config(Path(repo_root), surface="micro_swarm")
            raw_caps = eff_cfg.get("caps") if isinstance(eff_cfg, Mapping) else {}
            if isinstance(raw_caps, Mapping):
                cfg_vals.update(raw_caps)
                ms_sub = raw_caps.get("micro_swarm")
                if isinstance(ms_sub, Mapping):
                    cfg_vals.update(ms_sub)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("micro_swarm caps config fallback used: %s", type(exc).__name__)

    ov_dict: dict[str, Any] = {}
    if isinstance(overrides, MicroSwarmCaps):
        ov_dict = {
            "max_agents": overrides.max_agents,
            "max_calls": overrides.max_calls,
            "max_output_tokens_per_call": overrides.max_output_tokens_per_call,
            "max_total_tokens": overrides.max_total_tokens,
            "max_concurrency": overrides.max_concurrency,
            "wall_timeout_seconds": overrides.wall_timeout_seconds,
            "max_usd_per_burst": overrides.max_usd_per_burst,
            "allow_remote_over_512": overrides.allow_remote_over_512,
        }
    elif isinstance(overrides, Mapping):
        ov_dict = dict(overrides)

    def _pick(key: str, fallback: Any) -> Any:
        if key in ov_dict and ov_dict[key] is not None:
            return ov_dict[key]
        if key in cfg_vals and cfg_vals[key] is not None:
            return cfg_vals[key]
        return fallback

    errors: list[str] = []
    allow_remote_over = bool(_pick("allow_remote_over_512", False))
    try:
        max_agents = int(_pick("max_agents", MAX_AGENTS_FALLBACK))
        max_calls = int(_pick("max_calls", MAX_CALLS_FALLBACK))
        max_out = int(_pick("max_output_tokens_per_call", MAX_OUTPUT_TOKENS_PER_CALL_FALLBACK))
        max_total = int(_pick("max_total_tokens", MAX_TOTAL_TOKENS_FALLBACK))
        max_conc = int(_pick("max_concurrency", MAX_CONCURRENCY_FALLBACK))
        wall_timeout = float(_pick("wall_timeout_seconds", WALL_TIMEOUT_SECONDS_FALLBACK))
        max_usd = float(_pick("max_usd_per_burst", MAX_USD_PER_BURST_FALLBACK))
    except (TypeError, ValueError):
        return MicroSwarmCaps(), ["invalid_numeric_cap"]

    agent_ceiling = HARD_MAX_AGENTS_LOOPBACK if (not is_remote or allow_remote_over) else HARD_MAX_AGENTS_REMOTE
    if max_agents < 1 or max_agents > agent_ceiling:
        errors.append(f"max_agents({max_agents}) outside 1..{agent_ceiling}")
    if max_calls < 1 or max_calls > HARD_MAX_CALLS:
        errors.append(f"max_calls({max_calls}) outside 1..{HARD_MAX_CALLS}")
    if max_out < 1 or max_out > HARD_MAX_OUTPUT_TOKENS_PER_CALL:
        errors.append(f"max_output_tokens_per_call({max_out}) outside 1..{HARD_MAX_OUTPUT_TOKENS_PER_CALL}")
    if max_total < 1:
        errors.append(f"max_total_tokens({max_total}) must be >= 1")
    if max_conc < 1 or max_conc > HARD_MAX_CONCURRENCY:
        errors.append(f"max_concurrency({max_conc}) outside 1..{HARD_MAX_CONCURRENCY}")
    if not math.isfinite(wall_timeout) or wall_timeout <= 0.0 or wall_timeout > HARD_MAX_WALL_TIMEOUT_SECONDS:
        errors.append(f"wall_timeout_seconds({wall_timeout}) outside (0, {HARD_MAX_WALL_TIMEOUT_SECONDS}]")
    if not math.isfinite(max_usd) or max_usd < 0.0:
        errors.append(f"max_usd_per_burst({max_usd}) must be finite and >= 0")

    caps = MicroSwarmCaps(
        max_agents=max(1, min(agent_ceiling, max_agents)),
        max_calls=max(1, min(HARD_MAX_CALLS, max_calls)),
        max_output_tokens_per_call=max(1, min(HARD_MAX_OUTPUT_TOKENS_PER_CALL, max_out)),
        max_total_tokens=max(1, max_total),
        max_concurrency=max(1, min(HARD_MAX_CONCURRENCY, max_conc)),
        wall_timeout_seconds=max(0.1, min(HARD_MAX_WALL_TIMEOUT_SECONDS, wall_timeout)),
        max_usd_per_burst=max(0.0, max_usd) if math.isfinite(max_usd) else 0.0,
        allow_remote_over_512=allow_remote_over,
    )
    return caps, errors


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(math.ceil(len(text) / EST_INPUT_CHARS_PER_TOKEN_FALLBACK)))


def _prefix_hash(prefix: str) -> str:
    return hashlib.sha256(str(prefix or "").encode("utf-8")).hexdigest()[:16]


def group_items_for_kv_cache(
    items: Sequence[MicroSwarmItem],
    *,
    default_system_prefix: str = "",
    replica_router: cns_replica_router.ReplicaPoolRouter | None = None,
    repo_id: str = "",
    model_id: str = "",
    egress_policy: str = "standard",
) -> list[tuple[tuple[str, str], list[tuple[int, MicroSwarmItem, str, bool, bool]]]]:
    """Group items by ``(shared_system_prefix_hash, replica_id)`` for KV prefix-cache reuse."""
    buckets: dict[tuple[str, str], list[tuple[int, MicroSwarmItem, str, bool, bool]]] = {}
    for idx, item in enumerate(items):
        eff_prefix = item.system_prefix or default_system_prefix
        p_hash = _prefix_hash(eff_prefix)
        rep_id = "default"
        aff_hit = True
        failover = False
        if replica_router is not None and replica_router.replicas:
            dec = replica_router.route(
                scope_id=item.scope_id or "public",
                repo_id=repo_id,
                affinity_key=item.affinity_key or item.agent_id,
                model_id=item.model_id or model_id,
                egress_policy=egress_policy,
                acquire_slot=False,
            )
            if dec.ok and dec.replica_id:
                rep_id = dec.replica_id
                aff_hit = dec.affinity_hit
                failover = dec.failover
            else:
                rep_id = dec.primary_replica_id or "denied"
                aff_hit = False
                failover = False
        bkey = (p_hash, rep_id)
        buckets.setdefault(bkey, []).append((idx, item, rep_id, aff_hit, failover))
    return sorted(buckets.items(), key=lambda pair: pair[0])


def _resolve_paid_rates_per_1k(
    *,
    is_paid: bool,
    cost_per_1k_input_usd: float | None = None,
    cost_per_1k_output_usd: float | None = None,
    model: str = "",
    provider: str = "",
    repo_root: Path | str | None = None,
) -> tuple[float, float, str]:
    """Resolve paid per-1k token USD rates via explicit override, ``cns_finops``, or logged ``*_FALLBACK``."""
    if not is_paid:
        return 0.0, 0.0, "zero_cost"
    if cost_per_1k_input_usd is not None and cost_per_1k_output_usd is not None:
        return float(cost_per_1k_input_usd), float(cost_per_1k_output_usd), "explicit"

    finops_in: float | None = None
    finops_out: float | None = None
    clean_model = str(model or "").strip()
    clean_prov = str(provider or "").strip().lower()
    if clean_model or clean_prov:
        try:
            priced = cns_finops.resolve_model_pricing(
                model=clean_model,
                tool=clean_prov,
                repo_root=repo_root,
            )
            rates = priced.get("rates") if isinstance(priced, Mapping) else None
            if priced.get("priced") and isinstance(rates, Mapping):
                raw_in_1m = rates.get("input_per_1m")
                raw_out_1m = rates.get("output_per_1m")
                if raw_in_1m is not None and raw_out_1m is not None:
                    val_in = float(raw_in_1m) / 1000.0
                    val_out = float(raw_out_1m) / 1000.0
                    if math.isfinite(val_in) and math.isfinite(val_out) and (val_in > 0.0 or val_out > 0.0):
                        finops_in = val_in
                        finops_out = val_out
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("cns_finops.resolve_model_pricing failed (%s); falling back", type(exc).__name__)

    used_fallback = False
    if cost_per_1k_input_usd is not None:
        in_rate = float(cost_per_1k_input_usd)
    elif finops_in is not None:
        in_rate = finops_in
    else:
        in_rate = DEFAULT_PAID_INPUT_USD_PER_1K_FALLBACK
        used_fallback = True

    if cost_per_1k_output_usd is not None:
        out_rate = float(cost_per_1k_output_usd)
    elif finops_out is not None:
        out_rate = finops_out
    else:
        out_rate = DEFAULT_PAID_OUTPUT_USD_PER_1K_FALLBACK
        used_fallback = True

    if used_fallback:
        _LOGGER.warning(
            "Using DEFAULT_PAID_INPUT_USD_PER_1K_FALLBACK / DEFAULT_PAID_OUTPUT_USD_PER_1K_FALLBACK "
            "for micro-swarm cost estimation (model=%r, provider=%r)",
            clean_model,
            clean_prov,
        )
        return in_rate, out_rate, "default_fallback"
    return in_rate, out_rate, "finops_pricing"


def _empty_historical_estimate(
    primitive: str,
    est_input_tokens: int,
) -> dict[str, Any]:
    return {
        "available": False,
        "primitive": primitive,
        "sample_runs": 0,
        "sample_items": 0,
        "avg_output_tokens_per_item": None,
        "estimated_input_tokens": est_input_tokens,
        "estimated_output_tokens": None,
        "estimated_total_tokens": None,
        "estimated_cost_usd": None,
    }


def _load_historical_output_stats(
    repo_root: Path | str,
    *,
    primitive: str,
    viewer: cns_storage.ViewerContext | None = None,
) -> tuple[int, int, float | None]:
    """Return ``(sample_runs, sample_items, weighted_avg_out_tokens_per_item)`` via ``GitPlainStore``.

    Enforces viewer clearance with zero existence oracle: callers lacking
    ``SCOPE_LOCAL_PRIVATE`` or clearance for a row's ``scope_id`` receive
    ``(0, 0, None)``.
    """
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    if not eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        return 0, 0, None
    try:
        root = Path(repo_root).expanduser().resolve()
        store = cns_storage_git.GitPlainStore(root)
        ref = cns_storage.ObjRef(
            backend=cns_storage.DEFAULT_BACKEND,
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key=RUN_SUMMARY_LOG_REL_KEY,
        )
        res = store.read(ref, viewer=eff_viewer)
    except Exception:  # noqa: BLE001
        return 0, 0, None
    if isinstance(res, cns_storage.Locked):
        return 0, 0, None
    raw_text = (
        res.content.decode("utf-8", errors="replace")
        if isinstance(res.content, (bytes, bytearray))
        else str(res.content)
    )
    sample_runs = 0
    total_completed_items = 0
    total_out_tokens = 0
    for line in raw_text.splitlines():
        clean = line.strip()
        if not clean:
            continue
        try:
            obj = json.loads(clean)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        run_scope = (
            str(obj.get("scope_id") or cns_storage.SCOPE_LOCAL_PRIVATE).strip()
            or cns_storage.SCOPE_LOCAL_PRIVATE
        )
        if not eff_viewer.can_see(run_scope):
            continue
        if str(obj.get("mode") or "").strip().lower() != "execute":
            continue
        if str(obj.get("primitive") or "").strip().lower() != primitive:
            continue
        raw_out_tok = obj.get("total_output_tokens")
        raw_succeeded = obj.get("succeeded")
        raw_truncated = obj.get("truncated")
        if any(isinstance(v, bool) for v in (raw_out_tok, raw_succeeded, raw_truncated)):
            continue
        try:
            out_tok = int(raw_out_tok or 0)
            succeeded = int(raw_succeeded or 0)
            truncated = int(raw_truncated or 0)
        except (TypeError, ValueError):
            continue
        completed_items = succeeded + truncated
        if out_tok <= 0 or completed_items <= 0:
            continue
        sample_runs += 1
        total_completed_items += completed_items
        total_out_tokens += out_tok
    if sample_runs == 0 or total_completed_items <= 0 or total_out_tokens <= 0:
        return 0, 0, None
    return sample_runs, total_completed_items, (total_out_tokens / total_completed_items)


def estimate_micro_swarm_cost(
    primitive: str,
    items: Sequence[MicroSwarmItem | Mapping[str, Any]],
    *,
    system_prefix: str = "",
    caps: MicroSwarmCaps | Mapping[str, Any] | None = None,
    is_paid: bool = False,
    cost_per_1k_input_usd: float | None = None,
    cost_per_1k_output_usd: float | None = None,
    model: str = "",
    provider: str = "",
    repo_root: Path | str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    historical_avg_output_tokens_per_item: float | None = None,
    use_decisions: bool = False,
    decision_options: Mapping[str, str] | Sequence[str] | None = None,
    rubric_criteria: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Pure ``$0`` local dry-run cost estimator (zero network calls)."""
    prim_id, _schema, def_prefix = resolve_primitive_schema(primitive)
    norm_items = _normalize_items(items, default_prefix=(system_prefix or def_prefix))
    eff_caps, cap_errs = resolve_micro_swarm_caps(overrides=caps)

    if use_decisions:
        dec_questions = build_decision_questions_for_primitive(
            prim_id,
            decision_options=decision_options,
            rubric_criteria=rubric_criteria,
        )
        eff_model = str(model or cns_decisions.DEFAULT_DECISION_MODEL).strip()
        if is_paid:
            if cost_per_1k_input_usd is not None:
                in_per_1m = float(cost_per_1k_input_usd) * 1000.0
                pricing_source = "explicit"
            else:
                in_per_1m, pricing_source = _resolve_decision_input_rate_per_1m(
                    model=eff_model,
                    repo_root=repo_root,
                )
        else:
            in_per_1m = 0.0
            pricing_source = "zero_cost"

        est_input_tokens = 0
        est_cost_usd = 0.0
        dec_cap_errs = list(cap_errs)
        for item in norm_items:
            payload_bytes = (item.system_prefix + "\n" + item.prompt).encode("utf-8")
            try:
                reserve = cns_decisions.compute_decision_micro_reserve(
                    payload_bytes,
                    len(dec_questions),
                    input_per_1m=in_per_1m if is_paid else cns_decisions.DECISION_INPUT_PER_1M_FALLBACK,
                )
                est_input_tokens += int(reserve["est_input_tokens"])
                if is_paid:
                    est_cost_usd += float(reserve["reserve_usd"])
            except cns_decisions.DecisionInputTooLargeError as exc:
                dec_cap_errs.append(f"decision_input_too_large({item.agent_id}):{exc}")

        est_cost_usd = round(est_cost_usd, 8) if is_paid else 0.0
        historical_estimate = _empty_historical_estimate(prim_id, est_input_tokens)
        worst_case_estimate: dict[str, Any] = {
            "output_tokens_per_item": 0,
            "estimated_input_tokens": est_input_tokens,
            "estimated_output_tokens": 0,
            "estimated_total_tokens": est_input_tokens,
            "estimated_cost_usd": est_cost_usd,
        }
        within_caps = (
            len(dec_cap_errs) == 0
            and len(norm_items) <= eff_caps.max_agents
            and len(norm_items) <= eff_caps.max_calls
            and est_input_tokens <= eff_caps.max_total_tokens
            and est_cost_usd <= eff_caps.max_usd_per_burst + 1e-12
        )
        return {
            "primitive": prim_id,
            "dispatch_backend": "decisions",
            "item_count": len(norm_items),
            "question_count": len(dec_questions),
            "unique_prefixes": len({_prefix_hash(i.system_prefix) for i in norm_items}),
            "estimated_input_tokens": est_input_tokens,
            "estimated_output_tokens": 0,
            "estimated_total_tokens": est_input_tokens,
            "estimated_prefix_cache_savings_tokens": 0,
            "estimated_cost_usd": est_cost_usd,
            "estimated_historical_output_tokens": None,
            "estimated_historical_cost_usd": None,
            "historical_sample_count": 0,
            "worst_case_estimate": worst_case_estimate,
            "historical_estimate": historical_estimate,
            "pricing_source": pricing_source,
            "is_paid": bool(is_paid),
            "within_caps": within_caps,
            "cap_errors": dec_cap_errs,
            "max_usd_per_burst": eff_caps.max_usd_per_burst,
            "max_total_tokens": eff_caps.max_total_tokens,
            "max_agents": eff_caps.max_agents,
            "max_calls": eff_caps.max_calls,
            "max_concurrency": eff_caps.max_concurrency,
            "wall_timeout_seconds": eff_caps.wall_timeout_seconds,
        }

    seen_prefix_tokens: dict[str, int] = {}
    est_input_tokens = 0
    est_prefix_saved_tokens = 0
    for item in norm_items:
        p_hash = _prefix_hash(item.system_prefix)
        p_tok = _estimate_tokens(item.system_prefix)
        u_tok = _estimate_tokens(item.prompt)
        if p_hash in seen_prefix_tokens:
            est_prefix_saved_tokens += p_tok
        else:
            seen_prefix_tokens[p_hash] = p_tok
        est_input_tokens += p_tok + u_tok

    est_output_tokens = len(norm_items) * eff_caps.max_output_tokens_per_call
    est_total_tokens = est_input_tokens + est_output_tokens

    eff_model = str(model or "").strip()
    if not eff_model:
        for item in norm_items:
            if item.model_id:
                eff_model = item.model_id
                break
    in_rate, out_rate, pricing_source = _resolve_paid_rates_per_1k(
        is_paid=is_paid,
        cost_per_1k_input_usd=cost_per_1k_input_usd,
        cost_per_1k_output_usd=cost_per_1k_output_usd,
        model=eff_model,
        provider=provider,
        repo_root=repo_root,
    )
    billable_in_tok = max(0, est_input_tokens)
    est_cost_usd = round(
        (billable_in_tok / 1000.0) * in_rate + (est_output_tokens / 1000.0) * out_rate,
        8,
    ) if is_paid else 0.0

    hist_sample_runs = 0
    hist_sample_items = 0
    hist_raw_avg: float | None = None
    if historical_avg_output_tokens_per_item is not None:
        if not isinstance(historical_avg_output_tokens_per_item, bool):
            try:
                cand_avg = float(historical_avg_output_tokens_per_item)
            except (TypeError, ValueError):
                cand_avg = -1.0
            if math.isfinite(cand_avg) and cand_avg > 0.0:
                hist_raw_avg = cand_avg
    elif repo_root is not None:
        hist_sample_runs, hist_sample_items, hist_raw_avg = _load_historical_output_stats(
            repo_root,
            primitive=prim_id,
            viewer=viewer,
        )

    if hist_raw_avg is not None and math.isfinite(hist_raw_avg) and hist_raw_avg > 0.0:
        hist_out_tokens = int(round(len(norm_items) * hist_raw_avg))
        hist_total_tokens = est_input_tokens + hist_out_tokens
        hist_cost_usd = round(
            (billable_in_tok / 1000.0) * in_rate + (hist_out_tokens / 1000.0) * out_rate,
            8,
        ) if is_paid else 0.0
        historical_estimate: dict[str, Any] = {
            "available": True,
            "primitive": prim_id,
            "sample_runs": hist_sample_runs,
            "sample_items": hist_sample_items,
            "avg_output_tokens_per_item": round(hist_raw_avg, 2),
            "estimated_input_tokens": est_input_tokens,
            "estimated_output_tokens": hist_out_tokens,
            "estimated_total_tokens": hist_total_tokens,
            "estimated_cost_usd": hist_cost_usd,
        }
    else:
        historical_estimate = _empty_historical_estimate(prim_id, est_input_tokens)

    worst_case_estimate: dict[str, Any] = {
        "output_tokens_per_item": eff_caps.max_output_tokens_per_call,
        "estimated_input_tokens": est_input_tokens,
        "estimated_output_tokens": est_output_tokens,
        "estimated_total_tokens": est_total_tokens,
        "estimated_cost_usd": est_cost_usd,
    }

    within_caps = (
        len(cap_errs) == 0
        and len(norm_items) <= eff_caps.max_agents
        and len(norm_items) <= eff_caps.max_calls
        and est_total_tokens <= eff_caps.max_total_tokens
        and est_cost_usd <= eff_caps.max_usd_per_burst + 1e-12
    )
    return {
        "primitive": prim_id,
        "item_count": len(norm_items),
        "unique_prefixes": len(seen_prefix_tokens),
        "estimated_input_tokens": est_input_tokens,
        "estimated_output_tokens": est_output_tokens,
        "estimated_total_tokens": est_total_tokens,
        "estimated_prefix_cache_savings_tokens": est_prefix_saved_tokens,
        "estimated_cost_usd": est_cost_usd,
        "estimated_historical_output_tokens": historical_estimate["estimated_output_tokens"],
        "estimated_historical_cost_usd": historical_estimate["estimated_cost_usd"],
        "historical_sample_count": historical_estimate["sample_runs"],
        "worst_case_estimate": worst_case_estimate,
        "historical_estimate": historical_estimate,
        "pricing_source": pricing_source,
        "is_paid": bool(is_paid),
        "within_caps": within_caps,
        "cap_errors": cap_errs,
        "max_usd_per_burst": eff_caps.max_usd_per_burst,
        "max_total_tokens": eff_caps.max_total_tokens,
        "max_agents": eff_caps.max_agents,
        "max_calls": eff_caps.max_calls,
        "max_concurrency": eff_caps.max_concurrency,
        "wall_timeout_seconds": eff_caps.wall_timeout_seconds,
    }


def _normalize_items(
    items: Sequence[MicroSwarmItem | Mapping[str, Any]],
    *,
    default_prefix: str = "",
) -> list[MicroSwarmItem]:
    out: list[MicroSwarmItem] = []
    for idx, raw in enumerate(items):
        if isinstance(raw, MicroSwarmItem):
            out.append(
                MicroSwarmItem(
                    agent_id=raw.agent_id or f"agent-{idx}",
                    prompt=str(raw.prompt or ""),
                    role=str(raw.role or "worker"),
                    system_prefix=str(raw.system_prefix or default_prefix),
                    affinity_key=str(raw.affinity_key or raw.agent_id or f"agent-{idx}"),
                    scope_id=str(raw.scope_id or "public"),
                    model_id=str(raw.model_id or ""),
                    metadata=dict(raw.metadata) if isinstance(raw.metadata, Mapping) else {},
                )
            )
        elif isinstance(raw, Mapping):
            aid = str(raw.get("agent_id") or f"agent-{idx}").strip()
            out.append(
                MicroSwarmItem(
                    agent_id=aid,
                    prompt=str(raw.get("prompt") or ""),
                    role=str(raw.get("role") or "worker"),
                    system_prefix=str(raw.get("system_prefix") or default_prefix),
                    affinity_key=str(raw.get("affinity_key") or aid),
                    scope_id=str(raw.get("scope_id") or "public"),
                    model_id=str(raw.get("model_id") or ""),
                    metadata=dict(raw.get("metadata")) if isinstance(raw.get("metadata"), Mapping) else {},
                )
            )
        else:
            raise MicroSwarmError(f"Unsupported item type at index {idx}: {type(raw).__name__}", code="invalid_item")
    return out


# ---------------------------------------------------------------------------
# Kill Switch & Persistence via GitPlainStore (Zero Raw IO)
# ---------------------------------------------------------------------------


def _is_kill_switch_active(
    repo_root: Path,
    kill_switch_check: Callable[[], bool] | None = None,
) -> tuple[bool, str]:
    if kill_switch_check is not None:
        try:
            if bool(kill_switch_check()):
                return True, "kill_switch_override_active"
        except Exception:  # noqa: BLE001
            return True, "kill_switch_check_failed_closed"
    try:
        ks_state = cns_board.get_kill_switch_state(repo_root)
        if bool(ks_state.get("active")):
            return True, str(ks_state.get("reason") or "kill_switch_active")
    except Exception:  # noqa: BLE001
        return True, "kill_switch_read_failed_closed"
    return False, ""


def _persist_run_summary(repo_root: Path, summary: Mapping[str, Any]) -> bool:
    """Append a compact sanitized run summary via ``GitPlainStore`` (zero raw IO)."""
    try:
        root = Path(repo_root).expanduser().resolve()
        store = cns_storage_git.GitPlainStore(root)
        ref = cns_storage.ObjRef(
            backend=cns_storage.DEFAULT_BACKEND,
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key=RUN_SUMMARY_LOG_REL_KEY,
        )
        safe_row = {
            "burst_id": str(summary.get("burst_id") or ""),
            "timestamp": str(summary.get("timestamp") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
            "primitive": str(summary.get("primitive") or ""),
            "mode": str(summary.get("mode") or "dry_run"),
            "gate_decision": str(summary.get("gate_decision") or ""),
            "item_count": int(summary.get("item_count") or 0),
            "succeeded": int(summary.get("succeeded") or 0),
            "failed": int(summary.get("failed") or 0),
            "truncated": int(summary.get("truncated") or 0),
            "aborted_kill_switch": int(summary.get("aborted_kill_switch") or 0),
            "batch_count": int(summary.get("batch_count") or 0),
            "network_calls": int(summary.get("network_calls") or 0),
            "total_input_tokens": int(summary.get("total_input_tokens") or 0),
            "total_output_tokens": int(summary.get("total_output_tokens") or 0),
            "total_cache_read_tokens": int(summary.get("total_cache_read_tokens") or 0),
            "total_cost_usd": round(float(summary.get("total_cost_usd") or 0.0), 8),
            "estimated_cost_usd": round(float(summary.get("estimated_cost_usd") or 0.0), 8),
            "suspicious_warning_count": int(summary.get("suspicious_warning_count") or 0),
            "redaction_count": int(summary.get("redaction_count") or 0),
            "scope_id": str(summary.get("scope_id") or "public"),
            "trust_tier": cns_security.MICRO_SWARM_TRUST_TIER,
            "mutation_authority": "none",
        }
        store.append_record(
            ref,
            safe_row,
            idempotency_key=safe_row["burst_id"] or None,
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("micro_swarm summary persistence skipped: %s", type(exc).__name__)
        return False


def _empty_micro_swarm_status() -> dict[str, Any]:
    return {
        "configured": False,
        "locked": False,
        "total_runs": 0,
        "recent_runs": [],
        "totals": {
            "network_calls": 0,
            "total_cost_usd": 0.0,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "total_cache_read_tokens": 0,
        },
    }


def describe_micro_swarm_status(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Read compact sanitized micro-swarm run summaries via ``GitPlainStore`` (zero existence oracle)."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    eff_limit = max(1, min(MAX_RECENT_RUN_SUMMARIES, int(limit or 20)))
    # Zero existence oracle: viewers lacking local_private always receive the exact same empty shape.
    if not eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        return _empty_micro_swarm_status()
    store = cns_storage_git.GitPlainStore(root)
    ref = cns_storage.ObjRef(
        backend=cns_storage.DEFAULT_BACKEND,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=RUN_SUMMARY_LOG_REL_KEY,
    )
    try:
        res = store.read(ref, viewer=eff_viewer)
    except cns_storage.ArtifactNotFoundError:
        return _empty_micro_swarm_status()
    except Exception:  # noqa: BLE001
        return _empty_micro_swarm_status()
    if isinstance(res, cns_storage.Locked):
        return _empty_micro_swarm_status()
    raw_text = (
        res.content.decode("utf-8", errors="replace")
        if isinstance(res.content, (bytes, bytearray))
        else str(res.content)
    )
    visible_rows: list[dict[str, Any]] = []
    for line in raw_text.splitlines():
        clean = line.strip()
        if not clean:
            continue
        try:
            obj = json.loads(clean)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            run_scope = str(obj.get("scope_id") or cns_storage.SCOPE_LOCAL_PRIVATE).strip() or cns_storage.SCOPE_LOCAL_PRIVATE
            if eff_viewer.can_see(run_scope):
                visible_rows.append(obj)
    recent = visible_rows[-eff_limit:]
    recent.reverse()
    return {
        "configured": len(visible_rows) > 0,
        "locked": False,
        "total_runs": len(visible_rows),
        "recent_runs": recent,
        "totals": {
            "network_calls": sum(int(r.get("network_calls") or 0) for r in visible_rows),
            "total_items": sum(
                int(r.get("item_count") or 0)
                for r in visible_rows
                if str(r.get("mode") or "execute").strip().lower() == "execute"
            ),
            "total_cost_usd": round(sum(float(r.get("total_cost_usd") or 0.0) for r in visible_rows), 8),
            "total_input_tokens": sum(int(r.get("total_input_tokens") or 0) for r in visible_rows),
            "total_output_tokens": sum(int(r.get("total_output_tokens") or 0) for r in visible_rows),
            "total_cache_read_tokens": sum(int(r.get("total_cache_read_tokens") or 0) for r in visible_rows),
        },
    }


# ---------------------------------------------------------------------------
# Concurrent Burst Execution Engine
# ---------------------------------------------------------------------------


def _default_replica_from_profile(
    repo_root: Path,
    profile_override: str | None,
) -> tuple[cns_replica_router.ReplicaSpec | None, bool, bool]:
    """Inspect effective router config without issuing any network call.

    Returns ``(replica_spec_or_none, is_paid, is_configured_endpoint)``.
    """
    try:
        eff_cfg = cns_llm_router.load_effective_models_config(repo_root, surface="micro_swarm")
    except Exception:  # noqa: BLE001
        return None, False, False
    profiles = eff_cfg.get("profiles") or {}
    prof_name = str(profile_override or eff_cfg.get("selected_profile") or "local_default").strip()
    prof = profiles.get(prof_name) or profiles.get("local_default") or {}
    provider = str(prof.get("provider") or "local").strip().lower()
    base_url = str(prof.get("base_url") or "").strip()
    model = str(prof.get("model") or "cns-local").strip()
    cost_tier = str(prof.get("cost_tier") or "zero").strip().lower()
    is_paid = cost_tier != "zero"
    is_configured = provider != "local" and bool(base_url)
    lan_pin_cfg = eff_cfg.get("local_lan_pin") if isinstance(eff_cfg.get("local_lan_pin"), Mapping) else {}
    lan_pin_active = bool(lan_pin_cfg.get("allow_private_lan_replicas") and lan_pin_cfg.get("mode_ok"))
    pin_source = "loopback" if ("127.0.0.1" in base_url or "localhost" in base_url or "::1" in base_url) else (
        "local_lan_pin" if lan_pin_active else "public_https"
    )
    spec = cns_replica_router.ReplicaSpec(
        replica_id=str(prof.get("replica_id") or f"prof-{prof_name}")[:64],
        provider=provider,
        model=model,
        base_url=base_url,
        api_key_env=str(prof.get("api_key_env") or ""),
        max_slots=DEFAULT_MAX_SLOTS_FOR_PROFILE,
        allow_insecure_lan_http=bool(prof.get("allow_insecure_lan_http", False)),
        cost_tier=cost_tier,
        pin_source=pin_source,
    )
    return spec, is_paid, is_configured


DEFAULT_MAX_SLOTS_FOR_PROFILE: int = 16


def _extract_result_fields(raw_res: Any) -> dict[str, Any]:
    """Normalize either ``cns_llm_router.LlmResult`` or a test-injected mapping."""
    if isinstance(raw_res, Mapping):
        finish_reason = str(raw_res.get("finish_reason") or "").strip().lower()
        truncated = bool(raw_res.get("truncated")) or finish_reason in TRUNCATED_FINISH_REASONS
        return {
            "ok": bool(raw_res.get("ok", True)) and not truncated,
            "text": str(raw_res.get("text") or ""),
            "status": "truncated_max_tokens" if truncated else str(raw_res.get("status") or "ok"),
            "error": str(raw_res.get("error") or ""),
            "model": str(raw_res.get("model") or ""),
            "replica_id": str(raw_res.get("replica_id") or ""),
            "truncated": truncated,
            "finish_reason": finish_reason,
            "input_tokens": max(0, int(raw_res.get("input_tokens") or 0)),
            "output_tokens": max(0, int(raw_res.get("output_tokens") or 0)),
            "cache_read_tokens": max(0, int(raw_res.get("cache_read_tokens") or 0)),
            "cost_usd": max(0.0, float(raw_res.get("cost_usd") or 0.0)),
        }
    truncated = bool(getattr(raw_res, "truncated", False))
    status = str(getattr(raw_res, "status", "ok") or "ok")
    if status == "truncated_max_tokens":
        truncated = True
    return {
        "ok": bool(getattr(raw_res, "ok", False)) and not truncated,
        "text": str(getattr(raw_res, "text", "") or ""),
        "status": "truncated_max_tokens" if truncated else status,
        "error": str(getattr(raw_res, "error", "") or ""),
        "model": str(getattr(raw_res, "model", "") or ""),
        "replica_id": str(getattr(raw_res, "replica_id", "") or ""),
        "truncated": truncated,
        "finish_reason": "length" if truncated else "",
        "input_tokens": max(0, int(getattr(raw_res, "input_tokens", 0) or 0)),
        "output_tokens": max(0, int(getattr(raw_res, "output_tokens", 0) or 0)),
        "cache_read_tokens": max(0, int(getattr(raw_res, "cache_read_tokens", 0) or 0)),
        "cost_usd": max(0.0, float(getattr(raw_res, "cost_usd", 0.0) or 0.0)),
    }


def _run_micro_swarm_with_decisions(
    root: Path,
    *,
    prim_id: str,
    norm_items: list[MicroSwarmItem],
    eff_prefix: str,
    clean_burst_id: str,
    opt_in: bool,
    dry_run: bool | None,
    actor: str,
    mcp_profile: str,
    approval_token: str | None,
    scope_id: str,
    owner_authorized_remote_private: bool,
    viewer: cns_storage.ViewerContext | None,
    caps: MicroSwarmCaps | Mapping[str, Any] | None,
    kill_switch_check: Callable[[], bool] | None,
    is_paid: bool | None,
    cost_per_1k_input_usd: float | None,
    persist_summary: bool,
    _action_policy_preapproved: bool,
    decision_engine: cns_decisions.DecisionsEngine | None,
    shadow_mode: bool,
    max_egress_rank: str,
    contains_free_text_external: bool,
    decision_policy_ctx: Mapping[str, Any] | None,
    decision_min_confidence: float,
    decision_options: Mapping[str, str] | Sequence[str] | None,
    rubric_criteria: Sequence[str] | None,
    decision_action_is_autonomous: bool,
    decision_shadow_path: Path | str | None,
) -> dict[str, Any]:
    """Dispatch closed-ended primitives through ``cns_decisions.DecisionsEngine``.

    Enforces:
      - ``red_team`` hard rejection (strictly generative)
      - ``$0`` offline ``DeterministicFallbackEngine`` default
      - ``$0`` dry-run default when ``opt_in=False`` or ``dry_run=True``
      - Shadow-Mode Graduation default (``shadow_mode=True``) writing ``0o600``
        provenance-only records via ``cns_decisions.write_shadow_record``
      - Monotonic ``evaluate_decision_gate`` (short-circuits on ``deny`` / egress / budget)
      - Existing NEVER-AI ``evaluate_micro_swarm_dispatch_gate`` (Lean #117)
      - ``PRIV-06`` remote egress clamping & unconditional ``<untrusted_micro_swarm>`` fencing
      - ``output_tokens == 0`` and ``mutation_authority == "none"``
    """
    dec_questions = build_decision_questions_for_primitive(
        prim_id,
        decision_options=decision_options,
        rubric_criteria=rubric_criteria,
    )
    eff_engine: Any = (
        decision_engine
        if decision_engine is not None
        else cns_decisions.DeterministicFallbackEngine()
    )
    engine_is_fallback = isinstance(eff_engine, cns_decisions.DeterministicFallbackEngine)
    engine_is_loopback = _is_decision_engine_loopback(eff_engine)
    is_remote = not engine_is_loopback
    eff_is_paid = bool(is_paid) if is_paid is not None else is_remote
    eff_model = str(getattr(eff_engine, "model", cns_decisions.DEFAULT_DECISION_MODEL) or cns_decisions.DEFAULT_DECISION_MODEL)
    eff_provider = str(getattr(eff_engine, "provider", "deterministic_fallback") or "deterministic_fallback")
    eff_egress_rank = cns_decisions.clamp_effective_egress_rank(
        max_egress_rank,
        contains_free_text_external=contains_free_text_external,
    )
    eff_min_conf = max(0.0, min(1.0, float(decision_min_confidence)))

    eff_policy_ctx: dict[str, Any] = dict(decision_policy_ctx) if isinstance(decision_policy_ctx, Mapping) else {}
    if owner_authorized_remote_private and "owner_authorized_remote_private" not in eff_policy_ctx:
        eff_policy_ctx["owner_authorized_remote_private"] = True

    eff_caps, cap_errors = resolve_micro_swarm_caps(root, overrides=caps, is_remote=is_remote)
    estimate = estimate_micro_swarm_cost(
        prim_id,
        norm_items,
        system_prefix=eff_prefix,
        caps=eff_caps,
        is_paid=eff_is_paid,
        cost_per_1k_input_usd=cost_per_1k_input_usd,
        model=eff_model,
        provider=eff_provider,
        repo_root=root,
        viewer=viewer,
        use_decisions=True,
        decision_options=decision_options,
        rubric_criteria=rubric_criteria,
    )

    eff_burst_scope = str(scope_id or "public").strip() or "public"
    pre_joined_scope = cns_action_policy.stricter_scope_id(eff_burst_scope, eff_burst_scope, default="public")
    for _item in norm_items:
        _raw_item_scope = str(_item.scope_id or "").strip() or eff_burst_scope
        pre_joined_scope = cns_action_policy.stricter_scope_id(
            pre_joined_scope,
            _raw_item_scope,
            default="local_private",
        )

    def _base_summary(
        *,
        ok: bool,
        mode: str,
        gate: str,
        results: list[MicroSwarmItemResult],
        error: str = "",
        network_calls: int = 0,
        total_in_tok: int = 0,
        total_cost: float = 0.0,
        total_redactions: int = 0,
        aborted_ks: int = 0,
        shadow_written: int = 0,
        joined_scope_val: str = pre_joined_scope,
        approval_request_id: str = "",
    ) -> dict[str, Any]:
        succeeded = sum(1 for r in results if r.ok)
        failed = sum(1 for r in results if not r.ok)
        suspicious_count = sum(len(r.suspicious_warnings) for r in results)
        out: dict[str, Any] = {
            "ok": ok,
            "burst_id": clean_burst_id,
            "primitive": prim_id,
            "dispatch_backend": "decisions",
            "mode": mode,
            "gate_decision": gate,
            "item_count": len(norm_items),
            "succeeded": succeeded,
            "failed": failed,
            "truncated": 0,
            "aborted_kill_switch": aborted_ks,
            "batch_count": len(norm_items) if results else 0,
            "network_calls": network_calls,
            "total_input_tokens": total_in_tok,
            "total_output_tokens": 0,
            "total_cache_read_tokens": 0,
            "total_cost_usd": round(total_cost, 8),
            "estimated_cost_usd": estimate["estimated_cost_usd"],
            "estimated_historical_output_tokens": None,
            "estimated_historical_cost_usd": None,
            "historical_sample_count": 0,
            "estimate": estimate,
            "results": results,
            "suspicious_warning_count": suspicious_count,
            "redaction_count": total_redactions,
            "scope_id": joined_scope_val,
            "trust_tier": cns_security.MICRO_SWARM_TRUST_TIER,
            "mutation_authority": "none",
            "decision_shadow_mode": bool(shadow_mode),
            "decision_shadow_log_count": shadow_written,
            "decision_provider": eff_provider,
            "decision_egress_rank": eff_egress_rank,
            "decision_gate_verdicts": {r.agent_id: r.decision_gate_verdict for r in results},
        }
        if error:
            out["error"] = error
        if approval_request_id:
            out["request_id"] = approval_request_id
        return out

    # 1. Kill switch dominates everything.
    ks_active, ks_reason = _is_kill_switch_active(root, kill_switch_check=kill_switch_check)
    if ks_active:
        gate = evaluate_micro_swarm_dispatch_gate(
            explicit_opt_in=bool(opt_in),
            endpoint_ssrf_pinned_ok=True,
            replica_allowlisted_or_loopback=True,
            scope_allowed_for_endpoint=True,
            action_policy_allowed=True,
            atomic_budget_reserved=True,
            caps_and_schema_ok=True,
            kill_switch_clear=False,
        )
        summary = _base_summary(
            ok=False,
            mode="denied",
            gate=gate,
            results=[],
            error=ks_reason,
            aborted_ks=len(norm_items),
        )
        if persist_summary and bool(opt_in) and (dry_run is not True):
            _persist_run_summary(root, summary)
        return summary

    # 2. Zero-network $0 dry-run default when not opted in or dry_run=True.
    if not (bool(opt_in) and (dry_run is not True)):
        gate = evaluate_micro_swarm_dispatch_gate(
            explicit_opt_in=False,
            endpoint_ssrf_pinned_ok=True,
            replica_allowlisted_or_loopback=True,
            scope_allowed_for_endpoint=True,
            action_policy_allowed=True,
            atomic_budget_reserved=True,
            caps_and_schema_ok=estimate["within_caps"],
            kill_switch_clear=True,
        )
        return _base_summary(ok=True, mode="dry_run", gate=gate, results=[])

    # 3. PRIV-06 remote scope clamping & credential/enclave-URI stripping per item.
    joined_scope = cns_action_policy.stricter_scope_id(eff_burst_scope, eff_burst_scope, default="public")
    scope_all_ok = True
    scope_err = ""
    total_redactions = 0
    sanitized_items: list[MicroSwarmItem] = []
    for item in norm_items:
        raw_item_scope = str(item.scope_id or "").strip() or eff_burst_scope
        item_scope = cns_action_policy.stricter_scope_id(
            eff_burst_scope,
            raw_item_scope,
            default="local_private",
        )
        clamped = clamp_prompt_for_egress(
            item.prompt,
            system_prefix=item.system_prefix or eff_prefix,
            scope_id=item_scope,
            is_remote=is_remote,
            owner_authorized_remote_private=owner_authorized_remote_private,
            viewer=viewer,
        )
        total_redactions += int(clamped["redaction_count"])
        if not clamped["scope_allowed"]:
            scope_all_ok = False
            scope_err = str(clamped["denial_reason"])
        joined_scope = cns_action_policy.stricter_scope_id(
            joined_scope,
            clamped["effective_scope_id"],
            default="local_private",
        )
        sanitized_items.append(
            MicroSwarmItem(
                agent_id=item.agent_id,
                prompt=clamped["sanitized_prompt"],
                role=item.role,
                system_prefix=clamped["sanitized_system_prefix"],
                affinity_key=item.affinity_key,
                scope_id=clamped["effective_scope_id"],
                model_id=item.model_id,
                metadata=item.metadata,
            )
        )

    # 4. ActionPolicy check (effect_class="spend") against joined strictest scope.
    ap_args = {
        "primitive": prim_id,
        "dispatch_backend": "decisions",
        "item_count": len(norm_items),
        "is_remote": is_remote,
        "max_usd_per_burst": eff_caps.max_usd_per_burst,
    }
    approval_request_id = ""
    if _action_policy_preapproved:
        ap_res: dict[str, Any] = {"allowed": True, "verdict": "permit_preapproved", "reasons": []}
    else:
        ap_res = cns_action_policy.evaluate_action_policy(
            root,
            actor=actor,
            profile=mcp_profile,
            tool="cns_micro_swarm_run",
            effect_class="spend",
            target_resource=f"micro_swarm:{prim_id}",
            scope_id=joined_scope,
            args=ap_args,
            approval_token=approval_token,
            consume_approval=bool(approval_token),
        )
        if (
            not bool(ap_res.get("allowed", False))
            and str(ap_res.get("verdict") or "") == "ask_human"
            and approval_token is None
        ):
            try:
                req_rec = cns_action_policy.request_action_approval(
                    root,
                    actor=actor,
                    profile=mcp_profile,
                    tool="cns_micro_swarm_run",
                    effect_class="spend",
                    target_resource=f"micro_swarm:{prim_id}",
                    scope_id=joined_scope,
                    args=ap_args,
                    reason=";".join(str(r) for r in (ap_res.get("reasons") or [])) or "micro_swarm_spend_requires_approval",
                    rule_ids=tuple(str(r) for r in (ap_res.get("matched_rules") or ap_res.get("rule_ids") or ())),
                )
                approval_request_id = str(req_rec.get("request_id") or "")
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("micro_swarm request_action_approval failed: %s", type(exc).__name__)
    action_policy_ok = bool(ap_res.get("allowed", False))

    # 5. Caps & budget checks + sovereign NEVER-AI Lean #117 gate.
    caps_ok = (
        len(cap_errors) == 0
        and len(estimate["cap_errors"]) == 0
        and len(sanitized_items) <= eff_caps.max_agents
        and len(sanitized_items) <= eff_caps.max_calls
        and estimate["estimated_input_tokens"] <= eff_caps.max_total_tokens
    )
    budget_ok = (not eff_is_paid) or (estimate["estimated_cost_usd"] <= eff_caps.max_usd_per_burst + 1e-12)
    gate = evaluate_micro_swarm_dispatch_gate(
        explicit_opt_in=True,
        endpoint_ssrf_pinned_ok=True,
        replica_allowlisted_or_loopback=True,
        scope_allowed_for_endpoint=scope_all_ok,
        action_policy_allowed=action_policy_ok,
        atomic_budget_reserved=budget_ok,
        caps_and_schema_ok=caps_ok,
        kill_switch_clear=True,
    )
    if gate != "dispatch_execute":
        err_msg = scope_err or (
            ";".join(ap_res.get("reasons") or []) if not action_policy_ok else (
                ";".join(estimate["cap_errors"] or cap_errors) if (estimate["cap_errors"] or cap_errors) else gate
            )
        )
        summary = _base_summary(
            ok=False,
            mode="denied",
            gate=gate,
            results=[],
            error=err_msg,
            total_redactions=total_redactions,
            joined_scope_val=joined_scope,
            approval_request_id=approval_request_id,
        )
        if persist_summary:
            _persist_run_summary(root, summary)
        return summary

    # 6. Per-item evaluation via DecisionsEngine + evaluate_decision_gate().
    in_per_1m = 0.0
    if eff_is_paid:
        if cost_per_1k_input_usd is not None:
            in_per_1m = float(cost_per_1k_input_usd) * 1000.0
        else:
            in_per_1m, _src = _resolve_decision_input_rate_per_1m(model=eff_model, repo_root=root)

    results: list[MicroSwarmItemResult] = []
    network_calls = 0
    total_in_tok = 0
    spent_usd = 0.0
    shadow_written = 0
    deadline = time.monotonic() + eff_caps.wall_timeout_seconds

    for item in sanitized_items:
        ks_now, ks_why = _is_kill_switch_active(root, kill_switch_check=kill_switch_check)
        if ks_now:
            g_verdict = cns_decisions.evaluate_decision_gate(
                det_verdict="allow",
                kill_switch_clear=False,
                privacy_egress_ok=True,
                budget_ok=True,
                engine_ok=False,
                calibrated_ok=False,
                shadow_mode=bool(shadow_mode),
                band="abstain",
                confidence_ok=False,
                action_is_autonomous=bool(decision_action_is_autonomous),
            )
            results.append(
                MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=eff_model,
                    replica_id="decisions",
                    batch_key=f"decisions:{prim_id}",
                    ok=False,
                    status="aborted_kill_switch",
                    parsed_output=None,
                    fenced_text="",
                    error=ks_why,
                    decision_gate_verdict=g_verdict,
                    decision_band="abstain",
                    decision_shadow_mode=bool(shadow_mode),
                    decision_calibrated=False,
                    decision_provider=eff_provider,
                )
            )
            continue

        raw_det = str(item.metadata.get("det_verdict") or "allow").strip().lower()
        det_verdict = raw_det if raw_det in cns_decisions.DET_VERDICTS else "deny"

        # Strict short-circuit: det_verdict == deny never invokes DecisionsEngine.
        if det_verdict == "deny":
            g_verdict = cns_decisions.evaluate_decision_gate(
                det_verdict="deny",
                kill_switch_clear=True,
                privacy_egress_ok=True,
                budget_ok=True,
                engine_ok=False,
                calibrated_ok=False,
                shadow_mode=bool(shadow_mode),
                band="abstain",
                confidence_ok=False,
                action_is_autonomous=bool(decision_action_is_autonomous),
            )
            results.append(
                MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=eff_model,
                    replica_id="decisions",
                    batch_key=f"decisions:{prim_id}",
                    ok=False,
                    status=g_verdict,
                    parsed_output=None,
                    fenced_text="",
                    error="deterministic_deny_short_circuit",
                    decision_gate_verdict=g_verdict,
                    decision_band="abstain",
                    decision_shadow_mode=bool(shadow_mode),
                    decision_calibrated=False,
                    decision_provider=eff_provider,
                )
            )
            continue

        # Privacy egress check (enforces contains_free_text_external -> zdr_only clamping).
        egress_ok, item_eff_rank, egress_reason = cns_decisions.check_privacy_egress(
            item.scope_id,
            eff_policy_ctx,
            max_egress_rank=eff_egress_rank,
            contains_free_text_external=contains_free_text_external,
            provider_is_loopback=engine_is_loopback,
        )

        # Item-level dynamic micro-reserve budget check.
        item_budget_ok = True
        item_budget_err = ""
        shared_input = f"{item.system_prefix}\n\n{item.prompt}" if item.system_prefix else item.prompt
        try:
            reserve_info = cns_decisions.compute_decision_micro_reserve(
                shared_input.encode("utf-8"),
                len(dec_questions),
                input_per_1m=in_per_1m if eff_is_paid else cns_decisions.DECISION_INPUT_PER_1M_FALLBACK,
            )
            if eff_is_paid and (spent_usd + float(reserve_info["reserve_usd"])) > (eff_caps.max_usd_per_burst + 1e-12):
                item_budget_ok = False
                item_budget_err = f"burst budget cap ${eff_caps.max_usd_per_burst:.6f} would be exceeded"
        except cns_decisions.DecisionInputTooLargeError as exc:
            item_budget_ok = False
            item_budget_err = str(exc)

        if not egress_ok or not item_budget_ok:
            g_verdict = cns_decisions.evaluate_decision_gate(
                det_verdict=det_verdict,
                kill_switch_clear=True,
                privacy_egress_ok=egress_ok,
                budget_ok=item_budget_ok,
                engine_ok=False,
                calibrated_ok=False,
                shadow_mode=bool(shadow_mode),
                band="abstain",
                confidence_ok=False,
                action_is_autonomous=bool(decision_action_is_autonomous),
            )
            shadow_ok = bool(shadow_mode) and det_verdict == "allow" and not g_verdict.startswith("deny_")
            results.append(
                MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=eff_model,
                    replica_id="decisions",
                    batch_key=f"decisions:{prim_id}",
                    ok=shadow_ok,
                    status=g_verdict,
                    parsed_output=None,
                    fenced_text="",
                    error=egress_reason if not egress_ok else item_budget_err,
                    decision_gate_verdict=g_verdict,
                    decision_band="abstain",
                    decision_shadow_mode=bool(shadow_mode),
                    decision_calibrated=False,
                    decision_provider=eff_provider,
                )
            )
            continue

        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            g_verdict = cns_decisions.evaluate_decision_gate(
                det_verdict=det_verdict,
                kill_switch_clear=True,
                privacy_egress_ok=True,
                budget_ok=True,
                engine_ok=False,
                calibrated_ok=False,
                shadow_mode=bool(shadow_mode),
                band="abstain",
                confidence_ok=False,
                action_is_autonomous=bool(decision_action_is_autonomous),
            )
            timeout_ok = bool(shadow_mode) and det_verdict == "allow" and not g_verdict.startswith("deny_")
            results.append(
                MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=eff_model,
                    replica_id="decisions",
                    batch_key=f"decisions:{prim_id}",
                    ok=timeout_ok,
                    status=g_verdict if shadow_mode else "wall_timeout_exceeded",
                    parsed_output=None,
                    fenced_text="",
                    error="wall_timeout_seconds exceeded",
                    decision_gate_verdict=g_verdict,
                    decision_band="abstain",
                    decision_shadow_mode=bool(shadow_mode),
                    decision_calibrated=False,
                    decision_provider=eff_provider,
                )
            )
            continue

        call_timeout = max(0.1, min(cns_decisions.DECISION_INTERACTIVE_TIMEOUT_S, remaining))
        dec_res: cns_decisions.DecisionResult = cns_decisions.dispatch_decision_safely(
            eff_engine,
            shared_input,
            dec_questions,
            scope_id=item.scope_id,
            policy_ctx=eff_policy_ctx,
            max_egress_rank=item_eff_rank,
            contains_free_text_external=contains_free_text_external,
            timeout_s=call_timeout,
            kind="micro_swarm_input",
        )
        if not engine_is_fallback and not engine_is_loopback:
            network_calls += 1
        total_in_tok += int(dec_res.input_tokens)
        spent_usd = round(spent_usd + float(dec_res.cost_usd), 8)
        total_redactions += int(dec_res.redaction_count)

        parsed_obj, band, conf, valid, map_err = _map_decision_answers_to_output(
            prim_id,
            dec_res,
            questions=dec_questions,
            rubric_criteria=rubric_criteria,
        )
        conf_ok = valid and (conf >= eff_min_conf)
        g_verdict = cns_decisions.evaluate_decision_gate(
            det_verdict=det_verdict,
            kill_switch_clear=True,
            privacy_egress_ok=True,
            budget_ok=True,
            engine_ok=bool(dec_res.ok and valid),
            calibrated_ok=bool(dec_res.calibrated),
            shadow_mode=bool(shadow_mode),
            band=band,
            confidence_ok=conf_ok,
            action_is_autonomous=bool(decision_action_is_autonomous),
        )

        if shadow_mode:
            try:
                cns_decisions.write_shadow_record(
                    root,
                    dec_res,
                    seam=f"micro_swarm:{prim_id}",
                    gate_verdict=g_verdict,
                    shadow_path=decision_shadow_path,
                )
                shadow_written += 1
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("decision shadow log write skipped: %s", type(exc).__name__)

        fenced_text = ""
        suspicious_warnings: tuple[str, ...] = ()
        if parsed_obj is not None:
            quarantined = cns_security.quarantine_micro_swarm_output(
                json.dumps(parsed_obj, ensure_ascii=False),
                agent_id=item.agent_id,
                role=item.role,
                model=dec_res.model or eff_model,
                replica_id=dec_res.provider or eff_provider,
            )
            fenced_text = quarantined["fenced_text"]
            suspicious_warnings = tuple(quarantined["suspicious_warnings"])

        if shadow_mode:
            item_ok = det_verdict == "allow"
            item_status = g_verdict
        else:
            item_ok = g_verdict == "allow_advisory_pass"
            item_status = "ok" if item_ok else g_verdict

        results.append(
            MicroSwarmItemResult(
                agent_id=item.agent_id,
                role=item.role,
                model=dec_res.model or eff_model,
                replica_id=dec_res.provider or eff_provider,
                batch_key=f"decisions:{prim_id}",
                ok=item_ok,
                status=item_status,
                parsed_output=parsed_obj,
                fenced_text=fenced_text,
                trust_tier=cns_security.MICRO_SWARM_TRUST_TIER,
                mutation_authority="none",
                suspicious_warnings=suspicious_warnings,
                input_tokens=int(dec_res.input_tokens),
                output_tokens=0,
                cache_read_tokens=0,
                cost_usd=float(dec_res.cost_usd),
                latency_ms=int(round(float(dec_res.latency_ms))),
                error=map_err if not valid else "",
                decision_gate_verdict=g_verdict,
                decision_band=band,
                decision_shadow_mode=bool(shadow_mode),
                decision_calibrated=bool(dec_res.calibrated),
                decision_provider=str(dec_res.provider or eff_provider),
            )
        )

    aborted_ks = sum(1 for r in results if r.status == "aborted_kill_switch")
    summary = _base_summary(
        ok=all(r.ok for r in results),
        mode="execute",
        gate=gate,
        results=results,
        network_calls=network_calls,
        total_in_tok=total_in_tok,
        total_cost=spent_usd,
        total_redactions=total_redactions,
        aborted_ks=aborted_ks,
        shadow_written=shadow_written,
        joined_scope_val=joined_scope,
    )
    if persist_summary:
        _persist_run_summary(root, summary)
    return summary


def run_micro_swarm(
    repo_root: Path | str,
    *,
    primitive: str,
    items: Sequence[MicroSwarmItem | Mapping[str, Any]],
    system_prefix: str = "",
    custom_schema: Mapping[str, Any] | None = None,
    opt_in: bool = False,
    dry_run: bool | None = None,
    actor: str = "micro_swarm",
    mcp_profile: str = "full",
    profile_override: str | None = None,
    approval_token: str | None = None,
    scope_id: str = "public",
    owner_authorized_remote_private: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
    caps: MicroSwarmCaps | Mapping[str, Any] | None = None,
    replica_router: cns_replica_router.ReplicaPoolRouter | None = None,
    local_lan_pin: cns_replica_router.LocalLanPinConfig | None = None,
    llm_callable: Callable[..., Any] | None = None,
    kill_switch_check: Callable[[], bool] | None = None,
    is_paid: bool | None = None,
    cost_per_1k_input_usd: float | None = None,
    cost_per_1k_output_usd: float | None = None,
    endpoint_ssrf_pinned_ok: bool = True,
    persist_summary: bool = True,
    burst_id: str | None = None,
    _action_policy_preapproved: bool = False,
    use_decisions: bool | None = None,
    decision_engine: cns_decisions.DecisionsEngine | None = None,
    shadow_mode: bool = True,
    max_egress_rank: str = "any",
    contains_free_text_external: bool = False,
    decision_policy_ctx: Mapping[str, Any] | None = None,
    decision_min_confidence: float = DECISION_PASS_CONFIDENCE_THRESHOLD_FALLBACK,
    decision_options: Mapping[str, str] | Sequence[str] | None = None,
    rubric_criteria: Sequence[str] | None = None,
    decision_action_is_autonomous: bool = False,
    decision_shadow_path: Path | str | None = None,
) -> dict[str, Any]:
    """Execute or dry-run a bounded micro-swarm burst with full formal safety gates."""
    root = Path(repo_root).expanduser().resolve()
    prim_id, schema, default_prefix = resolve_primitive_schema(primitive, custom_schema=custom_schema)
    eff_prefix = str(system_prefix or default_prefix)
    norm_items = _normalize_items(items, default_prefix=eff_prefix)

    clean_burst_id = str(burst_id or f"msw-{secrets.token_hex(6)}").strip()
    if not _SAFE_BURST_ID_RE.fullmatch(clean_burst_id):
        clean_burst_id = f"msw-{secrets.token_hex(6)}"

    eff_use_decisions = (decision_engine is not None) if use_decisions is None else bool(use_decisions)
    if eff_use_decisions:
        return _run_micro_swarm_with_decisions(
            root,
            prim_id=prim_id,
            norm_items=norm_items,
            eff_prefix=eff_prefix,
            clean_burst_id=clean_burst_id,
            opt_in=opt_in,
            dry_run=dry_run,
            actor=actor,
            mcp_profile=mcp_profile,
            approval_token=approval_token,
            scope_id=scope_id,
            owner_authorized_remote_private=owner_authorized_remote_private,
            viewer=viewer,
            caps=caps,
            kill_switch_check=kill_switch_check,
            is_paid=is_paid,
            cost_per_1k_input_usd=cost_per_1k_input_usd,
            persist_summary=persist_summary,
            _action_policy_preapproved=_action_policy_preapproved,
            decision_engine=decision_engine,
            shadow_mode=shadow_mode,
            max_egress_rank=max_egress_rank,
            contains_free_text_external=contains_free_text_external,
            decision_policy_ctx=decision_policy_ctx,
            decision_min_confidence=decision_min_confidence,
            decision_options=decision_options,
            rubric_criteria=rubric_criteria,
            decision_action_is_autonomous=decision_action_is_autonomous,
            decision_shadow_path=decision_shadow_path,
        )

    # Auto-load local 0o600 replica pool from .cns-local/models.json when caller did not inject one.
    eff_replica_router = replica_router
    if eff_replica_router is None:
        loaded_pool = cns_replica_router.load_replica_pool_from_local_config(root)
        if loaded_pool.replicas:
            eff_replica_router = loaded_pool

    # Resolve target endpoint metadata without making any network call.
    prof_spec, prof_is_paid, prof_configured = _default_replica_from_profile(root, profile_override)
    has_pool = eff_replica_router is not None and len(eff_replica_router.replicas) > 0
    is_configured = has_pool or prof_configured or (llm_callable is not None)
    pool_is_paid = (
        any(str(r.cost_tier or "zero").strip().lower() != "zero" for r in eff_replica_router.replicas if r.enabled)
        if (has_pool and eff_replica_router is not None)
        else False
    )
    eff_is_paid = bool(is_paid) if is_paid is not None else (pool_is_paid if has_pool else prof_is_paid)

    eff_lan_pin = local_lan_pin
    if eff_lan_pin is None and has_pool and eff_replica_router is not None:
        eff_lan_pin = eff_replica_router._local_lan_pin  # noqa: SLF001
    if eff_lan_pin is None:
        eff_lan_pin = cns_replica_router.load_local_lan_pin_config(root)

    # Detect whether any target replica is non-loopback.
    candidate_replicas: list[cns_replica_router.ReplicaSpec] = []
    if has_pool and eff_replica_router is not None:
        candidate_replicas = list(eff_replica_router.replicas)
    elif prof_spec is not None and prof_configured:
        candidate_replicas = [prof_spec]
    is_remote = any(not _is_replica_loopback(r) for r in candidate_replicas)

    eff_est_model = ""
    eff_est_provider = ""
    if candidate_replicas:
        eff_est_model = str(candidate_replicas[0].model or "").strip()
        eff_est_provider = str(candidate_replicas[0].provider or "").strip().lower()
    elif prof_spec is not None:
        eff_est_model = str(prof_spec.model or "").strip()
        eff_est_provider = str(prof_spec.provider or "").strip().lower()

    eff_caps, cap_errors = resolve_micro_swarm_caps(root, overrides=caps, is_remote=is_remote)
    estimate = estimate_micro_swarm_cost(
        prim_id,
        norm_items,
        system_prefix=eff_prefix,
        caps=eff_caps,
        is_paid=eff_is_paid,
        cost_per_1k_input_usd=cost_per_1k_input_usd,
        cost_per_1k_output_usd=cost_per_1k_output_usd,
        model=eff_est_model,
        provider=eff_est_provider,
        repo_root=root,
        viewer=viewer,
    )

    # Join burst scope across all items upfront so early-exit summaries never widen scope.
    eff_burst_scope = str(scope_id or "public").strip() or "public"
    pre_joined_scope = cns_action_policy.stricter_scope_id(eff_burst_scope, eff_burst_scope, default="public")
    for _item in norm_items:
        _raw_item_scope = str(_item.scope_id or "").strip() or eff_burst_scope
        pre_joined_scope = cns_action_policy.stricter_scope_id(
            pre_joined_scope,
            _raw_item_scope,
            default="local_private",
        )

    # 1. Kill switch check dominates everything.
    ks_active, ks_reason = _is_kill_switch_active(root, kill_switch_check=kill_switch_check)
    if ks_active:
        gate = evaluate_micro_swarm_dispatch_gate(
            explicit_opt_in=bool(opt_in),
            endpoint_ssrf_pinned_ok=endpoint_ssrf_pinned_ok,
            replica_allowlisted_or_loopback=True,
            scope_allowed_for_endpoint=True,
            action_policy_allowed=True,
            atomic_budget_reserved=True,
            caps_and_schema_ok=True,
            kill_switch_clear=False,
        )
        summary = {
            "ok": False,
            "burst_id": clean_burst_id,
            "primitive": prim_id,
            "mode": "denied",
            "gate_decision": gate,
            "error": ks_reason,
            "item_count": len(norm_items),
            "succeeded": 0,
            "failed": 0,
            "truncated": 0,
            "aborted_kill_switch": len(norm_items),
            "batch_count": 0,
            "network_calls": 0,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "total_cache_read_tokens": 0,
            "total_cost_usd": 0.0,
            "estimated_cost_usd": estimate["estimated_cost_usd"],
            "estimated_historical_output_tokens": estimate["estimated_historical_output_tokens"],
            "estimated_historical_cost_usd": estimate["estimated_historical_cost_usd"],
            "historical_sample_count": estimate["historical_sample_count"],
            "estimate": estimate,
            "results": [],
            "suspicious_warning_count": 0,
            "redaction_count": 0,
            "scope_id": pre_joined_scope,
            "trust_tier": cns_security.MICRO_SWARM_TRUST_TIER,
            "mutation_authority": "none",
        }
        if persist_summary and bool(opt_in) and is_configured and (dry_run is not True):
            _persist_run_summary(root, summary)
        return summary

    # 2. Zero-network default: unconfigured OR not opted-in OR dry_run=True -> $0 dry-run only.
    explicit_exec = bool(opt_in) and (dry_run is not True) and is_configured
    if not explicit_exec:
        gate = evaluate_micro_swarm_dispatch_gate(
            explicit_opt_in=False,
            endpoint_ssrf_pinned_ok=endpoint_ssrf_pinned_ok,
            replica_allowlisted_or_loopback=True,
            scope_allowed_for_endpoint=True,
            action_policy_allowed=True,
            atomic_budget_reserved=True,
            caps_and_schema_ok=estimate["within_caps"],
            kill_switch_clear=True,
        )
        groups = group_items_for_kv_cache(
            norm_items,
            default_system_prefix=eff_prefix,
            replica_router=eff_replica_router if has_pool else None,
            repo_id=root.name,
        )
        summary = {
            "ok": True,
            "burst_id": clean_burst_id,
            "primitive": prim_id,
            "mode": "dry_run",
            "gate_decision": gate,
            "item_count": len(norm_items),
            "succeeded": 0,
            "failed": 0,
            "truncated": 0,
            "aborted_kill_switch": 0,
            "batch_count": len(groups),
            "network_calls": 0,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "total_cache_read_tokens": 0,
            "total_cost_usd": 0.0,
            "estimated_cost_usd": estimate["estimated_cost_usd"],
            "estimated_historical_output_tokens": estimate["estimated_historical_output_tokens"],
            "estimated_historical_cost_usd": estimate["estimated_historical_cost_usd"],
            "historical_sample_count": estimate["historical_sample_count"],
            "estimate": estimate,
            "results": [],
            "suspicious_warning_count": 0,
            "redaction_count": 0,
            "scope_id": pre_joined_scope,
            "trust_tier": cns_security.MICRO_SWARM_TRUST_TIER,
            "mutation_authority": "none",
        }
        return summary

    # 3. Validate replica allowlist / loopback / private-LAN pin & SSRF offline invariants.
    replica_allowlisted_ok = True
    ssrf_ok = bool(endpoint_ssrf_pinned_ok)
    replica_err = ""
    for rep in candidate_replicas:
        egress_ok, lan_ok, reason = cns_replica_router.validate_replica_endpoint_offline(
            rep,
            local_lan_pin=eff_lan_pin,
        )
        if not egress_ok:
            ssrf_ok = False
            replica_err = reason
            break
        if not lan_ok:
            replica_allowlisted_ok = False
            replica_err = reason
            break

    # 4. PRIV-06 remote scope clamping & credential/enclave-URI stripping per item.
    eff_burst_scope = str(scope_id or "public").strip() or "public"
    joined_scope = cns_action_policy.stricter_scope_id(eff_burst_scope, eff_burst_scope, default="public")
    scope_all_ok = True
    scope_err = ""
    total_redactions = 0
    sanitized_items: list[MicroSwarmItem] = []
    for item in norm_items:
        raw_item_scope = str(item.scope_id or "").strip() or eff_burst_scope
        item_scope = cns_action_policy.stricter_scope_id(
            eff_burst_scope,
            raw_item_scope,
            default="local_private",
        )
        clamped = clamp_prompt_for_egress(
            item.prompt,
            system_prefix=item.system_prefix or eff_prefix,
            scope_id=item_scope,
            is_remote=is_remote,
            owner_authorized_remote_private=owner_authorized_remote_private,
            viewer=viewer,
        )
        total_redactions += int(clamped["redaction_count"])
        if not clamped["scope_allowed"]:
            scope_all_ok = False
            scope_err = str(clamped["denial_reason"])
        joined_scope = cns_action_policy.stricter_scope_id(
            joined_scope,
            clamped["effective_scope_id"],
            default="local_private",
        )
        sanitized_items.append(
            MicroSwarmItem(
                agent_id=item.agent_id,
                prompt=clamped["sanitized_prompt"],
                role=item.role,
                system_prefix=clamped["sanitized_system_prefix"],
                affinity_key=item.affinity_key,
                scope_id=clamped["effective_scope_id"],
                model_id=item.model_id,
                metadata=item.metadata,
            )
        )

    # 5. ActionPolicy check (effect_class="spend") against joined strictest scope across all items.
    # When invoked via MCP `_handle_tools_call`, ActionPolicy (including single-use
    # `_approval_token` verification and consumption) has already been enforced against
    # the exact MCP request args; avoid re-checking a consumed token here.
    ap_args = {
        "primitive": prim_id,
        "item_count": len(norm_items),
        "is_remote": is_remote,
        "max_usd_per_burst": eff_caps.max_usd_per_burst,
    }
    approval_request_id = ""
    if _action_policy_preapproved:
        ap_res: dict[str, Any] = {"allowed": True, "verdict": "permit_preapproved", "reasons": []}
    else:
        ap_res = cns_action_policy.evaluate_action_policy(
            root,
            actor=actor,
            profile=mcp_profile,
            tool="cns_micro_swarm_run",
            effect_class="spend",
            target_resource=f"micro_swarm:{prim_id}",
            scope_id=joined_scope,
            args=ap_args,
            approval_token=approval_token,
            consume_approval=bool(approval_token),
        )
        if (
            not bool(ap_res.get("allowed", False))
            and str(ap_res.get("verdict") or "") == "ask_human"
            and approval_token is None
        ):
            try:
                req_rec = cns_action_policy.request_action_approval(
                    root,
                    actor=actor,
                    profile=mcp_profile,
                    tool="cns_micro_swarm_run",
                    effect_class="spend",
                    target_resource=f"micro_swarm:{prim_id}",
                    scope_id=joined_scope,
                    args=ap_args,
                    reason=";".join(str(r) for r in (ap_res.get("reasons") or [])) or "micro_swarm_spend_requires_approval",
                    rule_ids=tuple(str(r) for r in (ap_res.get("matched_rules") or ap_res.get("rule_ids") or ())),
                )
                approval_request_id = str(req_rec.get("request_id") or "")
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("micro_swarm request_action_approval failed: %s", type(exc).__name__)
    action_policy_ok = bool(ap_res.get("allowed", False))

    # 6. Caps & schema check.
    caps_ok = (
        len(cap_errors) == 0
        and len(sanitized_items) <= eff_caps.max_agents
        and len(sanitized_items) <= eff_caps.max_calls
        and estimate["estimated_total_tokens"] <= eff_caps.max_total_tokens
    )
    schema_ok = True
    try:
        validate_schema_definition(schema)
    except MicroSwarmSchemaError:
        schema_ok = False
    caps_and_schema_ok = caps_ok and schema_ok

    # 7. Pre-flight atomic burst budget check (strict reservation per call happens under lock).
    budget_ok = (not eff_is_paid) or (estimate["estimated_cost_usd"] <= eff_caps.max_usd_per_burst + 1e-12)

    gate = evaluate_micro_swarm_dispatch_gate(
        explicit_opt_in=True,
        endpoint_ssrf_pinned_ok=ssrf_ok,
        replica_allowlisted_or_loopback=replica_allowlisted_ok,
        scope_allowed_for_endpoint=scope_all_ok,
        action_policy_allowed=action_policy_ok,
        atomic_budget_reserved=budget_ok,
        caps_and_schema_ok=caps_and_schema_ok,
        kill_switch_clear=True,
    )
    if gate != "dispatch_execute":
        err_msg = replica_err or scope_err or (
            ";".join(ap_res.get("reasons") or []) if not action_policy_ok else (
                ";".join(cap_errors) if cap_errors else gate
            )
        )
        summary: dict[str, Any] = {
            "ok": False,
            "burst_id": clean_burst_id,
            "primitive": prim_id,
            "mode": "denied",
            "gate_decision": gate,
            "error": err_msg,
            "item_count": len(norm_items),
            "succeeded": 0,
            "failed": 0,
            "truncated": 0,
            "aborted_kill_switch": 0,
            "batch_count": 0,
            "network_calls": 0,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "total_cache_read_tokens": 0,
            "total_cost_usd": 0.0,
            "estimated_cost_usd": estimate["estimated_cost_usd"],
            "estimated_historical_output_tokens": estimate["estimated_historical_output_tokens"],
            "estimated_historical_cost_usd": estimate["estimated_historical_cost_usd"],
            "historical_sample_count": estimate["historical_sample_count"],
            "estimate": estimate,
            "results": [],
            "suspicious_warning_count": 0,
            "redaction_count": total_redactions,
            "scope_id": joined_scope,
            "trust_tier": cns_security.MICRO_SWARM_TRUST_TIER,
            "mutation_authority": "none",
        }
        if approval_request_id:
            summary["request_id"] = approval_request_id
        if persist_summary:
            _persist_run_summary(root, summary)
        return summary

    # 8. Prefix-grouped batching by (shared_system_prefix_hash, replica_id).
    grouped = group_items_for_kv_cache(
        sanitized_items,
        default_system_prefix=eff_prefix,
        replica_router=eff_replica_router if has_pool else None,
        repo_id=root.name,
    )
    ordered_work: list[tuple[str, int, MicroSwarmItem, str, bool, bool]] = []
    for (p_hash, rep_id), entries in grouped:
        batch_key = f"{p_hash}:{rep_id}"
        for idx, item, assigned_rep, aff_hit, failover in entries:
            ordered_work.append((batch_key, idx, item, assigned_rep, aff_hit, failover))

    # Per-replica semaphores (always released in finally -> zero leaks).
    semaphores: dict[str, threading.Semaphore] = {}
    if has_pool and eff_replica_router is not None:
        for rep in eff_replica_router.replicas:
            semaphores[rep.replica_id] = threading.Semaphore(max(1, int(rep.max_slots)))
    else:
        default_slots = max(1, min(eff_caps.max_concurrency, DEFAULT_MAX_SLOTS_FOR_PROFILE))
        semaphores["default"] = threading.Semaphore(default_slots)

    # Atomic burst-level budget ledger (never overshoots max_usd_per_burst).
    budget_lock = threading.Lock()
    state_lock = threading.Lock()
    reserved_usd = 0.0
    spent_usd = 0.0
    abort_event = threading.Event()
    total_in_tok = 0
    total_out_tok = 0
    total_cache_tok = 0
    deadline = time.monotonic() + eff_caps.wall_timeout_seconds

    base_in_rate, base_out_rate, _base_pricing_src = _resolve_paid_rates_per_1k(
        is_paid=eff_is_paid,
        cost_per_1k_input_usd=cost_per_1k_input_usd,
        cost_per_1k_output_usd=cost_per_1k_output_usd,
        model=eff_est_model,
        provider=eff_est_provider,
        repo_root=root,
    )
    rate_cache: dict[str, tuple[float, float]] = {eff_est_model: (base_in_rate, base_out_rate)}

    def _estimate_item_worst_usd(item: MicroSwarmItem) -> float:
        if not eff_is_paid:
            return 0.0
        item_model = str(item.model_id or eff_est_model).strip()
        cached_pair = rate_cache.get(item_model)
        if cached_pair is None:
            ir, or_, _ps = _resolve_paid_rates_per_1k(
                is_paid=True,
                cost_per_1k_input_usd=cost_per_1k_input_usd,
                cost_per_1k_output_usd=cost_per_1k_output_usd,
                model=item_model,
                provider=eff_est_provider,
                repo_root=root,
            )
            cached_pair = (ir, or_)
            rate_cache[item_model] = cached_pair
        in_tok = _estimate_tokens(item.system_prefix) + _estimate_tokens(item.prompt)
        return round((in_tok / 1000.0) * cached_pair[0] + (eff_caps.max_output_tokens_per_call / 1000.0) * cached_pair[1], 8)

    def _execute_one(
        batch_key: str,
        item: MicroSwarmItem,
        assigned_rep: str,
        aff_hit: bool,
        failover: bool,
    ) -> MicroSwarmItemResult:
        nonlocal reserved_usd, spent_usd, total_in_tok, total_out_tok, total_cache_tok

        if abort_event.is_set():
            return MicroSwarmItemResult(
                agent_id=item.agent_id,
                role=item.role,
                model=item.model_id or (prof_spec.model if prof_spec else "unknown"),
                replica_id=assigned_rep,
                batch_key=batch_key,
                ok=False,
                status="aborted_kill_switch",
                parsed_output=None,
                fenced_text="",
                error="burst aborted",
                affinity_hit=aff_hit,
                failover=failover,
            )

        ks_now, ks_why = _is_kill_switch_active(root, kill_switch_check=kill_switch_check)
        if ks_now:
            abort_event.set()
            return MicroSwarmItemResult(
                agent_id=item.agent_id,
                role=item.role,
                model=item.model_id or (prof_spec.model if prof_spec else "unknown"),
                replica_id=assigned_rep,
                batch_key=batch_key,
                ok=False,
                status="aborted_kill_switch",
                parsed_output=None,
                fenced_text="",
                error=ks_why,
                affinity_hit=aff_hit,
                failover=failover,
            )

        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            abort_event.set()
            return MicroSwarmItemResult(
                agent_id=item.agent_id,
                role=item.role,
                model=item.model_id or (prof_spec.model if prof_spec else "unknown"),
                replica_id=assigned_rep,
                batch_key=batch_key,
                ok=False,
                status="wall_timeout_exceeded",
                parsed_output=None,
                fenced_text="",
                error="wall_timeout_seconds exceeded",
                affinity_hit=aff_hit,
                failover=failover,
            )

        with state_lock:
            if (total_in_tok + total_out_tok) >= eff_caps.max_total_tokens:
                return MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=item.model_id or (prof_spec.model if prof_spec else "unknown"),
                    replica_id=assigned_rep,
                    batch_key=batch_key,
                    ok=False,
                    status="token_cap_reached",
                    parsed_output=None,
                    fenced_text="",
                    error=f"max_total_tokens({eff_caps.max_total_tokens}) reached",
                    affinity_hit=aff_hit,
                    failover=failover,
                )

        # Acquire atomic burst budget reservation.
        worst_usd = _estimate_item_worst_usd(item)
        with budget_lock:
            if eff_is_paid and (spent_usd + reserved_usd + worst_usd) > (eff_caps.max_usd_per_burst + 1e-12):
                return MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=item.model_id or (prof_spec.model if prof_spec else "unknown"),
                    replica_id=assigned_rep,
                    batch_key=batch_key,
                    ok=False,
                    status="budget_cap_reached",
                    parsed_output=None,
                    fenced_text="",
                    error=f"burst budget cap ${eff_caps.max_usd_per_burst:.4f} would be exceeded",
                    affinity_hit=aff_hit,
                    failover=failover,
                )
            reserved_usd += worst_usd

        # Acquire replica semaphore (and live router slot if pool active).
        routed_rep_id = assigned_rep
        routed_replica: cns_replica_router.ReplicaSpec | None = None
        routed_slot_acquired = False
        sem = semaphores.get(assigned_rep) or semaphores.get("default")
        sem_acquired = False
        actual_cost = 0.0
        t0 = time.monotonic()
        try:
            if sem is not None:
                sem_acquired = sem.acquire(timeout=max(0.05, remaining))
                if not sem_acquired:
                    return MicroSwarmItemResult(
                        agent_id=item.agent_id,
                        role=item.role,
                        model=item.model_id or (prof_spec.model if prof_spec else "unknown"),
                        replica_id=assigned_rep,
                        batch_key=batch_key,
                        ok=False,
                        status="replica_slot_timeout",
                        parsed_output=None,
                        fenced_text="",
                        error="timed out waiting for replica slot",
                        affinity_hit=aff_hit,
                        failover=failover,
                    )

            # Re-check kill switch after waiting on semaphore.
            ks_after, ks_after_why = _is_kill_switch_active(root, kill_switch_check=kill_switch_check)
            if abort_event.is_set() or ks_after:
                abort_event.set()
                return MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=item.model_id or (prof_spec.model if prof_spec else "unknown"),
                    replica_id=assigned_rep,
                    batch_key=batch_key,
                    ok=False,
                    status="aborted_kill_switch",
                    parsed_output=None,
                    fenced_text="",
                    error=ks_after_why or "burst aborted",
                    affinity_hit=aff_hit,
                    failover=failover,
                )

            if has_pool and eff_replica_router is not None:
                dec = eff_replica_router.route(
                    scope_id=item.scope_id,
                    repo_id=root.name,
                    affinity_key=item.affinity_key or item.agent_id,
                    model_id=item.model_id,
                    acquire_slot=True,
                )
                if not dec.ok:
                    return MicroSwarmItemResult(
                        agent_id=item.agent_id,
                        role=item.role,
                        model=item.model_id or "unknown",
                        replica_id=dec.primary_replica_id or assigned_rep,
                        batch_key=batch_key,
                        ok=False,
                        status=dec.decision,
                        parsed_output=None,
                        fenced_text="",
                        error=dec.reason,
                        affinity_hit=False,
                        failover=False,
                    )
                routed_rep_id = dec.replica_id
                routed_replica = dec.replica
                routed_slot_acquired = dec.slot_acquired
                aff_hit = dec.affinity_hit
                failover = dec.failover

            call_timeout = max(0.1, min(eff_caps.wall_timeout_seconds, deadline - time.monotonic()))
            if llm_callable is not None:
                raw_res = llm_callable(
                    prompt=item.prompt,
                    system_prompt=item.system_prefix,
                    json_schema=schema,
                    max_tokens=eff_caps.max_output_tokens_per_call,
                    replica_id=routed_rep_id,
                    agent_id=item.agent_id,
                    role=item.role,
                    model=item.model_id or (routed_replica.model if routed_replica else "") or (prof_spec.model if prof_spec else ""),
                    timeout_seconds=call_timeout,
                    burst_id=clean_burst_id,
                )
            else:
                raw_res = cns_llm_router.route_llm_call(
                    root,
                    surface="micro_swarm",
                    prompt=item.prompt,
                    system_prompt=item.system_prefix,
                    profile_override=profile_override,
                    max_tokens=eff_caps.max_output_tokens_per_call,
                    json_schema=schema,
                    response_format_json=True,
                    enable_thinking=False,
                    timeout_seconds=max(1, int(math.ceil(call_timeout))),
                    actor=actor,
                    stage=prim_id,
                    replica_id=routed_rep_id,
                    replica_spec=routed_replica,
                    affinity_hit=aff_hit,
                    failover=failover,
                    local_lan_pin=eff_lan_pin,
                    burst_id=clean_burst_id,
                    max_usd_per_burst=eff_caps.max_usd_per_burst,
                    fail_closed_on_ledger_error=True,
                )

            norm = _extract_result_fields(raw_res)
            actual_cost = norm["cost_usd"]
            latency_ms = int(round((time.monotonic() - t0) * 1000))
            eff_model = (
                norm["model"]
                or item.model_id
                or (routed_replica.model if routed_replica else "")
                or (prof_spec.model if prof_spec else "unknown")
            )

            with state_lock:
                total_in_tok += norm["input_tokens"]
                total_out_tok += norm["output_tokens"]
                total_cache_tok += norm["cache_read_tokens"]

            if norm["truncated"]:
                if has_pool and eff_replica_router is not None:
                    eff_replica_router.record_failure(routed_rep_id)
                return MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=eff_model,
                    replica_id=routed_rep_id,
                    batch_key=batch_key,
                    ok=False,
                    status="truncated_max_tokens",
                    parsed_output=None,
                    fenced_text="",
                    input_tokens=norm["input_tokens"],
                    output_tokens=norm["output_tokens"],
                    cache_read_tokens=norm["cache_read_tokens"],
                    cost_usd=actual_cost,
                    latency_ms=latency_ms,
                    error=norm["error"] or "Completion truncated (MAX_TOKENS/length)",
                    affinity_hit=aff_hit,
                    failover=failover,
                )

            if not norm["ok"]:
                if has_pool and eff_replica_router is not None:
                    eff_replica_router.record_failure(routed_rep_id)
                return MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=eff_model,
                    replica_id=routed_rep_id,
                    batch_key=batch_key,
                    ok=False,
                    status=norm["status"] or "provider_error",
                    parsed_output=None,
                    fenced_text="",
                    input_tokens=norm["input_tokens"],
                    output_tokens=norm["output_tokens"],
                    cache_read_tokens=norm["cache_read_tokens"],
                    cost_usd=actual_cost,
                    latency_ms=latency_ms,
                    error=norm["error"] or "Provider call failed",
                    affinity_hit=aff_hit,
                    failover=failover,
                )

            # Strict schema validation (fail-loud).
            try:
                parsed_obj, _errs = validate_structured_output(
                    norm["text"],
                    schema,
                    finish_reason=norm["finish_reason"],
                    truncated=norm["truncated"],
                )
            except MicroSwarmError as exc:
                return MicroSwarmItemResult(
                    agent_id=item.agent_id,
                    role=item.role,
                    model=eff_model,
                    replica_id=routed_rep_id,
                    batch_key=batch_key,
                    ok=False,
                    status=exc.code,
                    parsed_output=None,
                    fenced_text="",
                    input_tokens=norm["input_tokens"],
                    output_tokens=norm["output_tokens"],
                    cache_read_tokens=norm["cache_read_tokens"],
                    cost_usd=actual_cost,
                    latency_ms=latency_ms,
                    error=str(exc),
                    affinity_hit=aff_hit,
                    failover=failover,
                )

            # Unconditional S5 quarantine (even in solo mode) — zero autonomous mutation authority.
            quarantined = cns_security.quarantine_micro_swarm_output(
                json.dumps(parsed_obj, ensure_ascii=False),
                agent_id=item.agent_id,
                role=item.role,
                model=eff_model,
                replica_id=routed_rep_id,
            )
            if has_pool and eff_replica_router is not None:
                eff_replica_router.record_success(routed_rep_id)
            return MicroSwarmItemResult(
                agent_id=item.agent_id,
                role=item.role,
                model=eff_model,
                replica_id=routed_rep_id,
                batch_key=batch_key,
                ok=True,
                status="ok",
                parsed_output=parsed_obj,
                fenced_text=quarantined["fenced_text"],
                trust_tier=cns_security.MICRO_SWARM_TRUST_TIER,
                mutation_authority="none",
                suspicious_warnings=tuple(quarantined["suspicious_warnings"]),
                input_tokens=norm["input_tokens"],
                output_tokens=norm["output_tokens"],
                cache_read_tokens=norm["cache_read_tokens"],
                cost_usd=actual_cost,
                latency_ms=latency_ms,
                affinity_hit=aff_hit,
                failover=failover,
            )
        finally:
            if routed_slot_acquired and eff_replica_router is not None:
                eff_replica_router.release_slot(routed_rep_id)
            if sem_acquired and sem is not None:
                sem.release()
            with budget_lock:
                reserved_usd = max(0.0, reserved_usd - worst_usd)
                spent_usd = round(spent_usd + actual_cost, 8)

    # Run prefix-grouped items through bounded ThreadPoolExecutor with non-blocking timeout shutdown.
    max_workers = max(1, min(eff_caps.max_concurrency, HARD_MAX_CONCURRENCY, max(1, len(ordered_work))))
    results_by_idx: dict[int, MicroSwarmItemResult] = {}
    if ordered_work:
        pool = ThreadPoolExecutor(max_workers=max_workers)
        timed_out = False
        try:
            pending: dict[Future[MicroSwarmItemResult], int] = {}
            for batch_key, orig_idx, item, assigned_rep, aff_hit, failover in ordered_work:
                fut = pool.submit(_execute_one, batch_key, item, assigned_rep, aff_hit, failover)
                pending[fut] = orig_idx
            while pending:
                timeout_left = deadline - time.monotonic()
                if timeout_left <= 0.0:
                    done: set[Future[MicroSwarmItemResult]] = set()
                else:
                    done, _not_done = wait(list(pending.keys()), timeout=timeout_left, return_when=FIRST_COMPLETED)
                if not done:
                    timed_out = True
                    abort_event.set()
                    for fut, orig_idx in list(pending.items()):
                        fut.cancel()
                        pending.pop(fut, None)
                        results_by_idx[orig_idx] = MicroSwarmItemResult(
                            agent_id=sanitized_items[orig_idx].agent_id,
                            role=sanitized_items[orig_idx].role,
                            model=sanitized_items[orig_idx].model_id or "unknown",
                            replica_id="default",
                            batch_key="",
                            ok=False,
                            status="wall_timeout_exceeded",
                            parsed_output=None,
                            fenced_text="",
                            error="wall_timeout_seconds exceeded",
                        )
                    break
                for fut in done:
                    orig_idx = pending.pop(fut)
                    try:
                        results_by_idx[orig_idx] = fut.result()
                    except Exception as exc:  # noqa: BLE001
                        results_by_idx[orig_idx] = MicroSwarmItemResult(
                            agent_id=sanitized_items[orig_idx].agent_id,
                            role=sanitized_items[orig_idx].role,
                            model=sanitized_items[orig_idx].model_id or "unknown",
                            replica_id="default",
                            batch_key="",
                            ok=False,
                            status="worker_exception",
                            parsed_output=None,
                            fenced_text="",
                            error=f"{type(exc).__name__}",
                        )
        finally:
            pool.shutdown(wait=not timed_out, cancel_futures=timed_out)

    ordered_results = [results_by_idx[i] for i in range(len(sanitized_items)) if i in results_by_idx]
    succeeded = sum(1 for r in ordered_results if r.ok)
    truncated = sum(1 for r in ordered_results if r.status == "truncated_max_tokens")
    aborted_ks = sum(1 for r in ordered_results if r.status == "aborted_kill_switch")
    failed = sum(1 for r in ordered_results if not r.ok)
    suspicious_count = sum(len(r.suspicious_warnings) for r in ordered_results)

    summary = {
        "ok": failed == 0,
        "burst_id": clean_burst_id,
        "primitive": prim_id,
        "mode": "execute",
        "gate_decision": gate,
        "item_count": len(norm_items),
        "succeeded": succeeded,
        "failed": failed,
        "truncated": truncated,
        "aborted_kill_switch": aborted_ks,
        "batch_count": len(grouped),
        "network_calls": sum(
            1 for r in ordered_results if r.status not in ("aborted_kill_switch", "budget_cap_reached", "wall_timeout_exceeded")
        ),
        "total_input_tokens": total_in_tok,
        "total_output_tokens": total_out_tok,
        "total_cache_read_tokens": total_cache_tok,
        "total_cost_usd": round(spent_usd, 8),
        "estimated_cost_usd": estimate["estimated_cost_usd"],
        "estimated_historical_output_tokens": estimate["estimated_historical_output_tokens"],
        "estimated_historical_cost_usd": estimate["estimated_historical_cost_usd"],
        "historical_sample_count": estimate["historical_sample_count"],
        "estimate": estimate,
        "results": ordered_results,
        "suspicious_warning_count": suspicious_count,
        "redaction_count": total_redactions,
        "scope_id": joined_scope,
        "trust_tier": cns_security.MICRO_SWARM_TRUST_TIER,
        "mutation_authority": "none",
    }
    if persist_summary:
        _persist_run_summary(root, summary)
    return summary


__all__ = [
    "CLOSED_ENDED_DECISION_PRIMITIVES",
    "DECISION_PASS_CONFIDENCE_THRESHOLD_FALLBACK",
    "DEFAULT_ENSEMBLE_OPTIONS",
    "DEFAULT_MAX_SLOTS_FOR_PROFILE",
    "DEFAULT_PAID_INPUT_USD_PER_1K_FALLBACK",
    "DEFAULT_PAID_OUTPUT_USD_PER_1K_FALLBACK",
    "DEFAULT_SYSTEM_PREFIXES",
    "GENERATIVE_ONLY_PRIMITIVES",
    "HARD_MAX_AGENTS_LOOPBACK",
    "HARD_MAX_AGENTS_REMOTE",
    "HARD_MAX_CALLS",
    "HARD_MAX_CONCURRENCY",
    "HARD_MAX_OUTPUT_TOKENS_PER_CALL",
    "HARD_MAX_WALL_TIMEOUT_SECONDS",
    "MAX_AGENTS_FALLBACK",
    "MAX_CALLS_FALLBACK",
    "MAX_CONCURRENCY_FALLBACK",
    "MAX_OUTPUT_TOKENS_PER_CALL_FALLBACK",
    "MAX_REGEX_PATTERN_LEN",
    "MAX_SCHEMA_DEPTH",
    "MAX_TOTAL_TOKENS_FALLBACK",
    "MAX_USD_PER_BURST_FALLBACK",
    "MAX_VALIDATION_TEXT_LEN",
    "MICRO_SWARM_DISPATCH_GATE_DECISIONS",
    "MicroSwarmCaps",
    "MicroSwarmError",
    "MicroSwarmItem",
    "MicroSwarmItemResult",
    "MicroSwarmSchemaError",
    "MicroSwarmTruncationError",
    "PRIMITIVE_NAMES",
    "PRIMITIVE_SCHEMAS",
    "RUN_SUMMARY_LOG_REL_KEY",
    "TRUNCATED_FINISH_REASONS",
    "WALL_TIMEOUT_SECONDS_FALLBACK",
    "build_decision_questions_for_primitive",
    "clamp_prompt_for_egress",
    "describe_micro_swarm_status",
    "estimate_micro_swarm_cost",
    "evaluate_micro_swarm_dispatch_gate",
    "group_items_for_kv_cache",
    "is_closed_ended_decision_primitive",
    "resolve_micro_swarm_caps",
    "resolve_primitive_schema",
    "run_micro_swarm",
    "scrub_prompt_sensitive_data",
    "validate_safe_regex_pattern",
    "validate_schema_definition",
    "validate_structured_output",
]
