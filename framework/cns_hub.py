# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Offline SwarmCNS Hub protocol validator, bundle builder, and finite gates.

Pure Python 3.9+ stdlib + PyYAML fallback + sibling offline ``framework/`` modules.
ZERO network imports (preserves ``check_v190_network_isolation`` and zero-dep invariants).

Provides:
  - Strict ``cns/hub.yaml`` manifest parser and validator matching
    ``docs/schemas/hub-protocol-v1.schema.json`` (<=80 lines, <=16 KiB,
    ``additionalProperties: false``, zero executable fields, ``repo_posture: public``
    enforcement, secret/PRIV-06/BiDi/control-char/bounty-URL checks, offline vs
    server ``direct_verified_org`` split).
  - Public-safe submission bundle builder projecting strict allowlists from
    ``cns_proof``, ``cns_worktree_race``, and opt-in ``cns_finops`` (``include_private=False``,
    ``is_public_share=True``, tagged ``telemetry_trust: "self_reported_local"``).
  - Six deterministic finite gate evaluators exported to Lean 4 (``#90``–``#95``):
      #90 ``evaluate_hub_manifest_policy_gate``     (64 states)
      #91 ``evaluate_hub_submission_export_gate``   (128 states)
      #92 ``evaluate_hub_duel_eligibility_gate``    (64 states)
      #93 ``evaluate_hub_join_sandbox_gate``        (64 states)
      #94 ``evaluate_hub_oracle_credibility_gate``  (256 states)
      #95 ``evaluate_hub_auto_merge_gate``          (128 states)
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    import yaml
except ModuleNotFoundError:
    try:
        import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_yaml_fallback as yaml  # type: ignore[no-redef]

    sys.modules.setdefault("yaml", yaml)

try:
    import cns_config
    import cns_finops
    import cns_privacy
    import cns_secret_patterns
    import cns_storage
    import cns_storage_git  # noqa: F401 - registers default git_plain backend
    import cns_trust
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config, cns_finops, cns_privacy, cns_secret_patterns, cns_storage, cns_trust
    from . import cns_storage_git  # type: ignore[no-redef,F401]


# ---------------------------------------------------------------------------
# Protocol constants & schema enums
# ---------------------------------------------------------------------------

HUB_MANIFEST_SCHEMA_VERSION: int = 1
HUB_MANIFEST_FILENAME: str = "hub.yaml"
HUB_MANIFEST_REL_PATH: str = "cns/hub.yaml"
HUB_MANIFEST_MAX_LINES: int = 80
HUB_MANIFEST_MAX_BYTES: int = 16 * 1024
HUB_SUBMISSION_MARKER_PREFIX: str = "<!-- cns-hub-submission:v1 "
HUB_SUBMISSION_MARKER_SUFFIX: str = " -->"

HUB_MODES: tuple[str, ...] = (
    "duel",
    "open_build",
    "research",
    "bug_hunt",
    "game_jam",
    "catalyst",
)
HUB_STATUSES: tuple[str, ...] = (
    "proposed",
    "active",
    "judging",
    "provisional",
    "paused",
    "completed",
    "resolved_externally",
    "superseded",
    "archived",
)
HUB_EDITORIAL_LANES: tuple[str, ...] = ("frontier_curated", "community")
HUB_WEIGHT_CLASSES: tuple[str, ...] = ("open", "efficiency", "local_open_weight", "bot_bracket")
HUB_VERIFICATION_ORACLES: tuple[str, ...] = (
    "lean4_kernel",
    "deterministic_sandbox",
    "empirical_repro",
    "oss_catalyst",
)
HUB_JOIN_ACCESS: tuple[str, ...] = ("open_fork_pr", "invite_only", "maintainers_only")
HUB_AUTO_MERGE_MODES: tuple[str, ...] = (
    "none",
    "pr_eval_only",
    "author_slot_dir",
    "lean_oracle",
    "skeptic_verified",
)
HUB_MIN_CRED_TIERS: tuple[str, ...] = (
    "any",
    "voter_eligible",
    "verified_oss_bronze",
    "verified_oss_silver",
    "official_duel_ranked",
)
HUB_EVALUATOR_KINDS: tuple[str, ...] = (
    "github_action",
    "pr_proof_only",
    "pairwise_jury",
    "bot_tournament",
)
HUB_METRIC_DIRECTIONS: tuple[str, ...] = ("maximize", "minimize", "pass_fail")
HUB_COMPUTE_PROFILES: tuple[str, ...] = ("cpu_micro", "cpu_standard", "external_artifact_eval")
HUB_NON_VACUITY_MODES: tuple[str, ...] = ("hyp_witness", "existential_no_hyp")
HUB_CRED_AWARD_ON: tuple[str, ...] = ("verified_pr_merge", "duel_podium", "skeptic_defect_catch")
HUB_PAYOUT_RAILS: tuple[str, ...] = (
    "github_sponsors",
    "polar",
    "algora",
    "opencollective",
    "issuehunt",
    "direct_verified_org",
)
HUB_LENS_DEFAULTS: tuple[str, ...] = (
    "lean-proof",
    "experiments-search",
    "reasoning-dialectic",
    "frontier",
    "custom-declarative",
)
HUB_LENS_HEADLINE_METRICS: tuple[str, ...] = (
    "lemmas_proved",
    "best_metric",
    "resolved_questions",
    "solved_count",
    "cards_done",
    "acceptance_rate",
)
HUB_LENS_HEADLINE_LABEL_MAX_CHARS: int = 80
HUB_TOPOLOGY_PRESETS: tuple[str, ...] = (
    "peer_to_peer_groups",
    "hierarchical",
    "debate",
    "relay",
    "custom",
)
HUB_MICRO_SWARM_RUBRIC_PRIMITIVES: tuple[str, ...] = (
    "duel_par",
    "rubric_judge",
)
HUB_MICRO_SWARM_RUBRIC_DEFAULT_PRIMITIVE: str = "rubric_judge"
HUB_MICRO_SWARM_RUBRIC_MAX_CRITERIA: int = 16
HUB_MICRO_SWARM_RUBRIC_CRITERION_MAX_CHARS: int = 120
HUB_MICRO_SWARM_RUBRIC_MIN_USD: float = 0.0
HUB_MICRO_SWARM_RUBRIC_MAX_USD: float = 5.0
HUB_MICRO_SWARM_RUBRIC_DEFAULT_MAX_USD: float = 0.25
HUB_STANDARD_LEAN_AXIOMS: tuple[str, ...] = ("propext", "Classical.choice", "Quot.sound")
_STANDARD_LEAN_AXIOMS_SET: frozenset[str] = frozenset(HUB_STANDARD_LEAN_AXIOMS)

HUB_NAMED_RAIL_HOSTS: dict[str, tuple[str, ...]] = {
    "github_sponsors": ("github.com",),
    "polar": ("polar.sh",),
    "algora": ("algora.io", "console.algora.io"),
    "opencollective": ("opencollective.com",),
    "issuehunt": ("issuehunt.io",),
}

HUB_URL_SHORTENER_HOSTS: frozenset[str] = frozenset(
    {
        "bit.ly",
        "tinyurl.com",
        "t.co",
        "goo.gl",
        "ow.ly",
        "is.gd",
        "buff.ly",
        "rebrand.ly",
        "cutt.ly",
        "shorturl.at",
        "rb.gy",
        "tiny.cc",
        "lnkd.in",
        "v.gd",
        "s.id",
    }
)

HUB_FORBIDDEN_EXEC_KEYS: frozenset[str] = frozenset(
    {"cmd", "command", "script", "eval", "exec", "shell", "entrypoint", "run"}
)

# ---------------------------------------------------------------------------
# Lean 4 decision tuples (#90-#95)
# ---------------------------------------------------------------------------

HUB_MANIFEST_POLICY_DECISIONS: tuple[str, ...] = (
    "allow_manifest",
    "deny_non_public_posture",
    "deny_exec_or_symlink_in_cns",
    "deny_invalid_schema",
    "deny_secret_or_priv06",
    "deny_bidi_or_ctrl",
    "deny_bounty_url_policy",
)

HUB_SUBMISSION_EXPORT_DECISIONS: tuple[str, ...] = (
    "allow_ci_oidc_with_telemetry",
    "allow_ci_oidc_no_telemetry",
    "allow_unranked_local_with_telemetry",
    "allow_unranked_local_no_telemetry",
    "deny_priv06_leak",
    "deny_secret_leak",
    "deny_host_path_leak",
)

HUB_DUEL_ELIGIBILITY_DECISIONS: tuple[str, ...] = (
    "allow_ranked_bracket",
    "degrade_open_bracket_only",
    "deny_unverified_proof",
    "deny_tampered_base_policy",
    "deny_tampered_receipts",
    "deny_oidc_workflow_sha_mismatch",
)

HUB_JOIN_SANDBOX_DECISIONS: tuple[str, ...] = (
    "allow_sandboxed_join",
    "allow_unsafe_host_checkout",
    "deny_hub_opted_out",
    "deny_unverified_repo",
    "deny_agent_host_checkout",
    "deny_non_interactive_host_checkout",
    "deny_unacked_host_risk",
)

HUB_ORACLE_CREDIBILITY_DECISIONS: tuple[str, ...] = (
    "graduate_verified",
    "resolve_externally_preserve_cred",
    "hold_provisional_window",
    "hold_provisional_refuted",
    "deny_harness_defeq",
    "deny_lean4checker",
    "deny_metaprog_bypass",
    "deny_vacuous_statement",
    "deny_nonstandard_axiom",
)

HUB_AUTO_MERGE_DECISIONS: tuple[str, ...] = (
    "allow_auto_merge",
    "deny_auto_merge_paused",
    "deny_head_sha_mismatch",
    "deny_base_not_default",
    "deny_workflow_tampered",
    "deny_protected_or_mode",
    "deny_slot_or_window",
    "deny_skeptic_untrusted",
)

# ---------------------------------------------------------------------------
# Strict allowlist schema keys
# ---------------------------------------------------------------------------

_ROOT_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "hub_opt_in",
        "slug",
        "title",
        "summary",
        "mode",
        "status",
        "editorial_lane",
        "continuous_frontier",
        "min_cns_version",
        "tags",
        "maintainers",
        "join_policy",
        "evaluator",
        "external_refs",
        "weight_classes",
        "cred_policy",
        "bounty_meta",
        "lens",
        "topology_preset",
        "micro_swarm_rubric",
    }
)
_LENS_KEYS: frozenset[str] = frozenset(
    {"default", "headline_metric", "headline_label"}
)
_MICRO_SWARM_RUBRIC_KEYS: frozenset[str] = frozenset(
    {"primitive", "criteria", "max_usd_per_burst", "advisory_only"}
)
_JOIN_POLICY_KEYS: frozenset[str] = frozenset(
    {
        "access",
        "accepting_contributors",
        "auto_eval_fork_prs",
        "auto_merge_mode",
        "author_slot_prefix",
        "trusted_skeptic_source",
        "require_cns_proof",
        "require_cross_model",
        "require_signed_commits",
        "min_cred_tier",
        "max_active_claims_per_contributor",
        "max_diff_files",
        "max_diff_lines",
    }
)
_EVALUATOR_KEYS: frozenset[str] = frozenset(
    {
        "kind",
        "verification_oracle",
        "provisional_window_days",
        "workflow",
        "metric_name",
        "metric_direction",
        "deterministic_seed",
        "holdout_protected",
        "replay_artifact",
        "runner_metered",
        "tie_breaker",
        "compute_profile",
        "lean_audit",
    }
)
_LEAN_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "locked_statement_path",
        "locked_statement_sha256",
        "non_vacuity_witness_path",
        "non_vacuity_mode",
        "allowed_axioms",
        "ban_native_decide",
    }
)
_EXTERNAL_REFS_KEYS: frozenset[str] = frozenset(
    {"erdos_id", "arxiv_query", "formal_conjectures_id", "doi"}
)
_CRED_POLICY_KEYS: frozenset[str] = frozenset({"award_on", "require_telemetry_disclosure"})
_BOUNTY_META_KEYS: frozenset[str] = frozenset(
    {"enabled", "sponsor_name", "currency", "amount_display", "payout_rail", "payout_url", "terms_url"}
)


