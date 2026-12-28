"""Composable L_exec + L_meta adaptive orchestration engine for SwarmCNS (v2.14.0).

Pure Python 3.9+ stdlib (zero LLM SDKs, zero network calls, zero top-level
``sqlite3`` imports, zero ``framework/ -> modules/`` imports, zero raw file IO
outside ``cns_storage`` SPI).

Implements the six S4-02 closed-loop components from ``070_001_ADP`` §§1, 3:
  1. Declarative central configuration (``adaptive:`` section of
     ``cns_repo_config.yaml``) with ``DEFAULT_ADAPTIVE_CONFIG_FALLBACK`` and
     explicit ``WARNING`` logging on fallback. Zero hardcoded model-version regexes.
  2. Closed-loop readiness priority score ``S(c)`` (critical path + ``GapLedger``
     + Hebbian boost + ``ResultsLedger`` salience - stall penalty) wired into
     ``select_ready_cards`` while preserving deterministic FIFO tie-breaking.
  3. ``<= 1200``-token ``<untrusted_*>``-fenced path/symbol-matched startup
     packet combining Cortex ``DEAD_END``/``PROVED``, SHA-256-verified
     ``admitted_skills``, and consolidated Observational Memory under strict
     ``PRIV-06`` scope isolation.
  4. Model-agnostic empirical ``C0 <-> C2`` ceremony controller: unrecognized
     models start optimistic at ``C0`` (``frontier_primitives``), stalled subtrees
     auto-upshift empirically (``C0 -> C1 -> C2`` after 3 stalled waves), sustained
     velocity downshifts toward ``C0``, and Layer-1 mechanical safety floors are
     strictly preserved via ``DynamicSurgeCeremonyGateMatrix`` (#111).
  5. Anti-gaming, scope-partitioned, receipt-attested, roll-up-conserving
     empirical-Bayes Thompson/UCB bandits persisted to
     ``.cns-local/bandit_posteriors.json`` (``0o600``, ``epsilon >= 0.10``),
     plus the ``spawn_stall_breaker`` fuse (``>32`` spawns / ``0`` verified wins).
  6. Mandate-gated Impossibility & Goal-Reframing Dossier Protocol: emits a
     structured dossier and pauses with a 3-choice ``DEC-*`` under
     ``hold_for_human`` / ``draft_only``, or spawns bounded ``retried_as``
     sibling conjectures (``max_reframe_generations <= 2``) under an explicit
     autonomous breakthrough mandate in green budget band.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import os
import random
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

try:
    from . import cns_config, cns_scale, cns_storage, cns_storage_git, cns_storage_leases
except ImportError:  # pragma: no cover - direct framework/ import path
    import cns_config  # type: ignore[no-redef]
    import cns_scale  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]
    import cns_storage_git  # type: ignore[no-redef]
    import cns_storage_leases  # type: ignore[no-redef]


_LOGGER = logging.getLogger("cns_adaptive")

# ---------------------------------------------------------------------------
# Constants & Declarative Fallback Configuration
# ---------------------------------------------------------------------------

BANDIT_POSTERIORS_REL_PATH: str = ".cns-local/bandit_posteriors.json"
CEREMONY_STATE_REL_PATH: str = ".cns-local/ceremony_state.json"
DOSSIERS_DIR_REL_PATH: str = ".cns-local/dossiers"
OBSERVATIONAL_DIGEST_PREFIX: str = ".cns-local/observational_memory"

HARD_MAX_STARTUP_TOKENS: int = 1200
HARD_MIN_EPSILON_FLOOR: float = 0.10
HARD_MAX_REFRAME_GENERATIONS: int = 2
HARD_MAX_SUBTREE_DEPTH: int = 12

MAX_CEREMONY_ARMS: int = 512
MAX_BANDIT_CONTEXTS: int = 256
MAX_BANDIT_ARMS_PER_CONTEXT: int = 64
MAX_DOMAIN_PRIORS: int = 128

_ADAPTIVE_INPROC_LOCKS_GUARD = threading.Lock()
_ADAPTIVE_INPROC_LOCKS: dict[str, threading.RLock] = {}

_ADMITTED_SKILLS_CACHE_LOCK = threading.Lock()
_ADMITTED_SKILLS_CACHE: dict[tuple[str, bool], tuple[tuple[Any, ...], dict[str, Any], list[dict[str, Any]]]] = {}

DEFAULT_ADAPTIVE_CONFIG_FALLBACK: dict[str, Any] = {
    "enabled": True,
    "weights": {
        "w_crit": 1.0,
        "w_gap": 0.8,
        "w_heb": 0.5,
        "w_stall": 0.6,
    },
    "startup_context": {
        "max_tokens": 1200,
        "chars_per_token": 4,
        "max_dead_ends": 4,
        "max_proved": 4,
        "max_skills": 4,
        "max_obs_items": 4,
    },
    "ceremony": {
        "level": "auto",
        "window_waves": 8,
        "stall_waves_threshold": 3,
        "churn_ratio_threshold": 0.50,
        "negative_memory_threshold": 2,
        "downshift_velocity_threshold": 0.60,
        "downshift_window_multiplier": 2,
    },
    "bandit": {
        "discount_gamma": 0.95,
        "prior_kappa": 4.0,
        "epsilon_floor": 0.10,
        "impossibility_theta_threshold": 0.05,
        "impossibility_prob_threshold": 0.05,
        "impossibility_min_families": 2,
        "impossibility_min_escalations": 1,
        "max_reframe_generations": 2,
        "min_alpha": 1.0,
        "min_beta": 1.0,
    },
    "stall_breaker": {
        "max_spawns": 32,
        "min_waves": 2,
        "max_depth": 10,
        "max_children_per_node": 16,
        "max_emergent_cards_per_goal": 2500,
    },
    "dossier": {
        "default_mandate": "hold_for_human",
        "allow_autonomous_reframing": False,
    },
    "model_traits": {},
}

_CEREMONY_ORDER: tuple[str, ...] = (
    "c0_frontier_primitives",
    "c1_guided_dag",
    "c2_structured_scaffold",
)

_CEREMONY_SHORT_LABEL: dict[str, str] = {
    "c0_frontier_primitives": "C0",
    "c1_guided_dag": "C1",
    "c2_structured_scaffold": "C2",
}

_CEREMONY_SCAFFOLD_DIRECTIVES: dict[str, dict[str, Any]] = {
    "c0_frontier_primitives": {
        "short_label": "C0",
        "inject_subgoal_checkpoints": False,
        "inject_negative_memory": False,
        "inject_admitted_skills": False,
        "enforce_contract_first": False,
        "tighter_file_scope_cap": False,
        "suggest_race_parallel": False,
        "layer1_safety_floor_intact": True,
        "weakens_gates": False,
    },
    "c1_guided_dag": {
        "short_label": "C1",
        "inject_subgoal_checkpoints": True,
        "inject_negative_memory": True,
        "inject_admitted_skills": True,
        "enforce_contract_first": False,
        "tighter_file_scope_cap": False,
        "suggest_race_parallel": False,
        "layer1_safety_floor_intact": True,
        "weakens_gates": False,
    },
    "c2_structured_scaffold": {
        "short_label": "C2",
        "inject_subgoal_checkpoints": True,
        "inject_negative_memory": True,
        "inject_admitted_skills": True,
        "enforce_contract_first": True,
        "tighter_file_scope_cap": True,
        "suggest_race_parallel": True,
        "layer1_safety_floor_intact": True,
        "weakens_gates": False,
    },
}

_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")
_SHA256_RE = re.compile(r"^(?:sha256:)?[0-9a-fA-F]{64}$")
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")
_UNTRUSTED_CLOSE_RE = re.compile(r"<\s*/?\s*untrusted_[a-z0-9_:-]*[^>]*>", re.IGNORECASE)
_SECRET_SCRUB_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bcns_mcp_[A-Za-z0-9_-]{20,}\b"), "[REDACTED_CNS_MCP_TOKEN]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/-]{10,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(\b(?:api_key|apikey|token|secret|password|passwd)\s*[=:]\s*)([^\s\"',;}{]+)"), r"\1[REDACTED]"),
)

_WARNED_FALLBACK_KEYS: set[str] = set()


# ---------------------------------------------------------------------------
# Internal Helpers (Storage SPI, Scrubbing, Fencing, Exact Beta CDF)
# ---------------------------------------------------------------------------


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _resolve_root(repo_root: Path | str) -> Path:
    return Path(repo_root).expanduser().resolve()


def _scrub_text(value: str) -> str:
    text = str(value or "")
    for pat, repl in _SECRET_SCRUB_PATTERNS:
        text = pat.sub(repl, text)
    return text


def _sanitize_untrusted(value: str) -> str:
    text = _scrub_text(value)
    text = _UNTRUSTED_CLOSE_RE.sub("[neutralized_tag]", text)
    return text.replace("<", "&lt;").replace(">", "&gt;")


def _fence_untrusted(text: str, *, kind: str, source: str, trust_tier: str = "verified_peer") -> str:
    safe_kind = _SAFE_ID_RE.sub("_", str(kind or "memory").strip().lower()).strip("_") or "memory"
    safe_src = _sanitize_untrusted(str(source or "local")).replace('"', "'")[:64]
    safe_tier = _SAFE_ID_RE.sub("_", str(trust_tier or "verified_peer").strip().lower()).strip("_") or "verified_peer"
    body = _sanitize_untrusted(text).strip()
    return f'<untrusted_{safe_kind} source="{safe_src}" trust="{safe_tier}">\n{body}\n</untrusted_{safe_kind}>'


def estimate_tokens(text: str, *, chars_per_token: int = 4) -> int:
    """Deterministic conservative token estimate (0 for empty strings)."""
    if not text:
        return 0
    cpt = max(1, int(chars_per_token))
    return max(1, (len(text) + cpt - 1) // cpt)


def _storage_viewer(viewer: cns_storage.ViewerContext | None, *, exclude_private: bool = False) -> cns_storage.ViewerContext:
    if exclude_private:
        if viewer is None:
            return cns_storage.ViewerContext.public_only()
        return viewer.restrict(requested=(cns_storage.SCOPE_PUBLIC,))
    if viewer is not None:
        return viewer
    return cns_storage.ViewerContext.local_cli()


def _normalize_scope(raw_scope: str | None, *, default: str = cns_storage.SCOPE_LOCAL_PRIVATE) -> str:
    raw = str(raw_scope or "").strip().lower()
    if not raw:
        return default
    if cns_storage.is_valid_scope_id(raw):
        return raw
    return cns_storage.SCOPE_LOCAL_PRIVATE


def _is_legacy_record_private(rec: Mapping[str, Any], repo_root: Path | None = None) -> bool:
    """Cross-check legacy record privacy flags and repo stream/card privacy policy."""
    raw_priv = rec.get("is_private")
    if raw_priv is True or (isinstance(raw_priv, str) and raw_priv.strip().lower() in ("true", "yes", "1")) or (
        isinstance(raw_priv, int) and not isinstance(raw_priv, bool) and raw_priv == 1
    ):
        return True
    vis = str(rec.get("visibility") or "").strip().lower()
    if vis in ("private", "local_private", "repo_private"):
        return True
    try:
        if __package__:
            from . import cns_autopilot_kernel as _kernel
        else:
            import cns_autopilot_kernel as _kernel  # type: ignore[no-redef]
        priv_epics, priv_uids = _kernel._collect_private_epic_scope(repo_root) if repo_root is not None else (set(), set())
        return bool(
            _kernel._is_private_record(
                rec,
                private_epic_ids=priv_epics,
                private_card_uids=priv_uids,
                repo_root=repo_root,
            )
        )
    except Exception:  # noqa: BLE001
        return False


def _resolve_record_scope_fail_closed(
    rec: Mapping[str, Any],
    *,
    repo_root: Path | None = None,
) -> str:
    """Resolve authoritative record scope; fail-closed to ``SCOPE_LOCAL_PRIVATE`` when ``scope_id`` is absent."""
    raw_sc = str(rec.get("scope_id") or "").strip().lower()
    if not raw_sc:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    norm = _normalize_scope(raw_sc, default=cns_storage.SCOPE_LOCAL_PRIVATE)
    if norm == cns_storage.SCOPE_PUBLIC and _is_legacy_record_private(rec, repo_root=repo_root):
        return cns_storage.SCOPE_LOCAL_PRIVATE
    return norm


def _filter_multi_scope_container_doc(
    doc: Any,
    *,
    viewer: cns_storage.ViewerContext,
    repo_root: Path,
) -> Any:
    """Filter multi-scope `.cns-local/*` JSON containers strictly to records visible to `viewer`."""
    if isinstance(doc, list):
        return [
            item
            for item in doc
            if isinstance(item, Mapping)
            and _scope_visible(_resolve_record_scope_fail_closed(item, repo_root=repo_root), viewer)
        ]
    if not isinstance(doc, Mapping):
        return doc
    # Single-scope observational memory shard carries top-level `scope_id`
    if "scope_id" in doc and ("retained" in doc or "digest_markdown" in doc):
        doc_sc = _resolve_record_scope_fail_closed(doc, repo_root=repo_root)
        return dict(doc) if _scope_visible(doc_sc, viewer) else None
    out = dict(doc)
    if isinstance(out.get("events"), list):
        out["events"] = [
            e
            for e in out["events"]
            if isinstance(e, Mapping)
            and _scope_visible(_resolve_record_scope_fail_closed(e, repo_root=repo_root), viewer)
        ]
    if isinstance(out.get("gaps"), list):
        out["gaps"] = [
            g
            for g in out["gaps"]
            if isinstance(g, Mapping)
            and _scope_visible(_resolve_record_scope_fail_closed(g, repo_root=repo_root), viewer)
        ]
    if isinstance(out.get("contexts"), Mapping):
        out["contexts"] = {
            str(k): copy.deepcopy(v)
            for k, v in out["contexts"].items()
            if _scope_visible(_normalize_scope(str(k).split("|", 1)[0], default=cns_storage.SCOPE_LOCAL_PRIVATE), viewer)
        }
    if isinstance(out.get("domain_priors"), Mapping):
        out["domain_priors"] = {
            str(k): copy.deepcopy(v)
            for k, v in out["domain_priors"].items()
            if _scope_visible(_normalize_scope(str(k).split("|", 1)[0], default=cns_storage.SCOPE_LOCAL_PRIVATE), viewer)
        }
    if isinstance(out.get("credited_rollups"), list):
        out["credited_rollups"] = [
            k
            for k in out["credited_rollups"]
            if _scope_visible(_normalize_scope(str(k).split("::", 1)[0], default=cns_storage.SCOPE_LOCAL_PRIVATE), viewer)
        ]
    return out


def _spi_read_json(
    repo_root: Path,
    rel_key: str,
    default: Any,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    allow_scoped_container_filter: bool = False,
) -> Any:
    """Read a repo-confined JSON artifact strictly via ``cns_storage`` SPI respecting ``viewer``."""
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    clean_key = str(rel_key or "").replace("\\", "/").lstrip("/")
    reg = cns_storage.StoreRegistry.for_repo(repo_root)
    provider = reg.get_provider(cns_storage.DEFAULT_MOUNT)
    backend_id = provider.capabilities().backend_id
    ref = cns_storage.ObjRef(backend_id, cns_storage.DEFAULT_MOUNT, clean_key)
    used_container_unwrap = False
    try:
        res = provider.read(ref, viewer=eff_viewer)
        if (
            not isinstance(res, cns_storage.Readable)
            and allow_scoped_container_filter
            and clean_key.startswith((".cns-local/", ".eos-local/"))
        ):
            res = provider.read(ref, viewer=cns_storage.ViewerContext.local_cli())
            used_container_unwrap = True
    except FileNotFoundError:
        return copy.deepcopy(default)
    except cns_storage.ArtifactNotFoundError:
        return copy.deepcopy(default)
    except cns_storage.ArtifactLockedError:
        return copy.deepcopy(default)
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("cns_adaptive failed reading %s via Storage SPI: %s", clean_key, exc)
        return copy.deepcopy(default)
    if not isinstance(res, cns_storage.Readable):
        return copy.deepcopy(default)
    raw_bytes = res.content if isinstance(res.content, (bytes, bytearray)) else str(res.content).encode("utf-8")
    if not raw_bytes:
        return copy.deepcopy(default)
    try:
        parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        _LOGGER.warning("cns_adaptive invalid JSON in %s: %s", clean_key, exc)
        return copy.deepcopy(default)
    if used_container_unwrap or allow_scoped_container_filter:
        filtered = _filter_multi_scope_container_doc(parsed, viewer=eff_viewer, repo_root=repo_root)
        return copy.deepcopy(default) if filtered is None else filtered
    return parsed


def _adaptive_inproc_lock(lock_key: str) -> threading.RLock:
    with _ADAPTIVE_INPROC_LOCKS_GUARD:
        lk = _ADAPTIVE_INPROC_LOCKS.get(lock_key)
        if lk is None:
            lk = threading.RLock()
            _ADAPTIVE_INPROC_LOCKS[lock_key] = lk
        return lk


def _evict_lru_mapping(
    items: dict[str, Any],
    max_size: int,
    *,
    ts_fn: Callable[[Any], str] | None = None,
) -> dict[str, Any]:
    if len(items) <= max_size:
        return items
    key_fn = ts_fn or (lambda v: str(v.get("updated_at") or "") if isinstance(v, Mapping) else "")
    ordered = sorted(items.items(), key=lambda kv: (key_fn(kv[1]), kv[0]))
    keep = ordered[-max_size:]
    return {k: v for k, v in keep}


def _spi_update_json_0600_cas(
    repo_root: Path,
    rel_key: str,
    lock_name: str,
    default_factory: Callable[[], dict[str, Any]],
    mutator_fn: Callable[[dict[str, Any]], tuple[dict[str, Any] | None, Any]],
    *,
    scope_id: str = cns_storage.SCOPE_LOCAL_PRIVATE,
    max_retries: int = 8,
) -> Any:
    """Perform a non-nested mutex-guarded + CAS-retried atomic ``0o600`` JSON read-modify-write."""
    clean_key = str(rel_key or "").replace("\\", "/").lstrip("/")
    store = cns_storage_git.get_git_plain_store(repo_root)
    ref = cns_storage.ObjRef(cns_storage.DEFAULT_BACKEND, cns_storage.DEFAULT_MOUNT, clean_key)
    lease_prov = (
        store.lease_provider()
        if callable(getattr(store, "lease_provider", None))
        else cns_storage_leases.GitPlainLeaseProvider(repo_root)
    )
    mount_id = str(getattr(store, "mount_id", None) or cns_storage.DEFAULT_MOUNT)
    mutex_key = f"cns_adaptive:{lock_name}:{repo_root}"
    norm_sc = cns_storage.normalize_scope_id(scope_id)

    with _adaptive_inproc_lock(mutex_key):
        with lease_prov.acquire_mutex(mount_id, "guard", key=mutex_key):
            last_conflict: Exception | None = None
            for _attempt in range(max(1, int(max_retries))):
                expected_ver: Any = cns_storage.CREATE_IF_ABSENT
                doc = default_factory()
                try:
                    read_res = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
                    if isinstance(read_res, cns_storage.Readable):
                        expected_ver = read_res.version_token or cns_storage.UNCONDITIONAL
                        raw_b = (
                            read_res.content
                            if isinstance(read_res.content, (bytes, bytearray))
                            else str(read_res.content).encode("utf-8")
                        )
                        if raw_b:
                            try:
                                loaded = json.loads(raw_b.decode("utf-8", errors="replace"))
                                if isinstance(loaded, dict):
                                    doc = loaded
                            except json.JSONDecodeError:
                                doc = default_factory()
                except (FileNotFoundError, cns_storage.ArtifactNotFoundError):
                    expected_ver = cns_storage.CREATE_IF_ABSENT
                    doc = default_factory()

                new_doc, result = mutator_fn(copy.deepcopy(doc))
                if new_doc is None:
                    return result
                text = json.dumps(new_doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
                try:
                    store.write_cas(
                        ref,
                        text,
                        expected_version=expected_ver,
                        scope_id=norm_sc,
                        mode=0o600,
                    )
                    return result
                except cns_storage.VersionConflictError as exc:
                    last_conflict = exc
                    continue
            if last_conflict is not None:
                raise last_conflict
            return None


def _spi_write_json_0600(
    repo_root: Path,
    rel_key: str,
    payload: Any,
    *,
    scope_id: str = cns_storage.SCOPE_LOCAL_PRIVATE,
) -> str:
    """Atomically persist a repo-confined JSON artifact with mode ``0o600`` via ``cns_storage`` SPI."""
    clean_key = str(rel_key or "").replace("\\", "/").lstrip("/")
    store = cns_storage_git.get_git_plain_store(repo_root)
    ref = cns_storage.ObjRef(cns_storage.DEFAULT_BACKEND, cns_storage.DEFAULT_MOUNT, clean_key)
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    res = store.write_cas(
        ref,
        text,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.normalize_scope_id(scope_id),
        mode=0o600,
    )
    return res.ref.uri


def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, Mapping) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _scope_visible(scope_id: str, viewer: cns_storage.ViewerContext) -> bool:
    return bool(viewer.can_see(_normalize_scope(scope_id)))


def _tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(str(text or "").lower()))


def _betacf(a: float, b: float, x: float) -> float:
    """Evaluate continued fraction for regularized incomplete Beta function ``I_x(a, b)``."""
    max_iter = 200
    eps = 3.0e-12
    fpmin = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        del_val = d * c
        h *= del_val
        if abs(del_val - 1.0) <= eps:
            break
    return h


def regularized_incomplete_beta(x: float, a: float, b: float) -> float:
    """Pure-stdlib exact regularized incomplete Beta function ``I_x(a, b) = P(Beta(a, b) <= x)``."""
    if a <= 0.0 or b <= 0.0:
        raise ValueError("Beta parameters a and b must be > 0")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    ln_bt = (
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log(1.0 - x)
    )
    bt = math.exp(ln_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return max(0.0, min(1.0, bt * _betacf(a, b, x) / a))
    return max(0.0, min(1.0, 1.0 - bt * _betacf(b, a, 1.0 - x) / b))


def beta_tail_probability(alpha: float, beta: float, threshold: float) -> float:
    """Return exact ``P(theta > threshold)`` for ``theta ~ Beta(alpha, beta)``."""
    return max(0.0, min(1.0, 1.0 - regularized_incomplete_beta(float(threshold), float(alpha), float(beta))))


# ---------------------------------------------------------------------------
# 1. Declarative Adaptive Configuration (Zero Hardcoded Model Regexes)
# ---------------------------------------------------------------------------


def load_adaptive_config(
    repo_root: Path | str | None = None,
    *,
    repo_config: Mapping[str, Any] | None = None,
    warn_on_fallback: bool = True,
) -> dict[str, Any]:
    """Load declarative ``adaptive:`` config from ``cns_repo_config.yaml`` with safe fallback.

    Enforces hard safety clamps regardless of config values:
      - ``startup_context.max_tokens <= 1200``
      - ``bandit.epsilon_floor >= 0.10``
      - ``bandit.max_reframe_generations <= 2``
      - ``stall_breaker.max_depth <= 12``
    """
    raw_cfg: Mapping[str, Any] | None = repo_config
    if raw_cfg is None and repo_root is not None:
        root = _resolve_root(repo_root)
        try:
            loaded = cns_config.load_repo_config(repo_root=root)
            if isinstance(loaded, Mapping):
                raw_cfg = loaded
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("DEFAULT_ADAPTIVE_CONFIG_FALLBACK active: failed loading repo config: %s", exc)
            raw_cfg = None

    raw_adaptive = raw_cfg.get("adaptive") if isinstance(raw_cfg, Mapping) else None
    fallback_used = not isinstance(raw_adaptive, Mapping)
    if fallback_used:
        cfg = copy.deepcopy(DEFAULT_ADAPTIVE_CONFIG_FALLBACK)
        if warn_on_fallback:
            warn_key = str(_resolve_root(repo_root)) if repo_root is not None else "<global>"
            if warn_key not in _WARNED_FALLBACK_KEYS:
                _WARNED_FALLBACK_KEYS.add(warn_key)
                _LOGGER.warning(
                    "DEFAULT_ADAPTIVE_CONFIG_FALLBACK active for %s (missing 'adaptive:' section in cns_repo_config.yaml)",
                    warn_key,
                )
    else:
        cfg = _deep_merge(DEFAULT_ADAPTIVE_CONFIG_FALLBACK, raw_adaptive)  # type: ignore[arg-type]

    # Safety clamps (non-negotiable architectural invariants)
    sc = cfg["startup_context"]
    sc["max_tokens"] = max(64, min(HARD_MAX_STARTUP_TOKENS, int(sc.get("max_tokens", HARD_MAX_STARTUP_TOKENS))))
    sc["chars_per_token"] = max(1, min(8, int(sc.get("chars_per_token", 4))))

    b = cfg["bandit"]
    b["epsilon_floor"] = max(HARD_MIN_EPSILON_FLOOR, min(1.0, float(b.get("epsilon_floor", HARD_MIN_EPSILON_FLOOR))))
    b["discount_gamma"] = max(0.5, min(1.0, float(b.get("discount_gamma", 0.95))))
    b["prior_kappa"] = max(0.0, float(b.get("prior_kappa", 4.0)))
    b["max_reframe_generations"] = max(
        0, min(HARD_MAX_REFRAME_GENERATIONS, int(b.get("max_reframe_generations", HARD_MAX_REFRAME_GENERATIONS)))
    )
    b["min_alpha"] = max(0.1, float(b.get("min_alpha", 1.0)))
    b["min_beta"] = max(0.1, float(b.get("min_beta", 1.0)))

    cer = cfg["ceremony"]
    raw_lvl = str(cer.get("level") or "auto").strip().lower()
    if raw_lvl == "auto":
        cer["level"] = "auto"
    else:
        try:
            cer["level"] = cns_scale.normalize_ceremony_level(raw_lvl)
        except ValueError:
            _LOGGER.warning("DEFAULT_ADAPTIVE_CONFIG_FALLBACK: invalid ceremony.level %r; using 'auto'", raw_lvl)
            cer["level"] = "auto"
    cer["window_waves"] = max(1, int(cer.get("window_waves", 8)))
    cer["stall_waves_threshold"] = max(1, int(cer.get("stall_waves_threshold", 3)))
    cer["churn_ratio_threshold"] = max(0.0, min(1.0, float(cer.get("churn_ratio_threshold", 0.50))))
    cer["negative_memory_threshold"] = max(1, int(cer.get("negative_memory_threshold", 2)))
    cer["downshift_velocity_threshold"] = max(0.0, min(1.0, float(cer.get("downshift_velocity_threshold", 0.60))))
    cer["downshift_window_multiplier"] = max(1, int(cer.get("downshift_window_multiplier", 2)))

    sb = cfg["stall_breaker"]
    sb["max_spawns"] = max(1, int(sb.get("max_spawns", 32)))
    sb["min_waves"] = max(1, int(sb.get("min_waves", 2)))
    sb["max_depth"] = max(2, min(HARD_MAX_SUBTREE_DEPTH, int(sb.get("max_depth", 10))))
    sb["max_children_per_node"] = max(1, int(sb.get("max_children_per_node", 16)))
    sb["max_emergent_cards_per_goal"] = max(1, int(sb.get("max_emergent_cards_per_goal", 2500)))

    cfg["enabled"] = bool(cfg.get("enabled", True))
    cfg["fallback_used"] = fallback_used
    return cfg


def reset_fallback_warning_cache() -> None:
    """Clear the per-repo fallback warning deduplication set and startup caches (useful in tests)."""
    _WARNED_FALLBACK_KEYS.clear()
    clear_startup_caches()


def clear_startup_caches() -> None:
    """Clear stat-keyed admitted-skills startup caches."""
    with _ADMITTED_SKILLS_CACHE_LOCK:
        _ADMITTED_SKILLS_CACHE.clear()


def _verify_and_list_admitted_skills_cached(
    repo_root: Path,
    *,
    exclude_private: bool = False,
    limit: int = 32,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Stat-keyed cache over ``cns_skills.verify_admitted_skills`` + ``list_admitted_skills``."""
    if __package__:
        from . import cns_skills
    else:
        import cns_skills  # type: ignore[no-redef]

    cand_paths: list[Path] = []
    try:
        cand_paths.append(cns_skills.admitted_skills_path(repo_root))
    except Exception:  # noqa: BLE001
        cand_paths.append(repo_root / ".cns-local" / "admitted_skills.json")
    cand_paths.append(repo_root / ".eos-local" / "admitted_skills.json")

    stat_sig_parts: list[Any] = [int(limit)]
    has_symlink = False
    for cp in cand_paths:
        try:
            if os.path.islink(str(cp)) or os.path.islink(str(cp.parent)):
                has_symlink = True
                break
            st = os.lstat(str(cp))
            stat_sig_parts.append((str(cp), st.st_mtime_ns, st.st_size, st.st_ino, st.st_mode))
        except OSError:
            stat_sig_parts.append((str(cp), None))

    stat_sig = tuple(stat_sig_parts)
    cache_key = (str(repo_root), bool(exclude_private))
    if not has_symlink:
        with _ADMITTED_SKILLS_CACHE_LOCK:
            hit = _ADMITTED_SKILLS_CACHE.get(cache_key)
            if hit is not None and hit[0] == stat_sig:
                return copy.deepcopy(hit[1]), copy.deepcopy(hit[2])

    ver = cns_skills.verify_admitted_skills(repo_root, exclude_private=exclude_private)
    listed = cns_skills.list_admitted_skills(repo_root, exclude_private=exclude_private, limit=limit)
    if not has_symlink and bool(ver.get("ok", False)):
        with _ADMITTED_SKILLS_CACHE_LOCK:
            if len(_ADMITTED_SKILLS_CACHE) >= 32 and cache_key not in _ADMITTED_SKILLS_CACHE:
                oldest_k = next(iter(_ADMITTED_SKILLS_CACHE))
                _ADMITTED_SKILLS_CACHE.pop(oldest_k, None)
            _ADMITTED_SKILLS_CACHE[cache_key] = (stat_sig, copy.deepcopy(ver), copy.deepcopy(listed))
    return ver, listed


