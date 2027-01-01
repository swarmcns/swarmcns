"""Strictly private local-only stream & card leak-prevention guardrails for EOS.

Pure Python 3.9+ stdlib + PyYAML + sibling EOS modules (zero network imports,
zero ``shell=True``, zero nested ``epic_lock``/``board_lock``).

Provides:
  - Declarative privacy policy loading (shared ``cns_repo_config.yaml`` merged
    with gitignored ``.eos-local/privacy_policy.yaml``).
  - Pure formalizable finite gate ``evaluate_card_privacy_gate()`` (exported to
    Lean 4 in ``CnsFormal/CardPrivacyGateMatrix.lean``).
  - Card privacy policy matching (``visibility: private``,
    ``force_private_categories``, ``force_private_streams``, ``force_private_tags``).
  - Read-only Git tracking, staging, and ``.gitignore`` enforcement
    (``check_privacy``).
  - Optional non-destructive Git ``pre-commit`` / ``pre-push`` hook installer
    (``install_privacy_hooks``).
  - Safe physical Move-to-Private helper (``move_card_to_private_stream`` &
    ``list_private_streams``).
"""

from __future__ import annotations

import fnmatch
import contextlib
import hashlib
import hmac
import inspect
import json
import logging
import os
import re
import shlex
import stat
import subprocess
import sys
import threading
import uuid
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import yaml
except ModuleNotFoundError:
    try:
        import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_yaml_fallback as yaml  # type: ignore[no-redef]

    sys.modules.setdefault("yaml", yaml)

try:
    from _atomic import atomic_write_json, atomic_write_text
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import atomic_write_json, atomic_write_text

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config

try:
    import cns_tree_index as _cns_tree_index
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_tree_index as _cns_tree_index  # type: ignore[no-redef]

try:
    import cns_secret_patterns
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_secret_patterns

_LOG = logging.getLogger(__name__)


VALID_REPO_POSTURES: tuple[str, ...] = (
    "public",
    "private_may_publish",
    "private_team",
    "local_only",
)

VALID_VISIBILITIES: tuple[str, ...] = (
    "public",
    "repo_private",
    "tracked",
    "local_private",
    "private",
)

STORAGE_TIERS: tuple[str, ...] = (
    "public_tracked",
    "repo_private_tracked",
    "local_private_gitignored",
    "hard_never_commit",
)

VISIBILITY_GATE_POSTURES: tuple[str, ...] = (
    "public",
    "private_may_publish",
    "private_team",
    "local_only",
)

VISIBILITY_GATE_CONTENT_CLASSES: tuple[str, ...] = (
    "public_safe",
    "confidential_business_or_pii",
    "local_private_only",
    "raw_credential_or_eos_local_secret",
)

VISIBILITY_GATE_SURFACES: tuple[str, ...] = (
    "git_tracked",
    "local_gitignored",
    "public_export",
)

VISIBILITY_GATE_DECISIONS: tuple[str, ...] = (
    "allow_public_tracked",
    "allow_repo_private_tracked",
    "allow_local_gitignored",
    "allow_public_export",
    "allow_human_exception",
    "deny_hard_never_commit",
    "deny_local_private_in_git",
    "deny_public_export_private",
    "deny_hard_floor",
    "deny_policy_pin_tampered",
    "deny_posture_requires_private",
)

REF_SYNC_OPS: tuple[str, ...] = (
    "pull",
    "push_lease",
    "push_board",
)

EXTENDED_REF_SYNC_OPS: tuple[str, ...] = (
    "pull",
    "push_lease",
    "push_board",
    "push_shadow",
    "push_notify",
    "push_checkpoint",
)

REF_SYNC_SCOPES: tuple[str, ...] = (
    "public",
    "repo_private",
    "local_private",
)

REF_SYNC_DECISIONS: tuple[str, ...] = (
    "allow_pull",
    "allow_push_lease",
    "allow_push_board",
    "skip_local_only_private",
    "degrade_read_only_local",
    "deny_unverified_repo",
    "deny_secret_or_priv06",
)

EXTENDED_REF_SYNC_DECISIONS: tuple[str, ...] = (
    "allow_pull",
    "allow_push_lease",
    "allow_push_board",
    "allow_push_shadow",
    "allow_push_notify",
    "allow_push_checkpoint",
    "skip_local_only_private",
    "degrade_read_only_local",
    "deny_unverified_repo",
    "deny_secret_or_priv06",
)

LIVE_SHADOW_REF_PREFIX: str = "refs/cns/live"
SCOPED_NOTIFY_REF_PREFIX: str = "refs/cns/notify"
CHECKPOINT_REF_PREFIX: str = "refs/cns/checkpoints"
_OPAQUE_SHADOW_REF_RE = re.compile(
    r"^refs/cns/live/([0-9a-f]{16})/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/([0-9a-f]{16})$"
)
_SAFE_POD_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

_LOCAL_PRIVATE_ONLY_CATEGORIES: frozenset[str] = frozenset(
    {
        "personal-phi",
        "personal-hr",
        "founder-only",
        "phi",
        "hr-private",
        "private-email",
    }
)

_REPO_PRIVATE_TEAM_CATEGORIES: frozenset[str] = frozenset(
    {
        "crm",
        "sales",
        "outreach",
        "vip",
        "partnerships_commercial",
        "salesforce",
        "hubspot",
        "ops",
        "support",
        "crisis",
        "financials",
        "legal",
        "strategy",
        "internal-comms",
        "dossiers",
        "advisory",
    }
)

