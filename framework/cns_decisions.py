"""Domain-neutral Calibrated Decisions SPI & Monotonic Gate for SwarmCNS.

Pure Python 3.9+ standard library plus sibling Core modules (zero direct HTTP,
socket, or SSL imports). All decision outputs carry:
  - ``trust_tier = "unverified_decision"``
  - ``mutation_authority = "none"``
  - ``output_tokens = 0``

Remote calls delegate strictly through ``cns_llm_router.call_decision_api()``
so SSRF IP pinning, redirect blocking, circuit breaking, and FinOps micro-reserve
budget caps are inherited without duplication.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Mapping, Protocol, Sequence, Union, runtime_checkable

try:
    from _atomic import open_0600_append, open_nofollow_read
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import open_0600_append, open_nofollow_read  # type: ignore[no-redef]

try:
    import cns_secret_patterns
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_secret_patterns  # type: ignore[no-redef]

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Constants & Finite Gate Domains (DEC-00-01)
# ---------------------------------------------------------------------------

DECISION_TRUST_TIER: str = "unverified_decision"
DECISION_MUTATION_AUTHORITY: str = "none"

DET_VERDICTS: tuple[str, ...] = ("allow", "hold", "deny")
DECISION_BANDS: tuple[str, ...] = ("pass", "hold", "reject", "abstain")
DECISION_GATE_VERDICTS: tuple[str, ...] = (
    "deny_hard_det",
    "deny_kill_switch",
    "shadow_skip_no_egress",
    "shadow_log_only",
    "hold_hard_det",
    "deny_priv06_egress",
    "deny_budget",
    "deny_engine_unavailable",
    "hold_engine_unavailable",
    "deny_uncalibrated_or_low_conf",
    "hold_low_confidence",
    "escalate_reject",
    "hold_for_review",
    "allow_advisory_pass",
)
DENY_GATE_VERDICTS: frozenset[str] = frozenset(
    v for v in DECISION_GATE_VERDICTS if v.startswith("deny_")
)
HOLD_GATE_VERDICTS: frozenset[str] = frozenset(
    v for v in DECISION_GATE_VERDICTS if v.startswith("hold_")
)

EGRESS_RANKS: tuple[str, ...] = ("local_only", "zdr_only", "any")
EGRESS_RANK_ORDER: Mapping[str, int] = MappingProxyType(
    {
        "local_only": 0,
        "zdr_only": 1,
        "any": 2,
    }
)

DEFAULT_DECISION_MODEL: str = "gemini-decision-2"
DECISION_MAX_INPUT_TOKENS: int = 262_144
DECISION_INPUT_PER_1M_FALLBACK: float = 0.10
DECISION_MIN_QUESTIONS: int = 1
DECISION_MAX_QUESTIONS: int = 1_000
DECISION_MIN_OPTIONS: int = 2
DECISION_MAX_OPTIONS: int = 255
DECISION_INTERACTIVE_TIMEOUT_S: float = 2.0
DECISION_BATCH_TIMEOUT_S: float = 10.0
LOCAL_ECE_MAX: float = 0.05
LOCAL_CALIBRATION_MIN_N: int = 100

SHADOW_LOG_REL_PATH: str = ".cns-local/decision_shadow.jsonl"
_SHADOW_ALLOWED_FIELDS: frozenset[str] = frozenset(
    {
        "timestamp",
        "seam",
        "input_sha256",
        "questions_sha256",
        "provider",
        "model",
        "input_tokens",
        "output_tokens",
        "cost_usd",
        "latency_ms",
        "calibration_version",
        "calibrated",
        "egress_rank",
        "gate_verdict",
        "status",
        "answers_summary",
    }
)

_SAFE_SCOPE_RE = re.compile(r"^[a-z0-9_][a-z0-9._:-]{0,63}$")
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})


class DecisionInputTooLargeError(ValueError):
    """Raised locally when UTF-8-estimated input exceeds the model context window."""


class DecisionContractError(ValueError):
    """Raised when decision question, answer, or receipt contracts are violated."""


# ---------------------------------------------------------------------------
# Pure Finite Gate (3,072 states — exported to DecisionGateMatrix.lean)
# ---------------------------------------------------------------------------


def evaluate_decision_gate(
    det_verdict: str,
    kill_switch_clear: bool,
    privacy_egress_ok: bool,
    budget_ok: bool,
    engine_ok: bool,
    calibrated_ok: bool,
    shadow_mode: bool,
    band: str,
    confidence_ok: bool,
    action_is_autonomous: bool,
) -> str:
    """Pure finite 3,072-state monotonic decision gate (spec §7.2).

    Strict precedence:
      1. ``det_verdict == "deny"`` -> ``"deny_hard_det"`` (0 egress, 0 spend)
      2. ``not kill_switch_clear`` -> ``"deny_kill_switch"`` (0 egress, 0 spend)
      3. ``shadow_mode == True``: preserve ``det_verdict`` with zero behavioral
         change; never emit ``"allow_advisory_pass"``, ``"escalate_reject"``,
         ``"deny_priv06_egress"``, or ``"deny_budget"``.
      4. Active mode (``shadow_mode == False``): fail-closed tighten-only join.
    """
    det_norm = str(det_verdict or "").strip().lower()
    if det_norm not in DET_VERDICTS:
        raise ValueError(f"Invalid det_verdict {det_verdict!r}; expected one of {DET_VERDICTS}")
    band_norm = str(band or "").strip().lower()
    if band_norm not in DECISION_BANDS:
        raise ValueError(f"Invalid band {band!r}; expected one of {DECISION_BANDS}")

    k_ok = bool(kill_switch_clear)
    p_ok = bool(privacy_egress_ok)
    b_ok = bool(budget_ok)
    e_ok = bool(engine_ok)
    c_ok = bool(calibrated_ok)
    s_mode = bool(shadow_mode)
    cf_ok = bool(confidence_ok)
    auto = bool(action_is_autonomous)

    if det_norm == "deny":
        return "deny_hard_det"
    if not k_ok:
        return "deny_kill_switch"
    if s_mode:
        if not p_ok or not b_ok:
            return "hold_hard_det" if det_norm == "hold" else "shadow_skip_no_egress"
        return "hold_hard_det" if det_norm == "hold" else "shadow_log_only"
    if not p_ok:
        return "deny_priv06_egress"
    if not b_ok:
        return "deny_budget"
    if not e_ok:
        return "deny_engine_unavailable" if auto else "hold_engine_unavailable"
    if not c_ok or not cf_ok or band_norm == "abstain":
        return "deny_uncalibrated_or_low_conf" if auto else "hold_low_confidence"
    if band_norm == "reject":
        return "escalate_reject"
    if det_norm == "hold":
        return "hold_hard_det"
    if band_norm == "hold":
        return "hold_for_review"
    return "allow_advisory_pass"


# ---------------------------------------------------------------------------
# Egress Lattice & Pre-Egress Privacy Policy
# ---------------------------------------------------------------------------


def clamp_effective_egress_rank(
    max_egress_rank: str = "any",
    *,
    contains_free_text_external: bool = False,
) -> str:
    """Compute effective egress rank with unconditional free-text clamping.

    Unknown values fail closed to ``"local_only"``. When
    ``contains_free_text_external=True``, the cap is unconditionally clamped
    to at most ``"zdr_only"`` (rank 1), blocking ``"any"`` even on ``public``.
    """
    norm = str(max_egress_rank or "local_only").strip().lower()
    if norm not in EGRESS_RANK_ORDER:
        return "local_only"
    rank = EGRESS_RANK_ORDER[norm]
    if contains_free_text_external:
        rank = min(rank, EGRESS_RANK_ORDER["zdr_only"])
    return EGRESS_RANKS[rank]


def check_privacy_egress(
    scope_id: str,
    policy_ctx: Mapping[str, Any] | None = None,
    *,
    max_egress_rank: str = "any",
    contains_free_text_external: bool = False,
    provider_is_loopback: bool = False,
) -> tuple[bool, str, str]:
    """Fail-closed PRIV-06 egress check returning ``(allowed, effective_rank, reason)``."""
    ctx = policy_ctx if isinstance(policy_ctx, Mapping) else {}
    eff_rank = clamp_effective_egress_rank(
        max_egress_rank,
        contains_free_text_external=contains_free_text_external,
    )
    norm_scope = str(scope_id or "").strip().lower()
    if not norm_scope or not _SAFE_SCOPE_RE.fullmatch(norm_scope):
        norm_scope = "local_private"

    if ctx.get("opaque_mount") or ctx.get("encrypted_mount") or norm_scope in ("encrypted", "opaque"):
        if not provider_is_loopback:
            return False, eff_rank, f"remote_blocks_opaque_or_encrypted_scope:{norm_scope}"

    if provider_is_loopback:
        return True, eff_rank, "loopback_ok"

    if eff_rank == "local_only":
        return False, eff_rank, "egress_rank_local_only"

    if norm_scope == "local_private":
        return False, eff_rank, "remote_blocks_local_private"

    if contains_free_text_external and ctx.get("owner_external_free_text_opt_in") is False:
        return False, eff_rank, "owner_external_free_text_opt_in_denied"

    zdr_policy_ref = str(ctx.get("zdr_policy_ref") or "").strip()
    zdr_attested = (ctx.get("zdr_attested") is True) and bool(zdr_policy_ref)
    owner_auth_private = ctx.get("owner_authorized_remote_private") is True

    if norm_scope == "public":
        if eff_rank == "zdr_only" or contains_free_text_external:
            if not zdr_attested:
                return False, eff_rank, "zdr_attestation_required"
        return True, eff_rank, "public_egress_ok"

    if norm_scope in ("repo_private", "private"):
        if not zdr_attested:
            return False, eff_rank, "zdr_attestation_required_for_repo_private"
        if not owner_auth_private:
            return False, eff_rank, "owner_authorization_required_for_repo_private"
        return True, eff_rank, "repo_private_zdr_ok"

    return False, eff_rank, f"remote_blocks_unknown_scope:{norm_scope}"


# ---------------------------------------------------------------------------
# Typed Question / Answer / Result Primitives
# ---------------------------------------------------------------------------


def _require_nonempty_str(value: str, label: str) -> str:
    clean = str(value or "").strip()
    if not clean:
        raise DecisionContractError(f"{label} must be a non-empty string")
    return clean


def _validate_prob(value: float, label: str) -> float:
    if isinstance(value, bool):
        raise DecisionContractError(f"{label} must be a float, not bool")
    num = float(value)
    if not math.isfinite(num) or num < 0.0 or num > 1.0:
        raise DecisionContractError(f"{label} must be in [0.0, 1.0]; got {value!r}")
    return num


@dataclass(frozen=True)
class NoulQuestion:
    id: str
    instructions: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _require_nonempty_str(self.id, "NoulQuestion.id"))
        object.__setattr__(
            self,
            "instructions",
            _require_nonempty_str(self.instructions, "NoulQuestion.instructions"),
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "noul",
            "instructions": self.instructions,
        }


@dataclass(frozen=True)
class ChoiceQuestion:
    id: str
    instructions: str
    criteria: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _require_nonempty_str(self.id, "ChoiceQuestion.id"))
        object.__setattr__(
            self,
            "instructions",
            _require_nonempty_str(self.instructions, "ChoiceQuestion.instructions"),
        )
        if not isinstance(self.criteria, Mapping):
            raise DecisionContractError("ChoiceQuestion.criteria must be a mapping")
        count = len(self.criteria)
        if count < DECISION_MIN_OPTIONS or count > DECISION_MAX_OPTIONS:
            raise DecisionContractError(
                f"ChoiceQuestion.criteria must contain {DECISION_MIN_OPTIONS}..{DECISION_MAX_OPTIONS} options; got {count}"
            )
        frozen = {
            _require_nonempty_str(str(k), "ChoiceQuestion option key"): str(v or "").strip()
            for k, v in self.criteria.items()
        }
        object.__setattr__(self, "criteria", MappingProxyType(frozen))

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "choice",
            "instructions": self.instructions,
            "criteria": dict(self.criteria),
        }


@dataclass(frozen=True)
class ScoreQuestion:
    id: str
    instructions: str
    criteria: Sequence[str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _require_nonempty_str(self.id, "ScoreQuestion.id"))
        object.__setattr__(
            self,
            "instructions",
            _require_nonempty_str(self.instructions, "ScoreQuestion.instructions"),
        )
        if isinstance(self.criteria, (str, bytes)) or not isinstance(self.criteria, Sequence):
            raise DecisionContractError("ScoreQuestion.criteria must be a sequence of level descriptions")
        count = len(self.criteria)
        if count < DECISION_MIN_OPTIONS or count > DECISION_MAX_OPTIONS:
            raise DecisionContractError(
                f"ScoreQuestion.criteria must contain {DECISION_MIN_OPTIONS}..{DECISION_MAX_OPTIONS} levels; got {count}"
            )
        levels = tuple(_require_nonempty_str(str(item), "ScoreQuestion level") for item in self.criteria)
        object.__setattr__(self, "criteria", levels)

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "score",
            "instructions": self.instructions,
            "criteria": list(self.criteria),
        }


DecisionQuestion = Union[NoulQuestion, ChoiceQuestion, ScoreQuestion]


@dataclass(frozen=True)
class NoulAnswer:
    id: str
    noul: float
    confidence: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _require_nonempty_str(self.id, "NoulAnswer.id"))
        object.__setattr__(self, "noul", _validate_prob(self.noul, "NoulAnswer.noul"))
        object.__setattr__(self, "confidence", _validate_prob(self.confidence, "NoulAnswer.confidence"))


@dataclass(frozen=True)
class ChoiceAnswer:
    id: str
    choice: str
    probabilities: Mapping[str, float]
    confidence: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _require_nonempty_str(self.id, "ChoiceAnswer.id"))
        object.__setattr__(self, "choice", _require_nonempty_str(self.choice, "ChoiceAnswer.choice"))
        object.__setattr__(self, "confidence", _validate_prob(self.confidence, "ChoiceAnswer.confidence"))
        if not isinstance(self.probabilities, Mapping):
            raise DecisionContractError("ChoiceAnswer.probabilities must be a mapping")
        probs = {str(k): _validate_prob(v, f"ChoiceAnswer.probabilities[{k!r}]") for k, v in self.probabilities.items()}
        object.__setattr__(self, "probabilities", MappingProxyType(probs))


@dataclass(frozen=True)
class ScoreAnswer:
    id: str
    score: float
    probabilities: Mapping[str, float]
    confidence: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _require_nonempty_str(self.id, "ScoreAnswer.id"))
        if isinstance(self.score, bool) or not math.isfinite(float(self.score)):
            raise DecisionContractError(f"ScoreAnswer.score must be finite float; got {self.score!r}")
        object.__setattr__(self, "score", float(self.score))
        object.__setattr__(self, "confidence", _validate_prob(self.confidence, "ScoreAnswer.confidence"))
        if not isinstance(self.probabilities, Mapping):
            raise DecisionContractError("ScoreAnswer.probabilities must be a mapping")
        probs = {str(k): _validate_prob(v, f"ScoreAnswer.probabilities[{k!r}]") for k, v in self.probabilities.items()}
        object.__setattr__(self, "probabilities", MappingProxyType(probs))


DecisionAnswer = Union[NoulAnswer, ChoiceAnswer, ScoreAnswer]


@dataclass(frozen=True)
class DecisionResult:
    ok: bool
    provider: str
    model: str
    calibrated: bool
    status: str
    input_sha256: str
    questions_sha256: str
    answers: Mapping[str, DecisionAnswer] = field(default_factory=dict)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    trust_tier: str = DECISION_TRUST_TIER
    mutation_authority: str = DECISION_MUTATION_AUTHORITY
    egress_rank: str = "local_only"
    gate_verdict: str = ""
    redaction_count: int = 0
    calibration_version: str = ""
    error: str = ""

    def __post_init__(self) -> None:
        if self.trust_tier != DECISION_TRUST_TIER:
            raise DecisionContractError(
                f"DecisionResult.trust_tier must be {DECISION_TRUST_TIER!r}; got {self.trust_tier!r}"
            )
        if self.mutation_authority != DECISION_MUTATION_AUTHORITY:
            raise DecisionContractError(
                f"DecisionResult.mutation_authority must be {DECISION_MUTATION_AUTHORITY!r}; got {self.mutation_authority!r}"
            )
        if int(self.output_tokens) != 0:
            raise DecisionContractError(
                f"DecisionResult.output_tokens must be 0 for calibrated decisions; got {self.output_tokens!r}"
            )
        if int(self.input_tokens) < 0:
            raise DecisionContractError("DecisionResult.input_tokens must be >= 0")
        object.__setattr__(self, "input_tokens", int(self.input_tokens))
        object.__setattr__(self, "output_tokens", 0)
        cost = float(self.cost_usd)
        object.__setattr__(self, "cost_usd", max(0.0, cost) if math.isfinite(cost) else 0.0)
        lat = float(self.latency_ms)
        object.__setattr__(self, "latency_ms", max(0.0, lat) if math.isfinite(lat) else 0.0)
        object.__setattr__(self, "answers", MappingProxyType(dict(self.answers or {})))


@runtime_checkable
class DecisionsEngine(Protocol):
    def evaluate(
        self,
        shared_input: str,
        questions: Sequence[DecisionQuestion],
        *,
        scope_id: str,
        policy_ctx: Mapping[str, Any],
        max_egress_rank: str = "any",
        contains_free_text_external: bool = False,
        timeout_s: float = DECISION_INTERACTIVE_TIMEOUT_S,
    ) -> DecisionResult:
        ...


def validate_questions(questions: Sequence[DecisionQuestion]) -> list[DecisionQuestion]:
    if isinstance(questions, (str, bytes)) or not isinstance(questions, Sequence):
        raise DecisionContractError("questions must be a sequence of DecisionQuestion objects")
    count = len(questions)
    if count < DECISION_MIN_QUESTIONS or count > DECISION_MAX_QUESTIONS:
        raise DecisionContractError(
            f"questions length must be in [{DECISION_MIN_QUESTIONS}, {DECISION_MAX_QUESTIONS}]; got {count}"
        )
    seen_ids: set[str] = set()
    validated: list[DecisionQuestion] = []
    for q in questions:
        if not isinstance(q, (NoulQuestion, ChoiceQuestion, ScoreQuestion)):
            raise DecisionContractError(f"Unsupported question type: {type(q).__name__}")
        if q.id in seen_ids:
            raise DecisionContractError(f"Duplicate question id: {q.id!r}")
        seen_ids.add(q.id)
        validated.append(q)
    return validated


def canonical_input_sha256(scrubbed_text: str) -> str:
    return hashlib.sha256(str(scrubbed_text or "").encode("utf-8")).hexdigest()


def canonical_questions_sha256(questions: Sequence[DecisionQuestion]) -> str:
    payload = [q.to_payload() for q in questions]
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Three-Stage Pre-Egress Scrubber (NFKC + Placeholders + Zero-Exemption Rescan)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScrubResult:
    ok: bool
    scrubbed_text: str
    replacement_count: int
    residual_hits: tuple[str, ...] = ()


def _replace_with_numbered_placeholder(
    text: str,
    pattern: re.Pattern[str],
    prefix: str,
    *,
    predicate: Callable[[str], bool] | None = None,
) -> tuple[str, int]:
    """Replace matches deterministically with ``[<prefix>_1]``, ``[<prefix>_2]``, ...

    The ephemeral mapping stays strictly in RAM inside this function and is
    discarded on return (never logged or persisted).
    """
    local_map: dict[str, str] = {}
    hits = 0

    def _repl(match: re.Match[str]) -> str:
        nonlocal hits
        raw = match.group(0)
        if predicate is not None and not predicate(raw):
            return raw
        key = raw.strip().lower()
        placeholder = local_map.get(key)
        if placeholder is None:
            placeholder = f"[{prefix}_{len(local_map) + 1}]"
            local_map[key] = placeholder
        hits += 1
        return placeholder

    return pattern.sub(_repl, text), hits


def scrub_with_placeholders(text: str | None) -> ScrubResult:
    """Three-stage pre-egress scrubber (spec §5.2).

    Stage 1: Strip ANSI/OSC/bidi/tag chars via ``cns_security.sanitize_untrusted_text``,
             apply Unicode NFKC normalization, and re-sanitize so fullwidth
             breakouts normalized into ASCII tags are neutralized.
    Stage 2: Replace secrets, replica secrets, enclave URIs, URLs, SSNs,
             Luhn-valid PANs, emails, and US phones with deterministic
             per-request placeholders (``[URL_1]``, ``[SSN_1]``, ``[PAN_1]``,
             ``[EMAIL_1]``, ``[PHONE_1]``). Reverse maps remain strictly
             ephemeral in RAM and are immediately discarded.
    Stage 3: Zero-exemption fail-closed re-scan via ``has_raw_credential()``,
             ``scan_secrets()``, and ``scan_pii()``. Any remaining hit aborts
             egress (``ok=False``, empty ``scrubbed_text``).
    """
    # Stage 1: escape/bidi/tag stripping + NFKC + second pass for normalized tags.
    raw = str(text or "")
    s1 = cns_security.sanitize_untrusted_text(raw)
    s1 = unicodedata.normalize("NFKC", s1)
    s1 = cns_security.sanitize_untrusted_text(s1)

    # Stage 2: credential & deterministic placeholder substitution.
    cleaned, total = cns_secret_patterns.redact_secret_tokens(s1, replacement="[REDACTED]")
    cleaned, rep_hits = cns_secret_patterns.redact_replica_secrets_with_count(cleaned)
    total += int(rep_hits)
    cleaned, enc_hits = cns_secret_patterns.ENCLAVE_URI_PATTERN.subn("[REDACTED_ENCLAVE_URI]", cleaned)
    total += int(enc_hits)

    # Replace URLs before emails/phones so userinfo or query tokens become [URL_N] cleanly.
    cleaned, url_hits = _replace_with_numbered_placeholder(cleaned, cns_secret_patterns.URL_PATTERN, "URL")
    total += url_hits

    pii_map = dict(cns_secret_patterns.PII_PATTERNS)
    ssn_pat = pii_map.get("US SSN")
    if ssn_pat is not None:
        cleaned, ssn_hits = _replace_with_numbered_placeholder(cleaned, ssn_pat, "SSN")
        total += ssn_hits

    pan_pat = pii_map.get("Payment card PAN")
    if pan_pat is not None:
        cleaned, pan_hits = _replace_with_numbered_placeholder(
            cleaned,
            pan_pat,
            "PAN",
            predicate=lambda m: cns_secret_patterns._luhn_valid(re.sub(r"\D", "", m)),
        )
        total += pan_hits

    email_pat = pii_map.get("Email address")
    if email_pat is not None:
        cleaned, email_hits = _replace_with_numbered_placeholder(cleaned, email_pat, "EMAIL")
        total += email_hits

    phone_pat = pii_map.get("US phone number")
    if phone_pat is not None:
        cleaned, phone_hits = _replace_with_numbered_placeholder(cleaned, phone_pat, "PHONE")
        total += phone_hits

    # Stage 3: zero-exemption fail-closed re-scan.
    residual: list[str] = []
    if cns_secret_patterns.has_raw_credential(cleaned):
        residual.append("raw_credential")
    for hit in cns_secret_patterns.scan_secrets(cleaned):
        residual.append(f"secret:{hit.get('kind', 'unknown')}")
    for hit in cns_secret_patterns.scan_pii(cleaned):
        residual.append(f"pii:{hit.get('kind', 'unknown')}")
    if residual:
        return ScrubResult(
            ok=False,
            scrubbed_text="",
            replacement_count=total,
            residual_hits=tuple(dict.fromkeys(residual)),
        )
    return ScrubResult(
        ok=True,
        scrubbed_text=cleaned,
        replacement_count=total,
        residual_hits=(),
    )


def fence_decision_input(
    scrubbed_text: str,
    *,
    kind: str = "decision_context",
    author: str = "external",
) -> str:
    """Wrap untrusted scrubbed shared input inside XML quarantine tags."""
    return cns_security.fence_untrusted(
        scrubbed_text,
        kind=kind,
        author=author,
        trust_tier=DECISION_TRUST_TIER,
    )


# ---------------------------------------------------------------------------
# Dynamic UTF-8 Byte Micro-Reserve Formula (spec §6)
# ---------------------------------------------------------------------------


def compute_decision_micro_reserve(
    payload_utf8_bytes: bytes,
    num_questions: int,
    *,
    model_max_input_tokens: int = DECISION_MAX_INPUT_TOKENS,
    input_per_1m: float = DECISION_INPUT_PER_1M_FALLBACK,
) -> dict[str, Any]:
    """Compute exact conservative UTF-8-byte dynamic micro-reserve (spec §6)."""
    if num_questions < DECISION_MIN_QUESTIONS or num_questions > DECISION_MAX_QUESTIONS:
        raise DecisionContractError(
            f"num_questions must be in [{DECISION_MIN_QUESTIONS}, {DECISION_MAX_QUESTIONS}]; got {num_questions}"
        )
    est_input_tokens = math.ceil(len(payload_utf8_bytes) / 2.5) + (int(num_questions) * 32)
    if est_input_tokens > int(model_max_input_tokens):
        raise DecisionInputTooLargeError(
            f"Estimated input tokens ({est_input_tokens}) exceed model limit ({model_max_input_tokens})"
        )
    input_rate_per_token = float(input_per_1m) / 1_000_000.0
    max_window_ceiling_usd = (
        math.ceil(int(model_max_input_tokens) * input_rate_per_token * 1_000_000) / 1_000_000
    )
    reserve_usd = min(
        math.ceil(est_input_tokens * 1.15) * input_rate_per_token + 0.0001,
        max_window_ceiling_usd,
    )
    return {
        "est_input_tokens": int(est_input_tokens),
        "model_max_input_tokens": int(model_max_input_tokens),
        "input_per_1m": float(input_per_1m),
        "max_window_ceiling_usd": float(max_window_ceiling_usd),
        "reserve_usd": round(float(reserve_usd), 8),
    }


# ---------------------------------------------------------------------------
# Local ECE Calibration Receipt Verifier (0o600, non-symlinked)
# ---------------------------------------------------------------------------


def verify_calibration_receipt(
    receipt_path: Path | str | None,
    *,
    expected_model_digest: str = "",
    max_ece: float = LOCAL_ECE_MAX,
    min_n: int = LOCAL_CALIBRATION_MIN_N,
) -> tuple[bool, str, str]:
    """Verify a non-symlinked ``0o600`` local ECE calibration receipt.

    Returns ``(calibrated_ok, calibration_version, reason)``.
    """
    if receipt_path is None:
        return False, "", "missing_receipt"
    path = Path(receipt_path)
    if path.is_symlink():
        return False, "", "receipt_is_symlink"
    try:
        with open_nofollow_read(path) as fd:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                return False, "", "receipt_not_regular_file"
            mode = stat.S_IMODE(st.st_mode)
            if mode != 0o600:
                return False, "", f"receipt_insecure_mode:{oct(mode)}"
            raw = os.read(fd, 65_536)
    except OSError as exc:
        return False, "", f"receipt_unreadable:{exc.__class__.__name__}"

    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False, "", "receipt_invalid_json"
    if not isinstance(doc, Mapping):
        return False, "", "receipt_not_object"

    ece_raw = doc.get("ece")
    n_raw = doc.get("n")
    digest = str(doc.get("model_digest") or "").strip()
    measured_at = str(doc.get("measured_at") or "").strip()

    if isinstance(ece_raw, bool) or not isinstance(ece_raw, (int, float)):
        return False, "", "receipt_missing_ece"
    ece = float(ece_raw)
    if not math.isfinite(ece) or ece < 0.0 or ece > float(max_ece):
        return False, "", f"receipt_ece_above_limit:{ece}"
    if isinstance(n_raw, bool) or not isinstance(n_raw, int) or n_raw < int(min_n):
        return False, "", f"receipt_sample_count_too_low:{n_raw}"
    if not digest:
        return False, "", "receipt_missing_model_digest"
    if expected_model_digest and digest != str(expected_model_digest).strip():
        return False, "", "receipt_model_digest_mismatch"
    if not measured_at:
        return False, "", "receipt_missing_measured_at"

    return True, f"ece:{ece:.4f}:n={n_raw}", "ok"


# ---------------------------------------------------------------------------
# Shadow-Mode Provenance-Only JSONL Writer (0o600, zero plaintext)
# ---------------------------------------------------------------------------


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _summarize_answers_numeric(answers: Mapping[str, DecisionAnswer]) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for qid, ans in answers.items():
        if isinstance(ans, NoulAnswer):
            summary[qid] = {
                "type": "noul",
                "noul": round(ans.noul, 6),
                "confidence": round(ans.confidence, 6),
            }
        elif isinstance(ans, ChoiceAnswer):
            summary[qid] = {
                "type": "choice",
                "choice": ans.choice,
                "probabilities": {k: round(v, 6) for k, v in ans.probabilities.items()},
                "confidence": round(ans.confidence, 6),
            }
        elif isinstance(ans, ScoreAnswer):
            summary[qid] = {
                "type": "score",
                "score": round(ans.score, 6),
                "probabilities": {k: round(v, 6) for k, v in ans.probabilities.items()},
                "confidence": round(ans.confidence, 6),
            }
    return summary


def write_shadow_record(
    repo_root: Path | str,
    result: DecisionResult,
    *,
    seam: str,
    gate_verdict: str = "",
    shadow_path: Path | str | None = None,
) -> Path:
    """Append a strictly provenance-only ``0o600`` JSONL record to ``decision_shadow.jsonl``."""
    target = (
        Path(shadow_path)
        if shadow_path is not None
        else Path(repo_root).expanduser().resolve() / SHADOW_LOG_REL_PATH
    )
    if target.is_symlink():
        raise DecisionContractError(f"Refusing to write shadow log to symlink: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass

    record: dict[str, Any] = {
        "timestamp": _utc_iso_now(),
        "seam": str(seam or "unspecified").strip(),
        "input_sha256": str(result.input_sha256),
        "questions_sha256": str(result.questions_sha256),
        "provider": str(result.provider),
        "model": str(result.model),
        "input_tokens": int(result.input_tokens),
        "output_tokens": 0,
        "cost_usd": round(float(result.cost_usd), 8),
        "latency_ms": round(float(result.latency_ms), 3),
        "calibration_version": str(result.calibration_version),
        "calibrated": bool(result.calibrated),
        "egress_rank": str(result.egress_rank),
        "gate_verdict": str(gate_verdict or result.gate_verdict),
        "status": str(result.status),
        "answers_summary": _summarize_answers_numeric(result.answers),
    }
    # Double-check allowlist guarantee (zero raw text fields ever persisted).
    filtered = {k: v for k, v in record.items() if k in _SHADOW_ALLOWED_FIELDS}
    line = json.dumps(filtered, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"

    with open_0600_append(target) as fd:
        os.write(fd, line.encode("utf-8"))
    return target


# ---------------------------------------------------------------------------
# Response Parsing Helpers
# ---------------------------------------------------------------------------


def _parse_answers_from_payload(
    questions: Sequence[DecisionQuestion],
    raw_answers: Any,
) -> dict[str, DecisionAnswer]:
    parsed: dict[str, DecisionAnswer] = {}
    q_by_id = {q.id: q for q in questions}
    items: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(raw_answers, Mapping):
        for qid, val in raw_answers.items():
            if isinstance(val, Mapping):
                items.append((str(qid), val))
    elif isinstance(raw_answers, Sequence) and not isinstance(raw_answers, (str, bytes)):
        for entry in raw_answers:
            if isinstance(entry, Mapping) and entry.get("id"):
                items.append((str(entry["id"]), entry))
    else:
        raise DecisionContractError("Malformed answers payload: expected mapping or list")

    for qid, item in items:
        q = q_by_id.get(qid)
        if q is None:
            continue
        if isinstance(q, NoulQuestion):
            noul = float(item.get("noul", 0.0))
            conf = float(item.get("confidence", max(noul, 1.0 - noul)))
            parsed[qid] = NoulAnswer(id=qid, noul=noul, confidence=conf)
        elif isinstance(q, ChoiceQuestion):
            probs_raw = item.get("probabilities") or {}
            if not isinstance(probs_raw, Mapping):
                raise DecisionContractError(f"ChoiceAnswer {qid!r} missing probabilities mapping")
            probs = {str(k): float(v) for k, v in probs_raw.items()}
            choice = str(item.get("choice") or (max(probs, key=probs.__getitem__) if probs else ""))
            conf = float(item.get("confidence", max(probs.values()) if probs else 0.0))
            parsed[qid] = ChoiceAnswer(id=qid, choice=choice, probabilities=probs, confidence=conf)
        elif isinstance(q, ScoreQuestion):
            probs_raw = item.get("probabilities") or {}
            if not isinstance(probs_raw, Mapping):
                raise DecisionContractError(f"ScoreAnswer {qid!r} missing probabilities mapping")
            probs = {str(k): float(v) for k, v in probs_raw.items()}
            score = float(item.get("score", 0.0))
            # Preserve spread-aware clustering confidence when provided; fallback to max(probs).
            conf = float(item.get("confidence", max(probs.values()) if probs else 0.0))
            parsed[qid] = ScoreAnswer(id=qid, score=score, probabilities=probs, confidence=conf)
    return parsed


# ---------------------------------------------------------------------------
# Built-In Adapters
# ---------------------------------------------------------------------------


class DeterministicFallbackEngine:
    """Default ``$0`` offline engine returning ``status="abstain"`` with zero network."""

    provider: str = "deterministic_fallback"
    model: str = "offline-fallback"
    calibrated: bool = False

    def __init__(self, *, baseline_answers: Mapping[str, DecisionAnswer] | None = None) -> None:
        self._baseline_answers = dict(baseline_answers or {})

    def evaluate(
        self,
        shared_input: str,
        questions: Sequence[DecisionQuestion],
        *,
        scope_id: str = "public",
        policy_ctx: Mapping[str, Any] | None = None,
        max_egress_rank: str = "local_only",
        contains_free_text_external: bool = False,
        timeout_s: float = DECISION_INTERACTIVE_TIMEOUT_S,
    ) -> DecisionResult:
        t0 = time.monotonic()
        qs = validate_questions(questions)
        eff_rank = clamp_effective_egress_rank(
            max_egress_rank,
            contains_free_text_external=contains_free_text_external,
        )
        scrub = scrub_with_placeholders(shared_input)
        in_sha = canonical_input_sha256(scrub.scrubbed_text if scrub.ok else "")
        q_sha = canonical_questions_sha256(qs)
        answers = {q.id: self._baseline_answers[q.id] for q in qs if q.id in self._baseline_answers}
        return DecisionResult(
            ok=False,
            provider=self.provider,
            model=self.model,
            calibrated=False,
            status="abstain" if scrub.ok else "deny_pii_or_secret",
            input_sha256=in_sha,
            questions_sha256=q_sha,
            answers=answers,
            input_tokens=0,
            output_tokens=0,
            cost_usd=0.0,
            latency_ms=(time.monotonic() - t0) * 1000.0,
            trust_tier=DECISION_TRUST_TIER,
            mutation_authority=DECISION_MUTATION_AUTHORITY,
            egress_rank=eff_rank,
            redaction_count=scrub.replacement_count,
            error="" if scrub.ok else f"residual_pii_or_secret:{','.join(scrub.residual_hits)}",
        )


class GeminiDecisionAdapter:
    """Opt-in remote calibrated decision adapter delegating strictly to ``cns_llm_router``."""

    provider: str = "gemini"

    def __init__(
        self,
        *,
        repo_root: Path | str | None = None,
        model: str = DEFAULT_DECISION_MODEL,
        api_key_env: str = "GEMINI_API_KEY",
        is_batch: bool = False,
        max_usd_per_batch: float | None = None,
        burst_id: str = "",
        card_uid: str = "",
        caps_cfg: Mapping[str, Any] | None = None,
        fence_kind: str = "decision_context",
        calibration_version: str = "gemini-decision-2-v1",
        router_caller: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.repo_root = Path(repo_root) if repo_root is not None else None
        self.model = str(model or DEFAULT_DECISION_MODEL).strip()
        self.api_key_env = str(api_key_env or "GEMINI_API_KEY").strip()
        self.is_batch = bool(is_batch)
        self.max_usd_per_batch = max_usd_per_batch
        self.burst_id = str(burst_id or "")
        self.card_uid = str(card_uid or "")
        self.caps_cfg = dict(caps_cfg) if isinstance(caps_cfg, Mapping) else None
        self.fence_kind = str(fence_kind or "decision_context")
        self.calibration_version = str(calibration_version or "gemini-decision-2-v1")
        self._router_caller = router_caller

    def evaluate(
        self,
        shared_input: str,
        questions: Sequence[DecisionQuestion],
        *,
        scope_id: str,
        policy_ctx: Mapping[str, Any],
        max_egress_rank: str = "any",
        contains_free_text_external: bool = False,
        timeout_s: float = DECISION_INTERACTIVE_TIMEOUT_S,
    ) -> DecisionResult:
        t0 = time.monotonic()
        qs = validate_questions(questions)
        q_sha = canonical_questions_sha256(qs)

        # Fail-closed privacy/egress check BEFORE scrubbing output leaves machine or router is called.
        egress_ok, eff_rank, egress_reason = check_privacy_egress(
            scope_id,
            policy_ctx,
            max_egress_rank=max_egress_rank,
            contains_free_text_external=contains_free_text_external,
            provider_is_loopback=False,
        )
        if not egress_ok:
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=False,
                status="deny_priv06_egress",
                input_sha256=canonical_input_sha256(""),
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                gate_verdict="deny_priv06_egress",
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=egress_reason,
            )

        scrub = scrub_with_placeholders(shared_input)
        if not scrub.ok:
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=False,
                status="deny_pii_or_secret",
                input_sha256=canonical_input_sha256(""),
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                gate_verdict="deny_priv06_egress",
                redaction_count=scrub.replacement_count,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=f"residual_pii_or_secret:{','.join(scrub.residual_hits)}",
            )

        in_sha = canonical_input_sha256(scrub.scrubbed_text)
        fenced_input = fence_decision_input(scrub.scrubbed_text, kind=self.fence_kind)
        q_payload = [q.to_payload() for q in qs]

        if self._router_caller is not None:
            caller = self._router_caller
        else:
            try:
                import cns_llm_router
            except ImportError:  # pragma: no cover - package-relative fallback
                from . import cns_llm_router  # type: ignore[no-redef]
            caller = cns_llm_router.call_decision_api

        eff_timeout = float(timeout_s)
        try:
            resp = caller(
                shared_input=fenced_input,
                questions=q_payload,
                repo_root=self.repo_root,
                model=self.model,
                api_key_env=self.api_key_env,
                timeout_s=eff_timeout,
                is_batch=self.is_batch,
                max_usd_per_batch=self.max_usd_per_batch,
                burst_id=self.burst_id,
                card_uid=self.card_uid,
                caps_cfg=self.caps_cfg,
            )
        except DecisionInputTooLargeError as exc:
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=False,
                status="input_too_large",
                input_sha256=in_sha,
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                redaction_count=scrub.replacement_count,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=str(exc),
            )
        except Exception as exc:  # noqa: BLE001
            # Router raises DecisionInputTooLargeError from its own class too.
            status = "input_too_large" if type(exc).__name__ == "DecisionInputTooLargeError" else "error"
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=False,
                status=status,
                input_sha256=in_sha,
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                redaction_count=scrub.replacement_count,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=str(exc),
            )

        if not isinstance(resp, Mapping) or not resp.get("ok"):
            status = str((resp or {}).get("status") or "error") if isinstance(resp, Mapping) else "error"
            err = str((resp or {}).get("error") or "decision_api_failed") if isinstance(resp, Mapping) else "invalid_response"
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=False,
                status=status,
                input_sha256=in_sha,
                questions_sha256=q_sha,
                input_tokens=int((resp or {}).get("input_tokens") or 0) if isinstance(resp, Mapping) else 0,
                output_tokens=0,
                cost_usd=float((resp or {}).get("cost_usd") or 0.0) if isinstance(resp, Mapping) else 0.0,
                egress_rank=eff_rank,
                redaction_count=scrub.replacement_count,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=err,
            )

        try:
            answers = _parse_answers_from_payload(qs, resp.get("answers", {}))
        except (DecisionContractError, ValueError, TypeError) as exc:
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=False,
                status="malformed_response",
                input_sha256=in_sha,
                questions_sha256=q_sha,
                input_tokens=int(resp.get("input_tokens") or 0),
                output_tokens=0,
                cost_usd=float(resp.get("cost_usd") or 0.0),
                egress_rank=eff_rank,
                redaction_count=scrub.replacement_count,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=str(exc),
            )

        return DecisionResult(
            ok=True,
            provider=self.provider,
            model=str(resp.get("model") or self.model),
            calibrated=bool(resp.get("calibrated", True)),
            status="ok",
            input_sha256=in_sha,
            questions_sha256=q_sha,
            answers=answers,
            input_tokens=int(resp.get("input_tokens") or 0),
            output_tokens=0,
            cost_usd=float(resp.get("cost_usd") or 0.0),
            egress_rank=eff_rank,
            redaction_count=scrub.replacement_count,
            calibration_version=str(resp.get("calibration_version") or self.calibration_version),
            latency_ms=float(resp.get("latency_ms") or ((time.monotonic() - t0) * 1000.0)),
        )


class LocalClassifierAdapter:
    """Opt-in loopback local classifier (``ollama``/``vllm``/``sglang``).

    Hard-capped to ``calibrated=False`` unless backed by a non-symlinked
    ``0o600`` repo-local ECE calibration receipt with ``ece <= 0.05`` and
    ``n >= 100``.
    """

    provider: str = "local_classifier"

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "local-classifier",
        receipt_path: Path | str | None = None,
        expected_model_digest: str = "",
        caller: Callable[..., Mapping[str, Any]] | None = None,
    ) -> None:
        self.base_url = str(base_url or "http://127.0.0.1:11434").strip()
        self.model = str(model or "local-classifier").strip()
        self.receipt_path = Path(receipt_path) if receipt_path is not None else None
        self.expected_model_digest = str(expected_model_digest or "").strip()
        self._caller = caller

    def _is_loopback_base_url(self) -> bool:
        return cns_security.is_loopback_http_url(
            self.base_url,
            allowed_hosts=_LOOPBACK_HOSTS,
        )

    def evaluate(
        self,
        shared_input: str,
        questions: Sequence[DecisionQuestion],
        *,
        scope_id: str = "public",
        policy_ctx: Mapping[str, Any] | None = None,
        max_egress_rank: str = "local_only",
        contains_free_text_external: bool = False,
        timeout_s: float = DECISION_INTERACTIVE_TIMEOUT_S,
    ) -> DecisionResult:
        t0 = time.monotonic()
        qs = validate_questions(questions)
        q_sha = canonical_questions_sha256(qs)
        eff_rank = clamp_effective_egress_rank(
            max_egress_rank,
            contains_free_text_external=contains_free_text_external,
        )
        if not self._is_loopback_base_url():
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=False,
                status="deny_priv06_egress",
                input_sha256=canonical_input_sha256(""),
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                gate_verdict="deny_priv06_egress",
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error="local_classifier_requires_loopback_endpoint",
            )

        scrub = scrub_with_placeholders(shared_input)
        if not scrub.ok:
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=False,
                status="deny_pii_or_secret",
                input_sha256=canonical_input_sha256(""),
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                redaction_count=scrub.replacement_count,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=f"residual_pii_or_secret:{','.join(scrub.residual_hits)}",
            )

        in_sha = canonical_input_sha256(scrub.scrubbed_text)
        cal_ok, cal_ver, cal_reason = verify_calibration_receipt(
            self.receipt_path,
            expected_model_digest=self.expected_model_digest,
        )
        if self._caller is None:
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=cal_ok,
                status="abstain",
                input_sha256=in_sha,
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                redaction_count=scrub.replacement_count,
                calibration_version=cal_ver,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error="no_local_caller_configured" if cal_ok else f"uncalibrated:{cal_reason}",
            )

        fenced = fence_decision_input(scrub.scrubbed_text, kind="decision_context")
        try:
            resp = self._caller(
                shared_input=fenced,
                questions=[q.to_payload() for q in qs],
                base_url=self.base_url,
                model=self.model,
                timeout_s=float(timeout_s),
            )
            answers = _parse_answers_from_payload(qs, resp.get("answers", {}))
            return DecisionResult(
                ok=bool(resp.get("ok", True)),
                provider=self.provider,
                model=self.model,
                calibrated=cal_ok,
                status="ok" if resp.get("ok", True) else str(resp.get("status") or "error"),
                input_sha256=in_sha,
                questions_sha256=q_sha,
                answers=answers,
                input_tokens=int(resp.get("input_tokens") or 0),
                output_tokens=0,
                cost_usd=0.0,
                egress_rank=eff_rank,
                redaction_count=scrub.replacement_count,
                calibration_version=cal_ver,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error="" if cal_ok else f"uncalibrated:{cal_reason}",
            )
        except Exception as exc:  # noqa: BLE001
            return DecisionResult(
                ok=False,
                provider=self.provider,
                model=self.model,
                calibrated=cal_ok,
                status="error",
                input_sha256=in_sha,
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                redaction_count=scrub.replacement_count,
                calibration_version=cal_ver,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=str(exc),
            )


def is_loopback_engine(engine: Any) -> bool:
    """Return True only for offline fallback or loopback-verified local classifier engines.

    Returns ``False`` for ``GeminiDecisionAdapter``, non-loopback
    ``LocalClassifierAdapter`` URLs, and any custom/external engine.
    """
    if isinstance(engine, DeterministicFallbackEngine):
        return True
    if isinstance(engine, LocalClassifierAdapter):
        return bool(engine._is_loopback_base_url())  # noqa: SLF001
    return False


def dispatch_decision_safely(
    engine: Any,
    shared_input: str,
    questions: Sequence[DecisionQuestion],
    *,
    scope_id: str = "public",
    policy_ctx: Mapping[str, Any] | None = None,
    max_egress_rank: str = "any",
    contains_free_text_external: bool = False,
    timeout_s: float = DECISION_INTERACTIVE_TIMEOUT_S,
    kind: str = "untrusted_input",
    already_scrubbed: bool = False,
    already_fenced: bool = False,
    scrub_redaction_count: int = 0,
) -> DecisionResult:
    """Scrub, fence once, invoke ``engine.evaluate(...)``, and fail closed on error.

    Built-in adapters (``GeminiDecisionAdapter``, ``LocalClassifierAdapter``,
    and ``DeterministicFallbackEngine``) handle XML fencing internally, so they
    receive clean scrubbed text to prevent double XML fencing while preserving
    clean ``input_sha256``. Custom engines receive XML-fenced input once.
    """
    t0 = time.monotonic()
    qs = validate_questions(questions)
    q_sha = canonical_questions_sha256(qs)
    eff_rank = clamp_effective_egress_rank(
        max_egress_rank,
        contains_free_text_external=contains_free_text_external,
    )
    engine_provider = str(getattr(engine, "provider", "custom") or "custom")
    engine_model = str(getattr(engine, "model", "unknown") or "unknown")
    ctx = dict(policy_ctx) if isinstance(policy_ctx, Mapping) else {}

    if already_scrubbed:
        scrub_text = str(shared_input or "")
        redactions = int(scrub_redaction_count)
    else:
        scrub = scrub_with_placeholders(shared_input)
        redactions = int(scrub.replacement_count)
        if not scrub.ok:
            return DecisionResult(
                ok=False,
                provider=engine_provider,
                model=engine_model,
                calibrated=False,
                status="deny_pii_or_secret",
                input_sha256=canonical_input_sha256(""),
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                gate_verdict="deny_priv06_egress",
                redaction_count=redactions,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=f"residual_pii_or_secret:{','.join(scrub.residual_hits)}",
            )
        scrub_text = scrub.scrubbed_text

    in_sha = canonical_input_sha256(scrub_text)
    is_builtin = isinstance(
        engine,
        (GeminiDecisionAdapter, LocalClassifierAdapter, DeterministicFallbackEngine),
    )
    if already_fenced or is_builtin:
        payload_input = scrub_text
    else:
        payload_input = fence_decision_input(scrub_text, kind=kind)

    try:
        raw_res = engine.evaluate(
            payload_input,
            qs,
            scope_id=scope_id,
            policy_ctx=ctx,
            max_egress_rank=eff_rank,
            contains_free_text_external=contains_free_text_external,
            timeout_s=float(timeout_s),
        )
        if not isinstance(raw_res, DecisionResult):
            return DecisionResult(
                ok=False,
                provider=engine_provider,
                model=engine_model,
                calibrated=False,
                status="error",
                input_sha256=in_sha,
                questions_sha256=q_sha,
                egress_rank=eff_rank,
                redaction_count=redactions,
                latency_ms=(time.monotonic() - t0) * 1000.0,
                error=f"Engine returned {type(raw_res).__name__}, expected DecisionResult",
            )
        return raw_res
    except DecisionInputTooLargeError as exc:
        return DecisionResult(
            ok=False,
            provider=engine_provider,
            model=engine_model,
            calibrated=False,
            status="input_too_large",
            input_sha256=in_sha,
            questions_sha256=q_sha,
            egress_rank=eff_rank,
            redaction_count=redactions,
            latency_ms=(time.monotonic() - t0) * 1000.0,
            error=str(exc),
        )
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ == "DecisionInputTooLargeError":
            err_status = "input_too_large"
        elif isinstance(exc, TimeoutError):
            err_status = "timeout_abstain"
        else:
            err_status = "error"
        return DecisionResult(
            ok=False,
            provider=engine_provider,
            model=engine_model,
            calibrated=False,
            status=err_status,
            input_sha256=in_sha,
            questions_sha256=q_sha,
            egress_rank=eff_rank,
            redaction_count=redactions,
            latency_ms=(time.monotonic() - t0) * 1000.0,
            error=str(exc),
        )


__all__ = [
    "ChoiceAnswer",
    "ChoiceQuestion",
    "DECISION_BANDS",
    "DECISION_BATCH_TIMEOUT_S",
    "DECISION_GATE_VERDICTS",
    "DECISION_INPUT_PER_1M_FALLBACK",
    "DECISION_INTERACTIVE_TIMEOUT_S",
    "DECISION_MAX_INPUT_TOKENS",
    "DECISION_MAX_OPTIONS",
    "DECISION_MAX_QUESTIONS",
    "DECISION_MIN_OPTIONS",
    "DECISION_MIN_QUESTIONS",
    "DECISION_MUTATION_AUTHORITY",
    "DECISION_TRUST_TIER",
    "DEFAULT_DECISION_MODEL",
    "DENY_GATE_VERDICTS",
    "DET_VERDICTS",
    "DecisionAnswer",
    "DecisionContractError",
    "DecisionInputTooLargeError",
    "DecisionQuestion",
    "DecisionResult",
    "DecisionsEngine",
    "DeterministicFallbackEngine",
    "EGRESS_RANKS",
    "EGRESS_RANK_ORDER",
    "GeminiDecisionAdapter",
    "HOLD_GATE_VERDICTS",
    "LOCAL_CALIBRATION_MIN_N",
    "LOCAL_ECE_MAX",
    "LocalClassifierAdapter",
    "NoulAnswer",
    "NoulQuestion",
    "SHADOW_LOG_REL_PATH",
    "ScoreAnswer",
    "ScoreQuestion",
    "ScrubResult",
    "canonical_input_sha256",
    "canonical_questions_sha256",
    "check_privacy_egress",
    "clamp_effective_egress_rank",
    "compute_decision_micro_reserve",
    "dispatch_decision_safely",
    "evaluate_decision_gate",
    "fence_decision_input",
    "is_loopback_engine",
    "scrub_with_placeholders",
    "validate_questions",
    "verify_calibration_receipt",
    "write_shadow_record",
]