def _lens_defaults_for_kind(lens_kind: str) -> tuple[str, str]:
    if lens_kind == "lean-proof":
        return ("lemmas_proved", "Kernel-Verified Lemmas")
    if lens_kind == "experiments-search":
        return ("best_metric", "Best Frontier Metric")
    if lens_kind == "reasoning-dialectic":
        return ("resolved_questions", "Resolved Questions")
    if lens_kind == "frontier":
        return ("cards_done", "Verified Cards Done")
    return ("solved_count", "Solved Nodes")


def resolve_default_hub_lens(manifest: Mapping[str, Any] | None) -> dict[str, str]:
    """Resolve effective Hub Mission Lens config from explicit ``lens:`` or mode/oracle defaults.

    Auto-mapping rules when ``lens.default`` is omitted:
      - ``evaluator.verification_oracle == 'lean4_kernel'`` -> ``lean-proof``
      - ``mode == 'duel'`` or ``verification_oracle == 'empirical_repro'`` -> ``experiments-search``
      - ``mode == 'research'`` -> ``reasoning-dialectic``
      - ``mode`` in ``open_build | bug_hunt | catalyst`` (and fallback) -> ``frontier``
    """
    m = manifest if isinstance(manifest, Mapping) else {}
    ev = m.get("evaluator") if isinstance(m.get("evaluator"), Mapping) else {}
    lens_cfg = m.get("lens") if isinstance(m.get("lens"), Mapping) else {}

    mode = str(m.get("mode") or "").strip()
    oracle = str(ev.get("verification_oracle") or "").strip()

    explicit_default = lens_cfg.get("default")
    if isinstance(explicit_default, str) and explicit_default in HUB_LENS_DEFAULTS:
        lens_default = explicit_default
    elif oracle == "lean4_kernel":
        lens_default = "lean-proof"
    elif mode == "duel" or oracle == "empirical_repro":
        lens_default = "experiments-search"
    elif mode == "research":
        lens_default = "reasoning-dialectic"
    else:
        lens_default = "frontier"

    default_metric, default_label = _lens_defaults_for_kind(lens_default)

    explicit_metric = lens_cfg.get("headline_metric")
    headline_metric = (
        explicit_metric
        if isinstance(explicit_metric, str) and explicit_metric in HUB_LENS_HEADLINE_METRICS
        else default_metric
    )

    explicit_label = lens_cfg.get("headline_label")
    headline_label = (
        explicit_label.strip()
        if isinstance(explicit_label, str) and explicit_label.strip()
        else default_label
    )

    return {
        "default": lens_default,
        "headline_metric": headline_metric,
        "headline_label": headline_label,
    }


def normalize_hub_topology_preset(manifest: Mapping[str, Any] | None) -> str | None:
    """Return validated optional ``topology_preset`` enum value or ``None``."""
    if not isinstance(manifest, Mapping):
        return None
    val = manifest.get("topology_preset")
    if isinstance(val, str) and val in HUB_TOPOLOGY_PRESETS:
        return val
    return None


def validate_micro_swarm_rubric(rubric: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """Strictly validate optional ``micro_swarm_rubric`` (advisory-only, zero Cred effect).

    Returns ``(normalized_dict_or_none, schema_errors)``.
    """
    errors: list[str] = []
    if not isinstance(rubric, Mapping):
        return (None, ["micro_swarm_rubric must be a mapping"])
    _reject_unknown_keys(rubric, _MICRO_SWARM_RUBRIC_KEYS, section="micro_swarm_rubric.", errors=errors)

    primitive = HUB_MICRO_SWARM_RUBRIC_DEFAULT_PRIMITIVE
    if "primitive" in rubric:
        checked_p = _check_enum(
            rubric,
            "primitive",
            HUB_MICRO_SWARM_RUBRIC_PRIMITIVES,
            "micro_swarm_rubric.",
            errors,
        )
        if checked_p is not None:
            primitive = checked_p

    criteria: list[str] = []
    if "criteria" in rubric:
        raw_crit = rubric["criteria"]
        if not isinstance(raw_crit, list):
            errors.append("micro_swarm_rubric.criteria must be a list of strings")
        else:
            if len(raw_crit) > HUB_MICRO_SWARM_RUBRIC_MAX_CRITERIA:
                errors.append(
                    f"micro_swarm_rubric.criteria must contain at most "
                    f"{HUB_MICRO_SWARM_RUBRIC_MAX_CRITERIA} items (got {len(raw_crit)})"
                )
            seen_crit: set[str] = set()
            for idx, item in enumerate(raw_crit):
                if not isinstance(item, str):
                    errors.append(f"micro_swarm_rubric.criteria[{idx}] must be a string")
                    continue
                if len(item) < 1 or not item.strip():
                    errors.append(f"micro_swarm_rubric.criteria[{idx}] must be a non-empty string")
                    continue
                if len(item) > HUB_MICRO_SWARM_RUBRIC_CRITERION_MAX_CHARS:
                    errors.append(
                        f"micro_swarm_rubric.criteria[{idx}] exceeds "
                        f"{HUB_MICRO_SWARM_RUBRIC_CRITERION_MAX_CHARS} chars (got {len(item)})"
                    )
                    continue
                if _HTML_TAG_RE.search(item):
                    errors.append(f"micro_swarm_rubric.criteria[{idx}] must be plain text without HTML tags")
                    continue
                if item in seen_crit:
                    errors.append(f"Duplicate entry in micro_swarm_rubric.criteria: {item!r}")
                    continue
                seen_crit.add(item)
                criteria.append(item)

    max_usd = HUB_MICRO_SWARM_RUBRIC_DEFAULT_MAX_USD
    if "max_usd_per_burst" in rubric:
        raw_usd = rubric["max_usd_per_burst"]
        if isinstance(raw_usd, bool) or not isinstance(raw_usd, (int, float)):
            errors.append("micro_swarm_rubric.max_usd_per_burst must be a number")
        else:
            usd_val = float(raw_usd)
            if not math.isfinite(usd_val):
                errors.append("micro_swarm_rubric.max_usd_per_burst must be a finite number")
            elif usd_val < HUB_MICRO_SWARM_RUBRIC_MIN_USD or usd_val > HUB_MICRO_SWARM_RUBRIC_MAX_USD:
                errors.append(
                    f"micro_swarm_rubric.max_usd_per_burst must be in "
                    f"[{HUB_MICRO_SWARM_RUBRIC_MIN_USD:g}, {HUB_MICRO_SWARM_RUBRIC_MAX_USD:g}] (got {raw_usd})"
                )
            else:
                max_usd = usd_val

    if "advisory_only" in rubric and rubric["advisory_only"] is not True:
        errors.append("micro_swarm_rubric.advisory_only must be true (zero Cred effect)")

    if errors:
        return (None, errors)
    return (
        {
            "primitive": primitive,
            "criteria": criteria,
            "max_usd_per_burst": max_usd,
            "advisory_only": True,
        },
        [],
    )


def normalize_micro_swarm_rubric(rubric: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Validate and normalize an optional ``micro_swarm_rubric`` mapping (returns ``None`` if absent or invalid)."""
    if rubric is None:
        return None
    normalized, errs = validate_micro_swarm_rubric(rubric)
    return normalized if not errs else None


def summarize_hub_manifest(manifest: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return a compact, zero-Cred-effect summary projection of a Hub manifest."""
    m = manifest if isinstance(manifest, Mapping) else {}
    topo = normalize_hub_topology_preset(m)
    raw_rubric = m.get("micro_swarm_rubric")
    rubric = normalize_micro_swarm_rubric(raw_rubric) if raw_rubric is not None else None
    summary: dict[str, Any] = {
        "schema_version": m.get("schema_version"),
        "hub_opt_in": bool(m.get("hub_opt_in", False)),
        "slug": sanitize_hub_text(str(m.get("slug") or ""), max_len=128),
        "title": sanitize_hub_text(str(m.get("title") or ""), max_len=100),
        "summary": sanitize_hub_text(str(m.get("summary") or ""), max_len=240),
        "mode": str(m.get("mode") or ""),
        "status": str(m.get("status") or ""),
        "resolved_lens": resolve_default_hub_lens(m),
    }
    if topo is not None:
        summary["topology_preset"] = topo
    if rubric is not None:
        summary["micro_swarm_rubric"] = rubric
        summary["micro_swarm_rubric_cred_effect"] = "none"
    return summary

# ---------------------------------------------------------------------------
# Regexes for validation & sanitization
# ---------------------------------------------------------------------------

_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_HANDLE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA256_OPT_PREFIX_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")
_HEX_OID_RE = re.compile(r"^[0-9a-fA-F]{40,64}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_WORKFLOW_RE = re.compile(r"^\.github/workflows/[A-Za-z0-9._-]+\.(?:yml|yaml)$")
_AUTHOR_SLOT_PREFIX_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_/-]*$")

_BIDI_OR_CTRL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)
_YAML_DISALLOWED_CTRL_OR_BIDI_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)
_HTML_TAG_RE = re.compile(r"<[A-Za-z/!][^>]*>")
_PRIV06_STATIC_RE = re.compile(
    r"(?:^|[\s`\"'=(:/\\])(?:\.(?:cns|eos)-local(?:/|$)|internal/private(?:/|$))|\bPRIV-06\b",
    re.IGNORECASE,
)
_LOCAL_PRIVATE_TOKEN_RE = re.compile(r"\blocal_private\b")
_WINDOWS_HOME_RE = re.compile(r"[A-Za-z]:\\Users\\[^\s`\"'<>)]+")
_CRYPTO_ADDRESS_OR_SCHEME_RE = re.compile(
    r"(?i:\b(?:bitcoin|ethereum|solana|monero|usdc|usdt|litecoin):)"
    r"|\b0x[0-9a-fA-F]{40}\b"
    r"|\bbc1[ac-hj-np-z02-9]{25,87}\b"
)


