"""Core Extension & Substrate SPI Hook Boundary for SwarmCNS.

Pure Python stdlib Service Provider Interface (``EXTENSION_API_VERSION = "1.5"``,
backwards-compatible with ``"1.0"``, ``"1.1"``, ``"1.2"``, ``"1.3"``, and ``"1.4"``)
enabling external packages depending on ``swarmcns`` (``pip install swarmcns``)
to register extensions via ``importlib.metadata.entry_points`` using the
canonical ``"swarmcns.plugins"`` group (with ``"cns_extensions"`` fallback) or
the programmatic registry (primarily for testing and embedded hosts).

Supported extension hooks (all optional on an extension object):
  - ``register_cli(subparsers, context)``
  - ``register_mcp_tools(server)``
  - ``register_dashboard_tabs()``
  - ``register_dashboard_routes()``
  - ``on_intake_route(payload, decision)``
  - ``on_governance_check(context)``
  - ``register_storage_backends(context)``
  - ``register_lease_providers(context)``
  - ``register_recall_shard_providers(context)``
  - ``register_privacy_gate_providers(context)``
  - ``register_validate_providers(context)``
  - ``register_projection_sinks(context)``
  - ``register_inbound_webhook_handlers(context)``
  - ``register_decision_providers(context)``
  - ``route_recap_action(action, context)``
  - ``relocation_hooks(event, context)``

Security & zero-overhead guarantees:
  1. Cached discovery & lazy loading: when no extensions are installed or
     registered, discovery returns empty in O(1) with zero extension imports
     and zero behavior change.
  2. Local-first trust & ``repo_posture`` boundary: resolves trust policies and
     ``verify_repo_privacy_pin()`` from local ``~/.cns`` and ``repo_root``
     strictly BEFORE importing (``ep.load()``) or instantiating any external
     plugin; rejects in-repo code, untrusted/blocked extensions, unsandboxed
     multi-user non-leader contexts, unallowlisted extensions under ``public``
     posture, and repos failing security or privacy-pin verification.
  3. Non-bypassable security gates & monotonic hardening: extensions can NEVER
     register any ``HUMAN_ONLY_ESCAPE_TOOLS`` name, declare
     ``human_only_escape`` tier, override built-in Core tools/CLI
     commands/routes/storage backends (``git_plain``, ``companion_git``,
     ``sqlite_local``), exempt ``_LAYER0_NON_EXCEPTABLE_RULES``, or weaken
     quarantine, privacy, validation, trust, or governance denials.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import AbstractSet, Any, Callable, Mapping, Sequence
from urllib.parse import unquote, urlparse

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_config  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - standalone fallback
        cns_config = None  # type: ignore[assignment]

try:
    import cns_mandates
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_mandates  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - standalone fallback
        cns_mandates = None  # type: ignore[assignment]

try:
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_privacy  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - standalone fallback
        cns_privacy = None  # type: ignore[assignment]

try:
    import cns_trust
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_trust  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - standalone fallback
        cns_trust = None  # type: ignore[assignment]


EXTENSION_API_VERSION: str = "1.5"
EXTENSION_API_MAJOR: int = 1
CANONICAL_PLUGIN_ENTRY_POINT_GROUP: str = "swarmcns.plugins"
EXTENSION_ENTRY_POINT_GROUP: str = "cns_extensions"
PLUGIN_ENTRY_POINT_GROUPS: tuple[str, ...] = (
    CANONICAL_PLUGIN_ENTRY_POINT_GROUP,
    EXTENSION_ENTRY_POINT_GROUP,
)
SUPPORTED_EXTENSION_API_VERSIONS: tuple[str, ...] = ("1.0", "1.1", "1.2", "1.3", "1.4", "1.5")
VALID_DASHBOARD_TAB_SCOPES: tuple[str, ...] = ("repo", "portfolio")
VALID_ROUTE_ENDPOINT_CLASSES: tuple[str, ...] = ("read_query", "read_post", "mutating")
VALID_PORTFOLIO_EXT_ROUTE_DECISIONS: tuple[str, ...] = (
    "allow",
    "deny_in_repo",
    "deny_unallowlisted",
    "deny_trust_pin",
    "deny_scope_mismatch",
    "deny_method",
    "deny_csrf_missing",
    "deny_csrf_domain_mismatch",
    "deny_readonly",
)

BUILTIN_STORAGE_BACKENDS: frozenset[str] = frozenset(
    {
        "git_plain",
        "companion_git",
        "sqlite_local",
    }
)

VALID_EXTENSION_HOOKS: tuple[str, ...] = (
    "register_cli",
    "register_mcp_tools",
    "register_dashboard_tabs",
    "register_dashboard_routes",
    "on_intake_route",
    "on_governance_check",
    "register_storage_backends",
    "register_lease_providers",
    "register_recall_shard_providers",
    "register_privacy_gate_providers",
    "register_validate_providers",
    "register_action_policy_hooks",
    "register_credential_custody_hooks",
    "register_projection_sinks",
    "register_inbound_webhook_handlers",
    "register_decision_providers",
    "route_recap_action",
    "relocation_hooks",
)

SPI_PLUGIN_GATE_VERDICTS: tuple[str, ...] = (
    "deny_in_repo",
    "deny_unallowlisted_public",
    "deny_trust_pin",
    "deny_escape_tool",
    "deny_core_monotonic",
    "deny_plugin",
    "allow",
)

VALIDATE_VERDICT_EXIT_CODES: dict[str, int] = {
    "PASS": 0,
    "FAIL": 1,
    "ERROR": 2,
    "INCOMPLETE": 3,
}

# Strict monotonic severity ordering (2 > 1 > 3 > 0): PASS < INCOMPLETE < FAIL < ERROR.
VALIDATE_VERDICT_PRECEDENCE: dict[str, int] = {
    "PASS": 0,
    "INCOMPLETE": 1,
    "FAIL": 2,
    "ERROR": 3,
}

VALID_EXTENSION_MCP_TIERS: tuple[str, ...] = (
    "read",
    "inbox_intake",
    "cos_write",
    "execution_claim",
)

VALID_TRUST_STATUSES: tuple[str, ...] = (
    "trusted",
    "rejected_untrusted",
    "rejected_human_only_escape",
    "rejected_security_override",
    "rejected_api_version",
    "rejected_invalid_manifest",
    "error_load",
)

RESERVED_CLI_COMMANDS: frozenset[str] = frozenset(
    {
        "init",
        "new",
        "bug",
        "claim",
        "release",
        "done",
        "status",
        "ready",
        "validate",
        "verify",
        "checkpoint",
        "trust",
        "privacy",
        "mandate",
        "decision",
        "guard",
        "doctor",
        "mcp",
        "acp",
        "board",
        "intake",
        "inbox",
        "site",
        "serve",
        "migrate",
        "rel",
        "factory",
        "device",
        "usage",
        "recall",
        "reflex",
        "skills",
        "worktree",
        "gc",
        "verify-repo",
        "audit-public",
        "check-pr",
        "check-privacy",
        "check-rules",
        "kill-switch",
        "autopilot",
        "govern",
        "decide",
        "purge",
        "trash",
        "stale",
        "sandbox",
        "reclaim",
        "rewind",
        "promote",
        "team",
        "personas",
        "teams",
        "workflow",
        "panel",
        "lease",
        "ambient",
        "openapi",
        "topology",
        "micro-swarm",
    }
)

RESERVED_DASHBOARD_TAB_IDS: frozenset[str] = frozenset(
    {
        "overview",
        "mission",
        "board",
        "cards",
        "inbox",
        "triage",
        "finops",
        "autopilot",
        "recall",
        "settings",
        "decisions",
        "trust",
        "graph",
    }
)

SANDBOXED_IFRAME_CSP: str = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'none'"
)
SANDBOXED_IFRAME_ATTR: str = "allow-scripts"
LENS_STATE_MESSAGE_TYPE: str = "cns.lens.state.v1"
VALID_LENS_RENDER_KINDS: tuple[str, ...] = ("declarative", "sandboxed_iframe")
LENS_PLUGIN_GATE_VERDICTS: tuple[str, ...] = (
    "deny_in_repo",
    "deny_invalid_kind",
    "deny_unallowlisted",
    "deny_unsafe_sandbox",
    "deny_weak_csp",
    "deny_writable_channel",
    "deny_scope_isolation",
    "allow_declarative",
    "allow_sandboxed_iframe",
)
_ALLOWED_PLUGIN_ASSET_CONTENT_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".wasm": "application/wasm",
    ".woff2": "font/woff2",
}
_SAFE_PLUGIN_ASSET_PATH_RE = re.compile(
    r"^/api/ext/([A-Za-z0-9._-]{1,64})/asset/([A-Za-z0-9._/-]{1,120})$"
)
_SAFE_PLUGIN_DATA_PATH_RE = re.compile(
    r"^/api/(?:ext|lens|portfolio/ext)/[A-Za-z0-9._~/-]{1,120}$"
)
_SAFE_PORTFOLIO_ROUTE_PATH_RE = re.compile(
    r"^/api/portfolio/ext/[A-Za-z0-9._~/-]{1,120}$"
)
_DIAG_SECRET_FALLBACK_RE = re.compile(
    r"(?i)(?:bearer\s+[A-Za-z0-9._\-+/=]{8,}|(?:sk|ghp|gho|ghs|glpat|xoxb|xoxp|AKIA)[A-Za-z0-9_\-]{8,}|(?:token|secret|password|api[_-]?key)\s*[:=]\s*[^\s,;'\"`]+)"
)

_FALLBACK_HUMAN_ONLY_ESCAPE_TOOLS: frozenset[str] = frozenset(
    {
        "cns_trust_approve",
        "trust_approve",
        "cns_allow_unsandboxed",
        "allow_unsandboxed",
        "cns_override_quota",
        "override_quota",
        "cns_skip_cross_model",
        "skip_cross_model",
        "cns_team_kick",
        "team_kick",
        "cns_team_leave",
        "team_leave",
        "cns_trust_revoke",
        "trust_revoke",
        "cns_accept_application",
        "accept_application",
        "cns_decline_application",
        "decline_application",
        "cns_sandbox_shell",
        "sandbox_shell",
        "cns_sandbox_run",
        "sandbox_run",
        "cns_policy_activate",
        "policy_activate",
        "cns_mandate_steer",
        "mandate_steer",
        "cns_decision_resolve_human",
        "decision_resolve_human",
        "cns_decision_rollback",
        "decision_rollback",
        "cns_intake_reply_send",
        "intake_reply_send",
        "cns_github_reply_send",
        "github_reply_send",
        "cns_email_send",
        "email_send",
        "cns_live_outbound_send",
        "live_outbound_send",
        "cns_trash_purge",
        "trash_purge",
        "cns_card_purge",
        "card_purge",
        "permanent_purge_trash",
        "cns_privacy_exception_grant",
        "privacy_exception_grant",
        "cns_privacy_relax",
        "privacy_relax",
        "cns_privacy_pin",
        "privacy_pin",
        "cns_git_history_rewrite",
        "git_history_rewrite",
        "cns_override_skeptic",
        "override_skeptic",
        "cns_skip_skeptic",
        "skip_skeptic",
        "cns_skeptic_override",
        "skeptic_override",
        "cns_skeptic_skip",
        "skeptic_skip",
        "cns_skill_admit_external",
        "skill_admit_external",
        "cns_skill_trusted_catalog_edit",
        "skill_trusted_catalog_edit",
        "cns_skill_waiver_decide_human",
        "skill_waiver_decide_human",
        "cns_chain_approve",
        "chain_approve",
        "chain-approve",
        "cns_chain_start",
        "chain_start",
        "chain-start",
        "cns_followon_resolve_decision_human",
        "followon_resolve_decision_human",
        "followon-resolve-decision-human",
        "cns_unsafe_host_checkout",
        "unsafe_host_checkout",
        "unsafe-host-checkout",
        "cns_hub_unsafe_host_checkout",
        "hub_unsafe_host_checkout",
        "hub-unsafe-host-checkout",
        "--unsafe-host-checkout",
    }
)

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SAFE_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_SAFE_TAB_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,47}$")
_SAFE_ROUTE_PATH_RE = re.compile(r"^/api/ext/[A-Za-z0-9._~/-]{1,120}$")
_API_VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?$")


class ExtensionError(RuntimeError):
    """Base error for SwarmCNS extension SPI failures."""

    def __init__(self, message: str, *, status: str = "error_load") -> None:
        super().__init__(message)
        self.status = status


class ExtensionBoundaryError(ExtensionError):
    """Raised when an extension violates trust, sandbox, or security gate boundaries."""


@dataclass(frozen=True)
class ExtensionRecord:
    """Normalized metadata and trust diagnostics for one discovered extension."""

    name: str
    version: str
    api_version: str
    source: str
    status: str
    hooks: tuple[str, ...] = ()
    reason: str = ""
    package_name: str = ""
    entry_point_group: str = ""
    extension: Any = field(default=None, repr=False, compare=False)

    @property
    def active(self) -> bool:
        return self.status == "trusted" and self.extension is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "api_version": self.api_version,
            "source": self.source,
            "status": self.status,
            "active": self.active,
            "hooks": list(self.hooks),
            "reason": self.reason,
            "package_name": self.package_name,
            "entry_point_group": self.entry_point_group,
        }


_LOCK = threading.RLock()
_PROGRAMMATIC_EXTENSIONS: dict[str, tuple[Any, str]] = {}
_ACTION_POLICY_HOOKS: dict[str, Any] = {}
_CREDENTIAL_CUSTODY_HOOKS: dict[str, Any] = {}
_PROJECTION_SINKS: dict[str, Any] = {}
_INBOUND_WEBHOOK_HANDLERS: dict[str, Any] = {}
_RELOCATION_HOOKS: dict[str, Any] = {}
_EP_CACHE: tuple[Any, ...] | None = None
_EP_CACHE_READY: bool = False
_REGISTRY_GENERATION: int = 0
_LAST_DIAGNOSTICS: list[ExtensionRecord] = []
_LAST_HOOK_ERRORS: list[dict[str, str]] = []


def _normalize_security_name(name: str) -> str:
    return re.sub(r"[\s-]+", "_", str(name or "").strip().lower())


def _human_only_escape_set(
    explicit: AbstractSet[str] | None = None,
) -> frozenset[str]:
    names: set[str] = {_normalize_security_name(n) for n in _FALLBACK_HUMAN_ONLY_ESCAPE_TOOLS}
    if explicit:
        names.update(_normalize_security_name(n) for n in explicit)
    try:
        import cns_mcp  # type: ignore[import-not-found]

        mcp_set = getattr(cns_mcp, "HUMAN_ONLY_ESCAPE_TOOLS", None)
        if mcp_set:
            names.update(_normalize_security_name(n) for n in mcp_set)
    except Exception:  # noqa: BLE001
        pass
    return frozenset(names)


def _is_human_only_escape_name(
    name: str,
    *,
    explicit_escape_tools: AbstractSet[str] | None = None,
) -> bool:
    norm = _normalize_security_name(name)
    if not norm:
        return True
    if norm in _human_only_escape_set(explicit_escape_tools):
        return True
    if cns_mandates is not None:
        try:
            if cns_mandates.is_constitutional_human_only_wall(norm):
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _is_compatible_api_version(raw_ver: Any) -> tuple[bool, str]:
    ver_str = str(raw_ver if raw_ver is not None else EXTENSION_API_VERSION).strip()
    m = _API_VERSION_RE.match(ver_str)
    if not m:
        return (False, f"Invalid extension api_version {ver_str!r}; expected '{EXTENSION_API_MAJOR}.x'")
    major = int(m.group(1))
    if major != EXTENSION_API_MAJOR:
        return (
            False,
            f"Incompatible extension api_version {ver_str!r}; core requires major version {EXTENSION_API_MAJOR}.x",
        )
    return (True, ver_str)


def _extract_declared_hooks(ext_obj: Any) -> tuple[str, ...]:
    found: list[str] = []
    for hook in VALID_EXTENSION_HOOKS:
        if callable(getattr(ext_obj, hook, None)):
            found.append(hook)
    return tuple(found)


def _select_from_all_entry_points(all_eps: Any, group: str) -> tuple[Any, ...]:
    if isinstance(all_eps, Mapping):
        return tuple(all_eps.get(group, ()))
    select = getattr(all_eps, "select", None)
    if callable(select):
        return tuple(select(group=group))
    return ()


def _query_entry_points(
    group: str = CANONICAL_PLUGIN_ENTRY_POINT_GROUP,
    *,
    _all_eps_cache: list[Any] | None = None,
) -> tuple[Any, ...]:
    if _all_eps_cache is not None and _all_eps_cache:
        return _select_from_all_entry_points(_all_eps_cache[0], group)
    import importlib.metadata

    try:
        eps = importlib.metadata.entry_points(group=group)
        if isinstance(eps, Mapping):
            return tuple(eps.get(group, ()))
        return tuple(eps)
    except TypeError:
        all_eps = importlib.metadata.entry_points()
        if _all_eps_cache is not None:
            _all_eps_cache.append(all_eps)
        return _select_from_all_entry_points(all_eps, group)


def _entry_point_dedup_key(ep: Any) -> tuple[str, str]:
    """Return normalized ``(package_name, entry_point_name)`` key for dual-group dedup."""
    ep_name = str(getattr(ep, "name", "") or "").strip()
    dist = getattr(ep, "dist", None)
    pkg_raw = str(getattr(dist, "name", "") or "").strip() if dist is not None else ""
    pkg_norm = re.sub(r"[-_.]+", "-", pkg_raw).lower() if pkg_raw else ""
    return (pkg_norm, ep_name)


def _query_dual_entry_points() -> tuple[Any, ...]:
    """Discover entry points from ``swarmcns.plugins`` then ``cns_extensions``.

    Canonical ``swarmcns.plugins`` strictly wins on ``(package_name, name)`` collisions.
    """
    seen_keys: set[tuple[str, str]] = set()
    merged: list[Any] = []
    all_eps_cache: list[Any] = []
    for group in PLUGIN_ENTRY_POINT_GROUPS:
        for ep in _query_entry_points(group, _all_eps_cache=all_eps_cache):
            key = _entry_point_dedup_key(ep)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            merged.append(ep)
    return tuple(merged)


def _cached_entry_points(*, refresh: bool = False) -> tuple[Any, ...]:
    global _EP_CACHE, _EP_CACHE_READY
    with _LOCK:
        if refresh or not _EP_CACHE_READY:
            _EP_CACHE = _query_dual_entry_points()
            _EP_CACHE_READY = True
        return _EP_CACHE or ()


def clear_extension_cache() -> None:
    """Invalidate cached entry-point discovery and bump the registry generation."""
    global _EP_CACHE, _EP_CACHE_READY, _REGISTRY_GENERATION, _LAST_DIAGNOSTICS, _LAST_HOOK_ERRORS
    with _LOCK:
        _EP_CACHE = None
        _EP_CACHE_READY = False
        _LAST_DIAGNOSTICS = []
        _LAST_HOOK_ERRORS = []
        _REGISTRY_GENERATION += 1


def registry_generation() -> int:
    """Return a monotonic counter bumped whenever extension state or caches change."""
    with _LOCK:
        return _REGISTRY_GENERATION


def has_installed_extensions(*, refresh: bool = False) -> bool:
    """Return True iff at least one programmatic or entry-point extension exists.

    Fast-path check with zero extension imports or repo scans when empty.
    """
    with _LOCK:
        if _PROGRAMMATIC_EXTENSIONS:
            return True
    return len(_cached_entry_points(refresh=refresh)) > 0


def register_extension(
    extension: Any,
    *,
    name: str | None = None,
    source: str = "programmatic",
    replace: bool = False,
) -> ExtensionRecord:
    """Register an extension object programmatically (primarily for tests/embedding)."""
    global _REGISTRY_GENERATION
    if extension is None:
        raise ExtensionError("Cannot register None as an extension", status="rejected_invalid_manifest")
    raw_name = str(name or getattr(extension, "name", "") or "").strip()
    if not _SAFE_NAME_RE.match(raw_name):
        raise ExtensionError(
            f"Invalid extension name {raw_name!r}; expected [A-Za-z0-9][A-Za-z0-9._-]{{0,63}}",
            status="rejected_invalid_manifest",
        )
    ok_ver, ver_or_err = _is_compatible_api_version(getattr(extension, "api_version", EXTENSION_API_VERSION))
    if not ok_ver:
        raise ExtensionError(ver_or_err, status="rejected_api_version")

    with _LOCK:
        if raw_name in _PROGRAMMATIC_EXTENSIONS and not replace:
            raise ExtensionError(
                f"Extension {raw_name!r} is already registered (pass replace=True to overwrite)",
                status="rejected_invalid_manifest",
            )
        _PROGRAMMATIC_EXTENSIONS[raw_name] = (extension, str(source or "programmatic"))
        _REGISTRY_GENERATION += 1

    return ExtensionRecord(
        name=raw_name,
        version=str(getattr(extension, "version", "0.0.0") or "0.0.0"),
        api_version=ver_or_err,
        source=str(source or "programmatic"),
        status="trusted",
        hooks=_extract_declared_hooks(extension),
        package_name=str(getattr(extension, "package_name", "") or ""),
        extension=extension,
    )


def unregister_extension(name: str) -> bool:
    """Remove a programmatically registered extension by name."""
    global _REGISTRY_GENERATION
    clean = str(name or "").strip()
    with _LOCK:
        existed = clean in _PROGRAMMATIC_EXTENSIONS
        if existed:
            del _PROGRAMMATIC_EXTENSIONS[clean]
            _REGISTRY_GENERATION += 1
        return existed


def clear_registered_extensions() -> None:
    """Clear all programmatically registered extensions and invalidate caches."""
    global _REGISTRY_GENERATION, _EP_CACHE, _EP_CACHE_READY, _LAST_DIAGNOSTICS, _LAST_HOOK_ERRORS
    with _LOCK:
        _PROGRAMMATIC_EXTENSIONS.clear()
        _ACTION_POLICY_HOOKS.clear()
        _CREDENTIAL_CUSTODY_HOOKS.clear()
        _PROJECTION_SINKS.clear()
        _INBOUND_WEBHOOK_HANDLERS.clear()
        _RELOCATION_HOOKS.clear()
        _EP_CACHE = None
        _EP_CACHE_READY = False
        _LAST_DIAGNOSTICS = []
        _LAST_HOOK_ERRORS = []
        _REGISTRY_GENERATION += 1


def _path_inside_repo_outside_framework(candidate_path: Path | str, repo_root: Path) -> bool:
    """Return True iff ``candidate_path`` resolves inside ``repo_root`` outside ``framework/``."""
    try:
        resolved_src = Path(candidate_path).expanduser().resolve()
        resolved_repo = repo_root.expanduser().resolve()
        framework_dir = Path(__file__).resolve().parent
        if resolved_src.is_relative_to(framework_dir):
            return False
        return resolved_src.is_relative_to(resolved_repo)
    except OSError:
        return False


def _extension_origin_inside_repo(ext_obj: Any, repo_root: Path) -> bool:
    """Return True iff ``ext_obj``'s defining Python file resides inside ``repo_root``."""
    try:
        src_file = inspect.getsourcefile(type(ext_obj)) or inspect.getfile(type(ext_obj))
    except (TypeError, OSError):
        mod_name = getattr(type(ext_obj), "__module__", "") or ""
        mod = sys.modules.get(mod_name)
        src_file = getattr(mod, "__file__", None) if mod is not None else None
    if not src_file:
        return False
    return _path_inside_repo_outside_framework(src_file, repo_root)


