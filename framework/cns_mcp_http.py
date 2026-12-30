"""Hardened loopback-only Streamable-HTTP MCP transport for EOS.

Implements a pure Python 3.9+ stdlib JSON-RPC 2.0 over HTTP server strictly
bound to loopback addresses (``127.0.0.1``, ``::1``, or ``localhost``) for
remote personal assistants behind a zero-open-port tunnel (such as
Cloudflare Tunnel + Cloudflare Access).

Security invariants:
1. ``is_loopback_bind_host`` unconditionally refuses ``0.0.0.0``, ``::``,
   LAN IPs, and non-loopback hostnames.
2. ``evaluate_mcp_http_auth_gate`` is a pure 64-state finite decision gate
   designed for exhaustive Lean 4 ``decide`` verification.
3. Bearer tokens are stored strictly as SHA-256 digests + 12-char fingerprints
   in ``0o600`` ``.eos-local/mcp_http_tokens.json`` with symlink-free ancestor
   checks and constant-time ``hmac.compare_digest`` verification. Raw tokens
   are NEVER written to disk or audit logs.
4. Per-token rolling-window rate limiting (``McpHttpRateLimiter``, default
   60 req/min) enforces HTTP ``429`` with ``Retry-After``.
5. Append-only ``0o600`` ``.eos-local/mcp_http_audit.jsonl`` records UTC
   timestamp, token fingerprint, profile, JSON-RPC method/tool name, HTTP
   status, gate decision, and latency in milliseconds.
"""

from __future__ import annotations

import collections
import hashlib
import hmac
import http.server
import inspect
import json
import math
import os
import re
import secrets
import stat
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

try:
    from _atomic import atomic_write_json
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import atomic_write_json

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config

try:
    import cns_mcp
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_mcp

try:
    from cns_version import CNS_VERSION
except ImportError:  # pragma: no cover - package-relative fallback
    from .cns_version import CNS_VERSION


VALID_MCP_HTTP_PROFILES: tuple[str, ...] = (
    "core",
    "readonly",
    "owner_readonly",
    "inbox_only",
    "primitives",
    "cloud_worker",
    "cos",
    "full",
)

_MCP_HTTP_CEILING_CHAIN: dict[str, int] = {
    "cloud_worker": 0,
    "core": 1,
    "cos": 2,
    "full": 3,
}

CLOUD_WORKER_TOKEN_GATE_DECISIONS: tuple[str, ...] = (
    "allow_cloud_worker_call",
    "deny_ttl_missing_or_exceeds_max",
    "deny_token_expired_or_revoked",
    "deny_repo_binding_mismatch",
    "deny_local_private_scope",
    "deny_human_only_escape",
    "deny_tool_not_in_cloud_allowlist",
    "deny_epic_or_card_binding_mismatch",
)

CLOUD_WORKER_DEFAULT_TTL_SECONDS: int = 14400  # 4h
CLOUD_WORKER_MIN_TTL_SECONDS: int = 60
CLOUD_WORKER_MAX_TTL_SECONDS: int = 86400  # 24h
CLOUD_WORKER_MAX_BODY_BYTES: int = 256 * 1024  # 256 KB
CLOUD_WORKER_MAX_BATCH_SIZE: int = 8
CLOUD_WORKER_RATE_LIMIT_PER_MIN: int = 30
_TERMINAL_CARD_STATUSES: frozenset[str] = frozenset({"done", "deferred", "dropped", "moved"})

VALID_MCP_HTTP_AUTH_DECISIONS: tuple[str, ...] = (
    "allow_mcp_http",
    "deny_non_loopback_bind",
    "deny_token_store_invalid",
    "deny_unauthorized_bearer",
    "deny_rate_limited_429",
    "deny_invalid_profile",
    "deny_method_not_allowed",
)

MCP_HTTP_AUTH_GATE_DECISIONS: tuple[str, ...] = VALID_MCP_HTTP_AUTH_DECISIONS

ALLOWED_MCP_HTTP_JSONRPC_METHODS: frozenset[str] = frozenset(
    {
        "initialize",
        "ping",
        "notifications/initialized",
        "tools/list",
        "tools/call",
        "resources/list",
        "resources/read",
        "prompts/list",
        "prompts/get",
    }
)

LOOPBACK_BIND_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
MCP_HTTP_PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_MCP_HTTP_PROTOCOL_VERSION: str = "2025-06-18"
MAX_MCP_HTTP_BODY_BYTES: int = 4 * 1024 * 1024
MAX_MCP_HTTP_BATCH_SIZE: int = 64
DEFAULT_RATE_LIMIT_PER_MIN: int = 60
AUTHENTICATED_WRITE_BURST_PROFILES: frozenset[str] = frozenset({"cos", "core", "full"})
DEFAULT_WRITE_BURST_MULTIPLIER: int = 3
DEFAULT_AUDIT_MAX_BYTES: int = 5 * 1024 * 1024
DEFAULT_AUDIT_BACKUPS: int = 3
DEFAULT_HTTP_REQUEST_TIMEOUT_SECONDS: float = 15.0
MCP_HTTP_TOKENS_REL_PATH: str = ".eos-local/mcp_http_tokens.json"
MCP_HTTP_AUDIT_REL_PATH: str = ".eos-local/mcp_http_audit.jsonl"

_SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SAFE_FINGERPRINT_RE = re.compile(r"^[a-f0-9]{1,32}$")
_AUDIT_LOCKS_GUARD = threading.Lock()
_AUDIT_LOCKS: dict[str, threading.Lock] = {}
_TOKEN_STORE_LOCKS_GUARD = threading.Lock()
_TOKEN_STORE_LOCKS: dict[str, threading.Lock] = {}


def _audit_lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _AUDIT_LOCKS_GUARD:
        lock = _AUDIT_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _AUDIT_LOCKS[key] = lock
        return lock


def _token_store_lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _TOKEN_STORE_LOCKS_GUARD:
        lock = _TOKEN_STORE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _TOKEN_STORE_LOCKS[key] = lock
        return lock


def evaluate_mcp_http_auth_gate(
    is_loopback_host: bool,
    token_store_valid_0600: bool,
    bearer_token_matched: bool,
    rate_limit_ok: bool,
    profile_valid: bool,
    jsonrpc_method_allowed: bool,
) -> str:
    """Pure 64-state finite gate for loopback Streamable-HTTP MCP authorization.

    Exported into Lean 4 (``CnsFormal/McpHttpAuthGateMatrix.lean``) by
    ``scripts/export_cns_tables_to_lean.py``.

    Returns ``"allow_mcp_http"`` iff ALL 6 boolean preconditions are ``True``;
    otherwise returns a deterministic fail-closed denial verdict:
      - ``"deny_non_loopback_bind"``
      - ``"deny_token_store_invalid"``
      - ``"deny_unauthorized_bearer"``
      - ``"deny_rate_limited_429"``
      - ``"deny_invalid_profile"``
      - ``"deny_method_not_allowed"``
    """
    if not bool(is_loopback_host):
        return "deny_non_loopback_bind"
    if not bool(token_store_valid_0600):
        return "deny_token_store_invalid"
    if not bool(bearer_token_matched):
        return "deny_unauthorized_bearer"
    if not bool(rate_limit_ok):
        return "deny_rate_limited_429"
    if not bool(profile_valid):
        return "deny_invalid_profile"
    if not bool(jsonrpc_method_allowed):
        return "deny_method_not_allowed"
    return "allow_mcp_http"


def evaluate_cloud_worker_token_gate(
    ttl_valid: bool,
    token_live: bool,
    repo_matched: bool,
    requests_local_private: bool,
    is_human_only_escape: bool,
    tool_allowlisted: bool,
    binding_matched: bool,
) -> str:
    """Pure 128-state finite gate for ``cloud_worker`` MCP HTTP token authorization.

    Exported into Lean 4 (``CnsFormal/CloudWorkerTokenGateMatrix.lean``) by
    ``scripts/export_cns_tables_to_lean.py``.

    ``requests_local_private=True`` unconditionally denies with
    ``"deny_local_private_scope"`` (zero unlock override per ``D-20261220-06``).
    """
    if not bool(ttl_valid):
        return "deny_ttl_missing_or_exceeds_max"
    if not bool(token_live):
        return "deny_token_expired_or_revoked"
    if not bool(repo_matched):
        return "deny_repo_binding_mismatch"
    if bool(requests_local_private):
        return "deny_local_private_scope"
    if bool(is_human_only_escape):
        return "deny_human_only_escape"
    if not bool(tool_allowlisted):
        return "deny_tool_not_in_cloud_allowlist"
    if not bool(binding_matched):
        return "deny_epic_or_card_binding_mismatch"
    return "allow_cloud_worker_call"


def profile_leq(token_profile: str, server_profile: str) -> bool:
    """Monotonic ceiling clamping for MCP HTTP bearer tokens.

    Allows ``cloud_worker <= core <= cos <= full`` and ``primitives <= full``
    while always dispatching strictly at ``token_profile`` (never widening, and
    never allowing ``primitives`` to bypass ``cos``'s ``execution_claim`` ban
    or ``core``'s 20-tool subset). Isolated profiles (``readonly``,
    ``owner_readonly``, ``inbox_only``) continue to require exact equality to
    preserve existing least-privilege boundaries.
    """
    if token_profile not in VALID_MCP_HTTP_PROFILES or server_profile not in VALID_MCP_HTTP_PROFILES:
        return False
    if token_profile == server_profile:
        return True
    if token_profile == "primitives":
        return server_profile == "full"
    if token_profile in _MCP_HTTP_CEILING_CHAIN and server_profile in _MCP_HTTP_CEILING_CHAIN:
        return _MCP_HTTP_CEILING_CHAIN[token_profile] <= _MCP_HTTP_CEILING_CHAIN[server_profile]
    return False


def is_loopback_bind_host(host: str) -> bool:
    """Return True iff ``host`` is strictly one of ``127.0.0.1``, ``::1``, or ``localhost``.

    Unconditionally refuses ``0.0.0.0``, ``::``, LAN IPs, other hostnames,
    host:port strings, and whitespace/control characters.
    """
    if not isinstance(host, str):
        return False
    raw = host.strip()
    if not raw or raw != host or any(ch.isspace() for ch in raw):
        return False
    return raw.lower() in LOOPBACK_BIND_HOSTS


def _extract_host_without_port(host_header: str) -> str | None:
    raw = str(host_header or "").strip()
    if not raw or any(ch.isspace() for ch in raw) or "@" in raw or "/" in raw:
        return None
    if raw.startswith("["):
        end_bracket = raw.find("]")
        if end_bracket == -1:
            return None
        hostname = raw[1:end_bracket]
        rest = raw[end_bracket + 1 :]
        if rest:
            if not rest.startswith(":"):
                return None
            port_str = rest[1:]
            if not port_str.isdigit() or not (1 <= int(port_str) <= 65535):
                return None
        return hostname.lower()
    if raw == "::1":
        return "::1"
    if raw.count(":") > 1:
        return None
    if ":" in raw:
        hostname, port_str = raw.split(":", 1)
        if not port_str.isdigit() or not (1 <= int(port_str) <= 65535):
            return None
        return hostname.lower()
    return raw.lower()


def is_allowed_http_host_header(
    host_header: str,
    *,
    allowed_hosts: Sequence[str] | None = None,
) -> bool:
    """Validate an incoming HTTP ``Host`` header against loopback + optional explicit allowlist."""
    hostname = _extract_host_without_port(host_header)
    if not hostname:
        return False
    if hostname in LOOPBACK_BIND_HOSTS:
        return True
    if allowed_hosts:
        normalized_extra = {
            str(h or "").strip().lower()
            for h in allowed_hosts
            if str(h or "").strip()
        }
        return hostname in normalized_extra
    return False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _repo_root_sha256(repo_root: Path | str) -> str:
    resolved = str(Path(repo_root).expanduser().resolve())
    return hashlib.sha256(resolved.encode("utf-8")).hexdigest()


def _parse_utc_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    clean = raw.strip()
    if not clean:
        return None
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(clean)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _is_token_expired(record: Mapping[str, Any], *, now_utc: datetime | None = None) -> bool:
    raw_exp = record.get("expires_at")
    if raw_exp is None:
        return False
    exp_dt = _parse_utc_iso(raw_exp)
    if exp_dt is None:
        return True
    now = now_utc if now_utc is not None else datetime.now(timezone.utc)
    return now >= exp_dt


def _validate_cloud_worker_ttl(ttl_seconds: int | None) -> int:
    if ttl_seconds is None:
        return CLOUD_WORKER_DEFAULT_TTL_SECONDS
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
        raise ValueError(
            f"cloud_worker ttl_seconds must be an integer between {CLOUD_WORKER_MIN_TTL_SECONDS} and {CLOUD_WORKER_MAX_TTL_SECONDS}"
        )
    if ttl_seconds < CLOUD_WORKER_MIN_TTL_SECONDS or ttl_seconds > CLOUD_WORKER_MAX_TTL_SECONDS:
        raise ValueError(
            f"cloud_worker ttl_seconds={ttl_seconds} out of allowed range [{CLOUD_WORKER_MIN_TTL_SECONDS}, {CLOUD_WORKER_MAX_TTL_SECONDS}]"
        )
    return int(ttl_seconds)


def _validate_binding_args(bind_epic: str | None, bind_card: str | None) -> tuple[str | None, str | None]:
    clean_epic = str(bind_epic).strip() if bind_epic is not None and str(bind_epic).strip() else None
    clean_card = str(bind_card).strip() if bind_card is not None and str(bind_card).strip() else None
    if clean_epic is not None:
        if "\x00" in clean_epic or ".." in Path(clean_epic).parts or clean_epic.startswith("/"):
            raise ValueError(f"Invalid bind_epic value: {bind_epic!r}")
    if clean_card is not None:
        if clean_epic is None:
            raise ValueError("bind_epic is required whenever bind_card is set")
        if "\x00" in clean_card or "/" in clean_card or "\\" in clean_card or ".." in clean_card:
            raise ValueError(f"Invalid bind_card value: {bind_card!r}")
    return clean_epic, clean_card