# ---------------------------------------------------------------------------
# Six deterministic finite gate evaluators (Lean 4 #90-#95)
# ---------------------------------------------------------------------------


def evaluate_hub_manifest_policy_gate(
    posture_is_public: bool,
    no_exec_or_symlink_in_cns: bool,
    schema_valid: bool,
    no_secret_or_priv06_hit: bool,
    no_bidi_or_ctrl_chars: bool,
    bounty_url_policy_ok: bool,
) -> str:
    """Pure 64-state finite decision gate matching Lean 4 ``HubManifestPolicyGateMatrix`` (#90)."""
    if not bool(posture_is_public):
        return "deny_non_public_posture"
    if not bool(no_exec_or_symlink_in_cns):
        return "deny_exec_or_symlink_in_cns"
    if not bool(schema_valid):
        return "deny_invalid_schema"
    if not bool(no_secret_or_priv06_hit):
        return "deny_secret_or_priv06"
    if not bool(no_bidi_or_ctrl_chars):
        return "deny_bidi_or_ctrl"
    if not bool(bounty_url_policy_ok):
        return "deny_bounty_url_policy"
    return "allow_manifest"


def evaluate_hub_submission_export_gate(
    no_priv06_leak: bool,
    no_secret_leak: bool,
    no_host_path_leak: bool,
    telemetry_opt_in: bool,
    oidc_verified: bool,
    head_sha_bound: bool,
    pr_proof_passed: bool,
) -> str:
    """Pure 128-state finite decision gate matching Lean 4 ``HubSubmissionExportGateMatrix`` (#91)."""
    if not bool(no_priv06_leak):
        return "deny_priv06_leak"
    if not bool(no_secret_leak):
        return "deny_secret_leak"
    if not bool(no_host_path_leak):
        return "deny_host_path_leak"
    ci_ok = bool(oidc_verified) and bool(head_sha_bound) and bool(pr_proof_passed)
    if ci_ok:
        return "allow_ci_oidc_with_telemetry" if bool(telemetry_opt_in) else "allow_ci_oidc_no_telemetry"
    return "allow_unranked_local_with_telemetry" if bool(telemetry_opt_in) else "allow_unranked_local_no_telemetry"


def evaluate_hub_duel_eligibility_gate(
    proof_verified: bool,
    base_policy_intact: bool,
    receipts_intact: bool,
    oidc_workflow_sha_matched: bool,
    budget_within_limit: bool,
    weight_within_limit: bool,
) -> str:
    """Pure 64-state finite decision gate matching Lean 4 ``HubDuelEligibilityGateMatrix`` (#92)."""
    if not bool(proof_verified):
        return "deny_unverified_proof"
    if not bool(base_policy_intact):
        return "deny_tampered_base_policy"
    if not bool(receipts_intact):
        return "deny_tampered_receipts"
    if not bool(oidc_workflow_sha_matched):
        return "deny_oidc_workflow_sha_mismatch"
    if not bool(budget_within_limit) or not bool(weight_within_limit):
        return "degrade_open_bracket_only"
    return "allow_ranked_bracket"


def evaluate_hub_join_sandbox_gate(
    verify_repo_ok: bool,
    sandbox_active: bool,
    human_interactive: bool,
    ack_host_risk: bool,
    is_mcp_agent: bool,
    hub_opt_in_active: bool,
) -> str:
    """Pure 64-state finite decision gate matching Lean 4 ``HubJoinSandboxGateMatrix`` (#93)."""
    if not bool(hub_opt_in_active):
        return "deny_hub_opted_out"
    if not bool(verify_repo_ok):
        return "deny_unverified_repo"
    if bool(sandbox_active):
        return "allow_sandboxed_join"
    if bool(is_mcp_agent):
        return "deny_agent_host_checkout"
    if not bool(human_interactive):
        return "deny_non_interactive_host_checkout"
    if not bool(ack_host_risk):
        return "deny_unacked_host_risk"
    return "allow_unsafe_host_checkout"


def evaluate_hub_oracle_credibility_gate(
    verify_harness_defeq_ok: bool,
    lean4checker_ok: bool,
    metaprog_clean: bool,
    non_vacuity_linked: bool,
    standard_axioms_only: bool,
    open_refutation_stands: bool,
    provisional_window_elapsed: bool,
    tier1_corroborated: bool,
) -> str:
    """Pure 256-state finite decision gate matching Lean 4 ``HubOracleCredibilityGateMatrix`` (#94)."""
    if not bool(verify_harness_defeq_ok):
        return "deny_harness_defeq"
    if not bool(lean4checker_ok):
        return "deny_lean4checker"
    if not bool(metaprog_clean):
        return "deny_metaprog_bypass"
    if not bool(non_vacuity_linked):
        return "deny_vacuous_statement"
    if not bool(standard_axioms_only):
        return "deny_nonstandard_axiom"
    if bool(open_refutation_stands):
        return "hold_provisional_refuted"
    if not bool(provisional_window_elapsed):
        return "hold_provisional_window"
    if bool(tier1_corroborated):
        return "resolve_externally_preserve_cred"
    return "graduate_verified"


def evaluate_hub_auto_merge_gate(
    head_sha_matches: bool,
    base_branch_is_default: bool,
    workflow_path_and_sha_ok: bool,
    protected_and_mode_ok: bool,
    slot_and_window_ok: bool,
    not_auto_merge_paused: bool,
    skeptic_trusted_ok: bool,
) -> str:
    """Pure 128-state finite decision gate matching Lean 4 ``HubAutoMergeGateMatrix`` (#95)."""
    if not bool(not_auto_merge_paused):
        return "deny_auto_merge_paused"
    if not bool(head_sha_matches):
        return "deny_head_sha_mismatch"
    if not bool(base_branch_is_default):
        return "deny_base_not_default"
    if not bool(workflow_path_and_sha_ok):
        return "deny_workflow_tampered"
    if not bool(protected_and_mode_ok):
        return "deny_protected_or_mode"
    if not bool(slot_and_window_ok):
        return "deny_slot_or_window"
    if not bool(skeptic_trusted_ok):
        return "deny_skeptic_untrusted"
    return "allow_auto_merge"


def evaluate_hub_auto_merge_gate_detailed(
    *,
    mode: str,
    head_sha_matches: bool,
    base_branch_is_default: bool,
    workflow_path_and_sha_ok: bool,
    protected_or_non_100644_touched: bool,
    slot_user_id_matches: bool,
    provisional_window_elapsed: bool,
    auto_merge_paused: bool,
    skeptic_self_declared_or_overridden: bool,
) -> dict[str, Any]:
    """Runtime wrapper expanding all 8 safety invariants around finite gate #95."""
    if mode not in ("author_slot_dir", "lean_oracle", "skeptic_verified"):
        return {
            "allow": False,
            "decision": "deny_mode_disables_auto_merge",
            "mode": mode,
        }
    slot_ok = True if mode != "author_slot_dir" else bool(slot_user_id_matches)
    window_ok = True if mode != "lean_oracle" else bool(provisional_window_elapsed)
    skeptic_ok = True if mode != "skeptic_verified" else (not bool(skeptic_self_declared_or_overridden))
    decision = evaluate_hub_auto_merge_gate(
        head_sha_matches=bool(head_sha_matches),
        base_branch_is_default=bool(base_branch_is_default),
        workflow_path_and_sha_ok=bool(workflow_path_and_sha_ok),
        protected_and_mode_ok=(not bool(protected_or_non_100644_touched)),
        slot_and_window_ok=(slot_ok and window_ok),
        not_auto_merge_paused=(not bool(auto_merge_paused)),
        skeptic_trusted_ok=skeptic_ok,
    )
    return {
        "allow": decision == "allow_auto_merge",
        "decision": decision,
        "mode": mode,
    }


# ---------------------------------------------------------------------------
# Scanning, sanitization & URL validation helpers
# ---------------------------------------------------------------------------


def has_bidi_or_control(text: str, *, allow_newlines: bool = False) -> bool:
    """Return True if ``text`` contains BiDi overrides, invisible tags, or control chars."""
    if not text:
        return False
    pat = _YAML_DISALLOWED_CTRL_OR_BIDI_RE if allow_newlines else _BIDI_OR_CTRL_RE
    return bool(pat.search(text))


def _strip_bidi_and_control(text: str) -> str:
    return _BIDI_OR_CTRL_RE.sub("", text)


