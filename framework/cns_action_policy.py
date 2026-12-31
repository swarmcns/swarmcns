"""Declarative Default-Deny Action Policy Gate & Single-Use Cryptographic Approval Tokens.

Pure Python 3.9+ stdlib + PyYAML (with ``cns_yaml_fallback`` fallback).
100% offline: zero network imports, zero ``eval``/``exec``/``subprocess``.

Provides:
  1. Pure finite-domain gate evaluators matching Lean 4 proofs exactly:
     - ``evaluate_action_policy_gate`` (#102 ``ActionPolicyGateMatrix.lean``)
     - ``evaluate_single_use_approval_gate`` (#103 ``SingleUseApprovalGateMatrix.lean``)
  2. Cedar-inspired default-deny ``cns/action_policy.yaml`` loader & evaluator
     (``permit`` / ``forbid`` / ``ask`` over ``actor``, ``profile``, ``tool``,
     ``effect_class``, ``target_resource``, and ``scope_id``).
     - ``forbid`` strictly dominates ``permit``, ``ask``, and approvals.
     - ``ask`` strictly dominates ``permit`` and requires a valid single-use token.
     - Unmatched actions fail closed to ``deny_default`` when policy is present.
     - Zero overhead and ``allow`` when ``cns/action_policy.yaml`` is absent
       (unless a plugin hook or constitutional/escape gate denies).
  3. Single-use cryptographic approval tokens stored in ``0o600``
     ``.cns-local/action_approvals.json`` (gitignored), bound to exact canonical
     ``args_sha256`` + full envelope ``binding_sha256`` + short TTL (default 5 min,
     max 30 min), with atomic exclusive ``flock`` consume-once semantics.
     Raw bearer tokens are returned ONCE on approval; only SHA-256 hashes are stored.
  4. Storage/Plugin SPI helper (``authorize_plugin_action``) consuming
     ``cns_extensions.run_action_policy_hooks`` so external ``swarmcns.plugins``
     storage/auth plugins can gate privileged actions under the same policy.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

try:
    import yaml
except ModuleNotFoundError:  # pragma: no cover - fallback when PyYAML absent
    try:
        import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_yaml_fallback as yaml  # type: ignore[no-redef]

try:
    from _atomic import acquire_pidlock
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import acquire_pidlock

try:
    import cns_storage
    import cns_storage_git
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_storage  # type: ignore[no-redef]
        from . import cns_storage_git  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - standalone fallback
        cns_storage = None  # type: ignore[assignment]
        cns_storage_git = None  # type: ignore[assignment]

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_config  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - standalone fallback
        cns_config = None  # type: ignore[assignment]

_cns_extensions_cache: Any = False


def _get_cns_extensions() -> Any:
    """Lazily import ``cns_extensions`` so Tier-0 CLI startup stays zero-extension."""
    global _cns_extensions_cache
    if _cns_extensions_cache is not False:
        return _cns_extensions_cache
    try:
        import cns_extensions as _ext_mod
    except ImportError:  # pragma: no cover - package-relative fallback
        try:
            from . import cns_extensions as _ext_mod  # type: ignore[no-redef]
        except ImportError:  # pragma: no cover - standalone fallback
            _ext_mod = None  # type: ignore[assignment]
    _cns_extensions_cache = _ext_mod
    return _ext_mod


# ---------------------------------------------------------------------------
# Constants & Exceptions
# ---------------------------------------------------------------------------

ACTION_POLICY_FILENAME: str = "action_policy.yaml"
ACTION_POLICY_SCHEMA_VERSION: str = "1"
ACTION_APPROVALS_FILENAME: str = "action_approvals.json"
ACTION_APPROVALS_LOCK_FILENAME: str = ".action_approvals.lock"
APPROVAL_TOKEN_ARG_KEY: str = "_approval_token"

DEFAULT_APPROVAL_TTL_SECONDS: int = 300   # 5 minutes
MAX_APPROVAL_TTL_SECONDS: int = 1800      # 30 minutes
MIN_APPROVAL_TTL_SECONDS: int = 10
DEFAULT_PENDING_REQUEST_TTL_SECONDS: int = 3600  # 1 hour window before unapproved request expires

EFFECT_CLASSES: tuple[str, ...] = ("read", "write", "destructive")
POLICY_EFFECTS: tuple[str, ...] = ("permit", "forbid", "ask")

_EFFECT_CLASS_ALIASES: dict[str, str] = {
    "read": "read",
    "write": "write",
    "change": "write",
    "send": "write",
    "spend": "write",
    "external_outbound": "write",
    "mutate": "write",
    "destructive": "destructive",
    "irreversible": "destructive",
    "delete": "destructive",
    "purge": "destructive",
}

ACTION_POLICY_GATE_VERDICTS: tuple[str, ...] = (
    "deny_escape_tool",
    "deny_constitution",
    "deny_forbid",
    "deny_default",
    "ask_human",
    "allow_with_approval",
    "allow",
)

SINGLE_USE_APPROVAL_GATE_VERDICTS: tuple[str, ...] = (
    "deny_missing",
    "deny_untrusted_origin",
    "deny_revoked",
    "deny_args_mismatch",
    "deny_expired",
    "deny_replayed",
    "deny_lock_contention",
    "allow_consume_once",
)

_ALLOWED_POLICY_TOP_KEYS: frozenset[str] = frozenset(
    {"version", "schema_version", "default_effect", "rules", "description", "metadata"}
)
_ALLOWED_RULE_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "effect",
        "actor",
        "actors",
        "profile",
        "profiles",
        "tool",
        "tools",
        "effect_class",
        "effect_classes",
        "target_resource",
        "target_resources",
        "scope",
        "scopes",
        "scope_id",
        "scope_ids",
        "reason",
        "description",
        "when",
    }
)
_ALLOWED_WHEN_KEYS: frozenset[str] = frozenset(
    {
        "actor",
        "actors",
        "profile",
        "profiles",
        "tool",
        "tools",
        "effect_class",
        "effect_classes",
        "target_resource",
        "target_resources",
        "scope",
        "scopes",
        "scope_id",
        "scope_ids",
    }
)

_PROCESS_LOCK = threading.RLock()
_APPROVALS_LOCK_TIMEOUT_SECONDS: float = 10.0
_APPROVALS_LOCK_RETRY_SECONDS: float = 0.005
_SENSITIVE_KEY_MARKERS: tuple[str, ...] = (
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "authorization",
    "bearer",
    "credential",
    "private_key",
)


class ActionPolicyError(PermissionError):
    """Raised when an action policy is invalid or denies an action."""


class ActionApprovalRequiredError(ActionPolicyError):
    """Raised when policy evaluates to ``ask`` and no valid approval token was supplied."""

    def __init__(
        self,
        message: str,
        *,
        request_id: str,
        args_sha256: str,
        tool: str,
        effect_class: str,
        target_resource: str = "",
        scope_id: str = "",
        rule_ids: Sequence[str] = (),
        reason: str = "",
    ) -> None:
        super().__init__(message)
        self.request_id = request_id
        self.args_sha256 = args_sha256
        self.tool = tool
        self.effect_class = effect_class
        self.target_resource = target_resource
        self.scope_id = scope_id
        self.rule_ids = list(rule_ids)
        self.reason = reason


class ActionApprovalError(ActionPolicyError):
    """Raised when an approval token or approval lifecycle operation fails verification."""

    def __init__(self, message: str, *, verdict: str = "deny_missing", request_id: str = "") -> None:
        super().__init__(message)
        self.verdict = verdict
        self.request_id = request_id


# ---------------------------------------------------------------------------
# Pure Finite-Domain Gate Evaluators (Lean 4 #102 & #103 Parity)
# ---------------------------------------------------------------------------


def evaluate_action_policy_gate(
    is_human_only_escape: bool,
    violates_constitution_or_priv: bool,
    policy_present: bool,
    forbid_matched: bool,
    ask_matched: bool,
    permit_matched: bool,
    has_valid_approval: bool,
) -> str:
    """Pure 128-state (2^7) finite-domain decision function for Declarative Action Policy.

    Mirrors ``formal/lean/CnsFormal/ActionPolicyGateMatrix.lean`` (#102) exactly.

    Precedence (fail-closed):
      1. ``is_human_only_escape`` -> ``"deny_escape_tool"``
      2. ``violates_constitution_or_priv`` -> ``"deny_constitution"``
      3. ``not policy_present`` -> ``"allow"`` (zero-overhead default workflow)
      4. ``forbid_matched`` -> ``"deny_forbid"`` (dominates permit, ask, approval)
      5. ``ask_matched`` -> ``"allow_with_approval"`` if ``has_valid_approval`` else ``"ask_human"``
      6. ``permit_matched`` -> ``"allow"``
      7. otherwise -> ``"deny_default"``
    """
    if bool(is_human_only_escape):
        return "deny_escape_tool"
    if bool(violates_constitution_or_priv):
        return "deny_constitution"
    if not bool(policy_present):
        return "allow"
    if bool(forbid_matched):
        return "deny_forbid"
    if bool(ask_matched):
        return "allow_with_approval" if bool(has_valid_approval) else "ask_human"
    if bool(permit_matched):
        return "allow"
    return "deny_default"


def evaluate_single_use_approval_gate(
    token_exists: bool,
    human_origin_verified: bool,
    is_revoked_or_denied: bool,
    args_hash_matched: bool,
    is_unexpired: bool,
    already_consumed: bool,
    atomic_lock_acquired: bool,
) -> str:
    """Pure 128-state (2^7) finite-domain decision function for Single-Use Approval Tokens.

    Mirrors ``formal/lean/CnsFormal/SingleUseApprovalGateMatrix.lean`` (#103) exactly.

    Returns ``"allow_consume_once"`` iff ALL 7 safety preconditions hold simultaneously.
    """
    if not bool(token_exists):
        return "deny_missing"
    if not bool(human_origin_verified):
        return "deny_untrusted_origin"
    if bool(is_revoked_or_denied):
        return "deny_revoked"
    if not bool(args_hash_matched):
        return "deny_args_mismatch"
    if not bool(is_unexpired):
        return "deny_expired"
    if bool(already_consumed):
        return "deny_replayed"
    if not bool(atomic_lock_acquired):
        return "deny_lock_contention"
    return "allow_consume_once"


# ---------------------------------------------------------------------------
# Normalization & Canonical Hashing
# ---------------------------------------------------------------------------


def _now_ts(now: float | None = None) -> float:
    return float(time.time() if now is None else now)


def _iso_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_effect_class(raw: Any) -> str:
    """Normalize an effect class (including MCP aliases) to ``read`` | ``write`` | ``destructive``."""
    clean = str(raw or "").strip().lower()
    if clean in _EFFECT_CLASS_ALIASES:
        return _EFFECT_CLASS_ALIASES[clean]
    if not clean:
        return "write"
    raise ActionPolicyError(
        f"Invalid effect_class {raw!r}; expected one of {', '.join(EFFECT_CLASSES)} "
        f"(or MCP aliases {', '.join(sorted(_EFFECT_CLASS_ALIASES))})."
    )


def _strip_reserved_token_arg(args: Mapping[str, Any] | None) -> dict[str, Any]:
    if not args:
        return {}
    return {str(k): v for k, v in args.items() if str(k) != APPROVAL_TOKEN_ARG_KEY}


def canonical_args_json(args: Mapping[str, Any] | None) -> str:
    """Return canonical deterministic JSON representation of action arguments."""
    cleaned = _strip_reserved_token_arg(args)
    return json.dumps(cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def compute_args_sha256(args: Mapping[str, Any] | None) -> str:
    """Compute SHA-256 hex digest of exact canonical action arguments (excluding ``_approval_token``)."""
    payload = canonical_args_json(args).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def compute_binding_sha256(
    *,
    repo_id: str,
    actor: str,
    profile: str,
    tool: str,
    effect_class: str,
    target_resource: str,
    scope_id: str,
    args_sha256: str,
) -> str:
    """Compute SHA-256 digest binding an approval token to its full action envelope."""
    envelope = {
        "repo_id": str(repo_id or "").strip(),
        "actor": str(actor or "").strip(),
        "profile": str(profile or "").strip(),
        "tool": str(tool or "").strip(),
        "effect_class": normalize_effect_class(effect_class),
        "target_resource": str(target_resource or "").strip(),
        "scope_id": str(scope_id or "").strip(),
        "args_sha256": str(args_sha256 or "").strip().lower(),
    }
    raw = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _redact_args_preview(obj: Any, *, _depth: int = 0) -> Any:
    """Return a bounded, secret-redacted preview of arguments for human review records."""
    if _depth > 4:
        return "<truncated>"
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for k, v in list(obj.items())[:32]:
            ks = str(k)
            if ks == APPROVAL_TOKEN_ARG_KEY:
                continue
            low = ks.lower()
            if any(m in low for m in _SENSITIVE_KEY_MARKERS):
                out[ks] = "<redacted>"
            else:
                out[ks] = _redact_args_preview(v, _depth=_depth + 1)
        return out
    if isinstance(obj, (list, tuple)):
        return [_redact_args_preview(x, _depth=_depth + 1) for x in list(obj)[:20]]
    if isinstance(obj, str) and len(obj) > 256:
        return obj[:253] + "..."
    return obj


def _token_digest(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token).encode("utf-8")).hexdigest()


_CORE_SCOPE_RANK: dict[str, int] = {
    "public": 0,
    "repo_private": 1,
    "local_private": 2,
}


def _resolve_primary_state_root(repo_root: Path | str) -> Path:
    """Resolve primary Git checkout root for shared ``.cns-local/`` state (refusing symlinks)."""
    raw = Path(repo_root).expanduser()
    try:
        if raw.is_symlink():
            raise ActionPolicyError(f"Refusing symlinked repo_root: {raw}")
    except OSError as exc:
        raise ActionPolicyError(f"Unable to inspect repo_root {raw}: {exc}") from exc
    resolved = raw.resolve()
    try:
        if __package__:
            from . import cns_board as _board_mod
        else:  # pragma: no cover
            import cns_board as _board_mod  # type: ignore[no-redef]
        primary = Path(_board_mod.resolve_primary_repo_root(resolved)).expanduser()
        if primary.is_symlink():
            raise ActionPolicyError(f"Refusing symlinked primary repo root: {primary}")
        return primary.resolve()
    except ActionPolicyError:
        raise
    except Exception:  # noqa: BLE001
        return resolved


def _resolve_repo_id(repo_root: Path | str) -> str:
    try:
        return str(_resolve_primary_state_root(repo_root))
    except (ActionPolicyError, OSError):
        try:
            return str(Path(repo_root).expanduser().resolve())
        except OSError:
            return str(repo_root)


def _is_valid_scope_token(raw: Any) -> bool:
    if not isinstance(raw, str):
        return False
    val = raw.strip()
    if not val:
        return False
    if cns_storage is not None and hasattr(cns_storage, "is_valid_scope_id"):
        return bool(cns_storage.is_valid_scope_id(val))
    if val in _CORE_SCOPE_RANK:
        return True
    return any(val.startswith(p) and len(val) > len(p) for p in ("mount:", "tenant:", "stream:"))


def stricter_scope_id(scope_a: Any, scope_b: Any, *, default: str = "local_private") -> str:
    """Fail-closed join returning the stricter scope (or ``local_private`` on conflict)."""
    a = str(scope_a or "").strip()
    b = str(scope_b or "").strip()
    a_ok = _is_valid_scope_token(a)
    b_ok = _is_valid_scope_token(b)
    if not a_ok and not b_ok:
        return default
    if not a_ok:
        return "local_private"
    if not b_ok:
        return "local_private"
    if a == b:
        return a
    if a == "local_private" or b == "local_private":
        return "local_private"
    a_core = a in _CORE_SCOPE_RANK
    b_core = b in _CORE_SCOPE_RANK
    if a_core and b_core:
        return a if _CORE_SCOPE_RANK[a] >= _CORE_SCOPE_RANK[b] else b
    if a_core and not b_core:
        return b
    if b_core and not a_core:
        return a
    return "local_private"


def _scope_from_front_matter(meta: Mapping[str, Any] | None) -> str | None:
    if not isinstance(meta, Mapping):
        return None
    raw_sc = meta.get("scope_id")
    if isinstance(raw_sc, str) and raw_sc.strip() and raw_sc.strip().lower() not in ("null", "none", "~"):
        cand = raw_sc.strip()
        return cand if _is_valid_scope_token(cand) else "local_private"
    if bool(meta.get("local_private")) or bool(meta.get("private")) or bool(meta.get("is_private")):
        return "local_private"
    raw_vis = meta.get("visibility")
    if raw_vis is True:
        return "local_private"
    if isinstance(raw_vis, str) and raw_vis.strip():
        vis = raw_vis.strip().lower()
        if vis in ("private", "local_private", "internal"):
            return "local_private"
        if vis in ("repo_private", "tracked"):
            return "repo_private"
        if vis == "public":
            return "public"
        if _is_valid_scope_token(vis):
            return vis
        return "local_private"
    return None


def _parse_front_matter_lite(path: Path, *, store_root: Path | None = None) -> dict[str, Any]:
    """Read YAML front matter via Storage SPI (zero raw file IO)."""
    if cns_storage_git is None or cns_storage is None:
        return {}
    try:
        if path.is_symlink() or not path.is_file():
            return {}
        resolved_path = path.resolve()
        if store_root is not None:
            base = store_root.resolve()
        else:
            base = resolved_path.parent
        rel = resolved_path.relative_to(base).as_posix()
        store = cns_storage_git.GitPlainStore(base)
        ref = cns_storage.ObjRef(
            backend=cns_storage.DEFAULT_BACKEND,
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key=rel,
        )
        res = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
        if not isinstance(res, cns_storage.Readable):
            return {}
        text = res.as_text()
    except Exception:  # noqa: BLE001
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    raw = text[3:end].strip()
    if not raw:
        return {}
    try:
        loaded = yaml.safe_load(raw)
        return dict(loaded) if isinstance(loaded, Mapping) else {}
    except Exception:  # noqa: BLE001
        return {}


def infer_target_resource(args: Mapping[str, Any] | None) -> str:
    """Best-effort deterministic extraction of target resource identifier from tool arguments."""
    if not isinstance(args, Mapping):
        return ""
    for key in ("target_resource", "url", "endpoint", "path", "file", "to", "recipient", "branch", "tag", "repo", "epic", "card", "target"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def infer_scope_id(
    args: Mapping[str, Any] | None,
    *,
    default: str = "repo_private",
    tool: str = "",
) -> str:
    """Best-effort extraction of validated ``scope_id`` from tool arguments.

    Never reads ``"scope"`` on ``cns_new_card`` (where ``"scope"`` is the card
    description prose), and only accepts candidate values validated by
    ``cns_storage.is_valid_scope_id``.
    """
    if isinstance(args, Mapping):
        if args.get("private") is True or args.get("local_private") is True:
            return "local_private"
        keys = ("scope_id",) if str(tool or "").strip() in ("cns_new_card", "cns_new_cards_batch") else ("scope_id", "scope")
        for key in keys:
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                cand = val.strip()
                if _is_valid_scope_token(cand):
                    return cand
    return default


def resolve_target_scope_id(
    repo_root: Path | str,
    args: Mapping[str, Any] | None,
    *,
    tool: str = "",
    default: str = "repo_private",
) -> str:
    """Resolve authoritative policy ``scope_id`` from referenced target artifacts on disk/mounts.

    Intersects any caller-supplied valid ``scope_id`` with the resolved target
    scope via :func:`stricter_scope_id` so callers can tighten—never weaken—policy
    evaluation. Fails closed to ``local_private`` on unreadable or private targets.
    """
    caller_scope: str | None = None
    if isinstance(args, Mapping):
        if args.get("private") is True or args.get("local_private") is True:
            caller_scope = "local_private"
        else:
            keys = ("scope_id",) if str(tool or "").strip() in ("cns_new_card", "cns_new_cards_batch") else ("scope_id", "scope")
            for key in keys:
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    cand = val.strip()
                    if _is_valid_scope_token(cand):
                        caller_scope = cand if caller_scope is None else stricter_scope_id(caller_scope, cand)

    if not isinstance(args, Mapping):
        return caller_scope or default

    try:
        root = Path(repo_root).expanduser().resolve()
    except OSError:
        return "local_private"

    discovered: list[str] = []

    def _note(sc: str | None) -> None:
        if sc:
            discovered.append(sc)

    def _is_private_rel_hint(raw_s: str) -> bool:
        norm = raw_s.replace("\\", "/").strip().lower()
        if (
            "/.cns-local/pods/" in norm
            or norm.startswith(".cns-local/pods/")
            or norm == ".cns-local/pods"
            or "/.eos-local/pods/" in norm
            or norm.startswith(".eos-local/pods/")
            or norm == ".eos-local/pods"
        ):
            return False
        return (
            "internal/private" in norm
            or ".cns-local" in norm
            or ".eos-local" in norm
            or norm.startswith("private/")
        )

    priv_mod: Any = None
    policy: dict[str, Any] = {}
    configured_streams: list[Any] = []
    try:
        if __package__:
            from . import cns_privacy as priv_mod
        else:  # pragma: no cover
            import cns_privacy as priv_mod  # type: ignore[no-redef]
        policy = priv_mod.load_privacy_policy(root)
        configured_streams = priv_mod._load_all_configured_streams(root)
    except Exception:  # noqa: BLE001
        priv_mod = None

    registry: Any = None
    if cns_storage is not None and hasattr(cns_storage, "StoreRegistry"):
        try:
            registry = cns_storage.StoreRegistry.for_repo(root)
        except Exception:  # noqa: BLE001
            registry = None

    # 1. Stream argument check
    raw_stream = args.get("stream")
    if isinstance(raw_stream, str) and raw_stream.strip():
        st_name = raw_stream.strip()
        if _is_private_rel_hint(st_name):
            _note("local_private")
        elif priv_mod is not None:
            for st_obj in configured_streams or ():
                if isinstance(st_obj, Mapping):
                    s_id = str(st_obj.get("id") or st_obj.get("name") or "").strip()
                    if s_id == st_name and (
                        bool(st_obj.get("local_private"))
                        or str(st_obj.get("visibility") or "").strip().lower() in ("private", "local_private")
                    ):
                        _note("local_private")

    # 2. Path / file / target_resource argument checks
    for pkey in ("path", "file", "target_resource"):
        raw_p = args.get(pkey)
        if not isinstance(raw_p, str) or not raw_p.strip():
            continue
        p_str = raw_p.strip()
        if _is_private_rel_hint(p_str):
            _note("local_private")
            continue
        if p_str.startswith(("http://", "https://")):
            continue
        try:
            cand_p = Path(p_str).expanduser()
            if not cand_p.is_absolute():
                cand_p = root / cand_p
            if cand_p.is_symlink():
                _note("local_private")
                continue
            cand_res = cand_p.resolve()
            if cns_config is not None and hasattr(cns_config, "_is_private_epic_root"):
                if cns_config._is_private_epic_root(cand_res, repo_root=root):
                    _note("local_private")
                    continue
            if registry is not None:
                for mid in registry.list_mounts():
                    if mid == cns_storage.DEFAULT_MOUNT:
                        continue
                    mreg = registry.get_mount(mid)
                    m_root = getattr(mreg, "root_path", None)
                    if m_root is not None:
                        m_res = Path(m_root).expanduser().resolve()
                        if cand_res == m_res or m_res in cand_res.parents:
                            _note(str(getattr(mreg, "default_scope", "local_private")))
        except OSError:
            _note("local_private")

    # 3. Epic & card argument resolution
    raw_epic = args.get("epic")
    raw_card = args.get("card_id") or args.get("id") or args.get("card")
    card_id_str = str(raw_card).strip() if isinstance(raw_card, str) and raw_card.strip() else ""
    epic_str = str(raw_epic).strip() if isinstance(raw_epic, str) and raw_epic.strip() else ""

    def _inspect_epic_dir(ep_dir: Path, ep_name: str) -> None:
        if ep_dir.is_symlink():
            _note("local_private")
            return
        try:
            ep_res = ep_dir.resolve()
        except OSError:
            _note("local_private")
            return
        if cns_config is not None and hasattr(cns_config, "_is_private_epic_root"):
            try:
                if cns_config._is_private_epic_root(ep_res, repo_root=root):
                    _note("local_private")
            except Exception:  # noqa: BLE001
                _note("local_private")
        if priv_mod is not None:
            try:
                if priv_mod.is_epic_in_private_stream(
                    root, ep_res, policy=policy, configured_streams=configured_streams
                ):
                    _note("local_private")
            except Exception:  # noqa: BLE001
                _note("local_private")
        if registry is not None:
            try:
                mid = registry.mount_for_epic(ep_name) if ep_name else None
                if mid and mid != cns_storage.DEFAULT_MOUNT and registry.has_mount(mid):
                    _note(str(registry.get_mount(mid).default_scope))
                else:
                    for m_id in registry.list_mounts():
                        if m_id == cns_storage.DEFAULT_MOUNT:
                            continue
                        mreg = registry.get_mount(m_id)
                        m_root = getattr(mreg, "root_path", None)
                        if m_root is not None:
                            m_res = Path(m_root).expanduser().resolve()
                            if ep_res == m_res or m_res in ep_res.parents:
                                _note(str(mreg.default_scope))
            except Exception:  # noqa: BLE001
                _note("local_private")
        meta_dir = (
            Path(cns_config.resolve_epic_meta_dir(ep_res))
            if cns_config is not None and hasattr(cns_config, "resolve_epic_meta_dir")
            else (ep_res / "_cns" if (ep_res / "_cns").is_dir() else ep_res / "_eos")
        )
        ep_md = meta_dir / "EPIC.md"
        if ep_md.is_symlink():
            _note("local_private")
        elif ep_md.is_file():
            _note(_scope_from_front_matter(_parse_front_matter_lite(ep_md)))
        if card_id_str:
            work_dir = meta_dir / "work"
            cand_card = work_dir / f"{card_id_str}.md"
            if cand_card.is_symlink():
                _note("local_private")
            elif cand_card.is_file():
                _note(_scope_from_front_matter(_parse_front_matter_lite(cand_card)))
            elif work_dir.is_dir():
                for wfile in work_dir.glob("*.md"):
                    if wfile.is_symlink():
                        continue
                    fm = _parse_front_matter_lite(wfile)
                    if str(fm.get("id") or wfile.stem).strip() == card_id_str:
                        _note(_scope_from_front_matter(fm))
                        break

    def _iter_all_repo_epic_dirs() -> list[Path]:
        """Enumerate candidate epic directories across tracked, private, configured streams, and storage mounts."""
        roots_to_scan: list[Path] = [
            root / "specs",
            root / "internal" / "private",
            root / "internal" / "founder-private",
        ]
        for streams_base in (root / ".cns-local" / "streams", root / ".eos-local" / "streams"):
            if streams_base.is_symlink():
                _note("local_private")
                continue
            if streams_base.is_dir():
                roots_to_scan.append(streams_base)
                try:
                    for sub_st in sorted(streams_base.iterdir()):
                        if sub_st.is_symlink():
                            _note("local_private")
                            continue
                        if sub_st.is_dir():
                            roots_to_scan.append(sub_st)
                except OSError:
                    _note("local_private")
        for st_obj in configured_streams or ():
            if not isinstance(st_obj, Mapping):
                continue
            raw_sp = str(st_obj.get("path") or "").strip()
            if not raw_sp:
                continue
            sp = Path(raw_sp).expanduser()
            if not sp.is_absolute():
                sp = root / sp
            if sp.is_symlink():
                _note("local_private")
                continue
            if sp.is_dir():
                roots_to_scan.append(sp)
        if registry is not None:
            try:
                for mid in registry.list_mounts():
                    if mid == cns_storage.DEFAULT_MOUNT:
                        continue
                    mreg = registry.get_mount(mid)
                    m_root = getattr(mreg, "root_path", None)
                    if m_root is not None:
                        m_specs = Path(m_root).expanduser() / "specs"
                        if m_specs.is_symlink():
                            _note("local_private")
                            continue
                        if m_specs.is_dir():
                            roots_to_scan.append(m_specs)
            except Exception:  # noqa: BLE001
                _note("local_private")

        found: list[Path] = []
        seen_keys: set[str] = set()

        def _add_ep(ep_cand: Path) -> None:
            if ep_cand.is_symlink():
                _note("local_private")
                return
            try:
                key = str(ep_cand.resolve())
            except OSError:
                _note("local_private")
                return
            if key not in seen_keys:
                seen_keys.add(key)
                found.append(ep_cand)

        def _looks_like_epic_dir(d: Path) -> bool:
            return (
                (d / "_cns" / "EPIC.md").is_file()
                or (d / "_eos" / "EPIC.md").is_file()
                or (d / "_cns" / "work").is_dir()
                or (d / "_eos" / "work").is_dir()
                or (d / "work").is_dir()
                or (d / "EPIC.md").is_file()
            )

        for scan_root in roots_to_scan:
            if scan_root.is_symlink():
                _note("local_private")
                continue
            if not scan_root.is_dir():
                continue
            if _looks_like_epic_dir(scan_root):
                _add_ep(scan_root)
            try:
                for child in sorted(scan_root.iterdir()):
                    if child.is_symlink():
                        _note("local_private")
                        continue
                    if child.is_dir() and _looks_like_epic_dir(child):
                        _add_ep(child)
            except OSError:
                _note("local_private")
        return found

    def _epic_dir_has_card(ep_dir: Path, cid: str) -> bool:
        if not cid or ep_dir.is_symlink():
            return False
        work_dirs: list[Path] = []
        for wd in (ep_dir / "_cns" / "work", ep_dir / "_eos" / "work", ep_dir / "work"):
            if wd.is_symlink():
                _note("local_private")
                return True
            if wd.is_dir():
                work_dirs.append(wd)
        for work_dir in work_dirs:
            cand_card = work_dir / f"{cid}.md"
            if cand_card.is_symlink():
                _note("local_private")
                return True
            if cand_card.is_file():
                return True
            try:
                for wfile in work_dir.glob("*.md"):
                    if wfile.is_symlink():
                        continue
                    fm = _parse_front_matter_lite(wfile)
                    if str(fm.get("id") or wfile.stem).strip() == cid:
                        return True
            except OSError:
                _note("local_private")
        return False

    if epic_str:
        if _is_private_rel_hint(epic_str):
            _note("local_private")
        epic_base = Path(epic_str).name
        if registry is not None:
            try:
                bound_mid = registry.mount_for_epic(epic_base)
                if bound_mid and bound_mid != cns_storage.DEFAULT_MOUNT and registry.has_mount(bound_mid):
                    mreg = registry.get_mount(bound_mid)
                    _note(str(mreg.default_scope))
                    m_root = getattr(mreg, "root_path", None)
                    if m_root is not None:
                        _inspect_epic_dir(Path(m_root) / "specs" / epic_base, epic_base)
            except Exception:  # noqa: BLE001
                _note("local_private")
        cand_ep_paths: list[Path] = []
        raw_ep_p = Path(epic_str).expanduser()
        if raw_ep_p.is_absolute():
            cand_ep_paths.append(raw_ep_p)
        else:
            cand_ep_paths.append(root / epic_str)
            cand_ep_paths.append(root / "specs" / epic_str)
            cand_ep_paths.append(root / "internal" / "private" / epic_str)
        # Also match bare epic IDs / directory names across configured private streams & mounts
        for disc_ep in _iter_all_repo_epic_dirs():
            if disc_ep.name == epic_base or disc_ep.name.startswith(f"{epic_base}_"):
                cand_ep_paths.append(disc_ep)
                continue
            try:
                rel_d = disc_ep.resolve().relative_to(root).as_posix()
                if rel_d == epic_str.replace("\\", "/").strip("/"):
                    cand_ep_paths.append(disc_ep)
            except (OSError, ValueError):
                pass
        inspected_ep_keys: set[str] = set()
        for cand_ep in cand_ep_paths:
            if cand_ep.is_symlink():
                _note("local_private")
                continue
            if cand_ep.is_dir():
                try:
                    ekey = str(cand_ep.resolve())
                except OSError:
                    _note("local_private")
                    continue
                if ekey not in inspected_ep_keys:
                    inspected_ep_keys.add(ekey)
                    _inspect_epic_dir(cand_ep, cand_ep.name)
    elif card_id_str:
        # Tool calls omitting optional `epic` (e.g. cns_card_trash/cns_claim/cns_comment):
        # scan all discovered epic dirs and inspect every matching epic fail-closed.
        for disc_ep in _iter_all_repo_epic_dirs():
            if _epic_dir_has_card(disc_ep, card_id_str):
                _inspect_epic_dir(disc_ep, disc_ep.name)

    if not discovered:
        return caller_scope or default

    target_scope = discovered[0]
    for sc in discovered[1:]:
        target_scope = stricter_scope_id(target_scope, sc)
    if caller_scope is not None:
        return stricter_scope_id(target_scope, caller_scope)
    return target_scope


# ---------------------------------------------------------------------------
# Path Resolution & Locking Helpers
# ---------------------------------------------------------------------------


def resolve_action_policy_path(repo_root: Path | str) -> Path:
    """Resolve ``cns/action_policy.yaml`` (with legacy ``eos/`` dual-read)."""
    root = Path(repo_root).expanduser().resolve()
    if cns_config is not None and hasattr(cns_config, "resolve_runtime_file"):
        return Path(cns_config.resolve_runtime_file(root, ACTION_POLICY_FILENAME))
    cand_new = root / "cns" / ACTION_POLICY_FILENAME
    if cand_new.exists():
        return cand_new
    cand_old = root / "eos" / ACTION_POLICY_FILENAME
    if cand_old.exists():
        return cand_old
    return cand_new


def action_policy_exists(repo_root: Path | str) -> bool:
    """Fast O(1) check returning True iff ``cns/action_policy.yaml`` exists."""
    return resolve_action_policy_path(repo_root).is_file()


def _resolve_local_state_dir(repo_root: Path | str) -> Path:
    root = _resolve_primary_state_root(repo_root)
    if cns_config is not None and hasattr(cns_config, "resolve_repo_state_dir"):
        return Path(cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local", for_write=True))
    return root / ".cns-local"


def resolve_approvals_store_path(repo_root: Path | str) -> Path:
    """Return path to ``0o600`` ``.cns-local/action_approvals.json``."""
    return _resolve_local_state_dir(repo_root) / ACTION_APPROVALS_FILENAME


def resolve_approvals_lock_path(repo_root: Path | str) -> Path:
    """Return path to sibling flock file ``.cns-local/.action_approvals.lock``."""
    return _resolve_local_state_dir(repo_root) / ACTION_APPROVALS_LOCK_FILENAME


def _storage_store(repo_root: Path | str) -> Any:
    root = _resolve_primary_state_root(repo_root)
    if cns_storage_git is None or cns_storage is None:
        raise ActionPolicyError("SwarmCNS Storage SPI (cns_storage / cns_storage_git) is unavailable.")
    return cns_storage_git.GitPlainStore(root)


def _storage_ref(repo_root: Path | str, target: Path) -> Any:
    root = _resolve_primary_state_root(repo_root)
    rel = target.resolve().relative_to(root).as_posix()
    return cns_storage.ObjRef(
        backend=cns_storage.DEFAULT_BACKEND,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=rel,
    )


@contextlib.contextmanager
def _approvals_flock(repo_root: Path | str) -> Iterator[bool]:
    """Acquire process + POSIX exclusive ``flock`` over the approvals ledger.

    Uses ``_atomic.acquire_pidlock`` (``O_NOFOLLOW``, mode ``0o600``) with bounded
    blocking retry so concurrent workers serialize cleanly without raw IO calls.
    """
    lock_path = resolve_approvals_lock_path(repo_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _PROCESS_LOCK:
        deadline = time.monotonic() + _APPROVALS_LOCK_TIMEOUT_SECONDS
        while True:
            try:
                with acquire_pidlock(lock_path, mode=0o600):
                    yield True
                    return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(_APPROVALS_LOCK_RETRY_SECONDS)


def _read_approvals_ledger(repo_root: Path | str, store_path: Path) -> tuple[dict[str, Any], Any]:
    if not store_path.exists():
        return (
            {"version": ACTION_POLICY_SCHEMA_VERSION, "requests": {}},
            cns_storage.CREATE_IF_ABSENT if cns_storage is not None else None,
        )
    try:
        store = _storage_store(repo_root)
        ref = _storage_ref(repo_root, store_path)
        viewer = cns_storage.ViewerContext.local_cli()
        res = store.read(ref, viewer=viewer)
        if not isinstance(res, cns_storage.Readable):
            raise ActionApprovalError(
                f"Cannot read action approvals ledger at {store_path}: access denied.",
                verdict="deny_missing",
            )
        raw = res.content.decode("utf-8") if isinstance(res.content, bytes) else str(res.content)
        data = json.loads(raw) if raw.strip() else {}
        expected_version = res.version_token
    except ActionApprovalError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ActionApprovalError(
            f"Corrupted action approvals ledger at {store_path}: {exc}",
            verdict="deny_missing",
        ) from exc
    if not isinstance(data, dict):
        raise ActionApprovalError(
            f"Invalid action approvals ledger root at {store_path}: expected JSON object.",
            verdict="deny_missing",
        )
    reqs = data.get("requests")
    if reqs is None:
        reqs = {}
    if not isinstance(reqs, dict):
        raise ActionApprovalError(
            f"Invalid action approvals ledger 'requests' field at {store_path}: expected JSON object.",
            verdict="deny_missing",
        )
    return (
        {"version": str(data.get("version") or ACTION_POLICY_SCHEMA_VERSION), "requests": reqs},
        expected_version,
    )


def _write_approvals_ledger(
    repo_root: Path | str,
    store_path: Path,
    ledger: dict[str, Any],
    *,
    expected_version: Any = None,
) -> None:
    store_path.parent.mkdir(parents=True, exist_ok=True)
    store = _storage_store(repo_root)
    ref = _storage_ref(repo_root, store_path)
    payload = (json.dumps(ledger, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    eff_ver = cns_storage.UNCONDITIONAL if expected_version is None else expected_version
    store.write_cas(
        ref,
        payload,
        expected_version=eff_ver,
        scope_id="local_private",
        mode=0o600,
    )
    if os.name != "nt":
        try:
            os.chmod(store_path, 0o600)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Action Policy Parsing & Rule Matching
# ---------------------------------------------------------------------------


def _as_pattern_list(raw: Any, *, field_name: str, rule_id: str, normalize_effect: bool = False) -> tuple[str, ...]:
    if raw is None:
        return ("*",)
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise ActionPolicyError(
            f"Action policy rule {rule_id!r} field {field_name!r} must be a string or list of strings."
        )
    out: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ActionPolicyError(
                f"Action policy rule {rule_id!r} field {field_name!r} contains non-string or empty entry {item!r}."
            )
        val = item.strip()
        if normalize_effect and val != "*":
            val = normalize_effect_class(val)
        out.append(val)
    return tuple(out)


def _merge_selector(
    rule: Mapping[str, Any],
    when: Mapping[str, Any],
    singular: str,
    plural: str,
    *,
    rule_id: str,
    extra_keys: tuple[str, ...] = (),
    normalize_effect: bool = False,
) -> tuple[str, ...]:
    candidates = [singular, plural, *extra_keys]
    raw = None
    found = False
    for src in (rule, when):
        for k in candidates:
            if k in src:
                if found:
                    raise ActionPolicyError(
                        f"Action policy rule {rule_id!r} specifies duplicate selector keys for {plural!r}."
                    )
                raw = src[k]
                found = True
    if not found:
        return ("*",)
    return _as_pattern_list(raw, field_name=plural, rule_id=rule_id, normalize_effect=normalize_effect)


def validate_and_normalize_policy(raw_policy: Any, *, source: str = ACTION_POLICY_FILENAME) -> dict[str, Any]:
    """Validate and normalize a parsed ``cns/action_policy.yaml`` mapping (default-deny enforced)."""
    if not isinstance(raw_policy, Mapping):
        raise ActionPolicyError(f"{source}: root must be a YAML mapping.")
    unknown_top = set(raw_policy.keys()) - _ALLOWED_POLICY_TOP_KEYS
    if unknown_top:
        raise ActionPolicyError(
            f"{source}: unknown top-level key(s) {sorted(unknown_top)}."
        )
    raw_ver = raw_policy.get("version")
    raw_sver = raw_policy.get("schema_version")
    if raw_ver is not None and raw_sver is not None and str(raw_ver).strip() != str(raw_sver).strip():
        raise ActionPolicyError(
            f"{source}: conflicting 'version' ({raw_ver!r}) and 'schema_version' ({raw_sver!r})."
        )
    default_effect = str(raw_policy.get("default_effect", "deny") or "deny").strip().lower()
    if default_effect != "deny":
        raise ActionPolicyError(
            f"{source}: default_effect must be 'deny' (got {default_effect!r}); "
            "action policy is strictly default-deny."
        )
    raw_rules = raw_policy.get("rules", [])
    if raw_rules is None:
        raw_rules = []
    if not isinstance(raw_rules, list):
        raise ActionPolicyError(f"{source}: 'rules' must be a list.")

    normalized_rules: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw_rules):
        if not isinstance(entry, Mapping):
            raise ActionPolicyError(f"{source}: rule #{idx} must be a mapping.")
        unknown_keys = set(entry.keys()) - _ALLOWED_RULE_KEYS
        if unknown_keys:
            raise ActionPolicyError(
                f"{source}: rule #{idx} has unknown key(s) {sorted(unknown_keys)}."
            )
        rule_id = str(entry.get("id") or f"rule-{idx + 1}").strip()
        if not rule_id:
            raise ActionPolicyError(f"{source}: rule #{idx} has empty 'id'.")
        if rule_id in seen_ids:
            raise ActionPolicyError(f"{source}: duplicate rule id {rule_id!r}.")
        seen_ids.add(rule_id)

        effect = str(entry.get("effect") or "").strip().lower()
        if effect not in POLICY_EFFECTS:
            raise ActionPolicyError(
                f"{source}: rule {rule_id!r} has invalid effect {effect!r}; "
                f"expected one of {', '.join(POLICY_EFFECTS)}."
            )

        when = entry.get("when") or {}
        if not isinstance(when, Mapping):
            raise ActionPolicyError(f"{source}: rule {rule_id!r} 'when' must be a mapping.")
        unknown_when = set(when.keys()) - _ALLOWED_WHEN_KEYS
        if unknown_when:
            raise ActionPolicyError(
                f"{source}: rule {rule_id!r} 'when' has unknown key(s) {sorted(unknown_when)}."
            )

        normalized_rules.append(
            {
                "id": rule_id,
                "effect": effect,
                "actors": _merge_selector(entry, when, "actor", "actors", rule_id=rule_id),
                "profiles": _merge_selector(entry, when, "profile", "profiles", rule_id=rule_id),
                "tools": _merge_selector(entry, when, "tool", "tools", rule_id=rule_id),
                "effect_classes": _merge_selector(
                    entry,
                    when,
                    "effect_class",
                    "effect_classes",
                    rule_id=rule_id,
                    normalize_effect=True,
                ),
                "target_resources": _merge_selector(
                    entry, when, "target_resource", "target_resources", rule_id=rule_id
                ),
                "scopes": _merge_selector(
                    entry,
                    when,
                    "scope",
                    "scopes",
                    rule_id=rule_id,
                    extra_keys=("scope_id", "scope_ids"),
                ),
                "reason": str(entry.get("reason") or entry.get("description") or "").strip(),
            }
        )

    return {
        "version": str(raw_policy.get("version") or ACTION_POLICY_SCHEMA_VERSION),
        "default_effect": "deny",
        "rules": normalized_rules,
    }


def load_action_policy(repo_root: Path | str) -> dict[str, Any] | None:
    """Load and validate ``cns/action_policy.yaml``; return ``None`` if absent.

    Raises :class:`ActionPolicyError` on malformed YAML or invalid policy structure (fail closed).
    """
    path = resolve_action_policy_path(repo_root)
    if not path.is_file():
        return None
    try:
        store = _storage_store(repo_root)
        ref = _storage_ref(repo_root, path)
        res = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
        if not isinstance(res, cns_storage.Readable):
            raise ActionPolicyError(f"Action policy {path} is not readable through Storage SPI.")
        raw_text = res.content.decode("utf-8") if isinstance(res.content, bytes) else str(res.content)
        parsed = yaml.safe_load(raw_text)
    except ActionPolicyError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ActionPolicyError(f"Failed to parse action policy {path}: {exc}") from exc
    if parsed is None:
        raise ActionPolicyError(f"Action policy {path} is empty; expected a YAML mapping.")
    return validate_and_normalize_policy(parsed, source=str(path))


def _matches_any(patterns: Sequence[str], value: str) -> bool:
    if not patterns:
        return False
    for pat in patterns:
        if pat == "*" or fnmatch.fnmatchcase(value, pat):
            return True
    return False


def _rule_matches(
    rule: Mapping[str, Any],
    *,
    actor: str,
    profile: str,
    tool: str,
    effect_class: str,
    target_resource: str,
    scope_id: str,
) -> bool:
    return (
        _matches_any(rule["actors"], actor)
        and _matches_any(rule["profiles"], profile)
        and _matches_any(rule["tools"], tool)
        and _matches_any(rule["effect_classes"], effect_class)
        and _matches_any(rule["target_resources"], target_resource)
        and _matches_any(rule["scopes"], scope_id)
    )


def _is_known_escape_tool(tool: str) -> bool:
    ext_mod = _get_cns_extensions()
    if ext_mod is not None and hasattr(ext_mod, "_is_human_only_escape_name"):
        try:
            return bool(ext_mod._is_human_only_escape_name(tool))
        except Exception:  # noqa: BLE001
            return False
    return False


# ---------------------------------------------------------------------------
# Single-Use Approval Token Lifecycle
# ---------------------------------------------------------------------------


def _validate_ttl_seconds(ttl_seconds: int | float) -> int:
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)):
        raise ValueError(f"ttl_seconds must be a number, got {type(ttl_seconds).__name__}.")
    ttl_int = int(ttl_seconds)
    if ttl_int < MIN_APPROVAL_TTL_SECONDS or ttl_int > MAX_APPROVAL_TTL_SECONDS:
        raise ValueError(
            f"ttl_seconds={ttl_int} out of allowed bounds "
            f"[{MIN_APPROVAL_TTL_SECONDS}, {MAX_APPROVAL_TTL_SECONDS}] seconds."
        )
    return ttl_int


def _sanitize_approval_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """Return a public/review-safe copy of an approval record (never exposes token hashes)."""
    return {
        "request_id": str(record.get("request_id") or ""),
        "status": str(record.get("status") or ""),
        "actor": str(record.get("actor") or ""),
        "profile": str(record.get("profile") or ""),
        "tool": str(record.get("tool") or ""),
        "effect_class": str(record.get("effect_class") or ""),
        "target_resource": str(record.get("target_resource") or ""),
        "scope_id": str(record.get("scope_id") or ""),
        "args_sha256": str(record.get("args_sha256") or ""),
        "binding_sha256": str(record.get("binding_sha256") or ""),
        "args_preview": record.get("args_preview") or {},
        "rule_ids": list(record.get("rule_ids") or ()),
        "reason": str(record.get("reason") or ""),
        "ttl_seconds": int(record.get("ttl_seconds") or DEFAULT_APPROVAL_TTL_SECONDS),
        "created_at": str(record.get("created_at") or ""),
        "request_expires_at": record.get("request_expires_at"),
        "approved_at": record.get("approved_at"),
        "approver": record.get("approver"),
        "human_origin_verified": bool(record.get("human_origin_verified", False)),
        "expires_at": record.get("expires_at"),
        "consumed_at": record.get("consumed_at"),
        "consumed_by": record.get("consumed_by"),
        "denied_at": record.get("denied_at"),
        "denied_by": record.get("denied_by"),
        "denial_reason": record.get("denial_reason"),
    }


def request_action_approval(
    repo_root: Path | str,
    *,
    actor: str,
    profile: str,
    tool: str,
    effect_class: str,
    target_resource: str = "",
    scope_id: str = "repo_private",
    args: Mapping[str, Any] | None = None,
    reason: str = "",
    rule_ids: Sequence[str] = (),
    ttl_seconds: int = DEFAULT_APPROVAL_TTL_SECONDS,
    force_new: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Create (or reuse an active pending) approval request bound to exact canonical ``args_sha256``."""
    eff_ttl = _validate_ttl_seconds(ttl_seconds)
    norm_effect = normalize_effect_class(effect_class)
    repo_id = _resolve_repo_id(repo_root)
    clean_actor = str(actor or "").strip()
    clean_profile = str(profile or "").strip()
    clean_tool = str(tool or "").strip()
    clean_target = str(target_resource or "").strip()
    clean_scope = str(scope_id or "").strip() or "repo_private"
    args_sha = compute_args_sha256(args)
    binding_sha = compute_binding_sha256(
        repo_id=repo_id,
        actor=clean_actor,
        profile=clean_profile,
        tool=clean_tool,
        effect_class=norm_effect,
        target_resource=clean_target,
        scope_id=clean_scope,
        args_sha256=args_sha,
    )
    now_val = _now_ts(now)
    store_path = resolve_approvals_store_path(repo_root)

    with _approvals_flock(repo_root) as lock_ok:
        if not lock_ok:
            raise ActionApprovalError(
                "Could not acquire exclusive lock on action approvals ledger.",
                verdict="deny_lock_contention",
            )
        ledger, exp_ver = _read_approvals_ledger(repo_root, store_path)
        reqs = ledger["requests"]
        if not force_new:
            for existing in reqs.values():
                if (
                    isinstance(existing, Mapping)
                    and existing.get("status") == "pending"
                    and existing.get("binding_sha256") == binding_sha
                    and float(existing.get("request_expires_ts") or 0.0) > now_val
                ):
                    return _sanitize_approval_record(existing)

        request_id = f"apr_{secrets.token_hex(8)}"
        while request_id in reqs:
            request_id = f"apr_{secrets.token_hex(8)}"
        req_expires_ts = now_val + float(max(eff_ttl, DEFAULT_PENDING_REQUEST_TTL_SECONDS))
        record = {
            "request_id": request_id,
            "status": "pending",
            "repo_id": repo_id,
            "actor": clean_actor,
            "profile": clean_profile,
            "tool": clean_tool,
            "effect_class": norm_effect,
            "target_resource": clean_target,
            "scope_id": clean_scope,
            "args_sha256": args_sha,
            "binding_sha256": binding_sha,
            "args_preview": _redact_args_preview(_strip_reserved_token_arg(args)),
            "rule_ids": [str(r) for r in rule_ids if str(r).strip()],
            "reason": str(reason or "").strip(),
            "ttl_seconds": eff_ttl,
            "created_ts": now_val,
            "created_at": _iso_from_ts(now_val),
            "request_expires_ts": req_expires_ts,
            "request_expires_at": _iso_from_ts(req_expires_ts),
            "token_sha256": None,
            "human_origin_verified": False,
            "approver": None,
            "approved_ts": None,
            "approved_at": None,
            "expires_ts": None,
            "expires_at": None,
            "note": "",
            "consumed_ts": None,
            "consumed_at": None,
            "consumed_by": None,
            "denied_ts": None,
            "denied_at": None,
            "denied_by": None,
            "denial_reason": None,
        }
        reqs[request_id] = record
        _write_approvals_ledger(repo_root, store_path, ledger, expected_version=exp_ver)
        return _sanitize_approval_record(record)


def approve_action(
    repo_root: Path | str,
    request_id: str,
    *,
    approver: str = "human-owner",
    ttl_seconds: int | None = None,
    human_origin_verified: bool = True,
    note: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Approve a pending request and mint a single-use cryptographic approval token.

    The raw ``approval_token`` is returned **once** in this response; only its
    SHA-256 digest is persisted in ``0o600`` ``.cns-local/action_approvals.json``.
    """
    clean_req_id = str(request_id or "").strip()
    clean_approver = str(approver or "").strip()
    if not clean_req_id:
        raise ActionApprovalError("request_id must be a non-empty string.", verdict="deny_missing")
    if not clean_approver:
        raise ActionApprovalError("approver must be a non-empty string.", verdict="deny_untrusted_origin", request_id=clean_req_id)

    now_val = _now_ts(now)
    store_path = resolve_approvals_store_path(repo_root)

    with _approvals_flock(repo_root) as lock_ok:
        if not lock_ok:
            raise ActionApprovalError(
                "Could not acquire exclusive lock on action approvals ledger.",
                verdict="deny_lock_contention",
                request_id=clean_req_id,
            )
        ledger, exp_ver = _read_approvals_ledger(repo_root, store_path)
        record = ledger["requests"].get(clean_req_id)
        if not isinstance(record, dict):
            raise ActionApprovalError(
                f"Approval request {clean_req_id!r} not found.",
                verdict="deny_missing",
                request_id=clean_req_id,
            )
        status = str(record.get("status") or "")
        if status == "consumed":
            raise ActionApprovalError(
                f"Approval request {clean_req_id!r} was already consumed and cannot be re-approved.",
                verdict="deny_replayed",
                request_id=clean_req_id,
            )
        if status == "denied":
            raise ActionApprovalError(
                f"Approval request {clean_req_id!r} was denied/revoked and cannot be approved.",
                verdict="deny_revoked",
                request_id=clean_req_id,
            )
        if status == "approved":
            raise ActionApprovalError(
                f"Approval request {clean_req_id!r} is already approved; create a new request if needed.",
                verdict="deny_replayed",
                request_id=clean_req_id,
            )
        if status != "pending":
            raise ActionApprovalError(
                f"Approval request {clean_req_id!r} has invalid status {status!r}.",
                verdict="deny_missing",
                request_id=clean_req_id,
            )
        if float(record.get("request_expires_ts") or 0.0) <= now_val:
            raise ActionApprovalError(
                f"Approval request {clean_req_id!r} expired before approval.",
                verdict="deny_expired",
                request_id=clean_req_id,
            )

        eff_ttl = _validate_ttl_seconds(
            record.get("ttl_seconds", DEFAULT_APPROVAL_TTL_SECONDS) if ttl_seconds is None else ttl_seconds
        )
        raw_token = f"cnsapr_{secrets.token_urlsafe(32)}"
        expires_ts = now_val + float(eff_ttl)
        record["status"] = "approved"
        record["token_sha256"] = _token_digest(raw_token)
        record["approver"] = clean_approver
        record["human_origin_verified"] = bool(human_origin_verified)
        record["note"] = str(note or "").strip()
        record["ttl_seconds"] = eff_ttl
        record["approved_ts"] = now_val
        record["approved_at"] = _iso_from_ts(now_val)
        record["expires_ts"] = expires_ts
        record["expires_at"] = _iso_from_ts(expires_ts)
        _write_approvals_ledger(repo_root, store_path, ledger, expected_version=exp_ver)

        out = _sanitize_approval_record(record)
        out["approval_token"] = raw_token
        return out


def deny_action(
    repo_root: Path | str,
    request_id: str,
    *,
    actor: str = "human-owner",
    reason: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Deny a pending request or immediately revoke an unused approved token."""
    clean_req_id = str(request_id or "").strip()
    if not clean_req_id:
        raise ActionApprovalError("request_id must be a non-empty string.", verdict="deny_missing")
    now_val = _now_ts(now)
    store_path = resolve_approvals_store_path(repo_root)

    with _approvals_flock(repo_root) as lock_ok:
        if not lock_ok:
            raise ActionApprovalError(
                "Could not acquire exclusive lock on action approvals ledger.",
                verdict="deny_lock_contention",
                request_id=clean_req_id,
            )
        ledger, exp_ver = _read_approvals_ledger(repo_root, store_path)
        record = ledger["requests"].get(clean_req_id)
        if not isinstance(record, dict):
            raise ActionApprovalError(
                f"Approval request {clean_req_id!r} not found.",
                verdict="deny_missing",
                request_id=clean_req_id,
            )
        if record.get("status") == "consumed":
            raise ActionApprovalError(
                f"Approval request {clean_req_id!r} was already consumed and cannot be denied.",
                verdict="deny_replayed",
                request_id=clean_req_id,
            )
        record["status"] = "denied"
        record["denied_ts"] = now_val
        record["denied_at"] = _iso_from_ts(now_val)
        record["denied_by"] = str(actor or "human-owner").strip()
        record["denial_reason"] = str(reason or "").strip()
        _write_approvals_ledger(repo_root, store_path, ledger, expected_version=exp_ver)
        return _sanitize_approval_record(record)


def list_pending_approvals(
    repo_root: Path | str,
    *,
    include_all: bool = False,
    statuses: Sequence[str] | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """List approval requests from ``.cns-local/action_approvals.json`` without exposing token hashes."""
    store_path = resolve_approvals_store_path(repo_root)
    if not store_path.exists():
        return []
    now_val = _now_ts(now)
    with _approvals_flock(repo_root) as lock_ok:
        if not lock_ok:
            raise ActionApprovalError(
                "Could not acquire exclusive lock on action approvals ledger.",
                verdict="deny_lock_contention",
            )
        ledger, _exp_ver = _read_approvals_ledger(repo_root, store_path)
        items: list[dict[str, Any]] = []
        allowed_statuses = {str(s).strip().lower() for s in statuses} if statuses is not None else None
        for rec in ledger["requests"].values():
            if not isinstance(rec, Mapping):
                continue
            status = str(rec.get("status") or "")
            if allowed_statuses is not None:
                if status not in allowed_statuses:
                    continue
            elif not include_all:
                if status != "pending":
                    continue
                if float(rec.get("request_expires_ts") or 0.0) <= now_val:
                    continue
            sanitized = _sanitize_approval_record(rec)
            if status == "approved" and rec.get("expires_ts") is not None:
                sanitized["is_expired"] = float(rec.get("expires_ts") or 0.0) <= now_val
            elif status == "pending" and rec.get("request_expires_ts") is not None:
                sanitized["is_expired"] = float(rec.get("request_expires_ts") or 0.0) <= now_val
            else:
                sanitized["is_expired"] = False
            items.append(sanitized)
        items.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return items


def _find_token_record_const_time(reqs: Mapping[str, Any], token_hash: str) -> dict[str, Any] | None:
    """Locate a record matching ``token_hash`` without early-exit timing leaks."""
    matched: dict[str, Any] | None = None
    for rec in reqs.values():
        if not isinstance(rec, dict):
            continue
        stored = rec.get("token_sha256")
        if isinstance(stored, str) and hmac.compare_digest(stored, token_hash):
            matched = rec
    return matched


def _evaluate_token_record(
    record: dict[str, Any] | None,
    *,
    expected_args_sha256: str,
    expected_binding_sha256: str,
    now_val: float,
    atomic_lock_acquired: bool,
) -> str:
    if record is None:
        return evaluate_single_use_approval_gate(False, False, False, False, False, False, atomic_lock_acquired)
    status = str(record.get("status") or "")
    human_origin = bool(record.get("human_origin_verified") is True)
    revoked = status == "denied"
    stored_args_sha = str(record.get("args_sha256") or "")
    stored_binding_sha = str(record.get("binding_sha256") or "")
    args_matched = bool(
        hmac.compare_digest(stored_args_sha, expected_args_sha256)
        and hmac.compare_digest(stored_binding_sha, expected_binding_sha256)
    )
    expires_ts = record.get("expires_ts")
    unexpired = bool(isinstance(expires_ts, (int, float)) and float(expires_ts) > now_val)
    already_consumed = status == "consumed"
    return evaluate_single_use_approval_gate(
        token_exists=True,
        human_origin_verified=human_origin,
        is_revoked_or_denied=revoked,
        args_hash_matched=args_matched,
        is_unexpired=unexpired,
        already_consumed=already_consumed,
        atomic_lock_acquired=atomic_lock_acquired,
    )


_APPROVAL_VERDICT_MESSAGES: dict[str, str] = {
    "deny_missing": "Approval token does not exist.",
    "deny_untrusted_origin": "Approval token lacks verified human origin.",
    "deny_revoked": "Approval token was denied or revoked.",
    "deny_args_mismatch": "Approval token does not match the exact canonical action arguments or envelope.",
    "deny_expired": "Approval token has expired.",
    "deny_replayed": "Approval token has already been consumed (single-use enforcement).",
    "deny_lock_contention": "Could not acquire exclusive lock to consume approval token.",
}


def consume_single_use_approval(
    repo_root: Path | str,
    token: str,
    *,
    actor: str,
    profile: str,
    tool: str,
    effect_class: str,
    target_resource: str = "",
    scope_id: str = "repo_private",
    args: Mapping[str, Any] | None = None,
    consume: bool = True,
    now: float | None = None,
) -> dict[str, Any]:
    """Validate and (when ``consume=True``) atomically consume a single-use approval token.

    Protected by exclusive POSIX ``flock`` + atomic ``0o600`` ledger replacement so
    concurrent workers racing on the same token produce at most one ``allow_consume_once``
    and all subsequent callers receive ``deny_replayed``.
    """
    clean_token = str(token or "").strip()
    norm_effect = normalize_effect_class(effect_class)
    repo_id = _resolve_repo_id(repo_root)
    args_sha = compute_args_sha256(args)
    binding_sha = compute_binding_sha256(
        repo_id=repo_id,
        actor=actor,
        profile=profile,
        tool=tool,
        effect_class=norm_effect,
        target_resource=target_resource,
        scope_id=scope_id,
        args_sha256=args_sha,
    )
    if not clean_token:
        verdict = evaluate_single_use_approval_gate(False, False, False, False, False, False, False)
        return {
            "allowed": False,
            "verdict": verdict,
            "request_id": "",
            "args_sha256": args_sha,
            "reason": _APPROVAL_VERDICT_MESSAGES[verdict],
        }

    token_hash = _token_digest(clean_token)
    now_val = _now_ts(now)
    store_path = resolve_approvals_store_path(repo_root)

    with _approvals_flock(repo_root) as lock_ok:
        if not lock_ok:
            verdict = "deny_lock_contention"
            return {
                "allowed": False,
                "verdict": verdict,
                "request_id": "",
                "args_sha256": args_sha,
                "reason": _APPROVAL_VERDICT_MESSAGES[verdict],
            }
        if not store_path.exists():
            verdict = evaluate_single_use_approval_gate(False, False, False, False, False, False, lock_ok)
            return {
                "allowed": False,
                "verdict": verdict,
                "request_id": "",
                "args_sha256": args_sha,
                "reason": _APPROVAL_VERDICT_MESSAGES[verdict],
            }
        ledger, exp_ver = _read_approvals_ledger(repo_root, store_path)
        record = _find_token_record_const_time(ledger["requests"], token_hash)
        verdict = _evaluate_token_record(
            record,
            expected_args_sha256=args_sha,
            expected_binding_sha256=binding_sha,
            now_val=now_val,
            atomic_lock_acquired=bool(lock_ok),
        )
        req_id = str(record.get("request_id") or "") if record is not None else ""
        if verdict != "allow_consume_once":
            return {
                "allowed": False,
                "verdict": verdict,
                "request_id": req_id,
                "args_sha256": args_sha,
                "reason": _APPROVAL_VERDICT_MESSAGES.get(verdict, f"Approval denied ({verdict})."),
            }
        assert record is not None
        if consume:
            record["status"] = "consumed"
            record["consumed_ts"] = now_val
            record["consumed_at"] = _iso_from_ts(now_val)
            record["consumed_by"] = str(actor or "").strip()
            _write_approvals_ledger(repo_root, store_path, ledger, expected_version=exp_ver)
        return {
            "allowed": True,
            "verdict": verdict,
            "request_id": req_id,
            "args_sha256": args_sha,
            "consumed": bool(consume),
            "approver": record.get("approver"),
            "expires_at": record.get("expires_at"),
        }


# ---------------------------------------------------------------------------
# Policy Evaluation (Core + Plugin Hooks + Optional Approval Consumption)
# ---------------------------------------------------------------------------


def evaluate_action_policy(
    repo_root: Path | str,
    *,
    actor: str,
    profile: str,
    tool: str,
    effect_class: str,
    target_resource: str = "",
    scope_id: str = "repo_private",
    args: Mapping[str, Any] | None = None,
    approval_token: str | None = None,
    consume_approval: bool = False,
    is_human_only_escape: bool = False,
    violates_constitution_or_priv: bool = False,
    policy_data: Mapping[str, Any] | None = None,
    run_hooks: bool = True,
    now: float | None = None,
) -> dict[str, Any]:
    """Evaluate declarative ``cns/action_policy.yaml`` + monotonic plugin hooks + approval tokens.

    Zero-overhead fast path: when ``policy_data`` is ``None``, ``cns/action_policy.yaml``
    is absent, and no action-policy extension hooks are registered, returns ``allow``
    without touching the filesystem beyond a single ``is_file()`` check (escape and
    constitutional denials still apply).
    """
    clean_actor = str(actor or "").strip()
    clean_profile = str(profile or "").strip()
    clean_tool = str(tool or "").strip()
    norm_effect = normalize_effect_class(effect_class)
    clean_target = str(target_resource or "").strip()
    clean_scope = str(scope_id or "").strip() or "repo_private"
    eff_escape = bool(is_human_only_escape) or _is_known_escape_tool(clean_tool)
    eff_const = bool(violates_constitution_or_priv)

    ext_mod = _get_cns_extensions() if run_hooks else None
    hooks_active = bool(
        run_hooks
        and ext_mod is not None
        and hasattr(ext_mod, "has_action_policy_hooks")
        and ext_mod.has_action_policy_hooks()
    )

    if policy_data is None and not action_policy_exists(repo_root) and not hooks_active:
        verdict = evaluate_action_policy_gate(
            is_human_only_escape=eff_escape,
            violates_constitution_or_priv=eff_const,
            policy_present=False,
            forbid_matched=False,
            ask_matched=False,
            permit_matched=False,
            has_valid_approval=False,
        )
        return {
            "allowed": verdict in ("allow", "allow_with_approval"),
            "verdict": verdict,
            "decision": "forbid" if not verdict.startswith("allow") else "permit",
            "policy_present": False,
            "actor": clean_actor,
            "profile": clean_profile,
            "tool": clean_tool,
            "effect_class": norm_effect,
            "target_resource": clean_target,
            "scope_id": clean_scope,
            "args_sha256": compute_args_sha256(args),
            "matched_rules": {"forbid": [], "ask": [], "permit": []},
            "approval_verdict": None,
            "approval_request_id": "",
            "reasons": (
                ["Human-only escape tool is unconditionally forbidden."]
                if verdict == "deny_escape_tool"
                else (["Action violates Layer 0.5 Constitution or PRIV-06."] if verdict == "deny_constitution" else [])
            ),
            "extension_hooks": [],
        }

    if policy_data is not None:
        policy = validate_and_normalize_policy(policy_data, source="<inline>")
        policy_present = True
    else:
        policy = load_action_policy(repo_root)
        policy_present = policy is not None

    args_sha = compute_args_sha256(args)
    repo_id = _resolve_repo_id(repo_root)
    binding_sha = compute_binding_sha256(
        repo_id=repo_id,
        actor=clean_actor,
        profile=clean_profile,
        tool=clean_tool,
        effect_class=norm_effect,
        target_resource=clean_target,
        scope_id=clean_scope,
        args_sha256=args_sha,
    )

    forbid_ids: list[str] = []
    ask_ids: list[str] = []
    permit_ids: list[str] = []
    reasons: list[str] = []

    if policy is not None:
        for rule in policy["rules"]:
            if _rule_matches(
                rule,
                actor=clean_actor,
                profile=clean_profile,
                tool=clean_tool,
                effect_class=norm_effect,
                target_resource=clean_target,
                scope_id=clean_scope,
            ):
                eff = rule["effect"]
                if eff == "forbid":
                    forbid_ids.append(rule["id"])
                elif eff == "ask":
                    ask_ids.append(rule["id"])
                else:
                    permit_ids.append(rule["id"])
                if rule.get("reason"):
                    reasons.append(f"{rule['id']}: {rule['reason']}")

    hook_diagnostics: list[dict[str, Any]] = []
    if hooks_active and ext_mod is not None and hasattr(ext_mod, "run_action_policy_hooks"):
        base_effect = (
            "forbid"
            if (eff_escape or eff_const or forbid_ids or (policy_present and not ask_ids and not permit_ids))
            else ("ask" if ask_ids else "permit")
        )
        hook_ctx = {
            "repo_root": str(repo_root),
            "repo_id": repo_id,
            "actor": clean_actor,
            "profile": clean_profile,
            "tool": clean_tool,
            "effect_class": norm_effect,
            "target_resource": clean_target,
            "scope_id": clean_scope,
            "args_sha256": args_sha,
            "binding_sha256": binding_sha,
            "policy_present": policy_present,
        }
        hook_out = ext_mod.run_action_policy_hooks(
            {
                "effect": base_effect,
                "forbid_matched": bool(forbid_ids),
                "ask_matched": bool(ask_ids),
                "permit_matched": bool(permit_ids),
                "is_human_only_escape": eff_escape,
                "violates_constitution_or_priv": eff_const,
                "reasons": list(reasons),
            },
            context=hook_ctx,
            repo_root=repo_root,
            actor_handle=clean_actor or None,
        )
        hook_diagnostics = list(hook_out.get("extension_hooks") or ())
        if hook_out.get("violates_constitution_or_priv"):
            eff_const = True
        if hook_out.get("forbid_matched") or hook_out.get("effect") == "forbid":
            if not forbid_ids:
                forbid_ids.append("plugin_forbid")
            policy_present = True
        elif hook_out.get("ask_matched") or hook_out.get("effect") == "ask":
            if not ask_ids:
                ask_ids.append("plugin_ask")
            policy_present = True
        reasons = list(hook_out.get("reasons") or reasons)

    forbid_matched = bool(forbid_ids)
    ask_matched = bool(ask_ids)
    permit_matched = bool(permit_ids)

    approval_verdict: str | None = None
    approval_request_id = ""
    has_valid_approval = False

    if (
        not eff_escape
        and not eff_const
        and policy_present
        and not forbid_matched
        and ask_matched
        and approval_token is not None
    ):
        ap_res = consume_single_use_approval(
            repo_root,
            str(approval_token),
            actor=clean_actor,
            profile=clean_profile,
            tool=clean_tool,
            effect_class=norm_effect,
            target_resource=clean_target,
            scope_id=clean_scope,
            args=args,
            consume=bool(consume_approval),
            now=now,
        )
        approval_verdict = str(ap_res["verdict"])
        approval_request_id = str(ap_res.get("request_id") or "")
        has_valid_approval = bool(ap_res["allowed"])
        if not has_valid_approval and ap_res.get("reason"):
            reasons.append(str(ap_res["reason"]))

    verdict = evaluate_action_policy_gate(
        is_human_only_escape=eff_escape,
        violates_constitution_or_priv=eff_const,
        policy_present=policy_present,
        forbid_matched=forbid_matched,
        ask_matched=ask_matched,
        permit_matched=permit_matched,
        has_valid_approval=has_valid_approval,
    )

    if verdict == "deny_default" and not reasons:
        reasons.append(f"No permit rule matched {clean_tool!r} ({norm_effect}); default-deny enforced.")
    elif verdict == "deny_escape_tool" and not reasons:
        reasons.append("Human-only escape tool is unconditionally forbidden.")
    elif verdict == "deny_constitution" and not reasons:
        reasons.append("Action violates Layer 0.5 Constitution or PRIV-06.")
    elif verdict == "deny_forbid" and not reasons:
        reasons.append(f"Explicit forbid rule(s) matched: {', '.join(forbid_ids)}.")
    elif verdict == "ask_human" and not reasons:
        reasons.append(f"Approval required by rule(s): {', '.join(ask_ids)}.")

    if verdict in ("allow", "allow_with_approval"):
        decision_label = "permit"
    elif verdict == "ask_human":
        decision_label = "ask"
    else:
        decision_label = "forbid"

    return {
        "allowed": verdict in ("allow", "allow_with_approval"),
        "verdict": verdict,
        "decision": decision_label,
        "policy_present": policy_present,
        "actor": clean_actor,
        "profile": clean_profile,
        "tool": clean_tool,
        "effect_class": norm_effect,
        "target_resource": clean_target,
        "scope_id": clean_scope,
        "args_sha256": args_sha,
        "binding_sha256": binding_sha,
        "matched_rules": {"forbid": forbid_ids, "ask": ask_ids, "permit": permit_ids},
        "approval_verdict": approval_verdict,
        "approval_request_id": approval_request_id,
        "reasons": reasons,
        "extension_hooks": hook_diagnostics,
    }


def authorize_plugin_action(
    repo_root: Path | str,
    *,
    plugin_id: str,
    action: str,
    effect_class: str = "write",
    target_resource: str = "",
    scope_id: str = "repo_private",
    actor: str | None = None,
    profile: str = "plugin",
    args: Mapping[str, Any] | None = None,
    approval_token: str | None = None,
    consume_approval: bool = True,
    create_request_if_ask: bool = True,
    now: float | None = None,
) -> dict[str, Any]:
    """Gate a privileged external ``swarmcns.plugins`` storage/auth action through ``action_policy.yaml``.

    Normalizes the tool name to ``plugin:<plugin_id>:<action>`` and enforces exact
    policy evaluation, plugin action-policy hooks, and single-use approval tokens.
    """
    clean_pid = str(plugin_id or "").strip()
    clean_action = str(action or "").strip()
    if not clean_pid or not clean_action:
        raise ActionPolicyError("plugin_id and action must be non-empty strings.")
    tool_name = f"plugin:{clean_pid}:{clean_action}"
    eff_actor = str(actor or f"plugin:{clean_pid}").strip()
    res = evaluate_action_policy(
        repo_root,
        actor=eff_actor,
        profile=profile,
        tool=tool_name,
        effect_class=effect_class,
        target_resource=target_resource,
        scope_id=scope_id,
        args=args,
        approval_token=approval_token,
        consume_approval=consume_approval,
        now=now,
    )
    if not res["allowed"] and res["verdict"] == "ask_human" and create_request_if_ask and approval_token is None:
        req = request_action_approval(
            repo_root,
            actor=eff_actor,
            profile=profile,
            tool=tool_name,
            effect_class=effect_class,
            target_resource=target_resource,
            scope_id=scope_id,
            args=args,
            reason="; ".join(res["reasons"]),
            rule_ids=res["matched_rules"]["ask"],
            now=now,
        )
        res["approval_request_id"] = req["request_id"]
        res["approval_request"] = req
    return res


def _cli_approve_action_handler(args: Any, epic_mod: Any) -> int:
    repo = epic_mod._resolve_cli_repo_root(getattr(args, "repo", None))
    return cmd_approve_action(args, repo_root=repo)


def register_cli_subparsers(sub: Any, common: Any = None) -> Any:
    """Register ``cns approve-action`` on ``epic.py``'s root subparser action."""
    parents = [common] if common is not None else []
    ap = sub.add_parser(
        "approve-action",
        parents=parents,
        help="list, approve (mint single-use token), or deny pending action policy requests",
    )
    ap.add_argument("request_id", nargs="?", default=None, help="pending approval request ID (omit with --list)")
    ap.add_argument("--list", dest="list_requests", action="store_true", help="list pending approval requests")
    ap.add_argument("--all", dest="include_all", action="store_true", help="include approved/denied/consumed requests with --list")
    ap.add_argument("--deny", dest="deny", action="store_true", help="deny or revoke the specified approval request")
    ap.add_argument("--ttl", dest="ttl_seconds", type=int, default=None, help=f"token TTL in seconds ({MIN_APPROVAL_TTL_SECONDS}..{MAX_APPROVAL_TTL_SECONDS}, default {DEFAULT_APPROVAL_TTL_SECONDS})")
    ap.add_argument("--approver", dest="approver", default="human-owner", help="approver/actor handle (default: human-owner)")
    ap.add_argument("--reason", dest="reason", default="", help="optional approval note or denial reason")
    ap.add_argument("--repo", type=Path, default=None, help="repository root")
    ap.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    ap.set_defaults(_module_handler=_cli_approve_action_handler)
    return ap


def cmd_approve_action(args: Any, *, repo_root: Path | None = None) -> int:
    """CLI handler for ``cns approve-action``."""
    eff_root = Path(repo_root or getattr(args, "repo", None) or Path.cwd()).expanduser()
    as_json = bool(getattr(args, "as_json", False))
    req_id = str(getattr(args, "request_id", None) or "").strip()

    try:
        if bool(getattr(args, "list_requests", False)) or not req_id:
            items = list_pending_approvals(
                eff_root,
                include_all=bool(getattr(args, "include_all", False)),
            )
            if as_json:
                print(json.dumps({"ok": True, "count": len(items), "requests": items}, indent=2))
            elif not items:
                print("(no pending action approval requests)")
            else:
                for it in items:
                    print(
                        f"{it.get('request_id')}\t[{it.get('status')}]\t{it.get('tool')}\t"
                        f"effect={it.get('effect_class')}\targs_sha256={str(it.get('args_sha256') or '')[:12]}"
                    )
            return 0

        if bool(getattr(args, "deny", False)):
            res = deny_action(
                eff_root,
                req_id,
                actor=str(getattr(args, "approver", "human-owner") or "human-owner"),
                reason=str(getattr(args, "reason", "") or ""),
            )
            if as_json:
                print(json.dumps({"ok": True, "action": "denied", **res}, indent=2))
            else:
                print(f"Denied approval request {res.get('request_id')} ({res.get('tool')}).")
            return 0

        res = approve_action(
            eff_root,
            req_id,
            approver=str(getattr(args, "approver", "human-owner") or "human-owner"),
            ttl_seconds=getattr(args, "ttl_seconds", None),
            human_origin_verified=True,
            note=str(getattr(args, "reason", "") or ""),
        )
        if as_json:
            print(json.dumps({"ok": True, "action": "approved", **res}, indent=2))
        else:
            print(
                f"Approved {res.get('request_id')} ({res.get('tool')}, ttl={res.get('ttl_seconds')}s, "
                f"args_sha256={str(res.get('args_sha256') or '')[:16]}...)"
            )
            print(f"Single-use approval token (shown once): {res.get('approval_token')}")
        return 0
    except (ActionApprovalError, ActionPolicyError) as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc), "verdict": getattr(exc, "verdict", "deny_policy")}, indent=2))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2


