"""Optional pure-stdlib Remote Git CAS Lease engine for multi-machine SwarmCNS coordination.

Pure Python 3.9+ stdlib (+ optional ``cns_config``, ``cns_security``, ``cns_trust``,
``cns_privacy``, ``cns_secret_patterns``, ``streams`` / PyYAML). Zero ``urllib``,
``http``, ``socket``, or third-party network imports; zero ``shell=True``; zero
working-tree mutations; and 100% local-first disabled by default
(``leases.remote_enabled: false``).

Protocol & security invariants:
1. Lease refs live exclusively under ``refs/cns/leases/<epic_id>/<card_id>``
   (with dual-read of legacy ``refs/eos/leases/<epic_id>/<card_id>``)
   and are fail-closed validated against traversal, leading ``-``, NUL/control
   bytes, whitespace, ``..``, ``@{``, ``.lock``, and Git ref meta-characters.
2. Lease JSON payloads are stored as Git blob/tree/commit objects built via
   ``hash-object -w``, ``mktree``, and ``commit-tree`` and atomically published
   via ``git push <remote> <commit_oid>:<ref> --force-with-lease=<ref>:<expected_oid>``
   (with empty ``<expected_oid>`` asserting ref absence on initial claim).
3. Fencing tokens are strictly monotonic positive integers (``1`` on fresh
   claim, ``prev + 1`` on expiry/release takeover or maintainer revocation).
4. Renewal and release require an active, unexpired lease matching both
   ``holder`` and ``fencing_token``.
5. Revocation is strictly human/maintainer-only (``actor_kind == "human"``)
   with a mandatory non-empty ``reason``, bumping ``fencing_token`` and marking
   ``status = "revoked"`` so stale holders cannot renew or pass fencing checks.
6. Includes the pure 256-state finite gate ``evaluate_remote_cas_lease_gate``
   for Lean 4 ``decide`` export (``RemoteCasLeaseGateMatrix.lean``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import fnmatch
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import time
from typing import Any, Mapping, Sequence
import uuid

try:
    import cns_config  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_config  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        cns_config = None  # type: ignore[assignment]

try:
    import cns_security  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_security  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        cns_security = None  # type: ignore[assignment]

try:
    import cns_privacy  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_privacy  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        cns_privacy = None  # type: ignore[assignment]

try:
    import cns_trust  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_trust  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        cns_trust = None  # type: ignore[assignment]

try:
    import cns_secret_patterns  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_secret_patterns  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        cns_secret_patterns = None  # type: ignore[assignment]

try:
    import streams as _streams_mod  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import streams as _streams_mod  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _streams_mod = None  # type: ignore[assignment]


SCHEMA_VERSION = 1

LEASE_REF_PREFIX = "refs/cns/leases"
LEGACY_LEASE_REF_PREFIX = "refs/eos/leases"
LEASE_CACHE_REF_PREFIX = "refs/cns/_cache/leases"
LEASE_BLOB_FILENAME = "lease.json"

DEFAULT_LEASE_TTL_SECONDS = 1800
DEFAULT_CLOUD_LEASE_TTL_SECONDS = 14400
DEFAULT_SKEW_GRACE_SECONDS = 60
MIN_LEASE_TTL_SECONDS = 60
MAX_LEASE_TTL_SECONDS = 86400
GIT_TIMEOUT_SECONDS = 30.0
DEFAULT_INTERACTIVE_TIMEOUT_SECONDS = 8.0

MAX_LEASE_BLOB_BYTES = 64 * 1024
MAX_OWNS_PATHS = 64
MAX_OWNS_PATH_LEN = 256
CAS_MAX_RETRIES = 3
CAS_RETRY_MIN_DELAY_SECONDS = 0.1
CAS_RETRY_MAX_DELAY_SECONDS = 0.8

SYNC_STATE_FILENAME = "sync_state.json"
PENDING_LEASE_OPS_FILENAME = "pending_lease_ops.jsonl"
REMOTE_WRITABLE_CACHE_TTL_SECONDS = 300.0
OFFLINE_CIRCUIT_BREAKER_SECONDS = 60.0
CLOCK_SKEW_WARN_THRESHOLD_SECONDS = 5.0

_LOCAL_PRIVATE_PATH_PREFIXES: tuple[str, ...] = (
    ".cns-local/private",
    ".eos-local/private",
    "internal/private",
)

LEASE_STATUSES: tuple[str, ...] = ("active", "released", "revoked")

REMOTE_CAS_LEASE_OPS: tuple[str, ...] = ("acquire", "renew", "release", "revoke")

REMOTE_CAS_LEASE_DECISIONS: tuple[str, ...] = (
    "allow_acquire",
    "allow_renew",
    "allow_release",
    "allow_revoke",
    "deny_remote_disabled",
    "deny_cas_conflict",
    "deny_active_lease_held",
    "deny_invalid_or_expired_lease",
    "deny_holder_or_token_mismatch",
    "deny_revoke_requires_human",
    "deny_missing_revoke_reason",
)

_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_REMOTE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_STRICT_ACTOR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@:-]{0,63}$")
_HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
_FORBIDDEN_REF_SUBSTRINGS: tuple[str, ...] = ("..", "//", "@{", "\\", "~", "^", ":", "?", "*", "[")
_BIDI_AND_TAG_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]")
_UNTRUSTED_TAG_RE = re.compile(r"</?\s*untrusted_", re.IGNORECASE)
_URL_CRED_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s@]+)@")
_GIT_PLUMBING_SAFE_FLAGS: tuple[str, ...] = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")

_PERMISSION_DENIED_TOKENS: tuple[str, ...] = (
    "permission denied",
    "permission to ",
    "protected branch",
    "protected ref",
    "pre-receive hook declined",
    "hook declined",
    "not allowed to push",
    "insufficient permission",
    "write access",
    "read-only",
)
# Match standalone HTTP 403 status codes without false-matching "403" inside 40-hex commit OIDs or paths.
_HTTP_403_TOKEN_RE = re.compile(r"(?<![0-9a-f/._-])403(?![0-9a-f/._-])")
_ATOMIC_UNSUPPORTED_TOKENS: tuple[str, ...] = (
    "does not support atomic",
    "does not support --atomic",
    "atomic pushes are not supported",
    "atomic push is not supported",
    "unknown option 'atomic'",
    "unknown option `atomic'",
    "receive-pack does not support atomic",
)
_CAS_CONFLICT_TOKENS: tuple[str, ...] = (
    "stale info",
    "non-fast-forward",
    "fetch first",
    "cannot lock ref",
    "atomic push failed",
    "rejected",
    "failed to push some refs",
)


class RemoteLeaseError(RuntimeError):
    """Base error for EOS optional Remote Git CAS Lease operations."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "remote_lease_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details: dict[str, Any] = dict(details or {})


class RemoteLeaseValidationError(RemoteLeaseError, ValueError):
    """Raised when lease ref, epic/card ID, TTL, token, or actor inputs are invalid."""


class RemoteLeasePermissionError(RemoteLeaseError, PermissionError):
    """Raised when a non-human actor attempts a human-only lease operation."""


class LeaseConflictError(RemoteLeaseError):
    """Raised on atomic CAS conflict, active lease contention, or stale token/holder."""


class RemoteLeaseStateError(RemoteLeaseError):
    """Raised when target lease is missing, expired, released, revoked, or corrupt."""


class RemoteLeaseOfflineError(RemoteLeaseError):
    """Raised when remote Git repository is unreachable/offline during lease operation."""


class RemoteLeaseAtomicUnsupportedError(RemoteLeaseError):
    """Raised when remote Git server does not support ``git push --atomic``."""


# ---------------------------------------------------------------------------
# 1.5 Sync State, Outbox, Sanitization & Zero-Subprocess Remote Helpers
# ---------------------------------------------------------------------------


def _sanitize_text_safe(text: str | None) -> str:
    if text is None:
        return ""
    s = str(text)
    if cns_security is not None:
        return cns_security.sanitize_untrusted_text(s)
    s = _BIDI_AND_TAG_RE.sub("", s)
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", s)
    s = _UNTRUSTED_TAG_RE.sub(lambda m: m.group(0).replace("<", "<\\"), s)
    return s


def _sanitize_url_safe(raw_url: str | None) -> str:
    s = str(raw_url or "").strip()
    if not s:
        return ""
    if cns_trust is not None and hasattr(cns_trust, "sanitize_remote_url"):
        return cns_trust.sanitize_remote_url(s)
    return _URL_CRED_RE.sub(r"\1", s)


def _sanitize_error_urls(text: str) -> str:
    return _URL_CRED_RE.sub(r"\1", str(text or ""))