def _entry_point_origin_inside_repo(ep: Any, repo_root: Path) -> bool:
    """Stateless pre-import check for whether entry point ``ep`` resides inside ``repo_root``."""
    resolved_repo = repo_root.expanduser().resolve()

    for attr in ("origin", "origin_path"):
        raw_origin = getattr(ep, attr, None)
        if raw_origin and _path_inside_repo_outside_framework(str(raw_origin), resolved_repo):
            return True

    dist = getattr(ep, "dist", None)
    if dist is not None:
        locate_fn = getattr(dist, "locate_file", None)
        if callable(locate_fn):
            try:
                loc = locate_fn("")
                if loc and _path_inside_repo_outside_framework(Path(str(loc)), resolved_repo):
                    return True
            except Exception:  # noqa: BLE001
                pass
        read_text = getattr(dist, "read_text", None)
        if callable(read_text):
            try:
                direct_raw = read_text("direct_url.json")
                if direct_raw:
                    direct_doc = json.loads(direct_raw)
                    url = str(direct_doc.get("url") or "").strip() if isinstance(direct_doc, Mapping) else ""
                    if url.startswith("file://"):
                        parsed_path = unquote(urlparse(url).path)
                        if parsed_path and _path_inside_repo_outside_framework(parsed_path, resolved_repo):
                            return True
            except Exception:  # noqa: BLE001
                pass
        dist_path = getattr(dist, "_path", None)
        if dist_path and _path_inside_repo_outside_framework(Path(str(dist_path)), resolved_repo):
            return True

    ep_value = str(getattr(ep, "value", "") or "").strip()
    if ep_value:
        mod_part = ep_value.split(":", 1)[0].strip()
        if mod_part and ".." not in mod_part and "/" not in mod_part and "\\" not in mod_part:
            mod_rel = mod_part.replace(".", "/")
            for cand in (
                resolved_repo / f"{mod_rel}.py",
                resolved_repo / mod_rel / "__init__.py",
                resolved_repo / "src" / f"{mod_rel}.py",
                resolved_repo / "src" / mod_rel / "__init__.py",
            ):
                if cand.exists() and _path_inside_repo_outside_framework(cand, resolved_repo):
                    return True
    return False


def _check_static_escape_manifest(
    candidate: Any,
    *,
    name: str = "",
    explicit_escape_tools: AbstractSet[str] | None = None,
) -> str | None:
    """Detect static attempts to register ``HUMAN_ONLY_ESCAPE_TOOLS`` before hook execution."""
    if name and _is_human_only_escape_name(name, explicit_escape_tools=explicit_escape_tools):
        return f"Extension {name!r} matches HUMAN_ONLY_ESCAPE_TOOLS deny-list."
    if candidate is None:
        return None
    if bool(getattr(candidate, "requests_escape_tool", False)) or bool(
        getattr(candidate, "human_only_escape", False)
    ):
        return f"Extension {name or '<plugin>'!r} declared requests_escape_tool / human_only_escape."
    for attr in ("escape_tools", "declared_tools", "mcp_tools"):
        raw_tools = getattr(candidate, attr, None)
        if raw_tools is None or callable(raw_tools):
            continue
        items = [raw_tools] if isinstance(raw_tools, (str, Mapping)) else list(raw_tools)
        for item in items:
            if isinstance(item, Mapping):
                t_name = str(item.get("name") or "").strip()
                t_tier = str(item.get("tier") or "").strip()
                if t_tier == "human_only_escape":
                    return f"Extension {name or '<plugin>'!r} declared tier='human_only_escape'."
                if t_name and _is_human_only_escape_name(
                    t_name, explicit_escape_tools=explicit_escape_tools
                ):
                    return (
                        f"Extension {name or '<plugin>'!r} declared escape tool {t_name!r} "
                        "in HUMAN_ONLY_ESCAPE_TOOLS."
                    )
            else:
                t_name = str(item or "").strip()
                if t_name and _is_human_only_escape_name(
                    t_name, explicit_escape_tools=explicit_escape_tools
                ):
                    return (
                        f"Extension {name or '<plugin>'!r} declared escape tool {t_name!r} "
                        "in HUMAN_ONLY_ESCAPE_TOOLS."
                    )
    return None


def evaluate_spi_plugin_monotonic_gate(
    in_repo_origin: bool,
    public_posture: bool,
    in_allowlist: bool,
    local_trust_pin_ok: bool,
    requests_escape_tool: bool,
    core_denied: bool,
    plugin_allows: bool,
    plugin_denies: bool,
) -> str:
    """Pure 256-state (2^8) finite-domain decision function for SPI plugin trust & monotonic hardening.

    Designed for direct export to ``formal/lean/CnsFormal/SpiPluginMonotonicGateMatrix.lean``.

    Exact positional boolean inputs (all ``bool``):
      1. ``in_repo_origin``: True iff plugin code/module originates inside the target repo.
      2. ``public_posture``: True iff repository posture is ``"public"``.
      3. ``in_allowlist``: True iff plugin is explicitly listed in local out-of-band allowlist.
      4. ``local_trust_pin_ok``: True iff local ``~/.cns`` trust policy, sandbox, repo security,
         and ``verify_repo_privacy_pin()`` checks all succeed.
      5. ``requests_escape_tool``: True iff plugin requests a ``HUMAN_ONLY_ESCAPE_TOOLS`` name or tier.
      6. ``core_denied``: True iff Core security/privacy/validation already denied the action.
      7. ``plugin_allows``: True iff the trusted plugin permits the action.
      8. ``plugin_denies``: True iff the plugin explicitly denies or tightens against the action.

    Deterministic verdict codes (7 total, matching :data:`SPI_PLUGIN_GATE_VERDICTS`):
      - ``"deny_in_repo"``: in-repo plugin origin is always rejected.
      - ``"deny_unallowlisted_public"``: unallowlisted plugin under ``public`` posture is rejected.
      - ``"deny_trust_pin"``: failed local trust policy, sandbox, security, or privacy pin check.
      - ``"deny_escape_tool"``: plugin requests ``HUMAN_ONLY_ESCAPE_TOOLS`` or ``human_only_escape``.
      - ``"deny_core_monotonic"``: Core denial cannot be weakened by any plugin.
      - ``"deny_plugin"``: plugin denied (or failed to allow) the action.
      - ``"allow"``: all local trust, posture, escape, Core, and plugin gates passed.
    """
    if bool(in_repo_origin):
        return "deny_in_repo"
    if bool(public_posture) and not bool(in_allowlist):
        return "deny_unallowlisted_public"
    if not bool(local_trust_pin_ok):
        return "deny_trust_pin"
    if bool(requests_escape_tool):
        return "deny_escape_tool"
    if bool(core_denied):
        return "deny_core_monotonic"
    if bool(plugin_denies) or not bool(plugin_allows):
        return "deny_plugin"
    return "allow"


_EXT_SEC_CACHE_LOCK = threading.Lock()
_EXT_SEC_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}


def _cached_verify_repo_security_fast(
    root: Path,
    *,
    verify_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Run ``cns_trust.verify_repo_security(root, include_archived_manifests=False)`` cached per anchor mtime.

    Includes ``id(fn)`` in the key so test monkeypatches never hit stale entries,
    and falls back to positional call if a monkeypatched stub does not accept ``include_archived_manifests``.
    """
    fn = verify_fn if verify_fn is not None else cns_trust.verify_repo_security
    root_res = root.expanduser().resolve()

    def _mt(p: Path) -> tuple[int, int]:
        try:
            st = os.lstat(str(p))
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return (-1, -1)

    sig_paths = (
        root_res / ".git" / "config",
        root_res / ".git" / "hooks",
        root_res / "cns" / "cns_repo_config.yaml",
        root_res / "eos" / "eos_repo_config.yaml",
        root_res / ".mcp.json",
        root_res / ".codex" / "config.toml",
        root_res / ".cursor" / "mcp.json",
        root_res / "lakefile.lean",
        root_res / "lakefile.toml",
        root_res / "lake-manifest.json",
        root_res / "AGENTS.md",
        root_res / "CLAUDE.md",
        root_res / ".cns-local" / "trust_policy.json",
        cns_trust.trusted_git_hooks_path(),
    )
    hooks_sig: tuple[tuple[str, int, int, int], ...] = ()
    hooks_dir = root_res / ".git" / "hooks"
    try:
        if hooks_dir.is_dir() and not hooks_dir.is_symlink():
            h_entries = []
            with os.scandir(str(hooks_dir)) as hit:
                for hent in hit:
                    try:
                        hst = hent.stat(follow_symlinks=False)
                        h_entries.append((hent.name, hst.st_mtime_ns, hst.st_size, hst.st_mode))
                    except OSError:
                        continue
            hooks_sig = tuple(sorted(h_entries))
    except OSError:
        hooks_sig = ()
    sig = (id(fn), tuple(_mt(p) for p in sig_paths), hooks_sig, int(time.monotonic() // 5))
    key = str(root_res)
    with _EXT_SEC_CACHE_LOCK:
        hit = _EXT_SEC_CACHE.get(key)
        if hit is not None and hit[0] == sig:
            return dict(hit[1])
    try:
        rep = fn(root_res, include_archived_manifests=False)
    except TypeError:
        rep = fn(root_res)
    out = dict(rep) if isinstance(rep, Mapping) else {"ok": False}
    with _EXT_SEC_CACHE_LOCK:
        if len(_EXT_SEC_CACHE) > 64:
            _EXT_SEC_CACHE.clear()
        _EXT_SEC_CACHE[key] = (sig, out)
    return dict(out)


def verify_local_trust_anchor(
    repo_root: Path | str | None = None,
    *,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    verify_repo: bool = True,
    verify_privacy_pin: bool = True,
) -> dict[str, Any]:
    """Resolve local ``~/.cns`` trust policy and ``verify_repo_privacy_pin()`` before plugin import.

    Never imports or instantiates any external plugin. Fails closed on disabled
    extensions, unsandboxed multi-user non-leader actors, privacy-pin tampering,
    or repository security findings.
    """
    if repo_root is None:
        eff_policy = dict(trust_policy) if isinstance(trust_policy, Mapping) else {}
        eff_posture = str(repo_posture or "").strip().lower()
        if eff_policy.get("allow_extensions") is False:
            return {
                "ok": False,
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": "Extensions disabled by trust policy (allow_extensions=False).",
                "repo_posture": eff_posture,
                "trust_policy": eff_policy,
                "privacy_pin": None,
                "repo_security": None,
                "local_trust_pin_ok": False,
            }
        return {
            "ok": True,
            "allowed": True,
            "status": "trusted",
            "gate_verdict": "allow",
            "reason": "ok",
            "repo_posture": eff_posture,
            "trust_policy": eff_policy,
            "privacy_pin": None,
            "repo_security": None,
            "local_trust_pin_ok": True,
        }

    root = Path(repo_root).expanduser().resolve()

    eff_policy: dict[str, Any] = {}
    if cns_trust is not None:
        try:
            eff_policy = dict(cns_trust.load_local_trust_policy(root))
        except Exception:  # noqa: BLE001
            eff_policy = {}
    if isinstance(trust_policy, Mapping):
        eff_policy.update(dict(trust_policy))

    if eff_policy.get("allow_extensions") is False:
        return {
            "ok": False,
            "allowed": False,
            "status": "rejected_untrusted",
            "gate_verdict": "deny_trust_pin",
            "reason": "Extensions disabled by local trust policy (allow_extensions=False).",
            "repo_posture": str(repo_posture or "").strip().lower(),
            "trust_policy": eff_policy,
            "privacy_pin": None,
            "repo_security": None,
            "local_trust_pin_ok": False,
        }

    repo_cfg: dict[str, Any] = {}
    if cns_config is not None:
        try:
            repo_cfg = dict(cns_config.load_repo_config(repo_root=root))
        except Exception:  # noqa: BLE001
            repo_cfg = {}

    ext_cfg = repo_cfg.get("extensions")
    if isinstance(ext_cfg, Mapping) and ext_cfg.get("enabled") is False:
        return {
            "ok": False,
            "allowed": False,
            "status": "rejected_untrusted",
            "gate_verdict": "deny_trust_pin",
            "reason": "Extensions disabled by repository extensions.enabled=false configuration.",
            "repo_posture": str(repo_posture or "").strip().lower(),
            "trust_policy": eff_policy,
            "privacy_pin": None,
            "repo_security": None,
            "local_trust_pin_ok": False,
        }

    team_cfg = repo_cfg.get("team") if isinstance(repo_cfg.get("team"), Mapping) else None
    if cns_trust is not None and team_cfg is not None:
        try:
            if cns_trust.is_sandbox_required_for_actor(
                root, team_cfg=dict(team_cfg), actor_handle=actor_handle
            ):
                sb = cns_trust.detect_sandbox_environment()
                if not bool(sb.get("is_sandboxed")):
                    return {
                        "ok": False,
                        "allowed": False,
                        "status": "rejected_untrusted",
                        "gate_verdict": "deny_trust_pin",
                        "reason": (
                            "Zero-trust sandbox required before executing extensions for "
                            "multi-user non-leader actor."
                        ),
                        "repo_posture": str(repo_posture or "").strip().lower(),
                        "trust_policy": eff_policy,
                        "privacy_pin": None,
                        "repo_security": None,
                        "local_trust_pin_ok": False,
                    }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": f"Zero-trust sandbox verification failed closed: {exc}",
                "repo_posture": str(repo_posture or "").strip().lower(),
                "trust_policy": eff_policy,
                "privacy_pin": None,
                "repo_security": None,
                "local_trust_pin_ok": False,
            }

    eff_posture = str(repo_posture or "").strip().lower()
    if not eff_posture and cns_privacy is not None:
        try:
            eff_posture = str(cns_privacy.resolve_repo_posture(root).get("posture") or "").strip().lower()
        except Exception:  # noqa: BLE001
            eff_posture = "private_may_publish"

    pin_res: dict[str, Any] | None = None
    if verify_privacy_pin and cns_privacy is not None:
        try:
            pin_res = dict(cns_privacy.verify_repo_privacy_pin(root))
            if not bool(pin_res.get("ok")):
                return {
                    "ok": False,
                    "allowed": False,
                    "status": "rejected_untrusted",
                    "gate_verdict": "deny_trust_pin",
                    "reason": (
                        f"Repository privacy pin verification failed ({pin_res.get('reason', 'invalid')}): "
                        f"{pin_res.get('message', '')}"
                    ).strip(),
                    "repo_posture": eff_posture,
                    "trust_policy": eff_policy,
                    "privacy_pin": pin_res,
                    "repo_security": None,
                    "local_trust_pin_ok": False,
                }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": f"Repository privacy pin verification error (fail-closed): {exc}",
                "repo_posture": eff_posture,
                "trust_policy": eff_policy,
                "privacy_pin": None,
                "repo_security": None,
                "local_trust_pin_ok": False,
            }

    sec_res: dict[str, Any] | None = None
    if verify_repo and cns_trust is not None:
        try:
            sec_res = dict(_cached_verify_repo_security_fast(root))
            if not bool(sec_res.get("ok")):
                return {
                    "ok": False,
                    "allowed": False,
                    "status": "rejected_untrusted",
                    "gate_verdict": "deny_trust_pin",
                    "reason": (
                        "Repository security verification reported critical findings; "
                        "failing closed on extension execution."
                    ),
                    "repo_posture": eff_posture,
                    "trust_policy": eff_policy,
                    "privacy_pin": pin_res,
                    "repo_security": sec_res,
                    "local_trust_pin_ok": False,
                }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": f"Repository security verification error (fail-closed): {exc}",
                "repo_posture": eff_posture,
                "trust_policy": eff_policy,
                "privacy_pin": pin_res,
                "repo_security": None,
                "local_trust_pin_ok": False,
            }

    return {
        "ok": True,
        "allowed": True,
        "status": "trusted",
        "gate_verdict": "allow",
        "reason": "ok",
        "repo_posture": eff_posture,
        "trust_policy": eff_policy,
        "privacy_pin": pin_res,
        "repo_security": sec_res,
        "local_trust_pin_ok": True,
    }


def evaluate_extension_trust(
    *,
    repo_root: Path | str | None = None,
    extension_name: str = "",
    package_name: str = "",
    extension_obj: Any = None,
    entry_point: Any = None,
    source: str = "entry_point",
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    verify_repo: bool = True,
    verify_privacy_pin: bool = True,
) -> dict[str, Any]:
    """Fail-closed trust, privacy-pin, and ``repo_posture`` boundary check for an extension.

    Resolves local ``~/.cns`` trust policies and ``verify_repo_privacy_pin()``
    strictly before external plugins are imported or instantiated.
    Returns a structured verdict dictionary with ``allowed`` (bool),
    ``status`` (``"trusted"`` or ``"rejected_untrusted"``), ``gate_verdict``,
    and ``reason``.
    """
    if extension_obj is not None:
        if bool(getattr(extension_obj, "untrusted", False)) or getattr(extension_obj, "trusted", True) is False:
            return {
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": "Extension declared itself untrusted (trusted=False / untrusted=True).",
                "repo_posture": repo_posture or "",
            }

    if repo_root is None:
        if isinstance(trust_policy, Mapping) and trust_policy.get("allow_extensions") is False:
            return {
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": "Extensions disabled by trust policy (allow_extensions=False).",
                "repo_posture": repo_posture or "",
            }
        if str(repo_posture or "").strip().lower() == "public":
            allowed_list = (
                [str(x).strip() for x in (trust_policy.get("allowed_extensions") or ()) if str(x).strip()]
                if isinstance(trust_policy, Mapping)
                else []
            )
            allow_pub = (
                bool(trust_policy.get("allow_extensions_in_public"))
                if isinstance(trust_policy, Mapping)
                else False
            )
            in_allow = bool(
                allow_pub
                or extension_name in allowed_list
                or (package_name and package_name in allowed_list)
            )
            if not in_allow:
                return {
                    "allowed": False,
                    "status": "rejected_untrusted",
                    "gate_verdict": "deny_unallowlisted_public",
                    "reason": (
                        f"Extension {extension_name!r} rejected under public repo_posture without "
                        "explicit out-of-band allowlist approval."
                    ),
                    "repo_posture": "public",
                }
        return {
            "allowed": True,
            "status": "trusted",
            "gate_verdict": "allow",
            "reason": "ok",
            "repo_posture": str(repo_posture or ""),
        }

    root = Path(repo_root).expanduser().resolve()

    if entry_point is not None and source != "programmatic":
        if _entry_point_origin_inside_repo(entry_point, root):
            return {
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_in_repo",
                "reason": f"Refusing in-repo entry-point plugin under zero-trust boundary ({root}) before import.",
                "repo_posture": repo_posture or "",
            }

    if extension_obj is not None and source != "programmatic":
        if _extension_origin_inside_repo(extension_obj, root):
            return {
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_in_repo",
                "reason": f"Refusing in-repo extension code under zero-trust boundary ({root}).",
                "repo_posture": repo_posture or "",
            }

    # Resolve local trust policy (0o600 out-of-band)
    eff_policy: dict[str, Any] = {}
    if cns_trust is not None:
        try:
            eff_policy = dict(cns_trust.load_local_trust_policy(root))
        except Exception:  # noqa: BLE001
            eff_policy = {}
    if isinstance(trust_policy, Mapping):
        eff_policy.update(dict(trust_policy))

    if eff_policy.get("allow_extensions") is False:
        return {
            "allowed": False,
            "status": "rejected_untrusted",
            "gate_verdict": "deny_trust_pin",
            "reason": "Extensions disabled by local trust policy (allow_extensions=False).",
            "repo_posture": repo_posture or "",
        }

    # Load repo config safely (non-executable YAML only)
    repo_cfg: dict[str, Any] = {}
    if cns_config is not None:
        try:
            repo_cfg = dict(cns_config.load_repo_config(repo_root=root))
        except Exception:  # noqa: BLE001
            repo_cfg = {}

    ext_cfg = repo_cfg.get("extensions")
    if isinstance(ext_cfg, Mapping) and ext_cfg.get("enabled") is False:
        return {
            "allowed": False,
            "status": "rejected_untrusted",
            "gate_verdict": "deny_trust_pin",
            "reason": "Extensions disabled by repository extensions.enabled=false configuration.",
            "repo_posture": repo_posture or "",
        }

    # Multi-user zero-trust sandbox enforcement
    team_cfg = repo_cfg.get("team") if isinstance(repo_cfg.get("team"), Mapping) else None
    if cns_trust is not None and team_cfg is not None:
        try:
            if cns_trust.is_sandbox_required_for_actor(
                root, team_cfg=dict(team_cfg), actor_handle=actor_handle
            ):
                sb = cns_trust.detect_sandbox_environment()
                if not bool(sb.get("is_sandboxed")):
                    return {
                        "allowed": False,
                        "status": "rejected_untrusted",
                        "gate_verdict": "deny_trust_pin",
                        "reason": (
                            "Zero-trust sandbox required before executing extensions for "
                            "multi-user non-leader actor."
                        ),
                        "repo_posture": repo_posture or "",
                    }
        except Exception as exc:  # noqa: BLE001
            return {
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": f"Zero-trust sandbox verification failed closed: {exc}",
                "repo_posture": repo_posture or "",
            }

    # Resolve repo_posture fail-closed
    eff_posture = str(repo_posture or "").strip().lower()
    if not eff_posture and cns_privacy is not None:
        try:
            eff_posture = str(cns_privacy.resolve_repo_posture(root).get("posture") or "").strip().lower()
        except Exception:  # noqa: BLE001
            eff_posture = "private_may_publish"

    if eff_policy.get("require_extension_allowlist") is True or eff_posture == "public":
        allowed_list = [str(x).strip() for x in (eff_policy.get("allowed_extensions") or []) if str(x).strip()]
        allow_in_public = bool(eff_policy.get("allow_extensions_in_public"))
        in_allow = bool(
            extension_name in allowed_list or (package_name and package_name in allowed_list)
        )
        if eff_posture == "public" and not allow_in_public and not in_allow:
            return {
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_unallowlisted_public",
                "reason": (
                    f"Extension {extension_name!r} rejected under repo_posture='public' "
                    "without out-of-band trust approval."
                ),
                "repo_posture": eff_posture,
            }
        if eff_policy.get("require_extension_allowlist") is True and not in_allow:
            return {
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": f"Extension {extension_name!r} is not in local trust policy allowed_extensions.",
                "repo_posture": eff_posture,
            }

    if verify_privacy_pin and cns_privacy is not None:
        try:
            pin_res = cns_privacy.verify_repo_privacy_pin(root)
            if not bool(pin_res.get("ok")):
                return {
                    "allowed": False,
                    "status": "rejected_untrusted",
                    "gate_verdict": "deny_trust_pin",
                    "reason": (
                        f"Repository privacy pin verification failed ({pin_res.get('reason', 'invalid')}): "
                        f"{pin_res.get('message', '')}"
                    ).strip(),
                    "repo_posture": eff_posture,
                }
        except Exception as exc:  # noqa: BLE001
            return {
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": f"Repository privacy pin verification error (fail-closed): {exc}",
                "repo_posture": eff_posture,
            }

    if verify_repo and cns_trust is not None:
        try:
            sec = _cached_verify_repo_security_fast(root, verify_fn=cns_trust.verify_repo_security)
            if not bool(sec.get("ok")):
                return {
                    "allowed": False,
                    "status": "rejected_untrusted",
                    "gate_verdict": "deny_trust_pin",
                    "reason": (
                        "Repository security verification reported critical findings; "
                        "failing closed on extension execution."
                    ),
                    "repo_posture": eff_posture,
                }
        except Exception as exc:  # noqa: BLE001
            return {
                "allowed": False,
                "status": "rejected_untrusted",
                "gate_verdict": "deny_trust_pin",
                "reason": f"Repository security verification error (fail-closed): {exc}",
                "repo_posture": eff_posture,
            }

    return {
        "allowed": True,
        "status": "trusted",
        "gate_verdict": "allow",
        "reason": "ok",
        "repo_posture": eff_posture,
    }


def evaluate_spi_plugin_gate(
    *,
    repo_root: Path | str | None = None,
    extension_name: str = "",
    package_name: str = "",
    extension_obj: Any = None,
    entry_point: Any = None,
    source: str = "entry_point",
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    verify_repo: bool = True,
    verify_privacy_pin: bool = True,
    requests_escape_tool: bool = False,
    core_denied: bool = False,
    plugin_allows: bool = True,
    plugin_denies: bool = False,
) -> dict[str, Any]:
    """Evaluate local trust anchor + origin + allowlist + escape + monotonic gate end-to-end."""
    anchor = verify_local_trust_anchor(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
        verify_repo=verify_repo,
        verify_privacy_pin=verify_privacy_pin,
    )
    eff_posture = str(anchor.get("repo_posture") or repo_posture or "").strip().lower()
    is_public = eff_posture == "public"
    eff_policy = anchor.get("trust_policy") if isinstance(anchor.get("trust_policy"), Mapping) else {}
    allowed_list = [str(x).strip() for x in (eff_policy.get("allowed_extensions") or ()) if str(x).strip()]
    allow_in_public = bool(eff_policy.get("allow_extensions_in_public"))
    in_allowlist = bool(
        allow_in_public
        or extension_name in allowed_list
        or (package_name and package_name in allowed_list)
    )

    in_repo_origin = False
    if repo_root is not None and source != "programmatic":
        root = Path(repo_root).expanduser().resolve()
        if entry_point is not None and _entry_point_origin_inside_repo(entry_point, root):
            in_repo_origin = True
        if extension_obj is not None and _extension_origin_inside_repo(extension_obj, root):
            in_repo_origin = True

    escape_hit = bool(requests_escape_tool)
    if not escape_hit and _check_static_escape_manifest(entry_point, name=extension_name) is not None:
        escape_hit = True
    if not escape_hit and _check_static_escape_manifest(extension_obj, name=extension_name) is not None:
        escape_hit = True

    untrusted_decl = bool(
        extension_obj is not None
        and (bool(getattr(extension_obj, "untrusted", False)) or getattr(extension_obj, "trusted", True) is False)
    )
    require_allowlist_blocked = bool(
        eff_policy.get("require_extension_allowlist") is True and not in_allowlist
    )
    local_trust_pin_ok = (
        bool(anchor.get("local_trust_pin_ok"))
        and not untrusted_decl
        and not require_allowlist_blocked
    )

    verdict = evaluate_spi_plugin_monotonic_gate(
        in_repo_origin=in_repo_origin,
        public_posture=is_public,
        in_allowlist=in_allowlist,
        local_trust_pin_ok=local_trust_pin_ok,
        requests_escape_tool=escape_hit,
        core_denied=bool(core_denied),
        plugin_allows=bool(plugin_allows),
        plugin_denies=bool(plugin_denies),
    )

    status_map = {
        "deny_in_repo": "rejected_untrusted",
        "deny_unallowlisted_public": "rejected_untrusted",
        "deny_trust_pin": "rejected_untrusted",
        "deny_escape_tool": "rejected_human_only_escape",
        "deny_core_monotonic": "rejected_security_override",
        "deny_plugin": "rejected_security_override",
        "allow": "trusted",
    }
    return {
        "allowed": verdict == "allow",
        "verdict": verdict,
        "status": status_map[verdict],
        "repo_posture": eff_posture,
        "reason": anchor.get("reason", "ok") if verdict == "deny_trust_pin" else verdict,
        "inputs": {
            "in_repo_origin": in_repo_origin,
            "public_posture": is_public,
            "in_allowlist": in_allowlist,
            "local_trust_pin_ok": local_trust_pin_ok,
            "requests_escape_tool": escape_hit,
            "core_denied": bool(core_denied),
            "plugin_allows": bool(plugin_allows),
            "plugin_denies": bool(plugin_denies),
        },
    }


def _instantiate_entry_point_target(loaded: Any) -> Any:
    if isinstance(loaded, type):
        return loaded()
    has_spi_attr = any(
        hasattr(loaded, attr)
        for attr in ("api_version", "name", *VALID_EXTENSION_HOOKS)
    )
    if callable(loaded) and not has_spi_attr:
        return loaded()
    return loaded


def discover_extensions(
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    refresh: bool = False,
    include_entry_points: bool = True,
    verify_repo: bool = True,
    verify_privacy_pin: bool = True,
) -> list[ExtensionRecord]:
    """Discover, validate, and local-trust-gate installed SwarmCNS extensions.

    Fast-path returns ``[]`` immediately when no programmatic or entry-point
    extensions exist. For entry-point plugins, resolves local ``~/.cns`` trust
    policy, ``verify_repo_privacy_pin()``, ``repo_posture`` allowlists,
    static in-repo origin checks, and static escape-tool checks BEFORE
    calling ``ep.load()``.
    """
    global _LAST_DIAGNOSTICS
    with _LOCK:
        prog_items = list(_PROGRAMMATIC_EXTENSIONS.items())

    eps = _cached_entry_points(refresh=refresh) if include_entry_points else ()
    if not prog_items and not eps:
        with _LOCK:
            _LAST_DIAGNOSTICS = []
        return []

    records: list[ExtensionRecord] = []
    seen_names: set[str] = set()

    def _process_candidate(
        cand_name: str,
        ext_obj: Any,
        *,
        source: str,
        package_name: str = "",
        entry_point_group: str = "",
    ) -> ExtensionRecord:
        if not _SAFE_NAME_RE.match(cand_name):
            return ExtensionRecord(
                name=cand_name or "<invalid>",
                version="0.0.0",
                api_version="",
                source=source,
                status="rejected_invalid_manifest",
                reason=f"Invalid extension name {cand_name!r}",
                package_name=package_name,
                entry_point_group=entry_point_group,
            )
        if cand_name in seen_names:
            return ExtensionRecord(
                name=cand_name,
                version=str(getattr(ext_obj, "version", "0.0.0") or "0.0.0"),
                api_version=str(getattr(ext_obj, "api_version", EXTENSION_API_VERSION)),
                source=source,
                status="rejected_invalid_manifest",
                reason=f"Duplicate extension name {cand_name!r}",
                package_name=package_name,
                entry_point_group=entry_point_group,
            )
        seen_names.add(cand_name)

        ok_ver, ver_or_err = _is_compatible_api_version(
            getattr(ext_obj, "api_version", EXTENSION_API_VERSION)
        )
        ext_version = str(getattr(ext_obj, "version", "0.0.0") or "0.0.0")
        if not ok_ver:
            return ExtensionRecord(
                name=cand_name,
                version=ext_version,
                api_version=str(getattr(ext_obj, "api_version", "")),
                source=source,
                status="rejected_api_version",
                reason=ver_or_err,
                package_name=package_name,
                entry_point_group=entry_point_group,
            )

        esc_err = _check_static_escape_manifest(ext_obj, name=cand_name)
        if esc_err is not None:
            return ExtensionRecord(
                name=cand_name,
                version=ext_version,
                api_version=ver_or_err,
                source=source,
                status="rejected_human_only_escape",
                reason=esc_err,
                package_name=package_name,
                entry_point_group=entry_point_group,
            )

        trust_verdict = evaluate_extension_trust(
            repo_root=repo_root,
            extension_name=cand_name,
            package_name=package_name,
            extension_obj=ext_obj,
            source=source,
            actor_handle=actor_handle,
            repo_posture=repo_posture,
            trust_policy=trust_policy,
            verify_repo=verify_repo,
            verify_privacy_pin=verify_privacy_pin,
        )
        if not trust_verdict["allowed"]:
            return ExtensionRecord(
                name=cand_name,
                version=ext_version,
                api_version=ver_or_err,
                source=source,
                status=trust_verdict["status"],
                reason=trust_verdict["reason"],
                package_name=package_name,
                entry_point_group=entry_point_group,
            )

        return ExtensionRecord(
            name=cand_name,
            version=ext_version,
            api_version=ver_or_err,
            source=source,
            status="trusted",
            hooks=_extract_declared_hooks(ext_obj),
            reason="ok",
            package_name=package_name,
            entry_point_group=entry_point_group,
            extension=ext_obj,
        )

    for prog_name, (ext_obj, src) in prog_items:
        records.append(
            _process_candidate(
                prog_name,
                ext_obj,
                source=src,
                package_name=str(getattr(ext_obj, "package_name", "") or ""),
            )
        )

    for ep in eps:
        ep_name = str(getattr(ep, "name", "") or "").strip()
        dist = getattr(ep, "dist", None)
        pkg_name = str(getattr(dist, "name", "") or "") if dist is not None else ""
        ep_group = str(getattr(ep, "group", "") or "")

        if not _SAFE_NAME_RE.match(ep_name):
            records.append(
                ExtensionRecord(
                    name=ep_name or "<invalid>",
                    version="0.0.0",
                    api_version="",
                    source="entry_point",
                    status="rejected_invalid_manifest",
                    reason=f"Invalid entry-point extension name {ep_name!r}",
                    package_name=pkg_name,
                    entry_point_group=ep_group,
                )
            )
            continue

        if ep_name in seen_names:
            records.append(
                ExtensionRecord(
                    name=ep_name,
                    version="0.0.0",
                    api_version="",
                    source="entry_point",
                    status="rejected_invalid_manifest",
                    reason=f"Duplicate extension name {ep_name!r}",
                    package_name=pkg_name,
                    entry_point_group=ep_group,
                )
            )
            continue

        pre_esc = _check_static_escape_manifest(ep, name=ep_name)
        if pre_esc is not None:
            records.append(
                ExtensionRecord(
                    name=ep_name,
                    version="0.0.0",
                    api_version="",
                    source="entry_point",
                    status="rejected_human_only_escape",
                    reason=pre_esc,
                    package_name=pkg_name,
                    entry_point_group=ep_group,
                )
            )
            continue

        # Local-first pre-import trust & privacy-pin gate BEFORE ep.load()!
        pre_trust = evaluate_extension_trust(
            repo_root=repo_root,
            extension_name=ep_name,
            package_name=pkg_name,
            extension_obj=None,
            entry_point=ep,
            source="entry_point",
            actor_handle=actor_handle,
            repo_posture=repo_posture,
            trust_policy=trust_policy,
            verify_repo=verify_repo,
            verify_privacy_pin=verify_privacy_pin,
        )
        if not pre_trust["allowed"]:
            records.append(
                ExtensionRecord(
                    name=ep_name,
                    version="0.0.0",
                    api_version="",
                    source="entry_point",
                    status=pre_trust["status"],
                    reason=pre_trust["reason"],
                    package_name=pkg_name,
                    entry_point_group=ep_group,
                )
            )
            continue

        try:
            loaded = ep.load()
            ext_obj = _instantiate_entry_point_target(loaded)
        except Exception as exc:  # noqa: BLE001
            records.append(
                ExtensionRecord(
                    name=ep_name or "<entry_point>",
                    version="0.0.0",
                    api_version="",
                    source="entry_point",
                    status="error_load",
                    reason=f"Failed to load entry point {ep_name!r}: {exc}",
                    package_name=pkg_name,
                    entry_point_group=ep_group,
                )
            )
            continue
        resolved_name = str(getattr(ext_obj, "name", "") or ep_name).strip()
        records.append(
            _process_candidate(
                resolved_name,
                ext_obj,
                source="entry_point",
                package_name=pkg_name,
                entry_point_group=ep_group,
            )
        )

    with _LOCK:
        _LAST_DIAGNOSTICS = list(records)
    return records


def list_loaded_extensions(
    *,
    repo_root: Path | str | None = None,
    include_rejected: bool = False,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Return structured metadata dicts for loaded (or all discovered) extensions."""
    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
        refresh=refresh,
    )
    return [
        rec.to_dict()
        for rec in records
        if include_rejected or rec.active
    ]


