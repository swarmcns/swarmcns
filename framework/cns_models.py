"""Within-Task Step-Class Multi-Lab Model Composition Engine for SwarmCNS.

Pure Python 3.10+ standard library + sibling SwarmCNS modules (``cns_config``,
``cns_llm_router``, ``cns_storage``, ``cns_storage_git``). Zero direct raw file
I/O: all repository config reads and writes route through
``cns_storage_git.GitPlainStore`` with compare-and-swap (CAS) safety.

Guarantees:
- Canonical 4-step composition profiles in ``cns_repo_config.yaml`` under
  ``models.composition``: ``triage_and_format``, ``plan_and_architect``,
  ``implement``, and ``blind_verify``.
- Mechanical cross-lab independence: ``lab(blind_verify) != lab(implement)``.
  Fails closed when either lab resolves to ``"unknown"`` (e.g. dynamic meta-routers
  such as ``openrouter/auto``) or when an explicit ``lab`` override contradicts
  the derived lab for ``model``/``provider``.
- Monotonic Multi-Scope Egress Enforcement BEFORE cross-lab selection:
  resolves the strictest egress policy across explicit arguments,
  ``models.composition.default_egress``, ``models.composition.scope_egress``,
  ``models.scope_egress``, ``privacy.egress_policy``, and matching
  ``storage.mounts.<id>.egress_policy`` entries (``standard < zdr_only < local_only``).
  - ``local_only`` permits strictly local/self-hosted models and fails closed if
    no compliant cross-lab local verifier exists (never leaks to an external cloud lab).
  - ``zdr_only`` permits only zero-data-retention compliant (or local) models and
    fails closed if any step is non-ZDR compliant.
- Idempotent starter presets: ``balanced_multi_lab``, ``budget_guarded``,
  ``high_assurance_cross_lab``.
"""

from __future__ import annotations

import copy
from pathlib import Path
import re
from typing import Any, Mapping, Sequence
import urllib.parse

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]

try:
    import cns_llm_router
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_llm_router  # type: ignore[no-redef]

try:
    import cns_storage
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage  # type: ignore[no-redef]

try:
    import cns_storage_git
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage_git  # type: ignore[no-redef]


STEP_CLASSES: tuple[str, ...] = (
    "triage_and_format",
    "plan_and_architect",
    "implement",
    "blind_verify",
)

VALID_EGRESS_POLICIES: tuple[str, ...] = (
    "standard",
    "zdr_only",
    "local_only",
)

EGRESS_POLICY_RANK: dict[str, int] = {
    policy: idx for idx, policy in enumerate(VALID_EGRESS_POLICIES)
}

LOCAL_PROVIDERS: frozenset[str] = frozenset({
    "local",
    "ollama",
    "lmstudio",
    "vllm",
    "sglang",
    "llamacpp",
})

LOOPBACK_HOSTS: frozenset[str] = frozenset({
    "127.0.0.1",
    "localhost",
    "::1",
})

_OPEN_WEIGHTS_LAB_TOKENS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("deepseek",), "deepseek"),
    (("qwen",), "qwen"),
    (("llama",), "meta"),
    (("mistral", "codestral", "devstral", "pixtral", "mixtral"), "mistral"),
    (("phi",), "microsoft"),
    (("gemma",), "google"),
    (("command", "cohere"), "cohere"),
)

_FAMILY_TO_LAB: dict[str, str] = {
    "google_gemini": "google",
    "anthropic_claude": "anthropic",
    "openai": "openai",
    "xai_grok": "xai",
    "deepseek": "deepseek",
    "alibaba_qwen": "qwen",
    "meta_llama": "meta",
    "mistral": "mistral",
    "microsoft_phi": "microsoft",
    "cohere": "cohere",
}

_CANONICAL_LAB_ALIASES: dict[str, str] = {
    "google": "google",
    "gemini": "google",
    "google_gemini": "google",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "anthropic_claude": "anthropic",
    "openai": "openai",
    "codex": "openai",
    "xai": "xai",
    "x-ai": "xai",
    "grok": "xai",
    "xai_grok": "xai",
    "deepseek": "deepseek",
    "qwen": "qwen",
    "meta": "meta",
    "llama": "meta",
    "mistral": "mistral",
    "microsoft": "microsoft",
    "cohere": "cohere",
    "local_builtin": "local_builtin",
}

_CONFIG_CANDIDATE_KEYS: tuple[str, ...] = (
    "cns/cns_repo_config.yaml",
    "framework/cns_repo_config.yaml",
    "cns_repo_config.yaml",
)