def _sanitize_sync_state_obj(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if "url" in ks.lower() and isinstance(v, str):
                out[ks] = _sanitize_url_safe(v)
            else:
                out[ks] = _sanitize_sync_state_obj(v)
        return out
    if isinstance(obj, list):
        return [_sanitize_sync_state_obj(item) for item in obj]
    if isinstance(obj, str):
        return _sanitize_error_urls(obj)
    return obj


def _board_dir_for(repo_root: Path) -> Path:
    canon = repo_root / ".cns-board"
    if canon.exists():
        return canon
    legacy = repo_root / ".eos-board"
    if legacy.exists():
        return legacy
    return canon


def _spi_registry_for(repo_root: Path) -> Any:
    try:
        import cns_storage  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage  # type: ignore[no-redef]
    return cns_storage, cns_storage.StoreRegistry.for_repo(repo_root)


def _spi_read_text(path: Path, *, repo_root: Path) -> str | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        cns_storage, reg = _spi_registry_for(repo_root)
        prov = reg.get_provider(cns_storage.DEFAULT_MOUNT)
        raw, _truncated = prov.read_local_path_bounded(
            path,
            viewer=cns_storage.ViewerContext.local_cli(),
        )
        return raw.decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return None


def _read_text_for_git_meta(path: Path, *, repo_root: Path) -> str | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
    except OSError:
        return None
    in_repo = False
    try:
        path.resolve().relative_to(repo_root.resolve())
        in_repo = True
    except (OSError, ValueError):
        in_repo = False
    if in_repo:
        return _spi_read_text(path, repo_root=repo_root)
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _atomic_write_0600(path: Path, text: str, *, repo_root: Path | None = None) -> None:
    root = repo_root if repo_root is not None else path.parent.parent
    cns_storage, reg = _spi_registry_for(root)
    ref = reg.to_ref(path, repo_root=root, for_write=True)
    reg.get_provider(ref.mount).write_cas(
        ref,
        text,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        mode=0o600,
    )


def read_sync_state(repo_root: Path | str) -> dict[str, Any]:
    """Read local ``0o600`` ``.cns-board/sync_state.json`` circuit-breaker & lease cache state."""
    root = _resolve_repo_root(repo_root)
    bdir = _board_dir_for(root)
    path = bdir / SYNC_STATE_FILENAME
    raw = _spi_read_text(path, repo_root=root)
    if raw is None:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return dict(data) if isinstance(data, dict) else {}


def write_sync_state(repo_root: Path | str, data: Mapping[str, Any]) -> None:
    """Atomically persist ``.cns-board/sync_state.json`` with mode ``0o600`` and sanitized URLs."""
    root = _resolve_repo_root(repo_root)
    bdir = _board_dir_for(root)
    clean = _sanitize_sync_state_obj(dict(data))
    payload = json.dumps(clean, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    _atomic_write_0600(bdir / SYNC_STATE_FILENAME, payload, repo_root=root)


def enqueue_pending_lease_op(repo_root: Path | str, op: Mapping[str, Any]) -> Path:
    """Append a failed/offline lease operation to ``.cns-board/pending_lease_ops.jsonl`` (``0o600``)."""
    root = _resolve_repo_root(repo_root)
    bdir = _board_dir_for(root)
    bdir.mkdir(parents=True, exist_ok=True)
    path = bdir / PENDING_LEASE_OPS_FILENAME
    entry = _sanitize_sync_state_obj(dict(op))
    entry.setdefault("queued_at", _utc_iso(time.time()))
    cns_storage, reg = _spi_registry_for(root)
    ref = reg.to_ref(path, repo_root=root, for_write=True)
    reg.get_provider(ref.mount).append_record(
        ref,
        entry,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    return path


def read_pending_lease_ops(repo_root: Path | str) -> list[dict[str, Any]]:
    """Read queued lease ops from ``.cns-board/pending_lease_ops.jsonl``."""
    root = _resolve_repo_root(repo_root)
    path = _board_dir_for(root) / PENDING_LEASE_OPS_FILENAME
    raw = _spi_read_text(path, repo_root=root)
    if raw is None:
        return []
    out: list[dict[str, Any]] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


def _resolve_git_config_offline(root: Path) -> Path | None:
    if cns_privacy is not None and hasattr(cns_privacy, "_resolve_git_config_path"):
        return cns_privacy._resolve_git_config_path(root)
    git_entry = root / ".git"
    if git_entry.is_symlink():
        return None
    if git_entry.is_dir():
        cfg = git_entry / "config"
        return None if cfg.is_symlink() else (cfg if cfg.is_file() else None)
    if git_entry.is_file():
        raw_txt = _spi_read_text(git_entry, repo_root=root)
        if raw_txt is None:
            return None
        txt = raw_txt.strip()
        if txt.startswith("gitdir:"):
            raw_gd = txt.split(":", 1)[1].strip()
            gd = Path(raw_gd)
            gd = (root / gd).resolve() if not gd.is_absolute() else gd.resolve()
            if gd.parent.name == "worktrees" and gd.parent.parent.name == ".git":
                cfg = gd.parent.parent / "config"
                if cfg.is_file() and not cfg.is_symlink():
                    return cfg
            cfg = gd / "config"
            if cfg.is_file() and not cfg.is_symlink():
                return cfg
    return None


def _has_git_remote_offline(root: Path, remote: str | None = None) -> bool:
    """Zero-subprocess ``.git/config`` check for configured remote existence."""
    if remote is None and cns_privacy is not None and hasattr(cns_privacy, "_detect_git_remote_offline"):
        return bool(cns_privacy._detect_git_remote_offline(root))
    cfg = _resolve_git_config_offline(root)
    if cfg is None:
        return False
    text = _read_text_for_git_meta(cfg, repo_root=root)
    if text is None:
        return False
    if remote:
        pat = rf'^\s*\[remote\s+"{re.escape(remote)}"\]'
        return bool(re.search(pat, text, re.MULTILINE))
    return bool(re.search(r'^\s*\[remote\s+"[^"]+"\]', text, re.MULTILINE))


def _is_board_dir_gitignored_offline(root: Path) -> bool:
    """Zero-subprocess check whether ``.cns-board/`` (or ``.eos-board/``) is gitignored."""
    candidates = [root / ".gitignore"]
    cfg = _resolve_git_config_offline(root)
    if cfg is not None:
        candidates.append(cfg.parent / "info" / "exclude")
    for p in candidates:
        raw_text = _read_text_for_git_meta(p, repo_root=root)
        if raw_text is None:
            continue
        for line in raw_text.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if s in (".cns-board", ".cns-board/", "/.cns-board", "/.cns-board/", ".eos-board", ".eos-board/", "/.eos-board", "/.eos-board/"):
                return True
    return False


def _can_auto_persist_sync_state(root: Path) -> bool:
    """Return True only when board dir already exists or is gitignored (zero-diff guarantee)."""
    bdir = _board_dir_for(root)
    return bdir.exists() or _is_board_dir_gitignored_offline(root)


def _update_sync_state(repo_root: Path, updates: Mapping[str, Any]) -> None:
    if not _can_auto_persist_sync_state(repo_root):
        return
    try:
        state = read_sync_state(repo_root)
        state.update(updates)
        write_sync_state(repo_root, state)
    except OSError:
        pass


def _cache_acquired_lease(
    repo_root: Path,
    *,
    ref: str,
    commit_oid: str,
    fencing_token: int,
    holder: str,
    epic_id: str,
    card_id: str,
) -> None:
    if not _can_auto_persist_sync_state(repo_root):
        return
    try:
        state = read_sync_state(repo_root)
        cache = state.get("lease_cache") if isinstance(state.get("lease_cache"), dict) else {}
        cache = dict(cache)
        cache[f"{epic_id}/{card_id}"] = {
            "ref": ref,
            "commit_oid": commit_oid,
            "fencing_token": int(fencing_token),
            "holder": holder,
            "epic_id": epic_id,
            "card_id": card_id,
            "cached_at": _utc_iso(time.time()),
        }
        state["lease_cache"] = cache
        write_sync_state(repo_root, state)
    except OSError:
        pass


def _drop_cached_lease(repo_root: Path, epic_id: str, card_id: str) -> None:
    if not _can_auto_persist_sync_state(repo_root):
        return
    try:
        state = read_sync_state(repo_root)
        cache = state.get("lease_cache")
        if isinstance(cache, dict) and f"{epic_id}/{card_id}" in cache:
            cache = dict(cache)
            cache.pop(f"{epic_id}/{card_id}", None)
            state["lease_cache"] = cache
            write_sync_state(repo_root, state)
    except OSError:
        pass


def fence_remote_lease_text(
    text: str | None,
    *,
    author: str = "",
    trust_tier: str = "unverified_peer",
) -> str:
    """Wrap untrusted remote lease metadata/conflict descriptions in ``<untrusted_remote_lease>``."""
    if cns_security is not None:
        return cns_security.fence_untrusted(
            text,
            kind="remote_lease",
            author=author,
            trust_tier=trust_tier,
        )
    safe_author = _sanitize_text_safe(author).replace('"', "'").replace("<", "").replace(">", "")
    body = _sanitize_text_safe(text)
    return f'<untrusted_remote_lease author="{safe_author}" trust_tier="{trust_tier}">\n{body}\n</untrusted_remote_lease>'


def _normalize_path_local(raw: str) -> str:
    s = str(raw or "").strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    s = re.sub(r"/+", "/", s)
    if s not in ("", "/", "."):
        s = s.rstrip("/")
    return s


def sanitize_owns_paths(owns_paths: Sequence[str] | None) -> tuple[str, ...]:
    """Validate and sanitize ``owns_paths`` for public-safe ``lease.json`` embedding."""
    if owns_paths is None:
        return ()
    if isinstance(owns_paths, (str, bytes)):
        raise RemoteLeaseValidationError("owns_paths must be a sequence of path strings", code="invalid_owns_paths")
    if len(owns_paths) > MAX_OWNS_PATHS:
        raise RemoteLeaseValidationError(
            f"owns_paths exceeds maximum of {MAX_OWNS_PATHS} entries",
            code="invalid_owns_paths",
        )
    out: list[str] = []
    seen: set[str] = set()
    for raw in owns_paths:
        if not isinstance(raw, str):
            raise RemoteLeaseValidationError("owns_paths entries must be strings", code="invalid_owns_paths")
        if len(raw) > MAX_OWNS_PATH_LEN:
            raise RemoteLeaseValidationError(
                f"owns_paths entry exceeds {MAX_OWNS_PATH_LEN} characters",
                code="invalid_owns_paths",
            )
        if "\x00" in raw or _has_control_chars_only(raw):
            raise RemoteLeaseValidationError(
                "owns_paths entry contains disallowed control characters",
                code="invalid_owns_paths",
            )
        if _BIDI_AND_TAG_RE.search(raw):
            raise RemoteLeaseValidationError(
                "owns_paths entry contains disallowed bidi/invisible characters",
                code="invalid_owns_paths",
            )
        if _UNTRUSTED_TAG_RE.search(raw):
            raise RemoteLeaseValidationError(
                "owns_paths entry contains disallowed <untrusted_ tag sequence",
                code="invalid_owns_paths",
            )
        sanitized = _sanitize_text_safe(raw).strip()
        norm = _normalize_path_local(sanitized)
        if not norm:
            continue
        if norm.startswith("-") or norm.startswith("/"):
            raise RemoteLeaseValidationError(
                f"owns_paths entry {raw!r} must be a safe repo-relative path",
                code="invalid_owns_paths",
            )
        parts = norm.split("/")
        if ".." in parts:
            raise RemoteLeaseValidationError(
                f"owns_paths entry {raw!r} must not contain '..' traversal",
                code="invalid_owns_paths",
            )
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return tuple(out)


def _paths_overlap_local(a: str, b: str) -> bool:
    """Fallback repo-relative path/dir/glob overlap detector matching ``cns_board.paths_overlap``."""
    na = _normalize_path_local(a)
    nb = _normalize_path_local(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    glob_chars = ("*", "?", "[")
    a_glob = any(c in na for c in glob_chars)
    b_glob = any(c in nb for c in glob_chars)
    if a_glob and not b_glob:
        return fnmatch.fnmatchcase(nb, na) or fnmatch.fnmatchcase(nb + "/", na)
    if b_glob and not a_glob:
        return fnmatch.fnmatchcase(na, nb) or fnmatch.fnmatchcase(na + "/", nb)
    if a_glob and b_glob:
        # Conservative literal-prefix check when both are globs
        pa = na.split("*", 1)[0].split("?", 1)[0].split("[", 1)[0].rstrip("/")
        pb = nb.split("*", 1)[0].split("?", 1)[0].split("[", 1)[0].rstrip("/")
        if not pa or not pb:
            return True
        return pa == pb or pa.startswith(pb + "/") or pb.startswith(pa + "/")
    return na.startswith(nb + "/") or nb.startswith(na + "/")


def _check_paths_overlap(a: str, b: str) -> bool:
    try:
        import cns_board as _cb  # type: ignore[import-not-found]
        return bool(_cb.paths_overlap(a, b))
    except Exception:
        return _paths_overlap_local(a, b)


def _is_private_path_token(path_val: str, scope: Mapping[str, Any]) -> bool:
    norm = _normalize_path_local(path_val).lower()
    if not norm:
        return False
    for pref in _LOCAL_PRIVATE_PATH_PREFIXES:
        if norm == pref or norm.startswith(pref + "/") or f"/{pref}/" in f"/{norm}/":
            return True
    if _streams_mod is not None and scope:
        try:
            if _streams_mod._path_matches_private_scope(path_val, dict(scope)):
                return True
        except Exception:
            pass
    return False


def _has_raw_secret(text: str) -> bool:
    if not text or cns_secret_patterns is None:
        return False
    try:
        return bool(cns_secret_patterns.has_raw_credential(text))
    except Exception:
        return False


def _check_lease_priv06_allowed(
    repo_root: Path,
    epic_id: str,
    card_id: str,
    owns_paths: Sequence[str],
    *,
    holder: str = "",
) -> None:
    """Fail-closed PRIV-06 + PRIV-08 guard before pushing any remote lease ref/payload."""
    scope: dict[str, Any] = {}
    if _streams_mod is not None and hasattr(_streams_mod, "collect_private_board_scope"):
        try:
            scope = dict(_streams_mod.collect_private_board_scope(repo_root) or {})
        except Exception:
            scope = {}

    if scope and _streams_mod is not None and hasattr(_streams_mod, "is_board_record_private"):
        probe_rec = {"epic": epic_id, "card": card_id, "owns_paths": list(owns_paths)}
        try:
            if _streams_mod.is_board_record_private(probe_rec, scope):
                raise RemoteLeasePermissionError(
                    f"PRIV-06 blocked remote lease push for private card {epic_id}/{card_id}",
                    code="priv06_private_lease_blocked",
                    details={"epic_id": epic_id, "card_id": card_id},
                )
        except RemoteLeasePermissionError:
            raise
        except Exception:
            pass

    priv_epics = {str(x).strip().lower() for x in (scope.get("priv_epic_names") or ()) if x}
    if epic_id.strip().lower() in priv_epics:
        raise RemoteLeasePermissionError(
            f"PRIV-06 blocked remote lease push for private epic {epic_id}",
            code="priv06_private_lease_blocked",
            details={"epic_id": epic_id, "card_id": card_id},
        )

    for p in owns_paths:
        if _is_private_path_token(p, scope):
            raise RemoteLeasePermissionError(
                f"PRIV-06 blocked remote lease push containing private path {p!r}",
                code="priv06_private_owns_path_blocked",
                details={"epic_id": epic_id, "card_id": card_id, "path": p},
            )
        if _has_raw_secret(p):
            raise RemoteLeasePermissionError(
                f"PRIV-08 blocked remote lease push: owns_paths contains a raw credential",
                code="priv08_secret_blocked",
                details={"epic_id": epic_id, "card_id": card_id},
            )

    if holder and _has_raw_secret(holder):
        raise RemoteLeasePermissionError(
            "PRIV-08 blocked remote lease push: holder contains a raw credential",
            code="priv08_secret_blocked",
        )


def _resolve_cas_retry_policy(cfg: Mapping[str, Any] | None = None) -> tuple[int, float, float]:
    """Resolve ``(max_retries, min_delay_s, max_delay_s)`` from ``cns_config`` with safe fallback."""
    if cns_config is not None and hasattr(cns_config, "load_leases_config"):
        try:
            lcfg = cns_config.load_leases_config(cfg)
            max_r = int(lcfg.get("cas_max_retries", CAS_MAX_RETRIES))
            min_d = float(lcfg.get("cas_retry_min_delay_seconds", CAS_RETRY_MIN_DELAY_SECONDS))
            max_d = float(lcfg.get("cas_retry_max_delay_seconds", CAS_RETRY_MAX_DELAY_SECONDS))
            return max(0, max_r), max(0.01, min_d), max(min_d, max_d)
        except Exception:  # noqa: BLE001
            pass
    return CAS_MAX_RETRIES, CAS_RETRY_MIN_DELAY_SECONDS, CAS_RETRY_MAX_DELAY_SECONDS


def _cas_backoff_delay(
    attempt_index: int,
    *,
    min_delay: float | None = None,
    max_delay: float | None = None,
) -> float:
    lo = CAS_RETRY_MIN_DELAY_SECONDS if min_delay is None else max(0.005, float(min_delay))
    hi_cap = CAS_RETRY_MAX_DELAY_SECONDS if max_delay is None else max(lo, float(max_delay))
    base = lo * (2 ** max(0, attempt_index))
    # Adaptive full-jitter exponential backoff scaled for 100-1,000 contenders
    hi = min(hi_cap, max(lo, base))
    return random.uniform(lo * 0.5, hi)


def _cache_ref_for(ref: str) -> str:
    clean = validate_lease_ref(ref)
    if clean.startswith(f"{LEASE_REF_PREFIX}/"):
        suffix = clean[len(f"{LEASE_REF_PREFIX}/"):]
        return f"{LEASE_CACHE_REF_PREFIX}/{suffix}"
    if clean.startswith(f"{LEGACY_LEASE_REF_PREFIX}/"):
        suffix = clean[len(f"{LEGACY_LEASE_REF_PREFIX}/"):]
        return f"{LEASE_CACHE_REF_PREFIX}/_legacy/{suffix}"
    raise RemoteLeaseValidationError(f"Unexpected lease ref prefix: {ref!r}", code="invalid_lease_ref")


# ---------------------------------------------------------------------------
# 1. Pure 256-State Finite Deterministic Gate (Lean 4 `decide` Ready)
# ---------------------------------------------------------------------------


def evaluate_remote_cas_lease_gate(
    op: str,
    remote_enabled: bool,
    cas_oid_matches: bool,
    lease_active_and_unexpired: bool,
    caller_matches_holder_and_token: bool,
    is_human_maintainer: bool,
    has_valid_reason: bool,
) -> str:
    """Evaluate the 256-state finite Remote Git CAS Lease authorization gate.

    Domain: ``op`` in ``REMOTE_CAS_LEASE_OPS`` (4) x 6 booleans (``2^6 = 64``) =
    exact ``256`` states, exported to Lean 4 ``RemoteCasLeaseGateMatrix.lean``.

    Safety invariants enforced across all 256 states:
      1. ``remote_enabled == False`` ALWAYS returns ``deny_remote_disabled``.
      2. ``cas_oid_matches == False`` ALWAYS denies (``deny_cas_conflict`` when
         remote is enabled).
      3. ``acquire`` NEVER steals an active, unexpired lease
         (``lease_active_and_unexpired == True`` -> ``deny_active_lease_held``).
      4. ``renew`` and ``release`` NEVER succeed when the lease is inactive/expired
         or when ``caller_matches_holder_and_token`` is False.
      5. ``revoke`` NEVER succeeds when ``is_human_maintainer`` is False
         (``deny_revoke_requires_human``) or ``has_valid_reason`` is False
         (``deny_missing_revoke_reason``).
    """
    if op not in REMOTE_CAS_LEASE_OPS:
        raise ValueError(
            f"Invalid remote CAS lease op {op!r}; expected one of {', '.join(REMOTE_CAS_LEASE_OPS)}"
        )

    if not bool(remote_enabled):
        return "deny_remote_disabled"
    if not bool(cas_oid_matches):
        return "deny_cas_conflict"

    if op == "acquire":
        if bool(lease_active_and_unexpired):
            return "deny_active_lease_held"
        return "allow_acquire"

    if op in ("renew", "release"):
        if not bool(lease_active_and_unexpired):
            return "deny_invalid_or_expired_lease"
        if not bool(caller_matches_holder_and_token):
            return "deny_holder_or_token_mismatch"
        return "allow_renew" if op == "renew" else "allow_release"

    # op == "revoke"
    if not bool(is_human_maintainer):
        return "deny_revoke_requires_human"
    if not bool(has_valid_reason):
        return "deny_missing_revoke_reason"
    return "allow_revoke"


# ---------------------------------------------------------------------------
# 2. Validation, Config & Data Model Helpers
# ---------------------------------------------------------------------------


def _has_control_or_space(value: str) -> bool:
    for ch in value:
        code = ord(ch)
        if code < 0x20 or (0x7F <= code <= 0x9F) or ch.isspace():
            return True
    return False


def _has_control_chars_only(value: str) -> bool:
    for ch in value:
        code = ord(ch)
        if code < 0x20 or (0x7F <= code <= 0x9F):
            return True
    return False


def _validate_ref_segment(raw: Any, label: str) -> str:
    if not isinstance(raw, str):
        raise RemoteLeaseValidationError(f"{label} must be a non-empty string", code=f"invalid_{label}")
    clean = raw.strip()
    if not clean:
        raise RemoteLeaseValidationError(f"{label} must be non-empty", code=f"invalid_{label}")
    if clean != raw:
        raise RemoteLeaseValidationError(
            f"{label} {raw!r} must not contain leading or trailing whitespace",
            code=f"invalid_{label}",
        )
    if _has_control_or_space(clean) or "\x00" in clean:
        raise RemoteLeaseValidationError(
            f"{label} {raw!r} contains disallowed whitespace or control characters",
            code=f"invalid_{label}",
        )
    if clean.startswith("-") or clean.startswith(".") or clean.endswith(".") or clean.endswith(".lock"):
        raise RemoteLeaseValidationError(
            f"{label} {raw!r} violates Git ref segment safety rules",
            code=f"invalid_{label}",
        )
    for bad in _FORBIDDEN_REF_SUBSTRINGS:
        if bad in clean:
            raise RemoteLeaseValidationError(
                f"{label} {raw!r} contains forbidden sequence {bad!r}",
                code=f"invalid_{label}",
            )
    if "/" in clean or not _SAFE_SEGMENT_RE.fullmatch(clean):
        raise RemoteLeaseValidationError(
            f"{label} {raw!r} must match {_SAFE_SEGMENT_RE.pattern}",
            code=f"invalid_{label}",
        )
    return clean


def lease_ref_for(epic_id: str, card_id: str) -> str:
    """Return canonical validated Git lease ref ``refs/cns/leases/<epic_id>/<card_id>``."""
    clean_epic = _validate_ref_segment(epic_id, "epic_id")
    clean_card = _validate_ref_segment(card_id, "card_id")
    ref = f"{LEASE_REF_PREFIX}/{clean_epic}/{clean_card}"
    return validate_lease_ref(ref)


def legacy_lease_ref_for(epic_id: str, card_id: str) -> str:
    """Return legacy dual-read Git lease ref ``refs/eos/leases/<epic_id>/<card_id>``."""
    clean_epic = _validate_ref_segment(epic_id, "epic_id")
    clean_card = _validate_ref_segment(card_id, "card_id")
    ref = f"{LEGACY_LEASE_REF_PREFIX}/{clean_epic}/{clean_card}"
    return validate_lease_ref(ref)


def _resolve_remote_lease_ref(
    repo_root: Path,
    remote: str,
    epic_id: str,
    card_id: str,
    *,
    timeout: float = GIT_TIMEOUT_SECONDS,
) -> tuple[str, str, bool]:
    """Dual-read canonical ``refs/cns/leases/*`` then legacy ``refs/eos/leases/*``.

    Queries both refs in a single ``git ls-remote`` round-trip. Returns
    ``(effective_ref, remote_oid, is_legacy)``. When neither exists on the
    remote, returns ``(canonical_ref, "", False)``.
    """
    canon_ref = lease_ref_for(epic_id, card_id)
    legacy_ref = legacy_lease_ref_for(epic_id, card_id)
    proc = _run_git(repo_root, ["ls-remote", remote, canon_ref, legacy_ref], timeout=timeout)
    if proc.returncode != 0:
        detail = _sanitize_error_urls((proc.stderr or proc.stdout or "").strip())
        raise RemoteLeaseOfflineError(
            f"Unable to reach Git remote {remote!r} for {canon_ref}: {detail}",
            code="remote_offline",
            details={"remote": remote, "ref": canon_ref, "returncode": proc.returncode},
        )
    found: dict[str, str] = {}
    for line in (proc.stdout or "").splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        oid = parts[0].strip().lower()
        rname = parts[1].strip()
        if not _HEX_OID_RE.fullmatch(oid):
            continue
        found[rname] = oid
    if canon_ref in found:
        return canon_ref, found[canon_ref], False
    if legacy_ref in found:
        return legacy_ref, found[legacy_ref], True
    return canon_ref, "", False


def validate_lease_ref(ref: Any) -> str:
    """Strictly validate a full ``refs/cns/leases/<epic_id>/<card_id>`` (or legacy ``refs/eos/leases/...``) ref."""
    if not isinstance(ref, str) or not ref:
        raise RemoteLeaseValidationError("Lease ref must be a non-empty string", code="invalid_lease_ref")
    if ref != ref.strip() or _has_control_or_space(ref) or "\x00" in ref:
        raise RemoteLeaseValidationError(
            f"Lease ref {ref!r} contains disallowed whitespace or control characters",
            code="invalid_lease_ref",
        )
    for bad in _FORBIDDEN_REF_SUBSTRINGS:
        if bad in ref:
            raise RemoteLeaseValidationError(
                f"Lease ref {ref!r} contains forbidden sequence {bad!r}",
                code="invalid_lease_ref",
            )
    parts = ref.split("/")
    if len(parts) != 5 or "/".join(parts[:3]) not in (LEASE_REF_PREFIX, LEGACY_LEASE_REF_PREFIX):
        raise RemoteLeaseValidationError(
            f"Lease ref {ref!r} must match {LEASE_REF_PREFIX}/<epic_id>/<card_id>",
            code="invalid_lease_ref",
        )
    _validate_ref_segment(parts[3], "epic_id")
    _validate_ref_segment(parts[4], "card_id")
    return ref


def validate_remote_name(remote: Any) -> str:
    """Strictly validate a Git remote name (blocks option injection and URL/path tricks)."""
    if not isinstance(remote, str):
        raise RemoteLeaseValidationError("remote must be a non-empty string", code="invalid_remote")
    clean = remote.strip()
    if not clean or clean != remote:
        raise RemoteLeaseValidationError(f"Invalid Git remote name {remote!r}", code="invalid_remote")
    if _has_control_or_space(clean) or "\x00" in clean or ".." in clean or clean.startswith("-"):
        raise RemoteLeaseValidationError(f"Unsafe Git remote name {remote!r}", code="invalid_remote")
    if not _SAFE_REMOTE_NAME_RE.fullmatch(clean):
        raise RemoteLeaseValidationError(f"Invalid Git remote name {remote!r}", code="invalid_remote")
    return clean


def _validate_actor_string(value: Any, label: str = "holder") -> str:
    if not isinstance(value, str):
        raise RemoteLeaseValidationError(f"{label} must be a non-empty string", code=f"invalid_{label}")
    clean = value.strip()
    if (
        not clean
        or clean != value
        or len(clean) > 64
        or _has_control_or_space(clean)
        or "\x00" in clean
        or _BIDI_AND_TAG_RE.search(clean)
        or not _STRICT_ACTOR_RE.fullmatch(clean)
    ):
        raise RemoteLeaseValidationError(
            f"Invalid {label} {value!r}; must match {_STRICT_ACTOR_RE.pattern}",
            code=f"invalid_{label}",
        )
    return clean


def _validate_reason(reason: Any) -> str:
    if not isinstance(reason, str):
        raise RemoteLeaseValidationError(
            "Non-empty revoke reason is required",
            code="deny_missing_revoke_reason",
        )
    clean = _sanitize_text_safe(reason).strip()
    if not clean or len(clean) > 512 or _has_control_chars_only(clean) or "\x00" in clean:
        raise RemoteLeaseValidationError(
            "Non-empty revoke reason without control characters is required",
            code="deny_missing_revoke_reason",
        )
    return clean


def _validate_ttl_seconds(ttl_seconds: Any, *, default: int = DEFAULT_LEASE_TTL_SECONDS) -> int:
    if ttl_seconds is None:
        return default
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
        raise RemoteLeaseValidationError(
            f"ttl_seconds must be an integer between {MIN_LEASE_TTL_SECONDS} and {MAX_LEASE_TTL_SECONDS}",
            code="invalid_ttl_seconds",
        )
    if ttl_seconds < MIN_LEASE_TTL_SECONDS or ttl_seconds > MAX_LEASE_TTL_SECONDS:
        raise RemoteLeaseValidationError(
            f"ttl_seconds={ttl_seconds} out of bounds [{MIN_LEASE_TTL_SECONDS}, {MAX_LEASE_TTL_SECONDS}]",
            code="invalid_ttl_seconds",
        )
    return int(ttl_seconds)


def _validate_fencing_token(token: Any) -> int:
    if isinstance(token, bool) or not isinstance(token, int) or token < 1:
        raise RemoteLeaseValidationError(
            f"fencing_token must be a positive integer (got {token!r})",
            code="invalid_fencing_token",
        )
    return int(token)


def _validate_now_epoch(now_epoch: Any) -> float:
    if now_epoch is None:
        return time.time()
    if isinstance(now_epoch, bool) or not isinstance(now_epoch, (int, float)):
        raise RemoteLeaseValidationError(f"now_epoch must be a finite number (got {now_epoch!r})", code="invalid_now_epoch")
    val = float(now_epoch)
    if not math.isfinite(val) or val < 0.0:
        raise RemoteLeaseValidationError(f"now_epoch must be finite and >= 0 (got {now_epoch!r})", code="invalid_now_epoch")
    return val


def _utc_iso(epoch_ts: float) -> str:
    return datetime.fromtimestamp(float(epoch_ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_epoch(raw: Any) -> float | None:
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
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _resolve_repo_root(repo_root: Path | str) -> Path:
    try:
        cand = Path(repo_root).expanduser()
        if cand.is_symlink():
            raise RemoteLeaseValidationError(
                f"Refusing symlinked repo_root: {repo_root}",
                code="symlink_repo_root",
            )
        resolved = cand.resolve()
    except RemoteLeaseValidationError:
        raise
    except OSError as exc:
        raise RemoteLeaseValidationError(f"Invalid repo_root {repo_root!r}: {exc}", code="invalid_repo_root") from exc
    if not resolved.is_dir():
        raise RemoteLeaseValidationError(f"repo_root is not a directory: {resolved}", code="invalid_repo_root")
    return resolved


def _parse_minimal_leases_yaml(path: Path) -> dict[str, Any]:
    """Pure-stdlib fallback parser for the ``leases:`` and ``team:`` blocks in ``cns_repo_config.yaml``."""
    root = path.parent.parent if path.parent.name in ("cns", "eos", "framework") else path.parent
    text = _read_text_for_git_meta(path, repo_root=root)
    if text is None:
        return {}
    lines = text.splitlines()
    leases_block: dict[str, Any] = {}
    team_block: dict[str, Any] = {}
    section = ""
    base_indent = 0
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0 and stripped.startswith("leases:"):
            section = "leases"
            base_indent = 0
            continue
        if indent == 0 and stripped.startswith("team:"):
            section = "team"
            base_indent = 0
            continue
        if not section:
            continue
        if indent <= base_indent:
            section = ""
            continue
        if ":" not in stripped:
            continue
        k, v = stripped.split(":", 1)
        key = k.strip()
        val = v.split("#", 1)[0].strip().strip("\"'")
        low = val.lower()
        if low == "true":
            parsed_val: Any = True
        elif low == "false":
            parsed_val = False
        elif re.fullmatch(r"-?\d+", val):
            parsed_val = int(val)
        else:
            parsed_val = val
        if section == "leases":
            leases_block[key] = parsed_val
        elif section == "team":
            team_block[key] = parsed_val
    out: dict[str, Any] = {}
    if leases_block:
        out["leases"] = leases_block
    if team_block:
        out["team"] = team_block
    return out


def load_remote_lease_config(
    repo_root: Path | str | None = None,
    *,
    cfg: Mapping[str, Any] | None = None,
    master_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Load optional ``leases:`` configuration (100% disabled/local-first by default in solo mode).

    In ``solo`` mode, ``remote_enabled`` and ``require_remote_lease`` default to ``False``.
    In ``team.mode == "multi_user"``, ``require_remote_lease`` defaults to ``True``
    (monotonically clamped by ``master_policy.yaml``).
    """
    raw_cfg: Mapping[str, Any] = {}
    if isinstance(cfg, Mapping):
        raw_cfg = cfg
    elif repo_root is not None:
        resolved = _resolve_repo_root(repo_root)
        loaded: dict[str, Any] = {}
        if cns_config is not None:
            loaded = cns_config.load_repo_config(repo_root=resolved)
        if not loaded:
            for cand in (
                resolved / "cns" / "cns_repo_config.yaml",
                resolved / "eos" / "cns_repo_config.yaml",
                resolved / "eos" / "eos_repo_config.yaml",
                resolved / "framework" / "cns_repo_config.yaml",
                resolved / "cns_repo_config.yaml",
            ):
                if cand.is_file() and not cand.is_symlink():
                    if cns_config is not None:
                        loaded = cns_config.load_repo_config(path=cand)
                    else:
                        loaded = _parse_minimal_leases_yaml(cand)
                    if loaded:
                        break
        raw_cfg = loaded

    if cns_config is not None:
        is_multi_user = cns_config.is_multi_user_mode(dict(raw_cfg) if isinstance(raw_cfg, Mapping) else None)
        mp_dict = cns_config._resolve_master_policy_for_clamp(
            dict(master_policy) if isinstance(master_policy, Mapping) else None
        )
    else:
        raw_team = raw_cfg.get("team") if isinstance(raw_cfg, Mapping) else None
        is_multi_user = isinstance(raw_team, Mapping) and str(raw_team.get("mode") or "").strip() == "multi_user"
        mp_dict = dict(master_policy) if isinstance(master_policy, Mapping) else {}

    raw_leases = raw_cfg.get("leases") if isinstance(raw_cfg, Mapping) else None
    leases_map = dict(raw_leases) if isinstance(raw_leases, Mapping) else {}
    mp_leases = dict(mp_dict.get("leases")) if isinstance(mp_dict.get("leases"), Mapping) else {}

    raw_req = leases_map.get("require_remote_lease")
    require_remote_lease = bool(raw_req) if isinstance(raw_req, bool) else bool(is_multi_user)
    if mp_leases.get("require_remote_lease") is True or mp_dict.get("require_remote_lease") is True:
        require_remote_lease = True

    raw_enabled = leases_map.get("remote_enabled")
    if isinstance(raw_enabled, bool):
        remote_enabled = bool(raw_enabled)
    else:
        remote_enabled = bool(require_remote_lease)
    if mp_leases.get("remote_enabled") is True or mp_leases.get("require_remote_lease") is True or mp_dict.get("require_remote_lease") is True:
        remote_enabled = True

    raw_fail_open = leases_map.get("fail_open_when_offline")
    fail_open_when_offline = bool(raw_fail_open) if isinstance(raw_fail_open, bool) else False
    fail_open_locked_false = False
    if mp_leases.get("fail_open_when_offline") is False or mp_dict.get("fail_open_when_offline") is False:
        fail_open_when_offline = False
        fail_open_locked_false = True
    if mp_leases.get("require_remote_lease") is True or mp_dict.get("require_remote_lease") is True:
        fail_open_when_offline = False

    raw_remote = leases_map.get("remote")
    remote = "origin"
    if isinstance(raw_remote, str) and raw_remote.strip():
        try:
            remote = validate_remote_name(raw_remote.strip())
        except RemoteLeaseValidationError:
            remote = "origin"

    raw_ttl = leases_map.get("ttl_seconds")
    default_ttl = DEFAULT_LEASE_TTL_SECONDS
    if isinstance(raw_ttl, int) and not isinstance(raw_ttl, bool):
        default_ttl = max(MIN_LEASE_TTL_SECONDS, min(MAX_LEASE_TTL_SECONDS, raw_ttl))
    raw_cloud_ttl = leases_map.get("cloud_ttl_seconds")
    default_cloud_ttl = DEFAULT_CLOUD_LEASE_TTL_SECONDS
    if isinstance(raw_cloud_ttl, int) and not isinstance(raw_cloud_ttl, bool):
        default_cloud_ttl = max(MIN_LEASE_TTL_SECONDS, min(MAX_LEASE_TTL_SECONDS, raw_cloud_ttl))
    mp_ttl = mp_leases.get("ttl_seconds")
    if isinstance(mp_ttl, int) and not isinstance(mp_ttl, bool):
        clamped_mp_ttl = max(MIN_LEASE_TTL_SECONDS, min(MAX_LEASE_TTL_SECONDS, mp_ttl))
        default_ttl = min(default_ttl, clamped_mp_ttl)
        default_cloud_ttl = min(default_cloud_ttl, clamped_mp_ttl)

    raw_skew = leases_map.get("skew_grace_seconds")
    skew_grace_seconds = DEFAULT_SKEW_GRACE_SECONDS
    if isinstance(raw_skew, int) and not isinstance(raw_skew, bool) and raw_skew >= 0:
        skew_grace_seconds = min(3600, int(raw_skew))
    raw_timeout = leases_map.get("timeout_seconds")
    timeout_seconds = DEFAULT_INTERACTIVE_TIMEOUT_SECONDS
    if isinstance(raw_timeout, (int, float)) and not isinstance(raw_timeout, bool) and raw_timeout > 0:
        timeout_seconds = min(120.0, float(raw_timeout))
    raw_ro_fallback = leases_map.get("read_only_fallback")
    read_only_fallback = bool(raw_ro_fallback) if isinstance(raw_ro_fallback, bool) else False

    return {
        "remote_enabled": remote_enabled,
        "require_remote_lease": require_remote_lease,
        "remote": remote,
        "ttl_seconds": default_ttl,
        "cloud_ttl_seconds": default_cloud_ttl,
        "skew_grace_seconds": skew_grace_seconds,
        "timeout_seconds": timeout_seconds,
        "read_only_fallback": read_only_fallback,
        "fail_open_when_offline": fail_open_when_offline,
        "fail_open_locked_false": fail_open_locked_false,
    }


@dataclass(frozen=True)
class RemoteLeaseRecord:
    """Immutable JSON-serializable remote Git CAS lease payload."""

    schema_version: int
    epic_id: str
    card_id: str
    holder: str
    fencing_token: int
    lease_id: str
    acquired_at: str
    renewed_at: str
    expires_at: str
    status: str
    revoked_by: str | None = None
    revoke_reason: str | None = None
    acquired_at_epoch: float | None = None
    renewed_at_epoch: float | None = None
    expires_at_epoch: float | None = None
    ttl_seconds: int | None = None
    released_at: str | None = None
    revoked_at: str | None = None
    owns_paths: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": int(self.schema_version),
            "epic_id": self.epic_id,
            "card_id": self.card_id,
            "holder": self.holder,
            "fencing_token": int(self.fencing_token),
            "lease_id": self.lease_id,
            "acquired_at": self.acquired_at,
            "renewed_at": self.renewed_at,
            "expires_at": self.expires_at,
            "status": self.status,
            "revoked_by": self.revoked_by,
            "revoke_reason": self.revoke_reason,
            "acquired_at_epoch": self.acquired_at_epoch,
            "renewed_at_epoch": self.renewed_at_epoch,
            "expires_at_epoch": self.expires_at_epoch,
            "ttl_seconds": self.ttl_seconds,
            "released_at": self.released_at,
            "revoked_at": self.revoked_at,
        }
        if self.owns_paths:
            out["owns_paths"] = list(self.owns_paths)
        return out

    @classmethod
    def from_dict(cls, raw: Any) -> "RemoteLeaseRecord":
        if not isinstance(raw, Mapping):
            raise RemoteLeaseStateError("Remote lease payload must be a JSON object", code="corrupt_lease_payload")
        sv = raw.get("schema_version")
        if isinstance(sv, bool) or not isinstance(sv, int) or sv != SCHEMA_VERSION:
            raise RemoteLeaseStateError(
                f"Unsupported remote lease schema_version {sv!r}",
                code="corrupt_lease_payload",
            )
        epic_id = _validate_ref_segment(raw.get("epic_id"), "epic_id")
        card_id = _validate_ref_segment(raw.get("card_id"), "card_id")
        holder = _validate_actor_string(raw.get("holder"), "holder")
        fencing_token = _validate_fencing_token(raw.get("fencing_token"))
        lease_id = raw.get("lease_id")
        if not isinstance(lease_id, str) or not lease_id.strip():
            raise RemoteLeaseStateError("Missing lease_id in remote lease payload", code="corrupt_lease_payload")
        status = raw.get("status")
        if not isinstance(status, str) or status not in LEASE_STATUSES:
            raise RemoteLeaseStateError(f"Invalid lease status {status!r}", code="corrupt_lease_payload")
        acquired_at = raw.get("acquired_at")
        renewed_at = raw.get("renewed_at")
        expires_at = raw.get("expires_at")
        if not all(isinstance(x, str) and x.strip() for x in (acquired_at, renewed_at, expires_at)):
            raise RemoteLeaseStateError("Missing timestamps in remote lease payload", code="corrupt_lease_payload")

        def _opt_epoch(val: Any) -> float | None:
            if val is None:
                return None
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                raise RemoteLeaseStateError(f"Corrupt epoch timestamp {val!r}", code="corrupt_lease_payload")
            return float(val)

        revoked_by = raw.get("revoked_by")
        if revoked_by is not None:
            revoked_by = _validate_actor_string(revoked_by, "revoked_by")
        revoke_reason = raw.get("revoke_reason")
        if revoke_reason is not None:
            if not isinstance(revoke_reason, str):
                raise RemoteLeaseStateError("Corrupt revoke_reason in remote lease payload", code="corrupt_lease_payload")
            revoke_reason = _sanitize_text_safe(revoke_reason)[:512]
        ttl_raw = raw.get("ttl_seconds")
        if ttl_raw is not None and (isinstance(ttl_raw, bool) or not isinstance(ttl_raw, int)):
            raise RemoteLeaseStateError("Corrupt ttl_seconds in remote lease payload", code="corrupt_lease_payload")
        raw_owns = raw.get("owns_paths")
        owns_tuple: tuple[str, ...] = ()
        if raw_owns is not None:
            if not isinstance(raw_owns, list):
                raise RemoteLeaseStateError("Corrupt owns_paths in remote lease payload", code="corrupt_lease_payload")
            owns_tuple = sanitize_owns_paths(raw_owns)

        return cls(
            schema_version=sv,
            epic_id=epic_id,
            card_id=card_id,
            holder=holder,
            fencing_token=fencing_token,
            lease_id=lease_id.strip(),
            acquired_at=str(acquired_at).strip(),
            renewed_at=str(renewed_at).strip(),
            expires_at=str(expires_at).strip(),
            status=status,
            revoked_by=revoked_by,
            revoke_reason=revoke_reason,
            acquired_at_epoch=_opt_epoch(raw.get("acquired_at_epoch")),
            renewed_at_epoch=_opt_epoch(raw.get("renewed_at_epoch")),
            expires_at_epoch=_opt_epoch(raw.get("expires_at_epoch")),
            ttl_seconds=ttl_raw,
            released_at=str(raw["released_at"]).strip() if isinstance(raw.get("released_at"), str) else None,
            revoked_at=str(raw["revoked_at"]).strip() if isinstance(raw.get("revoked_at"), str) else None,
            owns_paths=owns_tuple,
        )


def _is_lease_expired(lease: RemoteLeaseRecord, now: float, *, skew_grace_seconds: int = 0) -> bool:
    """Fail-closed expiry check with optional clock-skew grace margin before peer takeover."""
    exp_epoch = lease.expires_at_epoch
    if exp_epoch is None:
        exp_epoch = _parse_iso_epoch(lease.expires_at)
    if exp_epoch is None or not math.isfinite(exp_epoch):
        return True
    grace = max(0, int(skew_grace_seconds or 0))
    return float(now) >= float(exp_epoch) + float(grace)


def _detect_clock_skew_warning(ref: str, lease: RemoteLeaseRecord, now: float) -> dict[str, Any] | None:
    """Return a structured warning dict if remote timestamps lead the local clock."""
    candidates: list[float] = []
    for ep, iso_s in (
        (lease.renewed_at_epoch, lease.renewed_at),
        (lease.acquired_at_epoch, lease.acquired_at),
    ):
        val = ep if ep is not None else _parse_iso_epoch(iso_s)
        if val is not None and math.isfinite(val):
            candidates.append(float(val))
    if not candidates:
        return None
    max_remote_ts = max(candidates)
    skew = max_remote_ts - float(now)
    if skew > CLOCK_SKEW_WARN_THRESHOLD_SECONDS:
        return {
            "ref": ref,
            "epic_id": lease.epic_id,
            "card_id": lease.card_id,
            "skew_seconds": round(skew, 3),
            "remote_ts": _utc_iso(max_remote_ts),
            "local_ts": _utc_iso(now),
            "message": f"Remote lease {ref} timestamp leads local clock by {skew:.1f}s; check system clock sync.",
        }
    return None


# ---------------------------------------------------------------------------
# 3. Git CAS Plumbing Helpers (Zero Working-Tree Mutation)
# ---------------------------------------------------------------------------


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_AUTHOR_NAME", "cns-lease")
    env.setdefault("GIT_AUTHOR_EMAIL", "cns-lease@local")
    env.setdefault("GIT_COMMITTER_NAME", "cns-lease")
    env.setdefault("GIT_COMMITTER_EMAIL", "cns-lease@local")
    return env


def _run_git(
    repo_root: Path,
    args: list[str],
    *,
    input_text: str | None = None,
    timeout: float = GIT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-C", str(repo_root), *_GIT_PLUMBING_SAFE_FLAGS, *args]
    try:
        return subprocess.run(
            cmd,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RemoteLeaseOfflineError(
            f"Git command timed out after {timeout}s ({' '.join(args[:2])})",
            code="git_timeout",
        ) from exc
    except OSError as exc:
        raise RemoteLeaseOfflineError(
            f"Failed to execute git ({' '.join(args[:2])}): {exc}",
            code="git_exec_failed",
        ) from exc


def _run_git_bytes(
    repo_root: Path,
    args: list[str],
    *,
    input_bytes: bytes | None = None,
    timeout: float = GIT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[bytes]:
    cmd = ["git", "-C", str(repo_root), *_GIT_PLUMBING_SAFE_FLAGS, *args]
    try:
        return subprocess.run(
            cmd,
            input=input_bytes,
            capture_output=True,
            timeout=timeout,
            check=False,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RemoteLeaseOfflineError(
            f"Git command timed out after {timeout}s ({' '.join(args[:2])})",
            code="git_timeout",
        ) from exc
    except OSError as exc:
        raise RemoteLeaseOfflineError(
            f"Failed to execute git ({' '.join(args[:2])}): {exc}",
            code="git_exec_failed",
        ) from exc


def _ls_remote_lease_oid(repo_root: Path, remote: str, ref: str) -> str:
    """Query remote OID for ``ref`` via ``git ls-remote``. Returns ``""`` if absent."""
    proc = _run_git(repo_root, ["ls-remote", remote, ref])
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RemoteLeaseOfflineError(
            f"Unable to reach Git remote {remote!r} for {ref}: {detail}",
            code="remote_offline",
            details={"remote": remote, "ref": ref, "returncode": proc.returncode},
        )
    out = proc.stdout.strip()
    if not out:
        return ""
    for line in out.splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[1].strip() == ref:
            oid = parts[0].strip().lower()
            if not _HEX_OID_RE.fullmatch(oid):
                raise RemoteLeaseStateError(
                    f"Invalid remote OID {oid!r} returned by git ls-remote",
                    code="corrupt_remote_oid",
                )
            return oid
    return ""


def _ls_remote_lease_refs(
    repo_root: Path,
    remote: str,
    pattern: str,
) -> list[tuple[str, str]]:
    """Query remote lease refs matching ``pattern`` via ``git ls-remote``.

    Returns validated ``(ref, oid)`` pairs in sorted ref order. Fails closed
    with ``RemoteLeaseOfflineError`` when the remote is unreachable.
    """
    proc = _run_git(repo_root, ["ls-remote", remote, pattern])
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RemoteLeaseOfflineError(
            f"Unable to reach Git remote {remote!r} for {pattern}: {detail}",
            code="remote_offline",
            details={"remote": remote, "pattern": pattern, "returncode": proc.returncode},
        )
    refs: list[tuple[str, str]] = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        oid = parts[0].strip().lower()
        ref = parts[1].strip()
        if not _HEX_OID_RE.fullmatch(oid):
            continue
        try:
            clean_ref = validate_lease_ref(ref)
        except RemoteLeaseValidationError:
            continue
        refs.append((clean_ref, oid))
    refs.sort(key=lambda item: item[0])
    return refs


def _fetch_and_parse_lease(
    repo_root: Path,
    remote: str,
    ref: str,
    expected_oid: str,
    *,
    expected_epic_id: str | None = None,
    expected_card_id: str | None = None,
    timeout: float = GIT_TIMEOUT_SECONDS,
) -> RemoteLeaseRecord:
    """Fetch remote lease commit object into rooted ``refs/cns/_cache/leases/*`` and parse payload."""
    clean_ref = validate_lease_ref(ref)
    ref_parts = clean_ref.split("/")
    ref_epic, ref_card = ref_parts[3], ref_parts[4]
    clean_epic = _validate_ref_segment(expected_epic_id, "epic_id") if expected_epic_id is not None else ref_epic
    clean_card = _validate_ref_segment(expected_card_id, "card_id") if expected_card_id is not None else ref_card
    if clean_epic != ref_epic or clean_card != ref_card:
        raise RemoteLeaseStateError(
            f"Remote lease ref {clean_ref} does not match expected {clean_epic}/{clean_card}",
            code="lease_identity_mismatch",
            details={
                "ref": clean_ref,
                "expected_epic_id": clean_epic,
                "expected_card_id": clean_card,
                "ref_epic_id": ref_epic,
                "ref_card_id": ref_card,
            },
        )
    cache_ref = _cache_ref_for(clean_ref)
    fetch_proc = _run_git(
        repo_root,
        ["fetch", "--no-tags", "--force", remote, f"+{clean_ref}:{cache_ref}"],
        timeout=timeout,
    )
    if fetch_proc.returncode != 0:
        detail = _sanitize_error_urls((fetch_proc.stderr or fetch_proc.stdout or "").strip())
        raise RemoteLeaseOfflineError(
            f"Failed to fetch remote lease {clean_ref} from {remote!r}: {detail}",
            code="remote_offline",
            details={"remote": remote, "ref": clean_ref, "returncode": fetch_proc.returncode},
        )
    blob_spec = f"{expected_oid}:{LEASE_BLOB_FILENAME}"
    chk_proc = _run_git(repo_root, ["cat-file", "--batch-check"], input_text=blob_spec + "\n", timeout=timeout)
    if chk_proc.returncode != 0:
        detail = (chk_proc.stderr or chk_proc.stdout or "").strip()
        raise RemoteLeaseStateError(
            f"Remote lease commit {expected_oid[:12]} check failed: {detail}",
            code="corrupt_lease_payload",
        )
    chk_line = (chk_proc.stdout or "").strip()
    if not chk_line or chk_line.endswith(" missing"):
        raise RemoteLeaseStateError(
            f"Remote lease commit {expected_oid[:12]} missing {LEASE_BLOB_FILENAME}",
            code="corrupt_lease_payload",
        )
    chk_parts = chk_line.split()
    if len(chk_parts) < 3 or chk_parts[1] != "blob":
        raise RemoteLeaseStateError(
            f"Remote lease commit {expected_oid[:12]} {LEASE_BLOB_FILENAME} is not a blob",
            code="corrupt_lease_payload",
        )
    try:
        blob_size = int(chk_parts[2])
    except ValueError as exc:
        raise RemoteLeaseStateError(
            f"Remote lease commit {expected_oid[:12]} returned invalid blob size",
            code="corrupt_lease_payload",
        ) from exc
    if blob_size > MAX_LEASE_BLOB_BYTES:
        raise RemoteLeaseStateError(
            f"Remote lease blob {clean_ref} ({blob_size} bytes) exceeds {MAX_LEASE_BLOB_BYTES}-byte limit",
            code="oversized_lease_blob",
            details={"ref": clean_ref, "size": blob_size, "limit": MAX_LEASE_BLOB_BYTES},
        )

    cat_proc = _run_git(repo_root, ["cat-file", "-p", blob_spec], timeout=timeout)
    if cat_proc.returncode != 0:
        detail = (cat_proc.stderr or cat_proc.stdout or "").strip()
        raise RemoteLeaseStateError(
            f"Remote lease commit {expected_oid[:12]} missing {LEASE_BLOB_FILENAME}: {detail}",
            code="corrupt_lease_payload",
        )
    if len(cat_proc.stdout.encode("utf-8", errors="replace")) > MAX_LEASE_BLOB_BYTES:
        raise RemoteLeaseStateError(
            f"Remote lease blob {clean_ref} exceeds {MAX_LEASE_BLOB_BYTES}-byte limit",
            code="oversized_lease_blob",
        )
    try:
        parsed = json.loads(cat_proc.stdout)
    except json.JSONDecodeError as exc:
        raise RemoteLeaseStateError(
            f"Corrupt JSON in remote lease {clean_ref} ({expected_oid[:12]}): {exc}",
            code="corrupt_lease_payload",
        ) from exc
    record = RemoteLeaseRecord.from_dict(parsed)
    if record.epic_id != clean_epic or record.card_id != clean_card:
        raise RemoteLeaseStateError(
            f"Remote lease payload identity mismatch on {clean_ref}: "
            f"expected {clean_epic}/{clean_card}, got {record.epic_id}/{record.card_id}",
            code="lease_identity_mismatch",
            details={
                "ref": clean_ref,
                "expected_epic_id": clean_epic,
                "expected_card_id": clean_card,
                "payload_epic_id": record.epic_id,
                "payload_card_id": record.card_id,
            },
        )
    return record


def _create_lease_commit(
    repo_root: Path,
    payload: RemoteLeaseRecord,
    *,
    parent_oid: str,
    commit_message: str,
) -> str:
    """Create Git blob + single-entry tree + commit object with zero working-tree mutation."""
    canonical_json = json.dumps(payload.to_dict(), indent=2, sort_keys=True) + "\n"
    blob_proc = _run_git(repo_root, ["hash-object", "-w", "--stdin"], input_text=canonical_json)
    if blob_proc.returncode != 0:
        raise RemoteLeaseStateError(
            f"git hash-object failed: {(blob_proc.stderr or '').strip()}",
            code="git_object_write_failed",
        )
    blob_oid = blob_proc.stdout.strip().lower()
    if not _HEX_OID_RE.fullmatch(blob_oid):
        raise RemoteLeaseStateError(f"Unexpected blob OID {blob_oid!r}", code="git_object_write_failed")

    tree_input = f"100644 blob {blob_oid}\t{LEASE_BLOB_FILENAME}\n"
    tree_proc = _run_git(repo_root, ["mktree"], input_text=tree_input)
    if tree_proc.returncode != 0:
        raise RemoteLeaseStateError(
            f"git mktree failed: {(tree_proc.stderr or '').strip()}",
            code="git_object_write_failed",
        )
    tree_oid = tree_proc.stdout.strip().lower()
    if not _HEX_OID_RE.fullmatch(tree_oid):
        raise RemoteLeaseStateError(f"Unexpected tree OID {tree_oid!r}", code="git_object_write_failed")

    commit_args = ["commit-tree", tree_oid]
    if parent_oid:
        commit_args.extend(["-p", parent_oid])
    commit_args.extend(["-m", commit_message])
    commit_proc = _run_git(repo_root, commit_args)
    if commit_proc.returncode != 0:
        raise RemoteLeaseStateError(
            f"git commit-tree failed: {(commit_proc.stderr or '').strip()}",
            code="git_object_write_failed",
        )
    commit_oid = commit_proc.stdout.strip().lower()
    if not _HEX_OID_RE.fullmatch(commit_oid):
        raise RemoteLeaseStateError(f"Unexpected commit OID {commit_oid!r}", code="git_object_write_failed")
    return commit_oid


def _classify_push_error(
    combined: str,
    *,
    remote: str,
    ref: str,
    expected_old_oid: str,
    returncode: int,
    details: dict[str, Any],
) -> RemoteLeaseError:
    sanitized = _sanitize_error_urls(combined)
    lowered = sanitized.lower()
    if any(tok in lowered for tok in _ATOMIC_UNSUPPORTED_TOKENS):
        return RemoteLeaseAtomicUnsupportedError(
            f"Remote {remote!r} does not support --atomic push: {sanitized}",
            code="atomic_unsupported",
            details={**details, "returncode": returncode},
        )
    if any(tok in lowered for tok in _PERMISSION_DENIED_TOKENS) or _HTTP_403_TOKEN_RE.search(lowered):
        return RemoteLeasePermissionError(
            f"Remote lease push denied on {remote!r} ({ref}): {sanitized}",
            code="permission_denied",
            details={**details, "returncode": returncode},
        )
    if any(tok in lowered for tok in _CAS_CONFLICT_TOKENS):
        return LeaseConflictError(
            f"Remote lease CAS conflict on {ref} (expected_oid={expected_old_oid or '<absent>'}): {sanitized}",
            code="cas_conflict",
            details=details,
        )
    return RemoteLeaseOfflineError(
        f"Remote lease push to {remote!r} ({ref}) failed: {sanitized}",
        code="remote_push_failed",
        details={**details, "returncode": returncode},
    )


def _push_lease_cas(
    repo_root: Path,
    *,
    remote: str,
    ref: str,
    commit_oid: str,
    expected_old_oid: str,
    delete_legacy_ref: str | None = None,
    expected_legacy_oid: str | None = None,
    timeout: float = GIT_TIMEOUT_SECONDS,
) -> None:
    """Atomically push ``commit_oid`` to ``ref`` guarded by ``--force-with-lease=<ref>:<expected_old_oid>``.

    When ``delete_legacy_ref`` is provided (expired/released legacy ref takeover),
    uses ``git push --atomic`` to create/update ``ref`` AND delete
    ``delete_legacy_ref`` guarded by ``--force-with-lease=<delete_legacy_ref>:<expected_legacy_oid>``
    in a single server transaction so concurrent legacy renew/revoke aborts both updates.
    If the remote does not support ``--atomic``, falls back to sequential CAS push + delete.
    """
    args = ["push"]
    refspecs = [f"{commit_oid}:{ref}"]
    cas_args = [f"--force-with-lease={ref}:{expected_old_oid}"]
    clean_legacy_ref: str | None = None
    clean_legacy_oid: str | None = None
    if delete_legacy_ref:
        clean_legacy_ref = validate_lease_ref(delete_legacy_ref)
        clean_legacy_oid = str(expected_legacy_oid or "").strip().lower()
        if not _HEX_OID_RE.fullmatch(clean_legacy_oid):
            raise RemoteLeaseValidationError(
                f"Expected valid hex OID for atomic legacy lease deletion of {clean_legacy_ref}",
                code="invalid_expected_legacy_oid",
            )
        args.append("--atomic")
        refspecs.append(f":{clean_legacy_ref}")
        cas_args.append(f"--force-with-lease={clean_legacy_ref}:{clean_legacy_oid}")
    args.append(remote)
    args.extend(refspecs)
    args.extend(cas_args)
    proc = _run_git(repo_root, args, timeout=timeout)
    if proc.returncode == 0:
        return
    combined = f"{proc.stdout}\n{proc.stderr}".strip()
    details: dict[str, Any] = {"ref": ref, "remote": remote, "expected_oid": expected_old_oid}
    if clean_legacy_ref is not None:
        details["legacy_ref"] = clean_legacy_ref
        details["expected_legacy_oid"] = clean_legacy_oid
    err = _classify_push_error(
        combined,
        remote=remote,
        ref=ref,
        expected_old_oid=expected_old_oid,
        returncode=proc.returncode,
        details=details,
    )
    if isinstance(err, RemoteLeaseAtomicUnsupportedError) and clean_legacy_ref and clean_legacy_oid:
        # Fallback when remote lacks --atomic: CAS-push canonical ref, then CAS-delete legacy ref
        p1 = _run_git(
            repo_root,
            ["push", remote, f"{commit_oid}:{ref}", f"--force-with-lease={ref}:{expected_old_oid}"],
            timeout=timeout,
        )
        if p1.returncode != 0:
            raise _classify_push_error(
                f"{p1.stdout}\n{p1.stderr}".strip(),
                remote=remote,
                ref=ref,
                expected_old_oid=expected_old_oid,
                returncode=p1.returncode,
                details=details,
            )
        p2 = _run_git(
            repo_root,
            ["push", remote, f":{clean_legacy_ref}", f"--force-with-lease={clean_legacy_ref}:{clean_legacy_oid}"],
            timeout=timeout,
        )
        if p2.returncode != 0:
            raise _classify_push_error(
                f"{p2.stdout}\n{p2.stderr}".strip(),
                remote=remote,
                ref=clean_legacy_ref,
                expected_old_oid=clean_legacy_oid,
                returncode=p2.returncode,
                details=details,
            )
        return
    raise err


def _disabled_response(
    *,
    op: str,
    epic_id: str,
    card_id: str,
    ref: str,
    remote: str,
) -> dict[str, Any]:
    return {
        "ok": False,
        "mutated": False,
        "op": op,
        "decision": "deny_remote_disabled",
        "remote_enabled": False,
        "fallback": "local_only",
        "epic_id": epic_id,
        "card_id": card_id,
        "ref": ref,
        "remote": remote,
        "reason": "Remote CAS leases are disabled (leases.remote_enabled: false); operating in local-first mode.",
    }


def _resolve_effective_enabled(
    resolved_root: Path,
    remote_enabled: bool | None,
) -> tuple[bool, dict[str, Any]]:
    cfg = load_remote_lease_config(resolved_root)
    if remote_enabled is not None:
        if not isinstance(remote_enabled, bool):
            raise RemoteLeaseValidationError("remote_enabled override must be a boolean", code="invalid_remote_enabled")
        return remote_enabled, cfg
    return bool(cfg["remote_enabled"]), cfg


def _resolve_effective_remote_and_ttl(
    cfg: Mapping[str, Any],
    *,
    remote: str | None = None,
    ttl_seconds: int | None = None,
) -> tuple[str, int]:
    """Resolve ``remote`` and ``ttl_seconds`` from explicit args or loaded repo config."""
    raw_remote = (cfg.get("remote") or "origin") if remote is None else remote
    clean_remote = validate_remote_name(raw_remote)
    raw_ttl = cfg.get("ttl_seconds") if ttl_seconds is None else ttl_seconds
    eff_ttl = _validate_ttl_seconds(raw_ttl, default=DEFAULT_LEASE_TTL_SECONDS)
    return clean_remote, eff_ttl


# ---------------------------------------------------------------------------
# 4. Public Remote Git CAS Lease Operations
# ---------------------------------------------------------------------------


def _ls_remote_all_lease_refs(
    repo_root: Path,
    remote: str,
    *,
    include_legacy: bool = True,
    timeout: float = GIT_TIMEOUT_SECONDS,
) -> list[tuple[str, str, bool]]:
    """Query canonical + legacy lease refs in a single ``git ls-remote`` round-trip."""
    patterns = [f"{LEASE_REF_PREFIX}/*"]
    if include_legacy:
        patterns.append(f"{LEGACY_LEASE_REF_PREFIX}/*")
    proc = _run_git(repo_root, ["ls-remote", remote, *patterns], timeout=timeout)
    if proc.returncode != 0:
        detail = _sanitize_error_urls((proc.stderr or proc.stdout or "").strip())
        raise RemoteLeaseOfflineError(
            f"Unable to reach Git remote {remote!r} for lease refs: {detail}",
            code="remote_offline",
            details={"remote": remote, "returncode": proc.returncode},
        )
    seen: set[str] = set()
    refs: list[tuple[str, str, bool]] = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        oid = parts[0].strip().lower()
        raw_ref = parts[1].strip()
        if not _HEX_OID_RE.fullmatch(oid):
            continue
        try:
            clean_ref = validate_lease_ref(raw_ref)
        except RemoteLeaseValidationError:
            continue
        if clean_ref in seen:
            continue
        seen.add(clean_ref)
        is_leg = clean_ref.startswith(f"{LEGACY_LEASE_REF_PREFIX}/")
        refs.append((clean_ref, oid, is_leg))
    refs.sort(key=lambda item: item[0])
    return refs


def _read_local_lease_cache_oids(repo_root: Path, *, timeout: float = GIT_TIMEOUT_SECONDS) -> dict[str, str]:
    """Return ``{cache_ref: oid}`` from local rooted ``refs/cns/_cache/leases/*``."""
    proc = _run_git(
        repo_root,
        ["for-each-ref", "--format=%(refname) %(objectname)", f"{LEASE_CACHE_REF_PREFIX}/"],
        timeout=timeout,
    )
    if proc.returncode != 0:
        return {}
    out: dict[str, str] = {}
    for line in (proc.stdout or "").splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and _HEX_OID_RE.fullmatch(parts[1].lower()):
            out[parts[0]] = parts[1].lower()
    return out


def _batch_read_lease_records(
    repo_root: Path,
    entries: list[tuple[str, str, bool]],
    *,
    timeout: float = GIT_TIMEOUT_SECONDS,
) -> tuple[list[tuple[str, str, bool, RemoteLeaseRecord]], list[dict[str, Any]]]:
    """Read ``lease.json`` blobs in batch via ``cat-file --batch-check`` (<=64 KiB) + ``cat-file --batch``."""
    if not entries:
        return [], []
    specs = [f"{oid}:{LEASE_BLOB_FILENAME}" for _, oid, _ in entries]
    chk_input = ("\n".join(specs) + "\n").encode("utf-8")
    chk = _run_git_bytes(repo_root, ["cat-file", "--batch-check"], input_bytes=chk_input, timeout=timeout)
    if chk.returncode != 0:
        raise RemoteLeaseStateError(
            f"git cat-file --batch-check failed: {chk.stderr.decode('utf-8', errors='replace').strip()}",
            code="cat_file_failed",
        )
    chk_lines = chk.stdout.decode("utf-8", errors="replace").splitlines()
    valid_entries: list[tuple[str, str, bool, str]] = []
    corrupt: list[dict[str, Any]] = []
    for (ref, oid, is_leg), line in zip(entries, chk_lines):
        parts_ref = ref.split("/")
        ref_epic, ref_card = parts_ref[3], parts_ref[4]
        if line.endswith(" missing"):
            corrupt.append({
                "epic_id": ref_epic,
                "card_id": ref_card,
                "ref": ref,
                "remote_oid": oid,
                "is_legacy": is_leg,
                "status": "corrupt",
                "code": "corrupt_lease_payload",
                "error": f"Missing {LEASE_BLOB_FILENAME}",
            })
            continue
        p = line.split()
        if len(p) < 3 or p[1] != "blob":
            corrupt.append({
                "epic_id": ref_epic,
                "card_id": ref_card,
                "ref": ref,
                "remote_oid": oid,
                "is_legacy": is_leg,
                "status": "corrupt",
                "code": "corrupt_lease_payload",
                "error": f"{LEASE_BLOB_FILENAME} is not a blob",
            })
            continue
        try:
            size = int(p[2])
        except ValueError:
            corrupt.append({
                "epic_id": ref_epic,
                "card_id": ref_card,
                "ref": ref,
                "remote_oid": oid,
                "is_legacy": is_leg,
                "status": "corrupt",
                "code": "corrupt_lease_payload",
                "error": "Invalid blob size",
            })
            continue
        if size > MAX_LEASE_BLOB_BYTES:
            corrupt.append({
                "epic_id": ref_epic,
                "card_id": ref_card,
                "ref": ref,
                "remote_oid": oid,
                "is_legacy": is_leg,
                "status": "corrupt",
                "code": "oversized_lease_blob",
                "error": f"Blob size {size} exceeds {MAX_LEASE_BLOB_BYTES}-byte cap",
            })
            continue
        valid_entries.append((ref, oid, is_leg, f"{oid}:{LEASE_BLOB_FILENAME}"))

    if not valid_entries:
        return [], corrupt

    bat_input = ("\n".join(item[3] for item in valid_entries) + "\n").encode("utf-8")
    bat = _run_git_bytes(repo_root, ["cat-file", "--batch"], input_bytes=bat_input, timeout=timeout)
    if bat.returncode != 0:
        raise RemoteLeaseStateError(
            f"git cat-file --batch failed: {bat.stderr.decode('utf-8', errors='replace').strip()}",
            code="cat_file_failed",
        )
    raw = bat.stdout
    pos = 0
    records: list[tuple[str, str, bool, RemoteLeaseRecord]] = []
    for ref, oid, is_leg, _spec in valid_entries:
        parts_ref = ref.split("/")
        ref_epic, ref_card = parts_ref[3], parts_ref[4]
        nl = raw.find(b"\n", pos)
        if nl == -1:
            break
        hdr = raw[pos:nl].decode("utf-8", errors="replace")
        pos = nl + 1
        if hdr.endswith(" missing"):
            continue
        hparts = hdr.split()
        if len(hparts) < 3:
            continue
        try:
            size = int(hparts[2])
        except ValueError:
            continue
        data = raw[pos : pos + size]
        pos += size
        if pos < len(raw) and raw[pos : pos + 1] == b"\n":
            pos += 1
        if len(data) > MAX_LEASE_BLOB_BYTES:
            corrupt.append({
                "epic_id": ref_epic,
                "card_id": ref_card,
                "ref": ref,
                "remote_oid": oid,
                "is_legacy": is_leg,
                "status": "corrupt",
                "code": "oversized_lease_blob",
                "error": f"Blob exceeds {MAX_LEASE_BLOB_BYTES}-byte cap",
            })
            continue
        try:
            parsed = json.loads(data.decode("utf-8"))
            rec = RemoteLeaseRecord.from_dict(parsed)
            if rec.epic_id != ref_epic or rec.card_id != ref_card:
                raise RemoteLeaseStateError(
                    f"Remote lease payload identity mismatch on {ref}",
                    code="lease_identity_mismatch",
                )
        except (UnicodeDecodeError, json.JSONDecodeError, RemoteLeaseError) as exc:
            corrupt.append({
                "epic_id": ref_epic,
                "card_id": ref_card,
                "ref": ref,
                "remote_oid": oid,
                "is_legacy": is_leg,
                "status": "corrupt",
                "code": getattr(exc, "code", "corrupt_lease_payload"),
                "error": str(exc),
            })
            continue
        records.append((ref, oid, is_leg, rec))
    return records, corrupt


def list_remote_leases_batched(
    repo_root: Path | str,
    *,
    remote: str = "origin",
    timeout_seconds: float | None = None,
    now_epoch: float | None = None,
    skew_grace_seconds: int = DEFAULT_SKEW_GRACE_SECONDS,
    include_legacy: bool = True,
    remote_enabled: bool | None = None,
) -> dict[str, Any]:
    """Batch-list remote CAS leases with a single ``ls-remote``, incremental fetch, and ``cat-file --batch``.

    Skips unchanged OIDs already cached under ``refs/cns/_cache/leases/*``, enforces
    the 64 KiB blob cap before reading, and reports clock-skew warnings and fenced
    summaries without mutating the working tree.
    """
    resolved_root = _resolve_repo_root(repo_root)
    clean_remote = validate_remote_name(remote)
    now = _validate_now_epoch(now_epoch)
    cfg = load_remote_lease_config(resolved_root)
    eff_timeout = float(timeout_seconds) if timeout_seconds is not None else float(cfg.get("timeout_seconds") or DEFAULT_INTERACTIVE_TIMEOUT_SECONDS)

    if remote_enabled is False:
        return {
            "ok": True,
            "remote_enabled": False,
            "read_only": False,
            "offline": False,
            "error": None,
            "leases": [],
            "active": [],
            "corrupt": [],
            "clock_skew_warnings": [],
        }

    sync_state = read_sync_state(resolved_root)
    offline_until = sync_state.get("offline_until")
    if isinstance(offline_until, (int, float)) and now < float(offline_until):
        return {
            "ok": False,
            "remote_enabled": bool(cfg["remote_enabled"] if remote_enabled is None else remote_enabled),
            "read_only": bool(sync_state.get("remote_writable") is False),
            "offline": True,
            "error": f"Remote {clean_remote!r} circuit breaker open (offline until {_utc_iso(float(offline_until))})",
            "leases": [],
            "active": [],
            "corrupt": [],
            "clock_skew_warnings": [],
        }

    if not _has_git_remote_offline(resolved_root, clean_remote):
        return {
            "ok": True,
            "remote_enabled": bool(cfg["remote_enabled"] if remote_enabled is None else remote_enabled),
            "read_only": True,
            "offline": True,
            "error": f"No Git remote {clean_remote!r} configured in .git/config",
            "leases": [],
            "active": [],
            "corrupt": [],
            "clock_skew_warnings": [],
        }

    try:
        discovered = _ls_remote_all_lease_refs(
            resolved_root,
            clean_remote,
            include_legacy=include_legacy,
            timeout=eff_timeout,
        )
    except RemoteLeaseOfflineError as exc:
        _update_sync_state(
            resolved_root,
            {
                "offline_until": now + OFFLINE_CIRCUIT_BREAKER_SECONDS,
                "last_error": _sanitize_error_urls(str(exc)),
                "last_checked_at": _utc_iso(now),
            },
        )
        return {
            "ok": False,
            "remote_enabled": bool(cfg["remote_enabled"] if remote_enabled is None else remote_enabled),
            "read_only": bool(sync_state.get("remote_writable") is False),
            "offline": True,
            "error": _sanitize_error_urls(str(exc)),
            "code": exc.code,
            "leases": [],
            "active": [],
            "corrupt": [],
            "clock_skew_warnings": [],
        }

    cached_oids = _read_local_lease_cache_oids(resolved_root, timeout=eff_timeout)
    to_fetch: list[str] = []
    for ref, oid, _is_leg in discovered:
        cref = _cache_ref_for(ref)
        if cached_oids.get(cref) != oid:
            to_fetch.append(f"+{ref}:{cref}")

    if to_fetch:
        fetch_proc = _run_git(
            resolved_root,
            ["fetch", "--no-tags", "--force", "--stdin", clean_remote],
            input_text="\n".join(to_fetch) + "\n",
            timeout=eff_timeout,
        )
        if fetch_proc.returncode != 0:
            # Older git versions without --stdin fallback: pass refspecs as args in bounded batches
            detail = (fetch_proc.stderr or fetch_proc.stdout or "").strip()
            if "unknown option" in detail.lower() or "usage:" in detail.lower():
                for i in range(0, len(to_fetch), 64):
                    chunk = to_fetch[i : i + 64]
                    f2 = _run_git(
                        resolved_root,
                        ["fetch", "--no-tags", "--force", clean_remote, *chunk],
                        timeout=eff_timeout,
                    )
                    if f2.returncode != 0:
                        d2 = _sanitize_error_urls((f2.stderr or f2.stdout or "").strip())
                        return {
                            "ok": False,
                            "remote_enabled": bool(cfg["remote_enabled"] if remote_enabled is None else remote_enabled),
                            "read_only": bool(sync_state.get("remote_writable") is False),
                            "offline": True,
                            "error": f"Failed to batch-fetch remote leases: {d2}",
                            "leases": [],
                            "active": [],
                            "corrupt": [],
                            "clock_skew_warnings": [],
                        }
            else:
                d_clean = _sanitize_error_urls(detail)
                return {
                    "ok": False,
                    "remote_enabled": bool(cfg["remote_enabled"] if remote_enabled is None else remote_enabled),
                    "read_only": bool(sync_state.get("remote_writable") is False),
                    "offline": True,
                    "error": f"Failed to batch-fetch remote leases: {d_clean}",
                    "leases": [],
                    "active": [],
                    "corrupt": [],
                    "clock_skew_warnings": [],
                }

    records, corrupt_rows = _batch_read_lease_records(resolved_root, discovered, timeout=eff_timeout)
    leases_out: list[dict[str, Any]] = []
    active_out: list[dict[str, Any]] = []
    skew_warnings: list[dict[str, Any]] = []

    for ref, oid, is_leg, rec in records:
        warn = _detect_clock_skew_warning(ref, rec, now)
        if warn is not None:
            skew_warnings.append(warn)
        strict_expired = _is_lease_expired(rec, now, skew_grace_seconds=0)
        grace_expired = _is_lease_expired(rec, now, skew_grace_seconds=skew_grace_seconds)
        active_and_unexpired = (rec.status == "active") and (not grace_expired)
        summary_raw = (
            f"{rec.epic_id}/{rec.card_id} holder={rec.holder} token={rec.fencing_token} "
            f"status={rec.status} expires_at={rec.expires_at}"
            + (f" owns={','.join(rec.owns_paths)}" if rec.owns_paths else "")
        )
        row = {
            "epic_id": rec.epic_id,
            "card_id": rec.card_id,
            "ref": ref,
            "remote_oid": oid,
            "is_legacy": is_leg,
            "holder": rec.holder,
            "fencing_token": rec.fencing_token,
            "lease_id": rec.lease_id,
            "status": rec.status,
            "acquired_at_epoch": rec.acquired_at_epoch,
            "expires_at": rec.expires_at,
            "expires_at_epoch": rec.expires_at_epoch,
            "owns_paths": list(rec.owns_paths),
            "is_expired": strict_expired,
            "is_expired_past_grace": grace_expired,
            "active_and_unexpired": active_and_unexpired,
            "fenced_summary": fence_remote_lease_text(summary_raw, author=rec.holder),
            "lease": rec.to_dict(),
        }
        leases_out.append(row)
        if active_and_unexpired:
            active_out.append(row)

    ro_cached = sync_state.get("remote_writable") is False and isinstance(
        sync_state.get("writable_checked_at"), (int, float)
    ) and (now - float(sync_state["writable_checked_at"]) < REMOTE_WRITABLE_CACHE_TTL_SECONDS)

    return {
        "ok": True,
        "remote_enabled": bool(cfg["remote_enabled"] if remote_enabled is None else remote_enabled),
        "read_only": bool(ro_cached),
        "offline": False,
        "error": None,
        "remote": clean_remote,
        "checked_count": len(discovered),
        "fetched_count": len(to_fetch),
        "leases": leases_out,
        "active": active_out,
        "corrupt": corrupt_rows,
        "clock_skew_warnings": skew_warnings,
    }


def _find_overlaps_in_active_leases(
    active_leases: Sequence[Mapping[str, Any]],
    owns_paths: Sequence[str],
    *,
    exclude_epic: str | None = None,
    exclude_card: str | None = None,
) -> list[dict[str, Any]]:
    overlaps: list[dict[str, Any]] = []
    for row in active_leases:
        r_epic = str(row.get("epic_id") or "")
        r_card = str(row.get("card_id") or "")
        if exclude_epic is not None and exclude_card is not None:
            if r_epic == exclude_epic and r_card == exclude_card:
                continue
        r_paths = row.get("owns_paths") or ()
        if not r_paths:
            continue
        for lp in owns_paths:
            for rp in r_paths:
                if _check_paths_overlap(lp, str(rp)):
                    summary_raw = (
                        f"{r_epic}/{r_card} held by {row.get('holder')} "
                        f"(token={row.get('fencing_token')}, path={rp})"
                    )
                    overlaps.append({
                        "epic_id": r_epic,
                        "card_id": r_card,
                        "ref": row.get("ref"),
                        "holder": row.get("holder"),
                        "fencing_token": row.get("fencing_token"),
                        "lease_id": row.get("lease_id"),
                        "acquired_at_epoch": row.get("acquired_at_epoch"),
                        "expires_at": row.get("expires_at"),
                        "local_path": lp,
                        "remote_path": str(rp),
                        "fenced_summary": fence_remote_lease_text(summary_raw, author=str(row.get("holder") or "")),
                    })
                    break
    return overlaps


def check_remote_path_overlaps(
    repo_root: Path | str,
    owns_paths: Sequence[str],
    *,
    remote: str = "origin",
    exclude_epic: str | None = None,
    exclude_card: str | None = None,
    timeout_seconds: float | None = None,
    now_epoch: float | None = None,
    skew_grace_seconds: int = DEFAULT_SKEW_GRACE_SECONDS,
) -> list[dict[str, Any]]:
    """Return active remote lease path overlaps against ``owns_paths`` using ``cns_board.paths_overlap()``."""
    clean_paths = sanitize_owns_paths(owns_paths)
    if not clean_paths:
        return []
    batched = list_remote_leases_batched(
        repo_root,
        remote=remote,
        timeout_seconds=timeout_seconds,
        now_epoch=now_epoch,
        skew_grace_seconds=skew_grace_seconds,
    )
    if not batched.get("ok") or batched.get("offline"):
        return []
    return _find_overlaps_in_active_leases(
        batched.get("active") or (),
        clean_paths,
        exclude_epic=exclude_epic,
        exclude_card=exclude_card,
    )


def acquire_remote_lease(
    repo_root: Path | str,
    epic_id: str,
    card_id: str,
    *,
    holder: str,
    ttl_seconds: int | None = None,
    remote: str | None = None,
    now_epoch: float | None = None,
    remote_enabled: bool | None = None,
    owns_paths: Sequence[str] | None = None,
    timeout_seconds: float | None = None,
    skew_grace_seconds: int = DEFAULT_SKEW_GRACE_SECONDS,
    allow_read_only_fallback: bool = False,
) -> dict[str, Any]:
    """Atomically acquire a remote Git CAS lease on ``refs/cns/leases/<epic_id>/<card_id>``.

    Enforces fail-closed ``PRIV-06`` / ``PRIV-08`` checks, zero-subprocess remote
    detection, optional ``owns_paths`` pre-check + post-acquire tie-breaker re-check,
    clock-skew grace protection before stealing, bounded CAS retry (3 retries,
    100-800ms jitter), and graceful read-only degradation on ``PermissionDenied``.
    """
    resolved_root = _resolve_repo_root(repo_root)
    clean_epic = _validate_ref_segment(epic_id, "epic_id")
    clean_card = _validate_ref_segment(card_id, "card_id")
    ref = lease_ref_for(clean_epic, clean_card)
    clean_holder = _validate_actor_string(holder, "holder")
    clean_owns = sanitize_owns_paths(owns_paths)
    enabled, cfg = _resolve_effective_enabled(resolved_root, remote_enabled)
    clean_remote, eff_ttl = _resolve_effective_remote_and_ttl(cfg, remote=remote, ttl_seconds=ttl_seconds)
    now = _validate_now_epoch(now_epoch)
    eff_timeout = float(timeout_seconds) if timeout_seconds is not None else float(cfg.get("timeout_seconds") or GIT_TIMEOUT_SECONDS)
    eff_skew_grace = max(0, int(skew_grace_seconds))
    eff_ro_fallback = bool(allow_read_only_fallback or cfg.get("read_only_fallback"))

    if not enabled:
        return _disabled_response(op="acquire", epic_id=clean_epic, card_id=clean_card, ref=ref, remote=clean_remote)

    # Zero-subprocess .git/config remote check before local scope scan or network Git call
    if not _has_git_remote_offline(resolved_root, clean_remote):
        raise RemoteLeaseOfflineError(
            f"No Git remote {clean_remote!r} configured in .git/config",
            code="no_remote_configured",
            details={"remote": clean_remote, "ref": ref},
        )

    # Fail-closed PRIV-06 / PRIV-08 check BEFORE any network Git call
    _check_lease_priv06_allowed(resolved_root, clean_epic, clean_card, clean_owns, holder=clean_holder)

    sync_state = read_sync_state(resolved_root)
    ro_cached = (
        sync_state.get("remote_writable") is False
        and isinstance(sync_state.get("writable_checked_at"), (int, float))
        and (now - float(sync_state["writable_checked_at"]) < REMOTE_WRITABLE_CACHE_TTL_SECONDS)
    )
    if ro_cached and eff_ro_fallback:
        return {
            "ok": False,
            "mutated": False,
            "op": "acquire",
            "decision": "degrade_read_only_local",
            "read_only": True,
            "fallback": "read_only_local",
            "remote_enabled": True,
            "remote": clean_remote,
            "ref": ref,
            "epic_id": clean_epic,
            "card_id": clean_card,
            "reason": "Remote previously denied write access (cached read-only mode); continuing locally.",
        }

    # Pre-check cross-card path overlaps when owns_paths are supplied
    pre_snapshot_oids: dict[str, str] = {}
    if clean_owns:
        batched_pre = list_remote_leases_batched(
            resolved_root,
            remote=clean_remote,
            timeout_seconds=eff_timeout,
            now_epoch=now,
            skew_grace_seconds=eff_skew_grace,
        )
        if batched_pre.get("ok") and not batched_pre.get("offline"):
            for r in batched_pre.get("leases") or ():
                if r.get("ref") and r.get("remote_oid"):
                    pre_snapshot_oids[str(r["ref"])] = str(r["remote_oid"])
            overlaps = _find_overlaps_in_active_leases(
                batched_pre.get("active") or (),
                clean_owns,
                exclude_epic=clean_epic,
                exclude_card=clean_card,
            )
            if overlaps:
                first = overlaps[0]
                raise LeaseConflictError(
                    f"Cross-card path overlap detected before acquiring {ref}: "
                    f"{first['fenced_summary']} overlaps {first['local_path']!r}",
                    code="path_overlap",
                    details={"ref": ref, "overlaps": overlaps},
                )

    last_conflict: LeaseConflictError | None = None
    record: RemoteLeaseRecord | None = None
    commit_oid = ""
    expected_oid = ""

    cas_max_retries, cas_min_delay, cas_max_delay = _resolve_cas_retry_policy(cfg)
    for attempt in range(1 + cas_max_retries):
        try:
            read_ref, expected_oid, is_legacy = _resolve_remote_lease_ref(
                resolved_root, clean_remote, clean_epic, clean_card, timeout=eff_timeout
            )
        except RemoteLeaseOfflineError as exc:
            _update_sync_state(
                resolved_root,
                {
                    "offline_until": now + OFFLINE_CIRCUIT_BREAKER_SECONDS,
                    "last_error": _sanitize_error_urls(str(exc)),
                    "last_checked_at": _utc_iso(now),
                },
            )
            raise

        prev_record: RemoteLeaseRecord | None = None
        if expected_oid:
            prev_record = _fetch_and_parse_lease(
                resolved_root,
                clean_remote,
                read_ref,
                expected_oid,
                expected_epic_id=clean_epic,
                expected_card_id=clean_card,
                timeout=eff_timeout,
            )
            if prev_record.status == "active" and not _is_lease_expired(
                prev_record, now, skew_grace_seconds=eff_skew_grace
            ):
                gate = evaluate_remote_cas_lease_gate(
                    "acquire",
                    remote_enabled=True,
                    cas_oid_matches=True,
                    lease_active_and_unexpired=True,
                    caller_matches_holder_and_token=False,
                    is_human_maintainer=False,
                    has_valid_reason=False,
                )
                fenced_holder = fence_remote_lease_text(
                    f"holder={prev_record.holder} token={prev_record.fencing_token} expires_at={prev_record.expires_at}",
                    author=prev_record.holder,
                )
                raise LeaseConflictError(
                    f"Active remote lease on {read_ref}: {fenced_holder}",
                    code="active_lease_held",
                    details={
                        "decision": gate,
                        "ref": read_ref,
                        "remote_oid": expected_oid,
                        "lease": prev_record.to_dict(),
                    },
                )

        cas_expected_old_oid = "" if is_legacy else expected_oid
        new_token = 1 if prev_record is None else (int(prev_record.fencing_token) + 1)
        now_iso = _utc_iso(now)
        expires_epoch = now + float(eff_ttl)
        expires_iso = _utc_iso(expires_epoch)
        record = RemoteLeaseRecord(
            schema_version=SCHEMA_VERSION,
            epic_id=clean_epic,
            card_id=clean_card,
            holder=clean_holder,
            fencing_token=new_token,
            lease_id=uuid.uuid4().hex,
            acquired_at=now_iso,
            renewed_at=now_iso,
            expires_at=expires_iso,
            status="active",
            revoked_by=None,
            revoke_reason=None,
            acquired_at_epoch=now,
            renewed_at_epoch=now,
            expires_at_epoch=expires_epoch,
            ttl_seconds=eff_ttl,
            released_at=None,
            revoked_at=None,
            owns_paths=clean_owns,
        )

        commit_oid = _create_lease_commit(
            resolved_root,
            record,
            parent_oid=expected_oid,
            commit_message=f"cns: acquire lease {clean_epic}/{clean_card} holder={clean_holder} token={new_token}",
        )
        try:
            _push_lease_cas(
                resolved_root,
                remote=clean_remote,
                ref=ref,
                commit_oid=commit_oid,
                expected_old_oid=cas_expected_old_oid,
                delete_legacy_ref=read_ref if is_legacy else None,
                expected_legacy_oid=expected_oid if is_legacy else None,
                timeout=eff_timeout,
            )
            last_conflict = None
            break
        except RemoteLeasePermissionError as exc:
            # Zero retry on permission denied / protected ref / hook declined
            _update_sync_state(
                resolved_root,
                {
                    "remote_writable": False,
                    "writable_checked_at": now,
                    "last_error": _sanitize_error_urls(str(exc)),
                },
            )
            if eff_ro_fallback:
                return {
                    "ok": False,
                    "mutated": False,
                    "op": "acquire",
                    "decision": "degrade_read_only_local",
                    "read_only": True,
                    "fallback": "read_only_local",
                    "remote_enabled": True,
                    "remote": clean_remote,
                    "ref": ref,
                    "epic_id": clean_epic,
                    "card_id": clean_card,
                    "reason": _sanitize_error_urls(str(exc)),
                    "code": exc.code,
                }
            raise
        except LeaseConflictError as exc:
            if exc.code != "cas_conflict":
                raise
            last_conflict = exc
            if attempt < cas_max_retries:
                time.sleep(_cas_backoff_delay(attempt, min_delay=cas_min_delay, max_delay=cas_max_delay))
                continue
            raise

    if last_conflict is not None or record is None:
        raise last_conflict or LeaseConflictError(f"Failed to acquire lease {ref}", code="cas_conflict")

    # Post-acquire cross-card overlap re-check with deterministic total-order tie-breaker
    if clean_owns:
        batched_post = list_remote_leases_batched(
            resolved_root,
            remote=clean_remote,
            timeout_seconds=eff_timeout,
            now_epoch=now,
            skew_grace_seconds=eff_skew_grace,
        )
        if batched_post.get("ok") and not batched_post.get("offline"):
            post_overlaps = _find_overlaps_in_active_leases(
                batched_post.get("active") or (),
                clean_owns,
                exclude_epic=clean_epic,
                exclude_card=clean_card,
            )
            if post_overlaps:
                my_key = (
                    float(record.acquired_at_epoch if record.acquired_at_epoch is not None else float("inf")),
                    clean_epic,
                    clean_card,
                    record.lease_id,
                )
                for ov in post_overlaps:
                    peer_ep = ov.get("acquired_at_epoch")
                    peer_key = (
                        float(peer_ep) if isinstance(peer_ep, (int, float)) else float("inf"),
                        str(ov.get("epic_id") or ""),
                        str(ov.get("card_id") or ""),
                        str(ov.get("lease_id") or ""),
                    )
                    if my_key > peer_key:
                        # We lost the deterministic tie-breaker: immediately CAS-release our lease
                        try:
                            release_remote_lease(
                                resolved_root,
                                clean_epic,
                                clean_card,
                                holder=clean_holder,
                                fencing_token=record.fencing_token,
                                remote=clean_remote,
                                now_epoch=now,
                                remote_enabled=True,
                            )
                        except RemoteLeaseError:
                            enqueue_pending_lease_op(
                                resolved_root,
                                {
                                    "op": "release",
                                    "epic_id": clean_epic,
                                    "card_id": clean_card,
                                    "holder": clean_holder,
                                    "fencing_token": record.fencing_token,
                                    "remote": clean_remote,
                                    "reason": "tie_breaker_loser_cleanup",
                                },
                            )
                        raise LeaseConflictError(
                            f"Concurrent cross-card overlap lost tie-breaker on {ref}; "
                            f"winner: {ov['fenced_summary']} — coordinate via cns board post",
                            code="concurrent_path_overlap",
                            details={"ref": ref, "winner": ov, "overlaps": post_overlaps},
                        )

    _cache_acquired_lease(
        resolved_root,
        ref=ref,
        commit_oid=commit_oid,
        fencing_token=record.fencing_token,
        holder=clean_holder,
        epic_id=clean_epic,
        card_id=clean_card,
    )
    _update_sync_state(
        resolved_root,
        {
            "remote_writable": True,
            "writable_checked_at": now,
            "offline_until": 0,
        },
    )

    return {
        "ok": True,
        "mutated": True,
        "op": "acquire",
        "decision": "allow_acquire",
        "remote_enabled": True,
        "remote": clean_remote,
        "ref": ref,
        "epic_id": clean_epic,
        "card_id": clean_card,
        "previous_oid": expected_oid or None,
        "commit_oid": commit_oid,
        "fencing_token": record.fencing_token,
        "lease_id": record.lease_id,
        "owns_paths": list(record.owns_paths),
        "lease": record.to_dict(),
    }


def renew_remote_lease(
    repo_root: Path | str,
    epic_id: str,
    card_id: str,
    *,
    holder: str,
    fencing_token: int,
    ttl_seconds: int | None = None,
    remote: str | None = None,
    now_epoch: float | None = None,
    remote_enabled: bool | None = None,
) -> dict[str, Any]:
    """Renew an active, unexpired remote lease matching both ``holder`` and ``fencing_token``."""
    resolved_root = _resolve_repo_root(repo_root)
    clean_epic = _validate_ref_segment(epic_id, "epic_id")
    clean_card = _validate_ref_segment(card_id, "card_id")
    ref = lease_ref_for(clean_epic, clean_card)
    clean_holder = _validate_actor_string(holder, "holder")
    token = _validate_fencing_token(fencing_token)
    enabled, cfg = _resolve_effective_enabled(resolved_root, remote_enabled)
    clean_remote, eff_ttl = _resolve_effective_remote_and_ttl(cfg, remote=remote, ttl_seconds=ttl_seconds)
    now = _validate_now_epoch(now_epoch)

    if not enabled:
        return _disabled_response(op="renew", epic_id=clean_epic, card_id=clean_card, ref=ref, remote=clean_remote)

    cas_max_retries, cas_min_delay, cas_max_delay = _resolve_cas_retry_policy(cfg)
    for attempt in range(1 + cas_max_retries):
        ref, expected_oid, _is_legacy = _resolve_remote_lease_ref(
            resolved_root, clean_remote, clean_epic, clean_card
        )
        if not expected_oid:
            raise RemoteLeaseStateError(
                f"Cannot renew remote lease {ref}: lease does not exist on {clean_remote!r}",
                code="lease_not_found",
                details={"ref": ref, "remote": clean_remote},
            )

        prev = _fetch_and_parse_lease(
            resolved_root,
            clean_remote,
            ref,
            expected_oid,
            expected_epic_id=clean_epic,
            expected_card_id=clean_card,
        )
        if prev.status == "revoked":
            raise RemoteLeaseStateError(
                f"Cannot renew revoked remote lease {ref} (revoked_by={prev.revoked_by!r}, reason={prev.revoke_reason!r})",
                code="lease_revoked",
                details={"ref": ref, "lease": prev.to_dict()},
            )
        if prev.status != "active":
            raise RemoteLeaseStateError(
                f"Cannot renew remote lease {ref} in status {prev.status!r}",
                code=f"lease_{prev.status}",
                details={"ref": ref, "lease": prev.to_dict()},
            )
        if _is_lease_expired(prev, now):
            raise RemoteLeaseStateError(
                f"Cannot renew expired remote lease {ref} (expired_at={prev.expires_at})",
                code="lease_expired",
                details={"ref": ref, "lease": prev.to_dict()},
            )
        if prev.holder != clean_holder or int(prev.fencing_token) != token:
            raise LeaseConflictError(
                f"Lease holder/fencing_token mismatch on {ref} (expected holder={prev.holder!r}, token={prev.fencing_token})",
                code="holder_or_token_mismatch",
                details={"ref": ref, "lease": prev.to_dict()},
            )

        now_iso = _utc_iso(now)
        expires_epoch = now + float(eff_ttl)
        expires_iso = _utc_iso(expires_epoch)
        updated = RemoteLeaseRecord(
            schema_version=prev.schema_version,
            epic_id=prev.epic_id,
            card_id=prev.card_id,
            holder=prev.holder,
            fencing_token=prev.fencing_token,
            lease_id=prev.lease_id,
            acquired_at=prev.acquired_at,
            renewed_at=now_iso,
            expires_at=expires_iso,
            status="active",
            revoked_by=None,
            revoke_reason=None,
            acquired_at_epoch=prev.acquired_at_epoch,
            renewed_at_epoch=now,
            expires_at_epoch=expires_epoch,
            ttl_seconds=eff_ttl,
            released_at=None,
            revoked_at=None,
            owns_paths=prev.owns_paths,
        )

        commit_oid = _create_lease_commit(
            resolved_root,
            updated,
            parent_oid=expected_oid,
            commit_message=f"cns: renew lease {clean_epic}/{clean_card} holder={clean_holder} token={token}",
        )
        try:
            _push_lease_cas(
                resolved_root,
                remote=clean_remote,
                ref=ref,
                commit_oid=commit_oid,
                expected_old_oid=expected_oid,
            )
            break
        except LeaseConflictError as exc:
            if exc.code != "cas_conflict" or attempt >= cas_max_retries:
                raise
            time.sleep(_cas_backoff_delay(attempt, min_delay=cas_min_delay, max_delay=cas_max_delay))

    _cache_acquired_lease(
        resolved_root,
        ref=ref,
        commit_oid=commit_oid,
        fencing_token=updated.fencing_token,
        holder=clean_holder,
        epic_id=clean_epic,
        card_id=clean_card,
    )

    return {
        "ok": True,
        "mutated": True,
        "op": "renew",
        "decision": "allow_renew",
        "remote_enabled": True,
        "remote": clean_remote,
        "ref": ref,
        "epic_id": clean_epic,
        "card_id": clean_card,
        "previous_oid": expected_oid,
        "commit_oid": commit_oid,
        "fencing_token": updated.fencing_token,
        "lease_id": updated.lease_id,
        "lease": updated.to_dict(),
    }


def release_remote_lease(
    repo_root: Path | str,
    epic_id: str,
    card_id: str,
    *,
    holder: str,
    fencing_token: int,
    remote: str | None = None,
    now_epoch: float | None = None,
    remote_enabled: bool | None = None,
) -> dict[str, Any]:
    """Release an active remote lease via CAS matching ``holder`` and ``fencing_token``."""
    resolved_root = _resolve_repo_root(repo_root)
    clean_epic = _validate_ref_segment(epic_id, "epic_id")
    clean_card = _validate_ref_segment(card_id, "card_id")
    ref = lease_ref_for(clean_epic, clean_card)
    clean_holder = _validate_actor_string(holder, "holder")
    token = _validate_fencing_token(fencing_token)
    enabled, cfg = _resolve_effective_enabled(resolved_root, remote_enabled)
    clean_remote, _ = _resolve_effective_remote_and_ttl(cfg, remote=remote)
    now = _validate_now_epoch(now_epoch)

    if not enabled:
        return _disabled_response(op="release", epic_id=clean_epic, card_id=clean_card, ref=ref, remote=clean_remote)

    cas_max_retries, cas_min_delay, cas_max_delay = _resolve_cas_retry_policy(cfg)
    for attempt in range(1 + cas_max_retries):
        try:
            ref, expected_oid, _is_legacy = _resolve_remote_lease_ref(
                resolved_root, clean_remote, clean_epic, clean_card
            )
        except RemoteLeaseOfflineError:
            enqueue_pending_lease_op(
                resolved_root,
                {
                    "op": "release",
                    "epic_id": clean_epic,
                    "card_id": clean_card,
                    "holder": clean_holder,
                    "fencing_token": token,
                    "remote": clean_remote,
                    "reason": "offline_release",
                },
            )
            raise
        if not expected_oid:
            raise RemoteLeaseStateError(
                f"Cannot release remote lease {ref}: lease does not exist on {clean_remote!r}",
                code="lease_not_found",
                details={"ref": ref, "remote": clean_remote},
            )

        prev = _fetch_and_parse_lease(
            resolved_root,
            clean_remote,
            ref,
            expected_oid,
            expected_epic_id=clean_epic,
            expected_card_id=clean_card,
        )
        if prev.status != "active":
            raise RemoteLeaseStateError(
                f"Cannot release remote lease {ref} in status {prev.status!r}",
                code=f"lease_{prev.status}",
                details={"ref": ref, "lease": prev.to_dict()},
            )
        if _is_lease_expired(prev, now):
            raise RemoteLeaseStateError(
                f"Cannot release expired remote lease {ref} (expired_at={prev.expires_at})",
                code="lease_expired",
                details={"ref": ref, "lease": prev.to_dict()},
            )
        if prev.holder != clean_holder or int(prev.fencing_token) != token:
            raise LeaseConflictError(
                f"Lease holder/fencing_token mismatch on {ref} (expected holder={prev.holder!r}, token={prev.fencing_token})",
                code="holder_or_token_mismatch",
                details={"ref": ref, "lease": prev.to_dict()},
            )

        now_iso = _utc_iso(now)
        updated = RemoteLeaseRecord(
            schema_version=prev.schema_version,
            epic_id=prev.epic_id,
            card_id=prev.card_id,
            holder=prev.holder,
            fencing_token=prev.fencing_token,
            lease_id=prev.lease_id,
            acquired_at=prev.acquired_at,
            renewed_at=now_iso,
            expires_at=now_iso,
            status="released",
            revoked_by=None,
            revoke_reason=None,
            acquired_at_epoch=prev.acquired_at_epoch,
            renewed_at_epoch=now,
            expires_at_epoch=now,
            ttl_seconds=prev.ttl_seconds,
            released_at=now_iso,
            revoked_at=None,
            owns_paths=prev.owns_paths,
        )

        commit_oid = _create_lease_commit(
            resolved_root,
            updated,
            parent_oid=expected_oid,
            commit_message=f"cns: release lease {clean_epic}/{clean_card} holder={clean_holder} token={token}",
        )
        try:
            _push_lease_cas(
                resolved_root,
                remote=clean_remote,
                ref=ref,
                commit_oid=commit_oid,
                expected_old_oid=expected_oid,
            )
            break
        except RemoteLeaseOfflineError:
            enqueue_pending_lease_op(
                resolved_root,
                {
                    "op": "release",
                    "epic_id": clean_epic,
                    "card_id": clean_card,
                    "holder": clean_holder,
                    "fencing_token": token,
                    "remote": clean_remote,
                    "reason": "offline_release_push",
                },
            )
            raise
        except LeaseConflictError as exc:
            if exc.code != "cas_conflict" or attempt >= cas_max_retries:
                raise
            time.sleep(_cas_backoff_delay(attempt, min_delay=cas_min_delay, max_delay=cas_max_delay))

    _drop_cached_lease(resolved_root, clean_epic, clean_card)

    return {
        "ok": True,
        "mutated": True,
        "op": "release",
        "decision": "allow_release",
        "remote_enabled": True,
        "remote": clean_remote,
        "ref": ref,
        "epic_id": clean_epic,
        "card_id": clean_card,
        "previous_oid": expected_oid,
        "commit_oid": commit_oid,
        "fencing_token": updated.fencing_token,
        "lease_id": updated.lease_id,
        "lease": updated.to_dict(),
    }


def revoke_remote_lease(
    repo_root: Path | str,
    epic_id: str,
    card_id: str,
    *,
    actor: str,
    actor_kind: str = "human",
    reason: str,
    remote: str | None = None,
    now_epoch: float | None = None,
    remote_enabled: bool | None = None,
) -> dict[str, Any]:
    """Human/maintainer-only revoke: bumps ``fencing_token`` and sets ``status='revoked'`` via CAS."""
    resolved_root = _resolve_repo_root(repo_root)
    clean_epic = _validate_ref_segment(epic_id, "epic_id")
    clean_card = _validate_ref_segment(card_id, "card_id")
    ref = lease_ref_for(clean_epic, clean_card)
    clean_actor = _validate_actor_string(actor, "actor")
    clean_kind = str(actor_kind or "").strip().lower()
    if clean_kind != "human":
        raise RemoteLeasePermissionError(
            f"Human maintainer authorization required to revoke remote lease {ref} (got actor_kind={actor_kind!r})",
            code="deny_revoke_requires_human",
            details={"ref": ref, "actor": clean_actor, "actor_kind": actor_kind},
        )
    clean_reason = _validate_reason(reason)
    enabled, cfg = _resolve_effective_enabled(resolved_root, remote_enabled)
    clean_remote, _ = _resolve_effective_remote_and_ttl(cfg, remote=remote)
    now = _validate_now_epoch(now_epoch)

    if not enabled:
        return _disabled_response(op="revoke", epic_id=clean_epic, card_id=clean_card, ref=ref, remote=clean_remote)

    cas_max_retries, cas_min_delay, cas_max_delay = _resolve_cas_retry_policy(cfg)
    for attempt in range(1 + cas_max_retries):
        ref, expected_oid, _is_legacy = _resolve_remote_lease_ref(
            resolved_root, clean_remote, clean_epic, clean_card
        )
        if not expected_oid:
            raise RemoteLeaseStateError(
                f"Cannot revoke remote lease {ref}: lease does not exist on {clean_remote!r}",
                code="lease_not_found",
                details={"ref": ref, "remote": clean_remote},
            )

        prev = _fetch_and_parse_lease(
            resolved_root,
            clean_remote,
            ref,
            expected_oid,
            expected_epic_id=clean_epic,
            expected_card_id=clean_card,
        )
        new_token = int(prev.fencing_token) + 1
        now_iso = _utc_iso(now)
        updated = RemoteLeaseRecord(
            schema_version=prev.schema_version,
            epic_id=prev.epic_id,
            card_id=prev.card_id,
            holder=prev.holder,
            fencing_token=new_token,
            lease_id=prev.lease_id,
            acquired_at=prev.acquired_at,
            renewed_at=now_iso,
            expires_at=now_iso,
            status="revoked",
            revoked_by=clean_actor,
            revoke_reason=clean_reason,
            acquired_at_epoch=prev.acquired_at_epoch,
            renewed_at_epoch=now,
            expires_at_epoch=now,
            ttl_seconds=prev.ttl_seconds,
            released_at=prev.released_at,
            revoked_at=now_iso,
            owns_paths=prev.owns_paths,
        )

        commit_oid = _create_lease_commit(
            resolved_root,
            updated,
            parent_oid=expected_oid,
            commit_message=f"cns: revoke lease {clean_epic}/{clean_card} by={clean_actor} token={new_token}",
        )
        try:
            _push_lease_cas(
                resolved_root,
                remote=clean_remote,
                ref=ref,
                commit_oid=commit_oid,
                expected_old_oid=expected_oid,
            )
            break
        except LeaseConflictError as exc:
            if exc.code != "cas_conflict" or attempt >= cas_max_retries:
                raise
            time.sleep(_cas_backoff_delay(attempt, min_delay=cas_min_delay, max_delay=cas_max_delay))

    _drop_cached_lease(resolved_root, clean_epic, clean_card)

    return {
        "ok": True,
        "mutated": True,
        "op": "revoke",
        "decision": "allow_revoke",
        "remote_enabled": True,
        "remote": clean_remote,
        "ref": ref,
        "epic_id": clean_epic,
        "card_id": clean_card,
        "previous_oid": expected_oid,
        "commit_oid": commit_oid,
        "previous_fencing_token": prev.fencing_token,
        "fencing_token": updated.fencing_token,
        "revoked_by": clean_actor,
        "revoke_reason": clean_reason,
        "lease": updated.to_dict(),
    }


def inspect_remote_lease(
    repo_root: Path | str,
    epic_id: str,
    card_id: str,
    *,
    remote: str | None = None,
    now_epoch: float | None = None,
    remote_enabled: bool | None = None,
) -> dict[str, Any]:
    """Read-only fetch & parse of remote lease state plus ``is_expired`` evaluation."""
    resolved_root = _resolve_repo_root(repo_root)
    clean_epic = _validate_ref_segment(epic_id, "epic_id")
    clean_card = _validate_ref_segment(card_id, "card_id")
    ref = lease_ref_for(clean_epic, clean_card)
    enabled, cfg = _resolve_effective_enabled(resolved_root, remote_enabled)
    clean_remote, _ = _resolve_effective_remote_and_ttl(cfg, remote=remote)
    now = _validate_now_epoch(now_epoch)

    if not enabled:
        return {
            "ok": True,
            "remote_enabled": False,
            "offline": False,
            "fallback": "local_only",
            "decision": "deny_remote_disabled",
            "epic_id": clean_epic,
            "card_id": clean_card,
            "ref": ref,
            "remote": clean_remote,
            "exists": False,
            "remote_oid": None,
            "status": None,
            "is_expired": False,
            "active_and_unexpired": False,
            "remaining_seconds": 0.0,
            "lease": None,
            "reason": "Remote CAS leases are disabled (leases.remote_enabled: false); operating in local-first mode.",
        }

    try:
        ref, remote_oid, _is_legacy = _resolve_remote_lease_ref(
            resolved_root, clean_remote, clean_epic, clean_card
        )
    except RemoteLeaseOfflineError as exc:
        return {
            "ok": False,
            "remote_enabled": True,
            "offline": True,
            "fallback": "local_only",
            "epic_id": clean_epic,
            "card_id": clean_card,
            "ref": ref,
            "remote": clean_remote,
            "exists": False,
            "remote_oid": None,
            "status": None,
            "is_expired": False,
            "active_and_unexpired": False,
            "remaining_seconds": 0.0,
            "lease": None,
            "error": str(exc),
            "code": exc.code,
        }

    if not remote_oid:
        return {
            "ok": True,
            "remote_enabled": True,
            "offline": False,
            "epic_id": clean_epic,
            "card_id": clean_card,
            "ref": ref,
            "remote": clean_remote,
            "exists": False,
            "remote_oid": None,
            "status": None,
            "is_expired": False,
            "active_and_unexpired": False,
            "remaining_seconds": 0.0,
            "lease": None,
        }

    try:
        lease = _fetch_and_parse_lease(
            resolved_root,
            clean_remote,
            ref,
            remote_oid,
            expected_epic_id=clean_epic,
            expected_card_id=clean_card,
        )
    except RemoteLeaseOfflineError as exc:
        return {
            "ok": False,
            "remote_enabled": True,
            "offline": True,
            "fallback": "local_only",
            "epic_id": clean_epic,
            "card_id": clean_card,
            "ref": ref,
            "remote": clean_remote,
            "exists": True,
            "remote_oid": remote_oid,
            "status": None,
            "is_expired": False,
            "active_and_unexpired": False,
            "remaining_seconds": 0.0,
            "lease": None,
            "error": str(exc),
            "code": exc.code,
        }

    expired = _is_lease_expired(lease, now)
    exp_epoch = lease.expires_at_epoch if lease.expires_at_epoch is not None else _parse_iso_epoch(lease.expires_at)
    remaining = max(0.0, float(exp_epoch) - float(now)) if (exp_epoch is not None and lease.status == "active" and not expired) else 0.0
    active_and_unexpired = (lease.status == "active") and (not expired)

    return {
        "ok": True,
        "remote_enabled": True,
        "offline": False,
        "epic_id": clean_epic,
        "card_id": clean_card,
        "ref": ref,
        "remote": clean_remote,
        "exists": True,
        "remote_oid": remote_oid,
        "status": lease.status,
        "is_expired": expired,
        "active_and_unexpired": active_and_unexpired,
        "remaining_seconds": round(remaining, 3),
        "lease": lease.to_dict(),
    }


def verify_fencing_token(
    repo_root: Path | str,
    epic_id: str,
    card_id: str,
    *,
    holder: str,
    fencing_token: int,
    remote: str | None = None,
    now_epoch: float | None = None,
    remote_enabled: bool | None = None,
    raise_on_fail: bool = False,
) -> dict[str, Any]:
    """Verify a worker's ``(holder, fencing_token)`` against the remote CAS lease.

    Fails closed on disabled mode, offline remote, missing lease, expired lease,
    released/revoked lease, wrong holder, or stale fencing token.
    """
    resolved_root = _resolve_repo_root(repo_root)
    clean_epic = _validate_ref_segment(epic_id, "epic_id")
    clean_card = _validate_ref_segment(card_id, "card_id")
    ref = lease_ref_for(clean_epic, clean_card)
    clean_holder = _validate_actor_string(holder, "holder")
    token = _validate_fencing_token(fencing_token)
    enabled, cfg = _resolve_effective_enabled(resolved_root, remote_enabled)
    clean_remote, _ = _resolve_effective_remote_and_ttl(cfg, remote=remote)
    now = _validate_now_epoch(now_epoch)

    def _fail(code: str, reason: str, *, exc: Exception | None = None, lease_dict: dict[str, Any] | None = None, offline: bool = False, remote_on: bool = True) -> dict[str, Any]:
        if raise_on_fail and exc is not None:
            raise exc
        return {
            "ok": False,
            "valid": False,
            "remote_enabled": remote_on,
            "offline": offline,
            "code": code,
            "reason": reason,
            "epic_id": clean_epic,
            "card_id": clean_card,
            "ref": ref,
            "remote": clean_remote,
            "holder": clean_holder,
            "fencing_token": token,
            "lease": lease_dict,
        }

    if not enabled:
        return _fail(
            "deny_remote_disabled",
            "Remote CAS leases are disabled (leases.remote_enabled: false)",
            exc=RemoteLeaseStateError("Remote CAS leases are disabled", code="deny_remote_disabled"),
            remote_on=False,
        )

    try:
        ref, remote_oid, _is_legacy = _resolve_remote_lease_ref(
            resolved_root, clean_remote, clean_epic, clean_card
        )
    except RemoteLeaseOfflineError as exc:
        return _fail("remote_offline", str(exc), exc=exc, offline=True)

    if not remote_oid:
        msg = f"No remote lease exists for {ref}"
        return _fail(
            "lease_not_found",
            msg,
            exc=RemoteLeaseStateError(msg, code="lease_not_found"),
        )

    try:
        lease = _fetch_and_parse_lease(
            resolved_root,
            clean_remote,
            ref,
            remote_oid,
            expected_epic_id=clean_epic,
            expected_card_id=clean_card,
        )
    except RemoteLeaseOfflineError as exc:
        return _fail("remote_offline", str(exc), exc=exc, offline=True)
    except RemoteLeaseStateError as exc:
        return _fail(exc.code, str(exc), exc=exc)

    lease_dict = lease.to_dict()
    if lease.status == "revoked":
        msg = f"Remote lease {ref} was revoked by {lease.revoked_by!r}: {lease.revoke_reason or ''}"
        return _fail(
            "lease_revoked",
            msg,
            exc=RemoteLeaseStateError(msg, code="lease_revoked", details={"lease": lease_dict}),
            lease_dict=lease_dict,
        )
    if lease.status != "active":
        msg = f"Remote lease {ref} is not active (status={lease.status!r})"
        return _fail(
            f"lease_{lease.status}",
            msg,
            exc=RemoteLeaseStateError(msg, code=f"lease_{lease.status}", details={"lease": lease_dict}),
            lease_dict=lease_dict,
        )
    if _is_lease_expired(lease, now):
        msg = f"Remote lease {ref} expired at {lease.expires_at}"
        return _fail(
            "lease_expired",
            msg,
            exc=RemoteLeaseStateError(msg, code="lease_expired", details={"lease": lease_dict}),
            lease_dict=lease_dict,
        )
    if lease.holder != clean_holder:
        msg = f"Remote lease {ref} is held by {lease.holder!r}, not {clean_holder!r}"
        return _fail(
            "holder_mismatch",
            msg,
            exc=LeaseConflictError(msg, code="holder_mismatch", details={"lease": lease_dict}),
            lease_dict=lease_dict,
        )
    if int(lease.fencing_token) != token:
        msg = f"Stale fencing_token {token} for {ref} (current remote fencing_token={lease.fencing_token})"
        return _fail(
            "stale_fencing_token",
            msg,
            exc=LeaseConflictError(msg, code="stale_fencing_token", details={"lease": lease_dict}),
            lease_dict=lease_dict,
        )

    return {
        "ok": True,
        "valid": True,
        "remote_enabled": True,
        "offline": False,
        "code": "valid",
        "epic_id": clean_epic,
        "card_id": clean_card,
        "ref": ref,
        "remote": clean_remote,
        "remote_oid": remote_oid,
        "holder": clean_holder,
        "fencing_token": token,
        "lease": lease_dict,
    }


def list_remote_leases(
    repo_root: Path | str,
    *,
    remote: str | None = None,
    epic_id: str | None = None,
    include_legacy: bool = True,
    include_released: bool = True,
    include_revoked: bool = True,
    now_epoch: float | None = None,
    remote_enabled: bool | None = None,
) -> dict[str, Any]:
    """Read-only listing and expiry evaluation of remote Git CAS leases.

    Performs zero deletions and zero working-tree mutations. Surfaces corrupt
    lease payloads explicitly in ``corrupt`` rather than swallowing them.
    """
    resolved_root = _resolve_repo_root(repo_root)
    clean_epic = _validate_ref_segment(epic_id, "epic_id") if epic_id is not None else None
    enabled, cfg = _resolve_effective_enabled(resolved_root, remote_enabled)
    clean_remote, _ = _resolve_effective_remote_and_ttl(cfg, remote=remote)
    now = _validate_now_epoch(now_epoch)

    if not enabled:
        return {
            "ok": True,
            "remote_enabled": False,
            "offline": False,
            "fallback": "local_only",
            "decision": "deny_remote_disabled",
            "remote": clean_remote,
            "epic_id": clean_epic,
            "now_epoch": now,
            "checked_count": 0,
            "active_count": 0,
            "expired_count": 0,
            "revoked_count": 0,
            "released_count": 0,
            "corrupt_count": 0,
            "leases": [],
            "corrupt": [],
        }

    patterns: list[tuple[str, bool]] = []
    if clean_epic is not None:
        patterns.append((f"{LEASE_REF_PREFIX}/{clean_epic}/*", False))
        if include_legacy:
            patterns.append((f"{LEGACY_LEASE_REF_PREFIX}/{clean_epic}/*", True))
    else:
        patterns.append((f"{LEASE_REF_PREFIX}/*", False))
        if include_legacy:
            patterns.append((f"{LEGACY_LEASE_REF_PREFIX}/*", True))

    discovered: list[tuple[str, str, bool]] = []
    seen_refs: set[str] = set()
    try:
        for pat, is_leg in patterns:
            for ref, oid in _ls_remote_lease_refs(resolved_root, clean_remote, pat):
                if ref not in seen_refs:
                    seen_refs.add(ref)
                    discovered.append((ref, oid, is_leg))
    except RemoteLeaseOfflineError as exc:
        return {
            "ok": False,
            "remote_enabled": True,
            "offline": True,
            "fallback": "local_only",
            "remote": clean_remote,
            "epic_id": clean_epic,
            "now_epoch": now,
            "checked_count": 0,
            "active_count": 0,
            "expired_count": 0,
            "revoked_count": 0,
            "released_count": 0,
            "corrupt_count": 0,
            "leases": [],
            "corrupt": [],
            "error": str(exc),
            "code": exc.code,
        }

    rows: list[dict[str, Any]] = []
    corrupt_rows: list[dict[str, Any]] = []
    active_count = 0
    expired_count = 0
    revoked_count = 0
    released_count = 0

    for ref, oid, is_leg in discovered:
        parts = ref.split("/")
        ref_epic, ref_card = parts[3], parts[4]
        try:
            lease = _fetch_and_parse_lease(
                resolved_root,
                clean_remote,
                ref,
                oid,
                expected_epic_id=ref_epic,
                expected_card_id=ref_card,
            )
        except RemoteLeaseOfflineError as exc:
            return {
                "ok": False,
                "remote_enabled": True,
                "offline": True,
                "fallback": "local_only",
                "remote": clean_remote,
                "epic_id": clean_epic,
                "now_epoch": now,
                "checked_count": len(rows) + len(corrupt_rows),
                "active_count": active_count,
                "expired_count": expired_count,
                "revoked_count": revoked_count,
                "released_count": released_count,
                "corrupt_count": len(corrupt_rows),
                "leases": rows,
                "corrupt": corrupt_rows,
                "error": str(exc),
                "code": exc.code,
            }
        except RemoteLeaseError as exc:
            corrupt_rows.append(
                {
                    "epic_id": ref_epic,
                    "card_id": ref_card,
                    "ref": ref,
                    "remote_oid": oid,
                    "is_legacy": is_leg,
                    "status": "corrupt",
                    "code": exc.code,
                    "error": str(exc),
                    "is_expired": False,
                    "is_stale": True,
                }
            )
            continue

        expired = _is_lease_expired(lease, now)
        exp_epoch = (
            lease.expires_at_epoch
            if lease.expires_at_epoch is not None
            else _parse_iso_epoch(lease.expires_at)
        )
        active_and_unexpired = (lease.status == "active") and (not expired)
        remaining = (
            max(0.0, float(exp_epoch) - float(now))
            if (exp_epoch is not None and active_and_unexpired)
            else 0.0
        )
        overdue = (
            max(0.0, float(now) - float(exp_epoch))
            if (exp_epoch is not None and expired)
            else 0.0
        )

        if lease.status == "active":
            if expired:
                expired_count += 1
            else:
                active_count += 1
        elif lease.status == "revoked":
            revoked_count += 1
            if not include_revoked:
                continue
        elif lease.status == "released":
            released_count += 1
            if not include_released:
                continue

        rows.append(
            {
                "epic_id": lease.epic_id,
                "card_id": lease.card_id,
                "ref": ref,
                "remote_oid": oid,
                "is_legacy": is_leg,
                "holder": lease.holder,
                "fencing_token": lease.fencing_token,
                "status": lease.status,
                "expires_at": lease.expires_at,
                "ttl_seconds": lease.ttl_seconds,
                "is_expired": expired,
                "active_and_unexpired": active_and_unexpired,
                "remaining_seconds": round(remaining, 3),
                "overdue_seconds": round(overdue, 3),
                "lease": lease.to_dict(),
            }
        )

    return {
        "ok": True,
        "remote_enabled": True,
        "offline": False,
        "remote": clean_remote,
        "epic_id": clean_epic,
        "now_epoch": now,
        "checked_count": len(discovered),
        "active_count": active_count,
        "expired_count": expired_count,
        "revoked_count": revoked_count,
        "released_count": released_count,
        "corrupt_count": len(corrupt_rows),
        "leases": rows,
        "corrupt": corrupt_rows,
    }


def list_expired_remote_leases(
    repo_root: Path | str,
    *,
    remote: str | None = None,
    epic_id: str | None = None,
    include_legacy: bool = True,
    include_revoked: bool = False,
    include_released: bool = False,
    now_epoch: float | None = None,
    remote_enabled: bool | None = None,
) -> dict[str, Any]:
    """Read-only inspection helper surfacing expired remote CAS leases for dead-VM reclaim.

    Returns active leases whose TTL has elapsed (plus optional ``revoked`` /
    ``released`` entries when requested). Never deletes or mutates remote refs.
    """
    listed = list_remote_leases(
        repo_root,
        remote=remote,
        epic_id=epic_id,
        include_legacy=include_legacy,
        include_released=include_released,
        include_revoked=include_revoked,
        now_epoch=now_epoch,
        remote_enabled=remote_enabled,
    )
    expired_rows: list[dict[str, Any]] = []
    for row in listed.get("leases") or ():
        st = row.get("status")
        if (st == "active" and bool(row.get("is_expired"))) or (
            include_revoked and st == "revoked"
        ) or (
            include_released and st == "released"
        ):
            item = dict(row)
            if st == "active" and bool(row.get("is_expired")):
                item["reclaim_hint"] = (
                    f"cns lease revoke --epic {item['epic_id']} --card {item['card_id']} "
                    f"--reason \"expired dead-VM lease\" (or acquire to take over with bumped fencing_token)"
                )
            expired_rows.append(item)

    return {
        "ok": bool(listed.get("ok")),
        "remote_enabled": bool(listed.get("remote_enabled")),
        "offline": bool(listed.get("offline")),
        "remote": listed.get("remote"),
        "epic_id": listed.get("epic_id"),
        "now_epoch": listed.get("now_epoch"),
        "checked_count": int(listed.get("checked_count") or 0),
        "active_count": int(listed.get("active_count") or 0),
        "expired_count": int(listed.get("expired_count") or 0),
        "revoked_count": int(listed.get("revoked_count") or 0),
        "released_count": int(listed.get("released_count") or 0),
        "corrupt_count": int(listed.get("corrupt_count") or 0),
        "count": len(expired_rows),
        "expired_leases": expired_rows,
        "leases": expired_rows,
        "corrupt": list(listed.get("corrupt") or ()),
        **({"error": listed["error"], "code": listed.get("code")} if "error" in listed else {}),
    }