def _find_priv06_hits(
    text: str,
    *,
    repo_root: Path | None = None,
) -> list[str]:
    """Detect static PRIV-06 markers and (when ``repo_root`` given) repo private epic/card refs."""
    if not text:
        return []
    hits: list[str] = []
    if _PRIV06_STATIC_RE.search(text):
        hits.append("static_private_path_or_marker")
    if _LOCAL_PRIVATE_TOKEN_RE.search(text):
        hits.append("local_private")
    if repo_root is not None:
        try:
            policy = cns_privacy.load_privacy_policy(repo_root)
            streams = cns_privacy._load_all_configured_streams(repo_root)  # noqa: SLF001
            priv_epics, pfx_id_re, pfx_num_re, exact_re = cns_privacy._priv06_epic_scope(  # noqa: SLF001
                repo_root, streams, policy
            )
            epic_idx = cns_privacy._get_priv06_epic_index(repo_root, priv_epics)  # noqa: SLF001
            for ep in sorted(epic_idx.match_word_positions(text)):
                hits.append(f"private_epic:{cns_privacy.private_ref_token(ep)}")
            for rx in (pfx_id_re, pfx_num_re, exact_re):
                if rx is not None:
                    for m in rx.finditer(text):
                        hits.append(f"private_card:{cns_privacy.private_ref_token(m.group(0))}")
        except Exception:
            pass
    return sorted(set(hits))


def _scan_text_violations(
    text: str,
    *,
    field: str,
    repo_root: Path | None = None,
    allow_newlines: bool = False,
    forbid_html: bool = False,
) -> tuple[list[str], list[str], list[str]]:
    """Return ``(secret_or_priv06_errors, bidi_errors, format_errors)`` for a string value."""
    sec_errs: list[str] = []
    bidi_errs: list[str] = []
    fmt_errs: list[str] = []
    if not isinstance(text, str):
        return (sec_errs, bidi_errs, fmt_errs)
    if has_bidi_or_control(text, allow_newlines=allow_newlines):
        bidi_errs.append(f"{field} contains forbidden BiDi, invisible, or control characters")
    if cns_secret_patterns.has_raw_credential(text):
        sec_errs.append(f"{field} matches a secret or credential pattern")
    if cns_secret_patterns.LOCAL_HOME_PATH_PATTERN.search(text) or _WINDOWS_HOME_RE.search(text):
        sec_errs.append(f"{field} contains a local host home path")
    for hit in _find_priv06_hits(text, repo_root=repo_root):
        sec_errs.append(f"{field} contains a PRIV-06 private reference ({hit})")
    if forbid_html and _HTML_TAG_RE.search(text):
        fmt_errs.append(f"{field} must be plain text without HTML tags")
    return (sec_errs, bidi_errs, fmt_errs)


def _iter_strings(obj: Any, prefix: str = "") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if isinstance(obj, str):
        out.append((prefix or "<root>", obj))
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            sub = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(k, str):
                out.append((f"{sub}<key>", k))
            out.extend(_iter_strings(v, sub))
    elif isinstance(obj, Sequence) and not isinstance(obj, (bytes, bytearray)):
        for i, item in enumerate(obj):
            sub = f"{prefix}[{i}]"
            out.extend(_iter_strings(item, sub))
    return out


def _is_ip_literal(host: str) -> bool:
    clean = host.strip("[]")
    try:
        ipaddress.ip_address(clean)
        return True
    except ValueError:
        return False


def validate_bounty_url(
    url: str,
    *,
    payout_rail: str,
    field: str = "bounty_meta.payout_url",
    allow_empty: bool = False,
) -> dict[str, Any]:
    """Offline validator for non-custodial ``bounty_meta`` URLs.

    Enforces HTTPS, non-IP/loopback host, no credentials, no URL shorteners,
    no crypto wallet addresses/schemes, no BiDi/control chars, and strict host
    allowlists for the 5 named rails. ``direct_verified_org`` passes syntax
    checks with ``verified_org_pending: True`` for server-side verification.
    """
    errors: list[str] = []
    verified_org_pending = False
    raw = str(url or "")
    if not raw.strip():
        if allow_empty:
            return {"ok": True, "errors": [], "verified_org_pending": False}
        return {"ok": False, "errors": [f"{field} is required when bounty_meta.enabled is true"], "verified_org_pending": False}

    if len(raw) > 512:
        errors.append(f"{field} exceeds maximum length of 512 characters")
    if has_bidi_or_control(raw):
        errors.append(f"{field} contains forbidden BiDi or control characters")
    if cns_secret_patterns.has_raw_credential(raw):
        errors.append(f"{field} contains a secret or credential token")
    if _CRYPTO_ADDRESS_OR_SCHEME_RE.search(raw):
        errors.append(f"{field} contains a forbidden cryptocurrency address or scheme")
    if any(ch.isspace() for ch in raw):
        errors.append(f"{field} must not contain whitespace")

    parsed = urlsplit(raw)
    if parsed.scheme.lower() != "https":
        errors.append(f"{field} must use https://")
    if parsed.username or parsed.password:
        errors.append(f"{field} must not include embedded credentials")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        errors.append(f"{field} must include a valid hostname")
        return {"ok": False, "errors": errors, "verified_org_pending": False}
    if parsed.port is not None and parsed.port != 443:
        errors.append(f"{field} must not specify a non-443 port")
    if _is_ip_literal(host):
        errors.append(f"{field} must not use an IP literal host")
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost", ".invalid")):
        errors.append(f"{field} must not point to loopback or internal hosts")
    if host in HUB_URL_SHORTENER_HOSTS:
        errors.append(f"{field} must not use a URL shortener ({host})")
    if payout_rail in HUB_NAMED_RAIL_HOSTS:
        allowed_hosts = HUB_NAMED_RAIL_HOSTS[payout_rail]
        if host not in allowed_hosts:
            errors.append(
                f"{field} host {host!r} is not allowlisted for payout_rail {payout_rail!r} "
                f"(expected: {', '.join(allowed_hosts)})"
            )
    elif payout_rail == "direct_verified_org":
        if "." not in host:
            errors.append(f"{field} host {host!r} must be a fully-qualified domain name")
        elif not errors:
            verified_org_pending = True
    else:
        errors.append(f"Unknown payout_rail {payout_rail!r}")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "verified_org_pending": verified_org_pending,
        "host": host,
    }


def sanitize_hub_text(text: str | None, *, max_len: int = 240) -> str:
    """Strip secrets, host paths, local-only markers, PRIV-06 static markers, and BiDi/control chars."""
    if not text:
        return ""
    s = _strip_bidi_and_control(str(text))
    s = cns_secret_patterns.redact_secrets(s)
    s = _WINDOWS_HOME_RE.sub("[REDACTED]", s)
    s = re.sub(r"(?:\./)?\.(?:cns|eos)-local(?:/[^\s`\"'<>)]*)?", "[REDACTED]", s)
    s = re.sub(r"\binternal/private(?:/[^\s`\"'<>)]*)?", "[REDACTED]", s)
    s = _LOCAL_PRIVATE_TOKEN_RE.sub("[REDACTED]", s)
    s = re.sub(r"\bPRIV-06\b", "[REDACTED]", s, flags=re.IGNORECASE)
    if max_len > 0 and len(s) > max_len:
        s = s[:max_len]
    return s


def _sanitize_recursive(value: Any, *, repo_root: Path | None = None) -> Any:
    if isinstance(value, str):
        cleaned = sanitize_hub_text(value, max_len=1024)
        if repo_root is not None:
            try:
                res_root = str(repo_root.resolve())
                if res_root and res_root != "/":
                    cleaned = cleaned.replace(res_root + "/", "").replace(res_root, "[REDACTED]")
            except OSError:
                pass
        return cleaned
    if isinstance(value, Mapping):
        return {str(k): _sanitize_recursive(v, repo_root=repo_root) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_recursive(item, repo_root=repo_root) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_recursive(item, repo_root=repo_root) for item in value]
    return value


def _check_text_payload_clean(payload: Any, *, repo_root: Path | None = None) -> tuple[bool, bool, bool]:
    """Return ``(no_priv06_leak, no_secret_leak, no_host_path_leak)`` for a JSON-serializable object."""
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    no_priv06 = len(_find_priv06_hits(serialized, repo_root=repo_root)) == 0
    no_secret = not cns_secret_patterns.has_raw_credential(serialized)
    no_host_path = not (
        cns_secret_patterns.LOCAL_HOME_PATH_PATTERN.search(serialized)
        or _WINDOWS_HOME_RE.search(serialized)
    )
    return (no_priv06, no_secret, no_host_path)


# ---------------------------------------------------------------------------
# Strict manifest parser & validator
# ---------------------------------------------------------------------------


def _reject_unknown_keys(
    mapping: Mapping[str, Any],
    allowed: frozenset[str],
    *,
    section: str,
    errors: list[str],
) -> None:
    for key in mapping:
        k_str = str(key)
        if k_str in HUB_FORBIDDEN_EXEC_KEYS:
            errors.append(f"Executable field {section}{k_str!r} is strictly forbidden in cns/hub.yaml")
        elif k_str not in allowed:
            errors.append(f"Unknown field {section}{k_str!r} is forbidden (additionalProperties: false)")


def _check_bool(mapping: Mapping[str, Any], key: str, section: str, errors: list[str]) -> bool | None:
    if key not in mapping:
        return None
    val = mapping[key]
    if not isinstance(val, bool):
        errors.append(f"{section}{key} must be a boolean")
        return None
    return val


def _check_int_range(
    mapping: Mapping[str, Any],
    key: str,
    section: str,
    *,
    minimum: int,
    maximum: int,
    errors: list[str],
) -> int | None:
    if key not in mapping:
        return None
    val = mapping[key]
    if isinstance(val, bool) or not isinstance(val, int):
        errors.append(f"{section}{key} must be an integer")
        return None
    if val < minimum or val > maximum:
        errors.append(f"{section}{key} must be in [{minimum}, {maximum}] (got {val})")
        return None
    return val


def _check_enum(
    mapping: Mapping[str, Any],
    key: str,
    allowed: tuple[str, ...],
    section: str,
    errors: list[str],
) -> str | None:
    if key not in mapping:
        return None
    val = mapping[key]
    if not isinstance(val, str) or val not in allowed:
        errors.append(f"{section}{key} must be one of {list(allowed)} (got {val!r})")
        return None
    return val