COMPOSITION_PRESETS: dict[str, dict[str, Any]] = {
    "balanced_multi_lab": {
        "description": (
            "Fast low-cost triage, Claude implementation, and cross-lab Gemini blind verification."
        ),
        "baseline_model": "claude-sonnet-4-6",
        "steps": {
            "triage_and_format": {
                "provider": "gemini",
                "model": "gemini-2.5-flash",
                "tier": "low",
            },
            "plan_and_architect": {
                "provider": "anthropic",
                "model": "claude-sonnet-4-6",
                "tier": "standard",
            },
            "implement": {
                "provider": "anthropic",
                "model": "claude-sonnet-4-6",
                "tier": "standard",
            },
            "blind_verify": {
                "provider": "gemini",
                "model": "gemini-2.5-pro",
                "tier": "frontier",
            },
        },
    },
    "budget_guarded": {
        "description": (
            "Cost-optimized multi-lab composition pairing GPT-5-mini implementation with Gemini Flash blind verification."
        ),
        "baseline_model": "claude-sonnet-4-6",
        "steps": {
            "triage_and_format": {
                "provider": "gemini",
                "model": "gemini-2.5-flash",
                "tier": "low",
            },
            "plan_and_architect": {
                "provider": "openai",
                "model": "gpt-5-mini",
                "tier": "low",
            },
            "implement": {
                "provider": "openai",
                "model": "gpt-5-mini",
                "tier": "low",
            },
            "blind_verify": {
                "provider": "gemini",
                "model": "gemini-2.5-flash",
                "tier": "low",
            },
        },
    },
    "high_assurance_cross_lab": {
        "description": (
            "Frontier reasoning across distinct labs: Opus planning, Sonnet implementation, and OpenAI GPT-5.4 blind verification."
        ),
        "baseline_model": "claude-opus-4-6",
        "steps": {
            "triage_and_format": {
                "provider": "gemini",
                "model": "gemini-2.5-flash",
                "tier": "low",
            },
            "plan_and_architect": {
                "provider": "anthropic",
                "model": "claude-opus-4-6",
                "tier": "frontier",
            },
            "implement": {
                "provider": "anthropic",
                "model": "claude-sonnet-4-6",
                "tier": "standard",
            },
            "blind_verify": {
                "provider": "openai",
                "model": "gpt-5.4",
                "tier": "frontier",
            },
        },
    },
}

_PRESERVED_COMPOSITION_KEYS: tuple[str, ...] = (
    "default_egress",
    "scope_egress",
    "egress_overrides",
)


class ModelCompositionError(ValueError):
    """Raised when a model composition profile violates cross-lab, schema, or egress rules."""

    def __init__(self, message: str, *, code: str = "invalid_composition") -> None:
        super().__init__(message)
        self.code = code


def _normalize_egress_policy(raw: Any, *, source: str = "egress_policy") -> str:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return "standard"
    if not isinstance(raw, str):
        raise ModelCompositionError(
            f"Invalid {source}: expected string ({', '.join(VALID_EGRESS_POLICIES)}), got {type(raw).__name__}",
            code="invalid_egress_policy",
        )
    clean = raw.strip().lower()
    if clean not in EGRESS_POLICY_RANK:
        raise ModelCompositionError(
            f"Unknown {source} {raw!r}; expected one of {', '.join(VALID_EGRESS_POLICIES)}",
            code="invalid_egress_policy",
        )
    return clean


def _stricter_egress(first: str, second: str) -> str:
    return first if EGRESS_POLICY_RANK[first] >= EGRESS_POLICY_RANK[second] else second


def _is_loopback_base_url(base_url: Any) -> bool:
    clean = str(base_url or "").strip()
    if not clean:
        return False
    try:
        host = (urllib.parse.urlsplit(clean).hostname or "").strip().lower().rstrip(".")
    except ValueError:
        return False
    return host in LOOPBACK_HOSTS


def _normalize_lab_alias(raw: Any) -> str:
    clean = str(raw or "").strip().lower()
    if not clean:
        return ""
    return _CANONICAL_LAB_ALIASES.get(clean, clean)


def _extract_open_weights_lab(raw_model: str) -> str:
    work = str(raw_model or "").strip().lower()
    if not work:
        return "unknown"
    if work.startswith("openrouter:"):
        work = work[len("openrouter:") :].strip()
    elif work.startswith("openrouter/"):
        work = work[len("openrouter/") :].strip()
    tokens = [tok for tok in re.split(r"[/:\s._-]+", work) if tok]
    for prefixes, lab in _OPEN_WEIGHTS_LAB_TOKENS:
        for tok in tokens:
            if any(tok.startswith(pfx) for pfx in prefixes):
                return lab
    return "unknown"


def resolve_model_lab(raw_model_or_spec: Any, *, provider: str = "") -> str:
    """Resolve a model slug, provider, or step spec dict to a canonical vendor lab.

    Returns ``"unknown"`` for dynamic meta-routers (e.g. ``openrouter/auto``) or
    unrecognized identifiers so cross-lab verification fails closed.
    """
    raw_model = ""
    raw_provider = str(provider or "").strip().lower()
    if isinstance(raw_model_or_spec, Mapping):
        raw_model = str(raw_model_or_spec.get("model") or "").strip()
        if not raw_provider:
            raw_provider = str(raw_model_or_spec.get("provider") or "").strip().lower()
    else:
        raw_model = str(raw_model_or_spec or "").strip()

    if raw_provider == "local" and raw_model.lower() in ("", "local", "cns-local", "eos-local", "builtin"):
        return "local_builtin"

    fam = cns_llm_router.resolve_model_family(raw_model, provider=raw_provider)
    if fam in _FAMILY_TO_LAB:
        return _FAMILY_TO_LAB[fam]
    if fam == "open_weights":
        ow_lab = _extract_open_weights_lab(raw_model)
        if ow_lab != "unknown":
            return ow_lab
        if raw_provider in ("deepseek", "mistral"):
            return raw_provider
        return "unknown"
    return _extract_open_weights_lab(raw_model)