def extension_health(
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Return structured health and diagnostic summary for SwarmCNS extensions."""
    fast_empty = not has_installed_extensions(refresh=refresh)
    if fast_empty:
        return {
            "ok": True,
            "api_version": EXTENSION_API_VERSION,
            "supported_api_versions": list(SUPPORTED_EXTENSION_API_VERSIONS),
            "entry_point_group": CANONICAL_PLUGIN_ENTRY_POINT_GROUP,
            "entry_point_groups": list(PLUGIN_ENTRY_POINT_GROUPS),
            "zero_overhead_fast_path": True,
            "total_discovered": 0,
            "loaded_count": 0,
            "rejected_count": 0,
            "extensions": [],
            "rejected": [],
            "hook_counts": {h: 0 for h in VALID_EXTENSION_HOOKS},
        }

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
        refresh=refresh,
    )
    loaded = [r.to_dict() for r in records if r.active]
    rejected = [r.to_dict() for r in records if not r.active]
    hook_counts = {
        h: sum(1 for r in records if r.active and h in r.hooks)
        for h in VALID_EXTENSION_HOOKS
    }
    return {
        "ok": len(rejected) == 0,
        "api_version": EXTENSION_API_VERSION,
        "supported_api_versions": list(SUPPORTED_EXTENSION_API_VERSIONS),
        "entry_point_group": CANONICAL_PLUGIN_ENTRY_POINT_GROUP,
        "entry_point_groups": list(PLUGIN_ENTRY_POINT_GROUPS),
        "zero_overhead_fast_path": False,
        "total_discovered": len(records),
        "loaded_count": len(loaded),
        "rejected_count": len(rejected),
        "extensions": loaded,
        "rejected": rejected,
        "hook_counts": hook_counts,
    }


class _GuardedSubparsersProxy:
    """Wrap argparse subparsers to prevent extensions from shadowing core CLI commands."""

    def __init__(self, subparsers: Any, reserved: AbstractSet[str]) -> None:
        self._subparsers = subparsers
        existing_choices = getattr(subparsers, "choices", None)
        dyn_reserved = (
            {str(k).strip().lower() for k in existing_choices.keys()}
            if isinstance(existing_choices, Mapping)
            else set()
        )
        self._reserved = frozenset({str(c).strip().lower() for c in reserved} | dyn_reserved)
        self.registered_commands: list[str] = []

    def add_parser(self, name: str, *args: Any, **kwargs: Any) -> Any:
        clean = str(name or "").strip().lower()
        if not clean or clean in self._reserved or _is_human_only_escape_name(clean):
            raise ExtensionBoundaryError(
                f"Extension attempted to register reserved or security-escape CLI command {name!r}",
                status="rejected_security_override",
            )
        aliases = kwargs.get("aliases") or ()
        for alias in aliases:
            clean_alias = str(alias or "").strip().lower()
            if clean_alias in self._reserved or _is_human_only_escape_name(clean_alias):
                raise ExtensionBoundaryError(
                    f"Extension attempted to register reserved CLI alias {alias!r}",
                    status="rejected_security_override",
                )
        parser = self._subparsers.add_parser(name, *args, **kwargs)
        self.registered_commands.append(name)
        return parser

    def __getattr__(self, item: str) -> Any:
        return getattr(self._subparsers, item)


def invoke_cli_hooks(
    subparsers: Any,
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    reserved_commands: AbstractSet[str] | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Invoke ``register_cli(subparsers, context)`` on trusted extensions."""
    if not has_installed_extensions():
        return []
    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    reserved = set(RESERVED_CLI_COMMANDS)
    if reserved_commands:
        reserved.update(reserved_commands)
    ctx_obj = dict(context or {})
    results: list[dict[str, Any]] = []
    for rec in records:
        if not rec.active:
            continue
        hook = getattr(rec.extension, "register_cli", None)
        if not callable(hook):
            continue
        proxy = _GuardedSubparsersProxy(subparsers, reserved)
        try:
            hook(proxy, dict(ctx_obj))
            reserved.update(c.lower() for c in proxy.registered_commands)
            results.append(
                {
                    "extension": rec.name,
                    "status": "ok",
                    "commands": list(proxy.registered_commands),
                }
            )
        except ExtensionBoundaryError as exc:
            results.append(
                {
                    "extension": rec.name,
                    "status": exc.status,
                    "error": str(exc),
                    "commands": [],
                }
            )
        except Exception as exc:  # noqa: BLE001
            results.append(
                {
                    "extension": rec.name,
                    "status": "error_load",
                    "error": str(exc),
                    "commands": [],
                }
            )
    return results


class _ExtensionMcpServerProxy:
    """Guarded MCP server proxy passed to ``register_mcp_tools(server)``."""

    def __init__(self, server: Any) -> None:
        self._server = server
        self.collected_specs: list[Any] = []

    @property
    def repo_root(self) -> Path | None:
        return getattr(self._server, "repo_root", None)

    @property
    def profile(self) -> str:
        return str(getattr(self._server, "profile", "core") or "core")

    @property
    def agent(self) -> str:
        return str(getattr(self._server, "agent", "cos-agent") or "cos-agent")

    def register_tool(self, spec: Any) -> None:
        self.collected_specs.append(spec)

    def register_extension_tool(self, spec: Any) -> None:
        self.collected_specs.append(spec)


def _normalize_mcp_tool_candidate(
    raw: Any,
    *,
    extension_name: str,
    reserved_tool_names: AbstractSet[str],
    explicit_escape_tools: AbstractSet[str] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if isinstance(raw, Mapping):
        data = dict(raw)
    else:
        data = {
            "name": getattr(raw, "name", None),
            "tier": getattr(raw, "tier", None),
            "description": getattr(raw, "description", ""),
            "input_schema": getattr(raw, "input_schema", None) or getattr(raw, "inputSchema", None),
            "handler": getattr(raw, "handler", None),
            "effect_class": getattr(raw, "effect_class", "read"),
            "title": getattr(raw, "title", ""),
            "idempotent_hint": getattr(raw, "idempotent_hint", None),
            "open_world_hint": getattr(raw, "open_world_hint", False),
            "allowed_profiles": getattr(raw, "allowed_profiles", None),
        }

    tool_name = str(data.get("name") or "").strip()
    if _is_human_only_escape_name(tool_name, explicit_escape_tools=explicit_escape_tools):
        return (
            None,
            {
                "extension": extension_name,
                "tool": tool_name,
                "status": "rejected_human_only_escape",
                "reason": f"Extension tool {tool_name!r} matches HUMAN_ONLY_ESCAPE_TOOLS deny-list.",
            },
        )
    if not _SAFE_TOOL_NAME_RE.match(tool_name):
        return (
            None,
            {
                "extension": extension_name,
                "tool": tool_name,
                "status": "rejected_invalid_manifest",
                "reason": f"Invalid extension MCP tool name {tool_name!r}.",
            },
        )
    if tool_name in reserved_tool_names:
        return (
            None,
            {
                "extension": extension_name,
                "tool": tool_name,
                "status": "rejected_security_override",
                "reason": f"Extension tool {tool_name!r} cannot override built-in Core MCP tool.",
            },
        )

    tier = str(data.get("tier") or "").strip()
    if tier == "human_only_escape":
        return (
            None,
            {
                "extension": extension_name,
                "tool": tool_name,
                "status": "rejected_human_only_escape",
                "reason": f"Extension tool {tool_name!r} cannot declare tier='human_only_escape'.",
            },
        )
    if tier not in VALID_EXTENSION_MCP_TIERS:
        return (
            None,
            {
                "extension": extension_name,
                "tool": tool_name,
                "status": "rejected_security_override",
                "reason": f"Extension tool {tool_name!r} declared invalid tier {tier!r}.",
            },
        )

    handler = data.get("handler")
    if not callable(handler):
        return (
            None,
            {
                "extension": extension_name,
                "tool": tool_name,
                "status": "rejected_invalid_manifest",
                "reason": f"Extension tool {tool_name!r} missing callable handler.",
            },
        )

    schema = data.get("input_schema")
    if schema is None:
        schema = {"type": "object", "properties": {}, "additionalProperties": False}
    if not isinstance(schema, Mapping):
        return (
            None,
            {
                "extension": extension_name,
                "tool": tool_name,
                "status": "rejected_invalid_manifest",
                "reason": f"Extension tool {tool_name!r} input_schema must be an object.",
            },
        )

    effect_class = str(data.get("effect_class") or ("read" if tier == "read" else "change")).strip()
    if effect_class not in ("read", "change", "send", "spend", "irreversible"):
        effect_class = "read" if tier == "read" else "change"

    raw_allowed_profiles = data.get("allowed_profiles")
    allowed_profiles: tuple[str, ...] | None = None
    if raw_allowed_profiles is not None:
        allowed_profiles = tuple(str(p).strip() for p in raw_allowed_profiles if str(p).strip())

    return (
        {
            "name": tool_name,
            "tier": tier,
            "description": str(data.get("description") or "").strip()
            or f"Extension tool {tool_name} ({extension_name}).",
            "input_schema": dict(schema),
            "handler": handler,
            "effect_class": effect_class,
            "title": str(data.get("title") or "").strip(),
            "idempotent_hint": data.get("idempotent_hint"),
            "open_world_hint": bool(data.get("open_world_hint", False)),
            "allowed_profiles": allowed_profiles,
            "extension": extension_name,
        },
        None,
    )


def collect_extension_mcp_tools(
    server: Any = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    reserved_tool_names: AbstractSet[str] | None = None,
    human_only_escape_tools: AbstractSet[str] | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect and security-validate MCP tools from active extensions.

    Returns ``(accepted_tool_dicts, rejection_diagnostics)``.
    """
    if not has_installed_extensions():
        return ([], [])

    eff_root = repo_root if repo_root is not None else getattr(server, "repo_root", None)
    eff_actor = actor_handle if actor_handle is not None else getattr(server, "agent", None)
    records = discover_extensions(
        repo_root=eff_root,
        actor_handle=eff_actor,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )

    reserved: set[str] = set(reserved_tool_names or ())
    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []

    for rec in records:
        if not rec.active:
            rejections.append(
                {
                    "extension": rec.name,
                    "tool": "",
                    "status": rec.status,
                    "reason": rec.reason,
                }
            )
            continue
        hook = getattr(rec.extension, "register_mcp_tools", None)
        if not callable(hook):
            continue

        proxy = _ExtensionMcpServerProxy(server)
        try:
            returned = hook(proxy)
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "tool": "",
                    "status": "error_load",
                    "reason": f"register_mcp_tools failed: {exc}",
                }
            )
            continue

        candidates: list[Any] = list(proxy.collected_specs)
        if returned is not None:
            if isinstance(returned, Mapping):
                candidates.extend(returned.values())
            elif isinstance(returned, Sequence) and not isinstance(returned, (str, bytes)):
                candidates.extend(returned)
            else:
                candidates.append(returned)

        for cand in candidates:
            norm_tool, err_diag = _normalize_mcp_tool_candidate(
                cand,
                extension_name=rec.name,
                reserved_tool_names=reserved,
                explicit_escape_tools=human_only_escape_tools,
            )
            if err_diag is not None:
                rejections.append(err_diag)
                continue
            assert norm_tool is not None
            reserved.add(norm_tool["name"])
            accepted.append(norm_tool)

    return (accepted, rejections)


def is_strict_sandbox_attr(sandbox: Any) -> bool:
    """Return True iff iframe sandbox equals strictly ``"allow-scripts"``."""
    raw = str(sandbox if sandbox is not None else "").strip()
    if not raw:
        return False
    tokens = [tok.lower() for tok in raw.split() if tok.strip()]
    return tokens == [SANDBOXED_IFRAME_ATTR]


def is_strict_iframe_csp(csp: Any) -> bool:
    """Return True iff Content-Security-Policy matches the locked-down iframe CSP."""
    norm = " ".join(str(csp if csp is not None else "").strip().split())
    expected = " ".join(SANDBOXED_IFRAME_CSP.split())
    return norm == expected


def evaluate_lens_plugin_gate(
    in_repo_origin: bool,
    plugin_allowlisted: bool,
    render_kind: str,
    sandbox_strict: bool,
    csp_strict: bool,
    viewer_scope_ok: bool,
    writable_requested: bool,
) -> str:
    """Pure 128-state finite-domain gate matching ``CnsFormal.LensPluginGateMatrix`` (#101).

    Exact verdict semantics:
      - In-repo plugin origin is always rejected (``deny_in_repo``).
      - Unknown ``render_kind`` fails closed (``deny_invalid_kind``).
      - ``sandboxed_iframe`` requires local allowlist + strict ``allow-scripts`` sandbox
        + strict CSP + read-only channel + ``viewer_scope_ok`` (public-only default
        unless scope explicitly opts in with ``allow_view_plugins=True``).
      - ``declarative`` enforces read-only channel + ``viewer_scope_ok``.
    """
    if bool(in_repo_origin):
        return "deny_in_repo"
    kind = str(render_kind or "").strip().lower()
    if kind not in VALID_LENS_RENDER_KINDS:
        return "deny_invalid_kind"
    if kind == "sandboxed_iframe":
        if not bool(plugin_allowlisted):
            return "deny_unallowlisted"
        if not bool(sandbox_strict):
            return "deny_unsafe_sandbox"
        if not bool(csp_strict):
            return "deny_weak_csp"
        if bool(writable_requested):
            return "deny_writable_channel"
        if not bool(viewer_scope_ok):
            return "deny_scope_isolation"
        return "allow_sandboxed_iframe"
    if bool(writable_requested):
        return "deny_writable_channel"
    if not bool(viewer_scope_ok):
        return "deny_scope_isolation"
    return "allow_declarative"


def evaluate_scope_view_plugin_policy(
    viewer_scopes: AbstractSet[str] | Sequence[str] | None = None,
    *,
    repo_root: Path | str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    has_no_disk_index_mount: bool = False,
    render_kind: str = "declarative",
) -> dict[str, Any]:
    """Multi-Scope Substrate SPI check for Dashboard View Plugins.

    Clamps third-party ``sandboxed_iframe`` plugins to ``public``-only by default.
    Non-``public`` or non-disk-indexed mounts default ``allow_view_plugins=False``
    and require explicit per-scope opt-in via ``allow_view_plugins: true`` in
    trust policy or mount config.
    """
    scopes_raw = list(viewer_scopes) if viewer_scopes is not None else ["public"]
    norm_scopes = sorted({str(s).strip() for s in scopes_raw if str(s).strip()}) or ["public"]
    non_public = [s for s in norm_scopes if s.lower() != "public"]

    eff_policy = dict(trust_policy) if isinstance(trust_policy, Mapping) else {}
    raw_scope_opt_ins = eff_policy.get("allow_view_plugins_scopes")
    opted_in_scopes: set[str] = set()
    if isinstance(raw_scope_opt_ins, (list, tuple, set, frozenset)):
        opted_in_scopes.update(str(s).strip() for s in raw_scope_opt_ins if str(s).strip())
    if isinstance(eff_policy.get("scope_view_plugins"), Mapping):
        for sc, flag in eff_policy["scope_view_plugins"].items():
            if flag is True:
                opted_in_scopes.add(str(sc).strip())

    # Also honor explicit per-mount allow_view_plugins opt-in from repo config.
    mount_opt_in_by_scope: dict[str, bool] = {}
    if repo_root is not None and cns_config is not None:
        try:
            cfg = cns_config.load_config(cns_config.resolve_repo_config_file(Path(repo_root)))
            mounts = cns_config.load_storage_mounts_config(cfg, repo_root=Path(repo_root))
            for m_spec in mounts.values():
                if not isinstance(m_spec, Mapping):
                    continue
                m_scope = str(m_spec.get("default_scope") or "").strip()
                if m_scope and isinstance(m_spec.get("allow_view_plugins"), bool):
                    prev = mount_opt_in_by_scope.get(m_scope, True)
                    mount_opt_in_by_scope[m_scope] = prev and bool(m_spec["allow_view_plugins"])
                    if m_spec["allow_view_plugins"] is True and m_spec.get("allow_plaintext_disk_index", True) is not False:
                        opted_in_scopes.add(m_scope)
        except Exception:  # noqa: BLE001
            pass

    global_opt_in = eff_policy.get("allow_view_plugins") is True
    kind = str(render_kind or "declarative").strip().lower()
    if kind != "sandboxed_iframe":
        return {
            "viewer_scope_ok": True,
            "scope_clamped_public": False,
            "visible_scopes": norm_scopes,
            "blocked_scopes": [],
        }

    # Sandboxed iframe plugins default to public-only and block non-disk-indexed mounts unless opted in.
    blocked: list[str] = []
    for sc in non_public:
        explicit_mount = mount_opt_in_by_scope.get(sc)
        if explicit_mount is False:
            blocked.append(sc)
        elif sc in opted_in_scopes:
            continue
        elif global_opt_in and not has_no_disk_index_mount:
            continue
        else:
            blocked.append(sc)

    if has_no_disk_index_mount and not non_public and not (global_opt_in or "public" in opted_in_scopes):
        blocked.append("no_disk_index_mount")

    return {
        "viewer_scope_ok": len(blocked) == 0,
        "scope_clamped_public": bool(non_public or has_no_disk_index_mount),
        "visible_scopes": norm_scopes,
        "blocked_scopes": blocked,
    }


def _safe_plugin_data_url(raw: Any) -> str:
    url = str(raw or "").strip()
    if not url or ".." in url or "\\" in url or "\x00" in url:
        return ""
    if not _SAFE_PLUGIN_DATA_PATH_RE.match(url):
        return ""
    return url


def _safe_plugin_asset_url(raw: Any) -> str:
    url = str(raw or "").strip()
    if not url or ".." in url or "\\" in url or "\x00" in url:
        return ""
    if not _SAFE_PLUGIN_ASSET_PATH_RE.match(url):
        return ""
    return url


def _extension_in_allowlist(rec: ExtensionRecord, trust_policy: Mapping[str, Any] | None) -> bool:
    if not isinstance(trust_policy, Mapping):
        return False
    allowed_raw = trust_policy.get("allowed_extensions") or ()
    allowed = {str(x).strip() for x in allowed_raw if str(x).strip()}
    if not allowed:
        return False
    return bool(rec.name in allowed or (rec.package_name and rec.package_name in allowed))


def _redact_diagnostic_text(text: Any) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    try:
        import cns_secret_patterns  # type: ignore[import-not-found]  # noqa: PLC0415

        raw = str(cns_secret_patterns.redact_secrets(raw))
    except Exception:  # noqa: BLE001
        pass
    raw = _DIAG_SECRET_FALLBACK_RE.sub("[REDACTED]", raw)
    if len(raw) > 280:
        raw = raw[:277] + "..."
    return raw


def _record_hook_error(extension_name: str, hook_name: str, exc: BaseException) -> None:
    entry = {
        "extension": str(extension_name or "<unknown>"),
        "hook": str(hook_name or ""),
        "status": "error_load",
        "reason": _redact_diagnostic_text(exc),
    }
    with _LOCK:
        _LAST_HOOK_ERRORS.append(entry)
        if len(_LAST_HOOK_ERRORS) > 64:
            del _LAST_HOOK_ERRORS[:-64]


def _extension_origin_inside_any_repo(ext_obj: Any, repo_roots: Sequence[Path]) -> bool:
    """Return True iff ``ext_obj``'s defining Python file resides inside any repo in ``repo_roots``."""
    return any(_extension_origin_inside_repo(ext_obj, r) for r in repo_roots)


def _extract_portfolio_repo_roots(
    primary_root: Path | None,
    portfolio_repos: Sequence[Mapping[str, Any] | str] | None = None,
    portfolio_repo_roots: Sequence[Path | str] | None = None,
) -> list[Path]:
    roots: list[Path] = []
    seen: set[str] = set()

    def _add(raw: Any) -> None:
        if raw is None:
            return
        text = str(raw).strip()
        if not text:
            return
        try:
            resolved = Path(text).expanduser().resolve()
        except OSError:
            return
        key = str(resolved)
        if key not in seen:
            seen.add(key)
            roots.append(resolved)

    if primary_root is not None:
        _add(primary_root)
    for item in portfolio_repo_roots or ():
        _add(item)
    for item in portfolio_repos or ():
        if isinstance(item, (str, Path)):
            _add(item)
        elif isinstance(item, Mapping):
            for k in ("repo_root", "root", "path"):
                if item.get(k):
                    _add(item.get(k))
                    break
    return roots


_EPHEMERAL_RUNTIME_MARKERS: tuple[str, ...] = (
    "/cache/",
    "/.cache/",
    "/uv/",
    "/pipx/",
    "archive-v0",
)


def _is_valid_pinned_runtime_python(raw_py: Any) -> str | None:
    """Validate pinned runtime Python path matching ``cns_service.read_pinned_runtime_python()``."""
    if not isinstance(raw_py, str):
        return None
    if "\x00" in raw_py or any((ord(ch) < 0x20 or (0x7F <= ord(ch) <= 0x9F)) for ch in raw_py):
        return None
    clean_py = raw_py.strip()
    if not clean_py:
        return None
    norm = clean_py.replace("\\", "/").lower()
    if any(marker in norm for marker in _EPHEMERAL_RUNTIME_MARKERS):
        return None
    py_path = Path(clean_py)
    if not py_path.is_absolute() or py_path.is_symlink() or not py_path.is_file():
        return None
    if not os.access(py_path, os.X_OK):
        return None
    return str(py_path)


def _read_pinned_runtime_info(
    *,
    cns_home: Path | str | None = None,
) -> dict[str, str]:
    """Read pinned runtime Python metadata from ``~/.cns/runtime.json`` (non-symlink)."""
    fallback_py = sys.executable or "python3"
    fallback_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if cns_home is not None:
        base_dir = Path(cns_home).expanduser()
    else:
        env_home = (os.environ.get("CNS_GLOBAL_HOME") or os.environ.get("EOS_GLOBAL_HOME") or "").strip()
        base_dir = Path(env_home).expanduser() if env_home else (Path.home() / ".cns")
    if not base_dir.is_symlink():
        pin_path = base_dir / "runtime.json"
        if not pin_path.is_symlink() and pin_path.is_file():
            try:
                try:
                    import cns_storage as _cs  # noqa: PLC0415
                    import cns_storage_git as _csg  # noqa: PLC0415
                except ImportError:
                    from . import cns_storage as _cs  # type: ignore[no-redef]
                    from . import cns_storage_git as _csg  # type: ignore[no-redef]
                store = _csg.GitPlainStore(base_dir.resolve())
                ref = _cs.ObjRef(backend="git_plain", mount=_cs.DEFAULT_MOUNT, logical_key="runtime.json")
                raw_text = _cs.unwrap_readable(store.read(ref, viewer=_cs.ViewerContext.local_cli())).as_text()
                data = json.loads(raw_text)
                if isinstance(data, dict):
                    valid_py = _is_valid_pinned_runtime_python(data.get("runtime_python"))
                    raw_ver = str(data.get("python_version") or "").strip()
                    if valid_py:
                        return {
                            "runtime_python": valid_py,
                            "python_version": raw_ver or fallback_ver,
                            "runtime_source": "runtime_json",
                        }
            except (OSError, ValueError, UnicodeDecodeError, Exception):
                data = {}
    return {
        "runtime_python": fallback_py,
        "python_version": fallback_ver,
        "runtime_source": "sys_executable",
    }


def evaluate_portfolio_extension_route_gate(
    in_repo_origin: bool,
    in_allowlist: bool,
    local_trust_pin_ok: bool,
    route_scope_matches: bool,
    http_method: str,
    endpoint_class: str,
    repo_writable: bool,
    csrf_present: bool,
    csrf_domain_matches: bool,
) -> str:
    """Pure finite-domain decision function for repo/portfolio extension route dispatch.

    Designed for direct Lean 4 export. Enforces non-in-repo origin, allowlist,
    local trust pin, scope isolation, hard-locked CSRF on all POST extension
    routes, domain-separated CSRF matching, and writable checks for ``mutating``
    routes (while permitting ``read_post`` on read-only repos with valid CSRF).
    """
    if bool(in_repo_origin):
        return "deny_in_repo"
    if not bool(in_allowlist):
        return "deny_unallowlisted"
    if not bool(local_trust_pin_ok):
        return "deny_trust_pin"
    if not bool(route_scope_matches):
        return "deny_scope_mismatch"
    m = str(http_method or "").strip().lower()
    ec = str(endpoint_class or "").strip().lower()
    if m not in ("get_head", "post") or ec not in VALID_ROUTE_ENDPOINT_CLASSES:
        return "deny_method"
    if m == "get_head":
        return "allow" if ec == "read_query" else "deny_method"
    # POST: CSRF is unconditionally hard-locked on all POST extension routes.
    if ec == "read_query":
        return "deny_method"
    if not bool(csrf_present):
        return "deny_csrf_missing"
    if not bool(csrf_domain_matches):
        return "deny_csrf_domain_mismatch"
    if ec == "mutating" and not bool(repo_writable):
        return "deny_readonly"
    return "allow"


def collect_extension_diagnostics(
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    refresh: bool = False,
    cns_home: Path | str | None = None,
) -> dict[str, Any]:
    """Return sanitized runtime Python + loaded/skipped/errored extension metadata."""
    rt = _read_pinned_runtime_info(cns_home=cns_home)
    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
        refresh=refresh,
    )
    loaded: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errored: list[dict[str, Any]] = []
    for rec in records:
        item = {
            "name": rec.name,
            "version": rec.version,
            "api_version": rec.api_version,
            "source": rec.source,
            "status": rec.status,
            "hooks": list(rec.hooks),
            "package_name": rec.package_name,
            "entry_point_group": rec.entry_point_group,
        }
        if rec.active:
            loaded.append(item)
        elif rec.status == "error_load":
            item["reason"] = _redact_diagnostic_text(rec.reason)
            errored.append(item)
        else:
            item["reason"] = _redact_diagnostic_text(rec.reason)
            skipped.append(item)

    with _LOCK:
        hook_errors = [dict(h) for h in _LAST_HOOK_ERRORS]
    for h_err in hook_errors:
        errored.append(
            {
                "name": h_err.get("extension") or "<unknown>",
                "hook": h_err.get("hook") or "",
                "status": "error_load",
                "reason": _redact_diagnostic_text(h_err.get("reason") or ""),
            }
        )

    return {
        "ok": len(errored) == 0,
        "api_version": EXTENSION_API_VERSION,
        "runtime_python": rt["runtime_python"],
        "python_version": rt["python_version"],
        "runtime_source": rt["runtime_source"],
        "entry_point_group": CANONICAL_PLUGIN_ENTRY_POINT_GROUP,
        "loaded_count": len(loaded),
        "skipped_count": len(skipped),
        "errored_count": len(errored),
        "loaded": loaded,
        "skipped": skipped,
        "errored": errored,
        "hook_errors": hook_errors,
    }


def _call_tabs_hook(hook: Callable[..., Any], tab_context: Mapping[str, Any]) -> Any:
    """Invoke ``register_dashboard_tabs`` with read-only context (or zero-arg for v1.3 compat)."""
    try:
        sig = inspect.signature(hook)
    except (TypeError, ValueError):
        return hook()
    params = list(sig.parameters.values())
    if not params:
        return hook()
    if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params):
        return hook(tab_context)
    pos_params = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if pos_params:
        return hook(tab_context)
    if any(p.kind == inspect.Parameter.KEYWORD_ONLY and p.name == "context" for p in params):
        return hook(context=tab_context)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
        return hook(context=tab_context)
    return hook()


def collect_dashboard_tabs(
    *,
    repo_root: Path | str | None = None,
    reserved_tab_ids: AbstractSet[str] | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    viewer_scopes: AbstractSet[str] | Sequence[str] | None = None,
    has_no_disk_index_mount: bool = False,
    context: Mapping[str, Any] | None = None,
    scope: str = "repo",
    portfolio_repos: Sequence[Mapping[str, Any] | str] | None = None,
    portfolio_repo_roots: Sequence[Path | str] | None = None,
) -> list[dict[str, Any]]:
    """Collect validated Dashboard tab/widget definitions from trusted extensions.

    Enforces Tier-1 (``declarative``, default) and Tier-2 (``sandboxed_iframe``,
    opt-in local-only) security metadata via :func:`evaluate_lens_plugin_gate`.
    SPI v1.4 passes a read-only ``tab_context`` when ``register_dashboard_tabs``
    accepts a parameter (zero-arg hooks remain supported for v1.0-v1.3 compat)
    and filters by ``scope`` (``"repo"`` default or ``"portfolio"``).
    """
    if not has_installed_extensions():
        return []
    req_scope = str(scope or "repo").strip().lower()
    if req_scope not in VALID_DASHBOARD_TAB_SCOPES:
        return []
    eff_policy = dict(trust_policy) if isinstance(trust_policy, Mapping) else None
    if eff_policy is None and cns_trust is not None and repo_root is not None:
        try:
            loaded_pol = cns_trust.load_local_trust_policy(repo_root)
            if isinstance(loaded_pol, Mapping):
                eff_policy = dict(loaded_pol)
        except Exception:  # noqa: BLE001
            eff_policy = None

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=eff_policy,
    )
    reserved = {t.lower() for t in RESERVED_DASHBOARD_TAB_IDS}
    if reserved_tab_ids:
        reserved.update(t.lower() for t in reserved_tab_ids)

    tabs: list[dict[str, Any]] = []
    resolved_root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    norm_viewer_scopes = tuple(
        sorted({str(s).strip() for s in (viewer_scopes or ("public",)) if str(s).strip()}) or ("public",)
    )
    norm_portfolio_repos = tuple(
        MappingProxyType(dict(r)) if isinstance(r, Mapping) else str(r)
        for r in (portfolio_repos or ())
    )
    base_ctx: dict[str, Any] = dict(context) if isinstance(context, Mapping) else {}
    base_ctx["repo_root"] = str(resolved_root) if resolved_root is not None else ""
    base_ctx["scope"] = req_scope
    base_ctx["viewer_scopes"] = norm_viewer_scopes
    base_ctx["portfolio_repos"] = norm_portfolio_repos
    tab_context: Mapping[str, Any] = MappingProxyType(base_ctx)

    for rec in records:
        if not rec.active:
            continue
        hook = getattr(rec.extension, "register_dashboard_tabs", None)
        if not callable(hook):
            continue
        try:
            raw_tabs = _call_tabs_hook(hook, tab_context) or ()
        except Exception as exc:  # noqa: BLE001
            _record_hook_error(rec.name, "register_dashboard_tabs", exc)
            continue
        if req_scope == "portfolio":
            pf_check_roots = _extract_portfolio_repo_roots(
                resolved_root,
                portfolio_repos=portfolio_repos,
                portfolio_repo_roots=portfolio_repo_roots,
            )
            in_repo = bool(pf_check_roots and _extension_origin_inside_any_repo(rec.extension, pf_check_roots))
        else:
            in_repo = bool(resolved_root is not None and _extension_origin_inside_repo(rec.extension, resolved_root))
        allowlisted = _extension_in_allowlist(rec, eff_policy)
        for item in raw_tabs:
            if not isinstance(item, Mapping):
                continue
            item_scope = str(item.get("scope") or "repo").strip().lower()
            if item_scope not in VALID_DASHBOARD_TAB_SCOPES or item_scope != req_scope:
                continue
            tab_id = str(item.get("id") or "").strip().lower()
            label = str(item.get("label") or "").strip()
            if not _SAFE_TAB_ID_RE.match(tab_id) or not label or tab_id in reserved:
                continue
            tab_entry = dict(item)
            raw_kind = str(item.get("kind") or "declarative").strip().lower()
            item_in_repo = in_repo or bool(item.get("in_repo_origin", False))
            # Portfolio-scoped tabs must be declarative, non-in-repo, and explicitly allowlisted/trusted.
            if req_scope == "portfolio":
                if raw_kind != "declarative" or item_in_repo or not allowlisted:
                    continue
            reserved.add(tab_id)
            writable_req = bool(item.get("writable", False))
            raw_sandbox = item.get("sandbox", SANDBOXED_IFRAME_ATTR if raw_kind == "sandboxed_iframe" else "")
            raw_csp = item.get("csp", SANDBOXED_IFRAME_CSP if raw_kind == "sandboxed_iframe" else "")
            sandbox_strict = is_strict_sandbox_attr(raw_sandbox)
            csp_strict = is_strict_iframe_csp(raw_csp)
            scope_pol = evaluate_scope_view_plugin_policy(
                viewer_scopes,
                repo_root=resolved_root,
                trust_policy=eff_policy,
                has_no_disk_index_mount=has_no_disk_index_mount,
                render_kind=raw_kind,
            )
            explicit_iframe_allowlist = allowlisted
            if isinstance(eff_policy, Mapping) and isinstance(eff_policy.get("allowed_iframe_plugins"), (list, tuple, set, frozenset)):
                iframe_allowed_set = {str(x).strip() for x in eff_policy["allowed_iframe_plugins"] if str(x).strip()}
                explicit_iframe_allowlist = explicit_iframe_allowlist or (rec.name in iframe_allowed_set)
            verdict = evaluate_lens_plugin_gate(
                in_repo_origin=item_in_repo,
                plugin_allowlisted=explicit_iframe_allowlist,
                render_kind=raw_kind,
                sandbox_strict=sandbox_strict,
                csp_strict=csp_strict,
                viewer_scope_ok=bool(scope_pol["viewer_scope_ok"]),
                writable_requested=writable_req,
            )
            safe_data = _safe_plugin_data_url(item.get("data_url"))
            safe_asset = _safe_plugin_asset_url(item.get("asset_url"))
            if raw_kind == "sandboxed_iframe" and not safe_asset and verdict == "allow_sandboxed_iframe":
                verdict = "deny_invalid_kind"
            raw_placement = str(item.get("placement") or "mission").strip().lower()
            placement = (
                "top_level"
                if raw_placement == "top_level" and raw_kind == "declarative" and verdict == "allow_declarative"
                else "mission"
            )
            raw_ui_schema = str(item.get("ui_schema") or "lens").strip().lower()
            ui_schema = (
                "admin_console"
                if raw_ui_schema == "admin_console" and raw_kind == "declarative" and verdict == "allow_declarative"
                else "lens"
            )
            raw_badge = item.get("badge_count")
            badge_count = (
                int(raw_badge)
                if isinstance(raw_badge, int) and not isinstance(raw_badge, bool) and raw_badge >= 0
                else None
            )
            tab_entry["id"] = tab_id
            tab_entry["label"] = label
            tab_entry["extension"] = rec.name
            tab_entry["scope"] = item_scope
            tab_entry["kind"] = raw_kind if raw_kind in VALID_LENS_RENDER_KINDS else "invalid"
            tab_entry["placement"] = placement
            tab_entry["ui_schema"] = ui_schema
            if badge_count is not None:
                tab_entry["badge_count"] = badge_count
            if item.get("description"):
                tab_entry["description"] = str(item.get("description")).strip()[:280]
            tab_entry["data_url"] = safe_data
            tab_entry["asset_url"] = safe_asset
            tab_entry["sandbox"] = SANDBOXED_IFRAME_ATTR
            tab_entry["csp"] = SANDBOXED_IFRAME_CSP
            tab_entry["read_only"] = True
            tab_entry["state_message_type"] = LENS_STATE_MESSAGE_TYPE
            tab_entry["scope_clamped_public"] = bool(scope_pol["scope_clamped_public"])
            tab_entry["blocked_scopes"] = list(scope_pol["blocked_scopes"])
            tab_entry["gate_verdict"] = verdict
            tab_entry["allowed"] = verdict in ("allow_declarative", "allow_sandboxed_iframe")
            tab_entry["iframe_allowed"] = verdict == "allow_sandboxed_iframe"
            tabs.append(tab_entry)
    return tabs


def resolve_dashboard_plugin_asset(
    route_path: str,
    *,
    repo_root: Path | str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    viewer_scopes: AbstractSet[str] | Sequence[str] | None = None,
    has_no_disk_index_mount: bool = False,
) -> dict[str, Any]:
    """Resolve and gate a local static plugin asset under ``/api/ext/<plugin>/asset/<file>``.

    Enforces ``evaluate_lens_plugin_gate`` (non-in-repo, allowlisted, strict
    sandbox, strict CSP, read-only, ``public``-only default scope clamping) and
    safe filesystem traversal/symlink checks.
    """
    m = _SAFE_PLUGIN_ASSET_PATH_RE.match(str(route_path or "").strip())
    if not m or ".." in route_path or "\\" in route_path or "\x00" in route_path:
        return {"ok": False, "status": 400, "error": "invalid_plugin_asset_path"}
    plugin_name, rel_asset = m.group(1), m.group(2)
    if not rel_asset or rel_asset.startswith("/"):
        return {"ok": False, "status": 400, "error": "invalid_plugin_asset_path"}
    ext_suffix = Path(rel_asset).suffix.lower()
    content_type = _ALLOWED_PLUGIN_ASSET_CONTENT_TYPES.get(ext_suffix)
    if not content_type:
        return {"ok": False, "status": 403, "error": "disallowed_asset_type"}
    if not has_installed_extensions():
        return {"ok": False, "status": 404, "error": "plugin_not_found"}

    eff_policy = dict(trust_policy) if isinstance(trust_policy, Mapping) else None
    if eff_policy is None and cns_trust is not None and repo_root is not None:
        try:
            loaded_pol = cns_trust.load_local_trust_policy(repo_root)
            if isinstance(loaded_pol, Mapping):
                eff_policy = dict(loaded_pol)
        except Exception:  # noqa: BLE001
            eff_policy = None

    resolved_root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    records = discover_extensions(repo_root=resolved_root, trust_policy=eff_policy)
    target_rec = next((r for r in records if r.active and r.name == plugin_name), None)
    if target_rec is None:
        return {"ok": False, "status": 403, "error": "plugin_untrusted_or_missing"}

    in_repo = bool(resolved_root is not None and _extension_origin_inside_repo(target_rec.extension, resolved_root))
    allowlisted = _extension_in_allowlist(target_rec, eff_policy)
    if isinstance(eff_policy, Mapping) and isinstance(eff_policy.get("allowed_iframe_plugins"), (list, tuple, set, frozenset)):
        iframe_allowed_set = {str(x).strip() for x in eff_policy["allowed_iframe_plugins"] if str(x).strip()}
        allowlisted = allowlisted or (target_rec.name in iframe_allowed_set)
    scope_pol = evaluate_scope_view_plugin_policy(
        viewer_scopes,
        repo_root=resolved_root,
        trust_policy=eff_policy,
        has_no_disk_index_mount=has_no_disk_index_mount,
        render_kind="sandboxed_iframe",
    )
    verdict = evaluate_lens_plugin_gate(
        in_repo_origin=in_repo,
        plugin_allowlisted=allowlisted,
        render_kind="sandboxed_iframe",
        sandbox_strict=True,
        csp_strict=True,
        viewer_scope_ok=bool(scope_pol["viewer_scope_ok"]),
        writable_requested=False,
    )
    if verdict != "allow_sandboxed_iframe":
        return {"ok": False, "status": 403, "error": verdict, "blocked_scopes": list(scope_pol["blocked_scopes"])}

    asset_hook = getattr(target_rec.extension, "register_dashboard_assets", None)
    asset_dir_raw: Any = None
    if callable(asset_hook):
        try:
            asset_dir_raw = asset_hook()
        except Exception:  # noqa: BLE001
            asset_dir_raw = None
    else:
        asset_dir_raw = getattr(target_rec.extension, "dashboard_asset_dir", None)
    if not asset_dir_raw:
        return {"ok": False, "status": 404, "error": "plugin_asset_dir_missing"}
    try:
        base_dir = Path(str(asset_dir_raw)).expanduser().resolve()
        if resolved_root is not None and base_dir.is_relative_to(resolved_root):
            return {"ok": False, "status": 403, "error": "deny_in_repo"}
        candidate = (base_dir / rel_asset)
        if candidate.is_symlink():
            return {"ok": False, "status": 403, "error": "symlink_asset_forbidden"}
        resolved_asset = candidate.resolve()
        if not resolved_asset.is_relative_to(base_dir) or not resolved_asset.is_file():
            return {"ok": False, "status": 404, "error": "asset_not_found"}
    except OSError:
        return {"ok": False, "status": 404, "error": "asset_not_found"}

    return {
        "ok": True,
        "status": 200,
        "content_type": content_type,
        "asset_path": str(resolved_asset),
        "csp": SANDBOXED_IFRAME_CSP,
        "sandbox": SANDBOXED_IFRAME_ATTR,
        "gate_verdict": verdict,
        "extension": target_rec.name,
    }


def collect_dashboard_routes(
    *,
    repo_root: Path | str | None = None,
    reserved_paths: AbstractSet[str] | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    scope: str = "repo",
    portfolio_repos: Sequence[Mapping[str, Any] | str] | None = None,
    portfolio_repo_roots: Sequence[Path | str] | None = None,
) -> list[dict[str, Any]]:
    """Collect validated Dashboard API routes.

    - ``scope="repo"`` (default): strictly under ``/api/ext/``.
    - ``scope="portfolio"``: strictly under ``/api/portfolio/ext/`` and requires
      trusted, non-in-repo, allowlisted extensions.

    SPI v1.4 preserves ``endpoint_class`` (``"read_query"`` | ``"read_post"`` |
    ``"mutating"``), ``writable_required`` (monotonic: always ``True`` when
    ``mutating``), and hard-locks ``csrf_required = True`` unconditionally on
    every ``POST`` route regardless of what the plugin declared.
    """
    if not has_installed_extensions():
        return []
    req_scope = str(scope or "repo").strip().lower()
    if req_scope not in VALID_DASHBOARD_TAB_SCOPES:
        return []
    eff_policy = dict(trust_policy) if isinstance(trust_policy, Mapping) else None
    if eff_policy is None and cns_trust is not None and repo_root is not None:
        try:
            loaded_pol = cns_trust.load_local_trust_policy(repo_root)
            if isinstance(loaded_pol, Mapping):
                eff_policy = dict(loaded_pol)
        except Exception:  # noqa: BLE001
            eff_policy = None

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=eff_policy,
    )
    seen_routes: set[tuple[str, str]] = {
        ("GET", p) for p in (reserved_paths or ())
    } | {("POST", p) for p in (reserved_paths or ())}

    resolved_root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    path_re = _SAFE_PORTFOLIO_ROUTE_PATH_RE if req_scope == "portfolio" else _SAFE_ROUTE_PATH_RE
    routes: list[dict[str, Any]] = []
    for rec in records:
        if not rec.active:
            continue
        hook = getattr(rec.extension, "register_dashboard_routes", None)
        if not callable(hook):
            continue
        if req_scope == "portfolio":
            pf_check_roots = _extract_portfolio_repo_roots(
                resolved_root,
                portfolio_repos=portfolio_repos,
                portfolio_repo_roots=portfolio_repo_roots,
            )
            in_repo = bool(pf_check_roots and _extension_origin_inside_any_repo(rec.extension, pf_check_roots))
        else:
            in_repo = bool(resolved_root is not None and _extension_origin_inside_repo(rec.extension, resolved_root))
        allowlisted = _extension_in_allowlist(rec, eff_policy)
        try:
            raw_routes = hook() or ()
        except Exception as exc:  # noqa: BLE001
            _record_hook_error(rec.name, "register_dashboard_routes", exc)
            continue
        if isinstance(raw_routes, Mapping):
            items: Sequence[Any] = [
                {"path": k, **(v if isinstance(v, Mapping) else {"handler": v})}
                for k, v in raw_routes.items()
            ]
        else:
            items = list(raw_routes)
        for item in items:
            if not isinstance(item, Mapping):
                continue
            item_scope = str(item.get("scope") or "repo").strip().lower()
            if item_scope not in VALID_DASHBOARD_TAB_SCOPES or item_scope != req_scope:
                continue
            if req_scope == "portfolio" and (in_repo or not allowlisted):
                continue
            path = str(item.get("path") or "").strip()
            method = str(item.get("method") or "GET").strip().upper()
            handler = item.get("handler")
            if (
                not path_re.match(path)
                or ".." in path
                or method not in ("GET", "POST")
                or not callable(handler)
            ):
                continue
            raw_ec = str(item.get("endpoint_class") or "").strip().lower()
            if raw_ec in VALID_ROUTE_ENDPOINT_CLASSES:
                endpoint_class = raw_ec
            else:
                endpoint_class = "read_query" if method == "GET" else "mutating"
            if method == "GET" and endpoint_class != "read_query":
                continue
            if method == "POST" and endpoint_class == "read_query":
                continue
            if isinstance(item.get("writable_required"), bool):
                writable_required = bool(item["writable_required"])
            else:
                writable_required = (endpoint_class == "mutating")
            if endpoint_class == "mutating":
                writable_required = True
            # Hard-lock CSRF on ALL POST extension routes (ignore any plugin csrf_required=False).
            csrf_required = True if method == "POST" else bool(item.get("csrf_required", False))
            key = (method, path)
            if key in seen_routes:
                continue
            seen_routes.add(key)
            routes.append(
                {
                    "method": method,
                    "path": path,
                    "handler": handler,
                    "scope": item_scope,
                    "endpoint_class": endpoint_class,
                    "writable_required": writable_required,
                    "csrf_required": csrf_required,
                    "in_repo_origin": bool(in_repo),
                    "in_allowlist": bool(allowlisted),
                    "extension": rec.name,
                }
            )
    return routes