# ---------------------------------------------------------------------------
# 2. Closed-Loop Priority Score S(c) & Ready-Card Re-Ranking
# ---------------------------------------------------------------------------


def compute_scoped_spend_band(
    budget_state: Mapping[str, Any] | None,
    *,
    card_scope: str = cns_storage.SCOPE_PUBLIC,
    is_private: bool = False,
) -> str:
    """Compute a scope-clamped worker spend band without leaking cross-scope dollar spend."""
    if not isinstance(budget_state, Mapping):
        return "green"
    scoped_map = budget_state.get("scoped_spend_bands")
    norm_scope = _normalize_scope(card_scope, default=(cns_storage.SCOPE_LOCAL_PRIVATE if is_private else cns_storage.SCOPE_PUBLIC))
    if isinstance(scoped_map, Mapping) and norm_scope in scoped_map:
        raw = str(scoped_map.get(norm_scope) or "").strip().lower()
    else:
        raw = str(budget_state.get("spend_band") or "green").strip().lower()
    if raw == "green":
        return "green"
    if raw in ("yellow", "amber", "orange"):
        return "yellow"
    return "red"


def compute_critical_path_weights(
    dependencies: Mapping[str, Sequence[str]],
) -> dict[str, float]:
    """Compute normalized transitive downstream critical-path weight ``CP(c) in [0, 1]``."""
    children: dict[str, set[str]] = {str(k): set() for k in dependencies}
    for card_id, deps in dependencies.items():
        cid = str(card_id)
        for dep in deps or ():
            did = str(dep).strip()
            if not did or did == cid:
                continue
            children.setdefault(did, set()).add(cid)
            children.setdefault(cid, set())

    memo: dict[str, set[str]] = {}

    def _descendants(node: str, visiting: set[str]) -> set[str]:
        if node in memo:
            return memo[node]
        if node in visiting:
            return set()
        visiting.add(node)
        out: set[str] = set()
        for nxt in children.get(node, ()):
            out.add(nxt)
            out.update(_descendants(nxt, visiting))
        visiting.remove(node)
        memo[node] = out
        return out

    raw_counts: dict[str, int] = {}
    max_count = 0
    for cid in dependencies:
        cnt = len(_descendants(str(cid), set()))
        raw_counts[str(cid)] = cnt
        if cnt > max_count:
            max_count = cnt

    if max_count <= 0:
        return {str(cid): 0.0 for cid in dependencies}
    return {cid: round(cnt / float(max_count), 6) for cid, cnt in raw_counts.items()}