def is_local_model_spec(spec: Mapping[str, Any]) -> bool:
    """Return True strictly when a step spec targets a local/self-hosted model."""
    provider = str(spec.get("provider") or "").strip().lower()
    if spec.get("local") is False:
        return False
    if provider in LOCAL_PROVIDERS:
        base_url = str(spec.get("base_url") or "").strip()
        if base_url and not _is_loopback_base_url(base_url):
            return False
        return True
    if spec.get("local") is True:
        base_url = str(spec.get("base_url") or "").strip()
        return _is_loopback_base_url(base_url) if base_url else True
    if provider == "openai_compat" and _is_loopback_base_url(spec.get("base_url")):
        return True
    return False


def is_zdr_compliant_spec(
    spec: Mapping[str, Any],
    *,
    zdr_providers: Sequence[str] | frozenset[str] = (),
) -> bool:
    """Return True only when a step spec is local or explicitly ZDR-compliant."""
    if is_local_model_spec(spec):
        return True
    if spec.get("zdr_compliant") is False or spec.get("zdr") is False:
        return False
    if spec.get("zdr_compliant") is True or spec.get("zdr") is True:
        return True
    provider = str(spec.get("provider") or "").strip().lower()
    allowed = {str(p or "").strip().lower() for p in zdr_providers if str(p or "").strip()}
    return bool(provider and provider in allowed)


def _extract_zdr_providers(repo_config: Mapping[str, Any] | None) -> frozenset[str]:
    if not isinstance(repo_config, Mapping):
        return frozenset()
    models_cfg = repo_config.get("models")
    if not isinstance(models_cfg, Mapping):
        return frozenset()
    found: set[str] = set()
    for src in (models_cfg.get("zdr_providers"), (models_cfg.get("composition") or {}).get("zdr_providers") if isinstance(models_cfg.get("composition"), Mapping) else None):
        if isinstance(src, (list, tuple, set, frozenset)):
            for item in src:
                clean = str(item or "").strip().lower()
                if clean:
                    found.add(clean)
    return frozenset(found)


def resolve_scope_egress_policy(
    repo_config: Mapping[str, Any] | None,
    scope_id: str | None = None,
    *,
    explicit_egress: str | None = None,
) -> str:
    """Compute the strictest effective egress policy for ``scope_id``.

    Monotonically takes the maximum strictness across:
    ``explicit_egress``, ``models.composition.default_egress``,
    ``models.composition.scope_egress[scope_id]``, ``models.scope_egress[scope_id]``,
    ``privacy.egress_policy``, and any matching ``storage.mounts`` entry.
    """
    effective = "standard"
    if explicit_egress is not None:
        effective = _stricter_egress(
            effective,
            _normalize_egress_policy(explicit_egress, source="explicit egress_policy"),
        )
    if not isinstance(repo_config, Mapping):
        return effective

    clean_scope = str(scope_id or "").strip()

    privacy_cfg = repo_config.get("privacy")
    if isinstance(privacy_cfg, Mapping) and privacy_cfg.get("egress_policy") is not None:
        effective = _stricter_egress(
            effective,
            _normalize_egress_policy(privacy_cfg.get("egress_policy"), source="privacy.egress_policy"),
        )

    models_cfg = repo_config.get("models")
    if isinstance(models_cfg, Mapping):
        comp_cfg = models_cfg.get("composition")
        if isinstance(comp_cfg, Mapping) and comp_cfg.get("default_egress") is not None:
            effective = _stricter_egress(
                effective,
                _normalize_egress_policy(comp_cfg.get("default_egress"), source="models.composition.default_egress"),
            )
        if clean_scope:
            for src_label, scope_map in (
                ("models.scope_egress", models_cfg.get("scope_egress")),
                (
                    "models.composition.scope_egress",
                    comp_cfg.get("scope_egress") if isinstance(comp_cfg, Mapping) else None,
                ),
            ):
                if isinstance(scope_map, Mapping) and clean_scope in scope_map:
                    effective = _stricter_egress(
                        effective,
                        _normalize_egress_policy(scope_map[clean_scope], source=f"{src_label}.{clean_scope}"),
                    )

    if clean_scope:
        storage_cfg = repo_config.get("storage")
        raw_mounts = storage_cfg.get("mounts") if isinstance(storage_cfg, Mapping) else None
        mount_entries: list[tuple[str, Mapping[str, Any]]] = []
        if isinstance(raw_mounts, Mapping):
            for mid, spec in raw_mounts.items():
                if isinstance(spec, Mapping):
                    mount_entries.append((str(mid).strip(), spec))
        elif isinstance(raw_mounts, list):
            for spec in raw_mounts:
                if isinstance(spec, Mapping):
                    mid = str(spec.get("mount_id") or spec.get("id") or "").strip()
                    if mid:
                        mount_entries.append((mid, spec))
        for mid, spec in mount_entries:
            mount_scope = str(spec.get("default_scope") or "").strip()
            if clean_scope == f"mount:{mid}" or (mount_scope and clean_scope == mount_scope):
                raw_ep = spec.get("egress_policy") if "egress_policy" in spec else spec.get("egress")
                if raw_ep is not None:
                    effective = _stricter_egress(
                        effective,
                        _normalize_egress_policy(raw_ep, source=f"storage.mounts.{mid}.egress_policy"),
                    )
    return effective