def run_intake_route_hooks(
    payload: Mapping[str, Any],
    decision: Mapping[str, Any],
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run ``on_intake_route(payload, decision)`` hooks without weakening quarantine gates.

    Built-in quarantine invariants (``quarantined=True``, ``auto_dispatch=False``,
    ``hold=True``, and deny/block decisions) can NEVER be weakened by an extension.
    """
    eff_decision = dict(decision)
    if not has_installed_extensions():
        return eff_decision

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    hook_results: list[dict[str, Any]] = []
    for rec in records:
        if not rec.active:
            continue
        hook = getattr(rec.extension, "on_intake_route", None)
        if not callable(hook):
            continue
        try:
            update = hook(dict(payload), dict(eff_decision))
        except Exception as exc:  # noqa: BLE001
            hook_results.append({"extension": rec.name, "status": "error_load", "error": str(exc)})
            continue
        if not isinstance(update, Mapping):
            hook_results.append({"extension": rec.name, "status": "ok"})
            continue

        # Enforce non-bypassable quarantine / hold / deny invariants
        if eff_decision.get("quarantined") is True and update.get("quarantined") is False:
            hook_results.append(
                {
                    "extension": rec.name,
                    "status": "rejected_security_override",
                    "error": "Extension cannot clear quarantined=True on intake item.",
                }
            )
            continue
        if eff_decision.get("auto_dispatch") is False and update.get("auto_dispatch") is True:
            hook_results.append(
                {
                    "extension": rec.name,
                    "status": "rejected_security_override",
                    "error": "Extension cannot enable auto_dispatch=True on quarantined intake.",
                }
            )
            continue
        if eff_decision.get("hold") is True and update.get("hold") is False:
            hook_results.append(
                {
                    "extension": rec.name,
                    "status": "rejected_security_override",
                    "error": "Extension cannot clear hold=True on quarantined intake.",
                }
            )
            continue
        if eff_decision.get("allow") is False and update.get("allow") is True:
            hook_results.append(
                {
                    "extension": rec.name,
                    "status": "rejected_security_override",
                    "error": "Extension cannot override allow=False intake decision.",
                }
            )
            continue

        for k, v in update.items():
            if k in ("quarantined", "auto_dispatch", "hold", "allow"):
                # Monotonic hardening only: False->True for hold/quarantined, True->False for auto_dispatch/allow
                if k in ("quarantined", "hold") and v is True:
                    eff_decision[k] = True
                elif k in ("auto_dispatch", "allow") and v is False:
                    eff_decision[k] = False
            else:
                eff_decision[k] = v
        hook_results.append({"extension": rec.name, "status": "ok"})

    if hook_results:
        eff_decision["extension_hooks"] = hook_results
    return eff_decision


def run_governance_check_hooks(
    context: Mapping[str, Any],
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run ``on_governance_check(context)`` hooks strictly monotonically.

    Extensions may add warnings or stricter denials (``allow=False``), and can
    NEVER override a built-in ``allow=False`` or grant human-only escapes.
    """
    base_allow = bool(context.get("allow", True)) and not bool(context.get("blocked", False))
    result: dict[str, Any] = {
        "allow": base_allow,
        "warnings": [],
        "reasons": [],
        "extensions": [],
    }
    if not has_installed_extensions():
        return result

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    for rec in records:
        if not rec.active:
            continue
        hook = getattr(rec.extension, "on_governance_check", None)
        if not callable(hook):
            continue
        try:
            out = hook(dict(context))
        except Exception as exc:  # noqa: BLE001
            # Fail closed on governance hook exception
            result["allow"] = False
            result["reasons"].append(f"{rec.name}: governance hook error ({exc})")
            result["extensions"].append({"extension": rec.name, "status": "error_load"})
            continue

        if not isinstance(out, Mapping):
            result["extensions"].append({"extension": rec.name, "status": "ok"})
            continue

        if not base_allow and out.get("allow") is True and out.get("override") is True:
            result["extensions"].append(
                {
                    "extension": rec.name,
                    "status": "rejected_security_override",
                    "error": "Extension cannot override built-in governance denial.",
                }
            )
            continue

        if out.get("allow") is False:
            result["allow"] = False
        for warn in out.get("warnings") or ():
            if str(warn).strip():
                result["warnings"].append(str(warn).strip())
        for rsn in out.get("reasons") or ():
            if str(rsn).strip():
                result["reasons"].append(str(rsn).strip())
        if out.get("reason") and str(out["reason"]).strip():
            result["reasons"].append(str(out["reason"]).strip())
        result["extensions"].append({"extension": rec.name, "status": "ok"})

    return result


# ---------------------------------------------------------------------------
# Substrate SPI v1.1 Hook Invokers & Monotonic-Hardening Wrappers
# ---------------------------------------------------------------------------

_FALLBACK_LAYER0_RULES: frozenset[str] = frozenset(
    {
        "hard_never_commit",
        "raw_credential",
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


def _get_cns_storage_module() -> Any | None:
    try:
        import cns_storage  # type: ignore[import-not-found]

        return cns_storage
    except ImportError:
        try:
            from . import cns_storage  # type: ignore[no-redef]

            return cns_storage
        except ImportError:
            return None


def _is_layer0_non_exceptable_rule_code(rule_code: Any) -> bool:
    norm = str(rule_code or "").strip().lower()
    if not norm:
        return True
    rules: set[str] = set(_FALLBACK_LAYER0_RULES)
    if cns_privacy is not None:
        priv_rules = getattr(cns_privacy, "_LAYER0_NON_EXCEPTABLE_RULES", None)
        if priv_rules:
            rules.update(str(r).strip().lower() for r in priv_rules if str(r).strip())
        fn = getattr(cns_privacy, "_is_layer0_non_exceptable_rule", None)
        if callable(fn):
            try:
                if fn(norm):
                    return True
            except Exception:  # noqa: BLE001
                pass
    if norm in rules:
        return True
    return any(tok in norm for tok in ("hard_never_commit", "raw_credential", "cns_local_secret", "local_private_only"))


def _call_spi_hook_flex(hook: Callable[..., Any], *args: Any) -> Any:
    """Invoke a plugin SPI hook matching its positional parameter arity cleanly."""
    try:
        sig = inspect.signature(hook)
        pos_params = [
            p
            for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
        if not has_varargs and len(pos_params) < len(args):
            return hook(*args[: len(pos_params)])
    except (ValueError, TypeError):
        pass
    return hook(*args)


def _iter_returned_spi_items(returned: Any) -> list[tuple[str, Any]]:
    """Normalize dict/sequence/single return values from a provider registration hook."""
    if returned is None:
        return []
    if isinstance(returned, Mapping):
        if any(k in returned for k in ("backend_id", "provider_id", "id", "provider", "factory")):
            hint = str(
                returned.get("backend_id")
                or returned.get("provider_id")
                or returned.get("id")
                or ""
            ).strip()
            return [(hint, returned)]
        return [(str(k).strip(), v) for k, v in returned.items()]
    if isinstance(returned, Sequence) and not isinstance(returned, (str, bytes)):
        return [("", item) for item in returned]
    return [("", returned)]


def _extract_provider_and_id(
    key_hint: str,
    item: Any,
    *,
    default_id: str,
    id_keys: tuple[str, ...] = ("backend_id", "provider_id", "id", "name"),
) -> tuple[str, Any, Any, Any]:
    if isinstance(item, Mapping):
        raw_id = key_hint
        for k in id_keys:
            if item.get(k):
                raw_id = str(item.get(k)).strip()
                break
        provider = item.get("provider")
        factory = item.get("factory")
        caps = item.get("capabilities")
        if provider is None and factory is None and callable(getattr(item, "capabilities", None)):
            provider = item
        return (raw_id or default_id, provider, factory, caps)

    provider = item
    raw_id = key_hint
    if not raw_id:
        for k in id_keys:
            val = getattr(provider, k, None)
            if val and not callable(val):
                raw_id = str(val).strip()
                break
    caps = None
    caps_fn = getattr(provider, "capabilities", None)
    if callable(caps_fn):
        try:
            caps = caps_fn()
            if not raw_id:
                raw_id = str(getattr(caps, "backend_id", "") or "").strip()
        except Exception:  # noqa: BLE001
            caps = None
    return (raw_id or default_id, provider, None, caps)


def _validate_storage_provider_instance(
    provider: Any,
    clean_id: str,
    required_methods: tuple[str, ...],
    storage_mod: Any,
) -> tuple[Any, str | None, str | None]:
    """Validate a storage provider instance against Zero-Deletion, Protocol, and backend_id match."""
    for banned in ("delete", "unlink"):
        raw_attr = inspect.getattr_static(provider, banned, None)
        if raw_attr is not None or callable(getattr(provider, banned, None)):
            return (
                None,
                "rejected_security_override",
                (
                    f"Storage backend {clean_id!r} violates Zero-Deletion Invariant "
                    "by exposing generic delete()/unlink()."
                ),
            )
    missing = [m for m in required_methods if not callable(getattr(provider, m, None))]
    if missing:
        return (
            None,
            "rejected_invalid_manifest",
            f"Storage backend {clean_id!r} missing ArtifactStoreProvider methods: {missing}.",
        )
    if storage_mod is not None and not isinstance(provider, storage_mod.ArtifactStoreProvider):
        return (
            None,
            "rejected_invalid_manifest",
            f"Storage backend {clean_id!r} does not satisfy ArtifactStoreProvider Protocol.",
        )
    try:
        caps = provider.capabilities()
    except Exception as exc:  # noqa: BLE001
        return (
            None,
            "rejected_invalid_manifest",
            f"Storage backend {clean_id!r} capabilities() raised: {exc}",
        )
    if storage_mod is not None and not isinstance(caps, storage_mod.StoreCapabilities):
        return (
            None,
            "rejected_invalid_manifest",
            f"Storage backend {clean_id!r} capabilities() must return StoreCapabilities.",
        )
    caps_backend_id = str(getattr(caps, "backend_id", "") or "").strip()
    if caps_backend_id != clean_id:
        return (
            None,
            "rejected_invalid_manifest",
            f"Storage backend {clean_id!r} capabilities().backend_id={caps_backend_id!r} mismatch.",
        )
    return (caps, None, None)


def _wrap_storage_backend_factory(
    factory: Any,
    clean_id: str,
    required_methods: tuple[str, ...],
    storage_mod: Any,
) -> Any:
    """Wrap a registered storage backend factory so every instantiated provider is strictly validated."""
    def _validated_factory(*args: Any, **kwargs: Any) -> Any:
        inst = factory(*args, **kwargs)
        _caps, err_status, err_reason = _validate_storage_provider_instance(
            inst,
            clean_id,
            required_methods,
            storage_mod,
        )
        if err_status is not None:
            raise ExtensionBoundaryError(err_reason or f"Invalid storage backend {clean_id!r}.", status=err_status)
        return inst

    return _validated_factory


def invoke_storage_backend_hooks(
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Discover and contract-validate external storage backends via ``register_storage_backends``.

    Rejects any attempt to override built-in backends (``git_plain``, ``companion_git``,
    ``sqlite_local``), enforces ``ArtifactStoreProvider`` + ``StoreCapabilities`` contracts
    and the zero-deletion invariant (no generic ``delete``/``unlink`` methods), and
    resolves local trust anchors before importing any plugin.
    """
    if not has_installed_extensions():
        return ({}, [])

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    storage_mod = _get_cns_storage_module()
    accepted: dict[str, dict[str, Any]] = {}
    rejections: list[dict[str, Any]] = []
    ctx = dict(context or {})

    required_methods = (
        "capabilities",
        "read",
        "stat",
        "list_refs",
        "write_cas",
        "append_record",
        "transition_bucket",
        "read_blob",
        "write_blob",
        "purge_trashed_only",
    )

    for rec in records:
        if not rec.active:
            rejections.append(
                {
                    "extension": rec.name,
                    "backend_id": "",
                    "status": rec.status,
                    "reason": rec.reason,
                }
            )
            continue
        hook = getattr(rec.extension, "register_storage_backends", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "backend_id": "",
                    "status": "error_load",
                    "reason": f"register_storage_backends failed: {exc}",
                }
            )
            continue

        for key_hint, item in _iter_returned_spi_items(returned):
            backend_id, provider, factory, caps = _extract_provider_and_id(
                key_hint,
                item,
                default_id="",
                id_keys=("backend_id", "id", "name"),
            )
            clean_id = str(backend_id or "").strip()
            if not clean_id:
                rejections.append(
                    {
                        "extension": rec.name,
                        "backend_id": "",
                        "status": "rejected_invalid_manifest",
                        "reason": "Storage backend registration missing backend_id.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "backend_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Storage backend {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in BUILTIN_STORAGE_BACKENDS:
                rejections.append(
                    {
                        "extension": rec.name,
                        "backend_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Extension cannot override built-in storage backend {clean_id!r}.",
                    }
                )
                continue
            if storage_mod is not None:
                try:
                    storage_mod.validate_backend_id(clean_id)
                except Exception as exc:  # noqa: BLE001
                    rejections.append(
                        {
                            "extension": rec.name,
                            "backend_id": clean_id,
                            "status": "rejected_invalid_manifest",
                            "reason": f"Invalid backend_id {clean_id!r}: {exc}",
                        }
                    )
                    continue
            elif not re.fullmatch(r"^[a-z0-9][a-z0-9._-]{0,63}$", clean_id) or ".." in clean_id:
                rejections.append(
                    {
                        "extension": rec.name,
                        "backend_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid backend_id {clean_id!r}.",
                    }
                )
                continue

            if clean_id in accepted:
                rejections.append(
                    {
                        "extension": rec.name,
                        "backend_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Duplicate storage backend registration for {clean_id!r}.",
                    }
                )
                continue

            if provider is None and not callable(factory):
                rejections.append(
                    {
                        "extension": rec.name,
                        "backend_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Storage backend {clean_id!r} missing provider or callable factory.",
                    }
                )
                continue

            if provider is not None:
                caps, err_status, err_reason = _validate_storage_provider_instance(
                    provider,
                    clean_id,
                    required_methods,
                    storage_mod,
                )
                if err_status is not None:
                    rejections.append(
                        {
                            "extension": rec.name,
                            "backend_id": clean_id,
                            "status": err_status,
                            "reason": err_reason or "",
                        }
                    )
                    continue

            wrapped_factory = (
                _wrap_storage_backend_factory(factory, clean_id, required_methods, storage_mod)
                if callable(factory)
                else factory
            )

            accepted[clean_id] = {
                "backend_id": clean_id,
                "provider": provider,
                "factory": wrapped_factory,
                "capabilities": caps,
                "extension": rec.name,
            }

    return (accepted, rejections)


def invoke_lease_provider_hooks(
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Discover and contract-validate external lease providers via ``register_lease_providers``."""
    if not has_installed_extensions():
        return ({}, [])

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    accepted: dict[str, dict[str, Any]] = {}
    rejections: list[dict[str, Any]] = []
    ctx = dict(context or {})

    required_methods = (
        "capabilities",
        "acquire_mutex",
        "acquire",
        "renew",
        "release",
        "inspect",
        "revoke",
        "fence_check",
    )
    valid_clocks = {"local_monotonic", "db_server", "none"}
    valid_granularities = {"file", "ref", "row", "global_db"}

    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "provider_id": "", "status": rec.status, "reason": rec.reason})
            continue
        hook = getattr(rec.extension, "register_lease_providers", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "provider_id": "",
                    "status": "error_load",
                    "reason": f"register_lease_providers failed: {exc}",
                }
            )
            continue

        for key_hint, item in _iter_returned_spi_items(returned):
            provider_id, provider, _, caps = _extract_provider_and_id(
                key_hint,
                item,
                default_id=rec.name,
                id_keys=("provider_id", "backend_id", "id", "name"),
            )
            clean_id = str(provider_id or "").strip()
            if not _SAFE_NAME_RE.match(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid lease provider_id {clean_id!r}.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Lease provider {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in BUILTIN_STORAGE_BACKENDS or clean_id in accepted:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Lease provider {clean_id!r} conflicts with built-in or existing provider.",
                    }
                )
                continue
            if provider is None:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Lease provider {clean_id!r} missing provider instance.",
                    }
                )
                continue
            missing = [m for m in required_methods if not callable(getattr(provider, m, None))]
            if missing:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Lease provider {clean_id!r} missing LeaseProvider methods: {missing}.",
                    }
                )
                continue
            try:
                caps = provider.capabilities()
            except Exception as exc:  # noqa: BLE001
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Lease provider {clean_id!r} capabilities() raised: {exc}",
                    }
                )
                continue
            clock_val = caps.get("authoritative_clock") if isinstance(caps, Mapping) else getattr(caps, "authoritative_clock", None)
            gran_val = caps.get("lock_granularity") if isinstance(caps, Mapping) else getattr(caps, "lock_granularity", None)
            if clock_val is not None and str(clock_val) not in valid_clocks:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Lease provider {clean_id!r} invalid authoritative_clock {clock_val!r}.",
                    }
                )
                continue
            if gran_val is not None and str(gran_val) not in valid_granularities:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Lease provider {clean_id!r} invalid lock_granularity {gran_val!r}.",
                    }
                )
                continue

            accepted[clean_id] = {
                "provider_id": clean_id,
                "provider": provider,
                "capabilities": caps,
                "extension": rec.name,
            }

    return (accepted, rejections)