__all__ = [
    "ACTION_APPROVALS_FILENAME",
    "ACTION_APPROVALS_LOCK_FILENAME",
    "ACTION_POLICY_FILENAME",
    "ACTION_POLICY_GATE_VERDICTS",
    "ACTION_POLICY_SCHEMA_VERSION",
    "APPROVAL_TOKEN_ARG_KEY",
    "ActionApprovalError",
    "ActionApprovalRequiredError",
    "ActionPolicyError",
    "DEFAULT_APPROVAL_TTL_SECONDS",
    "EFFECT_CLASSES",
    "MAX_APPROVAL_TTL_SECONDS",
    "MIN_APPROVAL_TTL_SECONDS",
    "POLICY_EFFECTS",
    "SINGLE_USE_APPROVAL_GATE_VERDICTS",
    "action_policy_exists",
    "approve_action",
    "authorize_plugin_action",
    "canonical_args_json",
    "cmd_approve_action",
    "compute_args_sha256",
    "compute_binding_sha256",
    "consume_single_use_approval",
    "deny_action",
    "evaluate_action_policy",
    "evaluate_action_policy_gate",
    "evaluate_single_use_approval_gate",
    "infer_scope_id",
    "infer_target_resource",
    "list_pending_approvals",
    "load_action_policy",
    "normalize_effect_class",
    "register_cli_subparsers",
    "request_action_approval",
    "resolve_action_policy_path",
    "resolve_approvals_lock_path",
    "resolve_approvals_store_path",
    "validate_and_normalize_policy",
]