def _normalize_step_spec(
    step_class: str,
    raw_spec: Any,
    *,
    zdr_providers: Sequence[str] | frozenset[str] = (),
) -> dict[str, Any]:
    if not isinstance(raw_spec, Mapping):
        raise ModelCompositionError(
            f"Composition step {step_class!r} must be a mapping with provider/model",
            code="invalid_composition",
        )
    provider = str(raw_spec.get("provider") or "").strip().lower()
    model = str(raw_spec.get("model") or "").strip()
    if not provider or not model:
        raise ModelCompositionError(
            f"Composition step {step_class!r} requires non-empty 'provider' and 'model'",
            code="invalid_composition",
        )
    base_url = str(raw_spec.get("base_url") or "").strip()
    derived_lab = resolve_model_lab(raw_spec)
    explicit_lab = _normalize_lab_alias(raw_spec.get("lab"))
    is_local = is_local_model_spec(raw_spec)
    if explicit_lab and derived_lab != "unknown" and explicit_lab != derived_lab:
        raise ModelCompositionError(
            f"Composition step {step_class!r} declares lab={explicit_lab!r} which contradicts "
            f"derived lab={derived_lab!r} for {provider}/{model}",
            code="invalid_composition",
        )
    # Only allow explicit lab fallback for local/self-hosted custom fine-tune weights;
    # non-local meta-routers (e.g. openrouter/auto) MUST stay 'unknown' and fail closed.
    eff_lab = derived_lab if derived_lab != "unknown" else (explicit_lab if (explicit_lab and is_local) else "unknown")
    is_zdr = is_zdr_compliant_spec(raw_spec, zdr_providers=zdr_providers)
    model_family = cns_llm_router.resolve_model_family(model, provider=provider)
    explicit_tier = raw_spec.get("tier") or raw_spec.get("cost_tier")
    cost_tier = cns_llm_router.infer_cost_tier(
        provider,
        model,
        base_url=base_url,
        explicit_tier=str(explicit_tier) if explicit_tier else None,
    )
    normalized: dict[str, Any] = {
        "step_class": step_class,
        "provider": provider,
        "model": model,
        "lab": eff_lab,
        "model_family": model_family,
        "cost_tier": cost_tier,
        "is_local": is_local,
        "zdr_compliant": is_zdr,
    }
    if base_url:
        normalized["base_url"] = base_url
    if "api_key_env" in raw_spec and raw_spec.get("api_key_env"):
        normalized["api_key_env"] = str(raw_spec["api_key_env"]).strip()
    if "effort" in raw_spec and raw_spec.get("effort") not in (None, ""):
        normalized["effort"] = cns_llm_router.normalize_effort(raw_spec.get("effort"))
    cap_traits = cns_llm_router._normalize_capability_traits(raw_spec)
    for ck, cv in cap_traits.items():
        normalized[ck] = list(cv) if isinstance(cv, tuple) else cv
    return normalized


def _extract_steps_mapping(profile: Mapping[str, Any]) -> Mapping[str, Any]:
    if "steps" in profile and isinstance(profile["steps"], Mapping):
        return profile["steps"]
    return {k: v for k, v in profile.items() if k in STEP_CLASSES or (isinstance(v, Mapping) and "model" in v)}