def parse_hub_manifest_text(text: str) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    """Parse raw ``cns/hub.yaml`` text enforcing byte/line caps and YAML safety.

    Returns ``(parsed_dict_or_none, schema_errors, bidi_errors)``.
    """
    schema_errors: list[str] = []
    bidi_errors: list[str] = []
    if not isinstance(text, str):
        return (None, ["Manifest content must be UTF-8 text"], bidi_errors)
    raw_bytes = text.encode("utf-8")
    if len(raw_bytes) > HUB_MANIFEST_MAX_BYTES:
        schema_errors.append(
            f"cns/hub.yaml exceeds {HUB_MANIFEST_MAX_BYTES} byte limit (got {len(raw_bytes)} bytes)"
        )
    line_count = len(text.splitlines())
    if line_count > HUB_MANIFEST_MAX_LINES:
        schema_errors.append(
            f"cns/hub.yaml exceeds {HUB_MANIFEST_MAX_LINES} line limit (got {line_count} lines)"
        )
    if has_bidi_or_control(text, allow_newlines=True):
        bidi_errors.append("cns/hub.yaml contains forbidden BiDi, invisible, or control characters")
    try:
        doc = yaml.safe_load(text)
    except Exception as exc:
        schema_errors.append(f"cns/hub.yaml YAML parse error: {exc}")
        return (None, schema_errors, bidi_errors)
    if not isinstance(doc, Mapping):
        schema_errors.append("cns/hub.yaml root must be a YAML mapping")
        return (None, schema_errors, bidi_errors)
    return (dict(doc), schema_errors, bidi_errors)


def _check_cns_dir_safety(repo_root: Path) -> tuple[bool, list[str]]:
    """Verify no symlinked ``cns/hub.yaml`` or executable code file exists in Thin-Repo ``cns/``."""
    errors: list[str] = []
    for pkg_name in ("cns", "eos"):
        pkg_dir = repo_root / pkg_name
        if pkg_dir.is_symlink():
            errors.append(f"{pkg_name}/ must not be a symlink")
            continue
        if not pkg_dir.is_dir():
            continue
        hub_path = pkg_dir / HUB_MANIFEST_FILENAME
        if hub_path.is_symlink():
            errors.append(f"{pkg_name}/{HUB_MANIFEST_FILENAME} must not be a symlink")
        if cns_trust._detect_repo_cli_runtime(repo_root, pkg_dir):  # noqa: SLF001
            for entry in sorted(pkg_dir.rglob("*")):
                if entry.is_symlink():
                    errors.append(f"Symlink forbidden inside Thin-Repo {entry.relative_to(repo_root).as_posix()}")
                elif entry.is_file() and entry.suffix.lower() in cns_trust.EXECUTABLE_CODE_SUFFIXES:
                    errors.append(f"Executable code file forbidden inside Thin-Repo {entry.relative_to(repo_root).as_posix()}")
    return (len(errors) == 0, sorted(set(errors)))