_LAYER0_NON_EXCEPTABLE_RULES: frozenset[str] = frozenset(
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

_ALLOWED_EXCEPTION_SURFACES: frozenset[str] = frozenset({"cli_tty", "dashboard_human"})

DEFAULT_FORCE_PRIVATE_CATEGORIES: tuple[str, ...] = (
    "crm",
    "sales",
    "outreach",
    "vip",
    "partnerships_commercial",
    "private-email",
    "security-disclosure",
    "incident-private",
    "salesforce",
    "hubspot",
)

DEFAULT_FORCE_PRIVATE_TAGS: tuple[str, ...] = DEFAULT_FORCE_PRIVATE_CATEGORIES

SCOPED_PRIVATE_DEPARTMENTS: frozenset[str] = frozenset({"ops", "support", "crisis"})

_PRIV05_SKIP_PREFIXES: tuple[str, ...] = (
    "framework/",
    "modules/",
    "plugins/",
    "scripts/",
    "tests/",
    "docs/",
    "examples/",
    "fixtures/",
    "test_fixtures/",
    "formal/",
    "actions/",
    "instructions/",
    "eos/templates/",
    "eos/cns_templates/",
    "cns/templates/",
    "cns/cns_templates/",
    "framework/cns_templates/",
)

_PRIV05_PII_KEYS: tuple[str, ...] = ("sender_email", "reply_to")

PRIVACY_GATE_DECISIONS: tuple[str, ...] = (
    "allow_tracked",
    "allow_private_gitignored",
    "redirect_to_private_stream",
    "block_private_in_tracked_path",
    "block_private_not_gitignored",
    "block_private_staged_or_tracked",
)

DEFAULT_PRIVATE_STORAGE_ROOT = ".eos-local/private"
DEFAULT_PUBLIC_ROLE_EMAILS: frozenset[str] = frozenset({
    "support@swarmcns.ai",
    "inbox@swarmcns.ai",
})
PRIVACY_HOOK_START = "# >>> eos-privacy-hook >>>"
PRIVACY_HOOK_END = "# <<< eos-privacy-hook <<<"

_SCAN_SKIP_DIRS = frozenset(_cns_tree_index.COMMON_SCAN_SKIP_DIRS) | frozenset({
    ".hg",
    ".svn",
    ".cns-site",
    ".cns-board",
    ".cns-chat",
    ".eos-site",
    ".eos-board",
    ".eos-chat",
    ".private-provenance",
    "examples",
    "fixtures",
    "test_fixtures",
    "backups",
})

_PRIVATE_META_FILES = (
    ".cns-local/cns_local_streams.yaml",
    ".cns-local/eos_local_streams.yaml",
    ".cns-local/privacy_policy.yaml",
    ".cns-local/models.json",
    ".cns-chat/settings.json",
    "cns/cns_local_streams.yaml",
    ".eos-local/cns_local_streams.yaml",
    ".eos-local/eos_local_streams.yaml",
    ".eos-local/privacy_policy.yaml",
    ".eos-local/models.json",
    ".eos-chat/settings.json",
    "eos/cns_local_streams.yaml",
    "eos/eos_local_streams.yaml",
)


class PrivacyPolicyError(RuntimeError):
    """Raised when a privacy policy guardrail blocks a write, stage, or move operation."""

    def __init__(
        self,
        message: str,
        *,
        decision: str = "block_private_in_tracked_path",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.decision = decision
        self.details: dict[str, Any] = dict(details or {})


def evaluate_card_privacy_gate(
    matches_private_policy: bool,
    target_is_private_stream: bool,
    target_is_gitignored: bool,
    is_staged_or_tracked: bool,
    auto_redirect_enabled: bool,
) -> str:
    """Pure finite decision gate for card and stream privacy enforcement.

    Deterministic 32-state truth table (5 boolean inputs -> 6 exact decision codes):
      - Any staged or Git-tracked target that matches private policy or resides in a
        private stream fails closed with ``"block_private_staged_or_tracked"``.
      - Any private-policy card targeting a non-private (tracked) stream either
        redirects (``"redirect_to_private_stream"`` when ``auto_redirect_enabled``)
        or blocks (``"block_private_in_tracked_path"``).
      - Any target in a private stream requires ``target_is_gitignored=True``
        (``"allow_private_gitignored"`` vs ``"block_private_not_gitignored"``).
      - Non-private cards in non-private streams return ``"allow_tracked"``.
    """
    if is_staged_or_tracked and (matches_private_policy or target_is_private_stream):
        return "block_private_staged_or_tracked"
    if matches_private_policy:
        if target_is_private_stream:
            return "allow_private_gitignored" if target_is_gitignored else "block_private_not_gitignored"
        return "redirect_to_private_stream" if auto_redirect_enabled else "block_private_in_tracked_path"
    if target_is_private_stream:
        return "allow_private_gitignored" if target_is_gitignored else "block_private_not_gitignored"
    return "allow_tracked"


def evaluate_visibility_exception_gate(
    repo_posture: str,
    content_class: str,
    target_surface: str,
    policy_pin_valid: bool,
    hard_floor_blocked: bool,
    human_exception_valid: bool,
) -> str:
    """Pure 384-state finite decision gate for posture, storage tier, pin, and human exceptions.

    Deterministic 384-state truth table (4 x 4 x 3 x 2 x 2 x 2 -> 11 outcomes),
    designed for Lean 4 ``decide`` verification in ``VisibilityExceptionGateMatrix.lean``.
    """
    if repo_posture not in VISIBILITY_GATE_POSTURES:
        raise ValueError(f"Invalid repo_posture: {repo_posture!r}")
    if content_class not in VISIBILITY_GATE_CONTENT_CLASSES:
        raise ValueError(f"Invalid content_class: {content_class!r}")
    if target_surface not in VISIBILITY_GATE_SURFACES:
        raise ValueError(f"Invalid target_surface: {target_surface!r}")

    pin_ok = bool(policy_pin_valid)
    floor_blocked = bool(hard_floor_blocked)
    exc_ok = bool(human_exception_valid)

    if content_class == "raw_credential_or_eos_local_secret":
        return "deny_hard_never_commit"

    if content_class == "local_private_only":
        if target_surface == "public_export":
            return "deny_public_export_private"
        if target_surface == "git_tracked":
            return "deny_local_private_in_git"
        return "allow_local_gitignored"

    if content_class == "confidential_business_or_pii":
        if target_surface == "public_export":
            return "deny_public_export_private"
        if target_surface == "local_gitignored":
            return "allow_local_gitignored"
        if floor_blocked:
            return "deny_hard_floor"
        if not pin_ok:
            return "deny_policy_pin_tampered"
        if repo_posture in ("private_team", "local_only"):
            return "allow_repo_private_tracked"
        if exc_ok:
            return "allow_human_exception"
        return "deny_posture_requires_private"

    # content_class == "public_safe"
    if target_surface == "local_gitignored":
        return "allow_local_gitignored"
    if floor_blocked:
        return "deny_hard_floor"
    if target_surface == "public_export":
        return "allow_public_export"
    return "allow_public_tracked"


def evaluate_ref_sync_privacy_gate(
    op: str,
    repo_security_ok: bool,
    scope: str,
    posture_allows_repo_private: bool,
    has_secret_or_priv06: bool,
    remote_push_writable: bool,
) -> str:
    """Pure finite decision gate for ``refs/cns/*`` pull/push privacy & fork safety.

    Covers both the base 144-state v2.8.0 matrix (``pull``, ``push_lease``,
    ``push_board`` -> 7 outcomes) and the extended 288-state v2.14.0 matrix
    (adding ``push_shadow``, ``push_notify``, ``push_checkpoint`` -> 10 outcomes),
    exported directly to Lean 4 in ``CnsFormal/RefSyncPrivacyGateMatrix.lean``.

    Precedence (fail-closed):
      1. ``not repo_security_ok`` -> ``"deny_unverified_repo"`` (before spawning network Git).
      2. ``op == "pull"`` -> ``"allow_pull"`` (even on read-only fork remotes).
      3. ``scope == "local_private"`` or (``scope == "repo_private"`` and not
         ``posture_allows_repo_private``) -> ``"skip_local_only_private"`` (PRIV-06).
      4. ``has_secret_or_priv06`` -> ``"deny_secret_or_priv06"`` (PRIV-06 / PRIV-08).
      5. ``not remote_push_writable`` -> ``"degrade_read_only_local"`` (fork safety).
      6. ``"allow_push_lease"`` / ``"allow_push_board"`` / ``"allow_push_shadow"`` /
         ``"allow_push_notify"`` / ``"allow_push_checkpoint"``.
    """
    if op not in EXTENDED_REF_SYNC_OPS:
        raise ValueError(f"Invalid ref sync op: {op!r}")
    if scope not in REF_SYNC_SCOPES:
        raise ValueError(f"Invalid ref sync scope: {scope!r}")

    if not bool(repo_security_ok):
        return "deny_unverified_repo"
    if op == "pull":
        return "allow_pull"
    if scope == "local_private" or (scope == "repo_private" and not bool(posture_allows_repo_private)):
        return "skip_local_only_private"
    if bool(has_secret_or_priv06):
        return "deny_secret_or_priv06"
    if not bool(remote_push_writable):
        return "degrade_read_only_local"
    if op == "push_lease":
        return "allow_push_lease"
    if op == "push_board":
        return "allow_push_board"
    if op == "push_shadow":
        return "allow_push_shadow"
    if op == "push_notify":
        return "allow_push_notify"
    return "allow_push_checkpoint"


def compute_opaque_shadow_ref(
    scope_id: str,
    pod_id: str,
    slot_key: str,
    *,
    hmac_secret: bytes | str,
) -> dict[str, str]:
    """Compute an opaque live shadow ref ``refs/cns/live/<scope_hash>/<pod_id>/<hmac_slot_16>``.

    Embeds zero plaintext scope IDs, card IDs, branch names, or private symbols in the ref name.
    """
    clean_scope = str(scope_id or "").strip()
    if not clean_scope:
        raise ValueError("scope_id must be non-empty")
    clean_pod = str(pod_id or "").strip()
    if not _SAFE_POD_TOKEN_RE.fullmatch(clean_pod):
        raise ValueError(f"Invalid pod_id for shadow ref: {pod_id!r}")
    clean_slot = str(slot_key or "").strip()
    if not clean_slot:
        raise ValueError("slot_key must be non-empty")
    secret_bytes = (
        hmac_secret.encode("utf-8")
        if isinstance(hmac_secret, str)
        else bytes(hmac_secret)
    )
    if not secret_bytes:
        raise ValueError("hmac_secret must be non-empty")

    scope_hash_16 = hashlib.sha256(clean_scope.encode("utf-8")).hexdigest()[:16]
    hmac_slot_16 = hmac.new(
        secret_bytes,
        f"{clean_pod}|{clean_scope}|{clean_slot}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]
    ref_name = f"{LIVE_SHADOW_REF_PREFIX}/{scope_hash_16}/{clean_pod}/{hmac_slot_16}"
    return {
        "ref_name": ref_name,
        "scope_hash": scope_hash_16,
        "pod_id": clean_pod,
        "hmac_slot_16": hmac_slot_16,
    }


def validate_opaque_shadow_ref_name(ref_name: str) -> bool:
    """Return True iff ``ref_name`` matches ``refs/cns/live/<16-hex>/<pod_id>/<16-hex>``."""
    return bool(_OPAQUE_SHADOW_REF_RE.fullmatch(str(ref_name or "").strip()))


def route_shadow_ref_sync(
    repo_root: Path | str,
    *,
    op: str = "push_shadow",
    scope_id: str = "public",
    pod_id: str = "pod-local",
    slot_key: str = "default",
    hmac_secret: bytes | str = b"cns-shadow-default-key",
    has_secret_or_priv06: bool = False,
    remote_push_writable: bool = True,
    repo_security_ok: bool = True,
    is_public_remote: bool = False,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate extended ``RefSyncPrivacyGateMatrix`` routing for shadow, notify, and checkpoint refs."""
    clean_op = str(op or "").strip()
    if clean_op not in EXTENDED_REF_SYNC_OPS:
        raise ValueError(f"Unsupported ref sync op: {op!r}")

    clean_scope = str(scope_id or "").strip()
    if not clean_scope:
        raise ValueError("scope_id must be non-empty")

    if clean_scope in REF_SYNC_SCOPES:
        mapped_scope = clean_scope
    else:
        # Custom isolated tenant/mount/stream scopes clamp fail-closed to local_private on public remotes.
        mapped_scope = "local_private" if is_public_remote else "repo_private"

    root = Path(repo_root).expanduser().resolve()
    eff_policy = policy if isinstance(policy, dict) else load_privacy_policy(root)
    posture = str(eff_policy.get("repo_posture") or "private_may_publish").strip().lower()
    posture_allows_repo_private = bool(
        (not is_public_remote) and posture in ("private_team", "local_only")
    )

    decision = evaluate_ref_sync_privacy_gate(
        clean_op,
        bool(repo_security_ok),
        mapped_scope,
        posture_allows_repo_private,
        bool(has_secret_or_priv06),
        bool(remote_push_writable),
    )

    scope_hash_16 = hashlib.sha256(clean_scope.encode("utf-8")).hexdigest()[:16]
    clean_pod = str(pod_id or "").strip()
    if not _SAFE_POD_TOKEN_RE.fullmatch(clean_pod):
        raise ValueError(f"Invalid pod_id: {pod_id!r}")

    ref_meta: dict[str, str] = {"scope_hash": scope_hash_16, "pod_id": clean_pod}
    if clean_op == "push_shadow":
        ref_meta = compute_opaque_shadow_ref(
            clean_scope,
            clean_pod,
            slot_key,
            hmac_secret=hmac_secret,
        )
    elif clean_op == "push_notify":
        ref_meta["ref_name"] = f"{SCOPED_NOTIFY_REF_PREFIX}/{scope_hash_16}/{clean_pod}"
    elif clean_op == "push_checkpoint":
        ref_meta["ref_name"] = f"{CHECKPOINT_REF_PREFIX}/{scope_hash_16}/{clean_pod}"
    else:
        ref_meta["ref_name"] = ""

    push_allowed = decision in (
        "allow_push_lease",
        "allow_push_board",
        "allow_push_shadow",
        "allow_push_notify",
        "allow_push_checkpoint",
    )
    return {
        "ok": True,
        "op": clean_op,
        "scope_id": clean_scope,
        "mapped_scope": mapped_scope,
        "repo_posture": posture,
        "posture_allows_repo_private": posture_allows_repo_private,
        "decision": decision,
        "allowed": bool(decision == "allow_pull" if clean_op == "pull" else push_allowed),
        "push_allowed": push_allowed,
        **ref_meta,
    }


def normalize_visibility(val: Any) -> str:
    """Normalize stream/card visibility into ``public``, ``repo_private``, or ``local_private``."""
    if isinstance(val, bool):
        return "local_private" if val else "public"
    if val is None:
        return "repo_private"
    clean = str(val).strip().lower()
    if not clean:
        return "repo_private"
    if clean == "public":
        return "public"
    if clean in ("repo_private", "tracked"):
        return "repo_private"
    if clean in ("local_private", "private"):
        return "local_private"
    raise ValueError(f"Invalid visibility {val!r}; expected public, repo_private, tracked, local_private, or private")


def normalize_visibility_fail_closed(val: Any, *, context: str = "") -> str:
    """Like :func:`normalize_visibility` but clamps an unrecognized value to ``local_private`` and logs a warning."""
    try:
        return normalize_visibility(val)
    except ValueError:
        _LOG.warning(
            "Unrecognized visibility %r%s; clamping fail-closed to 'local_private'",
            val,
            f" ({context})" if context else "",
        )
        return "local_private"


def is_private_visibility(val: Any, *, include_repo_private: bool = False) -> bool:
    """Return True if ``val`` denotes private visibility (optionally including ``repo_private``)."""
    if val is None or (isinstance(val, str) and not val.strip()):
        return False
    norm = normalize_visibility(val)
    if norm == "local_private":
        return True
    if norm == "repo_private":
        return bool(include_repo_private)
    return False


def _coerce_bool(val: Any, *, field_name: str) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    raise PrivacyPolicyError(
        f"Invalid boolean value for {field_name}: {val!r}",
        decision="block_private_in_tracked_path",
        details={"field": field_name, "value": val},
    )


def _coerce_str_list(val: Any, *, field_name: str, lower: bool = True) -> list[str]:
    if val is None:
        return []
    if not isinstance(val, (list, tuple)):
        raise PrivacyPolicyError(
            f"Privacy policy field {field_name!r} must be a list of strings, got {type(val).__name__}",
            decision="block_private_in_tracked_path",
            details={"field": field_name},
        )
    out: list[str] = []
    seen: set[str] = set()
    for idx, item in enumerate(val):
        if not isinstance(item, str):
            raise PrivacyPolicyError(
                f"Privacy policy field {field_name}[{idx}] must be a string, got {type(item).__name__}",
                decision="block_private_in_tracked_path",
                details={"field": field_name, "index": idx},
            )
        clean = item.strip()
        if not clean:
            continue
        norm = clean.lower() if lower else clean
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            out.append(norm)
    return out


def _normalize_repo_rel_dir(raw: Any, *, field_name: str) -> str:
    s = str(raw or "").strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    s = s.strip("/")
    if not s:
        return DEFAULT_PRIVATE_STORAGE_ROOT
    parts = Path(s).parts
    if "\x00" in s or s.startswith("/") or s.startswith("~") or ".." in parts:
        raise PrivacyPolicyError(
            f"Privacy policy {field_name!r} path {raw!r} must be a safe repo-relative path",
            decision="block_private_in_tracked_path",
            details={"field": field_name, "value": raw},
        )
    return s


def _load_yaml_mapping(path: Path, *, label: str) -> dict[str, Any]:
    if path.is_symlink():
        raise PrivacyPolicyError(
            f"Refusing symlinked {label} at {path}",
            decision="block_private_in_tracked_path",
            details={"path": str(path)},
        )
    if not path.is_file():
        return {}
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PrivacyPolicyError(
            f"Failed to read {label} at {path}: {exc}",
            decision="block_private_in_tracked_path",
            details={"path": str(path)},
        ) from exc
    if not raw_text.strip():
        return {}
    try:
        loaded = cns_config.yaml_safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise PrivacyPolicyError(
            f"Invalid YAML in {label} ({path}): {exc}",
            decision="block_private_in_tracked_path",
            details={"path": str(path)},
        ) from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise PrivacyPolicyError(
            f"{label} ({path}) must be a YAML mapping, got {type(loaded).__name__}",
            decision="block_private_in_tracked_path",
            details={"path": str(path)},
        )
    return dict(loaded)


def _find_shared_repo_config_path(root: Path) -> Path | None:
    for cand in (
        root / "cns" / "cns_repo_config.yaml",
        root / "eos" / "cns_repo_config.yaml",
        root / "eos" / "eos_repo_config.yaml",
        root / "framework" / "cns_repo_config.yaml",
        root / "cns_repo_config.yaml",
    ):
        if cand.is_symlink() or cand.is_file():
            return cand
    return None


def _global_eos_dir() -> Path:
    for env_key in ("CNS_HOME", "CNS_GLOBAL_HOME", "EOS_HOME", "EOS_GLOBAL_HOME"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            return Path(raw).expanduser().resolve()
    raw_new = Path.home() / ".cns"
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
        cand_old = (Path.home() / ".eos").resolve()
        if cand_old.exists():
            return cand_old
    except PermissionError:
        return cand_new
    return cand_new


def _raw_global_eos_dir(*, allow_permission_error: bool = False) -> Path:
    for env_key in ("CNS_HOME", "CNS_GLOBAL_HOME", "EOS_HOME", "EOS_GLOBAL_HOME"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            return Path(raw).expanduser()
    cand_new = Path.home() / ".cns"
    cand_old = Path.home() / ".eos"
    for cand in (cand_new, cand_old):
        try:
            if cand.exists() or cand.is_symlink():
                return cand
        except PermissionError:
            if not allow_permission_error:
                raise
    return cand_new


def _resolve_git_config_path(root: Path) -> Path | None:
    git_entry = root / ".git"
    if git_entry.is_symlink():
        return None
    if git_entry.is_dir():
        cfg = git_entry / "config"
        return None if cfg.is_symlink() else (cfg if cfg.is_file() else None)
    if git_entry.is_file():
        try:
            txt = git_entry.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        if txt.startswith("gitdir:"):
            raw_gd = txt.split(":", 1)[1].strip()
            gd = Path(raw_gd)
            if not gd.is_absolute():
                gd = (root / gd).resolve()
            else:
                gd = gd.resolve()
            if gd.parent.name == "worktrees" and gd.parent.parent.name == ".git":
                cfg = gd.parent.parent / "config"
                if cfg.is_file() and not cfg.is_symlink():
                    return cfg
            cfg = gd / "config"
            if cfg.is_file() and not cfg.is_symlink():
                return cfg
    return None


def _detect_git_remote_offline(root: Path) -> bool:
    cfg = _resolve_git_config_path(root)
    if cfg is None:
        return False
    try:
        text = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(re.search(r'^\s*\[remote\s+"[^"]+"\]', text, re.MULTILINE))


def _detect_oss_signals(root: Path) -> list[str]:
    signals: list[str] = []
    for cand in ("LICENSE", "LICENSE.md", "LICENSE.txt", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md"):
        p = root / cand
        if p.is_file() and not p.is_symlink():
            signals.append(cand)
    return signals


def resolve_repo_posture(
    repo_root: Path | str,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve repository visibility posture offline without any network calls."""
    root = Path(repo_root).expanduser().resolve()
    has_remote = _detect_git_remote_offline(root)
    oss_signals = _detect_oss_signals(root)
    inferred_default = "private_may_publish" if has_remote else "local_only"

    explicit: str | None = None
    source: str | None = None
    if isinstance(policy, dict) and policy.get("repo_posture") is not None:
        raw_p = str(policy.get("repo_posture") or "").strip().lower()
        if raw_p:
            if raw_p not in VALID_REPO_POSTURES:
                raise PrivacyPolicyError(
                    f"Invalid repo_posture {raw_p!r}; expected one of {', '.join(VALID_REPO_POSTURES)}",
                    decision="block_private_in_tracked_path",
                    details={"repo_posture": raw_p},
                )
            explicit = raw_p
            source = str(policy.get("repo_posture_source") or "policy")

    if explicit is None:
        shared_path = _find_shared_repo_config_path(root)
        if shared_path is not None:
            shared_doc = _load_yaml_mapping(shared_path, label="cns_repo_config.yaml")
            shared_priv = shared_doc.get("privacy")
            if isinstance(shared_priv, dict) and shared_priv.get("repo_posture") is not None:
                raw_sp = str(shared_priv.get("repo_posture") or "").strip().lower()
                if raw_sp:
                    if raw_sp not in VALID_REPO_POSTURES:
                        raise PrivacyPolicyError(
                            f"Invalid privacy.repo_posture {raw_sp!r} in {shared_path}",
                            decision="block_private_in_tracked_path",
                            details={"repo_posture": raw_sp, "path": str(shared_path)},
                        )
                    explicit = raw_sp
                    source = "cns_repo_config"

    if explicit is not None:
        return {
            "posture": explicit,
            "source": source or "config",
            "has_remote": has_remote,
            "oss_signals": oss_signals,
            "inferred_default": inferred_default,
        }

    return {
        "posture": inferred_default,
        "source": "inferred_remote" if has_remote else "inferred_local",
        "has_remote": has_remote,
        "oss_signals": oss_signals,
        "inferred_default": inferred_default,
    }


def _extract_master_privacy_layer(
    master_policy: dict[str, Any] | None,
    *,
    posture: str | None = None,
) -> dict[str, Any]:
    """Load and normalize optional privacy settings from ``~/.eos/master_policy.yaml``."""
    if master_policy is None:
        try:
            mp = cns_config.load_master_policy()
        except Exception as exc:  # noqa: BLE001
            raise PrivacyPolicyError(
                f"Failed to load Master Policy for privacy clamping: {exc}",
                decision="block_private_in_tracked_path",
            ) from exc
    elif isinstance(master_policy, dict):
        mp = dict(master_policy)
    else:
        raise PrivacyPolicyError(
            "master_policy must be a mapping",
            decision="block_private_in_tracked_path",
        )

    out: dict[str, Any] = {
        "defaults_for_posture": {},
        "hard_floor": {},
    }
    nested = mp.get("privacy")
    if nested is not None:
        if not isinstance(nested, dict):
            raise PrivacyPolicyError(
                "privacy: section in master_policy.yaml must be a YAML mapping",
                decision="block_private_in_tracked_path",
            )
        defaults_map = nested.get("defaults_by_posture")
        if defaults_map is not None:
            if not isinstance(defaults_map, dict):
                raise PrivacyPolicyError(
                    "privacy.defaults_by_posture in master_policy.yaml must be a YAML mapping",
                    decision="block_private_in_tracked_path",
                )
            if posture and isinstance(defaults_map.get(posture), dict):
                out["defaults_for_posture"] = dict(defaults_map[posture])

        hard_floor_raw = nested.get("hard_floor")
        if hard_floor_raw is not None:
            if not isinstance(hard_floor_raw, dict):
                raise PrivacyPolicyError(
                    "privacy.hard_floor in master_policy.yaml must be a YAML mapping",
                    decision="block_private_in_tracked_path",
                )
            out["hard_floor"] = dict(hard_floor_raw)

        for k, v in nested.items():
            if k not in ("defaults_by_posture", "hard_floor"):
                out[k] = v

    for key in (
        "force_private_categories",
        "force_private_streams",
        "force_private_tags",
        "private_departments",
        "private_storage_root",
        "auto_redirect_enabled",
        "allowed_public_emails",
        "require_pin_for_private_team",
    ):
        if key in mp and mp[key] is not None and key not in out:
            out[key] = mp[key]
    return out


_PRIVACY_POLICY_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
_PRIVACY_POLICY_CACHE_LOCK = threading.Lock()
_PRIVACY_POLICY_CACHE_MAX = 128

_STREAMS_CACHE: dict[str, tuple[tuple[Any, ...], list[dict[str, Any]]]] = {}
_STREAMS_CACHE_LOCK = threading.Lock()
_STREAMS_CACHE_MAX = 128

_SHARED_REPO_CONFIG_RELS: tuple[str, ...] = (
    "cns/cns_repo_config.yaml",
    "eos/cns_repo_config.yaml",
    "eos/eos_repo_config.yaml",
    "framework/cns_repo_config.yaml",
    "cns_repo_config.yaml",
)

_LOCAL_STREAM_CONFIG_RELS: tuple[str, ...] = (
    "cns/cns_local_streams.yaml",
    "eos/cns_local_streams.yaml",
    "eos/eos_local_streams.yaml",
    ".cns-local/cns_local_streams.yaml",
    ".cns-local/eos_local_streams.yaml",
    ".eos-local/cns_local_streams.yaml",
    ".eos-local/eos_local_streams.yaml",
)

_OSS_SIGNAL_FILES: tuple[str, ...] = (
    "LICENSE",
    "LICENSE.md",
    "LICENSE.txt",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
)

_SYMLINK_SENTINEL = object()


def clear_privacy_policy_cache() -> None:
    """Clear the bounded mtime-keyed privacy policy and configured streams caches."""
    with _PRIVACY_POLICY_CACHE_LOCK:
        _PRIVACY_POLICY_CACHE.clear()
    with _STREAMS_CACHE_LOCK:
        _STREAMS_CACHE.clear()


def _policy_path_stat_token(path: Path) -> Any:
    """Return a fast stat tuple for cache keying, or ``_SYMLINK_SENTINEL`` for symlinks."""
    try:
        st = os.lstat(path)
    except PermissionError:
        return ("perm_err",)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return _SYMLINK_SENTINEL
    return (st.st_mode, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _master_policy_cache_sig() -> tuple[Any, ...] | None:
    env_sig = (
        os.environ.get("CNS_MASTER_POLICY_PATH"),
        os.environ.get("EOS_MASTER_POLICY_PATH"),
        os.environ.get("CNS_GLOBAL_HOME"),
        os.environ.get("EOS_GLOBAL_HOME"),
        os.environ.get("CNS_HOME"),
        os.environ.get("EOS_HOME"),
        os.environ.get("HOME"),
        bool(os.environ.get("PYTEST_CURRENT_TEST", "").strip()),
    )
    override = (
        os.environ.get("CNS_MASTER_POLICY_PATH", "").strip()
        or os.environ.get("EOS_MASTER_POLICY_PATH", "").strip()
    )
    allow_override = env_sig[-1]
    mp_tokens: list[Any] = []
    if override and allow_override:
        tok = _policy_path_stat_token(Path(override).expanduser())
        if tok is _SYMLINK_SENTINEL:
            return None
        mp_tokens.append(tok)
    else:
        global_home = (
            os.environ.get("CNS_GLOBAL_HOME", "").strip()
            or os.environ.get("EOS_GLOBAL_HOME", "").strip()
        )
        if global_home:
            tok = _policy_path_stat_token(Path(global_home).expanduser() / "master_policy.yaml")
            if tok is _SYMLINK_SENTINEL:
                return None
            mp_tokens.append(tok)
        else:
            for base_name in (".cns", ".eos"):
                tok = _policy_path_stat_token(Path.home() / base_name / "master_policy.yaml")
                if tok is _SYMLINK_SENTINEL:
                    return None
                mp_tokens.append(tok)
    return (env_sig, tuple(mp_tokens))


def _privacy_policy_cache_sig(root: Path) -> tuple[Any, ...] | None:
    mp_sig = _master_policy_cache_sig()
    if mp_sig is None:
        return None
    tokens: list[Any] = [mp_sig]
    for rel in (
        *_SHARED_REPO_CONFIG_RELS,
        ".cns-local",
        ".eos-local",
        ".cns-local/privacy_policy.yaml",
        ".eos-local/privacy_policy.yaml",
        ".git",
        *_OSS_SIGNAL_FILES,
    ):
        tok = _policy_path_stat_token(root / rel)
        if tok is _SYMLINK_SENTINEL:
            return None
        tokens.append(tok)
    git_cfg = _resolve_git_config_path(root)
    if git_cfg is None:
        tokens.append(None)
    else:
        gtok = _policy_path_stat_token(git_cfg)
        if gtok is _SYMLINK_SENTINEL:
            return None
        tokens.append((str(git_cfg), gtok))
    return tuple(tokens)


def _streams_cache_sig(root: Path) -> tuple[Any, ...] | None:
    tokens: list[Any] = []
    for rel in (
        *_SHARED_REPO_CONFIG_RELS,
        ".cns-local",
        ".eos-local",
        *_LOCAL_STREAM_CONFIG_RELS,
    ):
        tok = _policy_path_stat_token(root / rel)
        if tok is _SYMLINK_SENTINEL:
            return None
        tokens.append(tok)
    return tuple(tokens)


def _clone_privacy_policy(policy: dict[str, Any]) -> dict[str, Any]:
    return {
        k: list(v) if isinstance(v, list) else v
        for k, v in policy.items()
    }


def _clone_streams_list(streams: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {k: list(v) if isinstance(v, list) else v for k, v in item.items()}
        for item in streams
    ]


def load_privacy_policy(
    repo_root: Path | str,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Load merged privacy policy from repo config, ``.eos-local/privacy_policy.yaml``, and Master Policy."""
    root = Path(repo_root).expanduser().resolve()
    root_key = str(root)
    cache = _scan_cache() if master_policy is None else None
    ckey = ("privacy_policy", root_key)
    if cache is not None and ckey in cache:
        return cache[ckey]
    stat_sig = _privacy_policy_cache_sig(root) if master_policy is None else None
    if stat_sig is not None:
        with _PRIVACY_POLICY_CACHE_LOCK:
            hit = _PRIVACY_POLICY_CACHE.get(root_key)
            if hit is not None and hit[0] == stat_sig:
                res_copy = _clone_privacy_policy(hit[1])
                if cache is not None:
                    cache[ckey] = res_copy
                return res_copy
    res = _load_privacy_policy_uncached(root, master_policy=master_policy)
    if stat_sig is not None:
        post_sig = _privacy_policy_cache_sig(root)
        if post_sig == stat_sig:
            with _PRIVACY_POLICY_CACHE_LOCK:
                if root_key not in _PRIVACY_POLICY_CACHE and len(_PRIVACY_POLICY_CACHE) >= _PRIVACY_POLICY_CACHE_MAX:
                    _PRIVACY_POLICY_CACHE.pop(next(iter(_PRIVACY_POLICY_CACHE)))
                _PRIVACY_POLICY_CACHE[root_key] = (stat_sig, _clone_privacy_policy(res))
    if cache is not None:
        cache[ckey] = res
    return res


def _load_privacy_policy_uncached(
    root: Path,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    shared_path = _find_shared_repo_config_path(root)
    shared_doc = _load_yaml_mapping(shared_path, label="cns_repo_config.yaml") if shared_path else {}
    shared_raw = shared_doc.get("privacy")
    if shared_raw is None:
        shared_priv: dict[str, Any] = {}
    elif isinstance(shared_raw, dict):
        shared_priv = dict(shared_raw)
    else:
        raise PrivacyPolicyError(
            f"privacy: section in {shared_path} must be a YAML mapping",
            decision="block_private_in_tracked_path",
            details={"path": str(shared_path)},
        )

    for _ldir_name in (".cns-local", ".eos-local"):
        _ldir_cand = root / _ldir_name
        if _ldir_cand.is_symlink():
            raise PrivacyPolicyError(
                f"Refusing symlinked {_ldir_name} at {_ldir_cand}",
                decision="block_private_in_tracked_path",
                details={"path": str(_ldir_cand)},
            )
    _resolved_local_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")
    local_path = _resolved_local_dir / "privacy_policy.yaml"
    if not local_path.exists() and not local_path.is_symlink():
        _alt_local_dir = root / (".eos-local" if _resolved_local_dir.name == ".cns-local" else ".cns-local")
        _alt_local_path = _alt_local_dir / "privacy_policy.yaml"
        if _alt_local_path.is_file() or _alt_local_path.is_symlink():
            local_path = _alt_local_path
    local_doc = _load_yaml_mapping(local_path, label=f"{local_path.parent.name}/privacy_policy.yaml")
    local_nested = local_doc.get("privacy")
    if local_nested is not None and not isinstance(local_nested, dict):
        raise PrivacyPolicyError(
            f"privacy: section in {local_path} must be a YAML mapping",
            decision="block_private_in_tracked_path",
            details={"path": str(local_path)},
        )
    local_priv: dict[str, Any] = {}
    if isinstance(local_nested, dict) and len(local_doc) == 1:
        local_priv = dict(local_nested)
    else:
        local_priv = dict(local_doc)
        if isinstance(local_nested, dict):
            for k, v in local_nested.items():
                local_priv.setdefault(k, v)

    explicit_posture_hint: dict[str, Any] | None = None
    if shared_priv.get("repo_posture") is not None:
        explicit_posture_hint = {
            "repo_posture": shared_priv.get("repo_posture"),
            "repo_posture_source": "cns_repo_config",
        }
    elif local_priv.get("repo_posture") is not None:
        explicit_posture_hint = {
            "repo_posture": local_priv.get("repo_posture"),
            "repo_posture_source": "local_privacy_policy",
        }
    posture_info = resolve_repo_posture(root, policy=explicit_posture_hint)

    master_priv = _extract_master_privacy_layer(master_policy, posture=posture_info["posture"])
    defaults_layer = dict(master_priv.get("defaults_for_posture") or {})
    hard_floor_layer = dict(master_priv.get("hard_floor") or {})

    categories: list[str] = []
    streams_pats: list[str] = []
    tags: list[str] = []
    private_departments: list[str] = []
    allowed_public_emails: list[str] = []
    hard_floor_categories: list[str] = []
    hard_floor_streams: list[str] = []
    hard_floor_tags: list[str] = []
    hard_floor_departments: list[str] = []

    def _extend_unique(target: list[str], additions: list[str]) -> None:
        seen = {x.lower() for x in target}
        for item in additions:
            if item.lower() not in seen:
                seen.add(item.lower())
                target.append(item)

    for layer in (defaults_layer, shared_priv, local_priv, master_priv, hard_floor_layer):
        _extend_unique(
            categories,
            _coerce_str_list(layer.get("force_private_categories"), field_name="force_private_categories", lower=True),
        )
        _extend_unique(
            streams_pats,
            _coerce_str_list(layer.get("force_private_streams"), field_name="force_private_streams", lower=False),
        )
        _extend_unique(
            tags,
            _coerce_str_list(layer.get("force_private_tags"), field_name="force_private_tags", lower=True),
        )
        _extend_unique(
            private_departments,
            _coerce_str_list(layer.get("private_departments"), field_name="private_departments", lower=True),
        )

    for layer in (defaults_layer, shared_priv, local_priv):
        _extend_unique(
            allowed_public_emails,
            _coerce_str_list(layer.get("allowed_public_emails"), field_name="allowed_public_emails", lower=True),
        )

    if hard_floor_layer:
        _extend_unique(
            hard_floor_categories,
            _coerce_str_list(hard_floor_layer.get("force_private_categories"), field_name="hard_floor.force_private_categories", lower=True),
        )
        _extend_unique(
            hard_floor_streams,
            _coerce_str_list(hard_floor_layer.get("force_private_streams"), field_name="hard_floor.force_private_streams", lower=False),
        )
        _extend_unique(
            hard_floor_tags,
            _coerce_str_list(hard_floor_layer.get("force_private_tags"), field_name="hard_floor.force_private_tags", lower=True),
        )
        _extend_unique(
            hard_floor_departments,
            _coerce_str_list(hard_floor_layer.get("private_departments"), field_name="hard_floor.private_departments", lower=True),
        )

    storage_root = DEFAULT_PRIVATE_STORAGE_ROOT
    for layer in (defaults_layer, shared_priv, local_priv, master_priv, hard_floor_layer):
        if "private_storage_root" in layer and layer["private_storage_root"] is not None:
            storage_root = _normalize_repo_rel_dir(layer["private_storage_root"], field_name="private_storage_root")

    auto_redirect = False
    for layer in (defaults_layer, shared_priv, local_priv):
        if "auto_redirect_enabled" in layer and layer["auto_redirect_enabled"] is not None:
            auto_redirect = _coerce_bool(layer["auto_redirect_enabled"], field_name="auto_redirect_enabled")
    for clamp_layer in (master_priv, hard_floor_layer):
        if "auto_redirect_enabled" in clamp_layer and clamp_layer["auto_redirect_enabled"] is not None:
            master_redir = _coerce_bool(clamp_layer["auto_redirect_enabled"], field_name="auto_redirect_enabled")
            if not master_redir:
                auto_redirect = False

    strict_pinning = False
    for layer in (shared_priv, local_priv, master_priv, hard_floor_layer):
        for pk in ("strict_pinning", "require_pin_for_private_team"):
            if pk in layer and layer[pk] is not None:
                if _coerce_bool(layer[pk], field_name=pk):
                    strict_pinning = True

    return {
        "repo_posture": posture_info["posture"],
        "repo_posture_source": posture_info["source"],
        "has_remote": posture_info["has_remote"],
        "oss_signals": posture_info["oss_signals"],
        "inferred_default_posture": posture_info["inferred_default"],
        "force_private_categories": categories,
        "force_private_streams": streams_pats,
        "force_private_tags": tags,
        "private_departments": private_departments,
        "allowed_public_emails": allowed_public_emails,
        "hard_floor_categories": hard_floor_categories,
        "hard_floor_streams": hard_floor_streams,
        "hard_floor_tags": hard_floor_tags,
        "hard_floor_departments": hard_floor_departments,
        "strict_pinning": strict_pinning,
        "builtin_force_private_categories": list(DEFAULT_FORCE_PRIVATE_CATEGORIES),
        "builtin_force_private_tags": list(DEFAULT_FORCE_PRIVATE_TAGS),
        "scoped_private_departments": sorted(SCOPED_PRIVATE_DEPARTMENTS),
        "private_storage_root": storage_root,
        "auto_redirect_enabled": auto_redirect,
    }


def _rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _infer_epic_category(epic_id: str, rel_path: str) -> str:
    upper_id = epic_id.upper()
    upper_path = rel_path.upper()
    if "_CRM" in upper_id or "/CRM/" in upper_path:
        return "crm"
    if "_IDE" in upper_id:
        return "ideas"
    if "_WCH" in upper_id:
        return "watchlist"
    if "_NOT" in upper_id:
        return "notes"
    if "_MKT" in upper_id:
        return "marketing"
    if "_TIM" in upper_id or "ADVISORY" in upper_path:
        return "advisory"
    return "epics"


_SCAN_SCOPE = threading.local()


@contextlib.contextmanager
def repo_scan_scope() -> Any:
    """Memoize repo-wide derived data (streams, stream paths, PRIV-06 epic scope) for one audit pass.

    Scanning N epics otherwise re-derives the same repo-wide tables once per card or
    epic (O(N^2)). The cache is thread-local, re-entrant (only the outermost scope owns
    it), and discarded on exit, so it never serves stale data across separate calls.
    """
    owner = getattr(_SCAN_SCOPE, "cache", None) is None
    if owner:
        _SCAN_SCOPE.cache = {}
    try:
        yield
    finally:
        if owner:
            _SCAN_SCOPE.cache = None


def _scan_cache() -> dict[Any, Any] | None:
    return getattr(_SCAN_SCOPE, "cache", None)


def _load_all_configured_streams(root: Path) -> list[dict[str, Any]]:
    """Load streams from repo config, ``eos/cns_local_streams.yaml``, and ``.eos-local/cns_local_streams.yaml``."""
    root_key = str(root)
    cache = _scan_cache()
    ckey = ("streams", root_key)
    if cache is not None and ckey in cache:
        return cache[ckey]
    stat_sig = _streams_cache_sig(root)
    if stat_sig is not None:
        with _STREAMS_CACHE_LOCK:
            hit = _STREAMS_CACHE.get(root_key)
            if hit is not None and hit[0] == stat_sig:
                res_copy = _clone_streams_list(hit[1])
                if cache is not None:
                    cache[ckey] = res_copy
                return res_copy
    res = _load_all_configured_streams_uncached(root)
    if stat_sig is not None:
        post_sig = _streams_cache_sig(root)
        if post_sig == stat_sig:
            with _STREAMS_CACHE_LOCK:
                if root_key not in _STREAMS_CACHE and len(_STREAMS_CACHE) >= _STREAMS_CACHE_MAX:
                    _STREAMS_CACHE.pop(next(iter(_STREAMS_CACHE)))
                _STREAMS_CACHE[root_key] = (stat_sig, _clone_streams_list(res))
    if cache is not None:
        cache[ckey] = res
    return res


def _load_all_configured_streams_uncached(root: Path) -> list[dict[str, Any]]:
    streams_by_id: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _merge(raw_list: Any, *, default_private: bool, source: str) -> None:
        if not isinstance(raw_list, list):
            return
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            item = dict(entry)
            for _pk in ("private", "is_private", "local_private"):
                if _pk in item and item[_pk] is not None:
                    item[_pk] = _is_truthy_private_flag(item[_pk])
            has_priv_flag = _has_explicit_local_private_flag(item)
            if "visibility" in item and item["visibility"] is not None:
                try:
                    norm_s_vis = normalize_visibility(item["visibility"])
                except ValueError:
                    if _is_isolated_visibility(item["visibility"]):
                        norm_s_vis = str(item["visibility"]).strip().lower()
                    else:
                        norm_s_vis = normalize_visibility_fail_closed(
                            item["visibility"], context=f"configured stream {str(item.get('id') or '<unnamed>')!r}"
                        )
                        item["_visibility_invalid"] = str(item["visibility"])
                item["_normalized_visibility"] = norm_s_vis
                if "private" not in item:
                    item["private"] = has_priv_flag or norm_s_vis == "local_private"
            elif "private" not in item and default_private:
                item["private"] = True
                item["_normalized_visibility"] = "local_private"
            elif has_priv_flag:
                item["private"] = True
                item["_normalized_visibility"] = "local_private"
            item["_source"] = source
            sid = str(item.get("id") or "").strip()
            if sid and sid in seen_ids:
                streams_by_id[:] = [s for s in streams_by_id if str(s.get("id") or "").strip() != sid]
            if sid:
                seen_ids.add(sid)
            streams_by_id.append(item)

    shared_cfg = _find_shared_repo_config_path(root)
    if shared_cfg is not None:
        doc = _load_yaml_mapping(shared_cfg, label=shared_cfg.name)
        _merge(doc.get("streams"), default_private=False, source=str(shared_cfg))

    for local_rel in (
        "cns/cns_local_streams.yaml",
        "eos/cns_local_streams.yaml",
        "eos/eos_local_streams.yaml",
        ".cns-local/cns_local_streams.yaml",
        ".cns-local/eos_local_streams.yaml",
        ".eos-local/cns_local_streams.yaml",
        ".eos-local/eos_local_streams.yaml",
    ):
        local_p = root / local_rel
        if local_p.is_symlink() or local_p.is_file():
            doc = _load_yaml_mapping(local_p, label=local_rel)
            _merge(doc.get("streams"), default_private=True, source=str(local_p))

    return streams_by_id


def _stream_paths(raw_stream: dict[str, Any], root: Path) -> list[str]:
    cache = _scan_cache()
    if cache is None:
        return _stream_paths_uncached(raw_stream, root)
    ckey = ("stream_paths", id(raw_stream), str(root))
    hit = cache.get(ckey)
    # Hold a reference to ``raw_stream`` so its ``id`` cannot be recycled within the scope.
    if hit is None or hit[0] is not raw_stream:
        hit = (raw_stream, _stream_paths_uncached(raw_stream, root))
        cache[ckey] = hit
    return list(hit[1])


def _stream_paths_uncached(raw_stream: dict[str, Any], root: Path) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    raw_candidates: list[str] = []
    if raw_stream.get("path"):
        raw_candidates.append(str(raw_stream["path"]))
    if isinstance(raw_stream.get("paths"), (list, tuple)):
        for p in raw_stream["paths"]:
            if p:
                raw_candidates.append(str(p))
    for cand in raw_candidates:
        s = cand.strip().replace("\\", "/")
        if not s or "\x00" in s:
            continue
        p = (root / s).resolve()
        if not p.is_relative_to(root.resolve()):
            continue
        rel = _rel_posix(p, root)
        if rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def _is_under_private_storage(path: Path, root: Path, policy: dict[str, Any]) -> bool:
    try:
        res = path.resolve()
        r_root = root.resolve()
    except OSError:
        return False
    bases = [
        r_root / ".cns-local" / "streams",
        r_root / ".cns-local" / "private",
        r_root / ".eos-local" / "streams",
        r_root / ".eos-local" / "private",
        r_root / str(policy.get("private_storage_root") or DEFAULT_PRIVATE_STORAGE_ROOT),
        r_root / "internal" / "private",
        r_root / "internal" / "founder-private",
    ]
    for base in bases:
        try:
            if res.is_relative_to(base.resolve()):
                return True
        except OSError:
            continue
    return False


def _resolve_stream_for_epic(
    epic_dir: Path,
    root: Path,
    configured_streams: list[dict[str, Any]],
) -> dict[str, Any] | None:
    resolved_ep = epic_dir.resolve()
    resolved_root = root.resolve()
    best_stream: dict[str, Any] | None = None
    best_key: tuple[int, int] = (-1, -1)
    for s, target in _stream_targets(configured_streams, resolved_root):
        if resolved_ep == target or resolved_ep.is_relative_to(target):
            cand_key = (
                len(target.parts),
                1 if _has_explicit_local_private_flag(s) else 0,
            )
            if cand_key > best_key:
                best_key = cand_key
                best_stream = s
    return best_stream


def _stream_targets(
    configured_streams: list[dict[str, Any]],
    resolved_root: Path,
) -> list[tuple[dict[str, Any], Path]]:
    """Resolved ``(stream, absolute target)`` pairs; memoized inside :func:`repo_scan_scope`."""

    def _compute() -> list[tuple[dict[str, Any], Path]]:
        return [
            (s, (resolved_root / rel_p).resolve())
            for s in configured_streams
            for rel_p in _stream_paths(s, resolved_root)
        ]

    cache = _scan_cache()
    if cache is None:
        return _compute()
    ckey = ("stream_targets", id(configured_streams), str(resolved_root))
    hit = cache.get(ckey)
    if hit is None or hit[0] is not configured_streams:
        hit = (configured_streams, _compute())
        cache[ckey] = hit
    return hit[1]


def is_epic_meta_private(epic_root: Path | str) -> bool:
    """Return True if ``<epic_root>/_cns/EPIC.md`` (or legacy ``_eos/EPIC.md``) declares ``private: true`` or ``visibility: private``.

    Fails closed (returns True) on symlinked ``EPIC.md``, malformed YAML front matter,
    or unreadable files so a syntax error never exposes a private epic as public.
    """
    try:
        ep_dir = Path(epic_root).expanduser().resolve()
        ep_md = None
        for meta_name in ("_cns", "_eos"):
            cand_md = ep_dir / meta_name / "EPIC.md"
            if cand_md.is_symlink():
                return True
            if cand_md.is_file() and ep_md is None:
                ep_md = cand_md
        if ep_md is None:
            return False
        raw = ep_md.read_text(encoding="utf-8", errors="strict")
        if not raw.startswith("---"):
            return False
        parts = raw.split("---", 2)
        if len(parts) < 3:
            return True
        if not parts[1].strip():
            return False
        fm = cns_config.yaml_safe_load(parts[1])
        if not isinstance(fm, dict):
            return True
        if _has_explicit_local_private_flag(fm):
            return True
        raw_vis = fm.get("visibility")
        if raw_vis is True:
            return True
        vis = str(raw_vis or "").strip().lower()
        return vis in ("private", "local_private", "true", "yes", "1")
    except Exception:  # noqa: BLE001 - fail closed on parse/IO errors
        return True


def is_epic_in_private_stream(
    repo_root: Path | str,
    epic_root: Path | str,
    *,
    policy: dict[str, Any] | None = None,
    configured_streams: list[dict[str, Any]] | None = None,
) -> bool:
    """Return True if ``epic_root`` belongs to a ``private: true`` stream, private storage root, or private ``EPIC.md``."""
    cache = _scan_cache() if configured_streams is None else None
    ckey = ("epic_in_priv_stream", str(repo_root), str(epic_root), id(policy) if policy is not None else 0)
    if cache is not None:
        hit = cache.get(ckey)
        if hit is not None and hit[0] is policy:
            return hit[1]
    root = Path(repo_root).expanduser().resolve()
    ep_dir = Path(epic_root).expanduser().resolve()
    if is_epic_meta_private(ep_dir):
        if cache is not None:
            cache[ckey] = (policy, True)
        return True
    eff_policy = policy if policy is not None else load_privacy_policy(root)
    eff_streams = configured_streams if configured_streams is not None else _load_all_configured_streams(root)
    owning_stream = _resolve_stream_for_epic(ep_dir, root, eff_streams)
    res = (
        _has_explicit_local_private_flag(owning_stream)
        or _is_under_private_storage(ep_dir, root, eff_policy)
    )
    if cache is not None:
        cache[ckey] = (policy, res)
    return res


def _run_git(root: Path, args: list[str], *, input_bytes: bytes | None = None, timeout: int = 10) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        input=input_bytes,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _is_git_repo(root: Path) -> bool:
    try:
        try:
            import cns_worktree as _cns_wt
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
    except ImportError:
        _cns_wt = None
    if _cns_wt is not None:
        try:
            if _cns_wt.resolve_git_common_dir(root) is None:
                return False
        except Exception:
            return False
    try:
        proc = _run_git(root, ["rev-parse", "--is-inside-work-tree"], timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and proc.stdout.decode("utf-8", errors="replace").strip() == "true"


_GIT_TRACKED_CACHE: dict[str, tuple[tuple[Any, ...], tuple[bool, frozenset[str], frozenset[str]]]] = {}
_GIT_TRACKED_CACHE_LOCK = threading.Lock()
_GIT_TRACKED_CACHE_MAX = 128


def clear_git_tracked_cache() -> None:
    """Clear the bounded stat-keyed ``git ls-files`` / staged-files cache."""
    with _GIT_TRACKED_CACHE_LOCK:
        _GIT_TRACKED_CACHE.clear()


def _lstat_sig(path: Path) -> tuple[int, int, int, int] | None:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return (st.st_mode, st.st_ino, st.st_size, st.st_mtime_ns)


def _git_tracked_cache_sig(root: Path) -> tuple[str, tuple[Any, ...]] | None:
    try:
        resolved = root.resolve(strict=False)
    except OSError:
        return None
    git_env_sig = (
        os.environ.get("GIT_DIR"),
        os.environ.get("GIT_INDEX_FILE"),
        os.environ.get("GIT_WORK_TREE"),
        os.environ.get("GIT_COMMON_DIR"),
    )
    if any(val is not None for val in git_env_sig):
        # External Git env overrides can mutate state outside resolved/.git; probe live.
        return None
    dot_git = resolved / ".git"
    dg_sig = _lstat_sig(dot_git)
    if dg_sig is None or stat.S_ISLNK(dg_sig[0]):
        return None
    if stat.S_ISDIR(dg_sig[0]):
        git_dir = dot_git
    else:
        # Linked worktree gitfiles and non-dir entries probe live (zero extra raw file IO).
        return None
    cd_sig = _lstat_sig(git_dir / "commondir")
    if cd_sig is not None:
        # Repos with a commondir redirect can repoint outside git_dir; probe live (zero extra raw file IO).
        return None
    home_env = os.environ.get("HOME")
    home_markers_sig: tuple[bool, ...] | None = None
    home_resolved: Path | None = None
    if home_env:
        try:
            home_resolved = Path(os.path.realpath(os.path.expanduser(home_env)))
        except OSError:
            return None
    else:
        try:
            home_resolved = Path(os.path.realpath(os.fspath(Path.home())))
        except (OSError, RuntimeError):
            home_resolved = None
    if home_resolved is not None and resolved == home_resolved:
        try:
            try:
                import cns_worktree as _cns_wt
            except ImportError:  # pragma: no cover - package-relative fallback
                from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
        except ImportError:
            return None
        markers = _cns_wt._EXPLICIT_HOME_CNS_MARKERS
        home_markers_sig = tuple(_cns_wt._has_marker_file(resolved, (parts,)) for parts in markers)
    # Key on HOME/markers, Git env overrides, and index + HEAD (+ git dir/dotgit inode/mtime/size)
    # so any git add/rm/commit/switch or HOME/marker/env change atomically invalidates the entry.
    sig = (
        home_env,
        home_markers_sig,
        git_env_sig,
        dg_sig,
        _lstat_sig(git_dir / "index"),
        _lstat_sig(git_dir / "HEAD"),
        cd_sig,
        _lstat_sig(git_dir / "info" / "exclude"),
    )
    return str(resolved), sig


def _git_tracked_and_staged_files(root: Path) -> tuple[bool, set[str], set[str]]:
    cache_info = _git_tracked_cache_sig(root)
    if cache_info is not None:
        cache_key, cache_sig = cache_info
        with _GIT_TRACKED_CACHE_LOCK:
            cached = _GIT_TRACKED_CACHE.get(cache_key)
            if cached is not None and cached[0] == cache_sig:
                ok_c, tr_c, st_c = cached[1]
                return ok_c, set(tr_c), set(st_c)
    if not _is_git_repo(root):
        return False, set(), set()
    tracked: set[str] = set()
    staged: set[str] = set()

    ls_proc = _run_git(root, ["-c", "core.quotepath=false", "ls-files", "-z"])
    if ls_proc.returncode == 0:
        for raw in ls_proc.stdout.split(b"\x00"):
            if raw:
                tracked.add(raw.decode("utf-8", errors="replace").replace("\\", "/"))

    diff_proc = _run_git(
        root,
        ["-c", "core.quotepath=false", "diff", "--cached", "--name-only", "--relative", "-z", "--diff-filter=ACMRT"],
    )
    if diff_proc.returncode == 0:
        for raw in diff_proc.stdout.split(b"\x00"):
            if raw:
                staged.add(raw.decode("utf-8", errors="replace").replace("\\", "/"))

    if cache_info is not None and ls_proc.returncode == 0 and diff_proc.returncode == 0:
        cache_key, cache_sig = cache_info
        post_info = _git_tracked_cache_sig(root)
        # Only cache if index/HEAD did not mutate concurrently during subprocess calls.
        if post_info is not None and post_info[1] == cache_sig:
            with _GIT_TRACKED_CACHE_LOCK:
                if cache_key not in _GIT_TRACKED_CACHE and len(_GIT_TRACKED_CACHE) >= _GIT_TRACKED_CACHE_MAX:
                    _GIT_TRACKED_CACHE.pop(next(iter(_GIT_TRACKED_CACHE)))
                _GIT_TRACKED_CACHE[cache_key] = (cache_sig, (True, frozenset(tracked), frozenset(staged)))
    return True, tracked, staged


def _git_check_ignored_with_error(root: Path, rel_paths: list[str]) -> tuple[set[str], str | None]:
    clean_paths = [p for p in rel_paths if p and p != "."]
    if not clean_paths:
        return set(), None
    payload = ("\x00".join(clean_paths) + "\x00").encode("utf-8")
    try:
        proc = _run_git(root, ["-c", "core.quotepath=false", "check-ignore", "-z", "--stdin"], input_bytes=payload)
    except (OSError, subprocess.SubprocessError) as exc:
        return set(), f"git check-ignore subprocess failed: {exc}"
    if proc.returncode not in (0, 1):
        err_detail = (proc.stderr or b"").decode("utf-8", errors="replace").strip().splitlines()
        snippet = err_detail[0][:200] if err_detail else "no stderr output"
        return set(), f"git check-ignore exited with status {proc.returncode}: {snippet}"
    ignored: set[str] = set()
    for raw in proc.stdout.split(b"\x00"):
        if raw:
            ignored.add(raw.decode("utf-8", errors="replace").replace("\\", "/"))
    return ignored, None


def _git_check_ignored(root: Path, rel_paths: list[str]) -> set[str]:
    ignored, _err = _git_check_ignored_with_error(root, rel_paths)
    return ignored


def _path_has_tracked_or_staged_files(rel_path: str, tracked_or_staged: set[str]) -> list[str]:
    norm = rel_path.strip("/")
    if not norm or norm == ".":
        return sorted(tracked_or_staged)
    prefix = norm + "/"
    return sorted(f for f in tracked_or_staged if f == norm or f.startswith(prefix))


def _is_valid_isolated_scope_id(value: str) -> bool:
    """Validate an isolated ScopeId (``mount:*``/``tenant:*``/``stream:*``) via ``cns_storage``.

    Lazy-imported so default ``git_plain`` CLI invocations avoid unnecessary startup imports
    while keeping a single canonical validator (zero ``sqlite3``/``entry_points`` overhead).
    """
    try:
        import cns_storage as _cs
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs
    return bool(_cs.is_valid_scope_id(value))


def _is_isolated_visibility(value: Any) -> bool:
    """Return True if ``value`` is a valid isolated ScopeId (``mount:*``/``tenant:*``/``stream:*``)."""
    if not isinstance(value, str):
        return False
    clean = value.strip().lower()
    return clean.startswith(("mount:", "tenant:", "stream:")) and _is_valid_isolated_scope_id(clean)


def _explain_private_policy_match(
    *,
    visibility: str | None = None,
    stream_id: str | None = None,
    stream_category: str | None = None,
    stream_type: str | None = None,
    department: str | None = None,
    source_visibility: str | None = None,
    tags: list[str] | tuple[str, ...] | None = None,
    card_meta: dict[str, Any] | None = None,
    policy: dict[str, Any] | None = None,
    repo_root: Path | str | None = None,
    _inferred_category: str | None = None,
) -> list[str]:
    eff_policy = policy
    if eff_policy is None:
        if repo_root is not None:
            eff_policy = load_privacy_policy(repo_root)
        else:
            eff_policy = {
                "repo_posture": "private_may_publish",
                "repo_posture_source": "default",
                "force_private_categories": [],
                "force_private_streams": [],
                "force_private_tags": [],
                "private_departments": [],
                "hard_floor_categories": [],
                "hard_floor_streams": [],
                "hard_floor_tags": [],
                "hard_floor_departments": [],
                "builtin_force_private_categories": list(DEFAULT_FORCE_PRIVATE_CATEGORIES),
                "builtin_force_private_tags": list(DEFAULT_FORCE_PRIVATE_TAGS),
                "scoped_private_departments": sorted(SCOPED_PRIVATE_DEPARTMENTS),
                "private_storage_root": DEFAULT_PRIVATE_STORAGE_ROOT,
                "auto_redirect_enabled": False,
            }

    meta = card_meta or {}
    eff_vis = visibility if visibility is not None else meta.get("visibility")
    eff_stream = stream_id if stream_id is not None else meta.get("stream")
    eff_tags = tags if tags is not None else (meta.get("tags") or [])
    eff_dept = department if department is not None else meta.get("department")
    eff_src_vis = source_visibility if source_visibility is not None else meta.get("source_visibility")
    eff_stype = stream_type if stream_type is not None else meta.get("stream_type")

    posture = str(eff_policy.get("repo_posture") or "private_may_publish").strip().lower()
    posture_source = str(eff_policy.get("repo_posture_source") or "default").strip().lower()
    explicit_team_or_local = posture in ("private_team", "local_only") and posture_source in (
        "cns_repo_config",
        "local_privacy_policy",
        "policy",
        "pin",
    )

    eff_cat = stream_category
    stream_vis: str | None = None
    stream_priv_flag: bool | None = None
    if eff_stream and repo_root is not None:
        root = Path(repo_root).expanduser().resolve()
        for s in _load_all_configured_streams(root):
            if str(s.get("id") or "").strip().lower() == str(eff_stream).strip().lower():
                if not eff_cat:
                    eff_cat = str(s.get("category") or "").strip()
                if not eff_stype:
                    eff_stype = str(s.get("stream_type") or s.get("type") or s.get("kind") or "").strip()
                if "visibility" in s and s["visibility"] is not None:
                    if _is_isolated_visibility(s["visibility"]):
                        stream_vis = "local_private"
                    else:
                        stream_vis = normalize_visibility_fail_closed(
                            s["visibility"], context=f"stream {str(eff_stream)!r} visibility"
                        )
                if "private" in s or _has_explicit_local_private_flag(s):
                    stream_priv_flag = _has_explicit_local_private_flag(s)
                break

    reasons: list[str] = []
    vis_low = str(eff_vis or "").strip().lower()
    if vis_low in ("private", "local_private"):
        reasons.append(f"visibility is {vis_low!r}")
    elif vis_low == "repo_private":
        if not explicit_team_or_local and posture in ("public", "private_may_publish"):
            reasons.append(f"visibility 'repo_private' is blocked in {posture!r} posture")
        elif posture in ("public", "private_may_publish"):
            reasons.append(f"visibility 'repo_private' is blocked in {posture!r} posture")
    elif _is_isolated_visibility(eff_vis):
        reasons.append(f"visibility is non-public ({vis_low!r})")
    elif eff_vis is not None and vis_low not in ("", "public", "tracked"):
        # Unrecognized (or non-string) visibility never classifies as public: clamp fail-closed.
        if normalize_visibility_fail_closed(eff_vis, context="card/stream privacy classification") == "local_private":
            reasons.append(f"visibility {vis_low!r} is unrecognized (clamped fail-closed to local_private)")

    if stream_vis == "local_private" or stream_priv_flag is True:
        reasons.append(f"stream {eff_stream!r} is local_private")
    elif stream_vis == "repo_private" and posture in ("public", "private_may_publish"):
        reasons.append(f"stream {eff_stream!r} visibility 'repo_private' is blocked in {posture!r} posture")

    src_vis_low = str(eff_src_vis or "").strip().lower()
    if src_vis_low == "private_email":
        reasons.append("source_visibility is 'private_email'")

    raw_scope_id = meta.get("scope_id")
    if raw_scope_id is not None:
        scope_id_str = str(raw_scope_id).strip()
        scope_id_low = scope_id_str.lower()
        if scope_id_low and scope_id_low not in ("public", "tracked"):
            if scope_id_low in ("private", "local_private"):
                reasons.append(f"scope_id is {scope_id_str!r}")
            elif scope_id_low == "repo_private":
                if posture in ("public", "private_may_publish"):
                    reasons.append(f"scope_id 'repo_private' is blocked in {posture!r} posture")
            else:
                # Non-public scope_id (e.g. mount:*, tenant:*, or unrecognized) never classifies as public.
                reasons.append(f"scope_id is non-public ({scope_id_str!r})")

    if _is_truthy_private_flag(meta.get("is_private")):
        reasons.append("is_private is true")
    if _is_truthy_private_flag(meta.get("private")):
        reasons.append("private is true")
    if _is_truthy_private_flag(meta.get("local_private")):
        reasons.append("local_private is true")

    if meta.get("private_department") is True:
        reasons.append("private_department is true")

    builtin_cats = [str(c).strip().lower() for c in (eff_policy.get("builtin_force_private_categories") or []) if str(c).strip()]
    builtin_tags = [str(t).strip().lower() for t in (eff_policy.get("builtin_force_private_tags") or []) if str(t).strip()]
    scoped_depts = {str(d).strip().lower() for d in (eff_policy.get("scoped_private_departments") or []) if str(d).strip()}
    priv_depts = [str(d).strip().lower() for d in (eff_policy.get("private_departments") or []) if str(d).strip()]
    cfg_cats = [str(c).strip().lower() for c in (eff_policy.get("force_private_categories") or []) if str(c).strip()]

    hard_cats = [str(c).strip().lower() for c in (eff_policy.get("hard_floor_categories") or []) if str(c).strip()]
    hard_tags = [str(t).strip().lower() for t in (eff_policy.get("hard_floor_tags") or []) if str(t).strip()]
    hard_streams = [str(s).strip().lower() for s in (eff_policy.get("hard_floor_streams") or []) if str(s).strip()]
    hard_depts = [str(d).strip().lower() for d in (eff_policy.get("hard_floor_departments") or []) if str(d).strip()]

    def _allowed_as_repo_private(token: str) -> bool:
        if not explicit_team_or_local:
            return False
        t = token.strip().lower()
        if not t or t in _LOCAL_PRIVATE_ONLY_CATEGORIES:
            return False
        if any(fnmatch.fnmatchcase(t, hc) for hc in (*hard_cats, *hard_depts, *hard_tags)):
            return False
        return t in _REPO_PRIVATE_TEAM_CATEGORIES

    dept_low = str(eff_dept or "").strip().lower()
    if dept_low:
        if any(fnmatch.fnmatchcase(dept_low, hd) for hd in hard_depts) or dept_low in _LOCAL_PRIVATE_ONLY_CATEGORIES:
            reasons.append(f"department {dept_low!r} is locked by hard floor")
        elif dept_low in scoped_depts:
            if not _allowed_as_repo_private(dept_low):
                reasons.append(f"department {dept_low!r} is in scoped private departments")
        else:
            for pat in [*builtin_cats, *cfg_cats, *priv_depts]:
                if fnmatch.fnmatchcase(dept_low, pat) and not _allowed_as_repo_private(dept_low):
                    reasons.append(f"department {dept_low!r} matches private policy {pat!r}")
                    break

    stype_low = str(eff_stype or "").strip().lower()
    if stype_low:
        if stype_low == "triage_inbox":
            reasons.append(f"stream_type {stype_low!r} requires private isolation")
        elif any(fnmatch.fnmatchcase(stype_low, hc) for hc in (*hard_cats, *hard_depts)) or stype_low in _LOCAL_PRIVATE_ONLY_CATEGORIES:
            reasons.append(f"stream_type {stype_low!r} is locked by hard floor")
        elif stream_vis != "public":
            if stype_low in scoped_depts:
                if not _allowed_as_repo_private(stype_low):
                    reasons.append(f"stream_type {stype_low!r} requires private isolation")
            else:
                for pat in [*builtin_cats, *cfg_cats]:
                    if fnmatch.fnmatchcase(stype_low, pat) and not _allowed_as_repo_private(stype_low):
                        reasons.append(f"stream_type {stype_low!r} matches private policy {pat!r}")
                        break

    stream_clean = str(eff_stream or "").strip()
    if stream_clean:
        for pat in hard_streams:
            if fnmatch.fnmatchcase(stream_clean.lower(), pat):
                reasons.append(f"stream {stream_clean!r} matches hard_floor stream pattern {pat!r}")
                break
        if stream_vis != "public" and not reasons:
            for pat in eff_policy.get("force_private_streams") or []:
                if fnmatch.fnmatchcase(stream_clean.lower(), str(pat).lower()) and not (
                    explicit_team_or_local and stream_vis == "repo_private"
                ):
                    reasons.append(f"stream {stream_clean!r} matches force_private_streams pattern {pat!r}")
                    break

    cat_clean = str(eff_cat or "").strip().lower()
    if cat_clean:
        if any(fnmatch.fnmatchcase(cat_clean, hc) for hc in hard_cats) or cat_clean in _LOCAL_PRIVATE_ONLY_CATEGORIES:
            reasons.append(f"stream category {cat_clean!r} is locked by hard floor")
        elif stream_vis != "public" and not _allowed_as_repo_private(cat_clean):
            matched_cat = False
            for pat in cfg_cats:
                if fnmatch.fnmatchcase(cat_clean, pat):
                    reasons.append(f"stream category {cat_clean!r} matches force_private_categories {pat!r}")
                    matched_cat = True
                    break
            if not matched_cat:
                if cat_clean in scoped_depts:
                    reasons.append(f"stream category {cat_clean!r} is a scoped private department")
                else:
                    for pat in builtin_cats:
                        if fnmatch.fnmatchcase(cat_clean, pat):
                            reasons.append(f"stream category {cat_clean!r} matches built-in private category {pat!r}")
                            break
    elif _inferred_category:
        inf_low = str(_inferred_category).strip().lower()
        if any(fnmatch.fnmatchcase(inf_low, hc) for hc in hard_cats) or inf_low in _LOCAL_PRIVATE_ONLY_CATEGORIES:
            reasons.append(f"stream category {inf_low!r} is locked by hard floor")
        elif stream_vis != "public" and not _allowed_as_repo_private(inf_low):
            for pat in cfg_cats:
                if fnmatch.fnmatchcase(inf_low, pat):
                    reasons.append(f"stream category {inf_low!r} matches force_private_categories {pat!r}")
                    break

    # Built-in defaults NEVER add generic ops/support/crisis to force_private_tags
    force_tags = [
        *[str(t).strip().lower() for t in (eff_policy.get("force_private_tags") or []) if str(t).strip()],
        *builtin_tags,
    ]
    tag_items: list[Any] = []
    if isinstance(eff_tags, str):
        tag_items = [t.strip() for t in eff_tags.split(",") if t.strip()]
    elif isinstance(eff_tags, (list, tuple)):
        tag_items = list(eff_tags)
    if tag_items:
        for raw_tag in tag_items:
            t_low = str(raw_tag or "").strip().lower()
            if not t_low:
                continue
            if any(fnmatch.fnmatchcase(t_low, ht) for ht in hard_tags) or t_low in _LOCAL_PRIVATE_ONLY_CATEGORIES:
                reasons.append(f"tag {t_low!r} is locked by hard floor")
                continue
            if _allowed_as_repo_private(t_low):
                continue
            for pat in force_tags:
                if fnmatch.fnmatchcase(t_low, pat):
                    reasons.append(f"tag {t_low!r} matches force_private_tags {pat!r}")
                    break

    return reasons


def _is_truthy_private_flag(val: Any) -> bool:
    if val is True:
        return True
    if val is False or val is None:
        return False
    if isinstance(val, int):
        return val == 1
    if isinstance(val, str):
        return val.strip().lower() in ("true", "yes", "1")
    return False


def _has_explicit_local_private_flag(mapping: Mapping[str, Any] | None) -> bool:
    """Return True when ``private``, ``is_private``, or ``local_private`` is truthy."""
    if not isinstance(mapping, Mapping):
        return False
    return (
        _is_truthy_private_flag(mapping.get("private"))
        or _is_truthy_private_flag(mapping.get("is_private"))
        or _is_truthy_private_flag(mapping.get("local_private"))
    )


def card_has_local_private_policy(
    card_meta: Any,
    repo_root: Path | str | None = None,
    *,
    epic_root: Path | str | None = None,
    stream_id: str | None = None,
    stream_category: str | None = None,
    stream_type: str | None = None,
    department: str | None = None,
    source_visibility: str | None = None,
    tags: list[str] | tuple[str, ...] | None = None,
    policy: dict[str, Any] | None = None,
) -> bool:
    """Return True only when card metadata triggers a genuine ``local_private`` policy rule.

    Never conflates ``repo_private`` visibility/scope, ``mount:*``/``tenant:*``/``stream:*``
    non-public scopes, or posture-block reasons for ``repo_private`` with ``local_private``.
    """
    meta = dict(card_meta) if isinstance(card_meta, Mapping) else {}
    if _has_explicit_local_private_flag(meta):
        return True
    raw_vis_val = meta.get("visibility")
    vis_low = "private" if raw_vis_val is True else str(raw_vis_val or "").strip().lower()
    if vis_low in ("private", "local_private", "true", "yes", "1"):
        return True
    raw_sc = str(meta.get("scope_id") or "").strip().lower()
    if raw_sc in ("local_private", "private"):
        return True
    try:
        if epic_root is not None and repo_root is not None and is_epic_in_private_stream(
            repo_root, epic_root, policy=policy
        ):
            return True
        reasons = _explain_private_policy_match(
            stream_id=stream_id,
            stream_category=stream_category,
            stream_type=stream_type,
            department=department,
            source_visibility=source_visibility,
            tags=tags,
            card_meta=meta,
            policy=policy,
            repo_root=repo_root,
        )
    except Exception:  # noqa: BLE001 — fail closed on privacy check errors
        return True
    for r in reasons:
        if r.startswith("scope_id is non-public (") or r.startswith("visibility is non-public ("):
            continue
        if "visibility 'repo_private' is blocked in" in r:
            continue
        if "scope_id 'repo_private' is blocked in" in r:
            continue
        return True
    return False


def card_matches_private_policy(
    *,
    visibility: str | None = None,
    stream_id: str | None = None,
    stream_category: str | None = None,
    stream_type: str | None = None,
    department: str | None = None,
    source_visibility: str | None = None,
    tags: list[str] | tuple[str, ...] | None = None,
    card_meta: dict[str, Any] | None = None,
    policy: dict[str, Any] | None = None,
    repo_root: Path | str | None = None,
) -> bool:
    """Return True when card metadata or target stream matches any private policy rule."""
    return bool(
        _explain_private_policy_match(
            visibility=visibility,
            stream_id=stream_id,
            stream_category=stream_category,
            stream_type=stream_type,
            department=department,
            source_visibility=source_visibility,
            tags=tags,
            card_meta=card_meta,
            policy=policy,
            repo_root=repo_root,
        )
    )


def _discover_epic_dirs_for_privacy(root: Path, configured_streams: list[dict[str, Any]], policy: dict[str, Any]) -> list[Path]:
    """Find all epic directories across tracked trees, configured streams, and private storage."""
    found: list[Path] = []
    seen: set[Path] = set()

    def _has_epic_meta_work(cur_dir: Path) -> bool:
        return any(
            (cur_dir / m / "EPIC.md").is_file() and (cur_dir / m / "work").is_dir()
            for m in ("_cns", "_eos")
        )

    def _walk_root(base: Path, *, allow_eos_local: bool = False) -> None:
        if not base.is_dir():
            return
        always_prune_dirs = _SCAN_SKIP_DIRS | {
            "evidence",
            "reports",
            "artifacts",
            "snapshots",
        }
        epic_prune_dirs = always_prune_dirs | {
            "archive",
            "archived",
        }
        for dirpath, dirnames, _filenames in os.walk(base, followlinks=False):
            cur = Path(dirpath)
            if cur != root and (cur / ".git").exists():
                dirnames[:] = []
                continue
            if _has_epic_meta_work(cur):
                res = cur.resolve()
                if res not in seen:
                    seen.add(res)
                    found.append(res)
                dirnames[:] = [d for d in sorted(dirnames) if d not in epic_prune_dirs and d not in ("_cns", "_eos")]
                continue
            kept: list[str] = []
            for d in sorted(dirnames):
                if d in always_prune_dirs:
                    continue
                if d in (".cns-local", ".eos-local") and not allow_eos_local:
                    continue
                child = cur / d
                if child.is_symlink():
                    continue
                kept.append(d)
            dirnames[:] = kept

    root_res = root.resolve()
    _walk_root(root, allow_eos_local=False)
    for rel_extra in (
        ".cns-local/streams",
        ".cns-local/private",
        ".eos-local/streams",
        ".eos-local/private",
        str(policy.get("private_storage_root") or DEFAULT_PRIVATE_STORAGE_ROOT),
        "internal/private",
        "internal/founder-private",
    ):
        raw_extra = root / rel_extra
        if raw_extra.is_symlink():
            continue
        try:
            res_extra = raw_extra.resolve()
        except OSError:
            continue
        if not res_extra.is_relative_to(root_res):
            continue
        _walk_root(res_extra, allow_eos_local=True)
    for s in configured_streams:
        for rel_p in _stream_paths(s, root):
            raw_cand = root / rel_p
            if raw_cand.is_symlink():
                continue
            try:
                cand = raw_cand.resolve()
            except OSError:
                continue
            if not cand.is_relative_to(root_res):
                continue
            if _has_epic_meta_work(cand):
                if cand not in seen:
                    seen.add(cand)
                    found.append(cand)
            elif cand.is_dir():
                _walk_root(cand, allow_eos_local=True)
    return sorted(found, key=lambda p: p.as_posix())


def _resolve_stream_epic_dir(raw_stream: dict[str, Any], root: Path) -> Path | None:
    kind = str(raw_stream.get("kind") or "epics_dir")
    for rel_p in _stream_paths(raw_stream, root):
        cand = (root / rel_p).resolve()
        if any((cand / m / "EPIC.md").is_file() for m in ("_cns", "_eos")):
            return cand
        if kind in ("cns_epics", "epics_dir") and cand.is_dir():
            _found_epics: list[Path] = []
            for dirpath, dirnames, filenames in os.walk(cand, topdown=True, followlinks=False):
                cur = Path(dirpath)
                if cur.is_symlink():
                    dirnames[:] = []
                    continue
                if cur.name in ("_cns", "_eos") and "EPIC.md" in filenames and (cur / "work").is_dir():
                    _found_epics.append(cur.parent.resolve())
                    dirnames[:] = []
                    continue
                dirnames[:] = [
                    d for d in sorted(dirnames)
                    if d not in _SCAN_SKIP_DIRS and d not in _cns_tree_index.OPERATIONAL_PRUNE_SUBTREES
                    and not (cur / d).is_symlink()
                ]
            if _found_epics:
                return sorted(_found_epics, key=lambda p: p.as_posix())[0]
    return None


def list_private_streams(repo_root: Path | str) -> list[dict[str, Any]]:
    """Return all configured ``private: true`` streams with Git/gitignore safety verification."""
    root = Path(repo_root).expanduser().resolve()
    streams = _load_all_configured_streams(root)
    is_git, tracked, staged = _git_tracked_and_staged_files(root)
    combined_git = tracked | staged

    priv_entries = [
        s for s in streams if _has_explicit_local_private_flag(s)
    ]
    all_paths: list[str] = []
    for s in priv_entries:
        all_paths.extend(_stream_paths(s, root))
        ep_dir = _resolve_stream_epic_dir(s, root)
        if ep_dir is not None:
            meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
            all_paths.append(_rel_posix(ep_dir, root))
            all_paths.append(_rel_posix(meta_dir / "work" / ".privacy_probe.md", root))

    ignored_set = _git_check_ignored(root, all_paths) if is_git else set()

    result: list[dict[str, Any]] = []
    for s in priv_entries:
        sid = str(s.get("id") or "").strip()
        kind = str(s.get("kind") or "epics_dir")
        category = str(s.get("category") or sid or "other")
        paths = _stream_paths(s, root)
        ep_dir = _resolve_stream_epic_dir(s, root)
        ep_rel = _rel_posix(ep_dir, root) if ep_dir is not None else None

        tracked_hits: list[str] = []
        for rp in paths:
            tracked_hits.extend(_path_has_tracked_or_staged_files(rp, combined_git))
        if ep_rel:
            tracked_hits.extend(_path_has_tracked_or_staged_files(ep_rel, combined_git))
        tracked_hits = sorted(set(tracked_hits))

        if is_git and paths:
            all_paths_ignored = all(rp in ignored_set for rp in paths)
            if ep_rel is not None:
                probe_rel = _rel_posix(cns_config.resolve_epic_meta_dir(ep_dir) / "work" / ".privacy_probe.md", root)
                verified_ignored = all_paths_ignored and (ep_rel in ignored_set) and (probe_rel in ignored_set)
            else:
                verified_ignored = all_paths_ignored
        else:
            verified_ignored = False

        result.append({
            "id": sid,
            "title": str(s.get("title") or sid),
            "kind": kind,
            "category": category,
            "path": paths[0] if paths else "",
            "paths": paths,
            "private": True,
            "epic_dir": ep_rel,
            "is_git_repo": is_git,
            "verified_gitignored": verified_ignored,
            "is_staged_or_tracked": bool(tracked_hits),
            "tracked_or_staged_paths": tracked_hits[:20],
            "safe_destination": bool(verified_ignored and not tracked_hits and ep_dir is not None),
        })
    return result


def _split_front_matter_text(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            raw_fm = "\n".join(lines[1:idx])
            body = "\n".join(lines[idx + 1 :])
            try:
                parsed = cns_config.yaml_safe_load(raw_fm) or {}
                if isinstance(parsed, dict):
                    return {str(k): v for k, v in parsed.items()}, body
            except yaml.YAMLError:
                return {}, body
            return {}, body
    return {}, text


def _split_card_front_matter(path: Path) -> tuple[dict[str, Any], str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}, ""
    return _split_front_matter_text(text)


def enforce_card_write_privacy(
    repo_root: Path | str,
    *,
    epic_root: Path | str,
    card_id: str,
    visibility: str | None = None,
    stream_id: str | None = None,
    department: str | None = None,
    source_visibility: str | None = None,
    stream_type: str | None = None,
    tags: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Enforce ``evaluate_card_privacy_gate()`` before writing a card to disk.

    Returns a dict with ``decision`` (and ``target_epic_dir`` when redirected).
    Raises ``PrivacyPolicyError`` when the gate blocks the write.
    """
    root = Path(repo_root).expanduser().resolve()
    ep_dir = Path(epic_root).expanduser().resolve()
    policy = load_privacy_policy(root)
    pin_status = verify_repo_privacy_pin(root, policy)
    if not pin_status.get("valid", True):
        raise PrivacyPolicyError(
            str(
                pin_status.get("message")
                or f"Privacy guardrail blocked card {card_id!r}: repository privacy policy pin is invalid or tampered."
            ),
            decision="deny_policy_pin_tampered",
            details={
                "card_id": card_id,
                "reason": pin_status.get("reason", "deny_policy_pin_tampered"),
                "expected_posture": pin_status.get("expected_posture"),
                "actual_posture": pin_status.get("actual_posture"),
                "ledger_path": pin_status.get("ledger_path"),
            },
        )
    configured_streams = _load_all_configured_streams(root)

    owning_stream = _resolve_stream_for_epic(ep_dir, root, configured_streams)
    owning_sid = str((owning_stream or {}).get("id") or "").strip() or None
    explicit_cat = str((owning_stream or {}).get("category") or "").strip() or None
    inferred_cat = None if explicit_cat else _infer_epic_category(ep_dir.name, _rel_posix(ep_dir, root))
    owning_cat = explicit_cat or inferred_cat
    owning_stype = str(
        (owning_stream or {}).get("stream_type")
        or (owning_stream or {}).get("type")
        or (owning_stream or {}).get("kind")
        or ""
    ).strip() or None
    target_is_private_stream = (
        _has_explicit_local_private_flag(owning_stream)
        or _is_under_private_storage(ep_dir, root, policy)
    )

    reasons: list[str] = []
    reasons.extend(
        _explain_private_policy_match(
            visibility=visibility,
            stream_id=owning_sid,
            stream_category=explicit_cat,
            stream_type=stream_type or owning_stype,
            department=department,
            source_visibility=source_visibility,
            tags=tags,
            policy=policy,
            repo_root=root,
            _inferred_category=inferred_cat,
        )
    )
    if stream_id and stream_id != owning_sid:
        arg_stream_obj = next(
            (s for s in configured_streams if str(s.get("id") or "").strip().lower() == stream_id.strip().lower()),
            None,
        )
        arg_cat = str((arg_stream_obj or {}).get("category") or "").strip() or None
        arg_stype = str(
            (arg_stream_obj or {}).get("stream_type")
            or (arg_stream_obj or {}).get("type")
            or (arg_stream_obj or {}).get("kind")
            or ""
        ).strip() or None
        for r in _explain_private_policy_match(
            visibility=visibility,
            stream_id=stream_id,
            stream_category=arg_cat,
            stream_type=stream_type or arg_stype,
            department=department,
            source_visibility=source_visibility,
            tags=tags,
            policy=policy,
            repo_root=root,
        ):
            if r not in reasons:
                reasons.append(r)

    matches_policy = bool(reasons)
    auto_redirect = bool(policy.get("auto_redirect_enabled", False))

    if not matches_policy and not target_is_private_stream:
        decision = evaluate_card_privacy_gate(False, False, False, False, auto_redirect)
        if _should_invoke_privacy_plugins(root):
            _pg_res = evaluate_privacy_gate_with_plugins(
                {"allow": True, "scope_id": "public", "reasons": []},
                ref_or_meta={
                    "card_id": card_id,
                    "visibility": visibility or "public",
                    "stream_id": stream_id or owning_sid,
                    "department": department,
                    "source_visibility": source_visibility,
                    "tags": list(tags or ()),
                },
                policy=policy,
                source_scope="public",
                repo_root=root,
                repo_posture=str(policy.get("repo_posture") or ""),
            )
            if not bool(_pg_res.get("allow", True)):
                _pg_reasons = [str(r) for r in (_pg_res.get("reasons") or ()) if str(r).strip()]
                _pg_why = "; ".join(_pg_reasons) or "blocked by PrivacyGateProvider plugin"
                raise PrivacyPolicyError(
                    f"Privacy guardrail plugin blocked card {card_id!r}: {_pg_why}.",
                    decision="block_privacy_plugin_denied",
                    details={"card_id": card_id, "reasons": _pg_reasons, "extension_hooks": list(_pg_res.get("extension_hooks") or ())},
                )
        return {"decision": decision, "target_epic_dir": ep_dir, "reasons": []}

    card_path = cns_config.resolve_epic_meta_dir(ep_dir) / "work" / f"{card_id}.md"
    rel_card = _rel_posix(card_path, root)
    rel_ep = _rel_posix(ep_dir, root)

    is_git, tracked, staged = _git_tracked_and_staged_files(root)
    combined_git = tracked | staged
    is_staged_or_tracked = (
        rel_card in combined_git or bool(_path_has_tracked_or_staged_files(rel_card, combined_git))
    )
    git_ignore_err: str | None = None
    if is_git:
        ignored, git_ignore_err = _git_check_ignored_with_error(root, [rel_card, rel_ep])
        target_is_gitignored = rel_card in ignored or (target_is_private_stream and rel_ep in ignored)
    else:
        target_is_gitignored = False
        git_ignore_err = "not a Git work tree or git executable unavailable on PATH"

    decision = evaluate_card_privacy_gate(
        matches_policy,
        target_is_private_stream,
        target_is_gitignored,
        is_staged_or_tracked,
        auto_redirect,
    )

    why = "; ".join(reasons) if reasons else f"target epic {rel_ep!r} is inside a private stream"
    if decision in ("allow_tracked", "allow_private_gitignored"):
        if _should_invoke_privacy_plugins(root):
            _eff_scope_pg = "local_private" if target_is_private_stream else "public"
            _pg_res = evaluate_privacy_gate_with_plugins(
                {"allow": True, "scope_id": _eff_scope_pg, "reasons": list(reasons)},
                ref_or_meta={
                    "card_id": card_id,
                    "visibility": visibility or ("local_private" if target_is_private_stream else "public"),
                    "stream_id": stream_id or owning_sid,
                    "department": department,
                    "source_visibility": source_visibility,
                    "tags": list(tags or ()),
                },
                policy=policy,
                source_scope=_eff_scope_pg,
                repo_root=root,
                repo_posture=str(policy.get("repo_posture") or ""),
            )
            if not bool(_pg_res.get("allow", True)):
                _pg_reasons = [str(r) for r in (_pg_res.get("reasons") or ()) if str(r).strip()]
                _pg_why = "; ".join(_pg_reasons) or "blocked by PrivacyGateProvider plugin"
                raise PrivacyPolicyError(
                    f"Privacy guardrail plugin blocked card {card_id!r}: {_pg_why}.",
                    decision="block_privacy_plugin_denied",
                    details={"card_id": card_id, "reasons": _pg_reasons, "extension_hooks": list(_pg_res.get("extension_hooks") or ())},
                )
        return {
            "decision": decision,
            "target_epic_dir": ep_dir,
            "reasons": reasons,
        }

    local_dir_name = _display_local_state_dir(root)
    if decision == "redirect_to_private_stream":
        priv_streams = list_private_streams(root)
        preferred = next(
            (
                ps
                for ps in priv_streams
                if ps["safe_destination"]
                and (
                    (stream_id and ps["id"].lower() == stream_id.strip().lower())
                    or (owning_cat and ps["category"].lower() == owning_cat.lower())
                )
            ),
            None,
        )
        chosen = preferred or next((ps for ps in priv_streams if ps["safe_destination"]), None)
        if chosen is not None and chosen.get("epic_dir"):
            dest_ep = (root / str(chosen["epic_dir"])).resolve()
            return {
                "decision": decision,
                "target_epic_dir": dest_ep,
                "redirected_stream_id": chosen["id"],
                "reasons": reasons,
            }
        raise PrivacyPolicyError(
            f"Privacy guardrail blocked card {card_id!r} in tracked path {rel_card!r} ({why}): "
            f"auto_redirect_enabled is true, but no verified gitignored private stream exists yet. "
            f"Create a gitignored private stream under {policy['private_storage_root']!r} or {local_dir_name}/streams/.",
            decision="block_private_in_tracked_path",
            details={"card_id": card_id, "path": rel_card, "reasons": reasons, "gate_decision": decision},
        )

    if decision == "block_private_staged_or_tracked":
        raise PrivacyPolicyError(
            f"Privacy guardrail blocked card {card_id!r} ({why}): target path {rel_card!r} is staged or tracked in Git. "
            f"Run `git rm --cached {rel_card}` and move it into a gitignored private stream.",
            decision=decision,
            details={"card_id": card_id, "path": rel_card, "reasons": reasons},
        )

    if decision == "block_private_not_gitignored":
        if git_ignore_err:
            raise PrivacyPolicyError(
                f"Privacy guardrail blocked card {card_id!r} in private stream path {rel_ep!r}: "
                f"could not verify .gitignore coverage for {rel_card!r} (failing closed — {git_ignore_err}). "
                f"Ensure `git` is available on PATH and `{rel_ep}/` is covered by `.gitignore`.",
                decision=decision,
                details={
                    "card_id": card_id,
                    "path": rel_card,
                    "epic_path": rel_ep,
                    "reasons": reasons,
                    "git_check_ignore_error": git_ignore_err,
                },
            )
        raise PrivacyPolicyError(
            f"Privacy guardrail blocked card {card_id!r} in private stream path {rel_ep!r}: "
            f"path {rel_card!r} is NOT covered by .gitignore (verified via git check-ignore). "
            f"Add `{rel_ep}/` to `.gitignore` or move the stream under `{local_dir_name}/streams/`.",
            decision=decision,
            details={"card_id": card_id, "path": rel_card, "epic_path": rel_ep, "reasons": reasons},
        )

    raise PrivacyPolicyError(
        f"Privacy guardrail blocked private card {card_id!r} in tracked path {rel_card!r} ({why}). "
        f"Create it inside a verified gitignored `private: true` stream (e.g. under `{local_dir_name}/streams/`) "
        f"or move an existing card with `cns privacy move`.",
        decision=decision,
        details={"card_id": card_id, "path": rel_card, "epic_path": rel_ep, "reasons": reasons},
    )


_PROSE_CONFIDENTIAL_RE = re.compile(
    r"\b(?:STRICTLY\s+CONFIDENTIAL|CONFIDENTIAL|NON-DISCLOSURE|NDA|INTERNAL\s+ONLY|"
    r"ATTORNEY-CLIENT\s+PRIVILEGED|DO\s+NOT\s+DISTRIBUTE)\b",
    re.IGNORECASE,
)
_PROSE_SENSITIVE_BUSINESS_RE = re.compile(
    r"\b(?:salary|compensation|payroll|bank\s+account|routing\s+number|wire\s+transfer|"
    r"invoice\s*#\d+|term\s+sheet|cap\s+table|patient\s+record|medical\s+diagnosis|"
    r"hipaa|personnel\s+file|termination\s+notice)\b",
    re.IGNORECASE,
)
_MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_utc(raw: str | None) -> datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_rel_for_policy(repo_root: Path, rel_path: str | Path) -> str:
    raw_str = str(rel_path or "").strip().replace("\\", "/")
    if not raw_str or "\x00" in raw_str:
        raise PrivacyPolicyError(
            f"Invalid repo-relative path: {rel_path!r}",
            decision="block_private_in_tracked_path",
        )
    p = Path(raw_str)
    if p.is_absolute():
        try:
            rel = p.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError as exc:
            raise PrivacyPolicyError(
                f"Path {rel_path!r} escapes repository root {repo_root}",
                decision="block_private_in_tracked_path",
            ) from exc
    else:
        if ".." in p.parts:
            raise PrivacyPolicyError(
                f"Refusing path traversal ('..') in {rel_path!r}",
                decision="block_private_in_tracked_path",
            )
        rel = p.as_posix()
    while rel.startswith("./"):
        rel = rel[2:]
    return rel.lstrip("/")


def _assert_safe_out_of_band_file(path: Path, *, label: str) -> None:
    if os.path.islink(str(path.parent)) or path.parent.is_symlink():
        raise PrivacyPolicyError(
            f"Refusing symlinked directory for {label}: {path.parent}",
            decision="deny_policy_pin_tampered",
            details={"path": str(path)},
        )
    if os.path.islink(str(path)) or path.is_symlink():
        raise PrivacyPolicyError(
            f"Refusing symlinked {label}: {path}",
            decision="deny_policy_pin_tampered",
            details={"path": str(path)},
        )
    if path.exists():
        if not path.is_file():
            raise PrivacyPolicyError(
                f"{label} is not a regular file: {path}",
                decision="deny_policy_pin_tampered",
                details={"path": str(path)},
            )
        if os.name != "nt":
            mode = stat.S_IMODE(path.stat().st_mode)
            if mode & 0o077:
                raise PrivacyPolicyError(
                    f"Unsafe permissions 0o{mode:03o} on {label} ({path}); expected 0o600",
                    decision="deny_policy_pin_tampered",
                    details={"path": str(path), "mode": oct(mode)},
                )


def _read_out_of_band_json(path: Path, *, label: str) -> dict[str, Any]:
    _assert_safe_out_of_band_file(path, label=label)
    if not path.exists():
        return {}
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PrivacyPolicyError(
            f"Failed to read {label} ({path}): {exc}",
            decision="deny_policy_pin_tampered",
            details={"path": str(path)},
        ) from exc
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PrivacyPolicyError(
            f"Corrupt JSON in {label} ({path}): {exc}",
            decision="deny_policy_pin_tampered",
            details={"path": str(path)},
        ) from exc
    if not isinstance(parsed, dict):
        raise PrivacyPolicyError(
            f"Expected JSON object in {label} ({path}), got {type(parsed).__name__}",
            decision="deny_policy_pin_tampered",
            details={"path": str(path)},
        )
    return parsed


def _write_out_of_band_json(path: Path, payload: dict[str, Any], *, label: str) -> Path:
    _assert_safe_out_of_band_file(path, label=label)
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    written = atomic_write_json(path, payload, indent=2, ensure_ascii=False, mode=0o600)
    if os.name != "nt":
        try:
            os.chmod(written, 0o600)
        except OSError:
            pass
    return written


def _display_local_state_dir(root: Path) -> str:
    """Return the resolved repo-local private state directory name (defaults to ``.cns-local``)."""
    return cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local").name


def _display_repo_config_rel(root: Path) -> str:
    """Return the repo-relative config path for user-facing remediation (defaults to ``cns/cns_repo_config.yaml``)."""
    shared_path = _find_shared_repo_config_path(root)
    if shared_path is not None:
        return _rel_posix(shared_path, root)
    return f"{cns_config.resolve_runtime_dir(root).name}/cns_repo_config.yaml"


def _stream_entry_is_private_for_pin(
    entry: dict[str, Any],
    *,
    force_private_categories: set[str] | None = None,
    force_private_streams: list[str] | None = None,
) -> bool:
    """Return True when a shared ``streams:`` entry is privacy-governing for pin verification."""
    for priv_key in ("private", "is_private", "local_private"):
        raw_priv = entry.get(priv_key)
        if isinstance(raw_priv, bool):
            if raw_priv:
                return True
        elif raw_priv is not None:
            low_priv = str(raw_priv).strip().lower()
            if low_priv in ("1", "true", "yes", "on"):
                return True
            if low_priv not in ("0", "false", "no", "off", ""):
                return True
    raw_vis = entry.get("visibility")
    if isinstance(raw_vis, bool):
        return True
    if raw_vis is not None and str(raw_vis).strip():
        try:
            if normalize_visibility(raw_vis) in ("local_private", "repo_private"):
                return True
        except ValueError:
            if _is_isolated_visibility(raw_vis):
                return True
            normalize_visibility_fail_closed(raw_vis, context="pinned stream entry visibility")
            return True
    cat_patterns = [p.lower() for p in (force_private_categories or ()) if p]
    cat = str(entry.get("category") or "").strip().lower()
    if cat and cat_patterns:
        for pat in cat_patterns:
            if fnmatch.fnmatchcase(cat, pat):
                return True
    for type_key in ("stream_type", "type", "kind"):
        raw_t = str(entry.get(type_key) or "").strip().lower()
        if not raw_t:
            continue
        if raw_t == "triage_inbox":
            return True
        for pat in cat_patterns:
            if fnmatch.fnmatchcase(raw_t, pat):
                return True
    sid = str(entry.get("id") or "").strip()
    if sid and force_private_streams:
        for pat in force_private_streams:
            if fnmatch.fnmatchcase(sid.lower(), pat.lower()):
                return True
    return False


def _compute_legacy_v194_privacy_policy_sha256(root: Path) -> str:
    """Compute legacy v1.9.4–v2.2.3 config digest for read-only verification of pre-existing ledger pins."""
    shared_path = _find_shared_repo_config_path(root)
    shared_doc = _load_yaml_mapping(shared_path, label="cns_repo_config.yaml") if shared_path else {}
    privacy_block = shared_doc.get("privacy") if isinstance(shared_doc.get("privacy"), dict) else {}
    streams_raw = shared_doc.get("streams") if isinstance(shared_doc.get("streams"), list) else []
    norm_streams: list[dict[str, Any]] = []
    for entry in streams_raw:
        if not isinstance(entry, dict):
            continue
        item: dict[str, Any] = {
            "id": entry.get("id"),
            "private": entry.get("private"),
            "visibility": entry.get("visibility"),
            "path": entry.get("path"),
            "paths": entry.get("paths"),
            "category": entry.get("category"),
            "stream_type": entry.get("stream_type"),
            "type": entry.get("type"),
            "kind": entry.get("kind"),
        }
        for ext_key in ("card_id_prefix", "card_id_prefixes", "skeptic_policy", "skeptic", "settings"):
            if entry.get(ext_key) is not None:
                item[ext_key] = entry.get(ext_key)
        norm_streams.append(item)
    payload: dict[str, Any] = {"privacy": privacy_block, "streams": norm_streams}
    stream_settings_raw = shared_doc.get("stream_settings")
    if isinstance(stream_settings_raw, dict) and stream_settings_raw:
        payload["stream_settings"] = stream_settings_raw
    if shared_doc.get("card_id_prefix") is not None:
        payload["card_id_prefix"] = shared_doc.get("card_id_prefix")
    if shared_doc.get("card_id_prefixes") is not None:
        payload["card_id_prefixes"] = shared_doc.get("card_id_prefixes")
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def compute_privacy_policy_sha256(repo_root: Path | str) -> str:
    """Compute a deterministic SHA-256 digest of the repo's canonical privacy-governing config.

    Covers the ``privacy:`` block and any privacy-governing stream declarations
    (``private: true``, ``local_private`` / boolean ``visibility``, or forced-private
    categories/streams) in ``cns_repo_config.yaml``. Non-privacy config blocks
    (non-private ``streams:``, ``stream_settings:``, ``card_id_prefix*``, ``modules:``,
    ``orchestrator:``, ``routing:``, ``autopilot:``, ``housekeeping:``) are excluded so
    adding streams or operational settings does not invalidate the privacy pin.
    """
    root = Path(repo_root).expanduser().resolve()
    shared_path = _find_shared_repo_config_path(root)
    shared_doc = _load_yaml_mapping(shared_path, label="cns_repo_config.yaml") if shared_path else {}
    privacy_block = shared_doc.get("privacy") if isinstance(shared_doc.get("privacy"), dict) else {}
    force_priv_cats: set[str] = (
        {c.lower() for c in DEFAULT_FORCE_PRIVATE_CATEGORIES}
        | {c.lower() for c in SCOPED_PRIVATE_DEPARTMENTS}
        | {c.lower() for c in _LOCAL_PRIVATE_ONLY_CATEGORIES}
    )
    for cat_key in ("force_private_categories", "hard_floor_categories", "hard_floor_departments", "private_departments"):
        raw_vals = privacy_block.get(cat_key)
        if isinstance(raw_vals, (list, tuple)):
            force_priv_cats.update(str(c).strip().lower() for c in raw_vals if str(c).strip())
    force_priv_streams: list[str] = []
    for stream_key in ("force_private_streams", "hard_floor_streams"):
        raw_s = privacy_block.get(stream_key)
        if isinstance(raw_s, (list, tuple)):
            force_priv_streams.extend(str(p).strip() for p in raw_s if str(p).strip())
    streams_raw = shared_doc.get("streams") if isinstance(shared_doc.get("streams"), list) else []
    norm_streams: list[dict[str, Any]] = []
    for entry in streams_raw:
        if not isinstance(entry, dict) or not _stream_entry_is_private_for_pin(
            entry,
            force_private_categories=force_priv_cats,
            force_private_streams=force_priv_streams,
        ):
            continue
        norm_streams.append(
            {
                "id": entry.get("id"),
                "private": entry.get("private"),
                "visibility": entry.get("visibility"),
                "path": entry.get("path"),
                "paths": entry.get("paths"),
                "category": entry.get("category"),
                "stream_type": entry.get("stream_type"),
                "type": entry.get("type"),
                "kind": entry.get("kind"),
            }
        )
    payload: dict[str, Any] = {"privacy": privacy_block, "streams": norm_streams}
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _default_ledger_path(ledger_path: Path | None, *, allow_permission_error: bool = False) -> Path:
    if ledger_path is not None:
        return Path(ledger_path).expanduser().resolve()
    return (_raw_global_eos_dir(allow_permission_error=allow_permission_error) / "repo_privacy_ledger.json").expanduser()


def _default_exceptions_path(exceptions_path: Path | None, *, allow_permission_error: bool = False) -> Path:
    if exceptions_path is not None:
        return Path(exceptions_path).expanduser().resolve()
    return (_raw_global_eos_dir(allow_permission_error=allow_permission_error) / "privacy_exceptions.json").expanduser()


def _upsert_repo_posture_in_config(root: Path, posture: str) -> None:
    cfg_path = _find_shared_repo_config_path(root)
    if cfg_path is None:
        cfg_path = cns_config.resolve_runtime_dir(root) / "cns_repo_config.yaml"
    if cfg_path.is_symlink():
        raise PrivacyPolicyError(
            f"Refusing symlinked repo config at {cfg_path}",
            decision="block_private_in_tracked_path",
        )
    doc = _load_yaml_mapping(cfg_path, label="cns_repo_config.yaml") if cfg_path.exists() else {}
    priv = doc.get("privacy")
    if priv is None:
        priv = {}
    elif not isinstance(priv, dict):
        raise PrivacyPolicyError(
            f"privacy: section in {cfg_path} must be a YAML mapping",
            decision="block_private_in_tracked_path",
        )
    else:
        priv = dict(priv)
    priv["repo_posture"] = posture
    doc["privacy"] = priv
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(cfg_path, yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")


def pin_repo_privacy_posture(
    repo_root: Path | str,
    posture: str,
    *,
    by: str = "human",
    ledger_path: Path | None = None,
    update_config: bool = False,
) -> dict[str, Any]:
    """Pin ``repo_posture`` and ``privacy_policy_sha256`` in out-of-band ``0o600`` ledger."""
    clean_posture = str(posture or "").strip().lower()
    if clean_posture not in VALID_REPO_POSTURES:
        raise PrivacyPolicyError(
            f"Invalid repo posture {posture!r}; expected one of {', '.join(VALID_REPO_POSTURES)}",
            decision="block_private_in_tracked_path",
            details={"posture": posture},
        )
    root = Path(repo_root).expanduser().resolve()
    if update_config:
        _upsert_repo_posture_in_config(root, clean_posture)

    target_ledger = _default_ledger_path(ledger_path)
    doc = _read_out_of_band_json(target_ledger, label="repo_privacy_ledger.json")
    repos = doc.get("repos")
    if not isinstance(repos, dict):
        repos = {}
    else:
        repos = dict(repos)

    policy_sha = compute_privacy_policy_sha256(root)
    entry = {
        "repo_root": str(root),
        "repo_posture": clean_posture,
        "privacy_policy_sha256": policy_sha,
        "pinned_by": str(by or "human").strip() or "human",
        "pinned_at_utc": _utc_now_iso(),
    }
    repos[str(root)] = entry
    new_doc = {
        "schema_version": 1,
        "updated_at_utc": _utc_now_iso(),
        "repos": repos,
    }
    _write_out_of_band_json(target_ledger, new_doc, label="repo_privacy_ledger.json")
    return {
        "ok": True,
        "repo_root": str(root),
        "repo_posture": clean_posture,
        "privacy_policy_sha256": policy_sha,
        "pinned_by": entry["pinned_by"],
        "ledger_path": str(target_ledger),
    }


def verify_repo_privacy_pin(
    repo_root: Path | str,
    policy: dict[str, Any] | None = None,
    *,
    ledger_path: Path | None = None,
    strict_pinning: bool | None = None,
) -> dict[str, Any]:
    """Verify repository privacy posture and config hash against out-of-band human pin."""
    root = Path(repo_root).expanduser().resolve()
    eff_strict = (
        bool(strict_pinning)
        if strict_pinning is not None
        else bool(isinstance(policy, dict) and policy.get("strict_pinning"))
    )
    target_ledger: Path | None = None
    try:
        target_ledger = _default_ledger_path(ledger_path, allow_permission_error=not eff_strict)
        doc = _read_out_of_band_json(target_ledger, label="repo_privacy_ledger.json")
    except PermissionError as exc:
        if eff_strict:
            return {
                "ok": False,
                "valid": False,
                "pinned": False,
                "reason": "deny_policy_pin_tampered",
                "message": f"Out-of-band privacy ledger unreachable under strict_pinning: {exc}",
                "ledger_path": str(target_ledger) if target_ledger is not None else "",
            }
        # OS sandboxes may block stat/read of out-of-repo ~/.cns when strict_pinning is off.
        doc = {}
    except PrivacyPolicyError as exc:
        return {
            "ok": False,
            "valid": False,
            "pinned": False,
            "reason": "deny_policy_pin_tampered",
            "message": str(exc),
            "ledger_path": str(target_ledger) if target_ledger is not None else "",
        }

    try:
        posture_info = resolve_repo_posture(root, policy=policy)
    except PrivacyPolicyError as exc:
        return {
            "ok": False,
            "valid": False,
            "pinned": False,
            "reason": "deny_policy_pin_tampered",
            "message": str(exc),
            "ledger_path": str(target_ledger),
        }

    current_posture = posture_info["posture"]
    current_sha = compute_privacy_policy_sha256(root)
    repos = doc.get("repos") if isinstance(doc.get("repos"), dict) else {}
    entry = repos.get(str(root))

    if isinstance(entry, dict):
        exp_posture = str(entry.get("repo_posture") or "").strip().lower()
        exp_sha = str(entry.get("privacy_policy_sha256") or "").strip().lower()
        sha_matches = exp_sha == current_sha.lower()
        if not sha_matches and exp_posture == current_posture and exp_sha:
            legacy_sha = _compute_legacy_v194_privacy_policy_sha256(root).lower()
            sha_matches = exp_sha == legacy_sha
        if exp_posture != current_posture or not sha_matches:
            return {
                "ok": False,
                "valid": False,
                "pinned": True,
                "reason": "deny_policy_pin_tampered",
                "message": (
                    f"Privacy pin mismatch for {root}: pinned=({exp_posture}, {exp_sha[:12]}), "
                    f"actual=({current_posture}, {current_sha[:12]}). "
                    f"Re-pin explicitly as a human via `cns privacy posture --set {current_posture}` if intended."
                ),
                "expected_posture": exp_posture,
                "actual_posture": current_posture,
                "expected_sha256": exp_sha,
                "actual_sha256": current_sha,
                "ledger_path": str(target_ledger),
            }
        return {
            "ok": True,
            "valid": True,
            "pinned": True,
            "reason": "ok",
            "repo_posture": current_posture,
            "privacy_policy_sha256": current_sha,
            "unpinned_relaxed_remote": False,
            "ledger_path": str(target_ledger),
        }

    unpinned_relaxed_remote = bool(
        current_posture in ("private_team", "local_only")
        and posture_info["has_remote"]
        and posture_info["source"] not in ("inferred_remote", "inferred_local")
    )
    if eff_strict and unpinned_relaxed_remote:
        return {
            "ok": False,
            "valid": False,
            "pinned": False,
            "reason": "deny_policy_pin_tampered",
            "message": (
                f"Repository {root} configures relaxed posture {current_posture!r} with a Git remote "
                "without an out-of-band human pin in repo_privacy_ledger.json."
            ),
            "repo_posture": current_posture,
            "privacy_policy_sha256": current_sha,
            "unpinned_relaxed_remote": True,
            "ledger_path": str(target_ledger),
        }

    return {
        "ok": True,
        "valid": True,
        "pinned": False,
        "reason": "unpinned",
        "repo_posture": current_posture,
        "privacy_policy_sha256": current_sha,
        "unpinned_relaxed_remote": unpinned_relaxed_remote,
        "warning": (
            f"Relaxed posture {current_posture!r} configured on repo with Git remote without an out-of-band human pin."
            if unpinned_relaxed_remote
            else ""
        ),
        "ledger_path": str(target_ledger),
    }


def _is_layer0_non_exceptable_rule(rule_code: str) -> bool:
    norm = str(rule_code or "").strip().lower()
    if not norm:
        return True
    if norm in _LAYER0_NON_EXCEPTABLE_RULES:
        return True
    return any(tok in norm for tok in ("hard_never_commit", "raw_credential", "cns_local_secret", "local_private_only"))


def add_privacy_exception(
    repo_root: Path | str,
    rel_path: str,
    rule_code: str,
    reason: str,
    *,
    expires_at: str | None = None,
    granted_by: str = "human",
    caller_surface: str = "cli_tty",
    exceptions_path: Path | None = None,
) -> dict[str, Any]:
    """Grant a TOCTOU-bound human-only privacy exception in out-of-band ``0o600`` storage."""
    if caller_surface not in _ALLOWED_EXCEPTION_SURFACES:
        raise PrivacyPolicyError(
            f"Privacy exceptions are human-only ({', '.join(sorted(_ALLOWED_EXCEPTION_SURFACES))}); "
            f"refusing caller_surface={caller_surface!r}",
            decision="deny_human_only_wall",
            details={"caller_surface": caller_surface},
        )
    if _is_layer0_non_exceptable_rule(rule_code):
        raise PrivacyPolicyError(
            f"Layer-0 rule {rule_code!r} cannot be bypassed by human exceptions.",
            decision="deny_hard_never_commit",
            details={"rule_code": rule_code},
        )
    clean_reason = " ".join(str(reason or "").strip().splitlines())
    if not clean_reason:
        raise PrivacyPolicyError(
            "Privacy exception requires a non-empty human reason.",
            decision="block_private_in_tracked_path",
        )
    if expires_at is not None and _parse_iso_utc(expires_at) is None:
        raise PrivacyPolicyError(
            f"Invalid expires_at ISO-8601 timestamp: {expires_at!r}",
            decision="block_private_in_tracked_path",
        )

    root = Path(repo_root).expanduser().resolve()
    clean_rel = _normalize_rel_for_policy(root, rel_path)
    target_file = root / clean_rel
    if target_file.is_symlink() or not target_file.is_file() or not target_file.resolve().is_relative_to(root):
        raise PrivacyPolicyError(
            f"Cannot bind privacy exception: target file {clean_rel!r} is missing, symlinked, or outside repo",
            decision="block_private_in_tracked_path",
            details={"rel_path": clean_rel},
        )
    raw_bytes = target_file.read_bytes()
    file_text = raw_bytes.decode("utf-8", errors="replace")
    if cns_secret_patterns.has_raw_credential(file_text):
        raise PrivacyPolicyError(
            f"Cannot grant privacy exception for {clean_rel!r}: file contains a raw credential, secret, SSN, or payment PAN (Layer-0 hard_never_commit).",
            decision="deny_hard_never_commit",
            details={"rel_path": clean_rel, "rule_code": rule_code},
        )
    content_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    shared_cfg = _find_shared_repo_config_path(root)
    shared_doc = _load_yaml_mapping(shared_cfg, label="cns_repo_config.yaml") if shared_cfg else {}
    repo_id = str(shared_doc.get("repo_id") or root.name)

    target_exc = _default_exceptions_path(exceptions_path)
    doc = _read_out_of_band_json(target_exc, label="privacy_exceptions.json")
    items = doc.get("exceptions")
    if not isinstance(items, list):
        items = []
    else:
        items = list(items)

    record = {
        "id": f"exc_{uuid.uuid4().hex[:12]}",
        "repo_id": repo_id,
        "repo_root": str(root),
        "rel_path": clean_rel,
        "rule_code": str(rule_code).strip(),
        "content_sha256": content_sha256,
        "reason": clean_reason,
        "granted_by": str(granted_by or "human").strip() or "human",
        "caller_surface": caller_surface,
        "created_at": _utc_now_iso(),
        "expires_at": expires_at,
        "revoked": False,
    }
    items.append(record)
    _write_out_of_band_json(
        target_exc,
        {"schema_version": 1, "updated_at_utc": _utc_now_iso(), "exceptions": items},
        label="privacy_exceptions.json",
    )
    return dict(record)


def list_privacy_exceptions(
    repo_root: Path | str,
    *,
    include_expired: bool = False,
    exceptions_path: Path | None = None,
) -> list[dict[str, Any]]:
    """List out-of-band human privacy exceptions bound to ``repo_root``."""
    root = Path(repo_root).expanduser().resolve()
    target_exc = _default_exceptions_path(exceptions_path, allow_permission_error=True)
    try:
        doc = _read_out_of_band_json(target_exc, label="privacy_exceptions.json")
    except PermissionError:
        return []
    items = doc.get("exceptions") if isinstance(doc.get("exceptions"), list) else []
    now_dt = datetime.now(timezone.utc)
    out: list[dict[str, Any]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("repo_root") or "") != str(root):
            continue
        if bool(entry.get("revoked", False)):
            continue
        exp_dt = _parse_iso_utc(entry.get("expires_at"))
        is_expired = exp_dt is not None and now_dt >= exp_dt
        if is_expired and not include_expired:
            continue
        copied = dict(entry)
        copied["expired"] = is_expired
        out.append(copied)
    return out


def revoke_privacy_exception(
    repo_root: Path | str,
    exception_id: str,
    *,
    exceptions_path: Path | None = None,
) -> bool:
    """Revoke a human privacy exception by ``exception_id``."""
    root = Path(repo_root).expanduser().resolve()
    target_exc = _default_exceptions_path(exceptions_path)
    doc = _read_out_of_band_json(target_exc, label="privacy_exceptions.json")
    items = doc.get("exceptions") if isinstance(doc.get("exceptions"), list) else []
    found = False
    updated: list[dict[str, Any]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        rec = dict(entry)
        if str(rec.get("repo_root") or "") == str(root) and str(rec.get("id") or "") == str(exception_id):
            if not rec.get("revoked"):
                rec["revoked"] = True
                rec["revoked_at"] = _utc_now_iso()
                found = True
        updated.append(rec)
    if found:
        _write_out_of_band_json(
            target_exc,
            {"schema_version": 1, "updated_at_utc": _utc_now_iso(), "exceptions": updated},
            label="privacy_exceptions.json",
        )
    return found


def has_valid_privacy_exception(
    repo_root: Path | str,
    rel_path: str,
    rule_code: str,
    *,
    content_sha256: str | None = None,
    exceptions_path: Path | None = None,
) -> dict[str, Any]:
    """Verify whether an active TOCTOU-bound human exception matches ``(rel_path, rule_code, sha256)``."""
    if _is_layer0_non_exceptable_rule(rule_code):
        return {"valid": False, "reason": "deny_hard_never_commit", "exception": None}

    root = Path(repo_root).expanduser().resolve()
    try:
        clean_rel = _normalize_rel_for_policy(root, rel_path)
    except PrivacyPolicyError as exc:
        return {"valid": False, "reason": str(exc), "exception": None}

    if content_sha256 is not None:
        live_sha = str(content_sha256).strip().lower()
    else:
        target_file = root / clean_rel
        if target_file.is_symlink() or not target_file.is_file() or not target_file.resolve().is_relative_to(root):
            return {"valid": False, "reason": "missing_or_symlinked_file", "exception": None}
        live_sha = hashlib.sha256(target_file.read_bytes()).hexdigest().lower()

    target_exc = _default_exceptions_path(exceptions_path, allow_permission_error=True)
    try:
        doc = _read_out_of_band_json(target_exc, label="privacy_exceptions.json")
    except (PrivacyPolicyError, PermissionError):
        return {"valid": False, "reason": "deny_policy_pin_tampered", "exception": None}

    items = doc.get("exceptions") if isinstance(doc.get("exceptions"), list) else []
    now_dt = datetime.now(timezone.utc)
    target_rule = str(rule_code).strip().lower()
    saw_expired = False
    saw_hash_mismatch = False

    for entry in reversed(items):
        if not isinstance(entry, dict):
            continue
        if bool(entry.get("revoked", False)):
            continue
        if str(entry.get("repo_root") or "") != str(root):
            continue
        if str(entry.get("rel_path") or "") != clean_rel:
            continue
        if str(entry.get("rule_code") or "").strip().lower() != target_rule:
            continue
        if str(entry.get("content_sha256") or "").strip().lower() != live_sha:
            saw_hash_mismatch = True
            continue
        exp_dt = _parse_iso_utc(entry.get("expires_at"))
        if exp_dt is not None and now_dt >= exp_dt:
            saw_expired = True
            continue
        return {"valid": True, "reason": "ok", "exception": dict(entry)}

    if saw_expired:
        return {"valid": False, "reason": "expired", "exception": None}
    if saw_hash_mismatch:
        return {"valid": False, "reason": "content_sha256_mismatch", "exception": None}
    return {"valid": False, "reason": "no_matching_exception", "exception": None}


def format_posture_banner(
    repo_root: Path | str,
    policy: dict[str, Any] | None = None,
    *,
    ledger_path: Path | None = None,
    exceptions_path: Path | None = None,
) -> str:
    """Return a compact 2-line active privacy policy disclosure banner."""
    root = Path(repo_root).expanduser().resolve()
    eff_policy = policy if policy is not None else load_privacy_policy(root)
    posture = str(eff_policy.get("repo_posture") or "private_may_publish")
    source = str(eff_policy.get("repo_posture_source") or "inferred")
    pin = verify_repo_privacy_pin(root, eff_policy, ledger_path=ledger_path)
    if not pin.get("valid"):
        pin_label = "tampered"
    elif pin.get("pinned"):
        pin_label = "pinned"
    else:
        pin_label = "unpinned"
    try:
        exc_count = len(list_privacy_exceptions(root, exceptions_path=exceptions_path))
    except PrivacyPolicyError:
        exc_count = 0
    if posture in ("public", "private_may_publish"):
        tracked_desc = "public_tracked only (repo_private & local_private blocked)"
    else:
        tracked_desc = "public_tracked + repo_private_tracked (local_private & secrets blocked)"
    line1 = f"SwarmCNS Privacy Posture: {posture} ({source}) | Git-tracked: {tracked_desc}"
    line2 = f"Pin: {pin_label} | Active exceptions: {exc_count} | Local-private: .cns-local/, internal/private/"
    return f"{line1}\n{line2}"


def _path_is_explicit_public_stream(rel_path: str, root: Path) -> bool:
    if not rel_path:
        return False
    norm = rel_path.strip("/").replace("\\", "/")
    if norm.upper() == "WATCHLIST.MD" or norm.upper().endswith("/WATCHLIST.MD"):
        return True
    for s in _load_all_configured_streams(root):
        vis_raw = s.get("visibility")
        if vis_raw is None:
            continue
        if _is_isolated_visibility(vis_raw):
            continue
        if normalize_visibility_fail_closed(vis_raw, context=f"public-stream check stream {s.get('id')!r}") != "public":
            continue
        for sp in _stream_paths(s, root):
            sp_norm = sp.strip("/")
            if norm == sp_norm or norm.startswith(sp_norm + "/"):
                return True
    return False


def classify_content_privacy(
    text: str,
    *,
    rel_path: str = "",
    policy: dict[str, Any] | None = None,
    repo_root: Path | None = None,
    exceptions_path: Path | None = None,
) -> dict[str, Any]:
    """Two-severity deterministic privacy classifier (ERROR hard-block vs WARN prose triage)."""
    root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    eff_policy = policy
    if eff_policy is None and root is not None:
        eff_policy = load_privacy_policy(root)
    eff_policy = eff_policy or {}

    posture = str(eff_policy.get("repo_posture") or "private_may_publish").strip().lower()
    allowed_emails = (
        {
            str(e).strip().lower()
            for e in (eff_policy.get("allowed_public_emails") or [])
            if str(e).strip()
        }
        | DEFAULT_PUBLIC_ROLE_EMAILS
    )
    clean_rel = str(rel_path or "").strip().replace("\\", "/")
    while clean_rel.startswith("./"):
        clean_rel = clean_rel[2:]
    clean_rel = clean_rel.lstrip("/")
    synthetic = cns_secret_patterns.is_synthetic_fixture_path(clean_rel)
    is_public_stream = bool(root is not None and _path_is_explicit_public_stream(clean_rel, root))

    hard_blocks: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if not synthetic:
        secret_hits = cns_secret_patterns.scan_secrets(text)
        for sh in secret_hits:
            hard_blocks.append(
                {
                    "rule_code": "hard_never_commit",
                    "kind": sh["kind"],
                    "label": sh["label"],
                    "preview": sh["match_preview_redacted"],
                }
            )
        for pii in cns_secret_patterns.scan_pii(text, allowed_emails=allowed_emails):
            if pii["kind"] in ("ssn", "payment_pan"):
                hard_blocks.append(
                    {
                        "rule_code": "hard_never_commit",
                        "kind": pii["kind"],
                        "label": pii["label"],
                        "preview": pii["match_preview_redacted"],
                    }
                )
            elif not is_public_stream:
                warnings.append(
                    {
                        "rule_code": "pii_prose",
                        "kind": pii["kind"],
                        "label": pii["label"],
                        "preview": pii["match_preview_redacted"],
                    }
                )

    low_rel = clean_rel.lower()
    base_name = Path(low_rel).name if low_rel else ""
    if not synthetic and (
        base_name == ".env"
        or base_name.startswith(".env.")
        or base_name.endswith((".pem", ".key", ".p12", ".pfx"))
        or (low_rel.startswith((".cns-local/", ".eos-local/")) and any(tok in base_name for tok in ("secret", "token", "credential")))
    ):
        hard_blocks.append(
            {
                "rule_code": "hard_never_commit",
                "kind": "credential_file",
                "label": "Credential/key/token file",
                "preview": base_name,
            }
        )

    if any(b["rule_code"] == "hard_never_commit" for b in hard_blocks):
        return {
            "severity": "error",
            "content_class": "raw_credential_or_eos_local_secret",
            "hard_blocks": hard_blocks,
            "warnings": warnings,
            "suggested_tier": "hard_never_commit",
        }

    # Check local_private metadata / paths
    is_local_private = False
    if low_rel.startswith(("internal/founder-private/", "internal/private/", ".cns-local/", ".eos-local/")):
        is_local_private = True
    if text.lstrip().startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            try:
                fm = cns_config.yaml_safe_load(parts[1]) or {}
            except Exception:  # noqa: BLE001
                fm = {}
            if isinstance(fm, dict):
                vis_raw = fm.get("visibility")
                if vis_raw is not None:
                    if _is_isolated_visibility(vis_raw):
                        is_local_private = True
                    elif normalize_visibility_fail_closed(vis_raw, context="classify_content_privacy frontmatter") == "local_private":
                        is_local_private = True
                if str(fm.get("source_visibility") or "").strip().lower() == "private_email":
                    is_local_private = True
                if fm.get("private_department") is True:
                    is_local_private = True

    if is_local_private:
        hard_blocks.append(
            {
                "rule_code": "local_private_only",
                "kind": "local_private",
                "label": "Explicit local_private / private_email marker",
                "preview": clean_rel or "frontmatter",
            }
        )
        return {
            "severity": "error",
            "content_class": "local_private_only",
            "hard_blocks": hard_blocks,
            "warnings": warnings,
            "suggested_tier": "local_private_gitignored",
        }

    if not synthetic and not is_public_stream:
        if _PROSE_CONFIDENTIAL_RE.search(text):
            warnings.append(
                {
                    "rule_code": "confidential_prose",
                    "kind": "confidential_marker",
                    "label": "Confidentiality/NDA prose marker",
                }
            )
        if _PROSE_SENSITIVE_BUSINESS_RE.search(text):
            warnings.append(
                {
                    "rule_code": "sensitive_business_prose",
                    "kind": "sensitive_business",
                    "label": "Financial/HR/legal/PHI prose marker",
                }
            )

    if warnings and root is not None and clean_rel:
        content_sha = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
        remaining_warnings: list[dict[str, Any]] = []
        for w in warnings:
            exc_chk = has_valid_privacy_exception(
                root,
                clean_rel,
                w["rule_code"],
                content_sha256=content_sha,
                exceptions_path=exceptions_path,
            )
            if not exc_chk["valid"]:
                remaining_warnings.append(w)
        warnings = remaining_warnings

    if warnings:
        suggested = "repo_private_tracked" if posture in ("private_team", "local_only") else "local_private_gitignored"
        return {
            "severity": "warn",
            "content_class": "confidential_business_or_pii",
            "hard_blocks": [],
            "warnings": warnings,
            "suggested_tier": suggested,
        }

    return {
        "severity": "ok",
        "content_class": "public_safe",
        "hard_blocks": [],
        "warnings": [],
        "suggested_tier": "public_tracked",
    }


_PRIV06_EXACT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_PRIV06_REDACT_TRUTHY = frozenset({"1", "true", "yes", "on"})
# Opaque scalar front-matter keys that never carry a reference; every other key's string leaves are
# scanned by PRIV-06 (relation keys from ``cns_config.CARD_RELATION_METADATA_KEYS`` plus any other key).
_PRIV06_OPAQUE_METADATA_KEYS: frozenset[str] = frozenset(
    {
        "has_private_companion",
        "id",
        "created",
        "updated",
        "status",
        "kind",
        "severity",
        "stage",
        "priority",
        "claim_epoch",
        "visibility",
        "review_status",
        "evidence_hashes",
        "quarantine",
        "hold",
        "human_promoted",
        "auto_dispatch",
        "trust_tier",
    }
)
# Human prose front-matter keys: they may mention built-in root runtime state files directly under
# ``.cns-local/`` / ``.eos-local/`` (never ``private/`` or ``streams/`` and never nested paths).
_PRIV06_PROSE_METADATA_KEYS: frozenset[str] = frozenset({"title", "summary", "description"})
_PRIV06_RUNTIME_STATE_FILE_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])\.(?:cns|eos)-local/(?!(?:private|streams)(?![A-Za-z0-9._-]))"
    r"[A-Za-z0-9._-]+(?![A-Za-z0-9._/-])"
)


def _iter_string_leaves(val: Any, _depth: int = 0) -> Any:
    """Yield every string leaf (and string mapping key) inside nested dicts/lists/tuples/sets."""
    if _depth > 32:
        return
    if isinstance(val, str):
        yield val
    elif isinstance(val, dict):
        for k, v in val.items():
            if isinstance(k, str):
                yield k
            yield from _iter_string_leaves(v, _depth + 1)
    elif isinstance(val, (list, tuple, set, frozenset)):
        for item in val:
            yield from _iter_string_leaves(item, _depth + 1)


def private_ref_token(ref: str) -> str:
    """Stable compact opaque token (``private-ref:<sha8>``) standing in for a private identifier or path.

    Pseudonymous, not secret: an unsalted, unkeyed SHA-256 prefix, deterministic across machines so CI
    logs stay correlatable. Low-entropy IDs (``CRM-02``, ``EPIC_NNN_XXX``) can be recovered by dictionary
    guessing, so tokens hide private names from casual readers of public logs but are not a keyed HMAC.
    """
    digest = hashlib.sha256(str(ref).strip().encode("utf-8", errors="replace")).hexdigest()
    return f"private-ref:{digest[:8]}"


def resolve_redact_findings(redact_findings: bool | None = None) -> bool:
    """Explicit flag wins; ``None`` auto-enables redaction when ``CI`` is truthy (e.g. ``CI=true``)."""
    if redact_findings is not None:
        return bool(redact_findings)
    return os.environ.get("CI", "").strip().lower() in _PRIV06_REDACT_TRUTHY


def _epic_work_card_ids(ep_dir: Path, *, read_front_matter: bool) -> set[str]:
    """Card IDs stored under ``<epic>/_cns|_eos/{work,archive}`` and ``promoted_ledger.jsonl``."""
    ids: set[str] = set()
    for meta_dir in ("_cns", "_eos"):
        for sub in ("work", "archive"):
            card_dir = ep_dir / meta_dir / sub
            if not card_dir.is_dir():
                continue
            try:
                entries = sorted(card_dir.glob("*.md"))
            except OSError:
                continue
            for card_file in entries:
                if card_file.is_symlink() or not card_file.is_file():
                    continue
                if _PRIV06_EXACT_ID_RE.match(card_file.stem):
                    ids.add(card_file.stem)
                if read_front_matter and sub == "work":
                    fm, _body = _split_card_front_matter(card_file)
                    fm_id = fm.get("id")
                    if isinstance(fm_id, str) and _PRIV06_EXACT_ID_RE.match(fm_id.strip()):
                        ids.add(fm_id.strip())
        ledger_file = ep_dir / meta_dir / "promoted_ledger.jsonl"
        if ledger_file.is_file() and not ledger_file.is_symlink():
            raw_txt = ""
            try:
                import cns_storage as _cs_priv  # noqa: PLC0415

                _reg = _cs_priv.StoreRegistry.for_repo(ep_dir)
                _ref = _reg.to_ref(ledger_file, repo_root=ep_dir, for_write=False)
                raw_txt = _cs_priv.unwrap_readable(
                    _reg.get_provider(_ref.mount).read(_ref, viewer=_cs_priv.ViewerContext.local_cli())
                ).as_text()
            except Exception:  # noqa: BLE001
                raw_txt = ""
            for raw_ln in raw_txt.splitlines():
                s = raw_ln.strip()
                if not s:
                    continue
                try:
                    rec = json.loads(s)
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(rec, dict):
                    sid = str(rec.get("source_id") or "").strip()
                    if sid and _PRIV06_EXACT_ID_RE.match(sid):
                        ids.add(sid)
    return ids


def _priv06_is_triage_inbox_epic(
    ep_dir: Path,
    root: Path,
    configured_streams: list[dict[str, Any]],
) -> bool:
    """True when ``ep_dir`` is the ``triage_inbox`` epic.

    Recognized by (1) an owning configured stream with ``kind``/``stream_type``/``type: triage_inbox``
    or id ``inbox``; (2) the built-in default inbox locations (``.cns-local``/``.eos-local``
    ``streams/inbox`` or ``private/inbox``) and ``inbox.stream_path``/``inbox.path`` from repo config,
    which need no explicit ``streams:`` entry; or (3) ``EPIC.md`` front matter ``kind: triage_inbox``
    (or ``id: INBOX`` / ``EPIC_000_INB``) as written by the intake scaffold. Callers only consult this
    for epics already classified private.
    """
    stream = _resolve_stream_for_epic(ep_dir, root, configured_streams)
    if stream:
        for key in ("kind", "stream_type", "type"):
            if str(stream.get(key) or "").strip().lower() == "triage_inbox":
                return True
        if str(stream.get("id") or "").strip().lower() == "inbox":
            return True
    rel = _rel_posix(ep_dir, root).strip("/").lower()
    default_rels = {
        ".cns-local/streams/inbox",
        ".eos-local/streams/inbox",
        ".cns-local/private/inbox",
        ".eos-local/private/inbox",
    }
    try:
        repo_cfg = cns_config.load_repo_config(repo_root=root)
    except Exception:  # noqa: BLE001 - config errors surface elsewhere; fall back to built-in defaults
        repo_cfg = {}
    inbox_cfg = repo_cfg.get("inbox") if isinstance(repo_cfg, dict) else None
    if isinstance(inbox_cfg, dict):
        for key in ("stream_path", "path"):
            raw_p = str(inbox_cfg.get(key) or "").strip().replace("\\", "/").strip("/")
            while raw_p.startswith("./"):
                raw_p = raw_p[2:]
            if raw_p:
                default_rels.add(raw_p.lower())
    if rel in default_rels:
        return True
    for meta_dir in ("_cns", "_eos"):
        epic_md = ep_dir / meta_dir / "EPIC.md"
        if epic_md.is_file() and not epic_md.is_symlink():
            fm, _body = _split_card_front_matter(epic_md)
            for key in ("kind", "stream_type", "type"):
                if str(fm.get(key) or "").strip().lower() == "triage_inbox":
                    return True
            if str(fm.get("id") or "").strip().upper() in ("INBOX", "EPIC_000_INB"):
                return True
    return False


_PRIV06_ID_SEGMENT_RE = re.compile(r"[A-Za-z0-9_]+(?:-[A-Za-z0-9][A-Za-z0-9_]*)*")
_PRIV06_EPIC_SEG_RE = re.compile(r"[^/\-_]+")
_PRIV06_WORD_RE = re.compile(r"\w+")
_PRIV06_EPIC_DELIM_CHARS = frozenset({"/", "-", "_"})


class _Priv06TokenMatch:
    """Lightweight ``re.Match``-compatible hit returned by ``_Priv06TokenSetMatcher``."""

    __slots__ = ("_text", "_start", "_end")

    def __init__(self, text: str, start: int, end: int) -> None:
        self._text = text
        self._start = start
        self._end = end

    def group(self, index: int = 0) -> str:
        if index != 0:
            raise IndexError(f"no such group: {index}")
        return self._text

    def start(self, index: int = 0) -> int:
        if index != 0:
            raise IndexError(f"no such group: {index}")
        return self._start

    def end(self, index: int = 0) -> int:
        if index != 0:
            raise IndexError(f"no such group: {index}")
        return self._end

    def span(self, index: int = 0) -> tuple[int, int]:
        if index != 0:
            raise IndexError(f"no such group: {index}")
        return (self._start, self._end)


class _Priv06TokenSetMatcher:
    """O(tokens) ``frozenset`` matcher for exact PRIV-06 card IDs.

    Preserves the exact boundary semantics of
    ``(?<![A-Za-z0-9_-])(?:<id>)(?![A-Za-z0-9_]|-[A-Za-z0-9])`` without compiling
    a giant alternation regex, while exposing ``.search()`` and ``.finditer()``
    for all callers (``cns_privacy``, ``cns_publish_audit``, ``cns_hub``).
    """

    __slots__ = ("_fast_ids", "_extra_re")

    def __init__(self, exact_ids: Iterable[str]) -> None:
        fast: set[str] = set()
        extra: list[str] = []
        for cid in exact_ids:
            if not cid:
                continue
            if _PRIV06_ID_SEGMENT_RE.fullmatch(cid):
                fast.add(cid)
            else:
                extra.append(cid)
        self._fast_ids: frozenset[str] = frozenset(fast)
        if extra:
            extra_sorted = sorted(set(extra), key=lambda s: (-len(s), s))
            self._extra_re: re.Pattern[str] | None = re.compile(
                r"(?<![A-Za-z0-9_-])(?:"
                + "|".join(re.escape(cid) for cid in extra_sorted)
                + r")(?![A-Za-z0-9_]|-[A-Za-z0-9])"
            )
        else:
            self._extra_re = None

    def __bool__(self) -> bool:
        return bool(self._fast_ids or self._extra_re is not None)

    def _iter_fast(self, text: str) -> Iterator[_Priv06TokenMatch]:
        if not self._fast_ids or not text:
            return
        fast = self._fast_ids
        for m in _PRIV06_ID_SEGMENT_RE.finditer(text):
            s = m.start()
            if s > 0 and text[s - 1] == "-":
                continue
            tok = m.group(0)
            if tok in fast:
                yield _Priv06TokenMatch(tok, s, m.end())

    def finditer(self, text: str) -> Iterator[_Priv06TokenMatch]:
        if not text:
            return
        if self._extra_re is None:
            yield from self._iter_fast(text)
            return
        hits: list[_Priv06TokenMatch] = list(self._iter_fast(text))
        for m in self._extra_re.finditer(text):
            hits.append(_Priv06TokenMatch(m.group(0), m.start(), m.end()))
        if not hits:
            return
        hits.sort(key=lambda hm: (hm._start, -(hm._end - hm._start)))
        last_end = -1
        for hm in hits:
            if hm._start >= last_end:
                yield hm
                last_end = hm._end

    def search(self, text: str) -> _Priv06TokenMatch | None:
        if not text:
            return None
        best: _Priv06TokenMatch | None = None
        for m in self._iter_fast(text):
            best = m
            break
        if self._extra_re is not None:
            m_extra = self._extra_re.search(text)
            if m_extra is not None and (
                best is None
                or m_extra.start() < best._start
                or (m_extra.start() == best._start and m_extra.end() > best._end)
            ):
                best = _Priv06TokenMatch(m_extra.group(0), m_extra.start(), m_extra.end())
        return best


class _Priv06EpicRefIndex:
    """O(tokens) ``frozenset`` index for private epic IDs.

    Supports both carrier ref segment boundaries ``(?:^|/|-|_)<id>(?:$|/|-|_)``
    and word boundaries ``\\b<id>\\b`` without ``O(refs * private_epics)`` regex loops.
    """

    __slots__ = (
        "_seg_fast",
        "_seg_spans",
        "_seg_first_tokens",
        "_seg_extra_ids",
        "_word_fast",
        "_word_extra_ids",
    )

    def __init__(self, epic_ids: Iterable[str]) -> None:
        seg_fast: set[str] = set()
        seg_spans: set[int] = set()
        seg_first: set[str] = set()
        seg_extra: list[str] = []
        word_fast: set[str] = set()
        word_extra: list[str] = []
        for ep_id in sorted(set(epic_ids)):
            if not ep_id:
                continue
            if ep_id[0] in _PRIV06_EPIC_DELIM_CHARS or ep_id[-1] in _PRIV06_EPIC_DELIM_CHARS:
                seg_extra.append(ep_id)
            else:
                parts = _PRIV06_EPIC_SEG_RE.findall(ep_id)
                if parts:
                    seg_fast.add(ep_id)
                    seg_spans.add(len(parts))
                    seg_first.add(parts[0])
                else:
                    seg_extra.append(ep_id)
            if _PRIV06_WORD_RE.fullmatch(ep_id):
                word_fast.add(ep_id)
            else:
                word_extra.append(ep_id)
        self._seg_fast: frozenset[str] = frozenset(seg_fast)
        self._seg_spans: tuple[int, ...] = tuple(sorted(seg_spans))
        self._seg_first_tokens: frozenset[str] = frozenset(seg_first)
        self._seg_extra_ids: tuple[str, ...] = tuple(seg_extra)
        self._word_fast: frozenset[str] = frozenset(word_fast)
        self._word_extra_ids: tuple[str, ...] = tuple(word_extra)

    def match_ref_ids(self, norm_ref: str) -> list[str]:
        if not norm_ref or (not self._seg_fast and not self._seg_extra_ids):
            return []
        found: set[str] = set()
        if self._seg_fast:
            spans_pos = [(m.start(), m.end()) for m in _PRIV06_EPIC_SEG_RE.finditer(norm_ref)]
            n = len(spans_pos)
            seg_fast = self._seg_fast
            first_tokens = self._seg_first_tokens
            for i in range(n):
                if norm_ref[spans_pos[i][0] : spans_pos[i][1]] not in first_tokens:
                    continue
                for k in self._seg_spans:
                    end_i = i + k - 1
                    if end_i >= n:
                        break
                    cand = norm_ref[spans_pos[i][0] : spans_pos[end_i][1]]
                    if cand in seg_fast:
                        found.add(cand)
        for ep_id in self._seg_extra_ids:
            if re.search(rf"(?:^|/|-|_){re.escape(ep_id)}(?:$|/|-|_)", norm_ref):
                found.add(ep_id)
        return sorted(found)

    def match_word_positions(self, text: str) -> dict[str, int]:
        if not text or (not self._word_fast and not self._word_extra_ids):
            return {}
        found: dict[str, int] = {}
        if self._word_fast:
            word_fast = self._word_fast
            for m in _PRIV06_WORD_RE.finditer(text):
                tok = m.group(0)
                if tok in word_fast and tok not in found:
                    found[tok] = m.start()
        for ep_id in self._word_extra_ids:
            m_ep = re.search(rf"\b{re.escape(ep_id)}\b", text)
            if m_ep is not None and ep_id not in found:
                found[ep_id] = m_ep.start()
        return found


def _get_priv06_epic_index(root: Path, private_epic_ids: set[str]) -> _Priv06EpicRefIndex:
    cache = _scan_cache()
    ckey = ("priv06_epic_index", str(root), frozenset(private_epic_ids))
    if cache is not None and ckey in cache:
        return cache[ckey]
    idx = _Priv06EpicRefIndex(private_epic_ids)
    if cache is not None:
        cache[ckey] = idx
    return idx


def _priv06_epic_scope(
    root: Path,
    configured_streams: list[dict[str, Any]],
    eff_policy: dict[str, Any],
) -> tuple[set[str], Any, Any, Any]:
    """Repo-wide private epic IDs and private card-ID matchers for PRIV-06.

    Returns ``(private_epic_ids, exclusive_prefix_id_re, exclusive_prefix_num_re, exact_private_card_id_matcher)``.
    The exact-ID matcher is an O(tokens) ``frozenset`` matcher covering cards that live in private
    epics even when their prefix is a built-in or public stage (e.g. a private ``CRM-02``); IDs that
    also exist as a public card are excluded from bare-ID matching because a bare reference is then
    indistinguishable from the public card (epic-qualified references still match through the private
    epic ID).

    Identical for every card in a repo, so it is memoized inside :func:`repo_scan_scope`
    instead of being rebuilt per card (which made full audits O(cards x epics)).
    """
    cache = _scan_cache()
    policy_map = eff_policy if isinstance(eff_policy, dict) else {}
    ckey = (
        "priv06_epic_scope",
        str(root),
        policy_map.get("repo_posture"),
        policy_map.get("private_storage_root"),
        len(configured_streams),
    )
    if cache is not None and ckey in cache:
        return cache[ckey]
    private_epic_ids: set[str] = set()
    private_card_ids: set[str] = set()
    public_card_ids: set[str] = set()
    private_prefixes_raw: set[str] = set(cns_config.private_exclusive_prefixes(repo_root=root))
    public_prefixes_set: set[str] = set(cns_config.all_stages(repo_root=root, include_local=False))
    repo_pub_custom_prefixes: tuple[str, ...] = cns_config.custom_card_id_prefixes(
        repo_root=root,
        include_local=False,
    )
    repo_priv_custom_prefixes: tuple[str, ...] | None = None
    for ep_dir in _discover_epic_dirs_for_privacy(root, configured_streams, eff_policy):
        is_priv_ep = is_epic_in_private_stream(root, ep_dir, policy=eff_policy, configured_streams=configured_streams)
        ep_local_prefixes = cns_config._extract_prefixes_from_mapping(
            cns_config._read_epic_front_matter(ep_dir)
        )
        if is_priv_ep:
            if repo_priv_custom_prefixes is None:
                repo_priv_custom_prefixes = cns_config.custom_card_id_prefixes(
                    repo_root=root,
                    include_local=True,
                )
            m = re.match(r"^(EPIC_\d+_[A-Z0-9]{3})", ep_dir.name)
            if m:
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(m.group(1))
            private_prefixes_raw.update(repo_priv_custom_prefixes)
            private_prefixes_raw.update(ep_local_prefixes)
            ep_card_ids = _epic_work_card_ids(ep_dir, read_front_matter=True)
            if _priv06_is_triage_inbox_epic(ep_dir, root, configured_streams):
                # Ship-to-Notify writes opaque ``promoted_from: INB-...`` backlinks on promoted public cards;
                # only the INB-* IDs are exempt, every other card in the stream stays an exact private ID.
                ep_card_ids = {cid for cid in ep_card_ids if not cid.upper().startswith("INB-")}
            private_card_ids.update(ep_card_ids)
        else:
            public_prefixes_set.update(repo_pub_custom_prefixes)
            public_prefixes_set.update(ep_local_prefixes)
            public_card_ids.update(_epic_work_card_ids(ep_dir, read_front_matter=False))
    private_exclusive_prefixes = sorted(private_prefixes_raw - public_prefixes_set)
    priv_pfx_id_re = (
        re.compile(
            rf"\b(?:{'|'.join(re.escape(p) for p in private_exclusive_prefixes)})-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b"
        )
        if private_exclusive_prefixes
        else None
    )
    priv_pfx_num_re = (
        re.compile(
            rf"\b(?:{'|'.join(re.escape(p) for p in private_exclusive_prefixes)})-\d+(?:-[A-Za-z0-9]+)*\b"
        )
        if private_exclusive_prefixes
        else None
    )
    exact_private_ids = private_card_ids - public_card_ids
    priv_exact_id_re = _Priv06TokenSetMatcher(exact_private_ids) if exact_private_ids else None
    result = (private_epic_ids, priv_pfx_id_re, priv_pfx_num_re, priv_exact_id_re)
    if cache is not None:
        cache[ckey] = result
        cache[("priv06_epic_index", str(root), frozenset(private_epic_ids))] = _Priv06EpicRefIndex(private_epic_ids)
    return result


def check_priv06_references(
    repo_root: Path | str,
    *,
    card_path: Path | str | None = None,
    meta: dict[str, Any] | None = None,
    body: str | None = None,
    policy: dict[str, Any] | None = None,
    redact_findings: bool | None = None,
) -> list[dict[str, Any]]:
    """Enforce Confidential-Split (PRIV-06): strict one-way Private -> Public references only.

    With ``redact_findings`` true findings name the public file, field or body line, and a stable
    ``private-ref:<sha8>`` token instead of the private identifier. ``None`` (default) leaves findings
    raw for local callers; report emitters (``check_privacy``, ``audit-public``) resolve the ``CI`` env
    via :func:`resolve_redact_findings` before calling.
    """
    redact = bool(redact_findings)
    root = Path(repo_root).expanduser().resolve()
    eff_policy = policy if policy is not None else load_privacy_policy(root)
    configured_streams = _load_all_configured_streams(root)

    rel_card = ""
    card_p: Path | None = None
    if card_path is not None:
        raw_cp = Path(card_path)
        card_p = raw_cp if raw_cp.is_absolute() else (root / raw_cp)
        rel_card = _rel_posix(card_p, root)

    eff_meta = dict(meta) if meta is not None else {}
    eff_body = body if body is not None else ""
    if card_p is not None and (meta is None or body is None) and card_p.is_file() and not card_p.is_symlink():
        parsed_meta, parsed_body = _split_card_front_matter(card_p)
        if meta is None:
            eff_meta = parsed_meta
        if body is None:
            eff_body = parsed_body

    # Check if source card itself is private (private companions MAY hold `public_ref`)
    if card_p is not None and _is_under_private_storage(card_p, root, eff_policy):
        return []
    if rel_card.startswith((".cns-local/", ".eos-local/", "internal/private/", "internal/founder-private/")):
        return []
    vis_raw = eff_meta.get("visibility")
    if vis_raw is not None:
        try:
            if normalize_visibility(vis_raw) == "local_private":
                return []
        except ValueError:
            if _is_isolated_visibility(vis_raw):
                # Isolated mount/tenant/stream visibility is recognized without warning,
                # while keeping PRIV-06 enforced against local_private path references.
                pass
            else:
                # A private-companion exemption must never be granted on an unrecognized tier:
                # keep enforcing PRIV-06 and let check_privacy surface the unknown visibility.
                _LOG.warning(
                    "Unrecognized visibility %r on card %r; PRIV-06 exemption denied (fail-closed)",
                    vis_raw,
                    rel_card or "<inline>",
                )
    if card_p is not None:
        cur_epic = card_p.parent.parent.parent if card_p.parent.name == "work" and card_p.parent.parent.name in ("_cns", "_eos") else None
        if cur_epic is not None and (cur_epic / card_p.parent.parent.name / "EPIC.md").is_file():
            if is_epic_in_private_stream(root, cur_epic, policy=eff_policy, configured_streams=configured_streams):
                return []

    priv_storage_root = str(eff_policy.get("private_storage_root") or DEFAULT_PRIVATE_STORAGE_ROOT).strip("/")
    private_prefixes: list[str] = [
        ".cns-local/streams/",
        ".cns-local/private/",
        ".eos-local/streams/",
        ".eos-local/private/",
        "internal/private/",
        "internal/founder-private/",
    ]
    if priv_storage_root and f"{priv_storage_root}/" not in private_prefixes:
        private_prefixes.append(f"{priv_storage_root}/")

    configured_private_paths: list[str] = []
    for s in configured_streams:
        is_priv_stream = (
            _has_explicit_local_private_flag(s)
            or s.get("_normalized_visibility") == "local_private"
        )
        if is_priv_stream:
            for rp in _stream_paths(s, root):
                rp_clean = rp.strip("/")
                if rp_clean and rp_clean not in configured_private_paths:
                    configured_private_paths.append(rp_clean)
                if rp_clean and f"{rp_clean}/" not in private_prefixes:
                    private_prefixes.append(f"{rp_clean}/")

    private_epic_ids, priv_pfx_id_re, priv_pfx_num_re, priv_exact_id_re = _priv06_epic_scope(
        root, configured_streams, eff_policy
    )
    private_epic_index = _get_priv06_epic_index(root, private_epic_ids)

    # Each hit: {"where": str, "label": str, "ref": str, "line": int | None}; rendered at the end so
    # raw private identifiers can be replaced by ``private-ref:<sha8>`` tokens in redacted mode.
    hits: list[dict[str, Any]] = []

    def _line_at(text: str, idx: int) -> int:
        return text.count("\n", 0, idx) + 1

    def _matches_private_ref(val: str) -> tuple[str, str] | None:
        norm = val.strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        low = norm.lower()
        if any(
            p in low
            for p in (
                ".cns-local/",
                ".eos-local/",
                ".cns-enclaves/",
                "internal/private/",
                "internal/founder-private/",
                "cns+enc://",
                "enclave://",
                "cns://git_enclave/",
            )
        ):
            return ("private storage path", val)
        if priv_storage_root and (low == priv_storage_root.lower() or (priv_storage_root.lower() + "/") in low):
            return ("private storage root", val)
        for cp in configured_private_paths:
            cp_low = cp.lower()
            if low == cp_low or low.startswith(cp_low + "/") or ("/" + cp_low + "/") in low:
                return ("private stream path", val)
        ep_hits = private_epic_index.match_word_positions(norm)
        if ep_hits:
            return ("private epic ID", min(ep_hits))
        if priv_pfx_id_re is not None:
            m_pfx = priv_pfx_id_re.search(norm)
            if m_pfx:
                return ("private-stream card ID", m_pfx.group(0))
        if priv_exact_id_re is not None:
            m_exact = priv_exact_id_re.search(norm)
            if m_exact:
                return ("private-stream card ID", m_exact.group(0))
        return None

    def _add_body_hit(label: str, ref: str, text: str, needle: str, *, idx: int | None = None) -> None:
        pos = idx if idx is not None else max(text.find(needle), 0)
        hits.append({"where": "body", "label": label, "ref": ref, "line": _line_at(text, pos)})

    for key in cns_config.CARD_RELATION_METADATA_KEYS:
        raw_val = eff_meta.get(key)
        vals = raw_val if isinstance(raw_val, (list, tuple)) else ([raw_val] if raw_val is not None else [])
        for v in vals:
            if not isinstance(v, str) or not v.strip():
                continue
            hit = _matches_private_ref(v)
            if hit:
                hits.append({"where": f"metadata {key}", "label": hit[0], "ref": hit[1], "line": None})

    # Every other front-matter string leaf (nested dicts/lists included, e.g. ``wake_on: {card_done: X}``,
    # ``routed_from``, ``owns_paths``, ``depends_on: [{card: X}]``) is scanned too, so a relation key
    # missing from the registry cannot leak a private reference. Only opaque scalar keys are skipped;
    # duplicates of the relation-key pass above collapse in the de-duplicated rendering below.
    for key, raw_val in eff_meta.items():
        key_s = str(key)
        if key_s in _PRIV06_OPAQUE_METADATA_KEYS:
            continue
        for v in _iter_string_leaves(raw_val):
            if key_s in _PRIV06_PROSE_METADATA_KEYS:
                # Prose may name built-in runtime state files (``.cns-local/device_profile.json``);
                # private/stream paths, private IDs and every path in non-prose keys stay blocked.
                v = _PRIV06_RUNTIME_STATE_FILE_RE.sub(" ", v)
            if not v.strip():
                continue
            hit = _matches_private_ref(v)
            if hit:
                hits.append({"where": f"metadata {key_s}", "label": hit[0], "ref": hit[1], "line": None})

    if eff_body:
        for link_target in _MD_LINK_RE.findall(eff_body):
            hit = _matches_private_ref(link_target)
            if hit:
                hits.append(
                    {
                        "where": "markdown link",
                        "label": hit[0],
                        "ref": hit[1],
                        "line": _line_at(eff_body, max(eff_body.find(link_target), 0)),
                    }
                )

        prose_only = _INLINE_CODE_RE.sub(" ", _FENCED_CODE_RE.sub(" ", eff_body))
        canonical_doc_conventions = frozenset(
            {
                "internal/private",
                "internal/founder-private",
                "internal/private/inbox",
                ".cns-local/private",
                ".cns-local/streams/inbox",
                ".eos-local/private",
                ".eos-local/streams/inbox",
            }
        )
        for cp in configured_private_paths:
            if len(cp) < 4:
                continue
            m_prose = re.search(rf"(?<![A-Za-z0-9_-]){re.escape(cp)}(?:[/\s`'\"]|$)", prose_only)
            if m_prose:
                _add_body_hit("configured private stream path", cp, eff_body, cp)
                continue
            if cp.lower() not in canonical_doc_conventions:
                if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(cp)}(?:[/\s`'\"]|$)", eff_body):
                    _add_body_hit("configured private stream path", cp, eff_body, cp)
            else:
                for m_cp in re.finditer(rf"(?<![A-Za-z0-9_-]){re.escape(cp)}(/[^\s`'\")]*)?", eff_body):
                    suffix = (m_cp.group(1) or "").rstrip("/")
                    if suffix and suffix.lower() not in ("/_cns", "/_cns/work", "/_eos", "/_eos/work"):
                        _add_body_hit("configured private stream path", cp, eff_body, m_cp.group(0), idx=m_cp.start())
                        break
        ep_body_hits = private_epic_index.match_word_positions(eff_body)
        for ep_id in sorted(ep_body_hits):
            _add_body_hit("private epic ID", ep_id, eff_body, ep_id, idx=ep_body_hits[ep_id])
        if priv_pfx_num_re is not None:
            for m_pfx in priv_pfx_num_re.finditer(eff_body):
                _add_body_hit("private-stream card ID", m_pfx.group(0), eff_body, m_pfx.group(0), idx=m_pfx.start())
        if priv_exact_id_re is not None:
            for m_exact in priv_exact_id_re.finditer(eff_body):
                _add_body_hit(
                    "private-stream card ID", m_exact.group(0), eff_body, m_exact.group(0), idx=m_exact.start()
                )

        # Outside code blocks/inline code, ban private storage path literals
        for pat_str in (
            r"(?:\.(?:cns|eos)-local/(?:streams|private)/[^\s)]+)",
            r"(?:internal/(?:private|founder-private)/[^\s)]+)",
        ):
            for m in re.finditer(pat_str, prose_only):
                _add_body_hit("private path", m.group(0), eff_body, m.group(0))

        # Concrete enclave URIs / storage paths are forbidden anywhere in plaintext bodies (PRIV-06 / ENC-03)
        for enc_label, enc_pat in (
            ("enclave URI", r"(?:cns\+enc|enclave)://[A-Za-z0-9._-]+/[^\s`'\"\)\]},;]+"),
            ("enclave mount URI", r"cns://git_enclave/[A-Za-z0-9._-]+(?:/[^\s`'\"\)\]},;]+)?"),
            ("enclave storage path", r"\.cns-enclaves/[A-Za-z0-9._-]+(?:/[^\s`'\"\)\]},;]+)?"),
        ):
            for m_enc in re.finditer(enc_pat, eff_body, flags=re.IGNORECASE):
                _add_body_hit(enc_label, m_enc.group(0), eff_body, m_enc.group(0), idx=m_enc.start())

    def _render(h: dict[str, Any]) -> str:
        ref_txt = private_ref_token(h["ref"]) if redact else repr(h["ref"])
        if h["where"].startswith("body"):
            where = f"body line {h['line']} references" if redact and h["line"] else "body references"
            return f"{where} {h['label']} {ref_txt}"
        where = h["where"]
        if redact and h.get("line"):
            where = f"{where} (body line {h['line']})"
        return f"{where} -> {h['label']} {ref_txt}"

    dedup_hits = list(dict.fromkeys(_render(h) for h in hits))
    if not dedup_hits:
        return []
    seen_refs: set[tuple[str, str, int | None]] = set()
    hit_refs: list[dict[str, Any]] = []
    for h in hits:
        token = private_ref_token(h["ref"])
        ident = (h["where"], token, h.get("line"))
        if ident in seen_refs:
            continue
        seen_refs.add(ident)
        hit_refs.append({"field": h["where"], "line": h.get("line"), "ref": token})

    display_path = rel_card or str(eff_meta.get("id") or "<public-artifact>")
    return [
        {
            "code": "PRIV-06",
            "severity": "error",
            "path": display_path,
            "reason": (
                f"Public/tracked artifact {display_path!r} references private storage or private epic "
                f"({'; '.join(dedup_hits[:5])})."
            ),
            "remediation": (
                "Remove all private paths, private epic/card IDs, and moved_to/promoted_from/depends_on/spec edges "
                "pointing into private storage; use `has_private_companion: true` (opaque boolean) and keep "
                "`public_ref:` strictly Private -> Public."
            ),
            "details": {"priv06_hits": dedup_hits, "priv06_refs": hit_refs, "redacted": redact},
        }
    ]


_PRIV05_BOARD_MSG_ID_RE = re.compile(r"^MSG-\d{8}-\d{6}-[A-Fa-f0-9]{4,16}$")


def _priv05_mapping_hits(mapping: dict[str, Any]) -> list[str]:
    """Return PRIV-05 markers (private-department policy / private_email PII) found in ``mapping``."""
    hits: list[str] = []
    if mapping.get("private_department") is True:
        hits.append("private_department: true")
    src_vis = str(mapping.get("source_visibility") or "").strip().lower()
    if src_vis == "private_email":
        hits.append("source_visibility: private_email")
    for pii_key in _PRIV05_PII_KEYS:
        val = mapping.get(pii_key)
        if val is not None:
            s_val = str(val).strip()
            if not s_val:
                continue
            if pii_key == "reply_to" and _PRIV05_BOARD_MSG_ID_RE.match(s_val):
                continue
            hits.append(f"{pii_key} PII")
    return hits


def _priv05_parse_reason(exc: BaseException) -> str:
    """Content-free parse-failure reason (never echoes file text, which may hold secrets)."""
    marked_cls = getattr(yaml, "MarkedYAMLError", ())
    if marked_cls and isinstance(exc, marked_cls):
        mark = getattr(exc, "problem_mark", None)
        prob = getattr(exc, "problem", None)
        loc = f" at line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
        return f"{type(exc).__name__}: {prob or 'invalid YAML'}{loc}"
    if isinstance(exc, json.JSONDecodeError):
        return f"JSONDecodeError: {exc.msg} at line {exc.lineno}, column {exc.colno}"
    return type(exc).__name__


class _Priv05TagTolerantLoader(getattr(cns_config, "_YAML_SAFE_LOADER", yaml.SafeLoader)):  # type: ignore[misc]
    """Safe YAML loader that accepts any application tag (``!Ref``, ``!!python/name:x``, ``!Sub`` ...).

    Unknown tags are constructed as their plain scalar/sequence/mapping value; nothing is imported,
    called or instantiated, so CloudFormation, mkdocs and similar configs parse instead of failing PRIV-05.
    """


def _priv05_construct_unknown_tag(loader: Any, _tag_suffix: str, node: Any) -> Any:
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_scalar(node)


if hasattr(_Priv05TagTolerantLoader, "add_multi_constructor"):
    _Priv05TagTolerantLoader.add_multi_constructor("", _priv05_construct_unknown_tag)
# else: the pure-stdlib YAML fallback shim (no PyYAML) has no tag constructors; the subclass still
# satisfies its SafeLoader-only ``load_all`` contract and unparseable files take the lexical path.


def _strip_jsonc(raw: str) -> str:
    """Strip JSONC ``//`` / ``/* */`` comments and trailing commas, leaving string literals untouched."""
    out: list[str] = []
    i, n = 0, len(raw)
    in_str = False
    while i < n:
        ch = raw[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "/":
            nl = raw.find("\n", i)
            i = n if nl < 0 else nl
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "*":
            end = raw.find("*/", i + 2)
            if end < 0:
                raise ValueError("unterminated JSONC block comment")
            out.append(" ")
            i = end + 2
            continue
        out.append(ch)
        i += 1
    no_comments = "".join(out)
    res: list[str] = []
    in_str = False
    i, n = 0, len(no_comments)
    while i < n:
        ch = no_comments[i]
        if in_str:
            res.append(ch)
            if ch == "\\" and i + 1 < n:
                res.append(no_comments[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
        elif ch == ",":
            j = i + 1
            while j < n and no_comments[j] in " \t\r\n":
                j += 1
            if j < n and no_comments[j] in "}]":
                i += 1
                continue
        res.append(ch)
        i += 1
    return "".join(res)


# Lexical PRIV-05 markers used when a structured file cannot be parsed at all (malformed or templated).
_PRIV05_LEXICAL_MARKERS: tuple[tuple[str, Any], ...] = (
    (
        "private_department: true",
        re.compile(
            r"\bprivate_department\b[\"']?\s*:\s*(?![\"']?(?:false|no|off|0|null|~)\b)\S",
            re.IGNORECASE,
        ),
    ),
    (
        "source_visibility: private_email",
        re.compile(r"\bsource_visibility\b[\"']?\s*:\s*[\"']?private_email\b", re.IGNORECASE),
    ),
    *(
        (
            f"{key} PII",
            re.compile(
                rf"\b{re.escape(key)}\b[\"']?\s*:\s*(?!(?:[\"']?(?:null\b|~)|\"MSG-\d{{8}}-\d{{6}}-[A-Fa-f0-9]{{4,16}}\"[ \t]*(?:[,}}\]\r\n#]|$)|'MSG-\d{{8}}-\d{{6}}-[A-Fa-f0-9]{{4,16}}'[ \t]*(?:[,}}\]\r\n#]|$)|MSG-\d{{8}}-\d{{6}}-[A-Fa-f0-9]{{4,16}}[ \t]*(?:[,}}\]\r\n#]|$)))[\"']?[^\s\"',}}\]#]"
                if key == "reply_to"
                else rf"\b{re.escape(key)}\b[\"']?\s*:\s*[\"']?(?!null\b|~)[^\s\"',}}\]#]",
                re.IGNORECASE,
            ),
        )
        for key in _PRIV05_PII_KEYS
    ),
)
_GO_TEMPLATE_RE = re.compile(r"\{\{.*?\}\}", re.DOTALL)


def _priv05_lexical_hits(raw: str) -> list[str]:
    """PRIV-05 markers found lexically in unparseable text (fail-closed backstop for malformed files)."""
    return [label for label, rx in _PRIV05_LEXICAL_MARKERS if rx.search(raw or "")]


def _priv05_is_go_template(suffix: str, raw: str) -> bool:
    """True for Helm/Go-template YAML (``{{ .Values.x }}``) that is not meant to parse before rendering."""
    return suffix in (".yaml", ".yml") and bool(_GO_TEMPLATE_RE.search(raw or ""))


def _priv05_load_mappings(suffix: str, raw: str) -> tuple[list[dict[str, Any]], str | None]:
    """Parse ``raw`` as JSON/JSONC (``.json``) or multi-document YAML; return ``(mappings, parse_error_reason)``.

    Empty files yield no mappings; JSONC comments/trailing commas and custom YAML tags are tolerated.
    """
    if not (raw or "").strip():
        return [], None
    try:
        if suffix == ".json":
            try:
                docs: list[Any] = [json.loads(raw)]
            except json.JSONDecodeError as first_exc:
                try:
                    docs = [json.loads(_strip_jsonc(raw))]
                except (json.JSONDecodeError, ValueError):
                    raise first_exc from None
        else:
            if hasattr(yaml, "load_all"):
                docs = list(yaml.load_all(raw, Loader=_Priv05TagTolerantLoader))
            else:  # pure-stdlib YAML fallback shim: single-document safe load
                docs = [cns_config.yaml_safe_load(raw)]
    except Exception as exc:  # noqa: BLE001 - surfaced as an explicit fail-closed PRIV-05 finding
        return [], _priv05_parse_reason(exc)
    return [d for d in docs if isinstance(d, dict)], None


def _priv05_structured_findings(
    rel_path: str,
    suffix: str,
    raw: str | None,
    *,
    strict: bool,
    local_dir_name: str,
    read_error: str | None = None,
) -> list[dict[str, Any]]:
    """PRIV-05 findings for one tracked/staged ``.yaml``/``.yml``/``.json`` payload (fail-closed on parse errors)."""
    fmt = "JSON" if suffix == ".json" else "YAML"
    err = read_error
    mappings: list[dict[str, Any]] = []
    if err is None and raw is not None:
        mappings, err = _priv05_load_mappings(suffix, raw)
    if err is not None:
        lexical_hits = _priv05_lexical_hits(raw or "") if read_error is None else []
        if lexical_hits:
            return [
                {
                    "code": "PRIV-05",
                    "severity": "error",
                    "path": rel_path,
                    "reason": (
                        f"Tracked or staged {fmt} file {rel_path!r} could not be parsed ({err}) and lexically "
                        f"contains private-department policy or private_email PII ({', '.join(lexical_hits)})."
                    ),
                    "remediation": (
                        f"Untrack/unstage (`git rm --cached {rel_path}`) and store private policies in "
                        f"`{local_dir_name}/private/policies/`, or strip the sender PII."
                    ),
                    "details": {"priv05_hits": lexical_hits, "parse_error": err, "lexical": True},
                }
            ]
        if read_error is None and _priv05_is_go_template(suffix, raw or ""):
            # ``info`` (not ``warning``): hooks always run ``--strict``, where warnings block, and a clean
            # template that only fails because it is unrendered must never block commits or pushes.
            return [
                {
                    "code": "PRIV-05",
                    "severity": "info",
                    "path": rel_path,
                    "reason": (
                        f"Template {fmt} file {rel_path!r} (Helm/Go `{{{{ ... }}}}`) cannot be parsed before rendering "
                        f"({err}); a lexical scan found no private-department policy or private_email PII."
                    ),
                    "remediation": "Review rendered output manually if it may carry private policy or PII.",
                    "details": {"priv05_hits": ["unparseable_template_file"], "parse_error": err, "lexical": True},
                }
            ]
        return [
            {
                "code": "PRIV-05",
                "severity": "error" if strict else "warning",
                "path": rel_path,
                "reason": (
                    f"Tracked or staged {fmt} file {rel_path!r} could not be parsed ({err}); PRIV-05 cannot "
                    f"verify it is free of private-department policy or private_email PII (failing closed)."
                ),
                "remediation": (
                    f"Fix the {fmt} syntax in {rel_path!r}, or untrack it (`git rm --cached {rel_path}`) "
                    f"if it is not meant to be committed."
                ),
                "details": {"priv05_hits": ["unparseable_structured_file"], "parse_error": err},
            }
        ]
    for mapping in mappings:
        hits = _priv05_mapping_hits(mapping)
        if hits:
            return [
                {
                    "code": "PRIV-05",
                    "severity": "error",
                    "path": rel_path,
                    "reason": (
                        f"Tracked or staged file {rel_path!r} contains private-department policy or "
                        f"private_email PII ({', '.join(hits)})."
                    ),
                    "remediation": (
                        f"Untrack/unstage (`git rm --cached {rel_path}` / `git reset HEAD -- {rel_path}`) and store "
                        f"private policies in `{local_dir_name}/private/policies/` or strip sender PII from tracked cards."
                    ),
                    "details": {"priv05_hits": hits},
                }
            ]
    return []


# --- Git blob scanning (staged index blobs for pre-commit, pushed ref ranges for pre-push) ---------------

BLOB_SCAN_MAX_BYTES = 32 * 1024 * 1024
_BLOB_SCAN_CHUNK = 128
_BLOB_SCAN_BATCH_BYTES = 64 * 1024 * 1024
_GIT_BLOB_TIMEOUT_S = 300
_GIT_ZERO_SHA_RE = re.compile(r"^0{40,64}$")
_CARD_BLOB_RE = re.compile(r"(?:^|/)_(?:cns|eos)/work/[^/]+\.md$")
_CARRIER_JSON_BLOB_RE = re.compile(
    r"(?:^|/)(?:lease\.json|presence\.json|messages\.jsonl|reservations\.json|"
    r"manifest\.json|subtasks\.jsonl|cortex_deltas\.jsonl|pod_epoch\.json|eviction_beacon\.json)$",
    re.IGNORECASE,
)
_CARRIER_REF_PREFIXES: tuple[str, ...] = ("refs/cns/", "refs/eos/")
_PUSHABLE_CARRIER_REF_NAMESPACES: tuple[str, ...] = (
    "refs/cns/leases",
    "refs/cns/board",
    "refs/cns/users",
    "refs/cns/control",
    "refs/cns/live",
    "refs/cns/notify",
    "refs/cns/cortex",
    "refs/cns/cortex-receipts",
    "refs/cns/checkpoints",
    "refs/cns/pod-epochs",
    "refs/cns/pod-evictions",
    "refs/cns/pods",
    "refs/cns/train",
    "refs/eos/leases",
    "refs/eos/board",
    "refs/eos/users",
    "refs/eos/control",
    "refs/eos/live",
    "refs/eos/notify",
    "refs/eos/cortex",
    "refs/eos/cortex-receipts",
    "refs/eos/checkpoints",
    "refs/eos/pod-epochs",
    "refs/eos/pod-evictions",
    "refs/eos/pods",
    "refs/eos/train",
)
_LOCAL_ONLY_CNS_REF_PREFIXES: tuple[str, ...] = (
    "refs/cns/pre-claim/",
    "refs/eos/pre-claim/",
    "refs/cns/pre-decision/",
    "refs/eos/pre-decision/",
    "refs/cns/_cache/",
    "refs/cns/_remote",
    "refs/cns/_join_ro",
    "refs/eos/_cache/",
    "refs/eos/_remote",
    "refs/eos/_join_ro",
)


def _is_pushable_carrier_ref(ref_name: str) -> bool:
    """Return True iff ``ref_name`` lives in a pushable SwarmCNS/EOS carrier ref namespace."""
    return any(
        ref_name == ns or ref_name.startswith(ns + "/")
        for ns in _PUSHABLE_CARRIER_REF_NAMESPACES
    )
_SENSITIVE_CARRIER_REF_RE = re.compile(
    r"(?:^|/|-|_)(?:crm|private|founder-private|confidential|secret|internal|nda)(?:$|/|-|_)",
    re.IGNORECASE,
)
_PRIVATE_BLOB_PREFIXES: tuple[str, ...] = (
    ".cns-local/",
    ".eos-local/",
    "internal/private/",
    "internal/founder-private/",
)


def parse_pre_push_ref_updates(text: str) -> list[dict[str, str]]:
    """Parse ``pre-push`` stdin lines (``<local_ref> <local_sha> <remote_ref> <remote_sha>``)."""
    updates: list[dict[str, str]] = []
    for lineno, line in enumerate(str(text or "").splitlines(), start=1):
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 4 or not all(re.fullmatch(r"[0-9a-fA-F]{40,64}", p) for p in (parts[1], parts[3])):
            raise ValueError(f"malformed pre-push ref update on stdin line {lineno}")
        updates.append(
            {"local_ref": parts[0], "local_sha": parts[1], "remote_ref": parts[2], "remote_sha": parts[3]}
        )
    return updates


def _blob_finding(
    code: str,
    severity: str,
    path: str,
    reason: str,
    remediation: str,
    source: str,
    sha: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    details: dict[str, Any] = {"source": source, "blob_sha": sha[:12]}
    if extra:
        details.update(extra)
    return {
        "code": code,
        "severity": severity,
        "path": path,
        "reason": reason,
        "remediation": remediation,
        "details": details,
    }


def _git_staged_blob_entries(root: Path) -> tuple[list[tuple[str, str]], str | None]:
    """Return ``[(blob_sha, rel_path)]`` for index entries differing from HEAD (index blobs, not the worktree)."""
    proc = _run_git(
        root,
        ["diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames", "--diff-filter=ACMRT"],
        timeout=_GIT_BLOB_TIMEOUT_S,
    )
    if proc.returncode != 0:
        return [], "git diff --cached failed"
    toks = proc.stdout.split(b"\x00")
    entries: list[tuple[str, str]] = []
    idx = 0
    while idx + 1 < len(toks):
        meta = toks[idx].decode("utf-8", errors="replace")
        path = toks[idx + 1].decode("utf-8", errors="replace").replace("\\", "/")
        idx += 2
        fields = meta.lstrip(":").split()
        if len(fields) < 5:
            return entries, "unparseable git diff --cached --raw output"
        new_mode, new_sha = fields[1], fields[3]
        if new_mode == "160000" or _GIT_ZERO_SHA_RE.match(new_sha):
            continue
        entries.append((new_sha, path))
    return entries, None


_REV_LIST_OBJECT_LINE_RE = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64})(?: (.*))?$")


def _parse_rev_list_objects(stdout: bytes) -> list[tuple[str, str]]:
    """Parse ``rev-list --objects`` output; a line that is not ``<sha>[ <path>]`` continues the previous path.

    Git prints object paths raw, so a path containing a newline spans several lines.
    """
    out: list[tuple[str, str]] = []
    for line in stdout.decode("utf-8", errors="replace").split("\n"):
        m = _REV_LIST_OBJECT_LINE_RE.match(line)
        if m:
            out.append((m.group(1), m.group(2) or ""))
        elif out and line:
            sha, prev = out[-1]
            out[-1] = (sha, f"{prev}\n{line}")
    return out


def _git_range_introduced_paths(root: Path, rng: list[str]) -> tuple[list[tuple[str, str]], str | None]:
    """``[(blob_sha, path)]`` for every path added/modified by commits in ``rng`` (NUL-delimited, newline-safe).

    Unlike ``rev-list --objects`` this does not dedupe by blob SHA, so a private path whose content
    already exists on the remote (an empty ``.gitkeep``, a copy of a public file) is still listed.
    ``-c`` adds merge commits' combined diff (paths differing from every parent), so an evil merge
    that introduces a private path is listed without re-listing files merged from public parents.
    """
    proc = _run_git(
        root,
        ["log", "--raw", "-z", "-c", "--root", "--no-renames", "--no-abbrev", "--diff-filter=ACMRT", "--format=", *rng],
        timeout=_GIT_BLOB_TIMEOUT_S,
    )
    if proc.returncode != 0:
        return [], "git log --raw failed"
    toks = proc.stdout.split(b"\x00")
    out: list[tuple[str, str]] = []
    idx = 0
    while idx < len(toks):
        meta = toks[idx].decode("utf-8", errors="replace").strip("\n")
        if not meta.startswith(":"):
            idx += 1
            continue
        if idx + 1 >= len(toks):
            return out, "unparseable git log --raw output"
        path = toks[idx + 1].decode("utf-8", errors="replace").replace("\\", "/")
        idx += 2
        # ``:<mode> <mode> <sha> <sha> <st>`` for one parent; combined (``-c``) merges use N leading
        # colons and N parent modes/SHAs before the result mode/SHA.
        n_parents = len(meta) - len(meta.lstrip(":"))
        fields = meta.lstrip(":").split()
        if len(fields) < 2 * n_parents + 3:
            return out, "unparseable git log --raw output"
        new_mode, new_sha = fields[n_parents], fields[2 * n_parents + 1]
        if new_mode == "160000" or _GIT_ZERO_SHA_RE.match(new_sha):
            continue
        out.append((new_sha, path))
    return out, None


def _git_pushed_range_entries(
    root: Path,
    update: dict[str, str],
    remote_name: str | None,
) -> tuple[list[tuple[str, str]], str | None]:
    """Return ``[(object_sha, path)]`` for objects and paths introduced by one pushed ref update.

    The range excludes the remote's current tip and every remote-tracking ref of the target remote,
    so already-public merged content does not block a push. Both every new object (``rev-list
    --objects``) and every introduced path (``log --raw``) are listed, so path-level privacy checks
    still see private paths whose blob already exists on the remote.
    """
    local_sha, remote_sha = update["local_sha"], update["remote_sha"]
    if _GIT_ZERO_SHA_RE.match(local_sha):
        return [], None  # ref deletion pushes no objects
    remotes_arg = f"--remotes={remote_name}" if remote_name else "--remotes"
    attempts: list[list[str]] = []
    if not _GIT_ZERO_SHA_RE.match(remote_sha):
        attempts.append([local_sha, "--not", remote_sha, remotes_arg])
    attempts.append([local_sha, "--not", remotes_arg])
    last_err = "git rev-list failed"
    for rng in attempts:
        proc = _run_git(root, ["rev-list", "--objects", *rng], timeout=_GIT_BLOB_TIMEOUT_S)
        if proc.returncode != 0:
            last_err = f"git rev-list --objects {' '.join(rng[:1])} failed"
            continue
        out = [(sha, path.replace("\\", "/")) for sha, path in _parse_rev_list_objects(proc.stdout)]
        introduced, err = _git_range_introduced_paths(root, rng)
        if err:
            return out, err
        out.extend(introduced)
        return out, None
    return [], last_err


def _git_blob_sizes(root: Path, shas: list[str]) -> tuple[dict[str, tuple[str, int]], str | None]:
    """Map ``sha -> (object_type, size)`` via ``git cat-file --batch-check``."""
    if not shas:
        return {}, None
    proc = _run_git(
        root,
        ["cat-file", "--batch-check"],
        input_bytes=("\n".join(shas) + "\n").encode("ascii"),
        timeout=_GIT_BLOB_TIMEOUT_S,
    )
    if proc.returncode != 0:
        return {}, "git cat-file --batch-check failed"
    sizes: dict[str, tuple[str, int]] = {}
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2].isdigit():
            sizes[parts[0]] = (parts[1], int(parts[2]))
    return sizes, None


def _blob_read_batches(shas: list[str], sizes: dict[str, tuple[str, int]]) -> list[list[str]]:
    """Split ``shas`` into batches bounded by count and total bytes (one oversized blob may stand alone)."""
    batches: list[list[str]] = []
    cur: list[str] = []
    cur_bytes = 0
    for sha in shas:
        size = sizes.get(sha, ("", 0))[1]
        if cur and (len(cur) >= _BLOB_SCAN_CHUNK or cur_bytes + size > _BLOB_SCAN_BATCH_BYTES):
            batches.append(cur)
            cur, cur_bytes = [], 0
        cur.append(sha)
        cur_bytes += size
    if cur:
        batches.append(cur)
    return batches


def _redact_blob_path_finding(finding: dict[str, Any], rel: str) -> dict[str, Any]:
    """Replace a private path in a blob finding with its pseudonymous ``private-ref:<sha8>`` token."""
    token = private_ref_token(rel)
    out = dict(finding)
    for key in ("path", "reason", "remediation"):
        if isinstance(out.get(key), str):
            # ``repr`` first: reasons format paths with ``!r`` (escaped newlines/quotes differ from raw).
            out[key] = out[key].replace(repr(rel), repr(token)).replace(rel, token)
    details = dict(out.get("details") or {})
    details["redacted"] = True
    out["details"] = details
    return out


def _git_read_blobs(root: Path, shas: list[str]) -> tuple[dict[str, bytes], str | None]:
    """Read blob contents for ``shas`` with one ``git cat-file --batch`` call."""
    if not shas:
        return {}, None
    proc = _run_git(
        root,
        ["cat-file", "--batch"],
        input_bytes=("\n".join(shas) + "\n").encode("ascii"),
        timeout=_GIT_BLOB_TIMEOUT_S,
    )
    if proc.returncode != 0:
        return {}, "git cat-file --batch failed"
    data = proc.stdout
    pos = 0
    out: dict[str, bytes] = {}
    while pos < len(data):
        nl = data.find(b"\n", pos)
        if nl < 0:
            return out, "malformed git cat-file --batch output"
        parts = data[pos:nl].decode("utf-8", errors="replace").split()
        pos = nl + 1
        if len(parts) == 2 and parts[1] == "missing":
            continue
        if len(parts) != 3 or not parts[2].isdigit():
            return out, "malformed git cat-file --batch header"
        size = int(parts[2])
        if parts[1] == "blob":
            out[parts[0]] = data[pos : pos + size]
        pos += size + 1
    return out, None


def _blob_path_findings(
    rel: str,
    sha: str,
    source: str,
    *,
    root: Path,
    policy: dict[str, Any],
    private_stream_paths: list[str],
    staged: bool,
) -> list[dict[str, Any]]:
    low = rel.lower()
    code = "PRIV-03" if staged else "PRIV-04"
    where = "is staged in the Git index" if staged else "is committed in the pushed range"
    out: list[dict[str, Any]] = []
    if low.startswith((".cns-local/private/policies/", ".eos-local/private/policies/")):
        return [
            _blob_finding(
                "PRIV-05",
                "error",
                rel,
                f"Private-department policy {rel!r} {where}.",
                f"Remove it from the index/history (`git rm --cached {rel}`) and keep the local state dir gitignored.",
                source,
                sha,
                {"priv05_hits": ["private_policies_dir"]},
            )
        ]
    storage_root = str(policy.get("private_storage_root") or DEFAULT_PRIVATE_STORAGE_ROOT).strip("/").lower()
    prefixes = [*_PRIVATE_BLOB_PREFIXES, *( [storage_root + "/"] if storage_root else [] )]
    prefixes.extend(p.strip("/").lower() + "/" for p in private_stream_paths if p.strip("/"))
    if rel in _PRIVATE_META_FILES or low.startswith(tuple(prefixes)):
        out.append(
            _blob_finding(
                code,
                "error",
                rel,
                f"Private SwarmCNS state or private-stream file {rel!r} {where}.",
                f"Remove it (`git rm --cached {rel}`), keep private storage gitignored, and rewrite any commit already "
                f"carrying it before pushing.",
                source,
                sha,
            )
        )
    return out


def _blob_content_findings(
    rel: str,
    sha: str,
    text: str,
    source: str,
    *,
    root: Path,
    policy: dict[str, Any],
    strict: bool,
    redact_findings: bool,
    local_dir_name: str,
    path_flagged: bool,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    synthetic = cns_secret_patterns.is_synthetic_fixture_path(rel)
    skip_priv05 = rel.startswith(_PRIV05_SKIP_PREFIXES)

    cls = classify_content_privacy(text, rel_path=rel, policy=policy, repo_root=root)
    for hb in cls.get("hard_blocks") or []:
        if hb.get("rule_code") == "hard_never_commit":
            out.append(
                _blob_finding(
                    "PRIV-08",
                    "error",
                    rel,
                    f"Blob for {rel!r} contains a raw secret/credential or credential file ({hb.get('label')}; "
                    f"preview {hb.get('preview')}).",
                    f"Remove and rotate the exposed credential; rewrite any commit already carrying it before pushing.",
                    source,
                    sha,
                    {"kind": hb.get("kind"), "decision": "deny_hard_never_commit"},
                )
            )
        elif hb.get("rule_code") == "local_private_only" and not (path_flagged or synthetic or skip_priv05):
            out.append(
                _blob_finding(
                    "PRIV-02",
                    "error",
                    rel,
                    f"Blob for {rel!r} carries an explicit local_private / private_email marker.",
                    f"Move it into a gitignored private stream (`cns privacy move`) and keep it out of Git.",
                    source,
                    sha,
                    {"decision": "block_private_in_tracked_path"},
                )
            )

    suffix = Path(rel).suffix.lower()
    if not skip_priv05 and not rel.startswith("framework/cns_templates/"):
        if suffix in (".yaml", ".yml", ".json"):
            for f in _priv05_structured_findings(
                rel, suffix, text, strict=strict, local_dir_name=local_dir_name
            ):
                f.setdefault("details", {}).update({"source": source, "blob_sha": sha[:12]})
                out.append(f)
        elif suffix == ".md":
            fm, _body = _split_front_matter_text(text)
            hits = _priv05_mapping_hits(fm) if fm else []
            if hits:
                out.append(
                    _blob_finding(
                        "PRIV-05",
                        "error",
                        rel,
                        f"Blob for {rel!r} contains private-department policy or private_email PII ({', '.join(hits)}).",
                        f"Unstage/remove it and store private policies in `{local_dir_name}/private/policies/`.",
                        source,
                        sha,
                        {"priv05_hits": hits},
                    )
                )

    if _CARD_BLOB_RE.search(rel) and not path_flagged:
        card_meta, card_body = _split_front_matter_text(text)
        for p6 in check_priv06_references(
            root,
            card_path=rel,
            meta=card_meta,
            body=card_body,
            policy=policy,
            redact_findings=redact_findings,
        ):
            details = dict(p6.get("details") or {})
            details.update({"source": source, "blob_sha": sha[:12]})
            out.append({**p6, "details": details})
    elif (
        _CARRIER_JSON_BLOB_RE.search(rel)
        or rel.startswith("<ref:refs/cns/")
        or rel.startswith("<ref:refs/eos/")
    ) and not path_flagged and not synthetic:
        parsed_records: list[Any] = []
        has_inbox_leak = "<untrusted_intake_notice" in text.lower()
        is_ref_blob = rel.startswith("<ref:refs/")
        if suffix == ".jsonl" or (is_ref_blob and "\n" in text.strip()):
            for raw_ln in text.splitlines():
                s_ln = raw_ln.strip()
                if not s_ln:
                    continue
                try:
                    rec_obj = json.loads(s_ln)
                except ValueError:
                    continue
                parsed_records.append(rec_obj)
                if isinstance(rec_obj, dict):
                    if str(rec_obj.get("channel") or "").strip().lower() == "inbox":
                        has_inbox_leak = True
                    p5_hits = _priv05_mapping_hits(rec_obj)
                    if p5_hits and not skip_priv05:
                        out.append(
                            _blob_finding(
                                "PRIV-05",
                                "error",
                                rel,
                                f"Carrier JSONL blob {rel!r} contains private-department policy or private_email PII ({', '.join(p5_hits)}).",
                                f"Strip sender PII / private policy fields before syncing {rel!r} to Git refs.",
                                source,
                                sha,
                                {"priv05_hits": p5_hits},
                            )
                        )
        else:
            try:
                parsed_doc = json.loads(text)
                parsed_records.append(parsed_doc)
                if isinstance(parsed_doc, dict) and str(parsed_doc.get("channel") or "").strip().lower() == "inbox":
                    has_inbox_leak = True
            except ValueError:
                pass
        if has_inbox_leak:
            out.append(
                _blob_finding(
                    "PRIV-06",
                    "error",
                    rel,
                    f"Carrier ref blob {rel!r} exposes quarantined #1 Inbox / untrusted_intake_notice metadata.",
                    "Filter channel=='inbox' and <untrusted_intake_notice messages before pushing refs/cns/* snapshots.",
                    source,
                    sha,
                    {"priv06_hits": ["inbox_intake_notice"]},
                )
            )
        for p6 in check_priv06_references(
            root,
            card_path=rel,
            meta={"carrier_payload": parsed_records} if parsed_records else {},
            body=text,
            policy=policy,
            redact_findings=redact_findings,
        ):
            details = dict(p6.get("details") or {})
            details.update({"source": source, "blob_sha": sha[:12]})
            out.append({**p6, "details": details})
    return out


def _scan_carrier_ref_name_findings(
    ref_name: str,
    source: str,
    *,
    root: Path,
    policy: dict[str, Any],
    configured_streams: list[dict[str, Any]],
    redact_findings: bool,
) -> list[dict[str, Any]]:
    """Check a ``refs/cns/*`` or ``refs/eos/*`` ref name for PRIV-08 secrets and PRIV-06 private IDs/slugs."""
    norm_ref = str(ref_name or "").strip()
    if not norm_ref.startswith(_CARRIER_REF_PREFIXES):
        return []
    out: list[dict[str, Any]] = []
    disp_ref = private_ref_token(norm_ref) if redact_findings else norm_ref

    secret_hits = cns_secret_patterns.scan_secrets(norm_ref)
    if secret_hits:
        sh = secret_hits[0]
        out.append(
            {
                "code": "PRIV-08",
                "severity": "error",
                "path": norm_ref if not redact_findings else disp_ref,
                "reason": (
                    f"Git carrier ref {disp_ref!r} embeds a raw secret or credential "
                    f"({sh['label']}; preview {sh['match_preview_redacted']})."
                ),
                "remediation": "Delete the carrier ref (`git update-ref -d <ref>`), rotate the exposed credential, and purge remote refs.",
                "details": {"source": source, "kind": sh["kind"], "decision": "deny_hard_never_commit"},
            }
        )

    private_epic_ids, priv_pfx_id_re, _priv_pfx_num_re, priv_exact_id_re = _priv06_epic_scope(
        root, configured_streams, policy
    )
    private_epic_index = _get_priv06_epic_index(root, private_epic_ids)
    priv_reasons: list[str] = []
    for ep_id in private_epic_index.match_ref_ids(norm_ref):
        priv_reasons.append(f"private epic ID {private_ref_token(ep_id) if redact_findings else repr(ep_id)}")
    if priv_pfx_id_re is not None:
        m_pfx = priv_pfx_id_re.search(norm_ref)
        if m_pfx:
            tok = m_pfx.group(0)
            priv_reasons.append(f"private-stream card ID {private_ref_token(tok) if redact_findings else repr(tok)}")
    if priv_exact_id_re is not None:
        m_ex = priv_exact_id_re.search(norm_ref)
        if m_ex:
            tok = m_ex.group(0)
            label_ex = f"private-stream card ID {private_ref_token(tok) if redact_findings else repr(tok)}"
            if label_ex not in priv_reasons:
                priv_reasons.append(label_ex)
    low_ref = norm_ref.lower()
    if any(p in low_ref for p in (".cns-local", ".eos-local", "internal/private", "internal/founder-private")):
        priv_reasons.append("private storage path")
    elif _SENSITIVE_CARRIER_REF_RE.search(norm_ref):
        priv_reasons.append("private/confidential/CRM slug")

    if priv_reasons:
        out.append(
            {
                "code": "PRIV-06",
                "severity": "error",
                "path": disp_ref,
                "reason": f"Git carrier ref {disp_ref!r} exposes private scope metadata ({'; '.join(priv_reasons[:4])}).",
                "remediation": (
                    "Never push `refs/cns/*` or `refs/eos/*` refs for `local_private` cards/epics; "
                    "delete the leaked ref (`git update-ref -d <ref>`)."
                ),
                "details": {"source": source, "priv06_hits": priv_reasons, "redacted": redact_findings},
            }
        )
    return out


def _has_local_cns_or_eos_refs_fast(root: Path) -> bool:
    """Zero-subprocess fast check before invoking ``git for-each-ref refs/cns refs/eos``."""
    cfg_path = _resolve_git_config_path(root)
    if cfg_path is None:
        return False
    git_dir = cfg_path.parent
    if (git_dir / "refs" / "cns").is_dir() or (git_dir / "refs" / "eos").is_dir():
        return True
    if (git_dir / "packed-refs").is_file():
        return True
    return False


def _collect_local_carrier_refs_and_entries(
    root: Path,
) -> tuple[list[tuple[str, str]], list[tuple[str, list[tuple[str, str]]]]]:
    """Return ``(refs_with_oids, [(source_label, [(blob_sha, tree_rel_path)])])`` for pushable carrier refs."""
    if not _has_local_cns_or_eos_refs_fast(root):
        return [], []
    proc = _run_git(
        root,
        ["for-each-ref", "--format=%(refname) %(objectname)", *_PUSHABLE_CARRIER_REF_NAMESPACES],
        timeout=15,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return [], []
    refs: list[tuple[str, str]] = []
    tree_sources: list[tuple[str, list[tuple[str, str]]]] = []
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if len(parts) != 2:
            continue
        ref_name, oid = parts
        if not _is_pushable_carrier_ref(ref_name) or ref_name.startswith(_LOCAL_ONLY_CNS_REF_PREFIXES):
            continue
        refs.append((ref_name, oid))
        type_proc = _run_git(root, ["cat-file", "-t", oid], timeout=10)
        obj_type = type_proc.stdout.decode("ascii", errors="replace").strip() if type_proc.returncode == 0 else ""
        if obj_type == "blob":
            tree_sources.append((f"carrier ref {ref_name}", [(oid, f"<ref:{ref_name}>")]))
            continue
        ls_proc = _run_git(root, ["ls-tree", "-r", "-z", oid], timeout=15)
        if ls_proc.returncode != 0 or not ls_proc.stdout:
            continue
        entries: list[tuple[str, str]] = []
        for raw_rec in ls_proc.stdout.split(b"\x00"):
            if not raw_rec:
                continue
            rec_txt = raw_rec.decode("utf-8", errors="replace")
            if "\t" not in rec_txt:
                continue
            hdr, rel_p = rec_txt.split("\t", 1)
            hdr_parts = hdr.split()
            if len(hdr_parts) == 3 and hdr_parts[1] == "blob":
                entries.append((hdr_parts[2], rel_p.replace("\\", "/")))
        if entries:
            tree_sources.append((f"carrier ref {ref_name}", entries))
    return refs, tree_sources


def check_git_blobs(
    repo_root: Path | str,
    *,
    staged: bool = False,
    pushed_refs: list[dict[str, str]] | None = None,
    remote_name: str | None = None,
    strict: bool = False,
    redact_findings: bool | None = None,
    pushed_fallback_head: bool = False,
) -> dict[str, Any]:
    """Scan Git object contents (not the worktree) for secrets, private markers, PRIV-05 and PRIV-06.

    ``staged=True`` inspects the blobs currently in the index (``pre-commit``), so partial staging
    and a cleaned worktree cannot hide staged content. ``pushed_refs`` (``pre-push`` ref updates)
    inspects every blob and every introduced path in the pushed commit range, so a leak removed by a
    later commit (or a private path whose blob already exists on the remote) is still caught.
    ``pushed_fallback_head`` scans ``HEAD --not --remotes[=<remote>]`` when ``pushed_refs`` is empty
    (pre-push stdin consumed by an earlier hook). With redaction on, private paths in path findings
    become ``private-ref:<sha8>`` tokens. Git failures fail closed with a ``PRIV-00`` error finding.
    """
    root = Path(repo_root).expanduser().resolve()
    redact = resolve_redact_findings(redact_findings)
    findings: list[dict[str, Any]] = []
    scanned = 0
    local_dir_name = _display_local_state_dir(root)

    def _fail(reason: str) -> None:
        findings.append(
            {
                "code": "PRIV-00",
                "severity": "error",
                "path": "<git-blobs>",
                "reason": f"Git blob privacy scan could not complete: {reason} (failing closed).",
                "remediation": "Verify the repository is healthy (`git fsck`) and re-run the privacy check.",
            }
        )

    def _summary() -> dict[str, Any]:
        err = sum(1 for f in findings if f["severity"] == "error")
        warn = sum(1 for f in findings if f["severity"] == "warning")
        return {
            "ok": err == 0 and (not strict or warn == 0),
            "strict": bool(strict),
            "repo_root": str(root),
            "is_git_repo": _is_git_repo(root),
            "blobs_scanned": scanned,
            "findings": findings,
            "counts": {"errors": err, "warnings": warn, "total": len(findings)},
        }

    if not _is_git_repo(root):
        _fail("not a Git repository")
        return _summary()
    try:
        policy = load_privacy_policy(root)
    except PrivacyPolicyError as exc:
        _fail(f"privacy policy is malformed ({exc})")
        return _summary()

    sources: list[tuple[str, bool, list[tuple[str, str]]]] = []
    if staged:
        entries, err = _git_staged_blob_entries(root)
        if err:
            _fail(err)
        sources.append(("staged index", True, entries))
    eff_pushed = list(pushed_refs or [])
    if pushed_fallback_head and not eff_pushed:
        # Empty pre-push stdin (an earlier hook line consumed it): scan everything on HEAD that is not
        # yet on the target remote instead of silently skipping the range scan.
        head = _run_git(root, ["rev-parse", "--verify", "-q", "HEAD^{commit}"], timeout=10)
        head_sha = head.stdout.decode("ascii", errors="replace").strip() if head.returncode == 0 else ""
        if head_sha:
            eff_pushed.append(
                {"local_ref": "HEAD", "local_sha": head_sha, "remote_ref": "(fallback)", "remote_sha": "0" * len(head_sha)}
            )
    for upd in eff_pushed:
        entries, err = _git_pushed_range_entries(root, upd, remote_name)
        if err:
            _fail(f"{err} for {upd.get('remote_ref', '?')}")
            continue
        sources.append((f"pushed range {upd.get('local_ref', '?')}", False, entries))

    with repo_scan_scope():
        streams = _load_all_configured_streams(root)
        checked_ref_names: set[str] = set()
        for upd in eff_pushed:
            if _GIT_ZERO_SHA_RE.match(str(upd.get("local_sha") or "")):
                continue
            for ref_key in ("local_ref", "remote_ref"):
                cand_ref = str(upd.get(ref_key) or "").strip()
                if cand_ref in checked_ref_names or not cand_ref.startswith(_CARRIER_REF_PREFIXES):
                    continue
                checked_ref_names.add(cand_ref)
                findings.extend(
                    _scan_carrier_ref_name_findings(
                        cand_ref,
                        f"pushed {ref_key}",
                        root=root,
                        policy=policy,
                        configured_streams=streams,
                        redact_findings=redact,
                    )
                )
        private_stream_paths: list[str] = []
        for s in streams:
            if (
                _has_explicit_local_private_flag(s)
                or s.get("_normalized_visibility") == "local_private"
            ):
                private_stream_paths.extend(_stream_paths(s, root))
        seen: set[tuple[str, str, str]] = set()
        for source, is_staged, entries in sources:
            # Every (blob, path) pair is checked: one blob may live at a public and a private path.
            paths_by_sha: dict[str, list[str]] = {}
            for sha, path in entries:
                rel = (path or "").lstrip("/")
                while rel.startswith("./"):
                    rel = rel[2:]
                if not rel:
                    if source.startswith("pushed range "):
                        rel = f"<ref:{source[len('pushed range '):]}>"
                    else:
                        continue
                bucket = paths_by_sha.setdefault(sha, [])
                if rel not in bucket:
                    bucket.append(rel)
            meta, err = _git_blob_sizes(root, list(paths_by_sha))
            if err:
                _fail(err)
                continue
            blob_shas = [s for s in paths_by_sha if meta.get(s, ("", 0))[0] == "blob"]

            def _path_checks(sha: str, rel: str) -> list[dict[str, Any]]:
                found = _blob_path_findings(
                    rel,
                    sha,
                    source,
                    root=root,
                    policy=policy,
                    private_stream_paths=private_stream_paths,
                    staged=is_staged,
                )
                if redact:
                    found = [_redact_blob_path_finding(f, rel) for f in found]
                return found

            readable: list[str] = []
            for s in blob_shas:
                if meta[s][1] <= BLOB_SCAN_MAX_BYTES:
                    readable.append(s)
                    continue
                for rel in paths_by_sha[s]:
                    if (source, s, rel) in seen:
                        continue
                    seen.add((source, s, rel))
                    path_findings = _path_checks(s, rel)
                    findings.extend(path_findings)
                    if not path_findings:
                        findings.append(
                            _blob_finding(
                                "PRIV-WARN",
                                "warning",
                                rel,
                                f"Blob for {rel!r} exceeds {BLOB_SCAN_MAX_BYTES} bytes and was not content-scanned.",
                                "Review it manually or keep it out of Git.",
                                source,
                                s,
                            )
                        )
            for chunk in _blob_read_batches(readable, meta):
                contents, err = _git_read_blobs(root, chunk)
                if err:
                    _fail(err)
                for sha in chunk:
                    if sha not in contents:
                        _fail(f"blob {sha[:12]} could not be read")
                        continue
                    raw = contents[sha]
                    is_binary = b"\x00" in raw[:8192]
                    text = "" if is_binary else raw.decode("utf-8-sig", errors="replace")
                    for rel in paths_by_sha[sha]:
                        if (source, sha, rel) in seen:
                            continue
                        seen.add((source, sha, rel))
                        scanned += 1
                        path_findings = _path_checks(sha, rel)
                        findings.extend(path_findings)
                        if is_binary:
                            continue
                        content_findings = _blob_content_findings(
                            rel,
                            sha,
                            text,
                            source,
                            root=root,
                            policy=policy,
                            strict=strict,
                            redact_findings=redact,
                            local_dir_name=local_dir_name,
                            path_flagged=bool(path_findings),
                        )
                        if redact:
                            # A private path must never reappear in a content finding (PRIV-05/PRIV-08 on a
                            # path-flagged blob); PRIV-02/PRIV-05 paths are redacted even on tracked paths.
                            content_findings = [
                                _redact_blob_path_finding(f, rel)
                                if (path_findings or f.get("code") in ("PRIV-02", "PRIV-05"))
                                else f
                                for f in content_findings
                            ]
                        findings.extend(content_findings)
    return _summary()


def check_privacy(
    repo_root: Path | str,
    strict: bool = False,
    *,
    redact_findings: bool | None = None,
    staged_blobs: bool = False,
    pushed_refs: list[dict[str, str]] | None = None,
    remote_name: str | None = None,
    pushed_fallback_head: bool = False,
) -> dict[str, Any]:
    """Audit all private streams and private-policy cards against ``.gitignore`` and Git index/HEAD.

    ``staged_blobs`` / ``pushed_refs`` / ``pushed_fallback_head`` additionally scan staged index blobs
    and pushed ref ranges (see :func:`check_git_blobs`) and merge those findings into the returned report.
    """
    redact = resolve_redact_findings(redact_findings)
    with repo_scan_scope():
        report = _check_privacy_impl(repo_root, strict=strict, redact_findings=redact)
    if staged_blobs or pushed_refs or pushed_fallback_head:
        blob_report = check_git_blobs(
            repo_root,
            staged=staged_blobs,
            pushed_refs=pushed_refs,
            remote_name=remote_name,
            strict=strict,
            redact_findings=redact,
            pushed_fallback_head=pushed_fallback_head,
        )
        report["findings"] = [*report["findings"], *blob_report["findings"]]
        err_count = sum(1 for f in report["findings"] if f["severity"] == "error")
        warn_count = sum(1 for f in report["findings"] if f["severity"] == "warning")
        report["counts"] = {"errors": err_count, "warnings": warn_count, "total": len(report["findings"])}
        report["ok"] = err_count == 0 and (not strict or warn_count == 0)
        report["blobs_scanned"] = blob_report["blobs_scanned"]
    if _should_invoke_privacy_plugins(repo_root):
        _root_pg = Path(repo_root).expanduser().resolve()
        _pol_pg = load_privacy_policy(_root_pg)
        _pg_res = evaluate_privacy_gate_with_plugins(
            {
                "allow": bool(report.get("ok", True)),
                "scope_id": "public",
                "findings": list(report.get("findings") or ()),
                "reasons": [],
            },
            policy=_pol_pg,
            source_scope="public",
            repo_root=_root_pg,
            repo_posture=str(_pol_pg.get("repo_posture") or ""),
        )
        _existing_count = len(report.get("findings") or ())
        _plugin_findings = list(_pg_res.get("findings") or ())
        if len(_plugin_findings) > _existing_count:
            for _pf in _plugin_findings[_existing_count:]:
                if isinstance(_pf, dict):
                    _fd = dict(_pf)
                else:
                    _fd = {
                        "code": str(getattr(_pf, "rule_id", None) or "PRIV_PLUGIN"),
                        "severity": str(getattr(_pf, "severity", None) or "error").lower(),
                        "path": str(getattr(_pf, "target_ref", None) or ""),
                        "reason": str(getattr(_pf, "message", None) or _pf),
                        "remediation": "Resolve PrivacyGateProvider plugin finding.",
                    }
                _fd.setdefault("code", str(_fd.get("rule_id") or "PRIV_PLUGIN"))
                _fd.setdefault("severity", "error")
                _fd.setdefault("path", "")
                _fd.setdefault("reason", str(_fd.get("message") or "PrivacyGateProvider plugin finding"))
                _fd.setdefault("remediation", "Resolve PrivacyGateProvider plugin finding.")
                report["findings"].append(_fd)
        _err_c = sum(1 for f in report["findings"] if f.get("severity") == "error")
        _warn_c = sum(1 for f in report["findings"] if f.get("severity") == "warning")
        report["counts"] = {"errors": _err_c, "warnings": _warn_c, "total": len(report["findings"])}
        report["ok"] = bool(report.get("ok", True)) and bool(_pg_res.get("allow", True)) and _err_c == 0 and (not strict or _warn_c == 0)
        if _pg_res.get("extension_hooks"):
            report["extension_hooks"] = list(_pg_res["extension_hooks"])
    return report


def _check_privacy_impl(
    repo_root: Path | str,
    strict: bool = False,
    *,
    redact_findings: bool | None = None,
) -> dict[str, Any]:
    root = Path(repo_root).expanduser().resolve()
    local_dir_name = _display_local_state_dir(root)
    cfg_rel = _display_repo_config_rel(root)
    findings: list[dict[str, Any]] = []

    def _add_finding(
        *,
        code: str,
        severity: str,
        path: str,
        reason: str,
        remediation: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        item: dict[str, Any] = {
            "code": code,
            "severity": severity,
            "path": path,
            "reason": reason,
            "remediation": remediation,
        }
        if details:
            item["details"] = details
        findings.append(item)

    try:
        policy = load_privacy_policy(root)
    except PrivacyPolicyError as exc:
        _add_finding(
            code="PRIV-00",
            severity="error",
            path=str(exc.details.get("path") or f"{local_dir_name}/privacy_policy.yaml"),
            reason=str(exc),
            remediation="Fix the malformed privacy policy configuration.",
            details={"decision": exc.decision},
        )
        return {
            "ok": False,
            "strict": bool(strict),
            "repo_root": str(root),
            "is_git_repo": _is_git_repo(root),
            "policy": {},
            "private_streams_checked": 0,
            "cards_checked": 0,
            "private_cards_checked": 0,
            "findings": findings,
            "counts": {"errors": 1, "warnings": 0, "total": 1},
        }

    configured_streams = _load_all_configured_streams(root)
    private_streams = [
        s
        for s in configured_streams
        if (
            _has_explicit_local_private_flag(s)
            or s.get("_normalized_visibility") == "local_private"
        )
    ]
    epic_dirs = _discover_epic_dirs_for_privacy(root, configured_streams, policy)

    pin_status = verify_repo_privacy_pin(root, policy)
    if not pin_status.get("valid", True):
        _add_finding(
            code="PRIV-00",
            severity="error",
            path=f"{local_dir_name}/privacy_policy.yaml",
            reason=str(pin_status.get("message") or "Repository privacy posture pin mismatch or tampered ledger."),
            remediation=f"Verify `{cfg_rel}` and re-pin explicitly as a human via `cns privacy posture --set <posture>`.",
            details={"decision": pin_status.get("reason", "deny_policy_pin_tampered")},
        )
    elif pin_status.get("unpinned_relaxed_remote"):
        cur_p = str(policy.get("repo_posture") or "private_team")
        set_hint = "private_may_publish" if cur_p == "local_only" else cur_p
        _add_finding(
            code="PRIV-07",
            severity="warning",
            path=cfg_rel,
            reason=str(pin_status.get("warning") or f"Relaxed posture {cur_p!r} on remote repo is not pinned."),
            remediation=f"Run `cns privacy posture --set {set_hint}` as a human to pin this posture out-of-band.",
            details={"repo_posture": policy.get("repo_posture")},
        )

    is_git, tracked_files, staged_files = _git_tracked_and_staged_files(root)
    combined_git = tracked_files | staged_files

    ignore_candidates: list[str] = []
    for s in private_streams:
        ignore_candidates.extend(_stream_paths(s, root))
        for rp in _stream_paths(s, root):
            ignore_candidates.append(f"{rp.rstrip('/')}/.privacy_probe.md")

    card_records: list[dict[str, Any]] = []
    for ep_dir in epic_dirs:
        work_dirs = [ep_dir / m / "work" for m in ("_cns", "_eos") if (ep_dir / m / "work").is_dir()]
        if not work_dirs:
            continue
        owning_stream = _resolve_stream_for_epic(ep_dir, root, configured_streams)
        owning_sid = str((owning_stream or {}).get("id") or "").strip() or None
        explicit_owning_cat = str((owning_stream or {}).get("category") or "").strip() or None
        inferred_owning_cat = None if explicit_owning_cat else _infer_epic_category(
            ep_dir.name, _rel_posix(ep_dir, root)
        )
        owning_stype = str(
            (owning_stream or {}).get("stream_type")
            or (owning_stream or {}).get("type")
            or (owning_stream or {}).get("kind")
            or ""
        ).strip() or None
        ep_is_private_stream = (
            _has_explicit_local_private_flag(owning_stream)
            or _is_under_private_storage(ep_dir, root, policy)
        )
        card_files = [
            cf
            for wd in work_dirs
            for cf in sorted(wd.glob("*.md"))
        ]
        for cf in card_files:
            if cf.is_symlink():
                continue
            meta, _body = _split_card_front_matter(cf)
            card_stream = str(meta.get("stream") or "").strip() or None
            card_stream_cat = explicit_owning_cat
            card_inferred_cat = inferred_owning_cat
            card_stype = owning_stype
            if card_stream and card_stream != owning_sid:
                matched_s = next(
                    (s for s in configured_streams if str(s.get("id") or "").strip().lower() == card_stream.lower()),
                    None,
                )
                if matched_s is not None:
                    if matched_s.get("category"):
                        card_stream_cat = str(matched_s["category"]).strip()
                        card_inferred_cat = None
                    stype_val = matched_s.get("stream_type") or matched_s.get("type") or matched_s.get("kind")
                    if stype_val:
                        card_stype = str(stype_val).strip()
            reasons = _explain_private_policy_match(
                visibility=meta.get("visibility"),
                stream_id=card_stream or owning_sid,
                stream_category=card_stream_cat,
                stream_type=card_stype,
                tags=meta.get("tags") if isinstance(meta.get("tags"), list) else [],
                card_meta=meta,
                policy=policy,
                repo_root=root,
                _inferred_category=card_inferred_cat,
            )
            if card_stream and owning_sid and card_stream != owning_sid:
                extra_reasons = _explain_private_policy_match(
                    visibility=meta.get("visibility"),
                    stream_id=owning_sid,
                    stream_category=explicit_owning_cat,
                    stream_type=owning_stype,
                    tags=meta.get("tags") if isinstance(meta.get("tags"), list) else [],
                    card_meta=meta,
                    policy=policy,
                    repo_root=root,
                    _inferred_category=inferred_owning_cat,
                )
                for r in extra_reasons:
                    if r not in reasons:
                        reasons.append(r)

            rel_card = _rel_posix(cf, root)
            matches_policy = bool(reasons)
            if matches_policy or ep_is_private_stream:
                ignore_candidates.append(rel_card)
            raw_card_vis = meta.get("visibility")
            card_vis_invalid: str | None = None
            if raw_card_vis is not None:
                try:
                    normalize_visibility(raw_card_vis)
                except ValueError:
                    if not _is_isolated_visibility(raw_card_vis):
                        card_vis_invalid = str(raw_card_vis)
            card_records.append({
                "path": cf,
                "rel_path": rel_card,
                "epic_rel": _rel_posix(ep_dir, root),
                "in_private_stream": ep_is_private_stream,
                "matches_policy": matches_policy,
                "reasons": reasons,
                "card_id": str(meta.get("id") or cf.stem),
                "visibility_invalid": card_vis_invalid,
            })

    for meta_rel in _PRIVATE_META_FILES:
        if (root / meta_rel).exists():
            ignore_candidates.append(meta_rel)

    ignored_set = _git_check_ignored(root, sorted(set(ignore_candidates))) if is_git else set()

    # 1. Check private-only config/metadata files themselves (never staged or tracked)
    for meta_rel in _PRIVATE_META_FILES:
        if meta_rel in staged_files:
            _add_finding(
                code="PRIV-03",
                severity="error",
                path=meta_rel,
                reason=f"Private SwarmCNS config {meta_rel!r} is staged for commit in Git.",
                remediation=f"Unstage immediately with `git reset HEAD -- {meta_rel}` and ensure it is in `.gitignore`.",
            )
        elif meta_rel in tracked_files:
            _add_finding(
                code="PRIV-04",
                severity="error",
                path=meta_rel,
                reason=f"Private SwarmCNS config {meta_rel!r} is tracked in Git (`git ls-files`).",
                remediation=f"Untrack with `git rm --cached {meta_rel}` and ensure it is in `.gitignore`.",
            )

    # 2. Check every private: true stream
    for s in private_streams:
        sid = str(s.get("id") or "<unnamed>")
        for rp in _stream_paths(s, root):
            staged_hits = _path_has_tracked_or_staged_files(rp, staged_files)
            tracked_hits = _path_has_tracked_or_staged_files(rp, tracked_files - staged_files)
            if staged_hits:
                _add_finding(
                    code="PRIV-03",
                    severity="error",
                    path=rp,
                    reason=(
                        f"Private stream {sid!r} has {len(staged_hits)} staged file(s) in Git index: "
                        f"{', '.join(staged_hits[:5])}"
                    ),
                    remediation=f"Unstage immediately (`git reset HEAD -- {rp}`) and verify `.gitignore` covers `{rp}/`.",
                    details={"stream_id": sid, "staged_files": staged_hits[:20]},
                )
            if tracked_hits:
                _add_finding(
                    code="PRIV-04",
                    severity="error",
                    path=rp,
                    reason=(
                        f"Private stream {sid!r} has {len(tracked_hits)} Git-tracked file(s): "
                        f"{', '.join(tracked_hits[:5])}"
                    ),
                    remediation=f"Untrack (`git rm -r --cached {rp}`) and add `{rp}/` to `.gitignore`.",
                    details={"stream_id": sid, "tracked_files": tracked_hits[:20]},
                )
            if is_git:
                probe_rel = f"{rp.rstrip('/')}/.privacy_probe.md"
                if rp not in ignored_set and probe_rel not in ignored_set:
                    _add_finding(
                        code="PRIV-01",
                        severity="error",
                        path=rp,
                        reason=f"Private stream {sid!r} path {rp!r} is NOT ignored by Git (`git check-ignore`).",
                        remediation=f"Add `{rp}/` to `.gitignore` or relocate the stream under `{local_dir_name}/streams/`.",
                        details={"stream_id": sid},
                    )
            else:
                _add_finding(
                    code="PRIV-01",
                    severity="error" if strict else "warning",
                    path=rp,
                    reason=(
                        f"Private stream {sid!r} path {rp!r} cannot be verified by `git check-ignore` "
                        f"(not a Git repository)."
                    ),
                    remediation="Initialize Git and ensure `.gitignore` ignores this private stream path.",
                    details={"stream_id": sid, "non_git": True},
                )

    # 2b. Unrecognized visibility strings are clamped fail-closed to local_private; surface them explicitly.
    unknown_vis_severity = "error" if strict else "warning"
    for s in configured_streams:
        bad_stream_vis = s.get("_visibility_invalid")
        if bad_stream_vis is None:
            continue
        sid = str(s.get("id") or "<unnamed>")
        _add_finding(
            code="PRIV-00",
            severity=unknown_vis_severity,
            path=cfg_rel,
            reason=(
                f"Stream {sid!r} declares unrecognized visibility {bad_stream_vis!r}; "
                "it is clamped fail-closed to 'local_private'."
            ),
            remediation="Set visibility to one of: public, repo_private, tracked, local_private, private.",
            details={"decision": "unknown_visibility", "stream_id": sid},
        )
    for rec in card_records:
        if rec.get("visibility_invalid") is None or rec["in_private_stream"]:
            continue
        _add_finding(
            code="PRIV-00",
            severity=unknown_vis_severity,
            path=rec["rel_path"],
            reason=(
                f"Card {rec['card_id']} declares unrecognized visibility {rec['visibility_invalid']!r}; "
                "it is clamped fail-closed to 'local_private'."
            ),
            remediation="Set visibility to one of: public, repo_private, tracked, local_private, private.",
            details={"decision": "unknown_visibility", "card_id": rec["card_id"]},
        )

    # 3. Check every private-policy or private-stream card via evaluate_card_privacy_gate()
    private_cards_checked = 0
    for rec in card_records:
        if not rec["matches_policy"] and not rec["in_private_stream"]:
            continue
        private_cards_checked += 1
        rel_card = rec["rel_path"]
        is_staged = rel_card in staged_files
        is_tracked = rel_card in tracked_files
        is_ignored = rel_card in ignored_set if is_git else False
        decision = evaluate_card_privacy_gate(
            rec["matches_policy"],
            rec["in_private_stream"],
            is_ignored,
            is_staged or is_tracked,
            bool(policy.get("auto_redirect_enabled", False)),
        )
        if decision in ("allow_tracked", "allow_private_gitignored"):
            continue

        why = "; ".join(rec["reasons"]) if rec["reasons"] else "lives in a private: true stream"
        if decision == "block_private_staged_or_tracked":
            kind_lbl = "staged for commit" if is_staged else "tracked in Git (`git ls-files`)"
            _add_finding(
                code="PRIV-03" if is_staged else "PRIV-04",
                severity="error",
                path=rel_card,
                reason=f"Private card {rec['card_id']} ({why}) is {kind_lbl}.",
                remediation=(
                    f"Untrack/unstage (`git rm --cached {rel_card}`) and move it into a gitignored private stream "
                    f"with `cns privacy move {rel_card} --to-stream <PRIVATE_STREAM>`."
                ),
                details={"gate_decision": decision, "card_id": rec["card_id"]},
            )
        elif decision == "block_private_not_gitignored":
            _add_finding(
                code="PRIV-01",
                severity="error" if (is_git or strict) else "warning",
                path=rel_card,
                reason=(
                    f"Private card {rec['card_id']} in private stream ({rec['epic_rel']}) is NOT gitignored."
                    if is_git
                    else f"Private card {rec['card_id']} cannot be verified by `git check-ignore` (not a Git repository)."
                ),
                remediation=f"Add `{rec['epic_rel']}/` to `.gitignore` or relocate under `{local_dir_name}/streams/`.",
                details={"gate_decision": decision, "card_id": rec["card_id"]},
            )
        else:
            pin_ok = bool(pin_status.get("valid", True))
            reasons_low = " ".join(str(r).lower() for r in rec.get("reasons") or [])
            non_exceptable_reason = any(
                tok in reasons_low
                for tok in (
                    "local_private_only",
                    "local_private",
                    "visibility is 'private'",
                    "visibility is \"private\"",
                    "private_email",
                    "hard floor",
                    "hard_floor",
                    "triage_inbox",
                    "private_department",
                )
            )
            exc_check = (
                has_valid_privacy_exception(root, rel_card, "PRIV-02")
                if (pin_ok and not non_exceptable_reason)
                else {"valid": False}
            )
            if exc_check["valid"]:
                continue
            _add_finding(
                code="PRIV-02",
                severity="error",
                path=rel_card,
                reason=f"Private card {rec['card_id']} ({why}) resides in tracked directory {rec['epic_rel']!r}.",
                remediation=(
                    f"Move physically to a verified gitignored private stream: "
                    f"`cns privacy move {rel_card} --to-stream <PRIVATE_STREAM>`."
                ),
                details={"gate_decision": decision, "card_id": rec["card_id"]},
            )

    # 3b. PRIV-06 (Confidential-Split) + Layer-0 raw credentials on tracked cards
    for rec in card_records:
        if rec["in_private_stream"]:
            continue
        rel_card = rec["rel_path"]
        cf_path = rec["path"]
        card_meta, card_body = _split_card_front_matter(cf_path)
        for p6 in check_priv06_references(
            root,
            card_path=cf_path,
            meta=card_meta,
            body=card_body,
            policy=policy,
            redact_findings=redact_findings,
        ):
            _add_finding(
                code=p6["code"],
                severity=p6["severity"],
                path=p6["path"],
                reason=p6["reason"],
                remediation=p6["remediation"],
                details=p6.get("details"),
            )
        if not cns_secret_patterns.is_synthetic_fixture_path(rel_card):
            try:
                raw_card_txt = cf_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                raw_card_txt = ""
            if raw_card_txt and cns_secret_patterns.has_raw_credential(raw_card_txt):
                _add_finding(
                    code="PRIV-08",
                    severity="error",
                    path=rel_card,
                    reason=f"Tracked card {rec['card_id']} contains a raw secret/credential, SSN, or payment PAN (Layer-0 hard_never_commit).",
                    remediation=f"Remove and rotate the exposed credential in {rel_card!r} immediately.",
                    details={"decision": "deny_hard_never_commit", "card_id": rec["card_id"]},
                )

    # 4. PRIV-05: Detect private-department policies or private_email / sender_email / reply_to PII in tracked/staged files
    if is_git:
        priv05_seen: set[str] = set()

        def _check_priv05_mapping(rel_p: str, mapping: dict[str, Any]) -> None:
            if rel_p in priv05_seen:
                return
            hits = _priv05_mapping_hits(mapping)
            if hits:
                priv05_seen.add(rel_p)
                _add_finding(
                    code="PRIV-05",
                    severity="error",
                    path=rel_p,
                    reason=(
                        f"Tracked or staged file {rel_p!r} contains private-department policy or "
                        f"private_email PII ({', '.join(hits)})."
                    ),
                    remediation=(
                        f"Untrack/unstage (`git rm --cached {rel_p}` / `git reset HEAD -- {rel_p}`) and store "
                        f"private policies in `{local_dir_name}/private/policies/` or strip sender PII from tracked cards."
                    ),
                    details={"priv05_hits": hits},
                )

        # (a) Any tracked/staged file under .cns-local/private/policies/ or .eos-local/private/policies/
        for rel_p in sorted(combined_git):
            norm_rel = rel_p.replace("\\", "/")
            while norm_rel.startswith("./"):
                norm_rel = norm_rel[2:]
            if (
                norm_rel.startswith((".cns-local/private/policies/", ".eos-local/private/policies/"))
                or norm_rel in (".cns-local/private/policies", ".eos-local/private/policies")
            ):
                local_root_name = norm_rel.split("/", 1)[0]
                priv05_seen.add(norm_rel)
                _add_finding(
                    code="PRIV-05",
                    severity="error",
                    path=norm_rel,
                    reason=f"Private-department policy {norm_rel!r} is tracked or staged in Git.",
                    remediation=f"Untrack/unstage immediately (`git rm --cached {norm_rel}`) and keep `{local_root_name}/` gitignored.",
                    details={"priv05_hits": ["private_policies_dir"]},
                )
                continue

            if norm_rel.startswith(_PRIV05_SKIP_PREFIXES):
                continue
            if norm_rel.startswith("framework/cns_templates/"):
                continue

            full_p = root / norm_rel
            if full_p.is_symlink() or not full_p.is_file():
                continue

            suf = full_p.suffix.lower()
            if suf == ".md":
                fm, _ = _split_card_front_matter(full_p)
                if fm:
                    _check_priv05_mapping(norm_rel, fm)
            elif suf in (".yaml", ".yml", ".json"):
                # Parse failures are surfaced as explicit PRIV-05 findings (fail closed), never swallowed.
                raw_s: str | None = None
                read_err: str | None = None
                try:
                    raw_s = full_p.read_text(encoding="utf-8-sig", errors="replace")
                except OSError as exc:
                    read_err = f"read failed: {type(exc).__name__}"
                if norm_rel in priv05_seen:
                    continue
                for fnd in _priv05_structured_findings(
                    norm_rel,
                    suf,
                    raw_s,
                    strict=bool(strict),
                    local_dir_name=local_dir_name,
                    read_error=read_err,
                ):
                    priv05_seen.add(norm_rel)
                    findings.append(fnd)

        # (b) Unignored .cns-local/private/policies/ or .eos-local/private/policies/ on disk
        for local_dir_name in (".cns-local", ".eos-local"):
            priv_pol_dir = root / local_dir_name / "private" / "policies"
            if priv_pol_dir.is_dir() and not priv_pol_dir.is_symlink():
                pol_rel = f"{local_dir_name}/private/policies"
                probe_pol = f"{pol_rel}/.privacy_probe.yaml"
                pol_ignored = _git_check_ignored(root, [pol_rel, probe_pol])
                if pol_rel not in pol_ignored and probe_pol not in pol_ignored:
                    _add_finding(
                        code="PRIV-05",
                        severity="error",
                        path=pol_rel,
                        reason=f"Private-department policies directory `{pol_rel}` is NOT gitignored.",
                        remediation=f"Add `{local_dir_name}/` to `.gitignore` immediately.",
                        details={"priv05_hits": ["unignored_private_policies_dir"]},
                    )

        # (c) Scan local refs/cns/* & refs/eos/* carrier ref names and JSON/JSONL blobs for PRIV-06 & PRIV-08
        carrier_refs, carrier_tree_sources = _collect_local_carrier_refs_and_entries(root)
        for c_ref_name, _c_oid in carrier_refs:
            findings.extend(
                _scan_carrier_ref_name_findings(
                    c_ref_name,
                    "local carrier ref",
                    root=root,
                    policy=policy,
                    configured_streams=configured_streams,
                    redact_findings=bool(redact_findings),
                )
            )
        for c_source, c_entries in carrier_tree_sources:
            c_paths_by_sha: dict[str, list[str]] = {}
            for c_sha, c_path in c_entries:
                c_rel = (c_path or "").lstrip("/")
                if not c_rel:
                    continue
                c_bucket = c_paths_by_sha.setdefault(c_sha, [])
                if c_rel not in c_bucket:
                    c_bucket.append(c_rel)
            c_meta, c_err = _git_blob_sizes(root, list(c_paths_by_sha))
            if c_err:
                continue
            c_readable = [
                s for s in c_paths_by_sha
                if c_meta.get(s, ("", 0))[0] == "blob" and c_meta[s][1] <= BLOB_SCAN_MAX_BYTES
            ]
            for c_chunk in _blob_read_batches(c_readable, c_meta):
                c_contents, c_read_err = _git_read_blobs(root, c_chunk)
                if c_read_err:
                    continue
                for c_sha in c_chunk:
                    raw_c = c_contents.get(c_sha)
                    if raw_c is None or b"\x00" in raw_c[:8192]:
                        continue
                    c_text = raw_c.decode("utf-8-sig", errors="replace")
                    for c_rel in c_paths_by_sha[c_sha]:
                        findings.extend(
                            _blob_content_findings(
                                c_rel,
                                c_sha,
                                c_text,
                                c_source,
                                root=root,
                                policy=policy,
                                strict=bool(strict),
                                redact_findings=bool(redact_findings),
                                local_dir_name=local_dir_name,
                                path_flagged=False,
                            )
                        )

    err_count = sum(1 for f in findings if f["severity"] == "error")
    warn_count = sum(1 for f in findings if f["severity"] == "warning")
    ok = (err_count == 0) and (not strict or warn_count == 0)

    return {
        "ok": ok,
        "strict": bool(strict),
        "repo_root": str(root),
        "is_git_repo": is_git,
        "policy": policy,
        "private_streams_checked": len(private_streams),
        "cards_checked": len(card_records),
        "private_cards_checked": private_cards_checked,
        "findings": findings,
        "counts": {
            "errors": err_count,
            "warnings": warn_count,
            "total": len(findings),
        },
    }


def format_privacy_report(report: dict[str, Any]) -> str:
    """Render a human-readable summary of ``check_privacy()`` results."""
    c = report.get("counts") or {}
    lines = [
        f"SwarmCNS Privacy Check ({'PASS' if report.get('ok') else 'FAIL'}) — {report.get('repo_root')}",
        (
            f"Checked {report.get('private_streams_checked', 0)} private stream(s), "
            f"{report.get('private_cards_checked', 0)}/{report.get('cards_checked', 0)} private card(s) — "
            f"{c.get('errors', 0)} error(s), {c.get('warnings', 0)} warning(s)"
        ),
    ]
    findings = report.get("findings") or []
    if not findings:
        lines.append("OK: no unignored, staged, or tracked private streams or cards detected.")
    else:
        lines.append("")
        for f in findings:
            lines.append(f"  [{str(f.get('severity', 'error')).upper()}] {f.get('code')} {f.get('path')}")
            lines.append(f"    Issue: {f.get('reason')}")
            lines.append(f"    Fix:   {f.get('remediation')}")
    return "\n".join(lines)


def _resolve_git_hooks_dir(root: Path) -> Path:
    if not _is_git_repo(root):
        raise PrivacyPolicyError(
            f"Cannot install git hooks: {root} is not a Git repository",
            decision="block_private_not_gitignored",
            details={"repo_root": str(root)},
        )
    proc = _run_git(root, ["rev-parse", "--git-path", "hooks"], timeout=5)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise PrivacyPolicyError(
            f"Failed to resolve Git hooks directory in {root}",
            decision="block_private_not_gitignored",
            details={"repo_root": str(root)},
        )
    raw = proc.stdout.decode("utf-8", errors="replace").strip()
    p = Path(raw)
    return p.resolve() if p.is_absolute() else (root / p).resolve()


def _repo_declares_cli_runtime(root: Path) -> bool:
    get_rt = getattr(cns_config, "get_repo_runtime_mode", None)
    if callable(get_rt):
        try:
            return str(get_rt(root)).strip().lower() == "cli"
        except Exception:
            pass
    cfg_path = _find_shared_repo_config_path(root)
    if cfg_path is None or cfg_path.is_symlink() or not cfg_path.is_file():
        return False
    try:
        doc = _load_yaml_mapping(cfg_path, label="cns_repo_config.yaml")
    except PrivacyPolicyError:
        return False
    return str(doc.get("runtime") or "").strip().lower() == "cli"


def _build_hook_block(root: Path, hook_name: str | None = None) -> str:
    """Build the delimited POSIX-sh privacy block for a Git hook.

    ``pre-commit`` additionally scans staged index blobs (``--staged-blobs``) and ``pre-push``
    scans every blob in the pushed ref ranges read from stdin (``--pushed-refs-stdin``).
    Honors ``runtime: cli`` and ``CNS_TRUSTED_RUNTIME=1`` so Thin Repos never execute a
    planted ``cns/epic.py``.
    """
    trusted_runtime_env = any(
        os.environ.get(k, "").strip() == "1"
        for k in ("CNS_TRUSTED_RUNTIME", "EOS_TRUSTED_RUNTIME", "CNS_PACKAGE_INSTALL", "EOS_PACKAGE_INSTALL")
    )
    own_epic = (Path(__file__).resolve().parent / "epic.py").resolve()
    if trusted_runtime_env or _repo_declares_cli_runtime(root):
        local_epic = own_epic
    elif (root / "cns" / "epic.py").is_file() and (root / "cns" / "CNS_MANIFEST.json").is_file():
        local_epic = (root / "cns" / "epic.py").resolve()
    elif (root / "eos" / "epic.py").is_file() and (
        (root / "eos" / "CNS_MANIFEST.json").is_file() or (root / "eos" / "EOS_MANIFEST.json").is_file()
    ):
        local_epic = (root / "eos" / "epic.py").resolve()
    elif (root / "framework" / "epic.py").is_file():
        local_epic = (root / "framework" / "epic.py").resolve()
    else:
        local_epic = own_epic
    py_exe = Path(sys.executable).resolve() if sys.executable else Path("/usr/bin/python3")
    q_py = shlex.quote(str(py_exe))
    q_epic = shlex.quote(str(local_epic))

    pre: list[str] = []
    post: list[str] = []
    feed = ""
    extra = ""
    probe_flag = ""
    if hook_name == "pre-commit":
        extra = " --staged-blobs"
        probe_flag = "--staged-blobs"
    elif hook_name == "pre-push":
        # Refs are saved to a temp file so the scan and any later hook line (e.g. `git lfs pre-push`)
        # both see stdin; empty stdin (consumed by an earlier line) falls back to HEAD --not --remotes.
        extra = ' --pushed-refs-stdin --pushed-fallback-head --remote "$_cns_remote"'
        probe_flag = "--pushed-fallback-head"
        feed = ' < "$_cns_refs_tmp"'
        pre = [
            '_cns_remote="$1"',
            '_cns_refs_tmp="$(mktemp "${TMPDIR:-/tmp}/cns-pre-push.XXXXXX")" || {',
            '  echo "ERROR: SwarmCNS privacy hook could not create a temp file (failing closed)" >&2',
            "  exit 1",
            "}",
            "trap 'rm -f \"$_cns_refs_tmp\"' EXIT",
            'if [ ! -t 0 ]; then cat > "$_cns_refs_tmp"; fi',
        ]
        post = [
            '# Restore stdin for any later hook line; the open descriptor survives the unlink.',
            'exec 0<"$_cns_refs_tmp"',
            'rm -f "$_cns_refs_tmp"',
        ]
    base = 'check-privacy --repo "$_cns_repo_root" --strict'
    lines = [
        PRIVACY_HOOK_START,
        "# Enforces PRIV-01..PRIV-05 (private streams/cards, private-department policies, and private_email PII)",
        "# plus secret/PRIV-05/PRIV-06 scans of staged index blobs (pre-commit) and pushed commit ranges (pre-push)",
        *pre,
        '_cns_repo_root="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"',
        '_cns_py=""',
        'if command -v python3 >/dev/null 2>&1 && python3 -c "import yaml" >/dev/null 2>&1; then',
        '  _cns_py="$(command -v python3)"',
        f"elif [ -x {q_py} ]; then",
        f"  _cns_py={q_py}",
        "elif command -v python3 >/dev/null 2>&1; then",
        '  _cns_py="$(command -v python3)"',
        "fi",
        '_cns_epic=""',
        '_cns_cli=""',
        "_cns_thin_runtime=0",
        'if [ "${CNS_TRUSTED_RUNTIME:-0}" = "1" ] || [ "${CNS_PACKAGE_INSTALL:-0}" = "1" ] || [ "${EOS_TRUSTED_RUNTIME:-0}" = "1" ]; then',
        "  _cns_thin_runtime=1",
        'elif [ -f "$_cns_repo_root/cns/cns_repo_config.yaml" ] && grep -Eq \'^[[:space:]]*runtime:[[:space:]]*["\'"\'"\']?cli["\'"\'"\']?([[:space:]]*(#.*)?)$\' "$_cns_repo_root/cns/cns_repo_config.yaml" 2>/dev/null; then',
        "  _cns_thin_runtime=1",
        'elif [ -f "$_cns_repo_root/eos/cns_repo_config.yaml" ] && grep -Eq \'^[[:space:]]*runtime:[[:space:]]*["\'"\'"\']?cli["\'"\'"\']?([[:space:]]*(#.*)?)$\' "$_cns_repo_root/eos/cns_repo_config.yaml" 2>/dev/null; then',
        "  _cns_thin_runtime=1",
        "fi",
        'if [ "$_cns_thin_runtime" = 1 ]; then',
        "  if command -v cns >/dev/null 2>&1; then",
        "    _cns_cli=cns",
        '  elif [ -x "${HOME:-}/.cns/bin/cns" ]; then',
        '    _cns_cli="$HOME/.cns/bin/cns"',
        "  elif command -v eos >/dev/null 2>&1; then",
        "    _cns_cli=eos",
        f'  elif [ -f {q_epic} ] && [ {q_epic} != "$_cns_repo_root/cns/epic.py" ] && [ {q_epic} != "$_cns_repo_root/eos/epic.py" ] && [ -n "$_cns_py" ]; then',
        f"    _cns_epic={q_epic}",
        "  else",
        '    echo "ERROR: SwarmCNS Thin-Repo privacy hook requires trusted cns CLI (refusing repo-local cns/epic.py; failing closed)" >&2',
        "    exit 1",
        "  fi",
        'elif [ -f "$_cns_repo_root/cns/epic.py" ] && [ -f "$_cns_repo_root/cns/CNS_MANIFEST.json" ] && [ -n "$_cns_py" ]; then',
        '  _cns_epic="$_cns_repo_root/cns/epic.py"',
        'elif [ -f "$_cns_repo_root/eos/epic.py" ] && { [ -f "$_cns_repo_root/eos/CNS_MANIFEST.json" ] || [ -f "$_cns_repo_root/eos/EOS_MANIFEST.json" ]; } && [ -n "$_cns_py" ]; then',
        '  _cns_epic="$_cns_repo_root/eos/epic.py"',
        'elif [ -f "$_cns_repo_root/framework/epic.py" ] && [ -f "$_cns_repo_root/framework/cns_privacy.py" ] && [ -n "$_cns_py" ]; then',
        '  _cns_epic="$_cns_repo_root/framework/epic.py"',
        "elif command -v cns >/dev/null 2>&1; then",
        "  _cns_cli=cns",
        'elif [ -x "${HOME:-}/.cns/bin/cns" ]; then',
        '  _cns_cli="$HOME/.cns/bin/cns"',
        "elif command -v eos >/dev/null 2>&1; then",
        "  _cns_cli=eos",
        f'elif [ -f {q_epic} ] && [ -n "$_cns_py" ]; then',
        f"  _cns_epic={q_epic}",
        "else",
        '  echo "ERROR: SwarmCNS privacy hook could not locate epic.py or cns CLI (failing closed)" >&2',
        "  exit 1",
        "fi",
    ]
    if probe_flag:
        # Older vendored CLIs reject the blob-scan flags (argparse exit 2): probe first, degrade loudly.
        lines += [
            "_cns_blob_ok=0",
            'if [ -n "$_cns_epic" ]; then',
            f'  grep -q -e {shlex.quote(probe_flag)} "$_cns_epic" 2>/dev/null && _cns_blob_ok=1',
            "else",
            f'  "$_cns_cli" check-privacy --help 2>/dev/null | grep -q -e {shlex.quote(probe_flag)} && _cns_blob_ok=1',
            "fi",
            'if [ "$_cns_blob_ok" = 1 ]; then',
            '  if [ -n "$_cns_epic" ]; then',
            f'    "$_cns_py" "$_cns_epic" {base}{extra}{feed} || exit 1',
            "  else",
            f'    "$_cns_cli" --repo "$_cns_repo_root" check-privacy --strict{extra}{feed} || exit 1',
            "  fi",
            "else",
            f'  echo "WARNING: SwarmCNS CLI does not support {probe_flag}; Git blob privacy scan skipped (upgrade SwarmCNS)" >&2',
            '  if [ -n "$_cns_epic" ]; then',
            f'    "$_cns_py" "$_cns_epic" {base}{feed} || exit 1',
            "  else",
            f'    "$_cns_cli" --repo "$_cns_repo_root" check-privacy --strict{feed} || exit 1',
            "  fi",
            "fi",
        ]
    else:
        lines += [
            'if [ -n "$_cns_epic" ]; then',
            f'  "$_cns_py" "$_cns_epic" {base} || exit 1',
            "else",
            f'  "$_cns_cli" --repo "$_cns_repo_root" check-privacy --strict || exit 1',
            "fi",
        ]
    lines += [*post, PRIVACY_HOOK_END]
    return "\n".join(lines)


def _upsert_hook_file(hook_path: Path, block: str) -> str:
    if hook_path.exists():
        if hook_path.is_symlink():
            raise PrivacyPolicyError(
                f"Refusing to modify symlinked git hook {hook_path}",
                decision="block_private_in_tracked_path",
                details={"hook_path": str(hook_path)},
            )
        existing = hook_path.read_text(encoding="utf-8", errors="replace")
        has_start = PRIVACY_HOOK_START in existing
        has_end = PRIVACY_HOOK_END in existing
        if has_start != has_end:
            raise PrivacyPolicyError(
                f"Malformed existing eos-privacy-hook markers in {hook_path}",
                decision="block_private_in_tracked_path",
                details={"hook_path": str(hook_path)},
            )
        if has_start and has_end:
            start_idx = existing.index(PRIVACY_HOOK_START)
            end_idx = existing.index(PRIVACY_HOOK_END) + len(PRIVACY_HOOK_END)
            if end_idx < start_idx:
                raise PrivacyPolicyError(
                    f"Reversed eos-privacy-hook markers in {hook_path}",
                    decision="block_private_in_tracked_path",
                    details={"hook_path": str(hook_path)},
                )
            updated = existing[:start_idx] + block + existing[end_idx:]
            if not updated.endswith("\n"):
                updated += "\n"
            action = "unchanged" if updated == existing else "updated"
        else:
            body = existing
            if not body.lstrip().startswith("#!"):
                body = "#!/bin/sh\n" + body
            if body and not body.endswith("\n"):
                body += "\n"
            if body and not body.endswith("\n\n"):
                body += "\n"
            updated = body + block + "\n"
            action = "appended"
    else:
        hook_path.parent.mkdir(parents=True, exist_ok=True)
        updated = "#!/bin/sh\n\n" + block + "\n"
        action = "created"

    if action != "unchanged":
        kwargs: dict[str, Any] = {}
        if "mode" in inspect.signature(atomic_write_text).parameters:
            kwargs["mode"] = 0o755
        atomic_write_text(hook_path, updated, **kwargs)
    try:
        os.chmod(hook_path, 0o755)
    except OSError:
        pass
    return action


def install_privacy_hooks(
    repo_root: Path | str,
    *,
    pre_commit: bool = True,
    pre_push: bool = True,
) -> dict[str, Any]:
    """Install or idempotently update delimited EOS privacy blocks in Git hooks."""
    root = Path(repo_root).expanduser().resolve()
    hooks_dir = _resolve_git_hooks_dir(root)
    targets: list[str] = []
    if pre_commit:
        targets.append("pre-commit")
    if pre_push:
        targets.append("pre-push")
    if not targets:
        raise ValueError("At least one of pre_commit or pre_push must be True")

    installed: list[dict[str, str]] = []
    for hook_name in targets:
        block = _build_hook_block(root, hook_name)
        hook_path = hooks_dir / hook_name
        action = _upsert_hook_file(hook_path, block)
        installed.append({"hook": hook_name, "path": str(hook_path), "action": action})

    return {
        "ok": True,
        "repo_root": str(root),
        "hooks_dir": str(hooks_dir),
        "installed": installed,
    }


def _rewrite_card_visibility_and_stream(raw_text: str, *, stream_id: str) -> str:
    """Update or insert ``visibility: private`` and ``stream: <stream_id>`` while preserving body."""
    lines = raw_text.split("\n")
    if not lines or lines[0].strip() != "---":
        raise PrivacyPolicyError(
            "Card is missing YAML front matter ('---'); cannot safely rewrite visibility",
            decision="block_private_in_tracked_path",
        )
    end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end_idx is None:
        raise PrivacyPolicyError(
            "Card front matter is unterminated ('---'); cannot safely rewrite visibility",
            decision="block_private_in_tracked_path",
        )

    fm_lines = list(lines[1:end_idx])

    def _upsert_fm(key: str, formatted_value: str) -> None:
        pat = re.compile(rf"^{re.escape(key)}\s*:")
        idx = next((i for i, ln in enumerate(fm_lines) if pat.match(ln)), None)
        rendered = f"{key}: {formatted_value}"
        if idx is not None:
            fm_lines[idx] = rendered
        else:
            ins = next((i for i, ln in enumerate(fm_lines) if ln.startswith("updated:")), len(fm_lines))
            fm_lines.insert(ins, rendered)

    _upsert_fm("visibility", "private")
    _upsert_fm("stream", json.dumps(stream_id) if re.search(r"[:#\s]", stream_id) else stream_id)
    return "\n".join(["---", *fm_lines, "---", *lines[end_idx + 1 :]])


def _validate_no_symlink_components(base: Path, rel: Path, *, label: str) -> None:
    if ".." in rel.parts:
        raise PrivacyPolicyError(
            f"Refusing path traversal ('..') in {label}",
            decision="block_private_in_tracked_path",
            details={"path": rel.as_posix()},
        )
    cur = base
    for part in rel.parts:
        if part in ("", "."):
            continue
        cur = cur / part
        if cur.is_symlink():
            raise PrivacyPolicyError(
                f"Refusing symlinked path component in {label}: {cur}",
                decision="block_private_in_tracked_path",
                details={"path": rel.as_posix(), "symlink": str(cur)},
            )


def move_card_to_private_stream(
    repo_root: Path | str,
    *,
    card_path: Path | str,
    target_stream_id: str,
) -> dict[str, Any]:
    """Physically move a card into a verified gitignored ``private: true`` stream.

    Refuses:
      - Symlinks at ``card_path``, any intermediate path component, or destination path (including dangling symlinks).
      - In-place ``visibility: private`` flag flips inside tracked or same directories.
      - Non-private or unknown destination streams.
      - Destination streams not ignored by ``git check-ignore`` or staged/tracked in Git.
      - Overwriting an existing file at the destination path.
    """
    raw_repo = Path(repo_root).expanduser()
    root = raw_repo.resolve()
    raw_cp = Path(card_path).expanduser()

    if raw_cp.is_symlink():
        raise PrivacyPolicyError(
            f"Refusing symlinked card path {card_path!r}",
            decision="block_private_in_tracked_path",
            details={"card_path": str(card_path)},
        )

    rel_from_root: Path | None = None
    if raw_cp.is_absolute():
        for base in (root, raw_repo.absolute()):
            try:
                rel_from_root = raw_cp.relative_to(base)
                break
            except ValueError:
                continue
        if rel_from_root is None:
            # Handle outer OS symlink prefixes above repo_root (e.g., /var -> /private/var)
            # by finding the outermost ancestor resolving to root.
            cur = raw_cp
            matched_parts: list[str] = []
            best_rel: Path | None = None
            while True:
                try:
                    if cur.resolve() == root:
                        best_rel = Path(*reversed(matched_parts)) if matched_parts else Path(".")
                except OSError:
                    pass
                if cur == cur.parent:
                    break
                matched_parts.append(cur.name)
                cur = cur.parent
            rel_from_root = best_rel
        if rel_from_root is None:
            raise PrivacyPolicyError(
                f"Card path {card_path!r} resolves outside repository root {root}",
                decision="block_private_in_tracked_path",
                details={"card_path": str(card_path)},
            )
    else:
        rel_from_root = raw_cp

    _validate_no_symlink_components(root, rel_from_root, label=f"card path {card_path!r}")
    raw_candidate = root / rel_from_root
    if raw_candidate.is_symlink():
        raise PrivacyPolicyError(
            f"Refusing symlinked card path {card_path!r}",
            decision="block_private_in_tracked_path",
            details={"card_path": str(card_path)},
        )
    src_path = raw_candidate.resolve()

    if not src_path.is_relative_to(root):
        raise PrivacyPolicyError(
            f"Card path {card_path!r} resolves outside repository root {root}",
            decision="block_private_in_tracked_path",
            details={"card_path": str(card_path)},
        )
    if not src_path.is_file() or src_path.is_symlink() or src_path.suffix != ".md":
        raise PrivacyPolicyError(
            f"Card path {card_path!r} is not a regular Markdown card file",
            decision="block_private_in_tracked_path",
            details={"card_path": str(card_path)},
        )

    clean_sid = str(target_stream_id or "").strip()
    if not clean_sid:
        raise PrivacyPolicyError(
            "target_stream_id must be a non-empty private stream ID",
            decision="block_private_in_tracked_path",
        )

    all_streams = _load_all_configured_streams(root)
    target_raw = next(
        (s for s in all_streams if str(s.get("id") or "").strip().lower() == clean_sid.lower()),
        None,
    )
    if target_raw is None:
        raise PrivacyPolicyError(
            f"Destination stream {clean_sid!r} was not found in repository or local streams config.",
            decision="block_private_in_tracked_path",
            details={"target_stream_id": clean_sid},
        )
    if not _has_explicit_local_private_flag(target_raw):
        raise PrivacyPolicyError(
            f"Refusing move into non-private stream {clean_sid!r}: destination stream must have `private: true` "
            f"(in-place visibility flips inside tracked directories are forbidden).",
            decision="block_private_in_tracked_path",
            details={"target_stream_id": clean_sid},
        )

    priv_streams = list_private_streams(root)
    dest_info = next((ps for ps in priv_streams if ps["id"].lower() == clean_sid.lower()), None)
    if dest_info is None:
        raise PrivacyPolicyError(
            f"Destination private stream {clean_sid!r} could not be resolved.",
            decision="block_private_in_tracked_path",
            details={"target_stream_id": clean_sid},
        )

    if not dest_info["is_git_repo"] or not dest_info["verified_gitignored"]:
        raise PrivacyPolicyError(
            f"Refusing move into private stream {clean_sid!r} ({dest_info.get('path')!r}): "
            f"destination stream is not verified gitignored by `git check-ignore`.",
            decision="block_private_not_gitignored",
            details={"target_stream_id": clean_sid, "stream_path": dest_info.get("path")},
        )
    if dest_info["is_staged_or_tracked"]:
        raise PrivacyPolicyError(
            f"Refusing move into private stream {clean_sid!r}: destination path has staged or tracked Git files "
            f"({', '.join(dest_info['tracked_or_staged_paths'][:5])}).",
            decision="block_private_staged_or_tracked",
            details={"target_stream_id": clean_sid, "tracked": dest_info["tracked_or_staged_paths"]},
        )

    epic_rel = dest_info.get("epic_dir")
    if not epic_rel:
        raise PrivacyPolicyError(
            f"Destination private stream {clean_sid!r} does not have an epic directory (`_cns/EPIC.md` or `_eos/EPIC.md`) to hold cards.",
            decision="block_private_in_tracked_path",
            details={"target_stream_id": clean_sid},
        )

    dest_meta_name = cns_config.resolve_epic_meta_dir(root / str(epic_rel)).name
    dest_work_rel = Path(str(epic_rel)) / dest_meta_name / "work"
    _validate_no_symlink_components(root, dest_work_rel, label="destination work directory")
    dest_work_dir = (root / dest_work_rel).resolve()
    if not dest_work_dir.is_relative_to(root):
        raise PrivacyPolicyError(
            "Destination directory escapes repository root",
            decision="block_private_in_tracked_path",
        )
    if src_path.parent.resolve() == dest_work_dir:
        raise PrivacyPolicyError(
            f"Refusing in-place visibility flip: card {src_path.name!r} is already inside {dest_work_dir}",
            decision="block_private_in_tracked_path",
            details={"card_path": _rel_posix(src_path, root), "target_stream_id": clean_sid},
        )

    raw_dest_path = dest_work_dir / src_path.name
    if raw_dest_path.is_symlink():
        raise PrivacyPolicyError(
            f"Destination card path {_rel_posix(raw_dest_path, root)!r} is a symlink; refusing move.",
            decision="block_private_in_tracked_path",
            details={"dest_path": _rel_posix(raw_dest_path, root)},
        )
    dest_path = raw_dest_path.resolve()
    if not dest_path.is_relative_to(root):
        raise PrivacyPolicyError(
            "Destination card path escapes repository root",
            decision="block_private_in_tracked_path",
        )
    if dest_path.exists():
        raise PrivacyPolicyError(
            f"Destination card already exists at {_rel_posix(dest_path, root)!r}; refusing to overwrite.",
            decision="block_private_in_tracked_path",
            details={"dest_path": _rel_posix(dest_path, root)},
        )

    rel_dest = _rel_posix(dest_path, root)
    _is_git, tracked, staged = _git_tracked_and_staged_files(root)
    if rel_dest in (tracked | staged):
        raise PrivacyPolicyError(
            f"Destination card path {rel_dest!r} is staged or tracked in Git; refusing move.",
            decision="block_private_staged_or_tracked",
            details={"dest_path": rel_dest},
        )
    dest_ignored, dest_ignore_err = _git_check_ignored_with_error(root, [rel_dest])
    if rel_dest not in dest_ignored:
        if dest_ignore_err:
            raise PrivacyPolicyError(
                f"Destination card path {rel_dest!r} could not be verified by `git check-ignore` (failing closed — {dest_ignore_err}).",
                decision="block_private_not_gitignored",
                details={"dest_path": rel_dest, "git_check_ignore_error": dest_ignore_err},
            )
        raise PrivacyPolicyError(
            f"Destination card path {rel_dest!r} is not gitignored by `git check-ignore`.",
            decision="block_private_not_gitignored",
            details={"dest_path": rel_dest},
        )

    src_epic_dir: Path | None = None
    if (
        src_path.parent.name == "work"
        and src_path.parent.parent.name in ("_cns", "_eos")
        and (src_path.parent.parent / "EPIC.md").is_file()
    ):
        src_epic_dir = src_path.parent.parent.parent.resolve()
    dest_epic_dir = dest_work_dir.parent.parent.resolve()

    raw_text = src_path.read_text(encoding="utf-8")
    rel_src = _rel_posix(src_path, root)
    git_history_warning = False
    git_history_commit = ""
    if _is_git_repo(root):
        hist_proc = _run_git(root, ["log", "-n", "1", "--format=%H", "--", rel_src], timeout=5)
        if hist_proc.returncode == 0:
            hist_sha = hist_proc.stdout.decode("utf-8", errors="replace").strip()
            if hist_sha:
                git_history_warning = True
                git_history_commit = hist_sha

    updated_text = _rewrite_card_visibility_and_stream(raw_text, stream_id=dest_info["id"])
    dest_work_dir.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, Any] = {}
    if "mode" in inspect.signature(atomic_write_text).parameters:
        kwargs["mode"] = 0o600
    atomic_write_text(dest_path, updated_text, **kwargs)
    try:
        os.chmod(dest_path, 0o600)
    except OSError:
        pass
    try:
        src_path.unlink()
    except OSError:
        try:
            dest_path.unlink()
        except OSError:
            pass
        raise

    meta, _body = _split_card_front_matter(dest_path)
    out: dict[str, Any] = {
        "ok": True,
        "old_path": rel_src,
        "new_path": rel_dest,
        "src_epic_dir": _rel_posix(src_epic_dir, root) if src_epic_dir is not None else None,
        "dest_epic_dir": _rel_posix(dest_epic_dir, root),
        "stream_id": dest_info["id"],
        "card_id": str(meta.get("id") or dest_path.stem),
        "verified_gitignored": True,
        "git_history_warning": git_history_warning,
    }
    if git_history_warning:
        out["git_history_commit"] = git_history_commit
        out["warning"] = (
            f"Moved file {rel_src!r} has prior Git history (commit {git_history_commit[:12]}); "
            "run `cns audit-public` and scrub Git history before publishing this repo."
        )
    return out


def _should_invoke_privacy_plugins(repo_root: Path | str | None) -> bool:
    """Return True only when extensions are opted in or programmatically registered.

    Guarantees literal zero ``importlib.metadata.entry_points()`` scans and zero
    ``cns_extensions``/``cns_storage_governance`` imports on default ``git_plain`` repos.
    """
    import sys as _sys

    ext_mod = _sys.modules.get("cns_extensions")
    if ext_mod is not None and bool(getattr(ext_mod, "_PROGRAMMATIC_EXTENSIONS", None)):
        return True
    if repo_root is None:
        return False
    try:
        rr = Path(repo_root).expanduser().resolve()
        cfg_path = cns_config.resolve_repo_config_file(rr)
        if cfg_path is None or not cfg_path.is_file() or cfg_path.is_symlink():
            return False
        repo_cfg = cns_config.load_repo_config(cfg_path, repo_root=rr)
        ext_cfg = repo_cfg.get("extensions") if isinstance(repo_cfg, dict) else None
        return isinstance(ext_cfg, dict) and ext_cfg.get("enabled") is True
    except Exception:  # noqa: BLE001
        return False


def evaluate_privacy_gate_with_plugins(
    core_decision: dict[str, Any],
    *,
    ref_or_meta: Any = None,
    policy: dict[str, Any] | None = None,
    source_scope: str | None = None,
    target_refs: list[Any] | tuple[Any, ...] = (),
    lattice: Any = None,
    payload: Any = None,
    viewer_scopes: Any = None,
    plugins: Any = None,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run ``PrivacyGateProvider`` plugins strictly post-core with monotonic hardening.

    Lazy-imports ``cns_storage_governance`` so default CLI startup pays zero
    overhead. Plugins may only tighten scope classification, append findings,
    or further scrub payloads; they can NEVER weaken Core denials or
    ``_LAYER0_NON_EXCEPTABLE_RULES``.
    """
    try:
        import cns_storage_governance as _gov
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_governance as _gov  # type: ignore[no-redef]

    return _gov.compose_privacy_gate_providers(
        plugins=plugins,
        core_decision=core_decision,
        ref_or_meta=ref_or_meta,
        policy=policy,
        source_scope=source_scope,
        target_refs=target_refs,
        lattice=lattice,
        payload=payload,
        viewer_scopes=viewer_scopes,
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )


__all__ = [
    "CHECKPOINT_REF_PREFIX",
    "DEFAULT_FORCE_PRIVATE_CATEGORIES",
    "DEFAULT_FORCE_PRIVATE_TAGS",
    "DEFAULT_PRIVATE_STORAGE_ROOT",
    "EXTENDED_REF_SYNC_DECISIONS",
    "EXTENDED_REF_SYNC_OPS",
    "LIVE_SHADOW_REF_PREFIX",
    "PRIVACY_GATE_DECISIONS",
    "PRIVACY_HOOK_END",
    "PRIVACY_HOOK_START",
    "PrivacyPolicyError",
    "REF_SYNC_DECISIONS",
    "REF_SYNC_OPS",
    "REF_SYNC_SCOPES",
    "SCOPED_NOTIFY_REF_PREFIX",
    "SCOPED_PRIVATE_DEPARTMENTS",
    "STORAGE_TIERS",
    "VALID_REPO_POSTURES",
    "VALID_VISIBILITIES",
    "VISIBILITY_GATE_CONTENT_CLASSES",
    "VISIBILITY_GATE_DECISIONS",
    "VISIBILITY_GATE_POSTURES",
    "VISIBILITY_GATE_SURFACES",
    "add_privacy_exception",
    "card_has_local_private_policy",
    "card_matches_private_policy",
    "check_priv06_references",
    "check_privacy",
    "classify_content_privacy",
    "compute_opaque_shadow_ref",
    "compute_privacy_policy_sha256",
    "enforce_card_write_privacy",
    "evaluate_card_privacy_gate",
    "evaluate_privacy_gate_with_plugins",
    "evaluate_ref_sync_privacy_gate",
    "evaluate_visibility_exception_gate",
    "format_posture_banner",
    "format_privacy_report",
    "has_valid_privacy_exception",
    "install_privacy_hooks",
    "is_epic_in_private_stream",
    "is_epic_meta_private",
    "is_private_visibility",
    "list_privacy_exceptions",
    "list_private_streams",
    "load_privacy_policy",
    "move_card_to_private_stream",
    "normalize_visibility",
    "normalize_visibility_fail_closed",
    "pin_repo_privacy_posture",
    "resolve_repo_posture",
    "revoke_privacy_exception",
    "route_shadow_ref_sync",
    "validate_opaque_shadow_ref_name",
    "verify_repo_privacy_pin",
]