def validate_composition_profile(
    profile: Mapping[str, Any],
    *,
    egress_policy: str = "standard",
    zdr_providers: Sequence[str] | frozenset[str] = (),
    profile_name: str = "",
) -> dict[str, Any]:
    """Validate cross-lab independence and egress compliance for a composition profile.

    Checks egress constraints BEFORE verifying cross-lab independence so restricted
    scopes (``local_only`` / ``zdr_only``) fail closed immediately on non-compliant providers.
    """
    if not isinstance(profile, Mapping):
        raise ModelCompositionError("Composition profile must be a mapping", code="invalid_composition")
    eff_egress = _normalize_egress_policy(egress_policy)
    raw_steps = _extract_steps_mapping(profile)
    unknown_keys = sorted(set(raw_steps.keys()) - set(STEP_CLASSES))
    if unknown_keys:
        raise ModelCompositionError(
            f"Unknown step class(es) in composition profile {profile_name or '<inline>'!r}: {', '.join(unknown_keys)}",
            code="invalid_composition",
        )
    missing = [sc for sc in STEP_CLASSES if sc not in raw_steps]
    if missing:
        raise ModelCompositionError(
            f"Composition profile {profile_name or '<inline>'!r} missing required step class(es): {', '.join(missing)}",
            code="invalid_composition",
        )

    steps: dict[str, dict[str, Any]] = {}
    for sc in STEP_CLASSES:
        step = _normalize_step_spec(sc, raw_steps[sc], zdr_providers=zdr_providers)
        # Enforce egress constraints BEFORE cross-lab selection.
        if eff_egress == "local_only" and not step["is_local"]:
            raise ModelCompositionError(
                f"Egress policy 'local_only' forbids external model {step['provider']}/{step['model']} "
                f"for step class {sc!r}",
                code="egress_violation",
            )
        if eff_egress == "zdr_only" and not step["zdr_compliant"]:
            raise ModelCompositionError(
                f"Egress policy 'zdr_only' forbids non-ZDR model {step['provider']}/{step['model']} "
                f"for step class {sc!r}",
                code="egress_violation",
            )
        steps[sc] = step

    impl_lab = steps["implement"]["lab"]
    verify_lab = steps["blind_verify"]["lab"]
    if impl_lab == "unknown" or verify_lab == "unknown":
        raise ModelCompositionError(
            f"Cannot prove cross-lab independence: implement lab={impl_lab!r}, "
            f"blind_verify lab={verify_lab!r}. Use concrete identifiable vendor models.",
            code="unknown_lab",
        )
    if impl_lab == verify_lab:
        raise ModelCompositionError(
            f"blind_verify must use a distinct lab from implement "
            f"(both resolved to lab={impl_lab!r}: "
            f"implement={steps['implement']['provider']}/{steps['implement']['model']}, "
            f"blind_verify={steps['blind_verify']['provider']}/{steps['blind_verify']['model']})",
            code="same_lab_blind_verify",
        )

    return {
        "preset": str(profile.get("preset") or profile_name or "custom").strip(),
        "baseline_model": str(profile.get("baseline_model") or "").strip(),
        "egress_policy": eff_egress,
        "steps": steps,
        "implement_lab": impl_lab,
        "blind_verify_lab": verify_lab,
        "cross_lab_verified": True,
    }


def list_composition_presets() -> dict[str, dict[str, Any]]:
    """Return deep copies of all built-in composition starter presets."""
    return copy.deepcopy(COMPOSITION_PRESETS)


def _select_repo_config_rel_key(
    repo_root: Path,
    *,
    config_rel_path: str | None = None,
) -> str:
    if config_rel_path:
        clean = str(config_rel_path).replace("\\", "/").lstrip("/")
        if not clean or ".." in Path(clean).parts:
            raise ModelCompositionError(
                f"Invalid config_rel_path: {config_rel_path!r}",
                code="invalid_config_path",
            )
        return clean
    resolved = cns_config.resolve_repo_config_file(repo_root)
    if resolved is not None:
        try:
            return resolved.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            pass
    return _CONFIG_CANDIDATE_KEYS[0]


def _read_yaml_via_store(
    store: cns_storage_git.GitPlainStore,
    rel_key: str,
) -> tuple[dict[str, Any], str | None, str]:
    ref = cns_storage.ObjRef(
        backend=cns_storage.DEFAULT_BACKEND,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=rel_key,
    )
    try:
        res = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
    except cns_storage.ArtifactNotFoundError:
        return {}, None, cns_storage.SCOPE_PUBLIC
    if isinstance(res, cns_storage.Readable):
        text = res.content.decode("utf-8") if isinstance(res.content, (bytes, bytearray)) else str(res.content)
        loaded = cns_config.yaml_safe_load(text)
        if loaded is None:
            return {}, res.version_token, res.scope_id
        if not isinstance(loaded, dict):
            raise ModelCompositionError(
                f"Repository config {rel_key!r} must be a YAML mapping",
                code="invalid_config",
            )
        return loaded, res.version_token, res.scope_id
    if isinstance(res, cns_storage.Locked):
        raise ModelCompositionError(
            f"Repository config {rel_key!r} is locked ({res.reason})",
            code="config_locked",
        )
    return {}, None, cns_storage.SCOPE_PUBLIC


def _load_repo_config_via_store(repo_root: Path) -> tuple[dict[str, Any], str]:
    store = cns_storage_git.GitPlainStore(repo_root)
    for rel_key in _CONFIG_CANDIDATE_KEYS:
        data, version, _scope = _read_yaml_via_store(store, rel_key)
        if version is not None:
            return data, rel_key
    resolved = cns_config.resolve_repo_config_file(repo_root)
    if resolved is not None:
        try:
            rel_key = resolved.resolve().relative_to(repo_root.resolve()).as_posix()
            data, version, _scope = _read_yaml_via_store(store, rel_key)
            if version is not None:
                return data, rel_key
        except ValueError:
            pass
    return {}, _CONFIG_CANDIDATE_KEYS[0]


def _dump_yaml(data: Mapping[str, Any]) -> str:
    return str(cns_config.yaml.safe_dump(dict(data), sort_keys=False, allow_unicode=True))