def validate_hub_manifest(
    manifest: Mapping[str, Any],
    *,
    repo_root: Path | str | None = None,
    raw_errors: Sequence[str] = (),
    raw_bidi_errors: Sequence[str] = (),
    cns_version: str | None = None,
) -> dict[str, Any]:
    """Strictly validate a parsed ``cns/hub.yaml`` mapping and evaluate gate #90."""
    schema_errors: list[str] = list(raw_errors)
    secret_errors: list[str] = []
    bidi_errors: list[str] = list(raw_bidi_errors)
    bounty_errors: list[str] = []
    posture_errors: list[str] = []
    exec_symlink_errors: list[str] = []
    warnings: list[str] = []
    verified_org_pending = False

    root_path: Path | None = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    posture: str | None = None
    posture_is_public = True

    if root_path is not None:
        try:
            posture_info = cns_privacy.resolve_repo_posture(root_path)
            posture = str(posture_info.get("posture") or "")
            if posture != "public":
                posture_is_public = False
                posture_errors.append(
                    f"Hub registration requires privacy.repo_posture: 'public' (got {posture!r})"
                )
        except Exception as exc:
            posture_is_public = False
            posture_errors.append(f"Failed to resolve privacy.repo_posture: {exc}")
        cns_ok, cns_errs = _check_cns_dir_safety(root_path)
        if not cns_ok:
            exec_symlink_errors.extend(cns_errs)

    if not isinstance(manifest, Mapping):
        normalized_rubric = None
        schema_errors.append("Manifest must be a mapping")
    else:
        _reject_unknown_keys(manifest, _ROOT_KEYS, section="", errors=schema_errors)

        # Required top-level fields
        for req_key in ("schema_version", "hub_opt_in", "title", "summary", "mode", "status"):
            if req_key not in manifest:
                schema_errors.append(f"Missing required field {req_key!r}")

        if "schema_version" in manifest:
            sv = manifest["schema_version"]
            if isinstance(sv, bool) or sv != HUB_MANIFEST_SCHEMA_VERSION:
                schema_errors.append(f"schema_version must be integer {HUB_MANIFEST_SCHEMA_VERSION} (got {sv!r})")

        _check_bool(manifest, "hub_opt_in", "", schema_errors)

        if "slug" in manifest:
            slug = manifest["slug"]
            if not isinstance(slug, str) or len(slug) > 128 or not _SLUG_RE.fullmatch(slug):
                schema_errors.append(f"slug must match 'owner/repo' (<=128 chars), got {slug!r}")

        if "title" in manifest:
            title = manifest["title"]
            if not isinstance(title, str) or not (1 <= len(title) <= 100):
                schema_errors.append("title must be a non-empty string <= 100 chars")
            elif _HTML_TAG_RE.search(title):
                schema_errors.append("title must be plain text without HTML tags")

        if "summary" in manifest:
            summary = manifest["summary"]
            if not isinstance(summary, str) or not (1 <= len(summary) <= 240):
                schema_errors.append("summary must be a non-empty string <= 240 chars")
            elif _HTML_TAG_RE.search(summary):
                schema_errors.append("summary must be plain text without HTML tags")

        _check_enum(manifest, "mode", HUB_MODES, "", schema_errors)
        _check_enum(manifest, "status", HUB_STATUSES, "", schema_errors)
        _check_enum(manifest, "editorial_lane", HUB_EDITORIAL_LANES, "", schema_errors)
        _check_bool(manifest, "continuous_frontier", "", schema_errors)

        if "min_cns_version" in manifest:
            mv = manifest["min_cns_version"]
            if not isinstance(mv, str) or not _SEMVER_RE.fullmatch(mv):
                schema_errors.append(f"min_cns_version must be a quoted semver string (got {mv!r})")
            elif cns_version is not None:
                try:
                    if cns_config.parse_semver_tuple(cns_version) < cns_config.parse_semver_tuple(mv):
                        warnings.append(
                            f"Running SwarmCNS {cns_version} is older than manifest min_cns_version {mv}"
                        )
                except ValueError:
                    schema_errors.append(f"Invalid min_cns_version {mv!r}")

        if "tags" in manifest:
            tags = manifest["tags"]
            if not isinstance(tags, list) or len(tags) > 8:
                schema_errors.append("tags must be a list of at most 8 lowercase slugs")
            else:
                seen_tags: set[str] = set()
                for t in tags:
                    if not isinstance(t, str) or not _TAG_RE.fullmatch(t):
                        schema_errors.append(f"Invalid tag {t!r}; expected lowercase slug (<=32 chars)")
                    elif t in seen_tags:
                        schema_errors.append(f"Duplicate tag {t!r}")
                    seen_tags.add(t)

        if "maintainers" in manifest:
            maint = manifest["maintainers"]
            if not isinstance(maint, list) or len(maint) > 16:
                schema_errors.append("maintainers must be a list of at most 16 GitHub handles")
            else:
                seen_m: set[str] = set()
                for h in maint:
                    if not isinstance(h, str) or not _HANDLE_RE.fullmatch(h):
                        schema_errors.append(f"Invalid maintainer handle {h!r}")
                    elif h.lower() in seen_m:
                        schema_errors.append(f"Duplicate maintainer handle {h!r}")
                    if isinstance(h, str):
                        seen_m.add(h.lower())

        # join_policy
        if "join_policy" in manifest:
            jp = manifest["join_policy"]
            if not isinstance(jp, Mapping):
                schema_errors.append("join_policy must be a mapping")
            else:
                _reject_unknown_keys(jp, _JOIN_POLICY_KEYS, section="join_policy.", errors=schema_errors)
                _check_enum(jp, "access", HUB_JOIN_ACCESS, "join_policy.", schema_errors)
                _check_bool(jp, "accepting_contributors", "join_policy.", schema_errors)
                _check_bool(jp, "auto_eval_fork_prs", "join_policy.", schema_errors)
                auto_merge_mode = _check_enum(jp, "auto_merge_mode", HUB_AUTO_MERGE_MODES, "join_policy.", schema_errors)
                if "author_slot_prefix" in jp:
                    pfx = jp["author_slot_prefix"]
                    if (
                        not isinstance(pfx, str)
                        or not (1 <= len(pfx) <= 64)
                        or ".." in pfx
                        or pfx.startswith("/")
                        or not _AUTHOR_SLOT_PREFIX_RE.fullmatch(pfx)
                    ):
                        schema_errors.append(f"Invalid join_policy.author_slot_prefix {pfx!r}")
                skeptic_src = jp.get("trusted_skeptic_source")
                if "trusted_skeptic_source" in jp and (not isinstance(skeptic_src, str) or len(skeptic_src) > 128):
                    schema_errors.append("join_policy.trusted_skeptic_source must be a string <= 128 chars")
                if auto_merge_mode == "skeptic_verified" and not (isinstance(skeptic_src, str) and skeptic_src.strip()):
                    schema_errors.append(
                        "join_policy.trusted_skeptic_source is required when auto_merge_mode == 'skeptic_verified'"
                    )
                _check_bool(jp, "require_cns_proof", "join_policy.", schema_errors)
                _check_bool(jp, "require_cross_model", "join_policy.", schema_errors)
                _check_bool(jp, "require_signed_commits", "join_policy.", schema_errors)
                _check_enum(jp, "min_cred_tier", HUB_MIN_CRED_TIERS, "join_policy.", schema_errors)
                _check_int_range(
                    jp, "max_active_claims_per_contributor", "join_policy.",
                    minimum=1, maximum=20, errors=schema_errors,
                )
                _check_int_range(jp, "max_diff_files", "join_policy.", minimum=1, maximum=500, errors=schema_errors)
                _check_int_range(jp, "max_diff_lines", "join_policy.", minimum=1, maximum=50000, errors=schema_errors)

        # evaluator
        if "evaluator" in manifest:
            ev = manifest["evaluator"]
            if not isinstance(ev, Mapping):
                schema_errors.append("evaluator must be a mapping")
            else:
                _reject_unknown_keys(ev, _EVALUATOR_KEYS, section="evaluator.", errors=schema_errors)
                _check_enum(ev, "kind", HUB_EVALUATOR_KINDS, "evaluator.", schema_errors)
                oracle = _check_enum(ev, "verification_oracle", HUB_VERIFICATION_ORACLES, "evaluator.", schema_errors)
                _check_int_range(
                    ev, "provisional_window_days", "evaluator.",
                    minimum=0, maximum=14, errors=schema_errors,
                )
                if "workflow" in ev:
                    wf = ev["workflow"]
                    if not isinstance(wf, str) or len(wf) > 200 or (wf != "" and (not _WORKFLOW_RE.fullmatch(wf) or ".." in wf)):
                        schema_errors.append(
                            f"evaluator.workflow must be repo-relative .github/workflows/*.yml|yaml (got {wf!r})"
                        )
                if "metric_name" in ev:
                    mn = ev["metric_name"]
                    if not isinstance(mn, str) or len(mn) > 64:
                        schema_errors.append("evaluator.metric_name must be a string <= 64 chars")
                _check_enum(ev, "metric_direction", HUB_METRIC_DIRECTIONS, "evaluator.", schema_errors)
                _check_bool(ev, "deterministic_seed", "evaluator.", schema_errors)
                _check_bool(ev, "holdout_protected", "evaluator.", schema_errors)
                _check_bool(ev, "replay_artifact", "evaluator.", schema_errors)
                _check_bool(ev, "runner_metered", "evaluator.", schema_errors)
                if "tie_breaker" in ev:
                    tb = ev["tie_breaker"]
                    if not isinstance(tb, list) or len(tb) > 6 or not all(isinstance(x, str) and 1 <= len(x) <= 64 for x in tb):
                        schema_errors.append("evaluator.tie_breaker must be a list of <= 6 non-empty strings")
                _check_enum(ev, "compute_profile", HUB_COMPUTE_PROFILES, "evaluator.", schema_errors)

                lean_audit = ev.get("lean_audit")
                if oracle == "lean4_kernel" and not isinstance(lean_audit, Mapping):
                    schema_errors.append("evaluator.lean_audit is required when verification_oracle == 'lean4_kernel'")
                if "lean_audit" in ev:
                    if not isinstance(lean_audit, Mapping):
                        schema_errors.append("evaluator.lean_audit must be a mapping")
                    else:
                        _reject_unknown_keys(lean_audit, _LEAN_AUDIT_KEYS, section="evaluator.lean_audit.", errors=schema_errors)
                        stmt_path = lean_audit.get("locked_statement_path")
                        stmt_sha = lean_audit.get("locked_statement_sha256")
                        wit_path = lean_audit.get("non_vacuity_witness_path")
                        if oracle == "lean4_kernel":
                            if not isinstance(stmt_path, str) or not stmt_path.strip() or ".." in stmt_path or stmt_path.startswith("/"):
                                schema_errors.append("evaluator.lean_audit.locked_statement_path must be a non-empty repo-relative path")
                            if not isinstance(stmt_sha, str) or not _SHA256_HEX_RE.fullmatch(stmt_sha):
                                schema_errors.append("evaluator.lean_audit.locked_statement_sha256 must be a 64-char lowercase hex digest")
                            if not isinstance(wit_path, str) or not wit_path.strip() or ".." in wit_path or wit_path.startswith("/"):
                                schema_errors.append("evaluator.lean_audit.non_vacuity_witness_path must be a non-empty repo-relative path")
                        else:
                            if stmt_path is not None and (not isinstance(stmt_path, str) or len(stmt_path) > 256 or ".." in stmt_path or stmt_path.startswith("/")):
                                schema_errors.append("Invalid evaluator.lean_audit.locked_statement_path")
                            if stmt_sha is not None and (not isinstance(stmt_sha, str) or (stmt_sha != "" and not _SHA256_HEX_RE.fullmatch(stmt_sha))):
                                schema_errors.append("Invalid evaluator.lean_audit.locked_statement_sha256")
                            if wit_path is not None and (not isinstance(wit_path, str) or len(wit_path) > 256 or ".." in wit_path or wit_path.startswith("/")):
                                schema_errors.append("Invalid evaluator.lean_audit.non_vacuity_witness_path")
                        _check_enum(lean_audit, "non_vacuity_mode", HUB_NON_VACUITY_MODES, "evaluator.lean_audit.", schema_errors)
                        if "allowed_axioms" in lean_audit:
                            ax = lean_audit["allowed_axioms"]
                            if not isinstance(ax, list) or len(ax) > 3 or not all(isinstance(a, str) and a in _STANDARD_LEAN_AXIOMS_SET for a in ax):
                                schema_errors.append(
                                    f"evaluator.lean_audit.allowed_axioms must be a subset of {list(HUB_STANDARD_LEAN_AXIOMS)}"
                                )
                        if "ban_native_decide" in lean_audit and lean_audit["ban_native_decide"] is not True:
                            schema_errors.append("evaluator.lean_audit.ban_native_decide must be true")

        # external_refs
        if "external_refs" in manifest:
            er = manifest["external_refs"]
            if not isinstance(er, Mapping):
                schema_errors.append("external_refs must be a mapping")
            else:
                _reject_unknown_keys(er, _EXTERNAL_REFS_KEYS, section="external_refs.", errors=schema_errors)
                for key, max_len in (("erdos_id", 64), ("arxiv_query", 200), ("formal_conjectures_id", 128), ("doi", 128)):
                    if key in er and (not isinstance(er[key], str) or len(er[key]) > max_len):
                        schema_errors.append(f"external_refs.{key} must be a string <= {max_len} chars")

        # weight_classes
        if "weight_classes" in manifest:
            wc = manifest["weight_classes"]
            if not isinstance(wc, list) or len(wc) > 4:
                schema_errors.append("weight_classes must be a list of at most 4 entries")
            else:
                seen_wc: set[str] = set()
                for item in wc:
                    if not isinstance(item, str) or item not in HUB_WEIGHT_CLASSES:
                        schema_errors.append(f"Invalid weight_class {item!r}; expected one of {list(HUB_WEIGHT_CLASSES)}")
                    elif item in seen_wc:
                        schema_errors.append(f"Duplicate weight_class {item!r}")
                    seen_wc.add(item)

        # cred_policy
        if "cred_policy" in manifest:
            cp = manifest["cred_policy"]
            if not isinstance(cp, Mapping):
                schema_errors.append("cred_policy must be a mapping")
            else:
                _reject_unknown_keys(cp, _CRED_POLICY_KEYS, section="cred_policy.", errors=schema_errors)
                if "award_on" in cp:
                    ao = cp["award_on"]
                    if not isinstance(ao, list) or len(ao) > 3 or not all(isinstance(x, str) and x in HUB_CRED_AWARD_ON for x in ao):
                        schema_errors.append(f"cred_policy.award_on must be a subset of {list(HUB_CRED_AWARD_ON)}")
                    elif len(set(ao)) != len(ao):
                        schema_errors.append("cred_policy.award_on must not contain duplicates")
                _check_bool(cp, "require_telemetry_disclosure", "cred_policy.", schema_errors)

        # bounty_meta
        if "bounty_meta" in manifest:
            bm = manifest["bounty_meta"]
            if not isinstance(bm, Mapping):
                schema_errors.append("bounty_meta must be a mapping")
            else:
                _reject_unknown_keys(bm, _BOUNTY_META_KEYS, section="bounty_meta.", errors=schema_errors)
                enabled = _check_bool(bm, "enabled", "bounty_meta.", schema_errors)
                if "sponsor_name" in bm and (not isinstance(bm["sponsor_name"], str) or len(bm["sponsor_name"]) > 100):
                    schema_errors.append("bounty_meta.sponsor_name must be a string <= 100 chars")
                elif isinstance(bm.get("sponsor_name"), str) and _HTML_TAG_RE.search(bm["sponsor_name"]):
                    schema_errors.append("bounty_meta.sponsor_name must be plain text without HTML tags")
                if "currency" in bm and (not isinstance(bm["currency"], str) or not _CURRENCY_RE.fullmatch(bm["currency"])):
                    schema_errors.append("bounty_meta.currency must be a 3-letter uppercase ISO code")
                if "amount_display" in bm and (not isinstance(bm["amount_display"], str) or len(bm["amount_display"]) > 32):
                    schema_errors.append("bounty_meta.amount_display must be a string <= 32 chars")
                rail = _check_enum(bm, "payout_rail", HUB_PAYOUT_RAILS, "bounty_meta.", schema_errors)
                payout_url = str(bm.get("payout_url") or "")
                terms_url = str(bm.get("terms_url") or "")
                if enabled is True or payout_url:
                    eff_rail = rail or ""
                    url_res = validate_bounty_url(
                        payout_url,
                        payout_rail=eff_rail,
                        field="bounty_meta.payout_url",
                        allow_empty=(enabled is not True),
                    )
                    bounty_errors.extend(url_res["errors"])
                    if url_res.get("verified_org_pending"):
                        verified_org_pending = True
                if terms_url:
                    terms_res = validate_bounty_url(
                        terms_url,
                        payout_rail="direct_verified_org",
                        field="bounty_meta.terms_url",
                        allow_empty=True,
                    )
                    bounty_errors.extend(terms_res["errors"])

        # lens (declarative Hub Mission Lens config)
        if "lens" in manifest:
            lens_cfg = manifest["lens"]
            if not isinstance(lens_cfg, Mapping):
                schema_errors.append("lens must be a mapping")
            else:
                _reject_unknown_keys(lens_cfg, _LENS_KEYS, section="lens.", errors=schema_errors)
                _check_enum(lens_cfg, "default", HUB_LENS_DEFAULTS, "lens.", schema_errors)
                _check_enum(lens_cfg, "headline_metric", HUB_LENS_HEADLINE_METRICS, "lens.", schema_errors)
                if "headline_label" in lens_cfg:
                    hl = lens_cfg["headline_label"]
                    if not isinstance(hl, str) or not (1 <= len(hl.strip()) <= HUB_LENS_HEADLINE_LABEL_MAX_CHARS):
                        schema_errors.append(
                            f"lens.headline_label must be a non-empty string <= {HUB_LENS_HEADLINE_LABEL_MAX_CHARS} chars"
                        )
                    elif _HTML_TAG_RE.search(hl):
                        schema_errors.append("lens.headline_label must be plain text without HTML tags")

        # topology_preset (optional declarative coordination topology preset)
        _check_enum(manifest, "topology_preset", HUB_TOPOLOGY_PRESETS, "", schema_errors)

        # micro_swarm_rubric (optional advisory-only rubric metadata; zero Cred effect)
        normalized_rubric: dict[str, Any] | None = None
        if "micro_swarm_rubric" in manifest:
            normalized_rubric, rubric_errs = validate_micro_swarm_rubric(manifest["micro_swarm_rubric"])
            schema_errors.extend(rubric_errs)

        # Deep scan of all string values & keys for secrets, PRIV-06, host paths, BiDi/control chars
        for field_name, s_val in _iter_strings(manifest):
            sec_e, bidi_e, _ = _scan_text_violations(s_val, field=field_name, repo_root=root_path)
            secret_errors.extend(sec_e)
            bidi_errors.extend(bidi_e)

    # Deduplicate while preserving order
    def _dedup(seq: list[str]) -> list[str]:
        return list(dict.fromkeys(seq))

    schema_errors = _dedup(schema_errors)
    secret_errors = _dedup(secret_errors)
    bidi_errors = _dedup(bidi_errors)
    bounty_errors = _dedup(bounty_errors)
    posture_errors = _dedup(posture_errors)
    exec_symlink_errors = _dedup(exec_symlink_errors)

    decision = evaluate_hub_manifest_policy_gate(
        posture_is_public=posture_is_public,
        no_exec_or_symlink_in_cns=(len(exec_symlink_errors) == 0),
        schema_valid=(len(schema_errors) == 0),
        no_secret_or_priv06_hit=(len(secret_errors) == 0),
        no_bidi_or_ctrl_chars=(len(bidi_errors) == 0),
        bounty_url_policy_ok=(len(bounty_errors) == 0),
    )
    all_errors = _dedup(
        posture_errors + exec_symlink_errors + schema_errors + secret_errors + bidi_errors + bounty_errors
    )
    return {
        "ok": decision == "allow_manifest",
        "decision": decision,
        "posture": posture,
        "verified_org_pending": verified_org_pending,
        "errors": all_errors,
        "warnings": warnings,
        "gate": {
            "posture_is_public": posture_is_public,
            "no_exec_or_symlink_in_cns": len(exec_symlink_errors) == 0,
            "schema_valid": len(schema_errors) == 0,
            "no_secret_or_priv06_hit": len(secret_errors) == 0,
            "no_bidi_or_ctrl_chars": len(bidi_errors) == 0,
            "bounty_url_policy_ok": len(bounty_errors) == 0,
        },
        "manifest": dict(manifest) if isinstance(manifest, Mapping) else None,
        "resolved_lens": resolve_default_hub_lens(manifest) if isinstance(manifest, Mapping) else None,
        "topology_preset": normalize_hub_topology_preset(manifest) if isinstance(manifest, Mapping) else None,
        "micro_swarm_rubric": normalized_rubric if (len(secret_errors) == 0 and len(bidi_errors) == 0) else None,
    }