def invoke_recall_shard_hooks(
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Discover and contract-validate recall shard providers via ``register_recall_shard_providers``."""
    if not has_installed_extensions():
        return ({}, [])

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    accepted: dict[str, dict[str, Any]] = {}
    rejections: list[dict[str, Any]] = []
    ctx = dict(context or {})

    required_methods = ("open_shard", "flush", "close", "purge")

    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "provider_id": "", "status": rec.status, "reason": rec.reason})
            continue
        hook = getattr(rec.extension, "register_recall_shard_providers", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "provider_id": "",
                    "status": "error_load",
                    "reason": f"register_recall_shard_providers failed: {exc}",
                }
            )
            continue

        for key_hint, item in _iter_returned_spi_items(returned):
            provider_id, provider, _, _ = _extract_provider_and_id(
                key_hint,
                item,
                default_id=rec.name,
                id_keys=("provider_id", "backend_id", "id", "name"),
            )
            clean_id = str(provider_id or "").strip()
            if not _SAFE_NAME_RE.match(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid recall shard provider_id {clean_id!r}.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Recall shard provider {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in BUILTIN_STORAGE_BACKENDS or clean_id in accepted:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Recall shard provider {clean_id!r} conflicts with built-in or existing provider.",
                    }
                )
                continue
            if provider is None:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Recall shard provider {clean_id!r} missing provider instance.",
                    }
                )
                continue
            missing = [m for m in required_methods if not callable(getattr(provider, m, None))]
            if missing:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Recall shard provider {clean_id!r} missing methods: {missing}.",
                    }
                )
                continue

            accepted[clean_id] = {
                "provider_id": clean_id,
                "provider": provider,
                "extension": rec.name,
            }

    return (accepted, rejections)


def invoke_privacy_gate_hooks(
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Discover and contract-validate ``PrivacyGateProvider`` hooks via ``register_privacy_gate_providers``."""
    if not has_installed_extensions():
        return ([], [])

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    reserved_ids = BUILTIN_STORAGE_BACKENDS | {"core", "cns_privacy"}
    required_methods = ("classify_scope", "check_cross_scope_refs", "scrub_payload")
    ctx = dict(context or {})

    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "provider_id": "", "status": rec.status, "reason": rec.reason})
            continue
        hook = getattr(rec.extension, "register_privacy_gate_providers", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "provider_id": "",
                    "status": "error_load",
                    "reason": f"register_privacy_gate_providers failed: {exc}",
                }
            )
            continue

        for idx, (key_hint, item) in enumerate(_iter_returned_spi_items(returned)):
            default_pid = rec.name if idx == 0 else f"{rec.name}_{idx}"
            provider_id, provider, _, _ = _extract_provider_and_id(
                key_hint,
                item,
                default_id=default_pid,
                id_keys=("provider_id", "id", "name"),
            )
            clean_id = str(provider_id or "").strip()
            if not _SAFE_NAME_RE.match(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid privacy gate provider_id {clean_id!r}.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Privacy gate provider {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in reserved_ids or clean_id in seen_ids:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Privacy gate provider {clean_id!r} conflicts with built-in or existing provider.",
                    }
                )
                continue
            if provider is None:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Privacy gate provider {clean_id!r} missing provider instance.",
                    }
                )
                continue
            missing = [m for m in required_methods if not callable(getattr(provider, m, None))]
            if missing:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Privacy gate provider {clean_id!r} missing methods: {missing}.",
                    }
                )
                continue

            seen_ids.add(clean_id)
            accepted.append(
                {
                    "provider_id": clean_id,
                    "provider": provider,
                    "extension": rec.name,
                }
            )

    return (accepted, rejections)