def apply_composition_preset(
    repo_root: Path | str,
    preset_name: str,
    *,
    dry_run: bool = False,
    config_rel_path: str | None = None,
) -> dict[str, Any]:
    """Idempotently apply a built-in composition preset to ``cns_repo_config.yaml``.

    Uses ``cns_storage_git.GitPlainStore`` exclusively (zero raw file I/O).
    Preserves existing repository keys and composition egress settings
    (``default_egress``, ``scope_egress``, ``egress_overrides``).
    """
    clean_name = str(preset_name or "").strip().lower()
    if clean_name not in COMPOSITION_PRESETS:
        raise ModelCompositionError(
            f"Unknown composition preset {preset_name!r}; available: {', '.join(sorted(COMPOSITION_PRESETS.keys()))}",
            code="unknown_preset",
        )
    root = Path(repo_root).expanduser().resolve()
    rel_key = _select_repo_config_rel_key(root, config_rel_path=config_rel_path)
    store = cns_storage_git.GitPlainStore(root)
    cfg, version, scope_id = _read_yaml_via_store(store, rel_key)

    preset_spec = copy.deepcopy(COMPOSITION_PRESETS[clean_name])
    zdr_providers = _extract_zdr_providers(cfg)

    models_section = copy.deepcopy(cfg.get("models")) if isinstance(cfg.get("models"), Mapping) else {}
    existing_comp = (
        copy.deepcopy(models_section.get("composition"))
        if isinstance(models_section.get("composition"), Mapping)
        else {}
    )
    new_comp: dict[str, Any] = {
        "preset": clean_name,
        "baseline_model": preset_spec["baseline_model"],
        "steps": preset_spec["steps"],
    }
    for pkey in _PRESERVED_COMPOSITION_KEYS:
        if pkey in existing_comp:
            new_comp[pkey] = existing_comp[pkey]

    default_egress = resolve_scope_egress_policy(
        {**cfg, "models": {**models_section, "composition": new_comp}},
        scope_id=None,
    )
    validated = validate_composition_profile(
        new_comp,
        egress_policy=default_egress,
        zdr_providers=zdr_providers,
        profile_name=clean_name,
    )

    changed = existing_comp != new_comp
    new_cfg = copy.deepcopy(cfg)
    models_section["composition"] = new_comp
    new_cfg["models"] = models_section

    wrote = False
    if changed and not dry_run:
        ref = cns_storage.ObjRef(
        backend=cns_storage.DEFAULT_BACKEND,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=rel_key,
    )
        expected = version if version is not None else cns_storage.CREATE_IF_ABSENT
        store.write_cas(
            ref,
            _dump_yaml(new_cfg),
            expected_version=expected,
            scope_id=scope_id or cns_storage.SCOPE_PUBLIC,
        )
        wrote = True

    return {
        "ok": True,
        "preset": clean_name,
        "config_rel_path": rel_key,
        "changed": changed,
        "wrote": wrote,
        "dry_run": bool(dry_run),
        "plan": validated,
        "composition": new_comp,
    }