_CARD_STATUS_LINE_RE = re.compile(r"^status\s*:\s*['\"]?([A-Za-z0-9_-]+)['\"]?\s*(?:#.*)?$")


def _write_token_store_0600(
    token_path: Path,
    tokens_map: dict[str, Any],
    *,
    schema_version: int = 1,
    updated_at: str | None = None,
) -> None:
    """Single atomic 0o600 writer for ``mcp_http_tokens.json`` (keeps atomic-write ratchet minimal)."""
    payload = {
        "schema_version": int(schema_version or 1),
        "updated_at": updated_at or _utc_now_iso(),
        "tokens": tokens_map,
    }
    atomic_write_json(token_path, payload, indent=2, ensure_ascii=False, mode=0o600)
    if os.name != "nt":
        try:
            os.chmod(token_path, 0o600)
        except OSError as exc:
            import logging

            logging.getLogger(__name__).warning("chmod 0600 failed for %s: %s", token_path, exc)


def _read_card_frontmatter_status_fast(repo_root: Path, card_path: Path) -> str | None:
    """Lock-free O(1) read of YAML frontmatter ``status`` via Storage SPI."""
    try:
        cs = _storage_spi()
        try:
            import cns_storage_git as _csg  # noqa: F401,PLC0415
        except ImportError:  # pragma: no cover
            from . import cns_storage_git as _csg  # noqa: F401,PLC0415
        reg = cs.StoreRegistry.for_repo(repo_root)
        ref = reg.to_ref(card_path, repo_root=repo_root, for_write=False)
        prov = reg.get_provider(ref.mount)
        viewer = cs.ViewerContext.create(
            "cloud_worker_token_check",
            visible=frozenset({"public", "repo_private"}),
            is_static_export=False,
            multi_user=False,
        )
        raw_bytes, _truncated = prov.read_local_path_bounded(card_path, viewer=viewer, max_bytes=8192)
        chunk = raw_bytes.decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        exc_name = type(exc).__name__
        if exc_name in ("ArtifactLockedError", "ArtifactRedactedError", "ScopeViolationError"):
            return "__locked__"
        return None
    lines = chunk.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = _CARD_STATUS_LINE_RE.match(line.strip())
        if m:
            return m.group(1).strip().lower()
    return None


def _resolve_epic_dir_for_binding_fast(repo_root: Path, bind_epic: str) -> Path | None:
    """Resolve ``bind_epic`` to an on-disk epic directory without acquiring ``epic_lock``."""
    resolved_root = repo_root.expanduser().resolve()
    cand_rel = (resolved_root / bind_epic).resolve()
    if cand_rel.is_relative_to(resolved_root):
        if (cand_rel / "_cns" / "work").is_dir() or (cand_rel / "_eos" / "work").is_dir():
            return cand_rel
    if (resolved_root / "_cns" / "work").is_dir() or (resolved_root / "_eos" / "work").is_dir():
        if resolved_root.name == bind_epic or bind_epic in (".", resolved_root.name):
            return resolved_root
    target_name = Path(bind_epic.rstrip("/")).name
    _skip_walk = {".git", "_cns", "_eos", "examples", ".cns-local", ".eos-local", "node_modules", "__pycache__"}
    for parent_name in ("specs", "epics"):
        parent_dir = resolved_root / parent_name
        if not parent_dir.is_dir() or parent_dir.is_symlink():
            continue
        direct = (parent_dir / target_name).resolve()
        if direct.is_relative_to(resolved_root) and (
            (direct / "_cns" / "work").is_dir() or (direct / "_eos" / "work").is_dir()
        ):
            return direct
        # Walk nested epic layouts (e.g. specs/INCOMPLETE/IN-PROCESS/EPIC_*) up to max_depth=4.
        queue: list[tuple[Path, int]] = [(parent_dir, 0)]
        while queue:
            cur_dir, depth = queue.pop(0)
            if depth >= 4:
                continue
            try:
                children = sorted(cur_dir.iterdir(), key=lambda p: p.name)
            except OSError:
                continue
            for entry in children:
                if entry.is_symlink() or not entry.is_dir():
                    continue
                if entry.name in _skip_walk or entry.name.startswith("."):
                    continue
                if entry.name == target_name:
                    res_entry = entry.resolve()
                    if res_entry.is_relative_to(resolved_root) and (
                        (res_entry / "_cns" / "work").is_dir() or (res_entry / "_eos" / "work").is_dir()
                    ):
                        return res_entry
                if depth + 1 < 4 and not ((entry / "_cns" / "work").is_dir() or (entry / "_eos" / "work").is_dir()):
                    queue.append((entry, depth + 1))
    # Check .cns-local / internal/private streams lightly (depth <= 2)
    for base in (resolved_root, resolved_root / "internal" / "private"):
        if not base.is_dir():
            continue
        try:
            for entry in base.iterdir():
                if not entry.is_dir():
                    continue
                if entry.name == target_name and (
                    (entry / "_cns" / "work").is_dir() or (entry / "_eos" / "work").is_dir()
                ):
                    return entry.resolve()
        except OSError:
            continue
    return None


def _check_bound_card_terminal_or_missing(
    repo_root: Path | str,
    bind_epic: str,
    bind_card: str,
) -> tuple[bool, str]:
    """Return ``(should_revoke, reason)`` for a card-bound ``cloud_worker`` token."""
    resolved_root = Path(repo_root).expanduser().resolve()
    ep_dir = _resolve_epic_dir_for_binding_fast(resolved_root, bind_epic)
    if ep_dir is None:
        return (True, "bound_epic_missing")
    card_path: Path | None = None
    for state_dir in ("_cns", "_eos"):
        cand = ep_dir / state_dir / "work" / f"{bind_card}.md"
        if cand.is_file() and not cand.is_symlink():
            card_path = cand
            break
    if card_path is None:
        return (True, "bound_card_missing")
    status = _read_card_frontmatter_status_fast(resolved_root, card_path)
    if status == "__locked__":
        return (True, "bound_card_local_private_or_locked")
    if status in _TERMINAL_CARD_STATUSES:
        return (True, f"bound_card_status_{status}")
    return (False, "active")


def _lazy_revoke_token_label(token_path: Path, label: str, *, reason: str) -> None:
    """Best-effort atomic lazy revocation of a single token record."""
    lock = _token_store_lock_for(token_path)
    try:
        with lock:
            ok, parsed, _st = _read_0600_json_nofollow(token_path)
            if not ok or parsed is None:
                return
            tokens_map = dict(parsed.get("tokens") or {})
            existing = tokens_map.get(label)
            if not isinstance(existing, dict) or bool(existing.get("revoked", False)):
                return
            updated = dict(existing)
            now_iso = _utc_now_iso()
            updated["revoked"] = True
            updated["revoked_at"] = now_iso
            updated["revoked_reason"] = str(reason or "auto_revoked")[:128]
            tokens_map[label] = updated
            _write_token_store_0600(
                token_path,
                tokens_map,
                schema_version=int(parsed.get("schema_version") or 1),
                updated_at=now_iso,
            )
    except Exception as exc:  # noqa: BLE001 — fail-closed check still rejects caller even if write fails
        import logging

        logging.getLogger(__name__).warning("lazy revoke failed for token %s: %s", label, exc)


def _load_token_allowed_scopes_for_profile(
    record: Mapping[str, Any],
    profile: str,
) -> tuple[bool, list[str], str]:
    """Validate ``allowed_scopes`` enforcing strict ``cloud_worker`` rules per ``D-20261220-06``."""
    if profile == "cloud_worker":
        if "allowed_scopes" not in record or record.get("allowed_scopes") is None:
            return False, [], "cloud_worker_missing_allowed_scopes"
        try:
            scopes = _validate_allowed_scopes_value(record.get("allowed_scopes"))
        except ValueError as exc:
            return False, [], f"invalid_allowed_scopes: {exc}"
        if not scopes:
            return False, [], "cloud_worker_empty_allowed_scopes"
        if "local_private" in scopes:
            return False, [], "deny_local_private_scope"
        return True, scopes, "ok"
    return _load_token_allowed_scopes(record)


def _assert_safe_eos_local_file(
    repo_root: Path | str,
    filename: str,
    *,
    create_dir: bool = False,
) -> Path:
    """Resolve ``<repo_root>/.eos-local/<filename>`` enforcing symlink-free ancestors."""
    root_raw = Path(repo_root).expanduser()
    try:
        if os.path.islink(str(root_raw)) or root_raw.is_symlink():
            raise PermissionError(f"Refusing symlinked repository root: {root_raw}")
    except OSError as exc:
        raise PermissionError(f"Unable to inspect repository root {root_raw}: {exc}") from exc
    root = root_raw.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository root is not a directory: {root}")

    for cand_name in (".cns-local", ".eos-local"):
        cand = root / cand_name
        try:
            if os.path.islink(str(cand)) or cand.is_symlink():
                raise PermissionError(f"Refusing symlinked {cand_name} directory: {cand}")
        except OSError as exc:
            raise PermissionError(f"Unable to inspect {cand_name} directory: {exc}") from exc

    cns_local = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")

    if not cns_local.exists():
        if not create_dir:
            return cns_local / filename
        cns_local.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not cns_local.is_dir():
        raise PermissionError(f"Expected directory at {cns_local}")

    target = cns_local / filename
    try:
        if os.path.islink(str(target)) or target.is_symlink():
            raise PermissionError(f"Refusing symlinked file: {target}")
    except OSError as exc:
        raise PermissionError(f"Unable to inspect target file {target}: {exc}") from exc

    if target.exists():
        if not target.is_file():
            raise PermissionError(f"Expected regular file at {target}")
        if not target.resolve().is_relative_to(root):
            raise PermissionError(f"Target path escapes repo_root: {target}")
    return target