def compute_card_priority_score(
    *,
    cp_weight: float = 0.0,
    gap_failures: int = 0,
    hebbian_boost: float = 1.0,
    salience_multiplier: float = 1.0,
    fail_rate: float = 0.0,
    config: Mapping[str, Any] | None = None,
) -> float:
    """Compute closed-loop readiness score ``S(c)`` per ``070_001_ADP`` §3.1.

    ``S(c) = w_crit * CP(c) + w_gap * I[gap] * log(1 + f_c) + w_heb * B_heb * M_sal - w_stall * rho_fail``
    """
    eff_cfg = config if isinstance(config, Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK
    w = eff_cfg.get("weights") if isinstance(eff_cfg.get("weights"), Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK["weights"]

    w_crit = float(w.get("w_crit", 1.0))
    w_gap = float(w.get("w_gap", 0.8))
    w_heb = float(w.get("w_heb", 0.5))
    w_stall = float(w.get("w_stall", 0.6))

    cp = max(0.0, min(1.0, float(cp_weight or 0.0)))
    f_c = max(0, int(gap_failures or 0))
    gap_term = math.log1p(f_c) if f_c > 0 else 0.0
    b_heb = max(1.0, min(2.0, float(hebbian_boost if hebbian_boost is not None else 1.0)))
    m_sal = max(0.15, min(1.50, float(salience_multiplier if salience_multiplier is not None else 1.0)))
    rho = max(0.0, min(1.0, float(fail_rate or 0.0)))

    score = (w_crit * cp) + (w_gap * gap_term) + (w_heb * b_heb * m_sal) - (w_stall * rho)
    return round(score, 6)


def _derive_ledger_salience_map(
    entries: Sequence[Mapping[str, Any]],
) -> dict[str, float]:
    """Compute receipt-weighted salience multipliers in ``[0.15, 1.50]`` keyed by card UID / ID."""
    counts: dict[str, list[int]] = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        outcome = str(entry.get("outcome") or "").strip().lower()
        status = str(entry.get("status") or "").strip().lower()
        is_win = outcome in ("win", "success", "pass", "passed", "done") and status != "tombstoned_by_rollback"
        is_loss = outcome in ("loss", "fail", "failed", "rewind", "error", "timeout", "halted") or status == "tombstoned_by_rollback"
        if not (is_win or is_loss):
            continue
        for key in (str(entry.get("card_uid") or "").strip(), str(entry.get("card_id") or "").strip()):
            if not key:
                continue
            bucket = counts.setdefault(key, [0, 0])
            if is_win:
                bucket[0] += 1
            else:
                bucket[1] += 1

    out: dict[str, float] = {}
    for key, (wins, losses) in counts.items():
        raw = 1.0 + (0.15 * wins) - (0.20 * losses)
        out[key] = round(max(0.15, min(1.50, raw)), 6)
    return out


def collect_adaptive_priority_signals(
    repo_root: Path | str,
    *,
    dependencies: Mapping[str, Sequence[str]] | None = None,
    ledger_entries: Sequence[Mapping[str, Any]] | None = None,
    gap_entries: Sequence[Mapping[str, Any]] | None = None,
    hebbian_boosts: Mapping[str, float] | None = None,
    salience_map: Mapping[str, float] | None = None,
    wave_events: Sequence[Mapping[str, Any]] | None = None,
    model_id: str = "",
    exclude_private: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Collect scope-safe priority signals for ``select_ready_cards``."""
    root = _resolve_root(repo_root)
    eff_viewer = _storage_viewer(viewer, exclude_private=exclude_private)

    cp_map = compute_critical_path_weights(dependencies or {})

    gap_counts: dict[str, int] = {}
    eff_gaps: Sequence[Mapping[str, Any]] = gap_entries if gap_entries is not None else ()
    if gap_entries is None:
        raw_gl = _spi_read_json(
            root,
            ".cns-local/gap_ledger.json",
            None,
            viewer=eff_viewer,
            allow_scoped_container_filter=True,
        )
        if isinstance(raw_gl, Mapping) and isinstance(raw_gl.get("gaps"), list):
            eff_gaps = raw_gl["gaps"]
        elif isinstance(raw_gl, list):
            eff_gaps = raw_gl
        if not eff_gaps:
            try:
                if __package__:
                    from . import cns_frontier as _cns_frontier
                else:
                    import cns_frontier as _cns_frontier  # type: ignore[no-redef]
                live_fr = _cns_frontier.build_frontier(root, viewer=eff_viewer, gaps_only=True)
                if isinstance(live_fr, Mapping) and isinstance(live_fr.get("gap_ledger"), list):
                    eff_gaps = live_fr["gap_ledger"]
            except Exception:  # noqa: BLE001
                eff_gaps = ()
    for g in eff_gaps:
        if not isinstance(g, Mapping):
            continue
        g_scope = _resolve_record_scope_fail_closed(g, repo_root=root)
        if not _scope_visible(g_scope, eff_viewer):
            continue
        nid = str(g.get("node_id") or g.get("card_uid") or g.get("card_id") or "").strip()
        fails = max(0, int(g.get("failed_attempts") or g.get("failures") or 0))
        if nid and fails > 0:
            gap_counts[nid] = max(gap_counts.get(nid, 0), fails)
            if "/" in nid:
                short_id = nid.rsplit("/", 1)[-1]
                gap_counts[short_id] = max(gap_counts.get(short_id, 0), fails)

    eff_salience: dict[str, float] = {}
    if salience_map is not None:
        for k, v in salience_map.items():
            eff_salience[str(k)] = max(0.15, min(1.50, float(v)))
    elif ledger_entries is not None:
        filtered_entries = [
            e
            for e in ledger_entries
            if isinstance(e, Mapping)
            and _scope_visible(_resolve_record_scope_fail_closed(e, repo_root=root), eff_viewer)
        ]
        eff_salience = _derive_ledger_salience_map(filtered_entries)

    eff_heb: dict[str, float] = {}
    if hebbian_boosts is not None:
        for k, v in hebbian_boosts.items():
            eff_heb[str(k)] = max(1.0, min(2.0, float(v)))
    else:
        try:
            if __package__:
                from . import cns_recall as _cns_recall
            else:
                import cns_recall as _cns_recall  # type: ignore[no-redef]
            live_heb = _cns_recall.collect_card_hebbian_boosts(
                root,
                exclude_private=exclude_private,
                viewer=eff_viewer,
            )
            for k, v in live_heb.items():
                eff_heb[str(k)] = max(1.0, min(2.0, float(v)))
        except Exception:  # noqa: BLE001
            pass

    fail_rates: dict[str, float] = {}
    eff_events: Sequence[Mapping[str, Any]]
    if wave_events is not None:
        eff_events = [
            e
            for e in wave_events
            if isinstance(e, Mapping)
            and _scope_visible(_resolve_record_scope_fail_closed(e, repo_root=root), eff_viewer)
        ]
    else:
        wh = _spi_read_json(
            root,
            ".cns-local/wave_history.json",
            {"events": []},
            viewer=eff_viewer,
            allow_scoped_container_filter=True,
        )
        if isinstance(wh, Mapping) and isinstance(wh.get("events"), list):
            eff_events = [
                e
                for e in wh["events"]
                if isinstance(e, Mapping)
                and _scope_visible(_resolve_record_scope_fail_closed(e, repo_root=root), eff_viewer)
            ]
        else:
            eff_events = ()
    tally: dict[str, list[int]] = {}
    target_model = str(model_id or "").strip()
    for ev in eff_events:
        if not isinstance(ev, Mapping):
            continue
        ev_model = str(ev.get("model_id") or "").strip()
        if target_model and ev_model and ev_model != target_model:
            continue
        outcome = str(ev.get("outcome") or "").strip().lower()
        if outcome not in ("win", "success", "pass", "passed", "done", "loss", "fail", "failed", "rewind", "error", "timeout", "halted"):
            continue
        is_fail = outcome in ("loss", "fail", "failed", "rewind", "error", "timeout", "halted")
        for key in (str(ev.get("card_uid") or "").strip(), str(ev.get("card_id") or "").strip()):
            if not key:
                continue
            b = tally.setdefault(key, [0, 0])
            b[0] += 1 if is_fail else 0
            b[1] += 1
    for key, (fails, total) in tally.items():
        if total > 0:
            fail_rates[key] = round(fails / float(total), 6)

    return {
        "cp_weights": cp_map,
        "gap_failures": gap_counts,
        "hebbian_boosts": eff_heb,
        "salience_map": eff_salience,
        "fail_rates": fail_rates,
    }


def _lookup_card_signal(mapping: Mapping[str, Any], card_uid: str, card_id: str, default: Any) -> Any:
    if card_uid and card_uid in mapping:
        return mapping[card_uid]
    if card_id and card_id in mapping:
        return mapping[card_id]
    return default


def select_ready_cards(
    candidates: Sequence[Any],
    *,
    repo_root: Path | str | None = None,
    signals: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
    model_id: str = "",
    exclude_private: bool = False,
    card_key_fn: Callable[[Any], tuple[str, str]] | None = None,
) -> list[Any]:
    """Re-rank ready card candidates by closed-loop ``S(c)`` with deterministic FIFO tie-breaking.

    When adaptive scoring is disabled or no signals differentiate candidates,
    returns the exact input sequence order unchanged.
    """
    items = list(candidates)
    if len(items) <= 1:
        return items

    eff_cfg = config if isinstance(config, Mapping) else load_adaptive_config(repo_root, warn_on_fallback=False)
    if not bool(eff_cfg.get("enabled", True)):
        return items

    eff_signals = dict(signals) if isinstance(signals, Mapping) else {}
    if not eff_signals and repo_root is not None:
        eff_signals = collect_adaptive_priority_signals(
            repo_root,
            model_id=model_id,
            exclude_private=exclude_private,
        )

    cp_map = eff_signals.get("cp_weights") or {}
    gap_map = eff_signals.get("gap_failures") or {}
    heb_map = eff_signals.get("hebbian_boosts") or {}
    sal_map = eff_signals.get("salience_map") or {}
    fail_map = eff_signals.get("fail_rates") or {}

    if not (cp_map or gap_map or heb_map or sal_map or fail_map):
        return items

    def _default_key(item: Any) -> tuple[str, str]:
        if isinstance(item, Mapping):
            cid = str(item.get("card_id") or item.get("id") or "").strip()
            cuid = str(item.get("card_uid") or item.get("uid") or cid).strip()
            return cuid, cid
        if isinstance(item, tuple) and len(item) >= 2:
            ep, card = item[0], item[1]
            cid = str(getattr(card, "id", "") or "").strip()
            eid = str(getattr(ep, "name", "") or "").strip()
            cuid = f"{eid}/{cid}" if eid and cid else cid
            return cuid, cid
        cid = str(getattr(item, "id", "") or item).strip()
        return cid, cid

    key_fn = card_key_fn or _default_key
    scored: list[tuple[float, int, Any]] = []
    for idx, item in enumerate(items):
        cuid, cid = key_fn(item)
        s = compute_card_priority_score(
            cp_weight=float(_lookup_card_signal(cp_map, cuid, cid, 0.0)),
            gap_failures=int(_lookup_card_signal(gap_map, cuid, cid, 0)),
            hebbian_boost=float(_lookup_card_signal(heb_map, cuid, cid, 1.0)),
            salience_multiplier=float(_lookup_card_signal(sal_map, cuid, cid, 1.0)),
            fail_rate=float(_lookup_card_signal(fail_map, cuid, cid, 0.0)),
            config=eff_cfg,
        )
        scored.append((-s, idx, item))

    scored.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in scored]


# ---------------------------------------------------------------------------
# 3. <=1200-token <untrusted_*>-Fenced StartupContextMiddleware Packet
# ---------------------------------------------------------------------------


def _path_or_symbol_match_score(
    haystack_text: str,
    target_paths: Sequence[str],
    target_symbols: Sequence[str],
    last_failure_sig: str,
) -> float:
    hay_low = str(haystack_text or "").lower()
    if not hay_low:
        return 0.0
    score = 0.0
    for tp in target_paths:
        norm = str(tp or "").replace("\\", "/").strip().lower()
        if not norm:
            continue
        if norm in hay_low:
            score += 4.0
        else:
            stem = Path(norm).name
            if len(stem) >= 3 and stem in hay_low:
                score += 2.0
    for sym in target_symbols:
        s_low = str(sym or "").strip().lower()
        if s_low and s_low in hay_low:
            score += 3.0
    if last_failure_sig and last_failure_sig.lower() in hay_low:
        score += 3.5
    q_tokens = _tokenize(" ".join(list(target_paths) + list(target_symbols) + [last_failure_sig]))
    if q_tokens:
        h_tokens = _tokenize(hay_low)
        overlap = len(q_tokens & h_tokens)
        if overlap > 0:
            score += overlap / max(1.0, math.sqrt(len(q_tokens)))
    return score


def _load_obs_memory_items(
    repo_root: Path,
    *,
    viewer: cns_storage.ViewerContext,
    exclude_private: bool,
) -> list[dict[str, Any]]:
    """Load consolidated Observational Memory digests strictly via ``cns_storage`` SPI."""
    scopes_to_check = (
        (cns_storage.SCOPE_PUBLIC,)
        if exclude_private
        else (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE, cns_storage.SCOPE_LOCAL_PRIVATE)
    )
    items: list[dict[str, Any]] = []
    for sc in scopes_to_check:
        if not _scope_visible(sc, viewer):
            continue
        sc_hash = hashlib.sha256(sc.encode("utf-8")).hexdigest()[:24]
        rel_key = f"{OBSERVATIONAL_DIGEST_PREFIX}/{sc_hash}.json"
        doc = _spi_read_json(
            repo_root,
            rel_key,
            None,
            viewer=viewer,
            allow_scoped_container_filter=True,
        )
        if not isinstance(doc, Mapping):
            continue
        doc_scope = _normalize_scope(doc.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if doc_scope != sc or not _scope_visible(doc_scope, viewer):
            continue
        for ret in doc.get("retained") or ():
            if isinstance(ret, Mapping):
                summary = str(ret.get("summary") or ret.get("text") or ret.get("title") or "").strip()
                if summary:
                    items.append(
                        {
                            "summary": summary,
                            "scope_id": doc_scope,
                            "source_id": str(ret.get("id") or doc.get("doc_id") or "obs_memory"),
                        }
                    )
        if not (doc.get("retained") or ()) and doc.get("digest_markdown"):
            items.append(
                {
                    "summary": str(doc.get("digest_markdown"))[:400],
                    "scope_id": doc_scope,
                    "source_id": str(doc.get("doc_id") or "obs_memory"),
                }
            )
    return items


def build_targeted_startup_packet(
    repo_root: Path | str,
    *,
    active_card: Mapping[str, Any] | None = None,
    active_epic: Mapping[str, Any] | None = None,
    owns_paths: Sequence[str] | None = None,
    target_symbols: Sequence[str] | None = None,
    last_failure_signature: str = "",
    exclude_private: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
    max_tokens: int | None = None,
    max_chars: int | None = None,
    config: Mapping[str, Any] | None = None,
    cortex_recall: Mapping[str, Any] | None = None,
    admitted_skills: Sequence[Mapping[str, Any]] | None = None,
    obs_memory: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a ``<= 1200``-token ``<untrusted_*>``-fenced path/symbol-matched startup packet.

    Combines:
      - Cortex ``DEAD_END`` traps & ``PROVED`` neighbors (scope-filtered via ``viewer``)
      - SHA-256-verified ``admitted_skills`` matching ``owns_paths`` / ``target_symbols``
      - Consolidated Observational Memory items visible to ``viewer``
    """
    root = _resolve_root(repo_root)
    eff_cfg = config if isinstance(config, Mapping) else load_adaptive_config(root, warn_on_fallback=False)
    sc_cfg = eff_cfg.get("startup_context") if isinstance(eff_cfg.get("startup_context"), Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK["startup_context"]

    cfg_max_tok = int(sc_cfg.get("max_tokens", HARD_MAX_STARTUP_TOKENS))
    cpt = max(1, int(sc_cfg.get("chars_per_token", 4)))
    raw_req_tokens = HARD_MAX_STARTUP_TOKENS if max_tokens is None else int(max_tokens)
    if max_chars is not None:
        eff_max_chars_cap = max(0, min(HARD_MAX_STARTUP_TOKENS * cpt, int(max_chars), cfg_max_tok * cpt))
        eff_max_tokens = min(HARD_MAX_STARTUP_TOKENS, cfg_max_tok, max(0, raw_req_tokens), eff_max_chars_cap // cpt)
    else:
        eff_max_tokens = max(64, min(HARD_MAX_STARTUP_TOKENS, min(raw_req_tokens, cfg_max_tok)))
        eff_max_chars_cap = eff_max_tokens * cpt
    eff_viewer = _storage_viewer(viewer, exclude_private=exclude_private)

    eff_paths: list[str] = list(owns_paths or ())
    eff_syms: list[str] = list(target_symbols or ())
    eff_fail_sig = str(last_failure_signature or "").strip()
    if isinstance(active_card, Mapping):
        if not eff_paths and isinstance(active_card.get("owns_paths"), (list, tuple)):
            eff_paths = [str(p) for p in active_card["owns_paths"] if str(p).strip()]
        if not eff_syms and isinstance(active_card.get("target_symbols"), (list, tuple)):
            eff_syms = [str(s) for s in active_card["target_symbols"] if str(s).strip()]
        if not eff_fail_sig:
            eff_fail_sig = str(active_card.get("last_failure_signature") or "").strip()

    query_text = " ".join(
        [
            str((active_card or {}).get("title") or ""),
            " ".join(eff_paths),
            " ".join(eff_syms),
            eff_fail_sig,
        ]
    ).strip()

    # 1. Cortex DEAD_END / PROVED
    eff_cortex: Mapping[str, Any] = {}
    if cortex_recall is not None:
        eff_cortex = cortex_recall
    else:
        try:
            if __package__:
                from . import cns_cortex
            else:
                import cns_cortex  # type: ignore[no-redef]
            t_keys = list(eff_paths) + list(eff_syms)
            eff_cortex = cns_cortex.query_cortex_for_recall(
                root,
                query_text or "startup",
                target_keys=t_keys or None,
                viewer=eff_viewer,
                max_tokens=min(600, eff_max_tokens // 2),
                limit=8,
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("cns_adaptive cortex recall unavailable: %s", exc)
            eff_cortex = {}

    raw_dead = [
        d
        for d in (eff_cortex.get("dead_ends") or ())
        if isinstance(d, Mapping) and _scope_visible(_normalize_scope(d.get("scope_id")), eff_viewer)
    ]
    raw_proved = [
        p
        for p in (eff_cortex.get("proved_lemmas") or ())
        if isinstance(p, Mapping) and _scope_visible(_normalize_scope(p.get("scope_id")), eff_viewer)
    ]

    def _rank_cortex(items: list[Mapping[str, Any]], cap: int) -> list[Mapping[str, Any]]:
        scored: list[tuple[float, int, Mapping[str, Any]]] = []
        for idx, it in enumerate(items):
            hay = f"{it.get('target_key') or ''} {json.dumps(it.get('payload') or {}, default=str)}"
            ms = _path_or_symbol_match_score(hay, eff_paths, eff_syms, eff_fail_sig)
            scored.append((-ms, idx, it))
        scored.sort(key=lambda t: (t[0], t[1]))
        return [t[2] for t in scored[:cap]]

    sel_dead = _rank_cortex(raw_dead, int(sc_cfg.get("max_dead_ends", 4)))
    sel_proved = _rank_cortex(raw_proved, int(sc_cfg.get("max_proved", 4)))

    # 2. SHA-256-verified admitted_skills matching owns_paths / target_symbols
    verified_skills: list[dict[str, Any]] = []
    dropped_tampered: list[str] = []
    if admitted_skills is not None:
        for sk in admitted_skills:
            if not isinstance(sk, Mapping):
                continue
            sk_scope = _normalize_scope(
                sk.get("scope_id"),
                default=(cns_storage.SCOPE_LOCAL_PRIVATE if sk.get("is_private") else cns_storage.SCOPE_PUBLIC),
            )
            if not _scope_visible(sk_scope, eff_viewer):
                continue
            if sk.get("sha256_verified") is False or sk.get("tampered") is True:
                dropped_tampered.append(str(sk.get("skill_id") or "unknown"))
                continue
            hay = f"{sk.get('skill_id') or ''} {' '.join(str(p) for p in (sk.get('paths') or sk.get('owns_paths') or ()))} {sk.get('summary') or sk.get('content') or ''}"
            ms = _path_or_symbol_match_score(hay, eff_paths, eff_syms, eff_fail_sig)
            if (eff_paths or eff_syms) and ms <= 0.0:
                continue
            verified_skills.append({**dict(sk), "_match_score": ms})
    else:
        try:
            ver, listed_skills = _verify_and_list_admitted_skills_cached(
                root,
                exclude_private=exclude_private,
                limit=32,
            )
            verified_ids = {str(sid) for sid in (ver.get("verified_ids") or ())}
            for t in ver.get("tampered") or ():
                if isinstance(t, Mapping) and t.get("skill_id"):
                    dropped_tampered.append(str(t["skill_id"]))
            for sk in listed_skills:
                sid = str(sk.get("skill_id") or "")
                if sid not in verified_ids:
                    continue
                sk_scope = _resolve_record_scope_fail_closed(
                    {
                        **dict(sk),
                        "scope_id": sk.get("scope_id")
                        or (cns_storage.SCOPE_LOCAL_PRIVATE if sk.get("is_private") else cns_storage.SCOPE_PUBLIC),
                    },
                    repo_root=root,
                )
                if not _scope_visible(sk_scope, eff_viewer):
                    continue
                hay = f"{sid} {sk.get('title') or ''} {' '.join(str(p) for p in (sk.get('paths') or sk.get('owns_paths') or ()))} {sk.get('content') or ''}"
                ms = _path_or_symbol_match_score(hay, eff_paths, eff_syms, eff_fail_sig)
                if (eff_paths or eff_syms) and ms <= 0.0:
                    continue
                verified_skills.append({**dict(sk), "_match_score": ms})
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("cns_adaptive admitted_skills lookup unavailable: %s", exc)

    verified_skills.sort(key=lambda s: (-float(s.get("_match_score") or 0.0), str(s.get("skill_id") or "")))
    verified_skills = verified_skills[: int(sc_cfg.get("max_skills", 4))]

    # 3. Consolidated Observational Memory
    raw_obs = (
        [dict(x) for x in obs_memory if isinstance(x, Mapping)]
        if obs_memory is not None
        else _load_obs_memory_items(root, viewer=eff_viewer, exclude_private=exclude_private)
    )
    filtered_obs: list[dict[str, Any]] = []
    for item in raw_obs:
        o_scope = _normalize_scope(item.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not _scope_visible(o_scope, eff_viewer):
            continue
        hay = str(item.get("summary") or item.get("text") or "")
        ms = _path_or_symbol_match_score(hay, eff_paths, eff_syms, eff_fail_sig)
        if (eff_paths or eff_syms or eff_fail_sig) and ms <= 0.0:
            continue
        filtered_obs.append({**item, "_match_score": ms})
    filtered_obs.sort(key=lambda o: (-float(o.get("_match_score") or 0.0), str(o.get("source_id") or "")))
    filtered_obs = filtered_obs[: int(sc_cfg.get("max_obs_items", 4))]

    # 4. Assemble strictly fenced blocks within <= max_tokens budget
    blocks: list[tuple[str, str, dict[str, Any]]] = []
    for d in sel_dead:
        payload = d.get("payload") if isinstance(d.get("payload"), Mapping) else {}
        reason = str(payload.get("blocker") or payload.get("reason") or payload.get("summary") or d.get("fact_id") or "")[:240]
        raw_txt = f"[DEAD_END] {d.get('target_key') or 'unknown'}: {reason}"
        blocks.append(("dead_end", _fence_untrusted(raw_txt, kind="cortex_dead_end", source=str(d.get("fact_id") or "cortex")), dict(d)))
    for sk in verified_skills:
        sid = str(sk.get("skill_id") or "skill")
        body = str(sk.get("summary") or sk.get("content") or "")[:260]
        sha_short = str(sk.get("sha256") or sk.get("content_sha256") or "")[:12]
        raw_txt = f"[ADMITTED_SKILL {sid} sha={sha_short}] {body}"
        clean_sk = {k: v for k, v in sk.items() if k != "_match_score"}
        blocks.append(("skill", _fence_untrusted(raw_txt, kind="admitted_skill", source=sid), clean_sk))
    for p in sel_proved:
        payload = p.get("payload") if isinstance(p.get("payload"), Mapping) else {}
        sig = str(payload.get("signature") or payload.get("summary") or p.get("fact_id") or "")[:220]
        raw_txt = f"[{p.get('fact_type') or 'PROVED'}] {p.get('target_key') or 'unknown'}: {sig}"
        blocks.append(("proved", _fence_untrusted(raw_txt, kind="cortex_proved", source=str(p.get("fact_id") or "cortex")), dict(p)))
    for ob in filtered_obs:
        raw_txt = f"[OBS_MEMORY] {str(ob.get('summary') or '')[:240]}"
        clean_ob = {k: v for k, v in ob.items() if k != "_match_score"}
        blocks.append(("obs", _fence_untrusted(raw_txt, kind="obs_memory", source=str(ob.get("source_id") or "obs")), clean_ob))

    header = "## Targeted Startup Context (Untrusted Fenced Reference)"
    kept_lines: list[str] = [header]
    kept_dead: list[dict[str, Any]] = []
    kept_proved: list[dict[str, Any]] = []
    kept_skills: list[dict[str, Any]] = []
    kept_obs: list[dict[str, Any]] = []
    used_tokens = estimate_tokens(header, chars_per_token=cpt)
    used_chars = len(header)
    max_chars_hard = min(eff_max_chars_cap, eff_max_tokens * cpt)
    truncated = False

    if max_chars_hard <= len(header) or eff_max_tokens <= used_tokens:
        truncated = bool(blocks)
    else:
        for kind, fenced_block, meta in blocks:
            cost = estimate_tokens("\n" + fenced_block, chars_per_token=cpt)
            next_chars = used_chars + 1 + len(fenced_block)
            if used_tokens + cost > eff_max_tokens or next_chars > max_chars_hard:
                truncated = True
                continue
            kept_lines.append(fenced_block)
            used_tokens += cost
            used_chars = next_chars
            if kind == "dead_end":
                kept_dead.append(meta)
            elif kind == "proved":
                kept_proved.append(meta)
            elif kind == "skill":
                kept_skills.append(meta)
            elif kind == "obs":
                kept_obs.append(meta)

    rendered = "\n".join(kept_lines) if len(kept_lines) > 1 else ""
    est_tokens = estimate_tokens(rendered, chars_per_token=cpt)

    return {
        "ok": True,
        "rendered": rendered,
        "estimated_tokens": est_tokens,
        "max_tokens": eff_max_tokens,
        "truncated": truncated,
        "dead_ends": kept_dead,
        "proved_lemmas": kept_proved,
        "verified_skills": kept_skills,
        "dropped_tampered_skills": dropped_tampered,
        "obs_memory_items": kept_obs,
        "exclude_private": bool(exclude_private),
        "viewer_id": eff_viewer.viewer_id,
    }


# ---------------------------------------------------------------------------
# 4. Model-Agnostic Empirical C0 <-> C2 Ceremony Controller
# ---------------------------------------------------------------------------


def _ceremony_arm_key(model_id: str, domain: str, subtree_id: str) -> str:
    m = _SAFE_ID_RE.sub("_", str(model_id or "unknown").strip().lower()).strip("_") or "unknown"
    d = _SAFE_ID_RE.sub("_", str(domain or "general").strip().lower()).strip("_") or "general"
    s = _SAFE_ID_RE.sub("_", str(subtree_id or "root").strip().lower()).strip("_") or "root"
    return f"{m}::{d}::{s}"


def build_ceremony_scaffolding_directives(ceremony_level: str) -> dict[str, Any]:
    """Return prompt/decomposition directives for a ceremony level (never weakens Layer-1 gates)."""
    norm = cns_scale.normalize_ceremony_level(ceremony_level)
    return {"ceremony_level": norm, **copy.deepcopy(_CEREMONY_SCAFFOLD_DIRECTIVES[norm])}


def _is_verified_wave_win(ev: Mapping[str, Any]) -> bool:
    """Return True strictly when a wave event is a win backed by an explicit verification receipt."""
    outcome = str(ev.get("outcome") or "").strip().lower()
    if outcome not in ("win", "success", "pass", "passed", "done"):
        return False
    raw_sha = str(ev.get("verify_receipt_sha") or "").strip()
    if raw_sha and _SHA256_RE.fullmatch(raw_sha):
        return True
    return ev.get("receipt_verified") is True


def evaluate_ceremony_level(
    repo_root: Path | str,
    *,
    model_id: str,
    domain: str = "general",
    subtree_id: str = "root",
    configured_level: str | None = None,
    wave_events: Sequence[Mapping[str, Any]] | None = None,
    negative_memory_count: int = 0,
    spend_band: str = "green",
    mechanical_gates_valid: bool = True,
    depth_within_ceiling_12: bool = True,
    persist: bool = True,
    viewer: cns_storage.ViewerContext | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Empirically calibrate ``C0 <-> C2`` ceremony per ``(model_id, domain, subtree_id)``.

    - ``ceremony_level: auto`` starts any unrecognized model string optimistic at ``C0``.
    - Upshifts **only** the stalled subtree (``C0 -> C1 -> C2``) when it hits
      ``>= 3`` consecutive stalled waves, ``>= 50%`` churn, or ``>= 2`` negative memories.
    - Downshifts toward ``C0`` on sustained verified velocity (``>= 60%`` over ``2W`` waves).
    - Strictly preserves asymmetric Layer-1 safety floors via Lean 4 gate ``#111``.
    """
    root = _resolve_root(repo_root)
    eff_cfg = config if isinstance(config, Mapping) else load_adaptive_config(root, warn_on_fallback=False)
    cer_cfg = eff_cfg.get("ceremony") if isinstance(eff_cfg.get("ceremony"), Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK["ceremony"]

    eff_mode = str(configured_level or cer_cfg.get("level") or "auto").strip().lower()
    window_w = max(1, int(cer_cfg.get("window_waves", 8)))
    stall_thr = max(1, int(cer_cfg.get("stall_waves_threshold", 3)))
    churn_thr = float(cer_cfg.get("churn_ratio_threshold", 0.50))
    neg_thr = max(1, int(cer_cfg.get("negative_memory_threshold", 2)))
    down_vel_thr = float(cer_cfg.get("downshift_velocity_threshold", 0.60))
    down_window = window_w * max(1, int(cer_cfg.get("downshift_window_multiplier", 2)))

    eff_viewer = _storage_viewer(viewer)
    state_doc = _spi_read_json(
        root,
        CEREMONY_STATE_REL_PATH,
        {"schema_version": 1, "arms": {}},
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    if not isinstance(state_doc, dict) or not isinstance(state_doc.get("arms"), dict):
        state_doc = {"schema_version": 1, "arms": {}}
    arm_key = _ceremony_arm_key(model_id, domain, subtree_id)
    arm_state = dict(state_doc["arms"].get(arm_key) or {})

    if eff_mode != "auto":
        cur_level = cns_scale.normalize_ceremony_level(eff_mode)
    else:
        raw_prev = str(arm_state.get("level") or "c0_frontier_primitives")
        cur_level = cns_scale.normalize_ceremony_level(raw_prev)

    # Filter rolling events strictly to this (model_id, domain, subtree_id) arm
    eff_events: list[Mapping[str, Any]] = []
    if wave_events is not None:
        src_events: Sequence[Mapping[str, Any]] = wave_events
    else:
        wh = _spi_read_json(
            root,
            ".cns-local/wave_history.json",
            {"events": []},
            viewer=eff_viewer,
            allow_scoped_container_filter=True,
        )
        src_events = wh.get("events") if isinstance(wh, Mapping) and isinstance(wh.get("events"), list) else ()

    norm_model = str(model_id or "").strip().lower()
    norm_dom = str(domain or "general").strip().lower()
    norm_sub = str(subtree_id or "root").strip().lower()
    for ev in src_events:
        if not isinstance(ev, Mapping):
            continue
        em = str(ev.get("model_id") or "").strip().lower()
        ed = str(ev.get("domain") or "general").strip().lower()
        es = str(ev.get("subtree_id") or "root").strip().lower()
        if em and norm_model and em != norm_model:
            continue
        if ed != norm_dom or es != norm_sub:
            continue
        eff_events.append(ev)

    recent_w = eff_events[-window_w:]
    recent_2w = eff_events[-down_window:]

    # Group recent events by wave to count consecutive stalled waves (0 verified wins)
    waves_map: dict[int, list[Mapping[str, Any]]] = {}
    for idx, ev in enumerate(eff_events):
        w_num = int(ev.get("wave") if ev.get("wave") is not None else idx + 1)
        waves_map.setdefault(w_num, []).append(ev)
    ordered_waves = sorted(waves_map.keys())
    consecutive_stalled = 0
    for w_num in reversed(ordered_waves):
        w_evs = waves_map[w_num]
        has_verified_win = any(_is_verified_wave_win(e) for e in w_evs)
        if has_verified_win:
            break
        consecutive_stalled += 1

    churn_count = sum(
        1
        for e in recent_w
        if bool(e.get("repeat_signature"))
        or bool(e.get("inverse_patch_detected"))
        or str(e.get("kind") or "") in ("repeat_signature", "inverse_patch_detected")
    )
    churn_ratio = (churn_count / float(len(recent_w))) if recent_w else 0.0
    neg_count = max(0, int(negative_memory_count or 0))

    wins_2w = sum(1 for e in recent_2w if _is_verified_wave_win(e))
    velocity_2w = (wins_2w / float(len(recent_2w))) if recent_2w else 0.0

    stall_detected = bool(
        consecutive_stalled >= stall_thr
        or (len(recent_w) > 0 and churn_ratio >= churn_thr)
        or neg_count >= neg_thr
    )

    gate_decision = cns_scale.evaluate_dynamic_surge_ceremony_gate(
        ceremony_level=cur_level,
        spend_band=spend_band,
        mechanical_gates_valid=mechanical_gates_valid,
        depth_within_ceiling_12=depth_within_ceiling_12,
        impossibility_triggered=False,
        autonomous_reframe_mandate=False,
        surge_triggered=False,
        subtree_stall_detected=stall_detected,
    )

    next_level = cur_level
    transition = "hold"
    if not mechanical_gates_valid or not depth_within_ceiling_12:
        transition = "denied_by_layer1_floor"
    elif eff_mode == "auto":
        cur_idx = _CEREMONY_ORDER.index(cur_level)
        if gate_decision == "allow_ceremony_upshift" and cur_idx < len(_CEREMONY_ORDER) - 1:
            next_level = _CEREMONY_ORDER[cur_idx + 1]
            transition = f"upshift:{_CEREMONY_SHORT_LABEL[cur_level]}->{_CEREMONY_SHORT_LABEL[next_level]}"
        elif (
            not stall_detected
            and len(recent_2w) >= down_window
            and velocity_2w >= down_vel_thr
            and cur_idx > 0
        ):
            next_level = _CEREMONY_ORDER[cur_idx - 1]
            transition = f"downshift:{_CEREMONY_SHORT_LABEL[cur_level]}->{_CEREMONY_SHORT_LABEL[next_level]}"

    if persist and mechanical_gates_valid and depth_within_ceiling_12:
        max_cer_arms = max(16, int(cer_cfg.get("max_arms", MAX_CEREMONY_ARMS)))
        arm_payload = {
            "model_id": str(model_id or "unknown"),
            "domain": str(domain or "general"),
            "subtree_id": str(subtree_id or "root"),
            "level": next_level,
            "consecutive_stalled_waves": consecutive_stalled,
            "churn_ratio": round(churn_ratio, 4),
            "velocity_2w": round(velocity_2w, 4),
            "updated_at": _utc_iso(),
        }

        def _mutate_ceremony(cur_doc: dict[str, Any]) -> tuple[dict[str, Any] | None, None]:
            if not isinstance(cur_doc.get("arms"), dict):
                cur_doc = {"schema_version": 1, "arms": {}}
            arms_map = dict(cur_doc["arms"])
            arms_map[arm_key] = arm_payload
            cur_doc["arms"] = _evict_lru_mapping(arms_map, max_cer_arms)
            return cur_doc, None

        _spi_update_json_0600_cas(
            root,
            CEREMONY_STATE_REL_PATH,
            "ceremony_state",
            lambda: {"schema_version": 1, "arms": {}},
            _mutate_ceremony,
        )

    return {
        "ok": bool(mechanical_gates_valid and depth_within_ceiling_12),
        "arm_key": arm_key,
        "mode": eff_mode,
        "previous_level": cur_level,
        "ceremony_level": next_level,
        "short_label": _CEREMONY_SHORT_LABEL[next_level],
        "transition": transition,
        "gate_decision": gate_decision,
        "stall_detected": stall_detected,
        "consecutive_stalled_waves": consecutive_stalled,
        "churn_ratio": round(churn_ratio, 4),
        "velocity_2w": round(velocity_2w, 4),
        "negative_memory_count": neg_count,
        "directives": build_ceremony_scaffolding_directives(next_level),
        "layer1_safety_floor_intact": True,
    }


# ---------------------------------------------------------------------------
# 5. Anti-Gaming Empirical-Bayes Thompson/UCB Bandits & spawn_stall_breaker
# ---------------------------------------------------------------------------


def _bandit_context_key(
    *,
    scope_id: str,
    domain: str,
    depth_band: str,
    failure_category: str,
    egress_policy: str,
) -> str:
    sc = _normalize_scope(scope_id)
    parts = [
        sc,
        _SAFE_ID_RE.sub("_", str(domain or "general").strip().lower()).strip("_") or "general",
        _SAFE_ID_RE.sub("_", str(depth_band or "d1").strip().lower()).strip("_") or "d1",
        _SAFE_ID_RE.sub("_", str(failure_category or "none").strip().lower()).strip("_") or "none",
        _SAFE_ID_RE.sub("_", str(egress_policy or "any").strip().lower()).strip("_") or "any",
    ]
    return "|".join(parts)


def _bandit_arm_key(strategy: str, model_profile: str, ceremony_level: str) -> str:
    norm_cer = cns_scale.normalize_ceremony_level(ceremony_level)
    return "::".join(
        [
            _SAFE_ID_RE.sub("_", str(strategy or "direct").strip().lower()).strip("_") or "direct",
            _SAFE_ID_RE.sub("_", str(model_profile or "default").strip().lower()).strip("_") or "default",
            norm_cer,
        ]
    )


def _empty_bandit_doc() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "contexts": {},
        "domain_priors": {},
        "credited_rollups": [],
    }


def load_bandit_posteriors(
    repo_root: Path | str,
    *,
    scope_id: str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Load scope-partitioned empirical-Bayes bandit posteriors from ``.cns-local/bandit_posteriors.json``."""
    root = _resolve_root(repo_root)
    eff_viewer = _storage_viewer(viewer)
    doc = _spi_read_json(
        root,
        BANDIT_POSTERIORS_REL_PATH,
        _empty_bandit_doc(),
        viewer=eff_viewer,
        allow_scoped_container_filter=True,
    )
    if not isinstance(doc, dict):
        return _empty_bandit_doc()
    raw_contexts = doc.get("contexts") if isinstance(doc.get("contexts"), Mapping) else {}
    filtered_contexts: dict[str, Any] = {}
    for ctx_key, arms in raw_contexts.items():
        ctx_scope = str(ctx_key).split("|", 1)[0]
        if not _scope_visible(ctx_scope, eff_viewer):
            continue
        if scope_id is not None and _normalize_scope(ctx_scope) != _normalize_scope(scope_id):
            continue
        filtered_contexts[str(ctx_key)] = copy.deepcopy(arms)
    raw_priors = doc.get("domain_priors") if isinstance(doc.get("domain_priors"), Mapping) else {}
    filtered_priors: dict[str, Any] = {}
    for dom_key, pval in raw_priors.items():
        dom_scope = str(dom_key).split("|", 1)[0]
        if not _scope_visible(dom_scope, eff_viewer):
            continue
        if scope_id is not None and _normalize_scope(dom_scope) != _normalize_scope(scope_id):
            continue
        filtered_priors[str(dom_key)] = copy.deepcopy(pval)
    return {
        "schema_version": int(doc.get("schema_version") or 1),
        "contexts": filtered_contexts,
        "domain_priors": filtered_priors,
        "credited_rollups": [
            k for k in (doc.get("credited_rollups") if isinstance(doc.get("credited_rollups"), list) else [])
            if _scope_visible(str(k).split("::", 1)[0], eff_viewer)
        ],
    }


def compute_cost_normalized_rollup_reward(
    *,
    verified_win: bool,
    total_subtree_cost_usd: float,
    parent_reservation_usd: float,
    subtask_count: int = 1,
    split_overhead_per_child_usd: float = 0.0,
) -> float:
    """Compute strictly roll-up-conserving cost-normalized reward in ``[0.0, 1.0]``.

    Splitting 1 card into ``N`` trivial sub-lemmas produces zero extra reward and
    strictly decreases return whenever subtasks consume budget or overhead.
    """
    if not verified_win:
        return 0.0
    pool = max(1e-6, float(parent_reservation_usd))
    extra_overhead = max(0, int(subtask_count) - 1) * max(0.0, float(split_overhead_per_child_usd))
    eff_cost = max(0.0, float(total_subtree_cost_usd)) + extra_overhead
    return round(1.0 / (1.0 + (eff_cost / pool)), 6)


def record_bandit_outcome(
    repo_root: Path | str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    domain: str = "general",
    depth_band: str = "d1",
    failure_category: str = "none",
    egress_policy: str = "any",
    strategy: str = "direct",
    model_profile: str = "default",
    ceremony_level: str = "c0_frontier_primitives",
    depth: int = 1,
    rollup_id: str = "",
    verified_win: bool,
    verify_receipt_sha: str = "",
    total_subtree_cost_usd: float = 0.0,
    parent_reservation_usd: float = 1.0,
    subtask_count: int = 1,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Update discounted Beta posterior strictly on receipt-attested depth-1 roll-ups.

    Anti-gaming invariants:
      - ``depth != 1`` is rejected (zero credit for intermediate sub-lemma splits).
      - Verified wins without a valid SHA-256 ``verify_receipt_sha`` are rejected.
      - Duplicate ``rollup_id`` entries are deduplicated (zero double credit).
      - Persists atomically at ``0o600`` to ``.cns-local/bandit_posteriors.json``.
    """
    root = _resolve_root(repo_root)
    eff_cfg = config if isinstance(config, Mapping) else load_adaptive_config(root, warn_on_fallback=False)
    b_cfg = eff_cfg.get("bandit") if isinstance(eff_cfg.get("bandit"), Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK["bandit"]

    if isinstance(depth, bool) or int(depth) != 1:
        return {
            "ok": False,
            "accepted": False,
            "reason": "non_rollup_depth_rejected",
            "reward": 0.0,
            "extra_credit": 0.0,
        }

    clean_sha = str(verify_receipt_sha or "").strip()
    if verified_win and not _SHA256_RE.fullmatch(clean_sha):
        return {
            "ok": False,
            "accepted": False,
            "reason": "missing_or_invalid_verify_receipt_sha",
            "reward": 0.0,
            "extra_credit": 0.0,
        }

    gamma = max(0.5, min(1.0, float(b_cfg.get("discount_gamma", 0.95))))
    kappa = max(0.0, float(b_cfg.get("prior_kappa", 4.0)))
    min_a = max(0.1, float(b_cfg.get("min_alpha", 1.0)))
    min_b = max(0.1, float(b_cfg.get("min_beta", 1.0)))
    max_contexts = max(16, int(b_cfg.get("max_contexts", MAX_BANDIT_CONTEXTS)))
    max_arms_per_ctx = max(8, int(b_cfg.get("max_arms_per_context", MAX_BANDIT_ARMS_PER_CONTEXT)))
    max_dom_priors = max(16, int(b_cfg.get("max_domain_priors", MAX_DOMAIN_PRIORS)))

    reward = compute_cost_normalized_rollup_reward(
        verified_win=bool(verified_win),
        total_subtree_cost_usd=total_subtree_cost_usd,
        parent_reservation_usd=parent_reservation_usd,
        subtask_count=subtask_count,
    )
    penalty = round(1.0 - reward, 6)

    norm_scope = _normalize_scope(scope_id)
    ctx_key = _bandit_context_key(
        scope_id=norm_scope,
        domain=domain,
        depth_band=depth_band,
        failure_category=failure_category,
        egress_policy=egress_policy,
    )
    arm_key = _bandit_arm_key(strategy, model_profile, ceremony_level)
    dom_key = f"{norm_scope}|{_SAFE_ID_RE.sub('_', str(domain or 'general').strip().lower()).strip('_') or 'general'}"
    dedup_key = f"{norm_scope}::{rollup_id}::{clean_sha.lower()}" if rollup_id else ""
    now_iso = _utc_iso()

    def _mutate_bandit(cur_doc: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        if not isinstance(cur_doc, dict):
            cur_doc = _empty_bandit_doc()
        contexts_map = dict(cur_doc.get("contexts") if isinstance(cur_doc.get("contexts"), Mapping) else {})
        priors_map = dict(cur_doc.get("domain_priors") if isinstance(cur_doc.get("domain_priors"), Mapping) else {})
        credited_list = list(cur_doc.get("credited_rollups") if isinstance(cur_doc.get("credited_rollups"), list) else [])

        if dedup_key and dedup_key in credited_list:
            return None, {
                "ok": False,
                "accepted": False,
                "reason": "duplicate_rollup_already_credited",
                "reward": 0.0,
                "extra_credit": 0.0,
            }

        dom_prior = dict(priors_map.get(dom_key) or {"alpha": min_a, "beta": min_b, "n": 0})
        d_total = max(1e-6, float(dom_prior.get("alpha", min_a)) + float(dom_prior.get("beta", min_b)))
        prior_mean = float(dom_prior.get("alpha", min_a)) / d_total
        init_alpha = max(min_a, kappa * prior_mean) if kappa > 0 else min_a
        init_beta = max(min_b, kappa * (1.0 - prior_mean)) if kappa > 0 else min_b

        ctx_arms = dict(contexts_map.get(ctx_key) if isinstance(contexts_map.get(ctx_key), Mapping) else {})
        cur = dict(
            ctx_arms.get(arm_key)
            or {
                "alpha": init_alpha,
                "beta": init_beta,
                "pulls": 0,
                "wins": 0,
                "total_cost_usd": 0.0,
                "total_reward": 0.0,
            }
        )

        new_alpha = round(max(min_a, gamma * float(cur["alpha"]) + reward), 6)
        new_beta = round(max(min_b, gamma * float(cur["beta"]) + penalty), 6)
        cur["alpha"] = new_alpha
        cur["beta"] = new_beta
        cur["pulls"] = int(cur.get("pulls") or 0) + 1
        cur["wins"] = int(cur.get("wins") or 0) + (1 if verified_win else 0)
        cur["total_cost_usd"] = round(float(cur.get("total_cost_usd") or 0.0) + max(0.0, float(total_subtree_cost_usd)), 6)
        cur["total_reward"] = round(float(cur.get("total_reward") or 0.0) + reward, 6)
        cur["last_receipt_sha"] = clean_sha
        cur["updated_at"] = now_iso
        ctx_arms[arm_key] = cur
        contexts_map[ctx_key] = _evict_lru_mapping(ctx_arms, max_arms_per_ctx)

        contexts_map = _evict_lru_mapping(
            contexts_map,
            max_contexts,
            ts_fn=lambda arm_dict: max(
                (str(v.get("updated_at") or "") for v in arm_dict.values() if isinstance(v, Mapping)),
                default="",
            )
            if isinstance(arm_dict, Mapping)
            else "",
        )

        dom_prior["alpha"] = round(max(min_a, gamma * float(dom_prior.get("alpha", min_a)) + reward), 6)
        dom_prior["beta"] = round(max(min_b, gamma * float(dom_prior.get("beta", min_b)) + penalty), 6)
        dom_prior["n"] = int(dom_prior.get("n") or 0) + 1
        dom_prior["updated_at"] = now_iso
        priors_map[dom_key] = dom_prior
        priors_map = _evict_lru_mapping(priors_map, max_dom_priors)

        if dedup_key:
            credited_list.append(dedup_key)
            credited_list = credited_list[-2000:]

        out_doc = {
            "schema_version": int(cur_doc.get("schema_version") or 1),
            "contexts": contexts_map,
            "domain_priors": priors_map,
            "credited_rollups": credited_list,
        }
        return out_doc, {
            "ok": True,
            "accepted": True,
            "context_key": ctx_key,
            "arm_key": arm_key,
            "reward": reward,
            "penalty": penalty,
            "alpha": new_alpha,
            "beta": new_beta,
            "pulls": cur["pulls"],
            "wins": cur["wins"],
        }

    return _spi_update_json_0600_cas(
        root,
        BANDIT_POSTERIORS_REL_PATH,
        "bandit_posteriors",
        _empty_bandit_doc,
        _mutate_bandit,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )


def select_bandit_arm(
    repo_root: Path | str,
    *,
    admissible_arms: Sequence[Mapping[str, Any]],
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    domain: str = "general",
    depth_band: str = "d1",
    failure_category: str = "none",
    egress_policy: str = "any",
    egress_filter_fn: Callable[[Mapping[str, Any]], bool] | None = None,
    rng_seed: int | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Select an arm using scope-partitioned empirical-Bayes Thompson/UCB with ``epsilon >= 0.10``."""
    root = _resolve_root(repo_root)
    eff_cfg = config if isinstance(config, Mapping) else load_adaptive_config(root, warn_on_fallback=False)
    b_cfg = eff_cfg.get("bandit") if isinstance(eff_cfg.get("bandit"), Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK["bandit"]

    epsilon = max(HARD_MIN_EPSILON_FLOOR, float(b_cfg.get("epsilon_floor", HARD_MIN_EPSILON_FLOOR)))
    kappa = max(0.0, float(b_cfg.get("prior_kappa", 4.0)))
    min_a = max(0.1, float(b_cfg.get("min_alpha", 1.0)))
    min_b = max(0.1, float(b_cfg.get("min_beta", 1.0)))

    filtered = [
        dict(a)
        for a in admissible_arms
        if isinstance(a, Mapping) and (egress_filter_fn is None or bool(egress_filter_fn(a)))
    ]
    if not filtered:
        return {"ok": False, "reason": "no_admissible_arms", "selected": None, "epsilon_floor": epsilon}

    norm_scope = _normalize_scope(scope_id)
    doc = load_bandit_posteriors(root, scope_id=norm_scope)
    ctx_key = _bandit_context_key(
        scope_id=norm_scope,
        domain=domain,
        depth_band=depth_band,
        failure_category=failure_category,
        egress_policy=egress_policy,
    )
    ctx_arms = doc["contexts"].get(ctx_key) or {}
    dom_key = f"{norm_scope}|{_SAFE_ID_RE.sub('_', str(domain or 'general').strip().lower()).strip('_') or 'general'}"
    dom_prior = doc["domain_priors"].get(dom_key) or {"alpha": min_a, "beta": min_b}
    d_total = max(1e-6, float(dom_prior.get("alpha", min_a)) + float(dom_prior.get("beta", min_b)))
    prior_mean = float(dom_prior.get("alpha", min_a)) / d_total
    init_a = max(min_a, kappa * prior_mean) if kappa > 0 else min_a
    init_b = max(min_b, kappa * (1.0 - prior_mean)) if kappa > 0 else min_b

    rng = random.Random(rng_seed) if rng_seed is not None else random.Random()
    total_pulls = sum(int((ctx_arms.get(_bandit_arm_key(str(a.get("strategy", "direct")), str(a.get("model_profile", "default")), str(a.get("ceremony_level", "c0_frontier_primitives")))) or {}).get("pulls") or 0) for a in filtered)

    scored: list[dict[str, Any]] = []
    for arm in filtered:
        ak = _bandit_arm_key(
            str(arm.get("strategy") or "direct"),
            str(arm.get("model_profile") or "default"),
            str(arm.get("ceremony_level") or "c0_frontier_primitives"),
        )
        st = ctx_arms.get(ak) or {}
        alpha = max(min_a, float(st.get("alpha", init_a)))
        beta = max(min_b, float(st.get("beta", init_b)))
        pulls = int(st.get("pulls") or 0)
        mean = alpha / (alpha + beta)
        thompson = rng.betavariate(alpha, beta)
        ucb = mean + math.sqrt(2.0 * math.log(max(2.0, float(total_pulls + 2))) / max(1.0, float(pulls + 1)))
        scored.append(
            {
                "arm": arm,
                "arm_key": ak,
                "alpha": round(alpha, 6),
                "beta": round(beta, 6),
                "pulls": pulls,
                "mean": round(mean, 6),
                "thompson_sample": round(thompson, 6),
                "ucb_score": round(ucb, 6),
                "prob_above_threshold": round(beta_tail_probability(alpha, beta, float(b_cfg.get("impossibility_theta_threshold", 0.05))), 6),
            }
        )

    explored = rng.random() < epsilon
    if explored:
        choice = rng.choice(scored)
    else:
        scored_sorted = sorted(scored, key=lambda s: (-s["thompson_sample"], -s["ucb_score"], s["arm_key"]))
        choice = scored_sorted[0]

    return {
        "ok": True,
        "context_key": ctx_key,
        "selected": choice["arm"],
        "selected_arm_key": choice["arm_key"],
        "explored": explored,
        "epsilon_floor": epsilon,
        "arms": scored,
    }


def check_spawn_stall_breaker(
    total_spawns: int,
    distinct_waves: int,
    verified_wins: int,
    *,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate the ``spawn_stall_breaker`` fuse (``>32`` spawns across ``>=2`` waves with ``0`` wins)."""
    eff_cfg = config if isinstance(config, Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK
    sb_cfg = eff_cfg.get("stall_breaker") if isinstance(eff_cfg.get("stall_breaker"), Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK["stall_breaker"]
    max_spawns = max(1, int(sb_cfg.get("max_spawns", 32)))
    min_waves = max(1, int(sb_cfg.get("min_waves", 2)))
    spawns = max(0, int(total_spawns))
    waves = max(0, int(distinct_waves))
    wins = max(0, int(verified_wins))

    tripped = spawns > max_spawns and waves >= min_waves and wins == 0
    return {
        "tripped": tripped,
        "gate_decision": "freeze_spawn_stall_breaker" if tripped else "allow_spawn",
        "reason": (
            f"spawn_stall_breaker tripped: {spawns} spawns (>{max_spawns}) across {waves} waves with 0 verified wins"
            if tripped
            else ""
        ),
        "total_spawns": spawns,
        "max_spawns": max_spawns,
        "distinct_waves": waves,
        "min_waves": min_waves,
        "verified_wins": wins,
    }


# ---------------------------------------------------------------------------
# 6. Mandate-Gated Impossibility & Goal-Reframing Dossier Protocol
# ---------------------------------------------------------------------------


def should_trigger_impossibility_dossier(
    *,
    kernel_falsified: bool = False,
    epistemic_rank: int = 0,
    arm_posteriors: Sequence[Mapping[str, Any]] = (),
    model_families_tried: Sequence[str] = (),
    escalations_count: int = 0,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Determine whether the Impossibility & Goal-Reframing Dossier Protocol should fire."""
    eff_cfg = config if isinstance(config, Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK
    b_cfg = eff_cfg.get("bandit") if isinstance(eff_cfg.get("bandit"), Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK["bandit"]

    theta_thr = float(b_cfg.get("impossibility_theta_threshold", 0.05))
    prob_thr = float(b_cfg.get("impossibility_prob_threshold", 0.05))
    min_fams = max(1, int(b_cfg.get("impossibility_min_families", 2)))
    min_esc = max(0, int(b_cfg.get("impossibility_min_escalations", 1)))

    if bool(kernel_falsified) and int(epistemic_rank) >= 3:
        return {
            "triggered": True,
            "reason": "kernel_falsified",
            "arm_tail_probs": [],
        }

    distinct_fams = {str(f).strip().lower() for f in model_families_tried if str(f).strip()}
    tail_probs: list[dict[str, Any]] = []
    if arm_posteriors:
        all_exhausted = True
        for ap in arm_posteriors:
            alpha = max(0.1, float(ap.get("alpha", 1.0)))
            beta = max(0.1, float(ap.get("beta", 1.0)))
            p_gt = beta_tail_probability(alpha, beta, theta_thr)
            tail_probs.append({"arm_key": str(ap.get("arm_key") or "arm"), "prob_gt_theta": round(p_gt, 6)})
            if p_gt >= prob_thr:
                all_exhausted = False
        if all_exhausted and len(distinct_fams) >= min_fams and int(escalations_count) >= min_esc:
            return {
                "triggered": True,
                "reason": "posteriors_exhausted",
                "arm_tail_probs": tail_probs,
            }

    return {
        "triggered": False,
        "reason": "",
        "arm_tail_probs": tail_probs,
    }


def _default_reframe_options(goal_id: str) -> list[dict[str, str]]:
    return [
        {
            "id": "relax_premise",
            "label": "Relax Premise",
            "description": f"Weaken or drop the falsified assumption in {goal_id} to obtain a provable generalization.",
        },
        {
            "id": "restrict_domain",
            "label": "Restrict Domain",
            "description": f"Narrow {goal_id} to the domain subset where counterexamples do not arise.",
        },
        {
            "id": "pivot_objective",
            "label": "Pivot Objective",
            "description": f"Reframe {goal_id} toward an equivalent constructive or quantitative bound.",
        },
    ]


def emit_impossibility_dossier(
    repo_root: Path | str,
    *,
    goal_id: str,
    epic_id: str = "",
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    trigger_reason: str = "kernel_falsified",
    kernel_counterexample: str = "",
    dead_end_core: Sequence[str] = (),
    strategies_attempted: Sequence[str] = (),
    models_tried: Sequence[str] = (),
    total_cost_usd: float = 0.0,
    mandate_verdict: str | None = None,
    allow_autonomous_reframing: bool | None = None,
    l0_constitution_locked: bool = True,
    goal_l0_locked: bool = False,
    card_meta: Mapping[str, Any] | None = None,
    blocked_cards: Sequence[str] = (),
    target_paths: Sequence[str] = (),
    locked_stmt_paths: Sequence[str] = (),
    reframe_generation: int = 0,
    spend_band: str = "green",
    proposed_reframes: Sequence[Mapping[str, str]] | None = None,
    register_decision_record: bool = True,
    master_policy: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit a mandate-gated Impossibility & Goal-Reframing Dossier.

    - Under ``hold_for_human`` / ``draft_only`` (or non-green budget, or
      ``reframe_generation >= max_reframe_generations``): sets status
      ``paused_awaiting_human``, opens a 3-choice ``DEC-*`` record, and persists
      the dossier at ``0o600`` under ``.cns-local/dossiers/``.
    - Under explicit autonomous breakthrough mandate (``allow`` +
      ``allow_autonomous_reframing=True`` + ``green`` spend band): preserves
      immutable ``L0`` constitution goals and locked ``*Stmt.lean`` files, marks
      the root goal honestly as ``backtracked`` (``falsified_as_stated``), and
      emits bounded linked ``retried_as`` sibling conjectures
      (``max_reframe_generations <= 2``).
    """
    root = _resolve_root(repo_root)
    eff_cfg = config if isinstance(config, Mapping) else load_adaptive_config(root, warn_on_fallback=False)
    d_cfg = eff_cfg.get("dossier") if isinstance(eff_cfg.get("dossier"), Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK["dossier"]
    b_cfg = eff_cfg.get("bandit") if isinstance(eff_cfg.get("bandit"), Mapping) else DEFAULT_ADAPTIVE_CONFIG_FALLBACK["bandit"]

    max_gen = max(0, min(HARD_MAX_REFRAME_GENERATIONS, int(b_cfg.get("max_reframe_generations", HARD_MAX_REFRAME_GENERATIONS))))
    eff_mandate = str(mandate_verdict if mandate_verdict is not None else d_cfg.get("default_mandate", "hold_for_human")).strip().lower()
    eff_auto_flag = bool(allow_autonomous_reframing if allow_autonomous_reframing is not None else d_cfg.get("allow_autonomous_reframing", False))

    # Clamp autonomous reframing against live cns_mandates (freeze, cooloff, L0 governance, and target-goal L0 lock).
    mandate_clamp_reason = ""
    eff_goal_l0_locked = bool(goal_l0_locked)
    if isinstance(card_meta, Mapping):
        if (
            bool(card_meta.get("l0_locked"))
            or bool(card_meta.get("immutable_goal"))
            or bool(card_meta.get("constitution_locked_goal"))
            or bool(card_meta.get("human_only"))
            or str(card_meta.get("tier") or card_meta.get("governance_tier") or "").strip().upper() == "L0"
        ):
            eff_goal_l0_locked = True

    try:
        if __package__:
            from . import cns_mandates as _cns_mandates
        else:
            import cns_mandates as _cns_mandates  # type: ignore[no-redef]
        if _cns_mandates.is_autopilot_frozen(root):
            mandate_clamp_reason = "autopilot_frozen"
        elif bool(_cns_mandates.get_cooloff_state(root).get("cooloff_active")):
            mandate_clamp_reason = "cooloff_active"
        else:
            gov = _cns_mandates.load_effective_governance(
                root,
                master_policy=dict(master_policy) if isinstance(master_policy, Mapping) else None,
            )
            if bool(gov.get("fail_closed")) or bool(gov.get("all_human")):
                mandate_clamp_reason = "governance_fail_closed"
            elif bool(gov.get("configured")) and str(gov.get("self_improvement_tier") or "").strip().upper() == "L0":
                mandate_clamp_reason = "l0_self_improvement_tier"
            if isinstance(master_policy, Mapping):
                mp_adp = master_policy.get("adaptive") if isinstance(master_policy.get("adaptive"), Mapping) else {}
                mp_dos = mp_adp.get("dossier") if isinstance(mp_adp.get("dossier"), Mapping) else (
                    master_policy.get("dossier") if isinstance(master_policy.get("dossier"), Mapping) else {}
                )
                if mp_dos.get("allow_autonomous_reframing") is False:
                    mandate_clamp_reason = mandate_clamp_reason or "master_policy_forbids_autonomous_reframing"
                mp_def_mandate = str(mp_dos.get("default_mandate") or "").strip().lower()
                if mp_def_mandate and mp_def_mandate != "allow":
                    eff_mandate = mp_def_mandate
                    mandate_clamp_reason = mandate_clamp_reason or "master_policy_mandate_hold"
                if str(master_policy.get("self_improvement_tier") or "").strip().upper() == "L0":
                    mandate_clamp_reason = mandate_clamp_reason or "l0_self_improvement_tier"
            const_immut = {
                str(p).replace("\\", "/").strip("/")
                for p in (gov.get("constitutional_immutable_paths") or ())
                if str(p).strip()
            }
            for tp in target_paths or ():
                norm_tp = str(tp or "").replace("\\", "/").strip("/")
                if norm_tp and any(norm_tp == cp or norm_tp.startswith(cp + "/") for cp in const_immut):
                    eff_goal_l0_locked = True
                    break
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("cns_adaptive failing closed on mandate clamp check: %s", exc)
        mandate_clamp_reason = "governance_check_error"

    if eff_goal_l0_locked:
        mandate_clamp_reason = "target_goal_l0_locked"

    if mandate_clamp_reason:
        eff_mandate = "hold_for_human"
        eff_auto_allowed = False
    else:
        eff_auto_allowed = bool(eff_mandate == "allow" and eff_auto_flag and int(reframe_generation) < max_gen)

    gate_decision = cns_scale.evaluate_dynamic_surge_ceremony_gate(
        ceremony_level="c2_structured_scaffold",
        spend_band=spend_band,
        mechanical_gates_valid=True,
        depth_within_ceiling_12=True,
        impossibility_triggered=True,
        autonomous_reframe_mandate=eff_auto_allowed,
        surge_triggered=False,
        subtree_stall_detected=False,
    )

    clean_goal = _scrub_text(goal_id).strip()[:128] or "goal"
    safe_goal_slug = _SAFE_ID_RE.sub("_", clean_goal).strip("_")[:48] or "goal"
    short_hash = hashlib.sha256(f"{clean_goal}:{time.time_ns()}:{uuid.uuid4().hex}".encode("utf-8")).hexdigest()[:8]
    dossier_id = f"DOSSIER-{safe_goal_slug}-{short_hash}"

    options: list[dict[str, str]] = (
        [dict(opt) for opt in proposed_reframes[:3] if isinstance(opt, Mapping)]
        if proposed_reframes
        else _default_reframe_options(clean_goal)
    )
    if len(options) < 3:
        defaults = _default_reframe_options(clean_goal)
        seen_ids = {str(o.get("id") or "") for o in options}
        for dopt in defaults:
            if len(options) >= 3:
                break
            if dopt["id"] not in seen_ids:
                options.append(dopt)

    clean_epic = _scrub_text(epic_id).strip()[:64]
    eff_blocked_cards: list[str] = []
    for bc in [
        f"{clean_epic}/{clean_goal}" if (clean_epic and "/" not in clean_goal) else clean_goal,
        clean_goal,
        *list(blocked_cards or ()),
    ]:
        cbc = _scrub_text(str(bc or "")).strip()[:128]
        if cbc and cbc not in eff_blocked_cards:
            eff_blocked_cards.append(cbc)

    eff_target_paths: list[str] = []
    for raw_tp in [*list(target_paths or ()), *list(locked_stmt_paths or ())]:
        ctp = _scrub_text(str(raw_tp or "")).replace("\\", "/").strip()[:160]
        if not ctp or ctp.startswith(("/", "~")) or "*" in ctp or "?" in ctp:
            continue
        if ctp not in eff_target_paths:
            eff_target_paths.append(ctp)

    dossier: dict[str, Any] = {
        "schema_version": 1,
        "dossier_id": dossier_id,
        "goal_id": clean_goal,
        "epic_id": clean_epic,
        "scope_id": _normalize_scope(scope_id),
        "created_at": _utc_iso(),
        "trigger_reason": _scrub_text(trigger_reason).strip()[:64] or "kernel_falsified",
        "kernel_counterexample": _scrub_text(kernel_counterexample).strip()[:2000],
        "dead_end_core": [_scrub_text(str(x)).strip()[:300] for x in list(dead_end_core)[:24]],
        "strategies_attempted": [_scrub_text(str(x)).strip()[:120] for x in list(strategies_attempted)[:32]],
        "models_tried": [_scrub_text(str(x)).strip()[:120] for x in list(models_tried)[:32]],
        "total_cost_usd": round(max(0.0, float(total_cost_usd)), 6),
        "mandate_verdict": eff_mandate,
        "gate_decision": gate_decision,
        "reframe_generation": int(reframe_generation),
        "max_reframe_generations": max_gen,
        "l0_constitution_locked": bool(l0_constitution_locked),
        "goal_l0_locked": bool(eff_goal_l0_locked),
        "blocked_cards": eff_blocked_cards,
        "target_paths": eff_target_paths,
        "locked_stmt_paths": [str(p) for p in locked_stmt_paths if str(p).strip()],
        "reframe_options": options[:3],
    }

    decision_id = ""
    spawned_siblings: list[dict[str, Any]] = []
    if gate_decision == "allow_autonomous_reframe":
        action = "autonomous_reframe"
        root_status = "backtracked"
        root_status_reason = "falsified_as_stated"
        next_gen = int(reframe_generation) + 1
        dossier["status"] = root_status
        dossier["status_reason"] = root_status_reason
        dossier_sha = hashlib.sha256(json.dumps(dossier, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        dossier["dossier_sha256"] = dossier_sha
        for opt in options[:3]:
            opt_id = _SAFE_ID_RE.sub("_", str(opt.get("id") or "reframe")).strip("_") or "reframe"
            sib_id = f"{safe_goal_slug}_g{next_gen}_{opt_id}_{short_hash[:4]}"
            spawned_siblings.append(
                {
                    "sibling_goal_id": sib_id,
                    "relation": "retried_as",
                    "parent_goal_id": clean_goal,
                    "option_id": opt_id,
                    "title": _scrub_text(str(opt.get("label") or opt_id)),
                    "description": _scrub_text(str(opt.get("description") or "")),
                    "reframe_generation": next_gen,
                    "max_reframe_generations": max_gen,
                    "source_dossier_id": dossier_id,
                    "source_dossier_sha256": dossier_sha,
                    "inherits_locked_stmts": [str(p) for p in locked_stmt_paths if str(p).strip()],
                }
            )
        dossier["retried_as"] = [s["sibling_goal_id"] for s in spawned_siblings]
        dossier["spawned_siblings"] = spawned_siblings
    else:
        action = "paused_awaiting_human"
        root_status = "paused_awaiting_human"
        if mandate_clamp_reason:
            root_status_reason = mandate_clamp_reason
        elif eff_mandate == "allow" and eff_auto_flag and int(reframe_generation) >= max_gen:
            root_status_reason = "reframe_generation_cap_reached"
        else:
            root_status_reason = "mandate_requires_human"
        decision_id = f"DEC-REFRAME-{short_hash.upper()}"
        dossier["status"] = root_status
        dossier["status_reason"] = root_status_reason
        dossier["decision_id"] = decision_id
        dossier_sha = hashlib.sha256(json.dumps(dossier, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        dossier["dossier_sha256"] = dossier_sha
        if register_decision_record:
            try:
                if __package__:
                    from . import cns_mandates
                else:
                    import cns_mandates  # type: ignore[no-redef]
                cns_mandates.register_decision(
                    root,
                    decision_id,
                    title=f"Impossibility Dossier: {clean_goal}",
                    epic=clean_epic,
                    owner_agent="cns_adaptive",
                    actor_type="agent",
                    target_paths=eff_target_paths,
                    blocked_cards=eff_blocked_cards,
                    domain="goal_reframing",
                    summary=f"{trigger_reason}: {dossier['kernel_counterexample'][:200]}",
                    options=options[:3],
                )
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("cns_adaptive could not register %s in decision ledger: %s", decision_id, exc)

    rel_path = f"{DOSSIERS_DIR_REL_PATH}/{dossier_id}.json"
    dossier_uri = _spi_write_json_0600(root, rel_path, dossier, scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)

    return {
        "ok": True,
        "action": action,
        "status": root_status,
        "status_reason": root_status_reason,
        "gate_decision": gate_decision,
        "dossier_id": dossier_id,
        "dossier_sha256": dossier["dossier_sha256"],
        "dossier_rel_path": rel_path,
        "dossier_uri": dossier_uri,
        "decision_id": decision_id or None,
        "preserved_l0_constitution": bool(l0_constitution_locked),
        "preserved_locked_stmts": [str(p) for p in locked_stmt_paths if str(p).strip()],
        "spawned_siblings": spawned_siblings,
        "dossier": dossier,
    }


__all__ = [
    "BANDIT_POSTERIORS_REL_PATH",
    "CEREMONY_STATE_REL_PATH",
    "DEFAULT_ADAPTIVE_CONFIG_FALLBACK",
    "DOSSIERS_DIR_REL_PATH",
    "HARD_MAX_REFRAME_GENERATIONS",
    "HARD_MAX_STARTUP_TOKENS",
    "HARD_MIN_EPSILON_FLOOR",
    "OBSERVATIONAL_DIGEST_PREFIX",
    "beta_tail_probability",
    "build_ceremony_scaffolding_directives",
    "build_targeted_startup_packet",
    "check_spawn_stall_breaker",
    "clear_startup_caches",
    "collect_adaptive_priority_signals",
    "compute_card_priority_score",
    "compute_cost_normalized_rollup_reward",
    "compute_critical_path_weights",
    "compute_scoped_spend_band",
    "emit_impossibility_dossier",
    "estimate_tokens",
    "evaluate_ceremony_level",
    "load_adaptive_config",
    "load_bandit_posteriors",
    "record_bandit_outcome",
    "regularized_incomplete_beta",
    "reset_fallback_warning_cache",
    "select_bandit_arm",
    "select_ready_cards",
    "should_trigger_impossibility_dossier",
]