def _filter_and_compose_candidates(
    candidates: Sequence[Mapping[str, Any]],
    *,
    egress_policy: str,
    zdr_providers: Sequence[str] | frozenset[str] = (),
    baseline_model: str = "",
) -> dict[str, Any]:
    """Select a compliant cross-lab 4-step profile from candidate specs.

    Filters candidates by egress policy FIRST (``local_only`` / ``zdr_only``),
    then selects distinct-lab ``implement`` and ``blind_verify`` models.
    """
    eff_egress = _normalize_egress_policy(egress_policy)
    compliant: list[dict[str, Any]] = []
    for raw in candidates:
        if not isinstance(raw, Mapping):
            continue
        provider = str(raw.get("provider") or "").strip().lower()
        model = str(raw.get("model") or "").strip()
        if not provider or not model:
            continue
        is_local = is_local_model_spec(raw)
        is_zdr = is_zdr_compliant_spec(raw, zdr_providers=zdr_providers)
        if eff_egress == "local_only" and not is_local:
            continue
        if eff_egress == "zdr_only" and not is_zdr:
            continue
        lab = resolve_model_lab(raw)
        cost_tier = cns_llm_router.infer_cost_tier(
            provider,
            model,
            base_url=str(raw.get("base_url") or ""),
            explicit_tier=str(raw.get("tier") or raw.get("cost_tier") or "") or None,
        )
        compliant.append({
            **dict(raw),
            "provider": provider,
            "model": model,
            "_lab": lab,
            "_rank": cns_llm_router.COST_TIER_RANK.get(cost_tier, 2),
        })

    if not compliant:
        raise ModelCompositionError(
            f"No candidate models satisfy egress policy {eff_egress!r}",
            code="no_compliant_model",
        )

    def _clean_entry(c: Mapping[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in c.items() if not k.startswith("_")}
        return out

    identifiable = [c for c in compliant if c["_lab"] != "unknown"]
    if len({c["_lab"] for c in identifiable}) < 2:
        raise ModelCompositionError(
            f"Egress policy {eff_egress!r} leaves fewer than 2 distinct identifiable labs "
            f"among compliant candidates (labs={sorted({c['_lab'] for c in identifiable})}); "
            "refusing to leak to a non-compliant lab or run same-lab blind_verify.",
            code="no_compliant_cross_lab_pair",
        )

    # Prefer low-cost compliant model for triage, strongest compliant pair with distinct labs.
    triage = min(compliant, key=lambda c: (c["_rank"], c["provider"], c["model"]))
    ranked_desc = sorted(identifiable, key=lambda c: (-c["_rank"], c["provider"], c["model"]))
    impl = ranked_desc[0]
    verify = next((c for c in ranked_desc[1:] if c["_lab"] != impl["_lab"]), None)
    if verify is None:
        raise ModelCompositionError(
            f"No distinct-lab blind_verify candidate satisfies egress policy {eff_egress!r}",
            code="no_compliant_cross_lab_pair",
        )

    profile = {
        "preset": f"candidates_{eff_egress}",
        "baseline_model": baseline_model or impl["model"],
        "steps": {
            "triage_and_format": _clean_entry(triage),
            "plan_and_architect": _clean_entry(impl),
            "implement": _clean_entry(impl),
            "blind_verify": _clean_entry(verify),
        },
    }
    return validate_composition_profile(
        profile,
        egress_policy=eff_egress,
        zdr_providers=zdr_providers,
        profile_name=profile["preset"],
    )


def resolve_composition_plan(
    repo_root: Path | str,
    *,
    scope_id: str | None = None,
    egress_policy: str | None = None,
    preset: str | None = None,
    step_class: str | None = None,
    repo_config: Mapping[str, Any] | None = None,
    candidates: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve and validate the effective 4-step composition plan for a repo and scope.

    Enforces per-scope egress constraints (``local_only`` / ``zdr_only``) BEFORE
    choosing cross-lab providers. Fails closed on missing/same-lab/non-compliant models.
    """
    root = Path(repo_root).expanduser().resolve()
    if repo_config is not None:
        cfg: dict[str, Any] = dict(repo_config)
        cfg_rel = _CONFIG_CANDIDATE_KEYS[0]
    else:
        cfg, cfg_rel = _load_repo_config_via_store(root)

    if step_class is not None:
        clean_sc = str(step_class).strip().lower()
        if clean_sc not in STEP_CLASSES:
            raise ModelCompositionError(
                f"Unknown step_class {step_class!r}; expected one of {', '.join(STEP_CLASSES)}",
                code="invalid_step_class",
            )
    else:
        clean_sc = ""

    eff_egress = resolve_scope_egress_policy(cfg, scope_id=scope_id, explicit_egress=egress_policy)
    zdr_providers = _extract_zdr_providers(cfg)

    models_cfg = cfg.get("models") if isinstance(cfg.get("models"), Mapping) else {}
    comp_cfg = models_cfg.get("composition") if isinstance(models_cfg.get("composition"), Mapping) else {}

    if candidates is not None:
        plan = _filter_and_compose_candidates(
            candidates,
            egress_policy=eff_egress,
            zdr_providers=zdr_providers,
            baseline_model=str(comp_cfg.get("baseline_model") or "").strip(),
        )
    else:
        # Check scope-egress override profiles BEFORE falling back to base/preset profile.
        egress_overrides = (
            comp_cfg.get("egress_overrides")
            if isinstance(comp_cfg.get("egress_overrides"), Mapping)
            else {}
        )
        selected_profile: Mapping[str, Any] | None = None
        selected_name = ""

        if preset is not None and str(preset).strip():
            clean_preset = str(preset).strip().lower()
            if clean_preset not in COMPOSITION_PRESETS:
                raise ModelCompositionError(
                    f"Unknown composition preset {preset!r}; available: {', '.join(sorted(COMPOSITION_PRESETS.keys()))}",
                    code="unknown_preset",
                )
            if eff_egress in ("local_only", "zdr_only") and isinstance(egress_overrides.get(eff_egress), Mapping):
                selected_profile = egress_overrides[eff_egress]
                selected_name = f"{clean_preset}+{eff_egress}"
            else:
                selected_profile = COMPOSITION_PRESETS[clean_preset]
                selected_name = clean_preset
        elif eff_egress in ("local_only", "zdr_only") and isinstance(egress_overrides.get(eff_egress), Mapping):
            selected_profile = egress_overrides[eff_egress]
            selected_name = str(comp_cfg.get("preset") or "configured") + f"+{eff_egress}"
        elif comp_cfg and ("steps" in comp_cfg or any(sc in comp_cfg for sc in STEP_CLASSES)):
            selected_profile = comp_cfg
            selected_name = str(comp_cfg.get("preset") or "custom").strip()
        elif comp_cfg and isinstance(comp_cfg.get("preset"), str) and comp_cfg["preset"].strip():
            p_name = comp_cfg["preset"].strip().lower()
            if p_name not in COMPOSITION_PRESETS:
                raise ModelCompositionError(
                    f"Unknown composition preset {p_name!r} in config",
                    code="unknown_preset",
                )
            selected_profile = COMPOSITION_PRESETS[p_name]
            selected_name = p_name
        else:
            selected_name = "balanced_multi_lab"
            selected_profile = COMPOSITION_PRESETS[selected_name]

        plan = validate_composition_profile(
            selected_profile,
            egress_policy=eff_egress,
            zdr_providers=zdr_providers,
            profile_name=selected_name,
        )

    out: dict[str, Any] = {
        "ok": True,
        "config_rel_path": cfg_rel,
        "scope_id": str(scope_id or "").strip() or None,
        "configured": bool(comp_cfg),
        **plan,
    }
    if clean_sc:
        out["selected_step_class"] = clean_sc
        out["selected_step"] = copy.deepcopy(plan["steps"][clean_sc])
    return out


def is_composition_configured(repo_config: Mapping[str, Any] | None) -> bool:
    """Return True only when ``models.composition`` is explicitly declared in ``repo_config``."""
    if not isinstance(repo_config, Mapping):
        return False
    models_cfg = repo_config.get("models")
    if not isinstance(models_cfg, Mapping):
        return False
    comp_cfg = models_cfg.get("composition")
    return isinstance(comp_cfg, Mapping) and bool(comp_cfg)


def resolve_step_capabilities(
    step_spec: Mapping[str, Any],
    *,
    repo_config: Mapping[str, Any] | None = None,
    catalog_cache: Mapping[str, Any] | None = None,
    repo_root: Path | str | None = None,
    warn_on_fallback: bool = True,
) -> dict[str, Any]:
    """Resolve declarative model capability traits for a composition step (zero version regexes)."""
    models_cfg = (repo_config or {}).get("models") if isinstance(repo_config, Mapping) else None
    caps_cfg = models_cfg.get("capabilities") if isinstance(models_cfg, Mapping) and isinstance(models_cfg.get("capabilities"), Mapping) else None
    return cns_llm_router.resolve_model_capabilities(
        str(step_spec.get("model") or "").strip(),
        provider=str(step_spec.get("provider") or "").strip().lower(),
        profile=step_spec,
        capabilities_config=caps_cfg,
        catalog_cache=catalog_cache,
        repo_root=repo_root,
        warn_on_fallback=warn_on_fallback,
    )


def resolve_step_effort(
    step_spec: Mapping[str, Any],
    *,
    repo_config: Mapping[str, Any] | None = None,
    default_effort: str | None = None,
) -> str:
    """Resolve declarative reasoning ``effort`` (``low|medium|high|max``) for a composition step."""
    raw_effort = step_spec.get("effort")
    if raw_effort in (None, "") and isinstance(repo_config, Mapping):
        models_cfg = repo_config.get("models")
        if isinstance(models_cfg, Mapping):
            comp_cfg = models_cfg.get("composition")
            step_cls = str(step_spec.get("step_class") or "").strip()
            if isinstance(comp_cfg, Mapping):
                eff_map = comp_cfg.get("default_effort_by_step")
                if isinstance(eff_map, Mapping) and step_cls and eff_map.get(step_cls) not in (None, ""):
                    raw_effort = eff_map[step_cls]
                elif comp_cfg.get("default_effort") not in (None, ""):
                    raw_effort = comp_cfg["default_effort"]
            if raw_effort in (None, "") and models_cfg.get("default_effort") not in (None, ""):
                raw_effort = models_cfg["default_effort"]
    return cns_llm_router.normalize_effort(
        raw_effort,
        allow_empty=False,
        default_fallback=default_effort,
    )


def format_composition_plan_text(plan: Mapping[str, Any]) -> str:
    """Render concise human-readable text for ``cns models --compose``."""
    lines = [
        f"SwarmCNS Model Composition ({plan.get('preset', 'custom')}, "
        f"egress={plan.get('egress_policy', 'standard')}, "
        f"scope={plan.get('scope_id') or 'default'})"
    ]
    baseline = str(plan.get("baseline_model") or "").strip()
    if baseline:
        lines.append(f"  baseline_model: {baseline}")
    steps = plan.get("steps") if isinstance(plan.get("steps"), Mapping) else {}
    for sc in STEP_CLASSES:
        st = steps.get(sc) if isinstance(steps.get(sc), Mapping) else {}
        flags: list[str] = []
        if st.get("is_local"):
            flags.append("local")
        elif st.get("zdr_compliant"):
            flags.append("zdr")
        flag_str = f" [{','.join(flags)}]" if flags else ""
        lines.append(
            f"  {sc}: {st.get('provider', '?')}/{st.get('model', '?')} "
            f"(lab={st.get('lab', '?')}, tier={st.get('cost_tier', '?')}){flag_str}"
        )
    lines.append(
        f"  cross_lab_verified: {bool(plan.get('cross_lab_verified'))} "
        f"(implement={plan.get('implement_lab', '?')} != blind_verify={plan.get('blind_verify_lab', '?')})"
    )
    return "\n".join(lines) + "\n"


__all__ = [
    "COMPOSITION_PRESETS",
    "EGRESS_POLICY_RANK",
    "LOCAL_PROVIDERS",
    "LOOPBACK_HOSTS",
    "ModelCompositionError",
    "STEP_CLASSES",
    "VALID_EGRESS_POLICIES",
    "apply_composition_preset",
    "format_composition_plan_text",
    "is_composition_configured",
    "is_local_model_spec",
    "is_zdr_compliant_spec",
    "list_composition_presets",
    "resolve_composition_plan",
    "resolve_model_lab",
    "resolve_scope_egress_policy",
    "resolve_step_capabilities",
    "resolve_step_effort",
    "validate_composition_profile",
]