def _read_0600_json_nofollow(path: Path) -> tuple[bool, dict[str, Any] | None, str]:
    """Open and parse a regular JSON file with ``O_NOFOLLOW`` and strict ``0o600`` mode check."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except FileNotFoundError:
        return (False, None, "token_store_missing")
    except OSError as exc:
        return (False, None, f"token_store_unreadable: {exc}")

    fd_owned_by_fh = False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return (False, None, "token_store_not_regular_file")
        if os.name != "nt":
            mode = stat.S_IMODE(st.st_mode)
            if mode & 0o077:
                return (False, None, f"token_store_insecure_mode_0o{mode:03o}")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd_owned_by_fh = True
            raw = fh.read()
    except Exception as exc:  # noqa: BLE001
        return (False, None, f"token_store_read_error: {exc}")
    finally:
        if not fd_owned_by_fh:
            try:
                os.close(fd)
            except OSError:
                pass

    if not raw.strip():
        return (False, None, "token_store_empty")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return (False, None, "token_store_corrupt_json")

    if not isinstance(parsed, dict) or not isinstance(parsed.get("tokens"), dict):
        return (False, None, "token_store_invalid_schema")
    return (True, parsed, "ok")


def _validate_label(label: str) -> str:
    clean = str(label or "").strip()
    if not _SAFE_LABEL_RE.match(clean):
        raise ValueError(
            f"Invalid token label {label!r}; expected 1-64 characters matching [A-Za-z0-9._-]."
        )
    return clean


def _token_sha256_and_fingerprint(raw_token: str) -> tuple[str, str]:
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    return (digest, digest[:12])


def _storage_spi() -> Any:
    try:
        import cns_storage as cs  # noqa: PLC0415
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as cs  # noqa: PLC0415
    return cs


def _validate_allowed_scopes_value(raw_scopes: Any) -> list[str]:
    """Validate an explicit ``allowed_scopes`` collection against canonical ScopeId syntax."""
    if isinstance(raw_scopes, (str, bytes)) or not hasattr(raw_scopes, "__iter__"):
        raise ValueError("allowed_scopes must be a list/tuple/set of valid ScopeId strings")
    cs = _storage_spi()
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_scopes:
        if not isinstance(item, str) or not cs.is_valid_scope_id(item):
            raise ValueError(f"Invalid ScopeId in allowed_scopes: {item!r}")
        if item not in seen:
            seen.add(item)
            cleaned.append(item)
    return sorted(cleaned)


def _load_token_allowed_scopes(record: Mapping[str, Any]) -> tuple[bool, list[str], str]:
    """Load and validate ``allowed_scopes`` from a persisted token record.

    Missing or ``None`` ``allowed_scopes`` fails closed to ``["public"]``.
    Present-but-invalid values return ``(False, [], reason)``.
    """
    if "allowed_scopes" not in record or record.get("allowed_scopes") is None:
        return True, ["public"], "default_public"
    raw_val = record.get("allowed_scopes")
    try:
        return True, _validate_allowed_scopes_value(raw_val), "ok"
    except ValueError as exc:
        return False, [], f"invalid_allowed_scopes: {exc}"


def _default_token_allowed_scopes(repo_root: Path | str, profile: str) -> list[str]:
    """Return safe default ``allowed_scopes`` for newly minted MCP HTTP tokens."""
    if profile not in ("owner_readonly", "core", "cos", "full"):
        return ["public"]
    try:
        repo_cfg = cns_config.load_repo_config(repo_root=Path(repo_root).expanduser().resolve())
        if cns_config.is_multi_user_mode(repo_cfg):
            return ["public"]
    except Exception:  # noqa: BLE001 — fail closed on config error
        return ["public"]
    return ["local_private", "public", "repo_private"]


def ensure_mcp_http_token(
    repo_root: Path | str,
    *,
    label: str = "default",
    profile: str = "readonly",
    rotate: bool = False,
    allowed_scopes: Sequence[str] | frozenset[str] | set[str] | None = None,
    ttl_seconds: int | None = None,
    bind_epic: str | None = None,
    bind_card: str | None = None,
) -> dict[str, Any]:
    """Create or rotate a SHA-256 hashed MCP HTTP bearer token in ``0o600`` ``.cns-local/mcp_http_tokens.json``.

    The plaintext ``token`` is returned ONLY when a token is newly created or
    rotated; it is NEVER persisted to disk or written to audit logs.

    For ``profile == "cloud_worker"``:
      - Requires ``60 <= ttl_seconds <= 86400`` (default ``14400`` = 4h).
      - Persists UTC ``expires_at`` and ``repo_root_sha256``.
      - Requires non-empty ``allowed_scopes`` (default ``["public"]``) and
        unconditionally forbids ``"local_private"`` (zero unlock override).
      - Supports optional ``bind_epic`` / ``bind_card`` (requiring ``bind_epic``
        whenever ``bind_card`` is set).
    """
    clean_label = _validate_label(label)
    if profile not in VALID_MCP_HTTP_PROFILES:
        raise ValueError(
            f"Invalid MCP HTTP profile {profile!r}; expected one of {', '.join(VALID_MCP_HTTP_PROFILES)}"
        )
    explicit_scopes = _validate_allowed_scopes_value(allowed_scopes) if allowed_scopes is not None else None
    clean_bind_epic, clean_bind_card = _validate_binding_args(bind_epic, bind_card)
    eff_ttl: int | None = None
    if profile == "cloud_worker":
        eff_ttl = _validate_cloud_worker_ttl(ttl_seconds)
        if explicit_scopes is not None:
            if not explicit_scopes:
                raise ValueError("cloud_worker allowed_scopes must be non-empty")
            if "local_private" in explicit_scopes:
                raise ValueError(
                    "local_private scope is unconditionally forbidden for cloud_worker tokens (D-20261220-06)"
                )
    elif ttl_seconds is not None:
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds < 60:
            raise ValueError("ttl_seconds must be an integer >= 60")
        eff_ttl = int(ttl_seconds)

    token_path = _assert_safe_eos_local_file(repo_root, "mcp_http_tokens.json", create_dir=True)
    lock = _token_store_lock_for(token_path)
    with lock:
        token_path = _assert_safe_eos_local_file(repo_root, "mcp_http_tokens.json", create_dir=True)
        store: dict[str, Any] = {"schema_version": 1, "tokens": {}}
        if token_path.exists():
            ok, parsed, reason = _read_0600_json_nofollow(token_path)
            if not ok or parsed is None:
                raise PermissionError(f"Refusing invalid/insecure MCP HTTP token store ({reason}): {token_path}")
            store = parsed

        tokens_map = dict(store.get("tokens") or {})
        existing = tokens_map.get(clean_label)

        existing_expired = (
            isinstance(existing, dict)
            and profile == "cloud_worker"
            and _is_token_expired(existing)
        )
        if (
            isinstance(existing, dict)
            and not bool(existing.get("revoked", False))
            and not existing_expired
            and not rotate
        ):
            _sc_ok, existing_scopes, _sc_reason = _load_token_allowed_scopes_for_profile(
                existing, str(existing.get("profile") or profile)
            )
            return {
                "ok": True,
                "created": False,
                "rotated": False,
                "label": clean_label,
                "profile": str(existing.get("profile") or profile),
                "allowed_scopes": existing_scopes if _sc_ok else ["public"],
                "fingerprint": str(existing.get("fingerprint") or ""),
                "token": None,
                "token_path": str(token_path),
                "ttl_seconds": existing.get("ttl_seconds"),
                "expires_at": existing.get("expires_at"),
                "repo_root_sha256": existing.get("repo_root_sha256"),
                "bind_epic": existing.get("bind_epic"),
                "bind_card": existing.get("bind_card"),
            }

        raw_token = f"cns_mcp_{secrets.token_urlsafe(32)}"
        digest, fingerprint = _token_sha256_and_fingerprint(raw_token)
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        is_rotation = isinstance(existing, dict)
        if explicit_scopes is not None:
            eff_scopes = explicit_scopes
        elif is_rotation and isinstance(existing, dict):
            _sc_ok, prev_scopes, _sc_reason = _load_token_allowed_scopes_for_profile(existing, profile)
            eff_scopes = prev_scopes if _sc_ok else ["public"]
        else:
            eff_scopes = _default_token_allowed_scopes(repo_root, profile)
        if profile == "cloud_worker":
            if not eff_scopes:
                eff_scopes = ["public"]
            if "local_private" in eff_scopes:
                raise ValueError(
                    "local_private scope is unconditionally forbidden for cloud_worker tokens (D-20261220-06)"
                )
        repo_hash = _repo_root_sha256(repo_root)
        expires_at_iso: str | None = (
            (now_dt + timedelta(seconds=eff_ttl)).isoformat().replace("+00:00", "Z")
            if eff_ttl is not None
            else None
        )
        entry: dict[str, Any] = {
            "label": clean_label,
            "profile": profile,
            "allowed_scopes": eff_scopes,
            "token_sha256": digest,
            "fingerprint": fingerprint,
            "created_at": str(existing.get("created_at") or now_iso) if is_rotation else now_iso,
            "rotated_at": now_iso if is_rotation else None,
            "revoked": False,
        }
        if profile == "cloud_worker" or eff_ttl is not None:
            entry["ttl_seconds"] = eff_ttl
            entry["expires_at"] = expires_at_iso
            entry["repo_root_sha256"] = repo_hash
        if profile == "cloud_worker" or clean_bind_epic is not None or clean_bind_card is not None:
            entry["bind_epic"] = clean_bind_epic
            entry["bind_card"] = clean_bind_card
        tokens_map[clean_label] = entry
        _write_token_store_0600(token_path, tokens_map, schema_version=1, updated_at=now_iso)
        return {
            "ok": True,
            "created": not is_rotation,
            "rotated": is_rotation,
            "label": clean_label,
            "profile": profile,
            "allowed_scopes": list(eff_scopes),
            "fingerprint": fingerprint,
            "token": raw_token,
            "token_path": str(token_path),
            "ttl_seconds": eff_ttl,
            "expires_at": expires_at_iso,
            "repo_root_sha256": repo_hash if (profile == "cloud_worker" or eff_ttl is not None) else None,
            "bind_epic": clean_bind_epic,
            "bind_card": clean_bind_card,
        }


def rotate_bearer_token(
    repo_root: Path | str,
    *,
    label: str = "default",
    profile: str | None = None,
    allowed_scopes: Sequence[str] | frozenset[str] | set[str] | None = None,
    ttl_seconds: int | None = None,
    bind_epic: str | None = None,
    bind_card: str | None = None,
) -> dict[str, Any]:
    """Rotate a bearer token in ``0o600`` ``.cns-local/mcp_http_tokens.json``, preserving existing profile & scopes if omitted."""
    clean_label = _validate_label(label)
    token_path = _assert_safe_eos_local_file(repo_root, "mcp_http_tokens.json", create_dir=True)
    eff_profile = profile
    eff_scopes = allowed_scopes
    eff_ttl = ttl_seconds
    eff_bind_epic = bind_epic
    eff_bind_card = bind_card
    if token_path.exists():
        lock = _token_store_lock_for(token_path)
        with lock:
            ok, parsed, reason = _read_0600_json_nofollow(token_path)
            if not ok or parsed is None:
                raise PermissionError(f"Refusing invalid/insecure MCP HTTP token store ({reason}): {token_path}")
            rec = (parsed.get("tokens") or {}).get(clean_label)
            if isinstance(rec, dict):
                if eff_profile is None and rec.get("profile") in VALID_MCP_HTTP_PROFILES:
                    eff_profile = str(rec["profile"])
                if eff_scopes is None:
                    _sc_ok, prev_scopes, _sc_reason = _load_token_allowed_scopes_for_profile(
                        rec, str(eff_profile or rec.get("profile") or "readonly")
                    )
                    eff_scopes = prev_scopes if _sc_ok else ["public"]
                if eff_ttl is None and rec.get("ttl_seconds") is not None:
                    eff_ttl = rec.get("ttl_seconds")
                if eff_bind_epic is None and rec.get("bind_epic") is not None:
                    eff_bind_epic = str(rec.get("bind_epic"))
                if eff_bind_card is None and rec.get("bind_card") is not None:
                    eff_bind_card = str(rec.get("bind_card"))
    return ensure_mcp_http_token(
        repo_root,
        label=clean_label,
        profile=eff_profile or "readonly",
        rotate=True,
        allowed_scopes=eff_scopes,
        ttl_seconds=eff_ttl,
        bind_epic=eff_bind_epic,
        bind_card=eff_bind_card,
    )


def list_mcp_http_tokens(repo_root: Path | str) -> dict[str, Any]:
    """Return metadata-only listing of MCP HTTP tokens (ZERO plaintext token or SHA-256 digest)."""
    try:
        token_path = _assert_safe_eos_local_file(repo_root, "mcp_http_tokens.json", create_dir=False)
    except (PermissionError, FileNotFoundError, OSError) as exc:
        return {
            "ok": False,
            "token_store_valid": False,
            "reason": f"token_store_unsafe: {exc}",
            "tokens": [],
        }
    if not token_path.exists():
        return {
            "ok": True,
            "token_store_valid": False,
            "token_path": str(token_path),
            "tokens": [],
        }
    lock = _token_store_lock_for(token_path)
    with lock:
        ok, parsed, reason = _read_0600_json_nofollow(token_path)
    if not ok or parsed is None:
        return {
            "ok": False,
            "token_store_valid": False,
            "token_path": str(token_path),
            "reason": reason,
            "tokens": [],
        }
    now_utc = datetime.now(timezone.utc)
    expected_repo_hash = _repo_root_sha256(repo_root)
    rows: list[dict[str, Any]] = []
    for lbl, rec in sorted((parsed.get("tokens") or {}).items()):
        if not isinstance(rec, dict):
            continue
        prof = str(rec.get("profile") or "")
        sc_ok, scopes, _sc_reason = _load_token_allowed_scopes_for_profile(rec, prof)
        exp_raw = rec.get("expires_at")
        expired = _is_token_expired(rec, now_utc=now_utc) if exp_raw is not None else False
        rec_repo_hash = rec.get("repo_root_sha256")
        repo_matched = (
            True
            if (rec_repo_hash is None and prof != "cloud_worker")
            else (isinstance(rec_repo_hash, str) and hmac.compare_digest(rec_repo_hash, expected_repo_hash))
        )
        rows.append(
            {
                "label": str(rec.get("label") or lbl),
                "profile": prof,
                "fingerprint": str(rec.get("fingerprint") or ""),
                "allowed_scopes": list(scopes) if sc_ok else [],
                "created_at": rec.get("created_at"),
                "rotated_at": rec.get("rotated_at"),
                "revoked": bool(rec.get("revoked", False)),
                "revoked_at": rec.get("revoked_at"),
                "revoked_reason": rec.get("revoked_reason"),
                "ttl_seconds": rec.get("ttl_seconds"),
                "expires_at": exp_raw,
                "expired": bool(expired),
                "repo_matched": bool(repo_matched),
                "bind_epic": rec.get("bind_epic"),
                "bind_card": rec.get("bind_card"),
            }
        )
    return {
        "ok": True,
        "token_store_valid": True,
        "token_path": str(token_path),
        "tokens": rows,
    }


def revoke_cloud_worker_tokens_for_card(
    repo_root: Path | str,
    epic_id: str,
    card_id: str,
    *,
    reason: str = "card_released",
) -> dict[str, Any]:
    """Revoke all active ``cloud_worker`` tokens bound to ``(epic_id, card_id)``."""
    clean_epic = str(epic_id or "").strip().rstrip("/")
    clean_card = str(card_id or "").strip()
    if not clean_epic or not clean_card:
        return {"ok": True, "revoked_count": 0, "revoked_labels": []}
    target_epic_name = Path(clean_epic).name
    try:
        token_path = _assert_safe_eos_local_file(repo_root, "mcp_http_tokens.json", create_dir=False)
    except (PermissionError, FileNotFoundError, OSError):
        return {"ok": True, "revoked_count": 0, "revoked_labels": []}
    if not token_path.exists():
        return {"ok": True, "revoked_count": 0, "revoked_labels": []}
    lock = _token_store_lock_for(token_path)
    revoked_labels: list[str] = []
    with lock:
        ok, parsed, _st = _read_0600_json_nofollow(token_path)
        if not ok or parsed is None:
            return {"ok": False, "revoked_count": 0, "revoked_labels": [], "reason": _st}
        tokens_map = dict(parsed.get("tokens") or {})
        now_iso = _utc_now_iso()
        changed = False
        for lbl, rec in tokens_map.items():
            if not isinstance(rec, dict):
                continue
            if str(rec.get("profile") or "") != "cloud_worker":
                continue
            if bool(rec.get("revoked", False)):
                continue
            rec_epic = str(rec.get("bind_epic") or "").strip().rstrip("/")
            rec_card = str(rec.get("bind_card") or "").strip()
            if not rec_epic or not rec_card:
                continue
            epic_matches = (rec_epic == clean_epic) or (Path(rec_epic).name == target_epic_name)
            if epic_matches and rec_card == clean_card:
                updated = dict(rec)
                updated["revoked"] = True
                updated["revoked_at"] = now_iso
                updated["revoked_reason"] = str(reason or "card_released")[:128]
                tokens_map[lbl] = updated
                revoked_labels.append(str(rec.get("label") or lbl))
                changed = True
        if changed:
            _write_token_store_0600(
                token_path,
                tokens_map,
                schema_version=int(parsed.get("schema_version") or 1),
                updated_at=now_iso,
            )
    return {
        "ok": True,
        "revoked_count": len(revoked_labels),
        "revoked_labels": revoked_labels,
    }


def revoke_mcp_http_token(
    repo_root: Path | str,
    *,
    label: str = "default",
) -> dict[str, Any]:
    """Revoke a named bearer token entry in ``0o600`` ``.eos-local/mcp_http_tokens.json``."""
    clean_label = _validate_label(label)
    token_path = _assert_safe_eos_local_file(repo_root, "mcp_http_tokens.json", create_dir=False)
    if not token_path.exists():
        return {"ok": False, "revoked": False, "label": clean_label, "reason": "token_store_missing"}
    lock = _token_store_lock_for(token_path)
    with lock:
        ok, parsed, reason = _read_0600_json_nofollow(token_path)
        if not ok or parsed is None:
            raise PermissionError(f"Refusing invalid/insecure MCP HTTP token store ({reason}): {token_path}")
        tokens_map = dict(parsed.get("tokens") or {})
        existing = tokens_map.get(clean_label)
        if not isinstance(existing, dict):
            return {"ok": False, "revoked": False, "label": clean_label, "reason": "label_not_found"}
        updated = dict(existing)
        updated["revoked"] = True
        updated["revoked_at"] = _utc_now_iso()
        tokens_map[clean_label] = updated
        _write_token_store_0600(
            token_path,
            tokens_map,
            schema_version=int(parsed.get("schema_version") or 1),
        )
        return {
            "ok": True,
            "revoked": True,
            "label": clean_label,
            "fingerprint": str(updated.get("fingerprint") or ""),
        }


def verify_mcp_http_bearer(
    repo_root: Path | str,
    token: str,
    *,
    expected_profile: str | None = None,
) -> dict[str, Any]:
    """Verify a presented bearer token against ``0o600`` ``.eos-local/mcp_http_tokens.json`` in constant time."""
    try:
        token_path = _assert_safe_eos_local_file(repo_root, "mcp_http_tokens.json", create_dir=False)
    except (PermissionError, FileNotFoundError, OSError) as exc:
        return {
            "ok": False,
            "valid": False,
            "token_store_valid_0600": False,
            "matched": False,
            "profile_valid": False,
            "reason": f"token_store_unsafe: {exc}",
            "fingerprint": "",
            "profile": "",
            "label": "",
        }

    lock = _token_store_lock_for(token_path)
    with lock:
        if not token_path.exists():
            return {
                "ok": False,
                "valid": False,
                "token_store_valid_0600": False,
                "matched": False,
                "profile_valid": False,
                "reason": "token_store_missing",
                "fingerprint": "",
                "profile": "",
                "label": "",
            }

        store_ok, parsed, store_reason = _read_0600_json_nofollow(token_path)
    if not store_ok or parsed is None:
        return {
            "ok": False,
            "valid": False,
            "token_store_valid_0600": False,
            "matched": False,
            "profile_valid": False,
            "reason": store_reason,
            "fingerprint": "",
            "profile": "",
            "label": "",
        }

    tokens_map = parsed.get("tokens") or {}
    if not tokens_map:
        return {
            "ok": False,
            "valid": False,
            "token_store_valid_0600": False,
            "matched": False,
            "profile_valid": False,
            "reason": "token_store_empty",
            "fingerprint": "",
            "profile": "",
            "label": "",
        }

    raw_token = token if isinstance(token, str) else ""
    if not raw_token or any(ch.isspace() for ch in raw_token):
        return {
            "ok": False,
            "valid": False,
            "token_store_valid_0600": True,
            "matched": False,
            "profile_valid": False,
            "reason": "missing_or_malformed_bearer_token",
            "fingerprint": "",
            "profile": "",
            "label": "",
        }

    presented_digest, _ = _token_sha256_and_fingerprint(raw_token)
    matched_entry: dict[str, Any] | None = None
    matched_label = ""
    # Evaluate all active token records without short-circuiting to preserve constant-time scan.
    for lbl, rec in tokens_map.items():
        if not isinstance(rec, dict):
            continue
        stored_digest = str(rec.get("token_sha256") or "")
        if len(stored_digest) != 64:
            continue
        eq = hmac.compare_digest(presented_digest, stored_digest)
        if eq and not bool(rec.get("revoked", False)) and matched_entry is None:
            matched_entry = rec
            matched_label = str(rec.get("label") or lbl)

    if matched_entry is None:
        return {
            "ok": False,
            "valid": False,
            "token_store_valid_0600": True,
            "matched": False,
            "profile_valid": False,
            "reason": "unauthorized_bearer_token",
            "fingerprint": "",
            "profile": "",
            "label": "",
        }

    entry_profile = str(matched_entry.get("profile") or "")
    entry_fp = str(matched_entry.get("fingerprint") or "")
    entry_bind_epic = matched_entry.get("bind_epic")
    entry_bind_card = matched_entry.get("bind_card")
    entry_expires_at = matched_entry.get("expires_at")
    entry_ttl = matched_entry.get("ttl_seconds")
    profile_ok = entry_profile in VALID_MCP_HTTP_PROFILES
    if expected_profile is not None:
        profile_ok = profile_ok and profile_leq(entry_profile, expected_profile)

    if entry_profile == "cloud_worker":
        ttl_ok = (
            isinstance(entry_ttl, int)
            and not isinstance(entry_ttl, bool)
            and CLOUD_WORKER_MIN_TTL_SECONDS <= entry_ttl <= CLOUD_WORKER_MAX_TTL_SECONDS
        )
        exp_dt = _parse_utc_iso(entry_expires_at)
        if not ttl_ok or exp_dt is None:
            return {
                "ok": False,
                "valid": False,
                "token_store_valid_0600": True,
                "matched": False,
                "profile_valid": bool(profile_ok),
                "reason": "deny_ttl_missing_or_exceeds_max",
                "fingerprint": entry_fp,
                "profile": entry_profile,
                "label": matched_label,
            }
        if datetime.now(timezone.utc) >= exp_dt:
            _lazy_revoke_token_label(token_path, matched_label, reason="ttl_expired")
            return {
                "ok": False,
                "valid": False,
                "token_store_valid_0600": True,
                "matched": False,
                "profile_valid": bool(profile_ok),
                "reason": "deny_token_expired_or_revoked",
                "fingerprint": entry_fp,
                "profile": entry_profile,
                "label": matched_label,
            }
        stored_repo_hash = matched_entry.get("repo_root_sha256")
        if not isinstance(stored_repo_hash, str) or len(stored_repo_hash) != 64 or not hmac.compare_digest(
            stored_repo_hash, _repo_root_sha256(repo_root)
        ):
            return {
                "ok": False,
                "valid": False,
                "token_store_valid_0600": True,
                "matched": False,
                "profile_valid": bool(profile_ok),
                "reason": "deny_repo_binding_mismatch",
                "fingerprint": entry_fp,
                "profile": entry_profile,
                "label": matched_label,
            }
        if entry_bind_card and not entry_bind_epic:
            return {
                "ok": False,
                "valid": False,
                "token_store_valid_0600": True,
                "matched": False,
                "profile_valid": bool(profile_ok),
                "reason": "deny_epic_or_card_binding_mismatch",
                "fingerprint": entry_fp,
                "profile": entry_profile,
                "label": matched_label,
            }
        if entry_bind_epic and entry_bind_card:
            should_revoke, revoke_reason = _check_bound_card_terminal_or_missing(
                repo_root, str(entry_bind_epic), str(entry_bind_card)
            )
            if should_revoke:
                _lazy_revoke_token_label(token_path, matched_label, reason=revoke_reason)
                return {
                    "ok": False,
                    "valid": False,
                    "token_store_valid_0600": True,
                    "matched": False,
                    "profile_valid": bool(profile_ok),
                    "reason": "deny_token_expired_or_revoked",
                    "fingerprint": entry_fp,
                    "profile": entry_profile,
                    "label": matched_label,
                }

    scopes_ok, entry_scopes, scopes_reason = _load_token_allowed_scopes_for_profile(
        matched_entry, entry_profile
    )
    overall_ok = bool(profile_ok and scopes_ok)
    if not profile_ok:
        final_reason = "profile_mismatch_or_invalid"
    elif not scopes_ok:
        final_reason = scopes_reason
    else:
        final_reason = "ok"

    return {
        "ok": overall_ok,
        "valid": overall_ok,
        "token_store_valid_0600": True,
        "matched": True,
        "profile_valid": bool(profile_ok),
        "allowed_scopes_valid": bool(scopes_ok),
        "allowed_scopes": list(entry_scopes) if scopes_ok else [],
        "reason": final_reason,
        "fingerprint": entry_fp,
        "profile": entry_profile,
        "effective_profile": entry_profile,
        "label": matched_label,
        "ttl_seconds": entry_ttl,
        "expires_at": entry_expires_at,
        "bind_epic": entry_bind_epic,
        "bind_card": entry_bind_card,
    }


class McpHttpRateLimiter:
    """Thread-safe per-token rolling-window rate limiter (default 60 req/min)."""

    def __init__(
        self,
        max_requests: int = DEFAULT_RATE_LIMIT_PER_MIN,
        window_seconds: float = 60.0,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_requests = int(max_requests)
        self.window_seconds = max(1.0, float(window_seconds))
        self._clock = clock if clock is not None else time.monotonic
        self._lock = threading.Lock()
        self._buckets: dict[str, collections.deque[float]] = {}

    def consume(
        self,
        token_key: str,
        *,
        cost: int = 1,
        max_requests_override: int | None = None,
        burst_multiplier: int = 1,
    ) -> tuple[bool, int, int]:
        """Attempt to consume ``cost`` request slots atomically for ``token_key``.

        Returns ``(allowed, remaining, retry_after_seconds)``.
        """
        key = str(token_key or "anonymous")
        req_cost = max(1, int(cost))
        eff_burst = max(1, int(burst_multiplier))
        if max_requests_override is not None:
            eff_max = min(self.max_requests, int(max_requests_override))
        else:
            eff_max = self.max_requests * eff_burst
        if eff_max <= 0 or req_cost > eff_max:
            return (False, 0, max(1, int(math.ceil(self.window_seconds))))

        now = float(self._clock())
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                dq = collections.deque()
                self._buckets[key] = dq
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) + req_cost > eff_max:
                oldest = dq[0] if dq else now
                wait_s = max(1, int(math.ceil((oldest + self.window_seconds) - now)))
                return (False, max(0, eff_max - len(dq)), wait_s)
            for _ in range(req_cost):
                dq.append(now)
            remaining = max(0, eff_max - len(dq))
            if len(self._buckets) > 1024:
                stale = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
                for k in stale:
                    if k != key:
                        del self._buckets[k]
                if len(self._buckets) > 1024:
                    # Evict oldest-active keys first to keep memory bounded under cardinality floods
                    evict_order = sorted(
                        (k for k in self._buckets if k != key),
                        key=lambda k: self._buckets[k][-1] if self._buckets[k] else 0.0,
                    )
                    for k in evict_order[: len(self._buckets) - 1024]:
                        del self._buckets[k]
            return (True, remaining, 0)

    def remaining(self, token_key: str) -> int:
        key = str(token_key or "anonymous")
        if self.max_requests <= 0:
            return 0
        now = float(self._clock())
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._buckets.get(key)
            if not dq:
                return self.max_requests
            while dq and dq[0] <= cutoff:
                dq.popleft()
            return max(0, self.max_requests - len(dq))

    def reset(self, token_key: str | None = None) -> None:
        with self._lock:
            if token_key is None:
                self._buckets.clear()
            else:
                self._buckets.pop(str(token_key), None)


def _sanitize_fingerprint_for_audit(fingerprint: str) -> str:
    clean = str(fingerprint or "").strip().lower()
    if _SAFE_FINGERPRINT_RE.match(clean):
        return clean
    return "anonymous"


def _scrub_secret_text(value: str, secret_token: str = "") -> str:
    out = str(value or "")
    if secret_token:
        out = out.replace(secret_token, "<redacted-bearer>")
    out = re.sub(r"\b(?:cns|eos)_mcp_[A-Za-z0-9_-]{8,}\b", "<redacted-bearer>", out)
    out = re.sub(r"(?i)\b(?:bearer|token|basic)\s+[A-Za-z0-9._~+/=-]{8,}", "Bearer <redacted-bearer>", out)
    out = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}\b", "<redacted-key>", out)
    out = re.sub(r"\bre_[A-Za-z0-9_]{12,}\b", "<redacted-key>", out)
    out = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})\b", "<redacted-gh-token>", out)
    out = re.sub(r"\bAIza[0-9A-Za-z_-]{20,}\b", "<redacted-google-key>", out)
    out = re.sub(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b", "<redacted-slack-token>", out)
    out = re.sub(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b", "<redacted-jwt>", out)
    return out


def _rotate_audit_file_unlocked(
    audit_path: Path,
    *,
    max_bytes: int,
    max_backups: int,
) -> None:
    """Rotate ``mcp_http_audit.jsonl`` safely when it reaches ``max_bytes`` (preserving ``0o600``)."""
    if max_bytes <= 0 or max_backups <= 0 or not audit_path.exists():
        return
    if audit_path.is_symlink():
        raise PermissionError(f"Refusing symlinked audit log: {audit_path}")
    try:
        size = audit_path.stat().st_size
    except OSError:
        return
    if size < max_bytes:
        return

    for idx in range(max_backups, 0, -1):
        src = audit_path if idx == 1 else audit_path.with_name(f"{audit_path.name}.{idx - 1}")
        dst = audit_path.with_name(f"{audit_path.name}.{idx}")
        if src.is_symlink() or dst.is_symlink():
            raise PermissionError(f"Refusing symlinked rotated audit file: {src} -> {dst}")
        if src.is_file():
            os.replace(src, dst)
            if os.name != "nt":
                try:
                    os.chmod(dst, 0o600)
                except OSError:
                    pass


def append_mcp_http_audit(
    repo_root: Path | str,
    *,
    token_fingerprint: str,
    profile: str,
    method: str,
    tool_name: str | None = None,
    status_code: int,
    latency_ms: float,
    decision: str = "",
    raw_secret_to_scrub: str = "",
    max_bytes: int = DEFAULT_AUDIT_MAX_BYTES,
    max_backups: int = DEFAULT_AUDIT_BACKUPS,
) -> Path:
    """Append one JSONL audit event to ``0o600`` ``.eos-local/mcp_http_audit.jsonl`` with automatic rotation."""
    audit_path = _assert_safe_eos_local_file(repo_root, "mcp_http_audit.jsonl", create_dir=True)
    record = {
        "timestamp": _utc_now_iso(),
        "token_fingerprint": _sanitize_fingerprint_for_audit(token_fingerprint),
        "profile": _scrub_secret_text(str(profile or ""), raw_secret_to_scrub)[:64],
        "method": _scrub_secret_text(str(method or ""), raw_secret_to_scrub)[:128],
        "tool_name": _scrub_secret_text(str(tool_name or ""), raw_secret_to_scrub)[:128] if tool_name else "",
        "status_code": int(status_code),
        "latency_ms": round(max(0.0, float(latency_ms)), 3),
        "decision": _scrub_secret_text(str(decision or ""), raw_secret_to_scrub)[:64],
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"
    line_bytes = line.encode("utf-8")

    lock = _audit_lock_for(audit_path)
    with lock:
        audit_path = _assert_safe_eos_local_file(repo_root, "mcp_http_audit.jsonl", create_dir=True)
        _rotate_audit_file_unlocked(audit_path, max_bytes=int(max_bytes), max_backups=int(max_backups))
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(audit_path), flags, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise PermissionError(f"Audit log is not a regular file: {audit_path}")
            if os.name != "nt" and (stat.S_IMODE(st.st_mode) & 0o077):
                os.fchmod(fd, 0o600)
            written = 0
            while written < len(line_bytes):
                written += os.write(fd, line_bytes[written:])
        finally:
            os.close(fd)
    return audit_path


def _extract_bearer_from_header(auth_header: str) -> str:
    raw = str(auth_header or "").strip()
    if not raw:
        return ""
    parts = raw.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1]


class McpHttpSessionStore:
    """Thread-safe bounded store mapping ``Mcp-Session-Id`` to token fingerprint, profile, allowed_scopes & protocol version."""

    def __init__(
        self,
        *,
        max_sessions: int = 256,
        ttl_seconds: float = 86400.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_sessions = max(1, int(max_sessions))
        self.ttl_seconds = max(60.0, float(ttl_seconds))
        self._clock = clock if clock is not None else time.monotonic
        self._lock = threading.Lock()
        self._sessions: dict[str, dict[str, Any]] = {}

    def create(
        self,
        *,
        token_fingerprint: str,
        profile: str,
        protocol_version: str = DEFAULT_MCP_HTTP_PROTOCOL_VERSION,
        allowed_scopes: Sequence[str] | frozenset[str] | set[str] | None = None,
    ) -> str:
        sid = secrets.token_urlsafe(24)
        now = float(self._clock())
        bound_scopes = (
            frozenset(_validate_allowed_scopes_value(allowed_scopes))
            if allowed_scopes is not None
            else frozenset({"public"})
        )
        with self._lock:
            self._prune_unlocked(now)
            if len(self._sessions) >= self.max_sessions:
                oldest_sid = min(self._sessions, key=lambda k: self._sessions[k]["last_seen"])
                self._sessions.pop(oldest_sid, None)
            self._sessions[sid] = {
                "session_id": sid,
                "token_fingerprint": str(token_fingerprint or "anonymous"),
                "profile": str(profile),
                "allowed_scopes": bound_scopes,
                "protocol_version": str(protocol_version),
                "created_at": now,
                "last_seen": now,
            }
        return sid

    def validate(
        self,
        session_id: str,
        *,
        token_fingerprint: str,
        profile: str,
        current_allowed_scopes: Sequence[str] | frozenset[str] | set[str] | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        """Return ``(status, record)`` where status is ``ok``, ``missing``, ``forbidden``, or ``invalid``.

        Fails closed with ``forbidden`` if the token fingerprint, profile, or live
        ``allowed_scopes`` narrowed relative to the session's bound scopes.
        """
        clean_sid = str(session_id or "").strip()
        if not clean_sid or len(clean_sid) > 128 or any(ch.isspace() for ch in clean_sid):
            return ("invalid", None)
        live_scopes: frozenset[str] | None = None
        if current_allowed_scopes is not None:
            try:
                live_scopes = frozenset(_validate_allowed_scopes_value(current_allowed_scopes))
            except ValueError:
                return ("forbidden", None)
        now = float(self._clock())
        with self._lock:
            self._prune_unlocked(now)
            rec = self._sessions.get(clean_sid)
            if rec is None:
                return ("missing", None)
            if rec["token_fingerprint"] != str(token_fingerprint or "anonymous") or rec["profile"] != str(profile):
                return ("forbidden", None)
            bound_scopes = frozenset(rec.get("allowed_scopes") or frozenset({"public"}))
            if live_scopes is not None and not bound_scopes.issubset(live_scopes):
                return ("forbidden", None)
            rec["last_seen"] = now
            return ("ok", dict(rec))

    def delete(
        self,
        session_id: str,
        *,
        token_fingerprint: str,
        profile: str,
        current_allowed_scopes: Sequence[str] | frozenset[str] | set[str] | None = None,
    ) -> str:
        status, _rec = self.validate(
            session_id,
            token_fingerprint=token_fingerprint,
            profile=profile,
            current_allowed_scopes=current_allowed_scopes,
        )
        if status != "ok":
            return status
        with self._lock:
            self._sessions.pop(str(session_id).strip(), None)
        return "deleted"

    def _prune_unlocked(self, now: float) -> None:
        cutoff = now - self.ttl_seconds
        expired = [k for k, v in self._sessions.items() if v["last_seen"] <= cutoff]
        for k in expired:
            del self._sessions[k]


def _build_mcp_server_for_profile(
    repo_root: Path | str,
    *,
    profile: str,
    agent: str = "mcp-http",
    caller_identity: str | None = None,
    caller_label: str | None = None,
    allowed_scopes: Sequence[str] | frozenset[str] | set[str] | None = None,
    bind_epic: str | None = None,
    bind_card: str | None = None,
    is_http: bool = True,
) -> Any:
    """Instantiate canonical ``cns_mcp.CnsMcpServer`` for any validated MCP HTTP profile."""
    if profile not in VALID_MCP_HTTP_PROFILES:
        raise ValueError(
            f"Invalid MCP HTTP profile {profile!r}; expected one of {', '.join(VALID_MCP_HTTP_PROFILES)}"
        )
    if profile not in cns_mcp.VALID_MCP_PROFILES:
        raise ValueError(f"Unsupported MCP profile {profile!r}")
    server_cls = getattr(cns_mcp, "CnsMcpServer", cns_mcp.EosMcpServer)
    return server_cls(
        repo_root,
        profile=profile,
        agent=agent,
        caller_identity=caller_identity,
        caller_label=caller_label,
        allowed_scopes=allowed_scopes,
        bind_epic=bind_epic,
        bind_card=bind_card,
        is_http=is_http,
    )


def _negotiate_initialize_protocol(
    req_payload: Mapping[str, Any],
    resp_payload: dict[str, Any] | None,
    *,
    header_protocol_version: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    params = req_payload.get("params") if isinstance(req_payload.get("params"), Mapping) else {}
    req_ver = str((params or {}).get("protocolVersion") or header_protocol_version or "").strip()
    negotiated = req_ver if req_ver in MCP_HTTP_PROTOCOL_VERSIONS else DEFAULT_MCP_HTTP_PROTOCOL_VERSION
    if isinstance(resp_payload, dict) and isinstance(resp_payload.get("result"), dict):
        resp_payload["result"]["protocolVersion"] = negotiated
    return resp_payload, negotiated


def dispatch_mcp_jsonrpc(
    repo_root: Path | str,
    payload: dict[str, Any],
    *,
    profile: str = "readonly",
    agent: str = "mcp-http",
    protocol_version_hint: str | None = None,
    caller_identity: str | None = None,
    caller_label: str | None = None,
    allowed_scopes: Sequence[str] | frozenset[str] | set[str] | None = None,
    bind_epic: str | None = None,
    bind_card: str | None = None,
    is_http: bool = True,
) -> dict[str, Any] | None:
    """Dispatch one parsed JSON-RPC 2.0 request to canonical ``cns_mcp.CnsMcpServer``."""
    server = _build_mcp_server_for_profile(
        repo_root,
        profile=profile,
        agent=agent,
        caller_identity=caller_identity,
        caller_label=caller_label,
        allowed_scopes=allowed_scopes,
        bind_epic=bind_epic,
        bind_card=bind_card,
        is_http=is_http,
    )
    with cns_config.bind_repo_root(repo_root):
        resp = server.handle_message(payload)
    if str(payload.get("method") or "") == "initialize":
        resp, _ver = _negotiate_initialize_protocol(
            payload,
            resp,
            header_protocol_version=protocol_version_hint,
        )
    return resp


def _invoke_handler_fn(
    handler_fn: Callable[..., Any] | None,
    repo_root: Path | str,
    payload: dict[str, Any],
    *,
    profile: str,
    agent: str,
) -> dict[str, Any] | None:
    if handler_fn is None:
        return dispatch_mcp_jsonrpc(repo_root, payload, profile=profile, agent=agent)
    try:
        sig = inspect.signature(handler_fn)
        params = sig.parameters
        if "profile" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return handler_fn(payload, profile=profile)
        positional = [
            p
            for p in params.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        if len(positional) >= 2:
            return handler_fn(payload, profile)
        return handler_fn(payload)
    except (TypeError, ValueError):
        return handler_fn(payload)


def _json_response_result(
    *,
    status_code: int,
    body: dict[str, Any] | list[dict[str, Any]] | None,
    decision: str,
    token_fingerprint: str,
    profile: str,
    method: str,
    tool_name: str,
    latency_ms: float,
    extra_headers: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    headers: dict[str, str] = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    }
    if extra_headers:
        headers.update(extra_headers)
    if body is None:
        raw_bytes = b""
    else:
        headers["Content-Type"] = "application/json; charset=utf-8"
        raw_bytes = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
    return {
        "ok": status_code in (200, 202),
        "status_code": status_code,
        "headers": headers,
        "body": body,
        "body_bytes": raw_bytes,
        "decision": decision,
        "token_fingerprint": token_fingerprint,
        "profile": profile,
        "method": method,
        "tool_name": tool_name,
        "latency_ms": latency_ms,
    }


def _safe_audit_log(
    repo_root: Path | str,
    *,
    audit: bool,
    token_fingerprint: str,
    profile: str,
    method: str,
    tool_name: str,
    status_code: int,
    latency_ms: float,
    decision: str,
    raw_secret_to_scrub: str,
) -> None:
    if not audit:
        return
    try:
        append_mcp_http_audit(
            repo_root,
            token_fingerprint=token_fingerprint,
            profile=profile,
            method=method,
            tool_name=tool_name,
            status_code=status_code,
            latency_ms=latency_ms,
            decision=decision,
            raw_secret_to_scrub=raw_secret_to_scrub,
        )
    except (PermissionError, OSError, ValueError):
        pass


def _dispatch_single_rpc_item(
    repo_root: Path | str,
    item: Any,
    *,
    profile: str,
    agent: str,
    handler_fn: Callable[..., Any] | None,
    protocol_version_header: str | None,
    raw_bearer: str,
    caller_identity: str | None = None,
    caller_label: str | None = None,
    allowed_scopes: Sequence[str] | frozenset[str] | set[str] | None = None,
    bind_epic: str | None = None,
    bind_card: str | None = None,
) -> tuple[int, dict[str, Any] | None, str, str, str]:
    """Validate and dispatch one JSON-RPC 2.0 dict item, returning ``(http_status, resp_obj, rpc_method, tool_name, decision)``."""
    if not isinstance(item, dict):
        return (
            400,
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 Request object."}},
            "invalid_request",
            "",
            "deny_invalid_jsonrpc",
        )
    has_id = "id" in item
    req_id = item.get("id")
    if item.get("jsonrpc") != "2.0" or not isinstance(item.get("method"), str) or not str(item.get("method") or "").strip():
        return (
            400,
            {
                "jsonrpc": "2.0",
                "id": req_id if has_id else None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 Request: expected jsonrpc='2.0' and string method."},
            },
            str(item.get("method") or "invalid_request"),
            "",
            "deny_invalid_jsonrpc",
        )

    rpc_method = str(item.get("method") or "")
    params = item.get("params")
    tool_name = str(params.get("name") or "") if rpc_method == "tools/call" and isinstance(params, dict) else ""

    method_allowed = (
        rpc_method in ALLOWED_MCP_HTTP_JSONRPC_METHODS
        or (not has_id and rpc_method.startswith("notifications/"))
    )
    decision = evaluate_mcp_http_auth_gate(True, True, True, True, True, method_allowed)
    if decision != "allow_mcp_http":
        return (
            405,
            {
                "jsonrpc": "2.0",
                "id": req_id if has_id else None,
                "error": {"code": -32601, "message": f"Method not allowed: {rpc_method!r}"},
            },
            rpc_method,
            tool_name,
            decision,
        )

    try:
        if handler_fn is None:
            rpc_resp = dispatch_mcp_jsonrpc(
                repo_root,
                item,
                profile=profile,
                agent=agent,
                protocol_version_hint=protocol_version_header,
                caller_identity=caller_identity,
                caller_label=caller_label,
                allowed_scopes=allowed_scopes,
                bind_epic=bind_epic,
                bind_card=bind_card,
                is_http=True,
            )
        else:
            rpc_resp = _invoke_handler_fn(
                handler_fn,
                repo_root,
                item,
                profile=profile,
                agent=agent,
            )
            if rpc_method == "initialize" and isinstance(rpc_resp, dict):
                rpc_resp, _ = _negotiate_initialize_protocol(
                    item,
                    rpc_resp,
                    header_protocol_version=protocol_version_header,
                )
    except Exception as exc:  # noqa: BLE001
        safe_msg = _scrub_secret_text(str(exc), raw_bearer)
        return (
            500,
            {
                "jsonrpc": "2.0",
                "id": req_id if has_id else None,
                "error": {"code": -32603, "message": f"Internal error: {safe_msg}"},
            },
            rpc_method,
            tool_name,
            "internal_error",
        )

    return (202 if rpc_resp is None else 200, rpc_resp, rpc_method, tool_name, decision)


def process_mcp_http_request(
    repo_root: Path | str,
    *,
    host: str = "127.0.0.1",
    host_header: str | None = None,
    auth_header: str = "",
    body_bytes: bytes = b"",
    profile: str = "readonly",
    rate_limiter: McpHttpRateLimiter | None = None,
    handler_fn: Callable[..., Any] | None = None,
    allowed_hosts: Sequence[str] | None = None,
    agent: str = "mcp-http",
    audit: bool = True,
    session_store: McpHttpSessionStore | None = None,
    session_id_header: str | None = None,
    protocol_version_header: str | None = None,
    write_burst_multiplier: int = DEFAULT_WRITE_BURST_MULTIPLIER,
) -> dict[str, Any]:
    """Process one Streamable-HTTP ``POST /mcp`` request (single or JSON-RPC batch) deterministically."""
    t0 = time.monotonic()
    raw_bearer = _extract_bearer_from_header(auth_header)
    bind_ok = is_loopback_bind_host(host)
    header_ok = True if host_header is None else is_allowed_http_host_header(host_header, allowed_hosts=allowed_hosts)
    is_loopback_ok = bind_ok and header_ok

    if not is_loopback_ok:
        decision = evaluate_mcp_http_auth_gate(False, False, False, False, False, False)
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint="anonymous",
            profile=profile,
            method="http:POST",
            tool_name="",
            status_code=403,
            latency_ms=latency_ms,
            decision=decision,
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=403,
            body={"error": decision, "message": "Non-loopback bind or Host header refused."},
            decision=decision,
            token_fingerprint="",
            profile=profile,
            method="http:POST",
            tool_name="",
            latency_ms=latency_ms,
        )

    bearer_info = verify_mcp_http_bearer(repo_root, raw_bearer, expected_profile=profile)
    token_store_ok = bool(bearer_info.get("token_store_valid_0600"))
    bearer_matched = bool(bearer_info.get("matched"))
    fp = str(bearer_info.get("fingerprint") or "")
    token_label = str(bearer_info.get("label") or "").strip()
    caller_identity = f"mcp-token:{fp}" if fp else None
    caller_label = token_label or None
    effective_profile = str(bearer_info.get("effective_profile") or bearer_info.get("profile") or profile)
    if effective_profile not in VALID_MCP_HTTP_PROFILES:
        effective_profile = profile
    profile_ok = bool(bearer_info.get("profile_valid")) and (profile in VALID_MCP_HTTP_PROFILES)
    scopes_ok = bool(bearer_info.get("allowed_scopes_valid", True))
    bearer_allowed_scopes: tuple[str, ...] = tuple(bearer_info.get("allowed_scopes") or ())
    bearer_bind_epic = str(bearer_info.get("bind_epic") or "").strip() or None
    bearer_bind_card = str(bearer_info.get("bind_card") or "").strip() or None
    eff_max_body = CLOUD_WORKER_MAX_BODY_BYTES if effective_profile == "cloud_worker" else MAX_MCP_HTTP_BODY_BYTES
    eff_max_batch = CLOUD_WORKER_MAX_BATCH_SIZE if effective_profile == "cloud_worker" else MAX_MCP_HTTP_BATCH_SIZE
    eff_rate_override = CLOUD_WORKER_RATE_LIMIT_PER_MIN if effective_profile == "cloud_worker" else None
    eff_burst_multiplier = (
        max(1, int(write_burst_multiplier))
        if effective_profile in AUTHENTICATED_WRITE_BURST_PROFILES and eff_rate_override is None
        else 1
    )

    if not token_store_ok or not bearer_matched:
        decision = evaluate_mcp_http_auth_gate(True, token_store_ok, bearer_matched, True, profile_ok, True)
        err_reason = str(bearer_info.get("reason") or "")
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint=fp or "anonymous",
            profile=effective_profile,
            method="http:POST",
            tool_name="",
            status_code=401,
            latency_ms=latency_ms,
            decision=err_reason if err_reason.startswith("deny_") else decision,
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=401,
            body={"error": decision, "reason": err_reason or decision, "message": "Unauthorized: valid 0o600 MCP bearer token required."},
            decision=decision,
            token_fingerprint=fp,
            profile=effective_profile,
            method="http:POST",
            tool_name="",
            latency_ms=latency_ms,
            extra_headers={"WWW-Authenticate": 'Bearer realm="cns-mcp"'},
        )

    if not profile_ok:
        decision = evaluate_mcp_http_auth_gate(True, True, True, True, False, True)
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint=fp,
            profile=profile,
            method="http:POST",
            tool_name="",
            status_code=403,
            latency_ms=latency_ms,
            decision=decision,
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=403,
            body={"error": decision, "message": f"Invalid or mismatched MCP profile {profile!r}."},
            decision=decision,
            token_fingerprint=fp,
            profile=profile,
            method="http:POST",
            tool_name="",
            latency_ms=latency_ms,
        )

    if not scopes_ok:
        scopes_decision = (
            "deny_local_private_scope"
            if str(bearer_info.get("reason") or "") == "deny_local_private_scope"
            else "deny_invalid_allowed_scopes"
        )
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint=fp,
            profile=effective_profile,
            method="http:POST",
            tool_name="",
            status_code=403,
            latency_ms=latency_ms,
            decision=scopes_decision,
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=403,
            body={
                "error": "invalid_allowed_scopes" if scopes_decision != "deny_local_private_scope" else "deny_local_private_scope",
                "message": "Token record contains forbidden or invalid allowed_scopes.",
            },
            decision=scopes_decision,
            token_fingerprint=fp,
            profile=effective_profile,
            method="http:POST",
            tool_name="",
            latency_ms=latency_ms,
        )

    clean_proto_hdr = str(protocol_version_header or "").strip() or None
    if clean_proto_hdr is not None and clean_proto_hdr not in MCP_HTTP_PROTOCOL_VERSIONS:
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint=fp,
            profile=profile,
            method="http:POST",
            tool_name="",
            status_code=400,
            latency_ms=latency_ms,
            decision="deny_unsupported_protocol_version",
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=400,
            body={
                "error": "unsupported_protocol_version",
                "message": f"Unsupported MCP-Protocol-Version {clean_proto_hdr!r}; supported: {', '.join(MCP_HTTP_PROTOCOL_VERSIONS)}",
            },
            decision="deny_unsupported_protocol_version",
            token_fingerprint=fp,
            profile=profile,
            method="http:POST",
            tool_name="",
            latency_ms=latency_ms,
        )

    clean_sid = str(session_id_header or "").strip() or None
    active_session_rec: dict[str, Any] | None = None
    if clean_sid is not None and session_store is not None:
        sid_status, sid_rec = session_store.validate(
            clean_sid,
            token_fingerprint=fp,
            profile=effective_profile,
            current_allowed_scopes=bearer_allowed_scopes,
        )
        if sid_status in ("missing", "invalid"):
            latency_ms = (time.monotonic() - t0) * 1000.0
            _safe_audit_log(
                repo_root,
                audit=audit,
                token_fingerprint=fp,
                profile=profile,
                method="http:POST",
                tool_name="",
                status_code=404 if sid_status == "missing" else 400,
                latency_ms=latency_ms,
                decision=f"deny_session_{sid_status}",
                raw_secret_to_scrub=raw_bearer,
            )
            return _json_response_result(
                status_code=404 if sid_status == "missing" else 400,
                body={"error": f"session_{sid_status}", "message": "Unknown or invalid Mcp-Session-Id."},
                decision=f"deny_session_{sid_status}",
                token_fingerprint=fp,
                profile=profile,
                method="http:POST",
                tool_name="",
                latency_ms=latency_ms,
            )
        if sid_status == "forbidden":
            latency_ms = (time.monotonic() - t0) * 1000.0
            _safe_audit_log(
                repo_root,
                audit=audit,
                token_fingerprint=fp,
                profile=profile,
                method="http:POST",
                tool_name="",
                status_code=403,
                latency_ms=latency_ms,
                decision="deny_session_forbidden",
                raw_secret_to_scrub=raw_bearer,
            )
            return _json_response_result(
                status_code=403,
                body={"error": "session_forbidden", "message": "Mcp-Session-Id belongs to a different token, profile, or narrowed allowed_scopes."},
                decision="deny_session_forbidden",
                token_fingerprint=fp,
                profile=profile,
                method="http:POST",
                tool_name="",
                latency_ms=latency_ms,
            )
        active_session_rec = sid_rec

    if len(body_bytes) > eff_max_body:
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint=fp,
            profile=effective_profile,
            method="http:POST",
            tool_name="",
            status_code=413,
            latency_ms=latency_ms,
            decision="deny_payload_too_large",
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=413,
            body={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": f"Request body exceeds {eff_max_body} bytes."},
            },
            decision="deny_payload_too_large",
            token_fingerprint=fp,
            profile=effective_profile,
            method="http:POST",
            tool_name="",
            latency_ms=latency_ms,
        )

    try:
        text = body_bytes.decode("utf-8")
        parsed = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint=fp,
            profile=profile,
            method="parse_error",
            tool_name="",
            status_code=400,
            latency_ms=latency_ms,
            decision="deny_parse_error",
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=400,
            body={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
            decision="deny_parse_error",
            token_fingerprint=fp,
            profile=profile,
            method="parse_error",
            tool_name="",
            latency_ms=latency_ms,
        )

    if isinstance(parsed, list):
        if not parsed:
            latency_ms = (time.monotonic() - t0) * 1000.0
            _safe_audit_log(
                repo_root,
                audit=audit,
                token_fingerprint=fp,
                profile=profile,
                method="batch_empty",
                tool_name="",
                status_code=400,
                latency_ms=latency_ms,
                decision="deny_invalid_jsonrpc",
                raw_secret_to_scrub=raw_bearer,
            )
            return _json_response_result(
                status_code=400,
                body={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "JSON-RPC 2.0 batch must not be empty."}},
                decision="deny_invalid_jsonrpc",
                token_fingerprint=fp,
                profile=profile,
                method="batch_empty",
                tool_name="",
                latency_ms=latency_ms,
            )
        if len(parsed) > eff_max_batch:
            latency_ms = (time.monotonic() - t0) * 1000.0
            _safe_audit_log(
                repo_root,
                audit=audit,
                token_fingerprint=fp,
                profile=effective_profile,
                method="batch_too_large",
                tool_name="",
                status_code=400,
                latency_ms=latency_ms,
                decision="deny_batch_too_large",
                raw_secret_to_scrub=raw_bearer,
            )
            return _json_response_result(
                status_code=400,
                body={
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": f"Batch size exceeds maximum of {eff_max_batch} requests."},
                },
                decision="deny_batch_too_large",
                token_fingerprint=fp,
                profile=effective_profile,
                method="batch_too_large",
                tool_name="",
                latency_ms=latency_ms,
            )

        if rate_limiter is not None:
            rate_ok, _rem, retry_after = rate_limiter.consume(
                fp or "default",
                cost=len(parsed),
                max_requests_override=eff_rate_override,
                burst_multiplier=eff_burst_multiplier,
            )
            if not rate_ok:
                decision = evaluate_mcp_http_auth_gate(True, True, True, False, profile_ok, True)
                latency_ms = (time.monotonic() - t0) * 1000.0
                _safe_audit_log(
                    repo_root,
                    audit=audit,
                    token_fingerprint=fp,
                    profile=effective_profile,
                    method="http:batch",
                    tool_name="",
                    status_code=429,
                    latency_ms=latency_ms,
                    decision=decision,
                    raw_secret_to_scrub=raw_bearer,
                )
                return _json_response_result(
                    status_code=429,
                    body={"error": decision, "message": "Rate limit exceeded.", "retry_after_seconds": retry_after},
                    decision=decision,
                    token_fingerprint=fp,
                    profile=effective_profile,
                    method="http:batch",
                    tool_name="",
                    latency_ms=latency_ms,
                    extra_headers={"Retry-After": str(max(1, int(retry_after)))},
                )

        batch_responses: list[dict[str, Any]] = []
        resp_headers: dict[str, str] = {}
        eff_proto = clean_proto_hdr or (active_session_rec["protocol_version"] if active_session_rec else DEFAULT_MCP_HTTP_PROTOCOL_VERSION)
        for sub_item in parsed:
            sub_status, sub_resp, sub_method, _sub_tool, _sub_dec = _dispatch_single_rpc_item(
                repo_root,
                sub_item,
                profile=effective_profile,
                agent=agent,
                handler_fn=handler_fn,
                protocol_version_header=eff_proto,
                raw_bearer=raw_bearer,
                caller_identity=caller_identity,
                caller_label=caller_label,
                allowed_scopes=bearer_allowed_scopes,
                bind_epic=bearer_bind_epic,
                bind_card=bearer_bind_card,
            )
            if sub_method == "initialize" and sub_status == 200 and isinstance(sub_resp, dict):
                neg_ver = str(((sub_resp.get("result") or {}).get("protocolVersion")) or eff_proto)
                resp_headers["MCP-Protocol-Version"] = neg_ver
                if session_store is not None:
                    new_sid = session_store.create(
                        token_fingerprint=fp,
                        profile=effective_profile,
                        protocol_version=neg_ver,
                        allowed_scopes=bearer_allowed_scopes,
                    )
                    resp_headers["Mcp-Session-Id"] = new_sid
            if sub_resp is not None:
                batch_responses.append(sub_resp)
        if clean_sid and "Mcp-Session-Id" not in resp_headers:
            resp_headers["Mcp-Session-Id"] = clean_sid
        if active_session_rec and "MCP-Protocol-Version" not in resp_headers:
            resp_headers["MCP-Protocol-Version"] = str(active_session_rec.get("protocol_version") or eff_proto)
        elif clean_proto_hdr and "MCP-Protocol-Version" not in resp_headers:
            resp_headers["MCP-Protocol-Version"] = clean_proto_hdr

        final_status = 202 if not batch_responses else 200
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint=fp,
            profile=profile,
            method=f"batch:{len(parsed)}",
            tool_name="",
            status_code=final_status,
            latency_ms=latency_ms,
            decision="allow_mcp_http",
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=final_status,
            body=batch_responses if batch_responses else None,
            decision="allow_mcp_http",
            token_fingerprint=fp,
            profile=profile,
            method=f"batch:{len(parsed)}",
            tool_name="",
            latency_ms=latency_ms,
            extra_headers=resp_headers,
        )

    if not isinstance(parsed, dict):
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint=fp,
            profile=profile,
            method="invalid_request",
            tool_name="",
            status_code=400,
            latency_ms=latency_ms,
            decision="deny_invalid_jsonrpc",
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=400,
            body={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 Request object."}},
            decision="deny_invalid_jsonrpc",
            token_fingerprint=fp,
            profile=profile,
            method="invalid_request",
            tool_name="",
            latency_ms=latency_ms,
        )

    rate_ok = True
    retry_after = 0
    if rate_limiter is not None:
        rate_ok, _rem, retry_after = rate_limiter.consume(
            fp or "default",
            cost=1,
            max_requests_override=eff_rate_override,
            burst_multiplier=eff_burst_multiplier,
        )

    if not rate_ok:
        decision = evaluate_mcp_http_auth_gate(True, True, True, False, profile_ok, True)
        latency_ms = (time.monotonic() - t0) * 1000.0
        _safe_audit_log(
            repo_root,
            audit=audit,
            token_fingerprint=fp,
            profile=effective_profile,
            method="http:POST",
            tool_name="",
            status_code=429,
            latency_ms=latency_ms,
            decision=decision,
            raw_secret_to_scrub=raw_bearer,
        )
        return _json_response_result(
            status_code=429,
            body={"error": decision, "message": "Rate limit exceeded.", "retry_after_seconds": retry_after},
            decision=decision,
            token_fingerprint=fp,
            profile=effective_profile,
            method="http:POST",
            tool_name="",
            latency_ms=latency_ms,
            extra_headers={"Retry-After": str(max(1, int(retry_after)))},
        )

    eff_proto = clean_proto_hdr or (active_session_rec["protocol_version"] if active_session_rec else DEFAULT_MCP_HTTP_PROTOCOL_VERSION)
    status_code, rpc_resp, rpc_method, tool_name, decision = _dispatch_single_rpc_item(
        repo_root,
        parsed,
        profile=effective_profile,
        agent=agent,
        handler_fn=handler_fn,
        protocol_version_header=eff_proto,
        raw_bearer=raw_bearer,
        caller_identity=caller_identity,
        caller_label=caller_label,
        allowed_scopes=bearer_allowed_scopes,
        bind_epic=bearer_bind_epic,
        bind_card=bearer_bind_card,
    )
    resp_headers = {}
    if rpc_method == "initialize" and status_code == 200 and isinstance(rpc_resp, dict):
        neg_ver = str(((rpc_resp.get("result") or {}).get("protocolVersion")) or eff_proto)
        resp_headers["MCP-Protocol-Version"] = neg_ver
        if session_store is not None:
            resp_headers["Mcp-Session-Id"] = session_store.create(
                token_fingerprint=fp,
                profile=effective_profile,
                protocol_version=neg_ver,
                allowed_scopes=bearer_allowed_scopes,
            )
    else:
        if clean_sid:
            resp_headers["Mcp-Session-Id"] = clean_sid
        if active_session_rec:
            resp_headers["MCP-Protocol-Version"] = str(active_session_rec.get("protocol_version") or eff_proto)
        elif clean_proto_hdr:
            resp_headers["MCP-Protocol-Version"] = clean_proto_hdr

    latency_ms = (time.monotonic() - t0) * 1000.0
    _safe_audit_log(
        repo_root,
        audit=audit,
        token_fingerprint=fp,
        profile=effective_profile,
        method=rpc_method,
        tool_name=tool_name,
        status_code=status_code,
        latency_ms=latency_ms,
        decision=decision,
        raw_secret_to_scrub=raw_bearer,
    )
    return _json_response_result(
        status_code=status_code,
        body=rpc_resp,
        decision=decision,
        token_fingerprint=fp,
        profile=effective_profile,
        method=rpc_method,
        tool_name=tool_name,
        latency_ms=latency_ms,
        extra_headers=resp_headers,
    )


class _ChunkedPayloadTooLarge(ValueError):
    """Raised when a chunked HTTP request exceeds ``MAX_MCP_HTTP_BODY_BYTES``."""


class _ChunkedParseError(ValueError):
    """Raised when a chunked HTTP request is malformed."""


def _read_chunked_body(rfile: Any, *, max_bytes: int = MAX_MCP_HTTP_BODY_BYTES) -> bytes:
    """Safely read an HTTP/1.1 ``Transfer-Encoding: chunked`` request body with strict size limits."""
    chunks: list[bytes] = []
    total = 0
    while True:
        size_line = rfile.readline(4096)
        if not size_line:
            raise _ChunkedParseError("Unexpected EOF while reading chunk size line")
        if len(size_line) >= 4096 and not size_line.endswith(b"\n"):
            raise _ChunkedParseError("Chunk size line too long")
        raw_size_part = size_line.split(b";", 1)[0].strip()
        if not raw_size_part:
            raise _ChunkedParseError("Empty chunk size")
        try:
            chunk_size = int(raw_size_part, 16)
        except ValueError as exc:
            raise _ChunkedParseError(f"Invalid hex chunk size: {raw_size_part!r}") from exc
        if chunk_size < 0:
            raise _ChunkedParseError("Negative chunk size")
        if chunk_size == 0:
            for _ in range(64):
                trailer = rfile.readline(4096)
                if not trailer or trailer in (b"\r\n", b"\n"):
                    break
            break
        if total + chunk_size > max_bytes:
            raise _ChunkedPayloadTooLarge(f"Chunked body exceeds {max_bytes} bytes")
        data = rfile.read(chunk_size)
        if len(data) != chunk_size:
            raise _ChunkedParseError("Unexpected EOF inside chunk data")
        crlf = rfile.readline(4)
        if crlf not in (b"\r\n", b"\n"):
            raise _ChunkedParseError("Missing CRLF after chunk payload")
        chunks.append(data)
        total += chunk_size
    return b"".join(chunks)


class _LoopbackMcpThreadingHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


def create_mcp_http_server(
    repo_root: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    profile: str = "readonly",
    handler_fn: Callable[..., Any] | None = None,
    rate_limit_per_min: int = DEFAULT_RATE_LIMIT_PER_MIN,
    write_burst_multiplier: int = DEFAULT_WRITE_BURST_MULTIPLIER,
    allowed_hosts: Sequence[str] | None = None,
    agent: str = "mcp-http",
    request_timeout_seconds: float = DEFAULT_HTTP_REQUEST_TIMEOUT_SECONDS,
) -> http.server.ThreadingHTTPServer:
    """Create a hardened loopback-only ``ThreadingHTTPServer`` serving Streamable-HTTP MCP."""
    if not is_loopback_bind_host(host):
        raise ValueError(
            f"Refusing non-loopback MCP HTTP bind host {host!r}; only 127.0.0.1, ::1, or localhost is permitted."
        )
    if profile not in VALID_MCP_HTTP_PROFILES:
        raise ValueError(
            f"Invalid MCP HTTP profile {profile!r}; expected one of {', '.join(VALID_MCP_HTTP_PROFILES)}"
        )

    resolved_root = Path(repo_root).expanduser().resolve()
    limiter = McpHttpRateLimiter(max_requests=int(rate_limit_per_min), window_seconds=60.0)
    sessions = McpHttpSessionStore()
    extra_hosts = tuple(str(h).strip() for h in (allowed_hosts or ()) if str(h).strip())
    eff_timeout = max(1.0, float(request_timeout_seconds))

    class _McpHttpHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            self.timeout = eff_timeout
            super().setup()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Never emit request headers or potential credentials to stderr.
            return

        def _send_bytes(
            self,
            status_code: int,
            raw_bytes: bytes,
            headers: Mapping[str, str],
            *,
            head_only: bool = False,
        ) -> None:
            self.send_response(int(status_code))
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw_bytes)))
            self.send_header("Connection", "close")
            self.end_headers()
            if not head_only and raw_bytes:
                self.wfile.write(raw_bytes)

        def _send_json_simple(
            self,
            status_code: int,
            payload: dict[str, Any],
            *,
            head_only: bool = False,
            extra: Mapping[str, str] | None = None,
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            hdrs = {
                "Content-Type": "application/json; charset=utf-8",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
            }
            if extra:
                hdrs.update(extra)
            self._send_bytes(status_code, raw, hdrs, head_only=head_only)

        def do_GET(self) -> None:
            with cns_config.bind_repo_root(resolved_root):
                self._handle_get_or_head(head_only=False)

        def do_HEAD(self) -> None:
            with cns_config.bind_repo_root(resolved_root):
                self._handle_get_or_head(head_only=True)

        def _handle_get_or_head(self, *, head_only: bool) -> None:
            t0 = time.monotonic()
            host_hdr = self.headers.get("Host") or ""
            raw_bearer = _extract_bearer_from_header(self.headers.get("Authorization") or "")
            http_method = "http:HEAD" if head_only else "http:GET"
            if not is_allowed_http_host_header(host_hdr, allowed_hosts=extra_hosts):
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint="anonymous",
                    profile=profile,
                    method=http_method,
                    tool_name="",
                    status_code=403,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_non_loopback_bind",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(
                    403,
                    {"error": "deny_non_loopback_bind", "message": "Non-loopback Host header refused."},
                    head_only=head_only,
                )
                return
            req_path = urllib.parse.urlsplit(self.path or "/").path or "/"
            if req_path == "/health":
                tok_path = _assert_safe_eos_local_file(resolved_root, "mcp_http_tokens.json", create_dir=False)
                store_ok = False
                if tok_path.exists() and not tok_path.is_symlink():
                    store_ok, _parsed, _reason = _read_0600_json_nofollow(tok_path)
                self._send_json_simple(
                    200,
                    {
                        "ok": True,
                        "service": "cns-mcp-http",
                        "version": CNS_VERSION,
                        "transport": "streamable-http",
                        "protocol_versions": list(MCP_HTTP_PROTOCOL_VERSIONS),
                        "profile": profile,
                        "host": host,
                        "token_store_valid": bool(store_ok),
                    },
                    head_only=head_only,
                )
                return
            if req_path == "/mcp":
                accept_hdr = str(self.headers.get("Accept") or "").lower()
                if not head_only and "text/event-stream" in accept_hdr:
                    b_info = verify_mcp_http_bearer(resolved_root, raw_bearer, expected_profile=profile)
                    fp = str(b_info.get("fingerprint") or "")
                    if not b_info.get("token_store_valid_0600") or not b_info.get("matched"):
                        _safe_audit_log(
                            resolved_root,
                            audit=True,
                            token_fingerprint=fp or "anonymous",
                            profile=profile,
                            method=http_method,
                            tool_name="",
                            status_code=401,
                            latency_ms=(time.monotonic() - t0) * 1000.0,
                            decision="deny_unauthorized_bearer",
                            raw_secret_to_scrub=raw_bearer,
                        )
                        self._send_json_simple(
                            401,
                            {"error": "deny_unauthorized_bearer", "message": "Unauthorized."},
                            extra={"WWW-Authenticate": 'Bearer realm="cns-mcp"'},
                        )
                        return
                    if not b_info.get("profile_valid"):
                        _safe_audit_log(
                            resolved_root,
                            audit=True,
                            token_fingerprint=fp or "anonymous",
                            profile=profile,
                            method=http_method,
                            tool_name="",
                            status_code=403,
                            latency_ms=(time.monotonic() - t0) * 1000.0,
                            decision="deny_invalid_profile",
                            raw_secret_to_scrub=raw_bearer,
                        )
                        self._send_json_simple(403, {"error": "deny_invalid_profile", "message": "Profile mismatch."})
                        return
                    if not b_info.get("allowed_scopes_valid", True):
                        sc_dec = (
                            "deny_local_private_scope"
                            if str(b_info.get("reason") or "") == "deny_local_private_scope"
                            else "deny_invalid_allowed_scopes"
                        )
                        _safe_audit_log(
                            resolved_root,
                            audit=True,
                            token_fingerprint=fp or "anonymous",
                            profile=str(b_info.get("effective_profile") or b_info.get("profile") or profile),
                            method=http_method,
                            tool_name="",
                            status_code=403,
                            latency_ms=(time.monotonic() - t0) * 1000.0,
                            decision=sc_dec,
                            raw_secret_to_scrub=raw_bearer,
                        )
                        self._send_json_simple(403, {"error": sc_dec})
                        return
                    eff_prof = str(b_info.get("effective_profile") or b_info.get("profile") or profile)
                    rate_ok, _rem, retry_after = limiter.consume(
                        fp or "default",
                        cost=1,
                        max_requests_override=CLOUD_WORKER_RATE_LIMIT_PER_MIN if eff_prof == "cloud_worker" else None,
                    )
                    if not rate_ok:
                        _safe_audit_log(
                            resolved_root,
                            audit=True,
                            token_fingerprint=fp or "anonymous",
                            profile=eff_prof,
                            method=http_method,
                            tool_name="",
                            status_code=429,
                            latency_ms=(time.monotonic() - t0) * 1000.0,
                            decision="deny_rate_limited_429",
                            raw_secret_to_scrub=raw_bearer,
                        )
                        self._send_json_simple(
                            429,
                            {"error": "deny_rate_limited_429", "retry_after_seconds": retry_after},
                            extra={"Retry-After": str(max(1, int(retry_after)))},
                        )
                        return
                    sid_hdr = str(self.headers.get("Mcp-Session-Id") or "").strip() or None
                    if sid_hdr is not None:
                        st, _rec = sessions.validate(
                            sid_hdr,
                            token_fingerprint=fp,
                            profile=eff_prof,
                            current_allowed_scopes=tuple(b_info.get("allowed_scopes") or ()),
                        )
                        if st != "ok":
                            _safe_audit_log(
                                resolved_root,
                                audit=True,
                                token_fingerprint=fp or "anonymous",
                                profile=profile,
                                method=http_method,
                                tool_name="",
                                status_code=404 if st == "missing" else 403,
                                latency_ms=(time.monotonic() - t0) * 1000.0,
                                decision=f"session_{st}",
                                raw_secret_to_scrub=raw_bearer,
                            )
                            self._send_json_simple(404 if st == "missing" else 403, {"error": f"session_{st}"})
                            return
                    sse_payload = "event: endpoint\ndata: /mcp\n\n: keepalive\n\n".encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("MCP-Protocol-Version", DEFAULT_MCP_HTTP_PROTOCOL_VERSION)
                    if sid_hdr:
                        self.send_header("Mcp-Session-Id", sid_hdr)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(sse_payload)
                    _safe_audit_log(
                        resolved_root,
                        audit=True,
                        token_fingerprint=fp or "anonymous",
                        profile=profile,
                        method=http_method,
                        tool_name="",
                        status_code=200,
                        latency_ms=(time.monotonic() - t0) * 1000.0,
                        decision="allow_mcp_http_sse",
                        raw_secret_to_scrub=raw_bearer,
                    )
                    return

                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint="anonymous",
                    profile=profile,
                    method=http_method,
                    tool_name="",
                    status_code=405,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="method_not_allowed",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(
                    405,
                    {"error": "method_not_allowed", "message": "Use POST /mcp for JSON-RPC requests or GET /mcp with Accept: text/event-stream."},
                    head_only=head_only,
                    extra={"Allow": "POST, GET, DELETE"},
                )
                return
            self._send_json_simple(404, {"error": "not_found"}, head_only=head_only)

        def do_POST(self) -> None:
            with cns_config.bind_repo_root(resolved_root):
                self._handle_post()

        def _handle_post(self) -> None:
            t0 = time.monotonic()
            host_hdr = self.headers.get("Host") or ""
            auth_hdr = self.headers.get("Authorization") or ""
            raw_bearer = _extract_bearer_from_header(auth_hdr)
            if not is_loopback_bind_host(host) or not is_allowed_http_host_header(host_hdr, allowed_hosts=extra_hosts):
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint="anonymous",
                    profile=profile,
                    method="http:POST",
                    tool_name="",
                    status_code=403,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_non_loopback_bind",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(
                    403,
                    {"error": "deny_non_loopback_bind", "message": "Non-loopback bind or Host header refused."},
                )
                return

            req_path = urllib.parse.urlsplit(self.path or "/").path or "/"
            if req_path != "/mcp":
                self._send_json_simple(404, {"error": "not_found"})
                return

            b_info = verify_mcp_http_bearer(resolved_root, raw_bearer, expected_profile=profile)
            fp = str(b_info.get("fingerprint") or "")
            if not b_info.get("token_store_valid_0600") or not b_info.get("matched"):
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=profile,
                    method="http:POST",
                    tool_name="",
                    status_code=401,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_unauthorized_bearer",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(
                    401,
                    {"error": "deny_unauthorized_bearer", "message": "Unauthorized: valid 0o600 MCP bearer token required."},
                    extra={"WWW-Authenticate": 'Bearer realm="cns-mcp"'},
                )
                return
            if not b_info.get("profile_valid") or profile not in VALID_MCP_HTTP_PROFILES:
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=profile,
                    method="http:POST",
                    tool_name="",
                    status_code=403,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_invalid_profile",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(
                    403,
                    {"error": "deny_invalid_profile", "message": "Token profile does not permit this MCP HTTP server profile."},
                )
                return
            if not b_info.get("allowed_scopes_valid", True):
                sc_dec = (
                    "deny_local_private_scope"
                    if str(b_info.get("reason") or "") == "deny_local_private_scope"
                    else "deny_invalid_allowed_scopes"
                )
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=str(b_info.get("effective_profile") or b_info.get("profile") or profile),
                    method="http:POST",
                    tool_name="",
                    status_code=403,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision=sc_dec,
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(403, {"error": sc_dec})
                return

            eff_post_prof = str(b_info.get("effective_profile") or b_info.get("profile") or profile)
            eff_post_max_body = (
                CLOUD_WORKER_MAX_BODY_BYTES if eff_post_prof == "cloud_worker" else MAX_MCP_HTTP_BODY_BYTES
            )
            te_hdr = str(self.headers.get("Transfer-Encoding") or "").lower()
            is_chunked = "chunked" in te_hdr
            try:
                if is_chunked:
                    body_bytes = _read_chunked_body(self.rfile, max_bytes=eff_post_max_body)
                else:
                    raw_len = (self.headers.get("Content-Length") or "").strip()
                    if not raw_len:
                        self._send_json_simple(
                            411,
                            {"error": "invalid_content_length", "message": "Content-Length or Transfer-Encoding: chunked required."},
                        )
                        return
                    if not raw_len.isdigit():
                        self._send_json_simple(
                            400,
                            {"error": "invalid_content_length", "message": "Valid non-negative integer Content-Length required."},
                        )
                        return
                    content_length = int(raw_len)
                    if content_length > eff_post_max_body:
                        self._send_json_simple(
                            413,
                            {"error": "payload_too_large", "message": f"Body exceeds {eff_post_max_body} bytes."},
                        )
                        return
                    body_bytes = self.rfile.read(content_length) if content_length > 0 else b""
            except _ChunkedPayloadTooLarge as exc:
                self._send_json_simple(413, {"error": "payload_too_large", "message": str(exc)})
                return
            except _ChunkedParseError as exc:
                self._send_json_simple(400, {"error": "invalid_chunked_encoding", "message": str(exc)})
                return
            except TimeoutError:
                self._send_json_simple(408, {"error": "request_timeout", "message": "Timed out reading request body."})
                return

            sid_hdr = self.headers.get("Mcp-Session-Id")
            proto_hdr = self.headers.get("MCP-Protocol-Version")
            res = process_mcp_http_request(
                resolved_root,
                host=host,
                host_header=host_hdr,
                auth_header=auth_hdr,
                body_bytes=body_bytes,
                profile=profile,
                rate_limiter=limiter,
                write_burst_multiplier=write_burst_multiplier,
                handler_fn=handler_fn,
                allowed_hosts=extra_hosts,
                agent=agent,
                audit=True,
                session_store=sessions,
                session_id_header=sid_hdr,
                protocol_version_header=proto_hdr,
            )
            self._send_bytes(res["status_code"], res["body_bytes"], res["headers"])

        def do_PUT(self) -> None:
            self._send_json_simple(405, {"error": "method_not_allowed"}, extra={"Allow": "POST, GET, DELETE"})

        def do_DELETE(self) -> None:
            with cns_config.bind_repo_root(resolved_root):
                self._handle_delete()

        def _handle_delete(self) -> None:
            t0 = time.monotonic()
            req_path = urllib.parse.urlsplit(self.path or "/").path or "/"
            if req_path != "/mcp":
                self._send_json_simple(404, {"error": "not_found"})
                return
            host_hdr = self.headers.get("Host") or ""
            raw_bearer = _extract_bearer_from_header(self.headers.get("Authorization") or "")
            if not is_allowed_http_host_header(host_hdr, allowed_hosts=extra_hosts):
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint="anonymous",
                    profile=profile,
                    method="http:DELETE",
                    tool_name="",
                    status_code=403,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_non_loopback_bind",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(403, {"error": "deny_non_loopback_bind"})
                return
            b_info = verify_mcp_http_bearer(resolved_root, raw_bearer, expected_profile=profile)
            fp = str(b_info.get("fingerprint") or "")
            if not b_info.get("token_store_valid_0600") or not b_info.get("matched"):
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=profile,
                    method="http:DELETE",
                    tool_name="",
                    status_code=401,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_unauthorized_bearer",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(401, {"error": "deny_unauthorized_bearer"}, extra={"WWW-Authenticate": 'Bearer realm="cns-mcp"'})
                return
            if not b_info.get("profile_valid"):
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=str(b_info.get("profile") or profile),
                    method="http:DELETE",
                    tool_name="",
                    status_code=403,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_invalid_profile",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(403, {"error": "deny_invalid_profile"})
                return
            if not b_info.get("allowed_scopes_valid", True):
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=str(b_info.get("profile") or profile),
                    method="http:DELETE",
                    tool_name="",
                    status_code=403,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_invalid_allowed_scopes",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(403, {"error": "deny_invalid_allowed_scopes"})
                return
            eff_del_prof = str(b_info.get("effective_profile") or b_info.get("profile") or profile)
            rate_ok, _rem, retry_after = limiter.consume(
                fp or "default",
                cost=1,
                max_requests_override=CLOUD_WORKER_RATE_LIMIT_PER_MIN if eff_del_prof == "cloud_worker" else None,
            )
            if not rate_ok:
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=eff_del_prof,
                    method="http:DELETE",
                    tool_name="",
                    status_code=429,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_rate_limited_429",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(
                    429,
                    {"error": "deny_rate_limited_429", "retry_after_seconds": retry_after},
                    extra={"Retry-After": str(max(1, int(retry_after)))},
                )
                return
            sid_hdr = str(self.headers.get("Mcp-Session-Id") or "").strip()
            if not sid_hdr:
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=eff_del_prof,
                    method="http:DELETE",
                    tool_name="",
                    status_code=400,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="missing_session_id",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(400, {"error": "missing_session_id", "message": "Mcp-Session-Id header required."})
                return
            if not b_info.get("allowed_scopes_valid", True):
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=eff_del_prof,
                    method="http:DELETE",
                    tool_name="",
                    status_code=403,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="deny_invalid_allowed_scopes",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(403, {"error": "invalid_allowed_scopes"})
                return
            del_status = sessions.delete(
                sid_hdr,
                token_fingerprint=fp,
                profile=eff_del_prof,
                current_allowed_scopes=tuple(b_info.get("allowed_scopes") or ()),
            )
            if del_status == "deleted":
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=profile,
                    method="http:DELETE",
                    tool_name="",
                    status_code=200,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="allow_mcp_http_delete",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(200, {"ok": True, "deleted": True, "session_id": sid_hdr})
            elif del_status == "forbidden":
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=profile,
                    method="http:DELETE",
                    tool_name="",
                    status_code=403,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="session_forbidden",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(403, {"error": "session_forbidden"})
            else:
                _safe_audit_log(
                    resolved_root,
                    audit=True,
                    token_fingerprint=fp or "anonymous",
                    profile=profile,
                    method="http:DELETE",
                    tool_name="",
                    status_code=404,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    decision="session_not_found",
                    raw_secret_to_scrub=raw_bearer,
                )
                self._send_json_simple(404, {"error": "session_not_found"})

        def do_PATCH(self) -> None:
            self._send_json_simple(405, {"error": "method_not_allowed"}, extra={"Allow": "POST, GET, DELETE"})

    server_cls = _LoopbackMcpThreadingHTTPServer
    bind_addr: tuple[Any, ...] = (host, int(port))
    if hasattr(http.server, "_get_best_family"):
        try:
            family, sockaddr = http.server._get_best_family(host, int(port))  # noqa: SLF001

            class _FamilyLoopbackMcpServer(_LoopbackMcpThreadingHTTPServer):
                address_family = family

            server_cls = _FamilyLoopbackMcpServer
            bind_addr = sockaddr
        except OSError:
            pass

    server = server_cls(bind_addr, _McpHttpHandler)
    server.cns_mcp_http_repo_root = resolved_root  # type: ignore[attr-defined]
    server.cns_mcp_http_profile = profile  # type: ignore[attr-defined]
    server.cns_mcp_http_rate_limiter = limiter  # type: ignore[attr-defined]
    server.cns_mcp_http_session_store = sessions  # type: ignore[attr-defined]
    return server


def serve_mcp_http(
    repo_root: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 8766,
    profile: str = "readonly",
    rate_limit_per_min: int = DEFAULT_RATE_LIMIT_PER_MIN,
    allowed_hosts: Sequence[str] | None = None,
    agent: str = "mcp-http",
) -> int:
    """Start the blocking loopback Streamable-HTTP MCP server until interrupted."""
    server = create_mcp_http_server(
        repo_root,
        host=host,
        port=port,
        profile=profile,
        rate_limit_per_min=rate_limit_per_min,
        allowed_hosts=allowed_hosts,
        agent=agent,
    )
    actual_host, actual_port = server.server_address[:2]
    fmt_host = f"[{actual_host}]" if ":" in str(actual_host) else str(actual_host)
    print(f"EOS MCP Streamable-HTTP ({profile}) listening strictly on http://{fmt_host}:{actual_port}/mcp")
    print("Health endpoint: /health | Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping EOS MCP Streamable-HTTP server.")
    finally:
        server.server_close()
    return 0


__all__ = [
    "ALLOWED_MCP_HTTP_JSONRPC_METHODS",
    "CLOUD_WORKER_DEFAULT_TTL_SECONDS",
    "CLOUD_WORKER_MAX_BATCH_SIZE",
    "CLOUD_WORKER_MAX_BODY_BYTES",
    "CLOUD_WORKER_MAX_TTL_SECONDS",
    "CLOUD_WORKER_MIN_TTL_SECONDS",
    "CLOUD_WORKER_RATE_LIMIT_PER_MIN",
    "CLOUD_WORKER_TOKEN_GATE_DECISIONS",
    "DEFAULT_AUDIT_BACKUPS",
    "DEFAULT_AUDIT_MAX_BYTES",
    "DEFAULT_HTTP_REQUEST_TIMEOUT_SECONDS",
    "DEFAULT_MCP_HTTP_PROTOCOL_VERSION",
    "DEFAULT_RATE_LIMIT_PER_MIN",
    "AUTHENTICATED_WRITE_BURST_PROFILES",
    "DEFAULT_WRITE_BURST_MULTIPLIER",
    "LOOPBACK_BIND_HOSTS",
    "MAX_MCP_HTTP_BATCH_SIZE",
    "MAX_MCP_HTTP_BODY_BYTES",
    "MCP_HTTP_AUDIT_REL_PATH",
    "MCP_HTTP_AUTH_GATE_DECISIONS",
    "MCP_HTTP_PROTOCOL_VERSIONS",
    "MCP_HTTP_TOKENS_REL_PATH",
    "McpHttpRateLimiter",
    "McpHttpSessionStore",
    "VALID_MCP_HTTP_AUTH_DECISIONS",
    "VALID_MCP_HTTP_PROFILES",
    "append_mcp_http_audit",
    "create_mcp_http_server",
    "dispatch_mcp_jsonrpc",
    "ensure_mcp_http_token",
    "evaluate_cloud_worker_token_gate",
    "evaluate_mcp_http_auth_gate",
    "is_allowed_http_host_header",
    "is_loopback_bind_host",
    "list_mcp_http_tokens",
    "process_mcp_http_request",
    "profile_leq",
    "revoke_cloud_worker_tokens_for_card",
    "revoke_mcp_http_token",
    "rotate_bearer_token",
    "serve_mcp_http",
    "verify_mcp_http_bearer",
]
