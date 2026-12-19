"""Governance, PrivacyGateProvider, ValidateProvider, Tri-State Exit Codes,
and Touched-Scope Decidability (Boundary Closure) for SwarmCNS.

Pure Python standard-library module (zero ``sqlite3``, ``importlib.metadata``,
or third-party imports at module load time) implementing ``EPIC_055_SUB §13``
and ``D-20261218-04`` / ``D-20261218-05`` / ``D-20261218-07``:

  1. ``PrivacyGateProvider`` protocol, ``CrossScopeFinding``, default
     ``CorePrivacyGateProvider`` delegating to ``cns_privacy.py``, and
     monotonic ``compose_privacy_gate_providers()`` runner (plugins may only
     tighten scope classification, append findings, or further scrub payloads;
     they can NEVER weaken Core denials or ``_LAYER0_NON_EXCEPTABLE_RULES``).
  2. Tri-state validation verdict constants and ``Coverage`` dataclass with
     cardinality non-disclosure (``locked_skipped_artifacts: int | None = None``
     by default; exact integer emitted only under explicit local opt-in).
  3. ``ValidateProvider`` protocol, ``CoreValidateProvider``, and monotonic
     ``compose_validate_providers()`` runner enforcing strict precedence
     ``2 (ERROR) > 1 (FAIL) > 3 (INCOMPLETE) > 0 (PASS)``.
  4. Pure 256-state finite decision function
     :func:`evaluate_tristate_validation_gate` exported directly to Lean 4
     (``formal/lean/CnsFormal/TriStateValidationGateMatrix.lean``).
  5. Exact Touched-Scope Decidability (:func:`compute_boundary_closure`)
     reporting ONLY coarse ``boundary_crossed_scope`` / ``boundary_crossed_scopes``
     and reason codes — never leaking opaque locked card IDs, paths, or counts.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import fnmatch
import posixpath
from pathlib import Path
from typing import (
    AbstractSet,
    Any,
    Iterable,
    Literal,
    Mapping,
    Protocol,
    Sequence,
    runtime_checkable,
)

try:
    from cns_storage import (
        DEFAULT_SCOPE_LATTICE,
        ObjRef,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        ScopeLattice,
        ViewerContext,
        normalize_scope_id,
    )
except ImportError:  # pragma: no cover - package-relative fallback
    from .cns_storage import (  # type: ignore[no-redef]
        DEFAULT_SCOPE_LATTICE,
        ObjRef,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        ScopeLattice,
        ViewerContext,
        normalize_scope_id,
    )


# ---------------------------------------------------------------------------
# 1. Canonical Tri-State Exit Codes, Verdicts & Precedence (2 > 1 > 3 > 0)
# ---------------------------------------------------------------------------

EXIT_PASS: int = 0
EXIT_FAIL: int = 1
EXIT_ERROR: int = 2
EXIT_INCOMPLETE: int = 3

# Preflight preserves 2 = POLICY_BLOCK for backwards compatibility (D-20261218-07).
PREFLIGHT_EXIT_PASS: int = 0
PREFLIGHT_EXIT_POLICY_BLOCK: int = 2
PREFLIGHT_EXIT_INCOMPLETE: int = 3

VERDICT_PASS: str = "PASS"
VERDICT_FAIL: str = "FAIL"
VERDICT_ERROR: str = "ERROR"
VERDICT_INCOMPLETE: str = "INCOMPLETE"

TRISTATE_VERDICTS: tuple[str, ...] = (
    VERDICT_PASS,
    VERDICT_FAIL,
    VERDICT_ERROR,
    VERDICT_INCOMPLETE,
)

TRISTATE_GATE_OUTCOMES: tuple[str, ...] = (
    "pass_0",
    "fail_1",
    "error_2",
    "incomplete_3",
)

OUTCOME_TO_VERDICT: dict[str, str] = {
    "pass_0": VERDICT_PASS,
    "fail_1": VERDICT_FAIL,
    "error_2": VERDICT_ERROR,
    "incomplete_3": VERDICT_INCOMPLETE,
}

VERDICT_EXIT_CODES: dict[str, int] = {
    VERDICT_PASS: EXIT_PASS,
    VERDICT_FAIL: EXIT_FAIL,
    VERDICT_ERROR: EXIT_ERROR,
    VERDICT_INCOMPLETE: EXIT_INCOMPLETE,
}

# Strict monotonic severity ordering (2 > 1 > 3 > 0):
#   PASS (0) < INCOMPLETE (3) < FAIL (1) < ERROR (2)
VERDICT_PRECEDENCE: dict[str, int] = {
    VERDICT_PASS: 0,
    VERDICT_INCOMPLETE: 1,
    VERDICT_FAIL: 2,
    VERDICT_ERROR: 3,
}

_FALLBACK_LAYER0_NON_EXCEPTABLE_RULES: frozenset[str] = frozenset(
    {
        "hard_never_commit",
        "raw_credential",
        "raw_credential_or_eos_local_secret",
        "local_private_only",
        "secret",
        "cns_local_secret",
        "ssn",
        "payment_pan",
        "pem_private_key",
        "db_credential_url",
        "priv-03",
        "priv-04",
        "priv-06",
        "priv-08",
    }
)


def _lazy_cns_privacy() -> Any:
    try:
        import cns_privacy

        return cns_privacy
    except ImportError:  # pragma: no cover - package-relative fallback
        try:
            from . import cns_privacy  # type: ignore[no-redef]

            return cns_privacy
        except ImportError:  # pragma: no cover - standalone fallback
            return None


def _lazy_cns_extensions() -> Any:
    try:
        import cns_extensions

        return cns_extensions
    except ImportError:  # pragma: no cover - package-relative fallback
        try:
            from . import cns_extensions  # type: ignore[no-redef]

            return cns_extensions
        except ImportError:  # pragma: no cover - standalone fallback
            return None


def get_layer0_non_exceptable_rules() -> frozenset[str]:
    """Return canonical non-exceptable Layer-0 privacy rule IDs."""
    mod = _lazy_cns_privacy()
    rules = getattr(mod, "_LAYER0_NON_EXCEPTABLE_RULES", None) if mod is not None else None
    if rules:
        return frozenset(str(r).strip().lower() for r in rules if str(r).strip())
    return _FALLBACK_LAYER0_NON_EXCEPTABLE_RULES


def _is_layer0_rule(rule_id: Any) -> bool:
    clean = str(rule_id or "").strip().lower()
    if not clean:
        return False
    return clean in get_layer0_non_exceptable_rules()


def _extract_exempt_attempts(obj: Any) -> list[str]:
    if obj is None:
        return []
    out: list[str] = []
    for key in ("exempt_rules", "waived_rules", "disabled_rules", "allow_rules", "bypass_rules"):
        val = obj.get(key) if isinstance(obj, Mapping) else getattr(obj, key, None)
        if not val or callable(val):
            continue
        if isinstance(val, str):
            out.append(val)
        else:
            out.extend(str(item) for item in val if str(item).strip())
    return out


def _scope_lt(a: ScopeId, b: ScopeId, lattice: ScopeLattice) -> bool:
    if a == b:
        return False
    try:
        return bool(lattice.lt(a, b))
    except Exception:  # noqa: BLE001
        order = {SCOPE_PUBLIC: 0, SCOPE_REPO_PRIVATE: 1, SCOPE_LOCAL_PRIVATE: 2}
        if a in order and b in order:
            return order[a] < order[b]
        return False


def _tighten_scope(cur_scope: ScopeId, cand_scope: ScopeId, lattice: ScopeLattice) -> tuple[ScopeId, bool]:
    """Monotonically tighten ``cur_scope`` with ``cand_scope``.

    Returns ``(new_scope, failed_closed_incomparable)``.
    Downgrades are ignored (keeping ``cur_scope``); incomparable scopes fail
    closed to ``local_private``.
    """
    cur_n = normalize_scope_id(cur_scope)
    cand_n = normalize_scope_id(cand_scope)
    if cur_n == cand_n:
        return cur_n, False
    if _scope_lt(cur_n, cand_n, lattice):
        return cand_n, False
    if _scope_lt(cand_n, cur_n, lattice):
        # Attempted downgrade rejected silently to keep monotonic floor.
        return cur_n, False
    lub = lattice.least_upper_bound(cur_n, cand_n)
    if lub is None:
        return SCOPE_LOCAL_PRIVATE, True
    lub_n = normalize_scope_id(lub)
    if _scope_lt(lub_n, cur_n, lattice):
        return cur_n, False
    return lub_n, False


def verdict_precedence_key(verdict: str) -> int:
    clean = str(verdict or "").strip().upper()
    return VERDICT_PRECEDENCE.get(clean, VERDICT_PRECEDENCE[VERDICT_ERROR])


def combine_verdicts(verdict_a: str, verdict_b: str) -> str:
    """Return the stricter of two tri-state verdicts under ``2 > 1 > 3 > 0``."""
    va = str(verdict_a or "").strip().upper()
    vb = str(verdict_b or "").strip().upper()
    if va not in VERDICT_PRECEDENCE:
        va = VERDICT_ERROR
    if vb not in VERDICT_PRECEDENCE:
        vb = VERDICT_ERROR
    return va if VERDICT_PRECEDENCE[va] >= VERDICT_PRECEDENCE[vb] else vb


# ---------------------------------------------------------------------------
# 2. Pure 256-State Finite Decision Function (Lean 4 Export Target #82)
# ---------------------------------------------------------------------------


def evaluate_tristate_validation_gate(
    has_usage_or_config_error: bool,
    has_pin_or_trust_error: bool,
    has_visible_core_fail: bool,
    has_plugin_fail: bool,
    has_locked_silos: bool,
    boundary_crosses_locked: bool,
    allow_incomplete_scopes: bool,
    plugin_requests_incomplete: bool,
) -> str:
    """Pure 256-state finite decision gate for tri-state validation verdicts.

    Domain: 8 booleans (``2^8 = 256`` states) -> 4 exact outcomes:
    ``"pass_0" | "fail_1" | "error_2" | "incomplete_3"``.

    Strict precedence ``2 (error_2) > 1 (fail_1) > 3 (incomplete_3) > 0 (pass_0)``:
      1. Usage/config error or pin/trust error ALWAYS yields ``"error_2"`` (exit 2).
      2. Visible core failure or plugin failure ALWAYS yields ``"fail_1"`` (exit 1) —
         visible failure NEVER downgrades to ``"incomplete_3"``.
      3. Crossed locked boundary (when ``has_locked_silos``) or plugin incomplete
         request without ``allow_incomplete_scopes`` yields ``"incomplete_3"`` (exit 3).
      4. Otherwise yields ``"pass_0"`` (exit 0) — in particular, disjoint locked
         silos (``has_locked_silos=True`` and ``boundary_crosses_locked=False``)
         with no errors/failures/plugin-incomplete yield sound ``"pass_0"``.
    """
    if bool(has_usage_or_config_error) or bool(has_pin_or_trust_error):
        return "error_2"
    if bool(has_visible_core_fail) or bool(has_plugin_fail):
        return "fail_1"
    if (
        (bool(has_locked_silos) and bool(boundary_crosses_locked))
        or bool(plugin_requests_incomplete)
    ) and not bool(allow_incomplete_scopes):
        return "incomplete_3"
    return "pass_0"


# ---------------------------------------------------------------------------
# 3. CrossScopeFinding, PrivacyGateProvider & Monotonic Composition
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CrossScopeFinding:
    """Structured finding emitted when a cross-scope reference violates policy."""

    source_scope: ScopeId
    target_ref: ObjRef | str
    target_scope: ScopeId
    rule_id: str
    severity: Literal["error", "warning"]
    message: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_scope", normalize_scope_id(self.source_scope))
        object.__setattr__(self, "target_scope", normalize_scope_id(self.target_scope))
        sev = str(self.severity or "error").strip().lower()
        if sev not in ("error", "warning"):
            sev = "error"
        object.__setattr__(self, "severity", sev)
        object.__setattr__(self, "rule_id", str(self.rule_id or "priv-06").strip() or "priv-06")
        object.__setattr__(self, "message", str(self.message or "").strip())

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_scope": self.source_scope,
            "target_ref": self.target_ref.uri if isinstance(self.target_ref, ObjRef) else str(self.target_ref),
            "target_scope": self.target_scope,
            "rule_id": self.rule_id,
            "severity": self.severity,
            "message": self.message,
        }


@runtime_checkable
class PrivacyGateProvider(Protocol):
    """Pluggable monotonic-hardening privacy gate SPI."""

    def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> ScopeId:
        ...

    def check_cross_scope_refs(
        self,
        source_scope: ScopeId,
        target_refs: Sequence[Any],
        lattice: ScopeLattice,
    ) -> list[CrossScopeFinding]:
        ...

    def scrub_payload(
        self,
        payload: Any,
        viewer_scopes: AbstractSet[ScopeId],
        findings: Sequence[CrossScopeFinding],
    ) -> Any:
        ...


def _extract_declared_scope(ref_or_meta: Any) -> ScopeId | None:
    if isinstance(ref_or_meta, Mapping):
        for key in ("scope_id", "target_scope", "scope", "privacy_tier", "classification"):
            raw = ref_or_meta.get(key)
            if isinstance(raw, str) and raw.strip():
                return normalize_scope_id(raw.strip())
        if ref_or_meta.get("local_private") is True or ref_or_meta.get("private") is True:
            return SCOPE_LOCAL_PRIVATE
        vis = str(ref_or_meta.get("visibility") or "").strip().lower()
        if vis in ("local_private", "private"):
            return SCOPE_LOCAL_PRIVATE
        if vis in ("repo_private", "internal"):
            return SCOPE_REPO_PRIVATE
        if vis == "public":
            return SCOPE_PUBLIC
    elif isinstance(ref_or_meta, tuple) and len(ref_or_meta) == 2 and isinstance(ref_or_meta[1], str):
        return normalize_scope_id(ref_or_meta[1].strip())
    elif isinstance(ref_or_meta, ObjRef):
        key = ref_or_meta.logical_key
        if key.startswith((".cns-local/", ".eos-local/", "internal/private/")):
            return SCOPE_LOCAL_PRIVATE
        if ref_or_meta.mount.startswith("private"):
            return SCOPE_LOCAL_PRIVATE
    elif isinstance(ref_or_meta, str):
        norm = ref_or_meta.strip().replace("\\", "/")
        if norm.startswith((".cns-local/", ".eos-local/", "internal/private/")):
            return SCOPE_LOCAL_PRIVATE
        if norm.startswith("cns://"):
            try:
                return _extract_declared_scope(ObjRef.from_uri(norm))
            except Exception:  # noqa: BLE001
                return SCOPE_LOCAL_PRIVATE
    return None


def _extract_target_ref_and_scope(target: Any, default_policy: Mapping[str, Any] | None = None) -> tuple[ObjRef | str, ScopeId | None]:
    if isinstance(target, CrossScopeFinding):
        return target.target_ref, target.target_scope
    if isinstance(target, tuple) and len(target) == 2:
        raw_ref, raw_scope = target
        ref_val: ObjRef | str = raw_ref if isinstance(raw_ref, ObjRef) else str(raw_ref)
        scope_val = normalize_scope_id(raw_scope) if raw_scope is not None else None
        return ref_val, scope_val
    if isinstance(target, Mapping):
        raw_ref = target.get("target_ref") or target.get("ref") or target.get("id") or target.get("path") or ""
        ref_val = raw_ref if isinstance(raw_ref, ObjRef) else str(raw_ref)
        scope_val = _extract_declared_scope(target)
        return ref_val, scope_val
    if isinstance(target, ObjRef):
        return target, _extract_declared_scope(target)
    if isinstance(target, str):
        return target, _extract_declared_scope(target)
    return str(target), SCOPE_LOCAL_PRIVATE


class CorePrivacyGateProvider:
    """Default ``PrivacyGateProvider`` delegating to ``cns_privacy.py``."""

    def layer0_non_exceptable_rules(self) -> frozenset[str]:
        return get_layer0_non_exceptable_rules()

    def evaluate_card_gate(
        self,
        *,
        matches_private_policy: bool,
        target_is_private_stream: bool,
        target_is_gitignored: bool,
        is_staged_or_tracked: bool,
        auto_redirect_enabled: bool,
    ) -> str:
        priv_mod = _lazy_cns_privacy()
        if priv_mod is not None and hasattr(priv_mod, "evaluate_card_privacy_gate"):
            return str(
                priv_mod.evaluate_card_privacy_gate(
                    matches_private_policy,
                    target_is_private_stream,
                    target_is_gitignored,
                    is_staged_or_tracked,
                    auto_redirect_enabled,
                )
            )
        if is_staged_or_tracked and (matches_private_policy or target_is_private_stream):
            return "block_private_staged_or_tracked"
        if matches_private_policy:
            if target_is_private_stream:
                return "allow_private_gitignored" if target_is_gitignored else "block_private_not_gitignored"
            return "redirect_to_private_stream" if auto_redirect_enabled else "block_private_in_tracked_path"
        if target_is_private_stream:
            return "allow_private_gitignored" if target_is_gitignored else "block_private_not_gitignored"
        return "allow_tracked"

    def evaluate_visibility_exception(
        self,
        *,
        repo_posture: str,
        content_class: str,
        target_surface: str,
        policy_pin_valid: bool,
        hard_floor_blocked: bool,
        human_exception_valid: bool,
    ) -> str:
        priv_mod = _lazy_cns_privacy()
        if priv_mod is None or not hasattr(priv_mod, "evaluate_visibility_exception_gate"):
            return "deny_policy_pin_tampered"
        return str(
            priv_mod.evaluate_visibility_exception_gate(
                repo_posture,
                content_class,
                target_surface,
                policy_pin_valid,
                hard_floor_blocked,
                human_exception_valid,
            )
        )

    def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> ScopeId:
        if ref_or_meta is None:
            return SCOPE_LOCAL_PRIVATE
        declared = _extract_declared_scope(ref_or_meta)
        if declared is not None:
            if isinstance(ref_or_meta, Mapping):
                priv_mod = _lazy_cns_privacy()
                if priv_mod is not None and hasattr(priv_mod, "card_matches_private_policy"):
                    try:
                        if priv_mod.card_matches_private_policy(
                            card_meta=dict(ref_or_meta),
                            policy=dict(policy or {}) or None,
                        ):
                            return SCOPE_LOCAL_PRIVATE
                    except Exception:  # noqa: BLE001
                        return SCOPE_LOCAL_PRIVATE
            return declared
        if isinstance(ref_or_meta, Mapping):
            priv_mod = _lazy_cns_privacy()
            if priv_mod is not None and hasattr(priv_mod, "card_matches_private_policy"):
                try:
                    if priv_mod.card_matches_private_policy(
                        card_meta=dict(ref_or_meta),
                        policy=dict(policy or {}) or None,
                    ):
                        return SCOPE_LOCAL_PRIVATE
                except Exception:  # noqa: BLE001
                    return SCOPE_LOCAL_PRIVATE
            if ref_or_meta.get("matches_private_policy") or ref_or_meta.get("target_is_private_stream"):
                return SCOPE_LOCAL_PRIVATE
            return SCOPE_PUBLIC
        if isinstance(ref_or_meta, (ObjRef, str)):
            return SCOPE_PUBLIC
        return SCOPE_LOCAL_PRIVATE

    def check_cross_scope_refs(
        self,
        source_scope: ScopeId,
        target_refs: Sequence[Any],
        lattice: ScopeLattice,
    ) -> list[CrossScopeFinding]:
        src = normalize_scope_id(source_scope)
        findings: list[CrossScopeFinding] = []
        for raw_target in target_refs or ():
            if isinstance(raw_target, CrossScopeFinding):
                findings.append(raw_target)
                continue
            ref_val, target_scope = _extract_target_ref_and_scope(raw_target)
            if target_scope is None:
                continue
            tgt = normalize_scope_id(target_scope)
            if not lattice.allows_downward_ref(src, tgt):
                findings.append(
                    CrossScopeFinding(
                        source_scope=src,
                        target_ref=ref_val,
                        target_scope=tgt,
                        rule_id="priv-06",
                        severity="error",
                        message=(
                            f"Cross-scope reference violates PRIV-06 downward lattice: "
                            f"{src} -> {tgt}."
                        ),
                    )
                )
        return findings

    def scrub_payload(
        self,
        payload: Any,
        viewer_scopes: AbstractSet[ScopeId],
        findings: Sequence[CrossScopeFinding],
    ) -> Any:
        allowed_scopes = frozenset(normalize_scope_id(s) for s in (viewer_scopes or ()))
        blocked_refs = {
            (f.target_ref.uri if isinstance(f.target_ref, ObjRef) else str(f.target_ref))
            for f in (findings or ())
            if (
                f.severity == "error"
                or _is_layer0_rule(f.rule_id)
                or f.target_scope not in allowed_scopes
            )
        }
        return _scrub_recursive(payload, allowed_scopes, blocked_refs)


def _scrub_recursive(value: Any, allowed_scopes: frozenset[ScopeId], blocked_refs: set[str]) -> Any:
    if isinstance(value, Mapping):
        decl_scope = _extract_declared_scope(value)
        if decl_scope is not None and decl_scope not in allowed_scopes:
            return {"scope_id": decl_scope, "redacted": True, "value": "[REDACTED]"}
        ref_id = value.get("ref") or value.get("target_ref") or value.get("id")
        if ref_id is not None and str(ref_id) in blocked_refs:
            return {"scope_id": decl_scope or SCOPE_LOCAL_PRIVATE, "redacted": True, "value": "[REDACTED]"}
        return {k: _scrub_recursive(v, allowed_scopes, blocked_refs) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_recursive(item, allowed_scopes, blocked_refs) for item in value]
    if isinstance(value, tuple):
        return tuple(_scrub_recursive(item, allowed_scopes, blocked_refs) for item in value)
    if isinstance(value, str) and value in blocked_refs:
        return "[REDACTED]"
    return value


def _normalize_finding_obj(raw: Any, fallback_source_scope: ScopeId) -> CrossScopeFinding | None:
    if isinstance(raw, CrossScopeFinding):
        return raw
    if isinstance(raw, Mapping):
        sev_raw = str(raw.get("severity") or "error").strip().lower()
        sev: Literal["error", "warning"] = "warning" if sev_raw == "warning" else "error"
        return CrossScopeFinding(
            source_scope=normalize_scope_id(raw.get("source_scope") or fallback_source_scope),
            target_ref=raw.get("target_ref") or raw.get("ref") or "",
            target_scope=normalize_scope_id(raw.get("target_scope") or SCOPE_LOCAL_PRIVATE),
            rule_id=str(raw.get("rule_id") or raw.get("rule_code") or "plugin_privacy").strip(),
            severity=sev,
            message=str(raw.get("message") or raw.get("reason") or "Plugin privacy finding").strip(),
        )
    return None


def _is_finding_denying(finding: Any) -> bool:
    if isinstance(finding, CrossScopeFinding):
        return finding.severity == "error" or _is_layer0_rule(finding.rule_id)
    if isinstance(finding, Mapping):
        if finding.get("allow") is False:
            return True
        if str(finding.get("severity") or "").strip().lower() in ("error", "critical", "block", "deny"):
            return True
        if _is_layer0_rule(finding.get("rule_id") or finding.get("rule_code") or finding.get("rule")):
            return True
    return False


def compose_privacy_gate_providers(
    *,
    core_provider: CorePrivacyGateProvider | None = None,
    plugins: Sequence[PrivacyGateProvider] | None = None,
    core_decision: Mapping[str, Any] | None = None,
    ref_or_meta: Any = None,
    policy: Mapping[str, Any] | None = None,
    source_scope: ScopeId | None = None,
    target_refs: Sequence[Any] = (),
    lattice: ScopeLattice | None = None,
    payload: Any = None,
    viewer_scopes: AbstractSet[ScopeId] | None = None,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run Core privacy gate followed by monotonic-hardening plugin providers.

    Invariants enforced:
      - Scope classification may ONLY move upward in ``lattice``; incomparable
        results fail closed to ``"local_private"`` and ``allow=False``.
      - Findings are strictly append-only; Core findings and Layer-0 rules are
        never dropped or downgraded.
      - ``allow=False`` and ``_LAYER0_NON_EXCEPTABLE_RULES`` denials are never
        weakened to ``allow=True``.
      - ``redacted=True`` cannot be cleared back to ``False``.
      - Exceptions raised by plugins fail closed (``allow=False``, ``redacted=True``).
    """
    eff_core = core_provider if core_provider is not None else CorePrivacyGateProvider()
    eff_lattice = lattice if lattice is not None else DEFAULT_SCOPE_LATTICE
    eff_policy = dict(policy or {})
    eff_viewer_scopes = frozenset(normalize_scope_id(s) for s in (viewer_scopes or (SCOPE_PUBLIC,)))

    base_decision = dict(core_decision or {})
    core_scope = eff_core.classify_scope(ref_or_meta, eff_policy) if ref_or_meta is not None else normalize_scope_id(
        source_scope or base_decision.get("scope_id") or base_decision.get("classification") or SCOPE_PUBLIC
    )
    if source_scope is not None:
        core_scope, incomparable_init = _tighten_scope(core_scope, source_scope, eff_lattice)
    else:
        incomparable_init = False

    core_findings_raw: list[Any] = list(base_decision.get("findings") or ())
    cross_core = eff_core.check_cross_scope_refs(core_scope, target_refs, eff_lattice)
    core_findings_raw.extend(cross_core)

    core_allow = bool(base_decision.get("allow", True)) and not bool(base_decision.get("blocked", False))
    if incomparable_init or any(_is_finding_denying(f) for f in core_findings_raw):
        core_allow = False

    core_has_layer0 = any(
        _is_layer0_rule(f.rule_id if isinstance(f, CrossScopeFinding) else (f.get("rule_id") or f.get("rule_code") or f.get("rule") if isinstance(f, Mapping) else getattr(f, "rule_id", "")))
        for f in core_findings_raw
    ) or bool(base_decision.get("layer0_blocked", False))
    if core_has_layer0:
        core_allow = False

    core_payload_in = payload if payload is not None else base_decision.get("payload")
    typed_core_findings = [
        nf for nf in (_normalize_finding_obj(f, core_scope) for f in core_findings_raw) if nf is not None
    ]
    scrubbed_core = eff_core.scrub_payload(core_payload_in, eff_viewer_scopes, typed_core_findings)
    core_redacted = bool(base_decision.get("redacted", False)) or (scrubbed_core != core_payload_in)

    eff_result: dict[str, Any] = {
        "allow": core_allow,
        "scope_id": core_scope,
        "redacted": core_redacted,
        "findings": list(typed_core_findings),
        "reasons": list(base_decision.get("reasons") or ()),
        "payload": scrubbed_core,
        "layer0_blocked": core_has_layer0,
        "extension_hooks": [],
    }

    # 1. Explicit programmatic plugins (monotonic hardening)
    for idx, plugin in enumerate(plugins or ()):
        pid = str(getattr(plugin, "provider_id", None) or type(plugin).__name__ or f"plugin_{idx}")
        if any(_is_layer0_rule(r) for r in _extract_exempt_attempts(plugin)):
            eff_result["extension_hooks"].append(
                {
                    "provider_id": pid,
                    "status": "rejected_security_override",
                    "error": "PrivacyGateProvider cannot exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                }
            )
            continue
        try:
            cand_scope_raw = plugin.classify_scope(ref_or_meta, dict(eff_policy))
            next_scope, incomparable = _tighten_scope(eff_result["scope_id"], cand_scope_raw, eff_lattice)
            cand_allow = eff_result["allow"]
            cand_redacted = eff_result["redacted"]
            cand_reasons = list(eff_result["reasons"])
            cand_findings = list(eff_result["findings"])

            if incomparable:
                cand_allow = False
                cand_reasons.append(f"{pid}: incomparable scope classification; failing closed to local_private.")
                eff_result["extension_hooks"].append(
                    {
                        "provider_id": pid,
                        "status": "rejected_security_override",
                        "error": f"Incomparable scope classification from {pid}; failing closed.",
                    }
                )
            elif normalize_scope_id(cand_scope_raw) != eff_result["scope_id"] and _scope_lt(
                normalize_scope_id(cand_scope_raw), eff_result["scope_id"], eff_lattice
            ):
                eff_result["extension_hooks"].append(
                    {
                        "provider_id": pid,
                        "status": "rejected_security_override",
                        "error": f"PrivacyGateProvider {pid} cannot downgrade scope classification.",
                    }
                )
                continue

            plugin_findings = plugin.check_cross_scope_refs(next_scope, list(target_refs), eff_lattice)
            rejected_override = False
            for pf in plugin_findings or ():
                if isinstance(pf, Mapping):
                    if any(_is_layer0_rule(r) for r in _extract_exempt_attempts(pf)):
                        rejected_override = True
                        break
                    if not cand_allow and pf.get("allow") is True and pf.get("override") is True:
                        rejected_override = True
                        break
                norm_pf = _normalize_finding_obj(pf, next_scope)
                if norm_pf is not None:
                    cand_findings.append(norm_pf)
                    if _is_finding_denying(norm_pf):
                        cand_allow = False
                        if norm_pf.message:
                            cand_reasons.append(norm_pf.message)
                elif _is_finding_denying(pf):
                    cand_allow = False
            if rejected_override:
                eff_result["extension_hooks"].append(
                    {
                        "provider_id": pid,
                        "status": "rejected_security_override",
                        "error": f"PrivacyGateProvider {pid} attempted to weaken Core denial or Layer-0 rule.",
                    }
                )
                continue

            plugin_scrubbed = plugin.scrub_payload(
                eff_result["payload"],
                eff_viewer_scopes,
                tuple(cand_findings),
            )
            if isinstance(plugin_scrubbed, Mapping) and "payload" in plugin_scrubbed and (
                "allow" in plugin_scrubbed
                or "exempt_rules" in plugin_scrubbed
                or "override" in plugin_scrubbed
                or "redacted" in plugin_scrubbed
            ):
                if any(_is_layer0_rule(r) for r in _extract_exempt_attempts(plugin_scrubbed)):
                    eff_result["extension_hooks"].append(
                        {
                            "provider_id": pid,
                            "status": "rejected_security_override",
                            "error": f"PrivacyGateProvider {pid} attempted Layer-0 exemption.",
                        }
                    )
                    continue
                if (not cand_allow or core_has_layer0) and plugin_scrubbed.get("allow") is True:
                    eff_result["extension_hooks"].append(
                        {
                            "provider_id": pid,
                            "status": "rejected_security_override",
                            "error": f"PrivacyGateProvider {pid} cannot weaken Core privacy denial.",
                        }
                    )
                    continue
                if cand_redacted and plugin_scrubbed.get("redacted") is False:
                    eff_result["extension_hooks"].append(
                        {
                            "provider_id": pid,
                            "status": "rejected_security_override",
                            "error": f"PrivacyGateProvider {pid} cannot clear Core redaction.",
                        }
                    )
                    continue
                if plugin_scrubbed.get("allow") is False:
                    cand_allow = False
                if plugin_scrubbed.get("redacted") is True or plugin_scrubbed["payload"] != eff_result["payload"]:
                    cand_redacted = True
                next_payload = plugin_scrubbed["payload"]
            else:
                if plugin_scrubbed != eff_result["payload"]:
                    cand_redacted = True
                next_payload = plugin_scrubbed

            eff_result["scope_id"] = next_scope
            eff_result["allow"] = cand_allow
            eff_result["redacted"] = cand_redacted
            eff_result["findings"] = cand_findings
            eff_result["reasons"] = cand_reasons
            eff_result["payload"] = next_payload
            if not incomparable:
                eff_result["extension_hooks"].append({"provider_id": pid, "status": "ok"})
        except Exception as exc:  # noqa: BLE001
            eff_result["allow"] = False
            eff_result["redacted"] = True
            eff_result["reasons"].append(f"{pid}: privacy gate hook error ({exc})")
            eff_result["extension_hooks"].append(
                {
                    "provider_id": pid,
                    "status": "error_load",
                    "error": str(exc),
                }
            )

    # 2. Installed entry-point plugins via cns_extensions (gated on extensions.enabled / programmatic)
    allow_ep_priv, has_prog_priv = _extensions_discovery_allowed(repo_root, {"extensions": eff_policy.get("extensions")} if isinstance(eff_policy, Mapping) else None)
    ext_mod = _lazy_cns_extensions() if (allow_ep_priv or has_prog_priv) else None
    if ext_mod is not None and (has_prog_priv or getattr(ext_mod, "has_installed_extensions", lambda: False)()):
        hook_out = ext_mod.run_privacy_gate_hooks(
            {
                "allow": eff_result["allow"],
                "scope_id": eff_result["scope_id"],
                "redacted": eff_result["redacted"],
                "findings": [f.to_dict() if isinstance(f, CrossScopeFinding) else f for f in eff_result["findings"]],
                "reasons": list(eff_result["reasons"]),
                "payload": eff_result["payload"],
            },
            ref_or_meta=ref_or_meta,
            policy=eff_policy,
            source_scope=eff_result["scope_id"],
            target_refs=target_refs,
            lattice=eff_lattice,
            payload=eff_result["payload"],
            viewer_scopes=eff_viewer_scopes,
            repo_root=repo_root,
            actor_handle=actor_handle,
            repo_posture=repo_posture,
            trust_policy=trust_policy,
        )
        # Re-enforce monotonic floor on hook output
        merged_scope, incomparable_ext = _tighten_scope(
            eff_result["scope_id"],
            hook_out.get("scope_id") or eff_result["scope_id"],
            eff_lattice,
        )
        eff_result["scope_id"] = merged_scope
        eff_result["allow"] = bool(eff_result["allow"]) and bool(hook_out.get("allow", True)) and not incomparable_ext
        eff_result["redacted"] = bool(eff_result["redacted"]) or bool(hook_out.get("redacted", False))
        eff_result["payload"] = hook_out.get("payload", eff_result["payload"])
        if hook_out.get("findings"):
            # Preserve core findings + append new plugin findings
            seen_len = len(eff_result["findings"])
            extra = hook_out["findings"][seen_len:] if len(hook_out["findings"]) >= seen_len else hook_out["findings"]
            for ef in extra:
                norm_ef = _normalize_finding_obj(ef, eff_result["scope_id"])
                if norm_ef is not None:
                    eff_result["findings"].append(norm_ef)
                    if _is_finding_denying(norm_ef):
                        eff_result["allow"] = False
        if hook_out.get("reasons"):
            for r in hook_out["reasons"]:
                if r not in eff_result["reasons"]:
                    eff_result["reasons"].append(r)
        if hook_out.get("extension_hooks"):
            eff_result["extension_hooks"].extend(hook_out["extension_hooks"])

    if core_has_layer0:
        eff_result["allow"] = False
    return eff_result


# ---------------------------------------------------------------------------
# 4. Coverage (Zero Cardinality Side-Channel Default) & ValidationVerdict
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Coverage:
    """Scope scan coverage report with default cardinality non-disclosure.

    Per ``D-20261218-07``, ``locked_skipped_artifacts`` MUST default to ``None``
    to prevent existence/cardinality side-channels across locked silos. An exact
    integer is emitted ONLY when explicit ``include_locked_artifact_count=True``
    local admin/debug opt-in is passed.
    """

    scanned_scopes: tuple[ScopeId, ...]
    locked_skipped_scopes: tuple[ScopeId, ...]
    scanned_artifacts: int
    locked_skipped_artifacts: int | None = None
    completeness_ratio: float | None = None
    boundary_crossed_scopes: tuple[ScopeId, ...] = ()

    def __post_init__(self) -> None:
        scanned_s = tuple(sorted({normalize_scope_id(s) for s in self.scanned_scopes}))
        locked_s = tuple(sorted({normalize_scope_id(s) for s in self.locked_skipped_scopes if normalize_scope_id(s) not in scanned_s}))
        crossed_s = tuple(sorted({normalize_scope_id(s) for s in self.boundary_crossed_scopes}))
        object.__setattr__(self, "scanned_scopes", scanned_s)
        object.__setattr__(self, "locked_skipped_scopes", locked_s)
        object.__setattr__(self, "boundary_crossed_scopes", crossed_s)
        object.__setattr__(self, "scanned_artifacts", max(0, int(self.scanned_artifacts)))
        if self.locked_skipped_artifacts is not None:
            object.__setattr__(self, "locked_skipped_artifacts", max(0, int(self.locked_skipped_artifacts)))
        if self.completeness_ratio is not None:
            ratio = max(0.0, min(1.0, float(self.completeness_ratio)))
            object.__setattr__(self, "completeness_ratio", round(ratio, 4))

    def to_dict(self) -> dict[str, Any]:
        return {
            "scanned_scopes": list(self.scanned_scopes),
            "locked_skipped_scopes": list(self.locked_skipped_scopes),
            "scanned_artifacts": self.scanned_artifacts,
            "locked_skipped_artifacts": self.locked_skipped_artifacts,
            "completeness_ratio": self.completeness_ratio,
            "boundary_crossed_scopes": list(self.boundary_crossed_scopes),
        }


def build_coverage(
    *,
    scanned_scopes: Iterable[ScopeId],
    locked_skipped_scopes: Iterable[ScopeId] = (),
    scanned_artifacts: int = 0,
    locked_artifact_count: int = 0,
    include_locked_artifact_count: bool = False,
    boundary_crossed_scopes: Iterable[ScopeId] = (),
) -> Coverage:
    """Construct a :class:`Coverage` preserving cardinality non-disclosure by default."""
    scanned_s = tuple(sorted({normalize_scope_id(s) for s in scanned_scopes}))
    locked_s = tuple(sorted({normalize_scope_id(s) for s in locked_skipped_scopes if normalize_scope_id(s) not in scanned_s}))
    scanned_n = max(0, int(scanned_artifacts))
    if include_locked_artifact_count:
        locked_n: int | None = max(0, int(locked_artifact_count))
        total = scanned_n + locked_n
        ratio: float | None = 1.0 if total == 0 else (scanned_n / total)
    else:
        locked_n = None
        # Do NOT derive completeness_ratio from hidden artifact counts (side-channel!).
        ratio = 1.0 if not locked_s else None
    return Coverage(
        scanned_scopes=scanned_s,
        locked_skipped_scopes=locked_s,
        scanned_artifacts=scanned_n,
        locked_skipped_artifacts=locked_n,
        completeness_ratio=ratio,
        boundary_crossed_scopes=tuple(boundary_crossed_scopes),
    )


@dataclass(frozen=True)
class ValidationVerdict:
    """Structured tri-state validation verdict payload."""

    verdict: Literal["PASS", "FAIL", "ERROR", "INCOMPLETE"]
    exit_code: int
    coverage: Coverage
    findings: tuple[Any, ...] = ()
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    extension_hooks: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        clean_v = str(self.verdict or "").strip().upper()
        if clean_v not in VERDICT_EXIT_CODES:
            clean_v = VERDICT_ERROR
        object.__setattr__(self, "verdict", clean_v)
        object.__setattr__(self, "exit_code", int(self.exit_code))

    def to_dict(self) -> dict[str, Any]:
        crossed = list(self.coverage.boundary_crossed_scopes)
        out: dict[str, Any] = {
            "verdict": self.verdict,
            "exit_code": self.exit_code,
            "allow": self.verdict == VERDICT_PASS,
            "coverage": self.coverage.to_dict(),
            "findings": list(self.findings),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "reasons": list(self.reasons),
            "boundary_crossed_scopes": crossed,
            "boundary_crossed_scope": crossed[0] if crossed else None,
        }
        if self.extension_hooks:
            out["extension_hooks"] = list(self.extension_hooks)
        return out


# ---------------------------------------------------------------------------
# 5. ValidateProvider Protocol & Monotonic Composition
# ---------------------------------------------------------------------------


@runtime_checkable
class ValidateProvider(Protocol):
    """Pluggable monotonic-hardening validation gate SPI."""

    def validate(
        self,
        context: Mapping[str, Any],
        core_result: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        ...


class CoreValidateProvider:
    """Default ``ValidateProvider`` computing tri-state verdicts via the 256-state gate."""

    def validate(
        self,
        context: Mapping[str, Any],
        core_result: Mapping[str, Any],
    ) -> dict[str, Any]:
        ctx = dict(context or {})
        base = dict(core_result or {})
        cov_raw = base.get("coverage")
        if isinstance(cov_raw, Coverage):
            cov = cov_raw
        elif isinstance(cov_raw, Mapping):
            cov = Coverage(
                scanned_scopes=tuple(cov_raw.get("scanned_scopes") or ()),
                locked_skipped_scopes=tuple(cov_raw.get("locked_skipped_scopes") or ()),
                scanned_artifacts=int(cov_raw.get("scanned_artifacts") or 0),
                locked_skipped_artifacts=cov_raw.get("locked_skipped_artifacts"),
                completeness_ratio=cov_raw.get("completeness_ratio"),
                boundary_crossed_scopes=tuple(cov_raw.get("boundary_crossed_scopes") or ()),
            )
        else:
            cov = build_coverage(
                scanned_scopes=ctx.get("scanned_scopes") or (SCOPE_PUBLIC,),
                locked_skipped_scopes=ctx.get("locked_skipped_scopes") or (),
                scanned_artifacts=int(ctx.get("scanned_artifacts") or 0),
                locked_artifact_count=int(ctx.get("locked_artifact_count") or 0),
                include_locked_artifact_count=bool(ctx.get("include_locked_artifact_count", False)),
                boundary_crossed_scopes=ctx.get("boundary_crossed_scopes") or (),
            )

        outcome = evaluate_tristate_validation_gate(
            has_usage_or_config_error=bool(
                base.get("has_usage_or_config_error")
                or ctx.get("has_usage_or_config_error", False)
                or (base.get("verdict") == VERDICT_ERROR)
            ),
            has_pin_or_trust_error=bool(base.get("has_pin_or_trust_error") or ctx.get("has_pin_or_trust_error", False)),
            has_visible_core_fail=bool(
                base.get("has_visible_core_fail")
                or base.get("errors")
                or (base.get("verdict") == VERDICT_FAIL)
                or (base.get("allow") is False and base.get("verdict") not in (VERDICT_INCOMPLETE, VERDICT_ERROR))
            ),
            has_plugin_fail=bool(base.get("has_plugin_fail", False)),
            has_locked_silos=bool(
                cov.locked_skipped_scopes
                or base.get("has_locked_silos", False)
                or (base.get("verdict") == VERDICT_INCOMPLETE)
            ),
            boundary_crosses_locked=bool(
                cov.boundary_crossed_scopes
                or base.get("boundary_crosses_locked", False)
                or (base.get("boundary_crossed_scopes") or ())
                or (base.get("verdict") == VERDICT_INCOMPLETE)
            ),
            allow_incomplete_scopes=bool(ctx.get("allow_incomplete_scopes", base.get("allow_incomplete_scopes", False))),
            plugin_requests_incomplete=bool(base.get("plugin_requests_incomplete", False)),
        )
        verdict = OUTCOME_TO_VERDICT[outcome]
        exit_code = VERDICT_EXIT_CODES[verdict]
        return ValidationVerdict(
            verdict=verdict,  # type: ignore[arg-type]
            exit_code=exit_code,
            coverage=cov,
            findings=tuple(base.get("findings") or ()),
            errors=tuple(str(e) for e in (base.get("errors") or ())),
            warnings=tuple(str(w) for w in (base.get("warnings") or ())),
            reasons=tuple(str(r) for r in (base.get("reasons") or ())),
        ).to_dict()


def _coverage_weakens(base_cov: Mapping[str, Any], cand_cov: Any) -> bool:
    if not isinstance(cand_cov, Mapping):
        return True
    base_skipped = set(base_cov.get("locked_skipped_scopes") or ())
    cand_skipped = set(cand_cov.get("locked_skipped_scopes") or ())
    if not base_skipped.issubset(cand_skipped):
        return True
    base_crossed = set(base_cov.get("boundary_crossed_scopes") or ())
    cand_crossed = set(cand_cov.get("boundary_crossed_scopes") or ())
    if not base_crossed.issubset(cand_crossed):
        return True
    base_ratio = base_cov.get("completeness_ratio")
    cand_ratio = cand_cov.get("completeness_ratio")
    if isinstance(base_ratio, (int, float)) and not isinstance(base_ratio, bool):
        if not isinstance(cand_ratio, (int, float)) or isinstance(cand_ratio, bool):
            return True
        if cand_ratio > base_ratio:
            return True
    return False


def compose_validate_providers(
    core_result: Mapping[str, Any],
    *,
    context: Mapping[str, Any] | None = None,
    plugins: Sequence[ValidateProvider] | None = None,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run ``ValidateProvider`` plugins strictly post-core under ``2 > 1 > 3 > 0``."""
    raw_verdict = str(core_result.get("verdict") or "").strip().upper()
    if raw_verdict not in VERDICT_PRECEDENCE:
        raw_verdict = VERDICT_PASS if bool(core_result.get("allow", True)) else VERDICT_FAIL

    cov_raw = core_result.get("coverage")
    if isinstance(cov_raw, Coverage):
        cov_dict = cov_raw.to_dict()
    elif isinstance(cov_raw, Mapping):
        cov_dict = {
            "scanned_scopes": list(cov_raw.get("scanned_scopes") or ()),
            "locked_skipped_scopes": list(cov_raw.get("locked_skipped_scopes") or ()),
            "scanned_artifacts": int(cov_raw.get("scanned_artifacts") or 0),
            "locked_skipped_artifacts": cov_raw.get("locked_skipped_artifacts"),
            "completeness_ratio": cov_raw.get("completeness_ratio"),
            "boundary_crossed_scopes": list(cov_raw.get("boundary_crossed_scopes") or ()),
        }
    else:
        cov_dict = None

    eff_result: dict[str, Any] = {
        "verdict": raw_verdict,
        "exit_code": VERDICT_EXIT_CODES[raw_verdict],
        "allow": raw_verdict == VERDICT_PASS,
        "findings": list(core_result.get("findings") or ()),
        "errors": list(core_result.get("errors") or ()),
        "warnings": list(core_result.get("warnings") or ()),
        "reasons": list(core_result.get("reasons") or ()),
        "extension_hooks": [],
    }
    if cov_dict is not None:
        eff_result["coverage"] = dict(cov_dict)

    ctx = dict(context or {})
    allow_incomplete = bool(ctx.get("allow_incomplete_scopes", False))

    for idx, plugin in enumerate(plugins or ()):
        pid = str(getattr(plugin, "provider_id", None) or type(plugin).__name__ or f"validate_plugin_{idx}")
        if any(_is_layer0_rule(r) for r in _extract_exempt_attempts(plugin)):
            eff_result["extension_hooks"].append(
                {
                    "provider_id": pid,
                    "status": "rejected_security_override",
                    "error": "ValidateProvider cannot exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                }
            )
            continue
        try:
            snap = dict(eff_result)
            if "coverage" in eff_result:
                snap["coverage"] = dict(eff_result["coverage"])
            out = plugin.validate(dict(ctx), snap)
        except Exception as exc:  # noqa: BLE001
            eff_result["verdict"] = combine_verdicts(eff_result["verdict"], VERDICT_ERROR)
            eff_result["exit_code"] = VERDICT_EXIT_CODES[eff_result["verdict"]]
            eff_result["allow"] = False
            eff_result["errors"].append(f"{pid}: validate hook error ({exc})")
            eff_result["extension_hooks"].append(
                {"provider_id": pid, "status": "error_load", "error": str(exc)}
            )
            continue

        if not isinstance(out, Mapping):
            eff_result["extension_hooks"].append({"provider_id": pid, "status": "ok"})
            continue

        if any(_is_layer0_rule(r) for r in _extract_exempt_attempts(out)):
            eff_result["extension_hooks"].append(
                {
                    "provider_id": pid,
                    "status": "rejected_security_override",
                    "error": "ValidateProvider output cannot exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                }
            )
            continue

        if "coverage" in eff_result and "coverage" in out:
            if _coverage_weakens(eff_result["coverage"], out["coverage"]):
                eff_result["extension_hooks"].append(
                    {
                        "provider_id": pid,
                        "status": "rejected_security_override",
                        "error": "ValidateProvider cannot delete or weaken Core coverage.",
                    }
                )
                continue

        cur_verdict = eff_result["verdict"]
        cand_verdict = str(out.get("verdict") or "").strip().upper()

        if (
            cur_verdict != VERDICT_PASS
            and (out.get("allow") is True or out.get("override") is True)
            and (not cand_verdict or VERDICT_PRECEDENCE.get(cand_verdict, 0) < VERDICT_PRECEDENCE[cur_verdict])
        ):
            eff_result["extension_hooks"].append(
                {
                    "provider_id": pid,
                    "status": "rejected_security_override",
                    "error": f"ValidateProvider cannot weaken {cur_verdict} verdict.",
                }
            )
            continue

        if cand_verdict:
            if cand_verdict not in VERDICT_PRECEDENCE:
                cand_verdict = VERDICT_ERROR
            if VERDICT_PRECEDENCE[cand_verdict] < VERDICT_PRECEDENCE[cur_verdict]:
                eff_result["extension_hooks"].append(
                    {
                        "provider_id": pid,
                        "status": "rejected_security_override",
                        "error": f"ValidateProvider cannot downgrade {cur_verdict} to {cand_verdict}.",
                    }
                )
                continue
            if cand_verdict == VERDICT_INCOMPLETE and allow_incomplete and cur_verdict == VERDICT_PASS:
                # Explicit --allow-incomplete-scopes permits plugin INCOMPLETE without
                # downgrading any FAIL or ERROR.
                pass
            elif VERDICT_PRECEDENCE[cand_verdict] > VERDICT_PRECEDENCE[cur_verdict]:
                eff_result["verdict"] = cand_verdict
                eff_result["exit_code"] = VERDICT_EXIT_CODES[cand_verdict]
                eff_result["allow"] = cand_verdict == VERDICT_PASS

        if out.get("allow") is False and VERDICT_PRECEDENCE[eff_result["verdict"]] < VERDICT_PRECEDENCE[VERDICT_FAIL]:
            eff_result["verdict"] = VERDICT_FAIL
            eff_result["exit_code"] = EXIT_FAIL
            eff_result["allow"] = False

        for field_name in ("findings", "errors", "warnings", "reasons"):
            for item in out.get(field_name) or ():
                if isinstance(item, str):
                    if item.strip():
                        eff_result[field_name].append(item.strip())
                elif item is not None:
                    eff_result[field_name].append(item)
        if out.get("reason") and str(out["reason"]).strip():
            eff_result["reasons"].append(str(out["reason"]).strip())

        eff_result["extension_hooks"].append({"provider_id": pid, "status": "ok"})

    # Also invoke entry-point ValidateProvider hooks only when enabled or programmatic extensions exist.
    allow_ep_val, has_prog_val = _extensions_discovery_allowed(repo_root, ctx)
    ext_mod = _lazy_cns_extensions() if (allow_ep_val or has_prog_val) else None
    if ext_mod is not None and (has_prog_val or getattr(ext_mod, "has_installed_extensions", lambda: False)()):
        hook_out = ext_mod.run_validate_provider_hooks(
            eff_result,
            context=ctx,
            repo_root=repo_root,
            actor_handle=actor_handle,
            repo_posture=repo_posture,
            trust_policy=trust_policy,
        )
        if "coverage" in eff_result and "coverage" in hook_out:
            if _coverage_weakens(eff_result["coverage"], hook_out["coverage"]):
                eff_result["extension_hooks"].append(
                    {
                        "provider_id": "entry_points",
                        "status": "rejected_security_override",
                        "error": "ValidateProvider cannot delete or weaken Core coverage.",
                    }
                )
            else:
                eff_result["coverage"] = dict(hook_out["coverage"])
        next_v = combine_verdicts(eff_result["verdict"], str(hook_out.get("verdict") or eff_result["verdict"]))
        if next_v == VERDICT_INCOMPLETE and allow_incomplete and eff_result["verdict"] == VERDICT_PASS:
            next_v = VERDICT_PASS
        eff_result["verdict"] = next_v
        eff_result["exit_code"] = VERDICT_EXIT_CODES[next_v]
        eff_result["allow"] = next_v == VERDICT_PASS
        for field_name in ("findings", "errors", "warnings", "reasons"):
            base_len = len(eff_result[field_name])
            ext_items = hook_out.get(field_name) or ()
            if len(ext_items) > base_len:
                eff_result[field_name].extend(ext_items[base_len:])
        if hook_out.get("extension_hooks"):
            eff_result["extension_hooks"].extend(hook_out["extension_hooks"])

    if "coverage" in eff_result and isinstance(eff_result["coverage"], Mapping):
        crossed = list(eff_result["coverage"].get("boundary_crossed_scopes") or ())
        eff_result["boundary_crossed_scopes"] = crossed
        eff_result["boundary_crossed_scope"] = crossed[0] if crossed else None
    return eff_result


# ---------------------------------------------------------------------------
# 6. Exact Touched-Scope Decidability (Boundary Closure)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BoundaryClosureResult:
    """Coarse-only result of Touched-Scope Boundary Closure evaluation.

    Non-disclosure guarantee: NEVER contains opaque locked card IDs, file
    paths, epic names, or locked artifact counts.
    """

    crossed: bool
    boundary_crossed_scopes: tuple[ScopeId, ...]
    reason_codes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "crossed": self.crossed,
            "boundary_crossed_scope": self.boundary_crossed_scopes[0] if self.boundary_crossed_scopes else None,
            "boundary_crossed_scopes": list(self.boundary_crossed_scopes),
            "reason_codes": list(self.reason_codes),
        }


def _extensions_discovery_allowed(repo_root: Path | str | None, ctx: Mapping[str, Any] | None = None) -> tuple[bool, bool]:
    """Return ``(allow_entry_points, has_programmatic)`` without scanning ``entry_points()``.

    Entry-point scans are strictly gated behind explicit ``extensions.enabled: true``
    in caller context or local ``cns_repo_config.yaml``. In-process programmatic
    extensions registered via ``cns_extensions.register_extension()`` are always honored.
    """
    import sys

    ext_loaded = sys.modules.get("cns_extensions") or sys.modules.get("framework.cns_extensions")
    has_prog = bool(ext_loaded is not None and getattr(ext_loaded, "_PROGRAMMATIC_EXTENSIONS", None))

    if isinstance(ctx, Mapping):
        if ctx.get("extensions_enabled") is True:
            return True, has_prog
        ext_cfg = ctx.get("extensions")
        if isinstance(ext_cfg, Mapping) and ext_cfg.get("enabled") is True:
            return True, has_prog
        if ctx.get("extensions_enabled") is False:
            return False, has_prog

    if repo_root is not None:
        root = Path(repo_root).expanduser().resolve()
        try:
            if __package__:
                from . import cns_storage_git as _gp_mod
                from .cns_storage import DEFAULT_BACKEND, DEFAULT_MOUNT, ObjRef, Readable
            else:
                import cns_storage_git as _gp_mod  # type: ignore[no-redef]
                from cns_storage import DEFAULT_BACKEND, DEFAULT_MOUNT, ObjRef, Readable  # type: ignore[no-redef]
        except ImportError:
            return False, has_prog
        gp_store = _gp_mod.get_git_plain_store(root)
        for rel in (
            "cns/cns_repo_config.yaml",
            "eos/cns_repo_config.yaml",
            "eos/eos_repo_config.yaml",
            "framework/cns_repo_config.yaml",
            "framework/eos_repo_config.yaml",
            "cns_repo_config.yaml",
        ):
            cand = root / rel
            try:
                if cand.is_file() and not cand.is_symlink():
                    res = gp_store.read(
                        ObjRef(backend=DEFAULT_BACKEND, mount=DEFAULT_MOUNT, logical_key=rel),
                        viewer=ViewerContext.local_cli(),
                    )
                    if isinstance(res, Readable):
                        txt = res.as_text()
                        if "\nextensions:" in ("\n" + txt):
                            import re as _re
                            block_m = _re.search(r"^extensions\s*:\s*\n((?:[ \t]+.*\n?)*)", txt, _re.MULTILINE)
                            if block_m and _re.search(r"^[ \t]+enabled\s*:\s*true\b", block_m.group(1), _re.MULTILINE | _re.IGNORECASE):
                                return True, has_prog
                    break
            except Exception:  # noqa: BLE001
                continue
    return False, has_prog


def _norm_cns_uri_or_path(raw: str) -> tuple[tuple[str, str] | None, str]:
    """Parse optional ``cns://<backend>/<mount>/<key>`` URI into ``((backend, mount), norm_key)``."""
    text = str(raw or "").strip()
    if text.startswith("cns://"):
        rest = text[len("cns://"):]
        parts = rest.split("/", 2)
        if len(parts) == 3 and parts[0] and parts[1]:
            return (parts[0], parts[1]), _norm_rel_path(parts[2])
        if len(parts) == 2 and parts[0] and parts[1]:
            return (parts[0], parts[1]), ""
    return None, _norm_rel_path(text)


def _norm_rel_path(raw: str) -> str:
    text = str(raw or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if not text:
        return ""
    norm = posixpath.normpath(text)
    if norm == ".":
        return ""
    return norm.rstrip("/") if norm != "/" else norm


def _paths_overlap_coarse(path_a: str, path_b: str) -> bool:
    """Return True if two normalized POSIX paths, ``cns://`` URIs, directory prefixes, or globs overlap."""
    uri_a, a = _norm_cns_uri_or_path(path_a)
    uri_b, b = _norm_cns_uri_or_path(path_b)
    if uri_a is not None and uri_b is not None and uri_a != uri_b:
        return False
    if not a or not b:
        return False
    if a == b:
        return True
    a_glob = any(ch in a for ch in "*?[")
    b_glob = any(ch in b for ch in "*?[")
    if a_glob and not b_glob:
        return fnmatch.fnmatchcase(b, a) or (a.endswith("/**") and (b == a[:-3] or b.startswith(a[:-2])))
    if b_glob and not a_glob:
        return fnmatch.fnmatchcase(a, b) or (b.endswith("/**") and (a == b[:-3] or a.startswith(b[:-2])))
    if a_glob and b_glob:
        a_cut = min((i for i in (a.find(ch) for ch in "*?[") if i >= 0))
        b_cut = min((i for i in (b.find(ch) for ch in "*?[") if i >= 0))
        a_pre = a[:a_cut]
        b_pre = b[:b_cut]
        a_base = a_pre.rstrip("/")
        b_base = b_pre.rstrip("/")
        if not a_base or not b_base:
            return True
        if a_base == b_base or a_base.startswith(b_base + "/") or b_base.startswith(a_base + "/"):
            return True
        # Conservative segment-prefix overlap (e.g. framework/f*.py vs framework/foo/*.py).
        a_dir, _, a_leaf = a_pre.rpartition("/")
        b_dir, _, b_leaf = b_pre.rpartition("/")
        if a_dir == b_dir and (a_leaf.startswith(b_leaf) or b_leaf.startswith(a_leaf)):
            return True
        if a_dir and b_dir:
            if b_dir.startswith(a_dir + "/"):
                b_next = b_dir[len(a_dir) + 1 :].split("/", 1)[0]
                if not a_leaf or b_next.startswith(a_leaf):
                    return True
            if a_dir.startswith(b_dir + "/"):
                a_next = a_dir[len(b_dir) + 1 :].split("/", 1)[0]
                if not b_leaf or a_next.startswith(b_leaf):
                    return True
        return False
    return a.startswith(b + "/") or b.startswith(a + "/")


def compute_boundary_closure(
    viewer_scopes: AbstractSet[ScopeId] | ViewerContext,
    *,
    locked_scopes: Iterable[ScopeId] = (),
    target_scopes: Iterable[ScopeId] = (),
    approved_base_scope: ScopeId | None = None,
    privacy_pin_scope: ScopeId | None = None,
    target_nodes: Iterable[str] = (),
    edge_graph: Mapping[str, Iterable[str]] | None = None,
    node_scopes: Mapping[str, ScopeId] | None = None,
    touched_paths: Iterable[str] = (),
    locked_path_prefixes: Mapping[ScopeId, Iterable[str]] | None = None,
    active_locked_cards: Iterable[Mapping[str, Any]] = (),
    governed_protected_paths: Mapping[ScopeId, Iterable[str]] | None = None,
) -> BoundaryClosureResult:
    """Compute Touched-Scope Decidability (Boundary Closure) against locked scopes.

    Boundary(T) crosses into locked scopes ``L = S \\ V`` iff:
      1. Any target card/epic, ``approved_base_scope``, or ``privacy_pin_scope``
         belongs to a scope outside ``V``.
      2. Any transitive ``depends_on`` / ``moved_to`` / ``spec`` edge reachable
         from ``target_nodes`` exits ``V`` into ``L``.
      3. Any path in ``touched_paths`` (``owns_paths`` / ``owns_refs`` /
         ``reads_paths`` / ``resolved_diff``) overlaps a locked scope's prefix
         envelope, an active ``in_progress`` card in ``L``, or a
         ``protected_paths`` / ``holdout_paths`` entry governed by ``L``.

    Only coarse ``ScopeId`` names and coarse reason codes are returned — NEVER
    opaque locked card IDs, paths, or counts.
    """
    if isinstance(viewer_scopes, ViewerContext):
        visible_set = frozenset(normalize_scope_id(s) for s in viewer_scopes.visible)
    else:
        visible_set = frozenset(normalize_scope_id(s) for s in (viewer_scopes or ()))

    locked_set = {
        normalize_scope_id(s)
        for s in (locked_scopes or ())
        if normalize_scope_id(s) not in visible_set
    }
    crossed: set[ScopeId] = set()
    reasons: set[str] = set()

    def _mark_crossed(scope_val: Any, reason: str) -> None:
        norm_s = normalize_scope_id(scope_val)
        if norm_s not in visible_set:
            crossed.add(norm_s)
            reasons.add(reason)

    # 1. Direct target, approved_base, and privacy pin scopes
    for ts in target_scopes or ():
        if ts is not None and str(ts).strip():
            _mark_crossed(ts, "target_in_locked_scope")
    if approved_base_scope is not None and str(approved_base_scope).strip():
        _mark_crossed(approved_base_scope, "approved_base_in_locked_scope")
    if privacy_pin_scope is not None and str(privacy_pin_scope).strip():
        _mark_crossed(privacy_pin_scope, "privacy_pin_in_locked_scope")

    # 2. Transitive depends_on / moved_to / spec edge closure
    if edge_graph and target_nodes:
        ns_map = node_scopes or {}
        visited: set[str] = set()
        queue: deque[str] = deque(str(n) for n in target_nodes if str(n).strip())
        while queue:
            cur = queue.popleft()
            if cur in visited:
                continue
            visited.add(cur)
            cur_scope = ns_map.get(cur)
            if cur_scope is not None:
                norm_cs = normalize_scope_id(cur_scope)
                if norm_cs not in visible_set or norm_cs in locked_set:
                    _mark_crossed(norm_cs, "transitive_edge_crosses_locked_scope")
                    # Do not traverse further inside a locked silo.
                    continue
            for nxt in edge_graph.get(cur) or ():
                nxt_str = str(nxt).strip()
                if not nxt_str:
                    continue
                nxt_scope = ns_map.get(nxt_str)
                if nxt_scope is not None:
                    norm_ns = normalize_scope_id(nxt_scope)
                    if norm_ns not in visible_set or norm_ns in locked_set:
                        _mark_crossed(norm_ns, "transitive_edge_crosses_locked_scope")
                        visited.add(nxt_str)
                        continue
                if nxt_str not in visited:
                    queue.append(nxt_str)

    # 3. Path/envelope overlap checks (owns_paths, owns_refs, reads_paths, resolved_diff)
    norm_touched: list[str] = []
    for p in touched_paths or ():
        s = str(p or "").strip()
        if not s:
            continue
        _u, _k = _norm_cns_uri_or_path(s)
        if _k:
            norm_touched.append(s)
    if norm_touched:
        if locked_path_prefixes:
            for scope_key, prefixes in locked_path_prefixes.items():
                norm_sk = normalize_scope_id(scope_key)
                if norm_sk in visible_set:
                    continue
                for pref in prefixes or ():
                    if any(_paths_overlap_coarse(tp, pref) for tp in norm_touched):
                        _mark_crossed(norm_sk, "path_overlaps_locked_prefix_envelope")
                        break

        if active_locked_cards:
            for lcard in active_locked_cards:
                if not isinstance(lcard, Mapping):
                    continue
                status = str(lcard.get("status") or "in_progress").strip().lower()
                if status not in ("in_progress", "active", "claimed"):
                    continue
                lc_scope = normalize_scope_id(lcard.get("scope_id") or SCOPE_LOCAL_PRIVATE)
                if lc_scope in visible_set:
                    continue
                lc_paths: list[str] = []
                for field_name in ("owns_paths", "owns_refs", "reads_paths"):
                    raw_val = lcard.get(field_name)
                    if isinstance(raw_val, str) and raw_val.strip():
                        lc_paths.append(raw_val)
                    elif isinstance(raw_val, Iterable):
                        lc_paths.extend(str(x) for x in raw_val if str(x).strip())
                if lc_paths and any(_paths_overlap_coarse(tp, lp) for tp in norm_touched for lp in lc_paths):
                    _mark_crossed(lc_scope, "path_overlaps_active_locked_card")

        if governed_protected_paths:
            for scope_key, prot_pats in governed_protected_paths.items():
                norm_sk = normalize_scope_id(scope_key)
                if norm_sk in visible_set:
                    continue
                for pat in prot_pats or ():
                    if any(_paths_overlap_coarse(tp, pat) for tp in norm_touched):
                        _mark_crossed(norm_sk, "path_overlaps_locked_protected_path")
                        break

    sorted_crossed = tuple(sorted(crossed))
    return BoundaryClosureResult(
        crossed=bool(sorted_crossed),
        boundary_crossed_scopes=sorted_crossed,
        reason_codes=tuple(sorted(reasons)),
    )


__all__ = [
    "BoundaryClosureResult",
    "CorePrivacyGateProvider",
    "CoreValidateProvider",
    "Coverage",
    "CrossScopeFinding",
    "EXIT_ERROR",
    "EXIT_FAIL",
    "EXIT_INCOMPLETE",
    "EXIT_PASS",
    "OUTCOME_TO_VERDICT",
    "PREFLIGHT_EXIT_INCOMPLETE",
    "PREFLIGHT_EXIT_POLICY_BLOCK",
    "PREFLIGHT_EXIT_PASS",
    "PrivacyGateProvider",
    "TRISTATE_GATE_OUTCOMES",
    "TRISTATE_VERDICTS",
    "VERDICT_ERROR",
    "VERDICT_EXIT_CODES",
    "VERDICT_FAIL",
    "VERDICT_INCOMPLETE",
    "VERDICT_PASS",
    "VERDICT_PRECEDENCE",
    "ValidateProvider",
    "ValidationVerdict",
    "build_coverage",
    "combine_verdicts",
    "compose_privacy_gate_providers",
    "compose_validate_providers",
    "compute_boundary_closure",
    "evaluate_tristate_validation_gate",
    "get_layer0_non_exceptable_rules",
    "verdict_precedence_key",
]