def load_and_validate_hub_manifest(
    repo_root: Path | str,
    *,
    path: Path | str | None = None,
    cns_version: str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Load ``cns/hub.yaml`` from ``repo_root`` (fail-closed on symlink/oversize/non-public scope) and validate it."""
    root = Path(repo_root).expanduser().resolve()
    target = Path(path) if path is not None else (root / HUB_MANIFEST_REL_PATH)
    if target.is_symlink():
        cns_ok, cns_errs = _check_cns_dir_safety(root)
        decision = evaluate_hub_manifest_policy_gate(
            posture_is_public=True,
            no_exec_or_symlink_in_cns=False,
            schema_valid=True,
            no_secret_or_priv06_hit=True,
            no_bidi_or_ctrl_chars=True,
            bounty_url_policy_ok=True,
        )
        return {
            "ok": False,
            "decision": decision,
            "posture": None,
            "verified_org_pending": False,
            "errors": [f"{target.name} must not be a symlink"] + ([e for e in cns_errs] if not cns_ok else []),
            "warnings": [],
            "gate": {
                "posture_is_public": True,
                "no_exec_or_symlink_in_cns": False,
                "schema_valid": True,
                "no_secret_or_priv06_hit": True,
                "no_bidi_or_ctrl_chars": True,
                "bounty_url_policy_ok": True,
            },
            "manifest": None,
            "topology_preset": None,
            "micro_swarm_rubric": None,
        }
    if not target.is_file():
        return validate_hub_manifest({}, repo_root=root, raw_errors=[f"Missing manifest file: {target.name}"], cns_version=cns_version)
    st = target.stat()
    if st.st_size > HUB_MANIFEST_MAX_BYTES:
        return validate_hub_manifest(
            {},
            repo_root=root,
            raw_errors=[f"cns/hub.yaml exceeds {HUB_MANIFEST_MAX_BYTES} byte limit (got {st.st_size} bytes)"],
            cns_version=cns_version,
        )
    resolved_target = target.resolve()
    if not resolved_target.is_relative_to(root):
        return validate_hub_manifest(
            {},
            repo_root=root,
            raw_errors=[f"Manifest path escapes repository root: {target.name}"],
            cns_version=cns_version,
        )
    reg = cns_storage.StoreRegistry.for_repo(root)
    ref = reg.to_ref(resolved_target, repo_root=root, for_write=False)
    provider = reg.get_provider(ref.mount)
    # Unconditionally clamp Hub manifest reads to static-export public scope so
    # non-public or custom mount:/tenant:/stream: scopes never leak regardless of caller viewer.
    eff_viewer = (
        viewer.restrict(frozenset({cns_storage.SCOPE_PUBLIC}), is_static_export=True)
        if viewer is not None
        else cns_storage.ViewerContext.for_static_export()
    )
    readable = cns_storage.unwrap_readable(
        provider.read(ref, viewer=eff_viewer)
    )
    text = (
        readable.content.decode("utf-8", errors="replace")
        if isinstance(readable.content, bytes)
        else str(readable.content)
    )
    parsed, parse_errs, bidi_errs = parse_hub_manifest_text(text)
    if parsed is None:
        return validate_hub_manifest(
            {},
            repo_root=root,
            raw_errors=parse_errs,
            raw_bidi_errors=bidi_errs,
            cns_version=cns_version,
        )
    return validate_hub_manifest(
        parsed,
        repo_root=root,
        raw_errors=parse_errs,
        raw_bidi_errors=bidi_errs,
        cns_version=cns_version,
    )


# ---------------------------------------------------------------------------
# Public-safe submission bundle builder (allowlist projections)
# ---------------------------------------------------------------------------


def _project_proof_summary(proof_result: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(proof_result, Mapping):
        return None
    br = proof_result.get("blast_radius") if isinstance(proof_result.get("blast_radius"), Mapping) else {}
    signed = proof_result.get("signed_commits") if isinstance(proof_result.get("signed_commits"), Mapping) else {}
    mc = proof_result.get("merge_confidence") if isinstance(proof_result.get("merge_confidence"), Mapping) else {}
    cm = proof_result.get("cross_model") if isinstance(proof_result.get("cross_model"), Mapping) else {}

    cards = proof_result.get("cards") if isinstance(proof_result.get("cards"), list) else []
    done_count = sum(1 for c in cards if isinstance(c, Mapping) and str(c.get("status") or "") == "done")

    receipts_summary: list[dict[str, Any]] = []
    for c in cards[:32]:
        if not isinstance(c, Mapping):
            continue
        r = c.get("receipt") if isinstance(c.get("receipt"), Mapping) else None
        if r is None:
            continue
        raw_sha = str(r.get("receipt_sha256") or "")
        raw_head = str(r.get("git_head") or "")
        receipts_summary.append(
            {
                "card_id": sanitize_hub_text(str(c.get("id") or c.get("card_id") or ""), max_len=64),
                "status": str(r.get("status") or "").upper()[:16],
                "exit_code": int(r["exit_code"]) if isinstance(r.get("exit_code"), int) and not isinstance(r.get("exit_code"), bool) else None,
                "receipt_sha256": raw_sha if _SHA256_OPT_PREFIX_RE.fullmatch(raw_sha) else "",
                "git_head": raw_head if _HEX_OID_RE.fullmatch(raw_head) else "",
            }
        )

    head_sha = str(proof_result.get("head_sha") or "")
    base_sha = str(proof_result.get("base_sha") or "")
    pr_num = proof_result.get("pr_number")
    return {
        "verdict": str(proof_result.get("verdict") or "unknown")[:64],
        "passed": bool(proof_result.get("passed", False)),
        "source_id": sanitize_hub_text(str(proof_result.get("source_id") or ""), max_len=128),
        "head_sha": head_sha if _HEX_OID_RE.fullmatch(head_sha) else "",
        "base_sha": base_sha if _HEX_OID_RE.fullmatch(base_sha) else "",
        "pr_number": int(pr_num) if isinstance(pr_num, int) and not isinstance(pr_num, bool) and pr_num > 0 else None,
        "cards_done": done_count,
        "cards_total": len(cards),
        "blast_radius": {
            "in_scope_files": len(br.get("in_scope") or []) if isinstance(br.get("in_scope"), list) else int(br.get("in_scope_files") or 0),
            "total_files": int(br.get("total_files") or 0),
            "protected_escapes_count": len(br.get("protected_escapes") or []) if isinstance(br.get("protected_escapes"), list) else int(br.get("protected_escapes_count") or 0),
            "unowned_files_count": len(br.get("unowned_non_protected") or []) if isinstance(br.get("unowned_non_protected"), list) else int(br.get("unowned_files_count") or 0),
        },
        "cross_model_ok": bool(cm.get("ok", proof_result.get("cross_model_distinct", False))),
        "signed_commits_ok": bool(signed.get("ok", False)) if signed.get("enabled") else None,
        "merge_confidence_level": str(mc.get("level") or "")[:16],
        "receipts_summary": receipts_summary,
    }


def _project_race_summary(
    race_result: Mapping[str, Any] | None,
    *,
    winner_slot: int | str | None = None,
) -> dict[str, Any] | None:
    if not isinstance(race_result, Mapping):
        return None
    slots = race_result.get("slots") if isinstance(race_result.get("slots"), list) else []
    winner: Mapping[str, Any] | None = None
    if winner_slot is not None:
        sel = str(winner_slot).strip().lower()
        for s in slots:
            if not isinstance(s, Mapping):
                continue
            if sel.isdigit() and int(s.get("slot") or 0) == int(sel):
                winner = s
                break
            if str(s.get("label") or "").strip().lower() == sel:
                winner = s
                break
    if winner is None and slots:
        ranked = [s for s in slots if isinstance(s, Mapping)]
        if ranked:
            winner = ranked[0]

    fork_sha = str(race_result.get("fork_sha") or "")
    winner_head = str((winner or {}).get("head_sha") or "")
    vr = (winner or {}).get("verify_receipt") if isinstance((winner or {}).get("verify_receipt"), Mapping) else {}
    winner_rsha = str(vr.get("receipt_sha256") or "")
    return {
        "fork_sha": fork_sha if _HEX_OID_RE.fullmatch(fork_sha) else "",
        "winner_head_sha": winner_head if _HEX_OID_RE.fullmatch(winner_head) else "",
        "slot_count": len(slots),
        "winner_verify_state": str((winner or {}).get("verify_state") or "not_run")[:32],
        "winner_receipt_sha256": winner_rsha if _SHA256_OPT_PREFIX_RE.fullmatch(winner_rsha) else "",
    }


def _project_finops_telemetry(
    finops_leaderboard: Mapping[str, Any] | None,
    *,
    repo_root: Path | None = None,
) -> dict[str, Any] | None:
    lb: Mapping[str, Any] | None = finops_leaderboard
    if lb is None and repo_root is not None:
        lb = cns_finops.compute_finops_leaderboard(repo_root, include_private=False)
    if not isinstance(lb, Mapping):
        return None
    filters = lb.get("filters") if isinstance(lb.get("filters"), Mapping) else {}
    if filters.get("include_private", True) is not False:
        raise ValueError(
            "Refusing to export finops telemetry built with include_private != False; "
            "recompute with compute_finops_leaderboard(repo_root, include_private=False)"
        )
    summary = lb.get("summary") if isinstance(lb.get("summary"), Mapping) else {}
    raw_cost = summary.get("total_cost_usd", summary.get("cost_usd", 0.0))
    raw_tokens = summary.get("total_tokens", summary.get("tokens", 0))
    return {
        "telemetry_trust": "self_reported_local",
        "include_private": False,
        "is_public_share": True,
        "billing_mode": sanitize_hub_text(str(summary.get("billing_mode") or lb.get("billing_mode") or ""), max_len=32),
        "cost_basis": sanitize_hub_text(str(summary.get("cost_basis") or ""), max_len=64),
        "total_tokens": int(raw_tokens) if isinstance(raw_tokens, (int, float)) and not isinstance(raw_tokens, bool) else 0,
        "total_cost_usd": round(float(raw_cost), 6) if isinstance(raw_cost, (int, float)) and not isinstance(raw_cost, bool) else 0.0,
    }


def build_hub_submission_bundle(
    *,
    slug: str = "",
    weight_class: str = "open",
    proof_result: Mapping[str, Any] | None = None,
    race_result: Mapping[str, Any] | None = None,
    winner_slot: int | str | None = None,
    include_telemetry: bool = False,
    finops_leaderboard: Mapping[str, Any] | None = None,
    repo_root: Path | str | None = None,
    oidc_verified: bool = False,
    head_sha_bound: bool = False,
    pr_proof_passed: bool = False,
    raw_extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a strict allowlist, PRIV-06-scrubbed public submission bundle & run gate #91.

    Notes:
      - ``eval_trust`` is ``"ci_oidc_verified"`` ONLY when ``oidc_verified && head_sha_bound && pr_proof_passed``.
      - FinOps telemetry is NEVER emitted unless ``include_telemetry=True`` (opt-in,
        ``include_private=False``, ``is_public_share=True``, ``telemetry_trust="self_reported_local"``).
      - ``raw_extra`` is scanned (never blindly copied into the bundle) so tests/callers
        can verify leak rejection by gate #91.
    """
    root_path = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    wc = weight_class if weight_class in HUB_WEIGHT_CLASSES else "open"

    bundle: dict[str, Any] = {
        "schema_version": HUB_MANIFEST_SCHEMA_VERSION,
        "slug": sanitize_hub_text(slug, max_len=128),
        "weight_class": wc,
        "proof": _project_proof_summary(proof_result),
        "race": _project_race_summary(race_result, winner_slot=winner_slot),
    }
    if include_telemetry:
        bundle["telemetry"] = _project_finops_telemetry(finops_leaderboard, repo_root=root_path)

    # Strict recursive sanitization across allowlisted fields.
    bundle = _sanitize_recursive(bundle, repo_root=root_path)

    # Check both sanitized bundle and optional raw_extra for gate #91 evaluation.
    scan_target: dict[str, Any] = {"bundle": bundle}
    if raw_extra is not None:
        scan_target["raw_extra"] = dict(raw_extra)
    no_priv06, no_secret, no_host_path = _check_text_payload_clean(scan_target, repo_root=root_path)

    decision = evaluate_hub_submission_export_gate(
        no_priv06_leak=no_priv06,
        no_secret_leak=no_secret,
        no_host_path_leak=no_host_path,
        telemetry_opt_in=bool(include_telemetry),
        oidc_verified=bool(oidc_verified),
        head_sha_bound=bool(head_sha_bound),
        pr_proof_passed=bool(pr_proof_passed),
    )
    allowed = decision.startswith("allow_")
    eval_trust = "ci_oidc_verified" if decision.startswith("allow_ci_oidc_") else "unranked_local"
    if not allowed:
        return {
            "ok": False,
            "decision": decision,
            "eval_trust": "denied",
            "bundle": None,
            "gate": {
                "no_priv06_leak": no_priv06,
                "no_secret_leak": no_secret,
                "no_host_path_leak": no_host_path,
                "telemetry_opt_in": bool(include_telemetry),
                "oidc_verified": bool(oidc_verified),
                "head_sha_bound": bool(head_sha_bound),
                "pr_proof_passed": bool(pr_proof_passed),
            },
        }
    bundle["eval_trust"] = eval_trust
    return {
        "ok": True,
        "decision": decision,
        "eval_trust": eval_trust,
        "bundle": bundle,
        "gate": {
            "no_priv06_leak": no_priv06,
            "no_secret_leak": no_secret,
            "no_host_path_leak": no_host_path,
            "telemetry_opt_in": bool(include_telemetry),
            "oidc_verified": bool(oidc_verified),
            "head_sha_bound": bool(head_sha_bound),
            "pr_proof_passed": bool(pr_proof_passed),
        },
    }


def format_submission_comment_marker(bundle: Mapping[str, Any]) -> str:
    """Render a compact PR-body HTML comment marker for Stage 2 ``report.py`` ingestion."""
    compact = json.dumps(dict(bundle), separators=(",", ":"), sort_keys=True, ensure_ascii=True)
    return f"{HUB_SUBMISSION_MARKER_PREFIX}{compact}{HUB_SUBMISSION_MARKER_SUFFIX}"


__all__ = [
    "HUB_AUTO_MERGE_DECISIONS",
    "HUB_AUTO_MERGE_MODES",
    "HUB_COMPUTE_PROFILES",
    "HUB_CRED_AWARD_ON",
    "HUB_DUEL_ELIGIBILITY_DECISIONS",
    "HUB_EDITORIAL_LANES",
    "HUB_EVALUATOR_KINDS",
    "HUB_FORBIDDEN_EXEC_KEYS",
    "HUB_JOIN_ACCESS",
    "HUB_JOIN_SANDBOX_DECISIONS",
    "HUB_LENS_DEFAULTS",
    "HUB_LENS_HEADLINE_LABEL_MAX_CHARS",
    "HUB_LENS_HEADLINE_METRICS",
    "HUB_MANIFEST_FILENAME",
    "HUB_MANIFEST_MAX_BYTES",
    "HUB_MANIFEST_MAX_LINES",
    "HUB_MANIFEST_POLICY_DECISIONS",
    "HUB_MANIFEST_REL_PATH",
    "HUB_MANIFEST_SCHEMA_VERSION",
    "HUB_METRIC_DIRECTIONS",
    "HUB_MICRO_SWARM_RUBRIC_CRITERION_MAX_CHARS",
    "HUB_MICRO_SWARM_RUBRIC_DEFAULT_MAX_USD",
    "HUB_MICRO_SWARM_RUBRIC_DEFAULT_PRIMITIVE",
    "HUB_MICRO_SWARM_RUBRIC_MAX_CRITERIA",
    "HUB_MICRO_SWARM_RUBRIC_MAX_USD",
    "HUB_MICRO_SWARM_RUBRIC_MIN_USD",
    "HUB_MICRO_SWARM_RUBRIC_PRIMITIVES",
    "HUB_MIN_CRED_TIERS",
    "HUB_MODES",
    "HUB_NAMED_RAIL_HOSTS",
    "HUB_NON_VACUITY_MODES",
    "HUB_ORACLE_CREDIBILITY_DECISIONS",
    "HUB_PAYOUT_RAILS",
    "HUB_STANDARD_LEAN_AXIOMS",
    "HUB_STATUSES",
    "HUB_SUBMISSION_EXPORT_DECISIONS",
    "HUB_SUBMISSION_MARKER_PREFIX",
    "HUB_SUBMISSION_MARKER_SUFFIX",
    "HUB_TOPOLOGY_PRESETS",
    "HUB_URL_SHORTENER_HOSTS",
    "HUB_VERIFICATION_ORACLES",
    "HUB_WEIGHT_CLASSES",
    "build_hub_submission_bundle",
    "evaluate_hub_auto_merge_gate",
    "evaluate_hub_auto_merge_gate_detailed",
    "evaluate_hub_duel_eligibility_gate",
    "evaluate_hub_join_sandbox_gate",
    "evaluate_hub_manifest_policy_gate",
    "evaluate_hub_oracle_credibility_gate",
    "evaluate_hub_submission_export_gate",
    "format_submission_comment_marker",
    "has_bidi_or_control",
    "load_and_validate_hub_manifest",
    "normalize_hub_topology_preset",
    "normalize_micro_swarm_rubric",
    "parse_hub_manifest_text",
    "resolve_default_hub_lens",
    "sanitize_hub_text",
    "summarize_hub_manifest",
    "validate_bounty_url",
    "validate_hub_manifest",
    "validate_micro_swarm_rubric",
]