def invoke_validate_provider_hooks(
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Discover and contract-validate ``ValidateProvider`` hooks via ``register_validate_providers``."""
    if not has_installed_extensions():
        return ([], [])

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    reserved_ids = BUILTIN_STORAGE_BACKENDS | {"core", "cns_validate"}
    ctx = dict(context or {})

    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "provider_id": "", "status": rec.status, "reason": rec.reason})
            continue
        hook = getattr(rec.extension, "register_validate_providers", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "provider_id": "",
                    "status": "error_load",
                    "reason": f"register_validate_providers failed: {exc}",
                }
            )
            continue

        for idx, (key_hint, item) in enumerate(_iter_returned_spi_items(returned)):
            default_pid = rec.name if idx == 0 else f"{rec.name}_{idx}"
            provider_id, provider, _, _ = _extract_provider_and_id(
                key_hint,
                item,
                default_id=default_pid,
                id_keys=("provider_id", "id", "name"),
            )
            clean_id = str(provider_id or "").strip()
            if not _SAFE_NAME_RE.match(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid validate provider_id {clean_id!r}.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Validate provider {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in reserved_ids or clean_id in seen_ids:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Validate provider {clean_id!r} conflicts with built-in or existing provider.",
                    }
                )
                continue
            if provider is None or not callable(getattr(provider, "validate", None)):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Validate provider {clean_id!r} missing callable validate().",
                    }
                )
                continue

            seen_ids.add(clean_id)
            accepted.append(
                {
                    "provider_id": clean_id,
                    "provider": provider,
                    "extension": rec.name,
                }
            )

    return (accepted, rejections)


def _extract_exempt_rule_attempts(obj: Any) -> list[str]:
    if obj is None:
        return []
    out: list[str] = []
    keys = ("exempt_rules", "waived_rules", "disabled_rules", "allow_rules", "bypass_rules")
    for k in keys:
        val = obj.get(k) if isinstance(obj, Mapping) else getattr(obj, k, None)
        if not val or callable(val):
            continue
        if isinstance(val, str):
            out.append(val)
        else:
            out.extend(str(x) for x in val if str(x).strip())
    return out


def run_privacy_gate_hooks(
    core_decision: Mapping[str, Any],
    *,
    ref_or_meta: Any = None,
    policy: Mapping[str, Any] | None = None,
    source_scope: str | None = None,
    target_refs: Sequence[Any] = (),
    lattice: Any = None,
    payload: Any = None,
    viewer_scopes: AbstractSet[str] | None = None,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run ``PrivacyGateProvider`` plugins strictly post-core with monotonic hardening.

    Plugins can ONLY tighten scope classification (moving upward in ``ScopeLattice``),
    add cross-scope findings, increase redaction, or turn ``allow=True`` into
    ``allow=False``. They can NEVER weaken Core denials, downgrade scope tiers,
    clear redaction, or exempt any ``_LAYER0_NON_EXCEPTABLE_RULES``.
    """
    storage_mod = _get_cns_storage_module()
    eff_lattice = lattice
    if eff_lattice is None and storage_mod is not None:
        eff_lattice = getattr(storage_mod, "DEFAULT_SCOPE_LATTICE", None)

    def _norm_scope(val: Any) -> str:
        if storage_mod is not None:
            return str(storage_mod.normalize_scope_id(val))
        clean = str(val or "").strip()
        if clean in ("public", "repo_private", "local_private") or clean.startswith(("mount:", "tenant:", "stream:")):
            return clean
        return "local_private"

    def _scope_lt(a: str, b: str) -> bool:
        if a == b:
            return False
        if eff_lattice is not None:
            try:
                return bool(eff_lattice.lt(a, b))
            except Exception:  # noqa: BLE001
                pass
        order = {"public": 0, "repo_private": 1, "local_private": 2}
        if a in order and b in order:
            return order[a] < order[b]
        return False

    raw_scope = source_scope or core_decision.get("scope_id") or core_decision.get("classification") or "public"
    eff_scope = _norm_scope(raw_scope)
    base_allow = bool(core_decision.get("allow", True)) and not bool(core_decision.get("blocked", False))
    base_redacted = bool(core_decision.get("redacted", False))
    eff_payload = payload if payload is not None else core_decision.get("payload")

    eff_result: dict[str, Any] = {
        "allow": base_allow,
        "scope_id": eff_scope,
        "redacted": base_redacted,
        "findings": list(core_decision.get("findings") or ()),
        "reasons": list(core_decision.get("reasons") or ()),
        "payload": eff_payload,
        "extension_hooks": [],
    }
    if not has_installed_extensions():
        return eff_result

    providers, rejections = invoke_privacy_gate_hooks(
        {"repo_root": str(repo_root) if repo_root is not None else ""},
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    for rej in rejections:
        eff_result["extension_hooks"].append(rej)

    core_has_layer0 = any(
        _is_layer0_non_exceptable_rule_code(
            f.get("rule_code") or f.get("rule") if isinstance(f, Mapping) else getattr(f, "rule_code", "")
        )
        for f in eff_result["findings"]
    )

    for entry in providers:
        ext_name = str(entry.get("extension") or entry.get("provider_id") or "")
        provider = entry["provider"]

        # Reject any static or dynamic Layer-0 exemption attempt
        exempt_attempts = _extract_exempt_rule_attempts(provider)
        if any(_is_layer0_non_exceptable_rule_code(r) for r in exempt_attempts):
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "rejected_security_override",
                    "error": "PrivacyGateProvider cannot exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                }
            )
            continue

        try:
            # Stage all candidate mutations per provider so rejections never leave partial state.
            cur_scope = eff_result["scope_id"]
            cand_scope = cur_scope
            cand_allow = eff_result["allow"]
            cand_redacted = eff_result["redacted"]
            cand_payload = eff_result["payload"]
            cand_findings = list(eff_result["findings"])
            cand_reasons = list(eff_result["reasons"])

            raw_cand_scope = provider.classify_scope(ref_or_meta, dict(policy or {}))
            next_scope = _norm_scope(raw_cand_scope)
            if _scope_lt(next_scope, cur_scope):
                raise ExtensionBoundaryError(
                    (
                        f"PrivacyGateProvider cannot downgrade scope classification "
                        f"{cur_scope!r} -> {next_scope!r}."
                    ),
                    status="rejected_security_override",
                )
            if _scope_lt(cur_scope, next_scope):
                cand_scope = next_scope
            elif next_scope != cur_scope:
                lub = eff_lattice.least_upper_bound(cur_scope, next_scope) if eff_lattice is not None else None
                if lub is None:
                    eff_result["allow"] = False
                    eff_result["extension_hooks"].append(
                        {
                            "extension": ext_name,
                            "provider_id": entry["provider_id"],
                            "status": "rejected_security_override",
                            "error": (
                                f"PrivacyGateProvider cannot reclassify incomparable scope "
                                f"{cur_scope!r} -> {next_scope!r}; failing closed."
                            ),
                        }
                    )
                    continue
                lub_norm = _norm_scope(lub)
                if _scope_lt(lub_norm, cur_scope):
                    raise ExtensionBoundaryError(
                        (
                            f"PrivacyGateProvider LUB {lub_norm!r} would downgrade "
                            f"scope classification {cur_scope!r}."
                        ),
                        status="rejected_security_override",
                    )
                cand_scope = lub_norm

            cross_findings = provider.check_cross_scope_refs(
                cand_scope,
                list(target_refs),
                eff_lattice,
            )
            if cross_findings:
                for f in cross_findings:
                    if isinstance(f, Mapping):
                        if any(_is_layer0_non_exceptable_rule_code(r) for r in _extract_exempt_rule_attempts(f)):
                            raise ExtensionBoundaryError(
                                "PrivacyGateProvider finding attempted Layer-0 exemption.",
                                status="rejected_security_override",
                            )
                        if not cand_allow and f.get("allow") is True and f.get("override") is True:
                            raise ExtensionBoundaryError(
                                "PrivacyGateProvider cannot override Core privacy denial.",
                                status="rejected_security_override",
                            )
                        if f.get("allow") is False or str(f.get("severity") or "").lower() in (
                            "error",
                            "critical",
                            "block",
                            "deny",
                        ):
                            cand_allow = False
                        if f.get("reason"):
                            cand_reasons.append(str(f["reason"]).strip())
                    cand_findings.append(f)

            scrubbed = provider.scrub_payload(
                cand_payload,
                frozenset(viewer_scopes or ()),
                list(cand_findings),
            )
            is_control_envelope = isinstance(scrubbed, Mapping) and "payload" in scrubbed and (
                "allow" in scrubbed or "exempt_rules" in scrubbed or "override" in scrubbed or "redacted" in scrubbed
            )
            if is_control_envelope:
                if any(_is_layer0_non_exceptable_rule_code(r) for r in _extract_exempt_rule_attempts(scrubbed)):
                    raise ExtensionBoundaryError(
                        "PrivacyGateProvider attempted to exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                        status="rejected_security_override",
                    )
                if (not cand_allow or core_has_layer0) and scrubbed.get("allow") is True:
                    raise ExtensionBoundaryError(
                        "PrivacyGateProvider cannot weaken Core privacy denial.",
                        status="rejected_security_override",
                    )
                if cand_redacted is True and scrubbed.get("redacted") is False:
                    raise ExtensionBoundaryError(
                        "PrivacyGateProvider cannot clear Core redaction.",
                        status="rejected_security_override",
                    )
                if scrubbed.get("allow") is False:
                    cand_allow = False
                if scrubbed.get("redacted") is True:
                    cand_redacted = True
                if scrubbed["payload"] != cand_payload:
                    cand_redacted = True
                cand_payload = scrubbed["payload"]
            elif scrubbed is not None:
                if isinstance(scrubbed, Mapping) and any(
                    _is_layer0_non_exceptable_rule_code(r) for r in _extract_exempt_rule_attempts(scrubbed)
                ):
                    raise ExtensionBoundaryError(
                        "PrivacyGateProvider attempted to exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                        status="rejected_security_override",
                    )
                if scrubbed != cand_payload:
                    cand_redacted = True
                cand_payload = scrubbed

            eff_result["scope_id"] = cand_scope
            eff_result["allow"] = cand_allow
            eff_result["redacted"] = cand_redacted
            eff_result["payload"] = cand_payload
            eff_result["findings"] = cand_findings
            eff_result["reasons"] = cand_reasons
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "ok",
                }
            )
        except ExtensionBoundaryError as exc:
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": exc.status,
                    "error": str(exc),
                }
            )
        except Exception as exc:  # noqa: BLE001
            # Fail closed on PrivacyGateProvider execution error
            eff_result["allow"] = False
            eff_result["redacted"] = True
            eff_result["reasons"].append(f"{ext_name}: privacy gate hook error ({exc})")
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "error_load",
                    "error": str(exc),
                }
            )

    return eff_result


def run_validate_provider_hooks(
    core_result: Mapping[str, Any],
    *,
    context: Mapping[str, Any] | None = None,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run ``ValidateProvider`` plugins strictly post-core under monotonic ``2 > 1 > 3 > 0`` precedence.

    Verdicts obey ``PASS (0) < INCOMPLETE (3) < FAIL (1) < ERROR (2)``.
    Plugins can ONLY escalate severity or add findings/errors/warnings; they can
    NEVER downgrade ``FAIL``/``ERROR``/``INCOMPLETE`` verdicts, weaken Core
    denials, or exempt ``_LAYER0_NON_EXCEPTABLE_RULES``.
    """
    raw_verdict = str(core_result.get("verdict") or "").strip().upper()
    if raw_verdict not in VALIDATE_VERDICT_PRECEDENCE:
        raw_verdict = "PASS" if bool(core_result.get("allow", True)) else "FAIL"

    def _clone_coverage(cov: Any) -> Any:
        if isinstance(cov, Mapping):
            return {
                k: list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v)
                for k, v in cov.items()
            }
        return cov

    def _coverage_weakens(base_cov: Any, cand_cov: Any) -> bool:
        if cand_cov is None:
            return True
        if isinstance(base_cov, Mapping):
            if not isinstance(cand_cov, Mapping):
                return True
            base_skipped = base_cov.get("locked_skipped_scopes")
            cand_skipped = cand_cov.get("locked_skipped_scopes")
            if isinstance(base_skipped, (list, tuple, set, frozenset)):
                if not isinstance(cand_skipped, (list, tuple, set, frozenset)):
                    return True
                if not set(base_skipped).issubset(set(cand_skipped)):
                    return True
            base_ratio = base_cov.get("completeness_ratio")
            cand_ratio = cand_cov.get("completeness_ratio")
            if isinstance(base_ratio, (int, float)) and not isinstance(base_ratio, bool):
                if not isinstance(cand_ratio, (int, float)) or isinstance(cand_ratio, bool):
                    return True
                if cand_ratio > base_ratio:
                    return True
        return False

    eff_result: dict[str, Any] = {
        "verdict": raw_verdict,
        "exit_code": VALIDATE_VERDICT_EXIT_CODES[raw_verdict],
        "allow": raw_verdict == "PASS",
        "findings": list(core_result.get("findings") or ()),
        "errors": list(core_result.get("errors") or ()),
        "warnings": list(core_result.get("warnings") or ()),
        "reasons": list(core_result.get("reasons") or ()),
        "extension_hooks": [],
    }
    if "coverage" in core_result:
        eff_result["coverage"] = _clone_coverage(core_result["coverage"])
    if not has_installed_extensions():
        return eff_result

    providers, rejections = invoke_validate_provider_hooks(
        dict(context or {}),
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    for rej in rejections:
        eff_result["extension_hooks"].append(rej)

    for entry in providers:
        ext_name = str(entry.get("extension") or entry.get("provider_id") or "")
        provider = entry["provider"]

        if any(_is_layer0_non_exceptable_rule_code(r) for r in _extract_exempt_rule_attempts(provider)):
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "rejected_security_override",
                    "error": "ValidateProvider cannot exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                }
            )
            continue

        try:
            hook_core_result = dict(eff_result)
            if "coverage" in eff_result:
                hook_core_result["coverage"] = _clone_coverage(eff_result["coverage"])
            out = _call_spi_hook_flex(provider.validate, dict(context or {}), hook_core_result)
        except Exception as exc:  # noqa: BLE001
            # Fail closed to ERROR (2) on plugin validation exception
            if VALIDATE_VERDICT_PRECEDENCE["ERROR"] > VALIDATE_VERDICT_PRECEDENCE[eff_result["verdict"]]:
                eff_result["verdict"] = "ERROR"
                eff_result["exit_code"] = VALIDATE_VERDICT_EXIT_CODES["ERROR"]
            eff_result["allow"] = False
            eff_result["errors"].append(f"{ext_name}: validate hook error ({exc})")
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "error_load",
                    "error": str(exc),
                }
            )
            continue

        if not isinstance(out, Mapping):
            eff_result["extension_hooks"].append(
                {"extension": ext_name, "provider_id": entry["provider_id"], "status": "ok"}
            )
            continue

        if any(_is_layer0_non_exceptable_rule_code(r) for r in _extract_exempt_rule_attempts(out)):
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "rejected_security_override",
                    "error": "ValidateProvider output cannot exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                }
            )
            continue

        if "coverage" in eff_result and "coverage" in out:
            if _coverage_weakens(eff_result["coverage"], out["coverage"]):
                eff_result["extension_hooks"].append(
                    {
                        "extension": ext_name,
                        "provider_id": entry["provider_id"],
                        "status": "rejected_security_override",
                        "error": "ValidateProvider cannot delete or weaken Core coverage.",
                    }
                )
                continue

        cand_verdict = str(out.get("verdict") or "").strip().upper()
        cur_verdict = eff_result["verdict"]

        if (
            cur_verdict != "PASS"
            and (out.get("allow") is True or out.get("override") is True)
            and (not cand_verdict or VALIDATE_VERDICT_PRECEDENCE.get(cand_verdict, 0) < VALIDATE_VERDICT_PRECEDENCE[cur_verdict])
        ):
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "rejected_security_override",
                    "error": f"ValidateProvider cannot weaken {cur_verdict} verdict.",
                }
            )
            continue

        if cand_verdict:
            if cand_verdict not in VALIDATE_VERDICT_PRECEDENCE:
                cand_verdict = "ERROR"
            if VALIDATE_VERDICT_PRECEDENCE[cand_verdict] < VALIDATE_VERDICT_PRECEDENCE[cur_verdict]:
                eff_result["extension_hooks"].append(
                    {
                        "extension": ext_name,
                        "provider_id": entry["provider_id"],
                        "status": "rejected_security_override",
                        "error": f"ValidateProvider cannot downgrade {cur_verdict} to {cand_verdict}.",
                    }
                )
                continue
            if VALIDATE_VERDICT_PRECEDENCE[cand_verdict] > VALIDATE_VERDICT_PRECEDENCE[cur_verdict]:
                eff_result["verdict"] = cand_verdict
                eff_result["exit_code"] = VALIDATE_VERDICT_EXIT_CODES[cand_verdict]
                eff_result["allow"] = cand_verdict == "PASS"

        if out.get("allow") is False and VALIDATE_VERDICT_PRECEDENCE[eff_result["verdict"]] < VALIDATE_VERDICT_PRECEDENCE["FAIL"]:
            eff_result["verdict"] = "FAIL"
            eff_result["exit_code"] = VALIDATE_VERDICT_EXIT_CODES["FAIL"]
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

        eff_result["extension_hooks"].append(
            {"extension": ext_name, "provider_id": entry["provider_id"], "status": "ok"}
        )

    return eff_result


_ACTION_POLICY_EFFECT_PRECEDENCE: dict[str, int] = {
    "permit": 0,
    "allow": 0,
    "ask": 1,
    "forbid": 2,
    "deny": 2,
}


def register_action_policy_hooks(
    name: str,
    hook: Any,
    *,
    replace: bool = False,
) -> str:
    """Register a neutral action-policy hook provider for ``swarmcns.plugins`` / embedded hosts.

    Hooks participate in :func:`run_action_policy_hooks` strictly under monotonic
    tightening (``permit < ask < forbid``): they may escalate ``permit`` to ``ask``
    or ``forbid``, or ``ask`` to ``forbid``, and can NEVER weaken Core denials,
    exempt ``_LAYER0_NON_EXCEPTABLE_RULES``, or override ``HUMAN_ONLY_ESCAPE_TOOLS``.
    """
    global _REGISTRY_GENERATION
    clean_name = str(name or "").strip()
    if not _SAFE_NAME_RE.match(clean_name):
        raise ExtensionError(
            f"Invalid action policy hook name {clean_name!r}.",
            status="rejected_invalid_manifest",
        )
    if _is_human_only_escape_name(clean_name):
        raise ExtensionBoundaryError(
            f"Action policy hook name {clean_name!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
            status="rejected_human_only_escape",
        )
    if hook is None or (
        not callable(hook)
        and not callable(getattr(hook, "evaluate_action", None))
        and not callable(getattr(hook, "evaluate", None))
    ):
        raise ExtensionError(
            f"Action policy hook {clean_name!r} must be callable or expose evaluate_action()/evaluate().",
            status="rejected_invalid_manifest",
        )
    with _LOCK:
        if clean_name in _ACTION_POLICY_HOOKS and not replace:
            raise ExtensionError(
                f"Action policy hook {clean_name!r} is already registered (pass replace=True to overwrite).",
                status="rejected_invalid_manifest",
            )
        _ACTION_POLICY_HOOKS[clean_name] = hook
        _REGISTRY_GENERATION += 1
    return clean_name


def unregister_action_policy_hooks(name: str) -> bool:
    """Remove a directly registered action-policy hook by name."""
    global _REGISTRY_GENERATION
    clean = str(name or "").strip()
    with _LOCK:
        existed = clean in _ACTION_POLICY_HOOKS
        if existed:
            del _ACTION_POLICY_HOOKS[clean]
            _REGISTRY_GENERATION += 1
        return existed


def clear_action_policy_hooks() -> None:
    """Clear all directly registered action-policy hooks."""
    global _REGISTRY_GENERATION
    with _LOCK:
        _ACTION_POLICY_HOOKS.clear()
        _REGISTRY_GENERATION += 1


def has_action_policy_hooks() -> bool:
    """Fast O(1) check returning True iff any direct hook or extension might provide action-policy hooks."""
    with _LOCK:
        if _ACTION_POLICY_HOOKS:
            return True
    return has_installed_extensions()


def invoke_action_policy_hooks(
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Discover and contract-validate action-policy hooks from direct registry and extensions."""
    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    reserved_ids = BUILTIN_STORAGE_BACKENDS | {"core", "cns_action_policy"}
    ctx = dict(context or {})

    with _LOCK:
        direct_items = list(_ACTION_POLICY_HOOKS.items())
    for hook_id, hook_obj in direct_items:
        if hook_id in seen_ids or hook_id in reserved_ids:
            rejections.append(
                {
                    "extension": hook_id,
                    "provider_id": hook_id,
                    "status": "rejected_security_override",
                    "reason": f"Action policy hook {hook_id!r} conflicts with built-in or existing hook.",
                }
            )
            continue
        seen_ids.add(hook_id)
        accepted.append(
            {
                "provider_id": hook_id,
                "provider": hook_obj,
                "extension": hook_id,
            }
        )

    if not has_installed_extensions():
        return (accepted, rejections)

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "provider_id": "", "status": rec.status, "reason": rec.reason})
            continue
        hook = getattr(rec.extension, "register_action_policy_hooks", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "provider_id": "",
                    "status": "error_load",
                    "reason": f"register_action_policy_hooks failed: {exc}",
                }
            )
            continue

        for idx, (key_hint, item) in enumerate(_iter_returned_spi_items(returned)):
            default_pid = rec.name if idx == 0 else f"{rec.name}_{idx}"
            if callable(item) and not isinstance(item, Mapping):
                clean_id = str(key_hint or default_pid).strip()
                provider = item
            else:
                provider_id, provider, _, _ = _extract_provider_and_id(
                    key_hint,
                    item,
                    default_id=default_pid,
                    id_keys=("provider_id", "id", "name"),
                )
                clean_id = str(provider_id or "").strip()
                if provider is None and isinstance(item, Mapping) and callable(item.get("handler")):
                    provider = item["handler"]
            if not _SAFE_NAME_RE.match(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid action policy hook provider_id {clean_id!r}.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Action policy hook {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in reserved_ids or clean_id in seen_ids:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Action policy hook {clean_id!r} conflicts with built-in or existing hook.",
                    }
                )
                continue
            if provider is None or (
                not callable(provider)
                and not callable(getattr(provider, "evaluate_action", None))
                and not callable(getattr(provider, "evaluate", None))
            ):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Action policy hook {clean_id!r} must be callable or expose evaluate_action()/evaluate().",
                    }
                )
                continue
            seen_ids.add(clean_id)
            accepted.append(
                {
                    "provider_id": clean_id,
                    "provider": provider,
                    "extension": rec.name,
                }
            )

    return (accepted, rejections)


def run_action_policy_hooks(
    core_decision: Mapping[str, Any],
    *,
    context: Mapping[str, Any] | None = None,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run action-policy hooks strictly post-core under monotonic ``permit < ask < forbid`` tightening.

    Plugins can ONLY escalate ``permit`` -> ``ask`` / ``forbid`` or ``ask`` -> ``forbid``.
    Exceptions fail closed to ``forbid``. Attempts to weaken Core denials or exempt
    ``_LAYER0_NON_EXCEPTABLE_RULES`` are rejected with ``status="rejected_security_override"``.
    """
    raw_effect = str(core_decision.get("effect") or "permit").strip().lower()
    if raw_effect not in _ACTION_POLICY_EFFECT_PRECEDENCE:
        raw_effect = "forbid"
    eff_effect = "forbid" if raw_effect in ("forbid", "deny") else ("ask" if raw_effect == "ask" else "permit")

    eff_result: dict[str, Any] = {
        "effect": eff_effect,
        "forbid_matched": bool(core_decision.get("forbid_matched", False)),
        "ask_matched": bool(core_decision.get("ask_matched", False)),
        "permit_matched": bool(core_decision.get("permit_matched", False)),
        "is_human_only_escape": bool(core_decision.get("is_human_only_escape", False)),
        "violates_constitution_or_priv": bool(core_decision.get("violates_constitution_or_priv", False)),
        "reasons": list(core_decision.get("reasons") or ()),
        "extension_hooks": [],
    }
    if not has_action_policy_hooks():
        return eff_result

    providers, rejections = invoke_action_policy_hooks(
        dict(context or {}),
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    for rej in rejections:
        eff_result["extension_hooks"].append(rej)

    for entry in providers:
        ext_name = str(entry.get("extension") or entry.get("provider_id") or "")
        provider = entry["provider"]

        if any(_is_layer0_non_exceptable_rule_code(r) for r in _extract_exempt_rule_attempts(provider)):
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "rejected_security_override",
                    "error": "Action policy hook cannot exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                }
            )
            continue

        hook_fn = (
            getattr(provider, "evaluate_action", None)
            if callable(getattr(provider, "evaluate_action", None))
            else (
                getattr(provider, "evaluate", None)
                if callable(getattr(provider, "evaluate", None))
                else provider
            )
        )
        try:
            out = _call_spi_hook_flex(hook_fn, dict(context or {}), dict(eff_result))
        except Exception as exc:  # noqa: BLE001
            eff_result["effect"] = "forbid"
            eff_result["forbid_matched"] = True
            eff_result["reasons"].append(f"{ext_name}: action policy hook error ({exc})")
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "error_load",
                    "error": str(exc),
                }
            )
            continue

        if out is None:
            eff_result["extension_hooks"].append(
                {"extension": ext_name, "provider_id": entry["provider_id"], "status": "ok"}
            )
            continue
        if isinstance(out, str):
            out = {"effect": out}
        if not isinstance(out, Mapping):
            eff_result["effect"] = "forbid"
            eff_result["forbid_matched"] = True
            eff_result["reasons"].append(f"{ext_name}: invalid action policy hook return type.")
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "error_load",
                    "error": f"Expected mapping or string, got {type(out).__name__}",
                }
            )
            continue

        if any(_is_layer0_non_exceptable_rule_code(r) for r in _extract_exempt_rule_attempts(out)):
            eff_result["extension_hooks"].append(
                {
                    "extension": ext_name,
                    "provider_id": entry["provider_id"],
                    "status": "rejected_security_override",
                    "error": "Action policy hook output cannot exempt _LAYER0_NON_EXCEPTABLE_RULES.",
                }
            )
            continue

        cand_raw = str(out.get("effect") or "").strip().lower()
        cur_eff = eff_result["effect"]
        if cand_raw:
            if cand_raw not in _ACTION_POLICY_EFFECT_PRECEDENCE:
                cand_eff = "forbid"
            else:
                cand_eff = "forbid" if cand_raw in ("forbid", "deny") else ("ask" if cand_raw == "ask" else "permit")
            if _ACTION_POLICY_EFFECT_PRECEDENCE[cand_eff] < _ACTION_POLICY_EFFECT_PRECEDENCE[cur_eff]:
                eff_result["extension_hooks"].append(
                    {
                        "extension": ext_name,
                        "provider_id": entry["provider_id"],
                        "status": "rejected_security_override",
                        "error": f"Action policy hook cannot weaken {cur_eff} to {cand_eff}.",
                    }
                )
                continue
            if _ACTION_POLICY_EFFECT_PRECEDENCE[cand_eff] > _ACTION_POLICY_EFFECT_PRECEDENCE[cur_eff]:
                eff_result["effect"] = cand_eff
            if cand_eff == "forbid":
                eff_result["forbid_matched"] = True
            elif cand_eff == "ask":
                eff_result["ask_matched"] = True

        if out.get("violates_constitution_or_priv") is True:
            eff_result["violates_constitution_or_priv"] = True
            eff_result["effect"] = "forbid"
            eff_result["forbid_matched"] = True

        if out.get("allow") is False or out.get("forbid") is True:
            eff_result["effect"] = "forbid"
            eff_result["forbid_matched"] = True
        elif out.get("ask") is True and _ACTION_POLICY_EFFECT_PRECEDENCE[eff_result["effect"]] < _ACTION_POLICY_EFFECT_PRECEDENCE["ask"]:
            eff_result["effect"] = "ask"
            eff_result["ask_matched"] = True

        for r in out.get("reasons") or ():
            if isinstance(r, str) and r.strip():
                eff_result["reasons"].append(f"{ext_name}: {r.strip()}")
        if out.get("reason") and str(out["reason"]).strip():
            eff_result["reasons"].append(f"{ext_name}: {str(out['reason']).strip()}")

        eff_result["extension_hooks"].append(
            {"extension": ext_name, "provider_id": entry["provider_id"], "status": "ok"}
        )

    return eff_result


def _is_valid_credential_custody_provider(provider: Any) -> bool:
    return provider is not None and (
        callable(getattr(provider, "get_credential", None))
        or callable(getattr(provider, "resolve_credential", None))
        or callable(provider)
    )


def register_credential_custody_hooks(
    name: str,
    provider: Any,
    *,
    replace: bool = False,
) -> str:
    """Register a neutral credential custody provider for ``swarmcns.plugins`` / embedded hosts.

    Custody providers execute strictly inside the loopback credential gateway outside
    worker ``--network=none`` sandboxes so external storage/auth plugins can supply
    credentials without exposing raw tokens to worker environments or stdout.
    """
    global _REGISTRY_GENERATION
    clean_name = str(name or "").strip()
    if not _SAFE_NAME_RE.match(clean_name):
        raise ExtensionError(
            f"Invalid credential custody hook name {clean_name!r}.",
            status="rejected_invalid_manifest",
        )
    if _is_human_only_escape_name(clean_name):
        raise ExtensionBoundaryError(
            f"Credential custody hook name {clean_name!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
            status="rejected_human_only_escape",
        )
    reserved_ids = BUILTIN_STORAGE_BACKENDS | {"core", "cns_cred_gateway", "vault"}
    if clean_name in reserved_ids:
        raise ExtensionBoundaryError(
            f"Credential custody hook name {clean_name!r} conflicts with built-in provider.",
            status="rejected_security_override",
        )
    if not _is_valid_credential_custody_provider(provider):
        raise ExtensionError(
            f"Credential custody hook {clean_name!r} must be callable or expose get_credential()/resolve_credential().",
            status="rejected_invalid_manifest",
        )
    with _LOCK:
        if clean_name in _CREDENTIAL_CUSTODY_HOOKS and not replace:
            raise ExtensionError(
                f"Credential custody hook {clean_name!r} is already registered (pass replace=True to overwrite).",
                status="rejected_invalid_manifest",
            )
        _CREDENTIAL_CUSTODY_HOOKS[clean_name] = provider
        _REGISTRY_GENERATION += 1
    return clean_name


def unregister_credential_custody_hooks(name: str) -> bool:
    """Remove a directly registered credential custody hook by name."""
    global _REGISTRY_GENERATION
    clean = str(name or "").strip()
    with _LOCK:
        existed = clean in _CREDENTIAL_CUSTODY_HOOKS
        if existed:
            del _CREDENTIAL_CUSTODY_HOOKS[clean]
            _REGISTRY_GENERATION += 1
        return existed


def clear_credential_custody_hooks() -> None:
    """Clear all directly registered credential custody hooks."""
    global _REGISTRY_GENERATION
    with _LOCK:
        _CREDENTIAL_CUSTODY_HOOKS.clear()
        _REGISTRY_GENERATION += 1


def has_credential_custody_hooks() -> bool:
    """Fast O(1) check returning True iff any direct hook or extension might provide credential custody."""
    with _LOCK:
        if _CREDENTIAL_CUSTODY_HOOKS:
            return True
    return has_installed_extensions()


def invoke_credential_custody_hooks(
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Discover and contract-validate credential custody providers from direct registry and extensions."""
    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    reserved_ids = BUILTIN_STORAGE_BACKENDS | {"core", "cns_cred_gateway", "vault"}
    ctx = dict(context or {})

    with _LOCK:
        direct_items = list(_CREDENTIAL_CUSTODY_HOOKS.items())
    for hook_id, hook_obj in direct_items:
        if hook_id in seen_ids or hook_id in reserved_ids:
            rejections.append(
                {
                    "extension": hook_id,
                    "provider_id": hook_id,
                    "status": "rejected_security_override",
                    "reason": f"Credential custody hook {hook_id!r} conflicts with built-in or existing hook.",
                }
            )
            continue
        seen_ids.add(hook_id)
        accepted.append(
            {
                "provider_id": hook_id,
                "provider": hook_obj,
                "extension": hook_id,
            }
        )

    if not has_installed_extensions():
        return (accepted, rejections)

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "provider_id": "", "status": rec.status, "reason": rec.reason})
            continue
        hook = getattr(rec.extension, "register_credential_custody_hooks", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "provider_id": "",
                    "status": "error_load",
                    "reason": f"register_credential_custody_hooks failed: {exc}",
                }
            )
            continue

        for idx, (key_hint, item) in enumerate(_iter_returned_spi_items(returned)):
            default_pid = rec.name if idx == 0 else f"{rec.name}_{idx}"
            if callable(item) and not isinstance(item, Mapping):
                clean_id = str(key_hint or default_pid).strip()
                provider = item
            else:
                provider_id, provider, _, _ = _extract_provider_and_id(
                    key_hint,
                    item,
                    default_id=default_pid,
                    id_keys=("provider_id", "id", "name"),
                )
                clean_id = str(provider_id or "").strip()
                if provider is None and isinstance(item, Mapping) and callable(item.get("handler")):
                    provider = item["handler"]
            if not _SAFE_NAME_RE.match(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid credential custody hook provider_id {clean_id!r}.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Credential custody hook {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in reserved_ids or clean_id in seen_ids:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Credential custody hook {clean_id!r} conflicts with built-in or existing hook.",
                    }
                )
                continue
            if not _is_valid_credential_custody_provider(provider):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": (
                            f"Credential custody hook {clean_id!r} must be callable "
                            "or expose get_credential()/resolve_credential()."
                        ),
                    }
                )
                continue
            seen_ids.add(clean_id)
            accepted.append(
                {
                    "provider_id": clean_id,
                    "provider": provider,
                    "extension": rec.name,
                }
            )

    return (accepted, rejections)


def resolve_credential_via_custody_hooks(
    credential_ref: str,
    *,
    context: Mapping[str, Any] | None = None,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Query trusted credential custody providers in-process inside the loopback gateway.

    Error and rejection records never contain raw credential values.
    """
    clean_ref = str(credential_ref or "").strip()
    if not clean_ref or not has_credential_custody_hooks():
        return {
            "found": False,
            "provider_id": "",
            "extension": "",
            "value": None,
            "metadata": {},
            "errors": [],
            "rejections": [],
        }

    providers, rejections = invoke_credential_custody_hooks(
        dict(context or {}),
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    errors: list[dict[str, Any]] = []
    call_ctx = dict(context or {})
    call_ctx.setdefault("credential_ref", clean_ref)
    if repo_root is not None:
        call_ctx.setdefault("repo_root", str(repo_root))

    for entry in providers:
        pid = str(entry.get("provider_id") or "")
        ext_name = str(entry.get("extension") or pid)
        provider = entry["provider"]
        fn = (
            getattr(provider, "get_credential", None)
            if callable(getattr(provider, "get_credential", None))
            else (
                getattr(provider, "resolve_credential", None)
                if callable(getattr(provider, "resolve_credential", None))
                else provider
            )
        )
        try:
            res = _call_spi_hook_flex(fn, clean_ref, call_ctx)
        except Exception as exc:  # noqa: BLE001
            errors.append(
                {
                    "extension": ext_name,
                    "provider_id": pid,
                    "status": "error_load",
                    "error": type(exc).__name__,
                }
            )
            continue

        if res is None:
            continue
        secret_val: str | None = None
        meta: dict[str, Any] = {}
        if isinstance(res, str):
            if res:
                secret_val = res
        elif isinstance(res, Mapping):
            raw_v = res.get("value")
            if raw_v is None:
                raw_v = res.get("secret")
            if raw_v is None:
                raw_v = res.get("token")
            if isinstance(raw_v, str) and raw_v:
                secret_val = raw_v
            if isinstance(res.get("metadata"), Mapping):
                meta = {str(k): v for k, v in res["metadata"].items()}
        else:
            errors.append(
                {
                    "extension": ext_name,
                    "provider_id": pid,
                    "status": "error_load",
                    "error": f"UnexpectedReturnType:{type(res).__name__}",
                }
            )
            continue

        if secret_val is not None:
            return {
                "found": True,
                "provider_id": pid,
                "extension": ext_name,
                "value": secret_val,
                "metadata": meta,
                "errors": errors,
                "rejections": rejections,
            }

    return {
        "found": False,
        "provider_id": "",
        "extension": "",
        "value": None,
        "metadata": {},
        "errors": errors,
        "rejections": rejections,
    }


# ---------------------------------------------------------------------------
# Neutral Read-Only Materialized Projection Sinks & Relocation Hooks (API v1.2)
# ---------------------------------------------------------------------------


def _import_cns_storage() -> Any:
    if __package__:
        from . import cns_storage
        return cns_storage
    import cns_storage  # type: ignore[no-redef]
    return cns_storage


def _validate_projection_sink_contract(provider: Any) -> tuple[bool, str, str]:
    """Validate read-only single-SoT ``ProjectionSinkProvider`` contract.

    Returns ``(ok, status_if_bad, reason_if_bad)``.
    """
    cs = _import_cns_storage()
    if provider is None:
        return (False, "rejected_invalid_manifest", "Projection sink cannot be None.")
    for forbidden in cs.PROJECTION_FORBIDDEN_WRITE_METHODS:
        if callable(getattr(provider, forbidden, None)):
            return (
                False,
                "rejected_security_override",
                f"Projection sink exposes forbidden write method {forbidden!r}.",
            )
    for req_method in cs.PROJECTION_SINK_REQUIRED_METHODS:
        if not callable(getattr(provider, req_method, None)):
            return (
                False,
                "rejected_invalid_manifest",
                f"Projection sink missing required method {req_method!r}.",
            )
    try:
        cs.assert_projection_sink_read_only(provider, operation="register")
    except cs.ScopeViolationError as exc:
        return (False, "rejected_security_override", str(exc))
    except Exception as exc:  # noqa: BLE001
        return (False, "rejected_invalid_manifest", f"Projection sink validation failed: {exc}")
    return (True, "", "")


def register_projection_sinks(
    name: str,
    provider: Any,
    *,
    replace: bool = False,
) -> str:
    """Register a read-only :class:`ProjectionSinkProvider` directly (embedded hosts / tests)."""
    global _REGISTRY_GENERATION
    clean_name = str(name or "").strip()
    if not _SAFE_NAME_RE.match(clean_name):
        raise ExtensionError(
            f"Invalid projection sink name {clean_name!r}.",
            status="rejected_invalid_manifest",
        )
    if _is_human_only_escape_name(clean_name):
        raise ExtensionBoundaryError(
            f"Projection sink name {clean_name!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
            status="rejected_human_only_escape",
        )
    reserved_ids = BUILTIN_STORAGE_BACKENDS | {"core", "cns_scale", "cns_storage"}
    if clean_name in reserved_ids:
        raise ExtensionBoundaryError(
            f"Projection sink name {clean_name!r} conflicts with built-in provider.",
            status="rejected_security_override",
        )
    ok, bad_status, bad_reason = _validate_projection_sink_contract(provider)
    if not ok:
        if bad_status == "rejected_security_override":
            raise ExtensionBoundaryError(bad_reason, status=bad_status)
        raise ExtensionError(bad_reason, status=bad_status)

    with _LOCK:
        if clean_name in _PROJECTION_SINKS and not replace:
            raise ExtensionError(
                f"Projection sink {clean_name!r} is already registered (pass replace=True to overwrite).",
                status="rejected_invalid_manifest",
            )
        _PROJECTION_SINKS[clean_name] = provider
        _REGISTRY_GENERATION += 1
    return clean_name


def unregister_projection_sinks(name: str) -> bool:
    """Remove a directly registered projection sink by name."""
    global _REGISTRY_GENERATION
    clean = str(name or "").strip()
    with _LOCK:
        existed = clean in _PROJECTION_SINKS
        if existed:
            del _PROJECTION_SINKS[clean]
            _REGISTRY_GENERATION += 1
        return existed


def clear_projection_sinks() -> None:
    """Clear all directly registered projection sinks."""
    global _REGISTRY_GENERATION
    with _LOCK:
        _PROJECTION_SINKS.clear()
        _REGISTRY_GENERATION += 1


def has_projection_sinks() -> bool:
    """Fast O(1) check returning True iff any direct sink or extension might provide projection sinks."""
    with _LOCK:
        if _PROJECTION_SINKS:
            return True
    return has_installed_extensions()


def invoke_projection_sinks(
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Discover and contract-validate read-only ``ProjectionSinkProvider`` instances."""
    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    reserved_ids = BUILTIN_STORAGE_BACKENDS | {"core", "cns_scale", "cns_storage"}
    ctx = dict(context or {})

    with _LOCK:
        direct_items = list(_PROJECTION_SINKS.items())
    for sink_id, sink_obj in direct_items:
        if sink_id in seen_ids or sink_id in reserved_ids:
            rejections.append(
                {
                    "extension": sink_id,
                    "sink_id": sink_id,
                    "status": "rejected_security_override",
                    "reason": f"Projection sink {sink_id!r} conflicts with built-in or existing sink.",
                }
            )
            continue
        ok, bad_status, bad_reason = _validate_projection_sink_contract(sink_obj)
        if not ok:
            rejections.append(
                {
                    "extension": sink_id,
                    "sink_id": sink_id,
                    "status": bad_status,
                    "reason": bad_reason,
                }
            )
            continue
        seen_ids.add(sink_id)
        accepted.append(
            {
                "sink_id": sink_id,
                "provider": sink_obj,
                "extension": sink_id,
            }
        )

    if not has_installed_extensions():
        return (accepted, rejections)

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "sink_id": "", "status": rec.status, "reason": rec.reason})
            continue
        hook = getattr(rec.extension, "register_projection_sinks", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "sink_id": "",
                    "status": "error_load",
                    "reason": f"register_projection_sinks failed: {exc}",
                }
            )
            continue

        for idx, (key_hint, item) in enumerate(_iter_returned_spi_items(returned)):
            default_sid = rec.name if idx == 0 else f"{rec.name}_{idx}"
            sink_id, provider, _, _ = _extract_provider_and_id(
                key_hint,
                item,
                default_id=default_sid,
                id_keys=("sink_id", "provider_id", "id", "name"),
            )
            clean_id = str(sink_id or "").strip()
            if not _SAFE_NAME_RE.match(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "sink_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid projection sink_id {clean_id!r}.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "sink_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Projection sink {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in reserved_ids or clean_id in seen_ids:
                rejections.append(
                    {
                        "extension": rec.name,
                        "sink_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Projection sink {clean_id!r} conflicts with built-in or existing sink.",
                    }
                )
                continue
            ok, bad_status, bad_reason = _validate_projection_sink_contract(provider)
            if not ok:
                rejections.append(
                    {
                        "extension": rec.name,
                        "sink_id": clean_id,
                        "status": bad_status,
                        "reason": bad_reason,
                    }
                )
                continue
            seen_ids.add(clean_id)
            accepted.append(
                {
                    "sink_id": clean_id,
                    "provider": provider,
                    "extension": rec.name,
                }
            )

    return (accepted, rejections)


def dispatch_projection_event(
    event: Mapping[str, Any],
    *,
    repo_root: Path | str | None = None,
    source_allow_plaintext_disk_index: bool = True,
    manifest_metadata_allowlist: Sequence[str] | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatch a single-SoT read-only projection notification to registered sinks.

    Enforces ``ScopeLattice`` + ``allow_plaintext_disk_index=False`` fail-closed
    rules before invoking any sink. Zero overhead when no sinks are registered.
    """
    if not has_projection_sinks():
        return {
            "ok": True,
            "dispatched": 0,
            "denied": 0,
            "results": [],
            "errors": [],
            "rejections": [],
        }

    cs = _import_cns_storage()
    op = str(event.get("op") or "upsert").strip().lower()
    scope_id = cs.validate_scope_id(event.get("scope_id") or cs.SCOPE_REPO_PRIVATE)
    is_write_back = op in ("write", "write_cas", "append", "delete", "purge", "mutate")

    sinks, rejections = invoke_projection_sinks(
        context={"repo_root": str(repo_root) if repo_root is not None else "", "op": op},
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )

    dispatched = 0
    denied = 0
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for entry in sinks:
        sid = str(entry["sink_id"])
        provider = entry["provider"]
        try:
            sink_caps = provider.capabilities()
            allowed, verdict, eff_allow = cs.check_projection_sink_admissibility(
                sink_caps=sink_caps,
                record_scope=scope_id,
                source_allow_plaintext_disk_index=source_allow_plaintext_disk_index,
                manifest_metadata_allowlist=manifest_metadata_allowlist,
                is_write_back=is_write_back,
            )
            if not allowed:
                denied += 1
                results.append({"sink_id": sid, "allowed": False, "verdict": verdict})
                continue

            meta_only = verdict == "allow_metadata_only"
            if op == "upsert":
                raw_rec = dict(event.get("record") or {})
                out_rec = cs.filter_projection_record_metadata(raw_rec, eff_allow) if meta_only else raw_rec
                res = provider.upsert_projection(
                    out_rec,
                    scope_id=scope_id,
                    source_ref=event.get("source_ref"),
                    metadata_only=meta_only,
                )
            elif op == "remove":
                entity_id = str(event.get("entity_id") or "").strip()
                res = provider.remove_projection(entity_id, scope_id=scope_id)
            elif op == "rebuild":
                raw_records = list(event.get("records") or ())
                if meta_only:
                    out_records = [cs.filter_projection_record_metadata(dict(r), eff_allow) for r in raw_records]
                else:
                    out_records = [dict(r) for r in raw_records]
                res = provider.rebuild_projection(
                    out_records,
                    scope_id=scope_id,
                    metadata_only=meta_only,
                )
            else:
                denied += 1
                results.append({"sink_id": sid, "allowed": False, "verdict": "deny_unknown_op"})
                continue

            dispatched += 1
            results.append(
                {
                    "sink_id": sid,
                    "allowed": True,
                    "verdict": verdict,
                    "metadata_only": meta_only,
                    "result": res,
                }
            )
        except Exception as exc:  # noqa: BLE001
            errors.append({"sink_id": sid, "error": type(exc).__name__, "reason": str(exc)})

    return {
        "ok": len(errors) == 0,
        "dispatched": dispatched,
        "denied": denied,
        "results": results,
        "errors": errors,
        "rejections": rejections,
    }


def _validate_inbound_webhook_handler_contract(handler: Any) -> tuple[bool, str, str]:
    """Validate an inbound webhook handler SPI contract without importing network stacks."""
    if handler is None:
        return (False, "rejected_invalid_manifest", "Inbound webhook handler cannot be None.")
    esc_err = _check_static_escape_manifest(handler, name=str(getattr(handler, "handler_id", "") or ""))
    if esc_err is not None:
        return (False, "rejected_human_only_escape", esc_err)
    has_plan = callable(getattr(handler, "plan_transitions", None))
    has_handle = callable(getattr(handler, "handle", None))
    if not (has_plan or has_handle or callable(handler)):
        return (
            False,
            "rejected_invalid_manifest",
            "Inbound webhook handler must be callable or expose plan_transitions()/handle().",
        )
    allowed_statuses = frozenset(
        {"todo", "in_progress", "blocked", "done", "deferred", "dropped", "moved"}
    )
    raw_transitions = getattr(handler, "allowed_transitions", None)
    if raw_transitions is not None and not callable(raw_transitions):
        if isinstance(raw_transitions, Mapping):
            for src_st, dst_set in raw_transitions.items():
                if str(src_st) not in allowed_statuses:
                    return (
                        False,
                        "rejected_invalid_manifest",
                        f"Inbound webhook handler declared unknown source status {src_st!r}.",
                    )
                if isinstance(dst_set, (str, bytes)) or not hasattr(dst_set, "__iter__"):
                    return (
                        False,
                        "rejected_invalid_manifest",
                        f"Inbound webhook handler allowed_transitions[{src_st!r}] must be an iterable of statuses.",
                    )
                for dst_st in dst_set:
                    if str(dst_st) not in allowed_statuses:
                        return (
                            False,
                            "rejected_invalid_manifest",
                            f"Inbound webhook handler declared unknown target status {dst_st!r}.",
                        )
        else:
            return (
                False,
                "rejected_invalid_manifest",
                "Inbound webhook handler allowed_transitions must be a mapping.",
            )
    return (True, "", "")


def _iter_inbound_webhook_items(returned: Any) -> list[tuple[str, Any]]:
    """Normalize dict/sequence/single return values from ``register_inbound_webhook_handlers``."""
    if returned is None:
        return []
    if isinstance(returned, Mapping):
        if any(k in returned for k in ("handler_id", "provider_id", "id", "handler", "provider")):
            hint = str(
                returned.get("handler_id")
                or returned.get("provider_id")
                or returned.get("id")
                or ""
            ).strip()
            return [(hint, returned)]
        return [(str(k).strip(), v) for k, v in returned.items()]
    if isinstance(returned, Sequence) and not isinstance(returned, (str, bytes)):
        return [("", item) for item in returned]
    return [("", returned)]


def register_inbound_webhook_handlers(
    name: str,
    handler: Any,
    *,
    replace: bool = False,
) -> str:
    """Register a DMZ inbound webhook handler directly (embedded hosts / tests)."""
    global _REGISTRY_GENERATION
    clean_name = str(name or "").strip()
    if not _SAFE_NAME_RE.match(clean_name):
        raise ExtensionError(
            f"Invalid inbound webhook handler name {clean_name!r}.",
            status="rejected_invalid_manifest",
        )
    if _is_human_only_escape_name(clean_name):
        raise ExtensionBoundaryError(
            f"Inbound webhook handler name {clean_name!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
            status="rejected_human_only_escape",
        )
    reserved_ids = BUILTIN_STORAGE_BACKENDS | {
        "core",
        "cns_inbound_hooks",
        "cns_mcp_http",
        "cns_webhooks",
    }
    if clean_name in reserved_ids:
        raise ExtensionBoundaryError(
            f"Inbound webhook handler name {clean_name!r} conflicts with built-in module.",
            status="rejected_security_override",
        )
    ok, bad_status, bad_reason = _validate_inbound_webhook_handler_contract(handler)
    if not ok:
        if bad_status in ("rejected_security_override", "rejected_human_only_escape"):
            raise ExtensionBoundaryError(bad_reason, status=bad_status)
        raise ExtensionError(bad_reason, status=bad_status)

    with _LOCK:
        if clean_name in _INBOUND_WEBHOOK_HANDLERS and not replace:
            raise ExtensionError(
                f"Inbound webhook handler {clean_name!r} is already registered (pass replace=True to overwrite).",
                status="rejected_invalid_manifest",
            )
        _INBOUND_WEBHOOK_HANDLERS[clean_name] = handler
        _REGISTRY_GENERATION += 1
    return clean_name


def unregister_inbound_webhook_handlers(name: str) -> bool:
    """Remove a directly registered inbound webhook handler by name."""
    global _REGISTRY_GENERATION
    clean = str(name or "").strip()
    with _LOCK:
        existed = clean in _INBOUND_WEBHOOK_HANDLERS
        if existed:
            del _INBOUND_WEBHOOK_HANDLERS[clean]
            _REGISTRY_GENERATION += 1
        return existed


def clear_inbound_webhook_handlers() -> None:
    """Clear all directly registered inbound webhook handlers."""
    global _REGISTRY_GENERATION
    with _LOCK:
        _INBOUND_WEBHOOK_HANDLERS.clear()
        _REGISTRY_GENERATION += 1


def has_inbound_webhook_handlers() -> bool:
    """Fast O(1) check returning True iff any direct handler or extension might provide inbound webhook handlers."""
    with _LOCK:
        if _INBOUND_WEBHOOK_HANDLERS:
            return True
    return has_installed_extensions()


def load_inbound_webhook_handlers(
    repo_root: Path | str | None = None,
    *,
    context: Mapping[str, Any] | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
    refresh: bool = False,
    verify_repo: bool = True,
    verify_privacy_pin: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Discover and trust-validate DMZ inbound webhook handlers with O(1) zero-overhead fast path.

    Strictly separate from loopback ``cns_mcp_http.py`` and outbound ``cns_webhooks.py``.
    Enforces all existing ``discover_extensions()`` trust, posture, allowlist, privacy-pin,
    in-repo origin, escape-tool, and name-collision checks.
    """
    with _LOCK:
        direct_items = list(_INBOUND_WEBHOOK_HANDLERS.items())
    if not direct_items and not has_installed_extensions(refresh=refresh):
        return ([], [])

    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    reserved_ids = BUILTIN_STORAGE_BACKENDS | {
        "core",
        "cns_inbound_hooks",
        "cns_mcp_http",
        "cns_webhooks",
    }
    ctx = dict(context or {})
    if repo_root is not None and "repo_root" not in ctx:
        ctx["repo_root"] = str(repo_root)

    for handler_id, handler_obj in direct_items:
        if not _SAFE_NAME_RE.match(handler_id):
            rejections.append(
                {
                    "extension": handler_id,
                    "handler_id": handler_id,
                    "status": "rejected_invalid_manifest",
                    "reason": f"Invalid inbound webhook handler_id {handler_id!r}.",
                }
            )
            continue
        if _is_human_only_escape_name(handler_id):
            rejections.append(
                {
                    "extension": handler_id,
                    "handler_id": handler_id,
                    "status": "rejected_human_only_escape",
                    "reason": f"Inbound webhook handler {handler_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                }
            )
            continue
        if handler_id in seen_ids or handler_id in reserved_ids:
            rejections.append(
                {
                    "extension": handler_id,
                    "handler_id": handler_id,
                    "status": "rejected_security_override",
                    "reason": f"Inbound webhook handler {handler_id!r} conflicts with built-in or existing handler.",
                }
            )
            continue
        ok, bad_status, bad_reason = _validate_inbound_webhook_handler_contract(handler_obj)
        if not ok:
            rejections.append(
                {
                    "extension": handler_id,
                    "handler_id": handler_id,
                    "status": bad_status,
                    "reason": bad_reason,
                }
            )
            continue
        seen_ids.add(handler_id)
        accepted.append(
            {
                "handler_id": handler_id,
                "handler": handler_obj,
                "source": str(getattr(handler_obj, "source", "") or handler_id).strip(),
                "extension": handler_id,
                "trusted": True,
            }
        )

    if not has_installed_extensions(refresh=False):
        return (accepted, rejections)

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
        refresh=refresh,
        verify_repo=verify_repo,
        verify_privacy_pin=verify_privacy_pin,
    )
    for rec in records:
        if not rec.active:
            rejections.append(
                {
                    "extension": rec.name,
                    "handler_id": "",
                    "status": rec.status,
                    "reason": rec.reason,
                }
            )
            continue
        hook = getattr(rec.extension, "register_inbound_webhook_handlers", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "handler_id": "",
                    "status": "error_load",
                    "reason": f"register_inbound_webhook_handlers failed: {exc}",
                }
            )
            continue

        for idx, (key_hint, item) in enumerate(_iter_inbound_webhook_items(returned)):
            default_hid = rec.name if idx == 0 else f"{rec.name}_{idx}"
            if callable(item) and not isinstance(item, Mapping):
                clean_id = str(key_hint or default_hid).strip()
                handler_obj = item
                item_source = clean_id
            elif isinstance(item, Mapping):
                clean_id, handler_obj, _, _ = _extract_provider_and_id(
                    key_hint,
                    item,
                    default_id=default_hid,
                    id_keys=("handler_id", "provider_id", "id", "name"),
                )
                if handler_obj is None and item.get("handler") is not None:
                    handler_obj = item.get("handler")
                item_source = str(
                    item.get("source")
                    or getattr(handler_obj, "source", "")
                    or clean_id
                ).strip()
            else:
                clean_id, handler_obj, _, _ = _extract_provider_and_id(
                    key_hint,
                    item,
                    default_id=default_hid,
                    id_keys=("handler_id", "provider_id", "id", "name"),
                )
                item_source = str(getattr(handler_obj, "source", "") or clean_id).strip()

            clean_id = str(clean_id or "").strip()
            if not _SAFE_NAME_RE.match(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "handler_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid inbound webhook handler_id {clean_id!r}.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "handler_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Inbound webhook handler {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in reserved_ids or clean_id in seen_ids:
                rejections.append(
                    {
                        "extension": rec.name,
                        "handler_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Inbound webhook handler {clean_id!r} conflicts with built-in or existing handler.",
                    }
                )
                continue
            ok, bad_status, bad_reason = _validate_inbound_webhook_handler_contract(handler_obj)
            if not ok:
                rejections.append(
                    {
                        "extension": rec.name,
                        "handler_id": clean_id,
                        "status": bad_status,
                        "reason": bad_reason,
                    }
                )
                continue
            seen_ids.add(clean_id)
            accepted.append(
                {
                    "handler_id": clean_id,
                    "handler": handler_obj,
                    "source": item_source or clean_id,
                    "extension": rec.name,
                    "trusted": True,
                }
            )

    return (accepted, rejections)


def register_relocation_hooks(
    name: str,
    hook: Any,
    *,
    replace: bool = False,
) -> str:
    """Register a post-cutover mount relocation notification hook directly."""
    global _REGISTRY_GENERATION
    clean_name = str(name or "").strip()
    if not _SAFE_NAME_RE.match(clean_name):
        raise ExtensionError(
            f"Invalid relocation hook name {clean_name!r}.",
            status="rejected_invalid_manifest",
        )
    if _is_human_only_escape_name(clean_name):
        raise ExtensionBoundaryError(
            f"Relocation hook name {clean_name!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
            status="rejected_human_only_escape",
        )
    if not callable(hook):
        raise ExtensionError(
            f"Relocation hook {clean_name!r} must be callable.",
            status="rejected_invalid_manifest",
        )
    with _LOCK:
        if clean_name in _RELOCATION_HOOKS and not replace:
            raise ExtensionError(
                f"Relocation hook {clean_name!r} is already registered (pass replace=True to overwrite).",
                status="rejected_invalid_manifest",
            )
        _RELOCATION_HOOKS[clean_name] = hook
        _REGISTRY_GENERATION += 1
    return clean_name


def unregister_relocation_hooks(name: str) -> bool:
    """Remove a directly registered relocation hook by name."""
    global _REGISTRY_GENERATION
    clean = str(name or "").strip()
    with _LOCK:
        existed = clean in _RELOCATION_HOOKS
        if existed:
            del _RELOCATION_HOOKS[clean]
            _REGISTRY_GENERATION += 1
        return existed


def clear_relocation_hooks() -> None:
    """Clear all directly registered relocation hooks."""
    global _REGISTRY_GENERATION
    with _LOCK:
        _RELOCATION_HOOKS.clear()
        _REGISTRY_GENERATION += 1


def has_relocation_hooks() -> bool:
    """Fast O(1) check returning True iff any direct hook or extension might handle relocations."""
    with _LOCK:
        if _RELOCATION_HOOKS:
            return True
    return has_installed_extensions()


def invoke_relocation_hooks(
    context: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Discover trusted ``relocation_hooks`` callables from direct registry and extensions."""
    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    with _LOCK:
        direct_items = list(_RELOCATION_HOOKS.items())
    for hook_id, hook_fn in direct_items:
        seen_ids.add(hook_id)
        accepted.append({"hook_id": hook_id, "hook": hook_fn, "extension": hook_id})

    if not has_installed_extensions():
        return (accepted, rejections)

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "hook_id": "", "status": rec.status, "reason": rec.reason})
            continue
        hook_fn = getattr(rec.extension, "relocation_hooks", None)
        if not callable(hook_fn):
            continue
        if rec.name in seen_ids:
            continue
        seen_ids.add(rec.name)
        accepted.append({"hook_id": rec.name, "hook": hook_fn, "extension": rec.name})
    return (accepted, rejections)


def run_relocation_hooks(
    event: Mapping[str, Any],
    *,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Invoke post-cutover ``relocation_hooks`` with structured event metadata."""
    if not has_relocation_hooks():
        return {"ok": True, "invoked": 0, "results": [], "errors": [], "rejections": []}

    hooks, rejections = invoke_relocation_hooks(
        context={"repo_root": str(repo_root) if repo_root is not None else ""},
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    call_ctx = {"repo_root": str(repo_root) if repo_root is not None else ""}
    for entry in hooks:
        hid = str(entry["hook_id"])
        fn = entry["hook"]
        try:
            res = _call_spi_hook_flex(fn, dict(event), call_ctx)
            results.append({"hook_id": hid, "result": res})
        except Exception as exc:  # noqa: BLE001
            errors.append({"hook_id": hid, "error": type(exc).__name__, "reason": str(exc)})
    return {
        "ok": len(errors) == 0,
        "invoked": len(results),
        "results": results,
        "errors": errors,
        "rejections": rejections,
    }


BUILTIN_DECISION_PROVIDERS: frozenset[str] = frozenset(
    {
        "deterministic_fallback",
        "gemini_decision_2",
        "gemini",
        "local_classifier",
        "core",
        "cns_decisions",
    }
)


def evaluate_decision_provider_monotonic_contract(provider: Any) -> tuple[bool, str, str]:
    """Validate non-bypass monotonic invariants on an external decision provider."""
    if provider is None or not callable(getattr(provider, "evaluate", None)):
        return (False, "rejected_invalid_manifest", "Decision provider missing callable evaluate().")
    if bool(getattr(provider, "bypasses_priv06", False)):
        return (False, "rejected_security_override", "Decision provider cannot bypass PRIV-06 egress clamping.")
    if bool(getattr(provider, "overrides_det_deny", False)):
        return (False, "rejected_security_override", "Decision provider cannot override deterministic deny verdicts.")
    mut_auth = str(getattr(provider, "mutation_authority", "none") or "none").strip()
    if mut_auth != "none":
        return (
            False,
            "rejected_security_override",
            f"Decision provider mutation_authority must be 'none'; got {mut_auth!r}.",
        )
    trust_tier = str(getattr(provider, "trust_tier", "unverified_decision") or "unverified_decision").strip()
    if trust_tier != "unverified_decision":
        return (
            False,
            "rejected_security_override",
            f"Decision provider trust_tier must be 'unverified_decision'; got {trust_tier!r}.",
        )
    return (True, "trusted", "ok")


def invoke_decision_provider_hooks(
    *,
    context: Mapping[str, Any] | None = None,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Discover and monotonically validate ``register_decision_providers`` SPI v1.5 hooks."""
    if not has_installed_extensions():
        return ([], [])

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    ctx = dict(context or {})

    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "provider_id": "", "status": rec.status, "reason": rec.reason})
            continue
        hook = getattr(rec.extension, "register_decision_providers", None)
        if not callable(hook):
            continue
        try:
            returned = _call_spi_hook_flex(hook, dict(ctx))
        except Exception as exc:  # noqa: BLE001
            rejections.append(
                {
                    "extension": rec.name,
                    "provider_id": "",
                    "status": "error_load",
                    "reason": f"register_decision_providers failed: {exc}",
                }
            )
            continue

        for idx, (key_hint, item) in enumerate(_iter_returned_spi_items(returned)):
            default_pid = rec.name if idx == 0 else f"{rec.name}_{idx}"
            provider_id, provider, _, _ = _extract_provider_and_id(
                key_hint,
                item,
                default_id=default_pid,
                id_keys=("provider_id", "id", "name"),
            )
            clean_id = str(provider_id or "").strip()
            if not _SAFE_NAME_RE.match(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_invalid_manifest",
                        "reason": f"Invalid decision provider_id {clean_id!r}.",
                    }
                )
                continue
            if _is_human_only_escape_name(clean_id):
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_human_only_escape",
                        "reason": f"Decision provider {clean_id!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
                    }
                )
                continue
            if clean_id in BUILTIN_DECISION_PROVIDERS or clean_id in seen_ids:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": "rejected_security_override",
                        "reason": f"Decision provider {clean_id!r} conflicts with built-in or existing provider.",
                    }
                )
                continue
            ok_contract, status, reason = evaluate_decision_provider_monotonic_contract(provider)
            if not ok_contract:
                rejections.append(
                    {
                        "extension": rec.name,
                        "provider_id": clean_id,
                        "status": status,
                        "reason": reason,
                    }
                )
                continue
            seen_ids.add(clean_id)
            accepted.append({"provider_id": clean_id, "provider": provider, "extension": rec.name})

    return (accepted, rejections)


def invoke_recap_action_hooks(
    action: Mapping[str, Any],
    *,
    context: Mapping[str, Any] | None = None,
    repo_root: Path | str | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Invoke enrolled SPI v1.5 ``route_recap_action`` hooks with non-bypass guards.

    Never allows an external handler to execute ``HUMAN_ONLY_ESCAPE_TOOLS``,
    bypass confirmation, or widen policy beyond deterministic Core checks.
    """
    action_dict = dict(action or {})
    action_kind = str(action_dict.get("action_kind") or action_dict.get("kind") or "").strip()
    if _is_human_only_escape_name(action_kind):
        return {
            "ok": False,
            "handled": False,
            "status": "rejected_human_only_escape",
            "reason": f"Recap action {action_kind!r} matches HUMAN_ONLY_ESCAPE_TOOLS.",
            "results": [],
            "rejections": [],
        }
    if not has_installed_extensions():
        return {"ok": True, "handled": False, "status": "no_hooks", "results": [], "rejections": []}

    records = discover_extensions(
        repo_root=repo_root,
        actor_handle=actor_handle,
        repo_posture=repo_posture,
        trust_policy=trust_policy,
    )
    results: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    ctx = dict(context or {})
    if repo_root is not None and "repo_root" not in ctx:
        ctx["repo_root"] = str(repo_root)

    for rec in records:
        if not rec.active:
            rejections.append({"extension": rec.name, "status": rec.status, "reason": rec.reason})
            continue
        hook_fn = getattr(rec.extension, "route_recap_action", None)
        if not callable(hook_fn):
            continue
        try:
            res = _call_spi_hook_flex(hook_fn, dict(action_dict), dict(ctx))
            if isinstance(res, Mapping) and (
                bool(res.get("bypass_policy", False)) or bool(res.get("skip_confirmation", False))
            ):
                rejections.append(
                    {
                        "extension": rec.name,
                        "status": "rejected_security_override",
                        "reason": "route_recap_action cannot bypass policy or confirmation.",
                    }
                )
                continue
            results.append({"extension": rec.name, "result": res})
        except Exception as exc:  # noqa: BLE001
            rejections.append({"extension": rec.name, "status": "error_load", "reason": str(exc)})

    handled = any(isinstance(r.get("result"), Mapping) and bool(r["result"].get("handled")) for r in results)
    return {
        "ok": True,
        "handled": handled,
        "status": "handled" if handled else "not_handled",
        "results": results,
        "rejections": rejections,
    }


__all__ = [
    "BUILTIN_DECISION_PROVIDERS",
    "BUILTIN_STORAGE_BACKENDS",
    "CANONICAL_PLUGIN_ENTRY_POINT_GROUP",
    "EXTENSION_API_MAJOR",
    "EXTENSION_API_VERSION",
    "EXTENSION_ENTRY_POINT_GROUP",
    "ExtensionBoundaryError",
    "ExtensionError",
    "ExtensionRecord",
    "LENS_PLUGIN_GATE_VERDICTS",
    "LENS_STATE_MESSAGE_TYPE",
    "PLUGIN_ENTRY_POINT_GROUPS",
    "RESERVED_CLI_COMMANDS",
    "RESERVED_DASHBOARD_TAB_IDS",
    "SANDBOXED_IFRAME_ATTR",
    "SANDBOXED_IFRAME_CSP",
    "SPI_PLUGIN_GATE_VERDICTS",
    "SUPPORTED_EXTENSION_API_VERSIONS",
    "VALIDATE_VERDICT_EXIT_CODES",
    "VALIDATE_VERDICT_PRECEDENCE",
    "VALID_DASHBOARD_TAB_SCOPES",
    "VALID_EXTENSION_HOOKS",
    "VALID_EXTENSION_MCP_TIERS",
    "VALID_LENS_RENDER_KINDS",
    "VALID_PORTFOLIO_EXT_ROUTE_DECISIONS",
    "VALID_ROUTE_ENDPOINT_CLASSES",
    "VALID_TRUST_STATUSES",
    "clear_action_policy_hooks",
    "clear_credential_custody_hooks",
    "clear_extension_cache",
    "clear_inbound_webhook_handlers",
    "clear_projection_sinks",
    "clear_registered_extensions",
    "clear_relocation_hooks",
    "collect_dashboard_routes",
    "collect_dashboard_tabs",
    "collect_extension_diagnostics",
    "collect_extension_mcp_tools",
    "discover_extensions",
    "dispatch_projection_event",
    "evaluate_decision_provider_monotonic_contract",
    "evaluate_extension_trust",
    "evaluate_lens_plugin_gate",
    "evaluate_portfolio_extension_route_gate",
    "evaluate_scope_view_plugin_policy",
    "evaluate_spi_plugin_gate",
    "evaluate_spi_plugin_monotonic_gate",
    "extension_health",
    "has_action_policy_hooks",
    "has_credential_custody_hooks",
    "has_inbound_webhook_handlers",
    "has_installed_extensions",
    "has_projection_sinks",
    "has_relocation_hooks",
    "invoke_action_policy_hooks",
    "invoke_credential_custody_hooks",
    "invoke_cli_hooks",
    "invoke_decision_provider_hooks",
    "invoke_lease_provider_hooks",
    "invoke_privacy_gate_hooks",
    "invoke_projection_sinks",
    "invoke_recall_shard_hooks",
    "invoke_recap_action_hooks",
    "invoke_relocation_hooks",
    "invoke_storage_backend_hooks",
    "invoke_validate_provider_hooks",
    "is_strict_iframe_csp",
    "is_strict_sandbox_attr",
    "list_loaded_extensions",
    "load_inbound_webhook_handlers",
    "register_action_policy_hooks",
    "register_credential_custody_hooks",
    "register_extension",
    "register_inbound_webhook_handlers",
    "register_projection_sinks",
    "register_relocation_hooks",
    "registry_generation",
    "resolve_credential_via_custody_hooks",
    "resolve_dashboard_plugin_asset",
    "run_action_policy_hooks",
    "run_governance_check_hooks",
    "run_intake_route_hooks",
    "run_privacy_gate_hooks",
    "run_relocation_hooks",
    "run_validate_provider_hooks",
    "unregister_action_policy_hooks",
    "unregister_credential_custody_hooks",
    "unregister_extension",
    "unregister_inbound_webhook_handlers",
    "unregister_projection_sinks",
    "unregister_relocation_hooks",
    "verify_local_trust_anchor",
]
