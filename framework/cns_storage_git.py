"""Default ``git_plain`` Reference Adapter for the SwarmCNS Storage Substrate SPI.

Pure Python standard-library adapter implementing :class:`ArtifactStoreProvider`
over plain Git-versioned Markdown, YAML, and JSONL files on a POSIX filesystem
with zero import-time ``sqlite3``, ``importlib.metadata``, ``yaml``, or
third-party overhead.

Guarantees:
  - Strict path and symlink confinement within ``repo_root`` via
    ``_check_confined_lexical_path`` and ``O_NOFOLLOW`` reads.
  - Transparent ``_cns/`` + legacy ``_eos/`` dual-read while canonicalizing
    new writes to ``_cns/``.
  - Content-hashed CAS version tokens
    (``f"{st.st_mtime_ns}:{st.st_size}:{sha256[:16]}"``) so coarse mtime
    granularity never masks concurrent edits.
  - Fail-closed 3-state :data:`ReadResult` (:class:`Readable` | :class:`Locked`)
    honoring :class:`ViewerContext` clearance (never coerces to ``""``).
  - Crash-safe atomic writes via ``framework/_atomic.py`` (lazy-imported on
    write so read/stat/init paths remain ``yaml``-free), zero generic
    ``delete()``/``unlink()``, and human-gated ``purge_trashed_only()``.
"""

from __future__ import annotations

import contextlib
import errno
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
from typing import Any, Callable, Iterator, Mapping

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    _fcntl = None  # type: ignore[assignment]

if __package__:
    from .cns_storage import (
        AppendResult,
        ArtifactEntry,
        ArtifactLockedError,
        ArtifactMeta,
        ArtifactNotFoundError,
        CREATE_IF_ABSENT,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        DEFAULT_SCOPE_LATTICE,
        ExpectedVersion,
        Locked,
        MountNotFoundError,
        ObjRef,
        PathEscapeError,
        ReadResult,
        Readable,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        ScopeViolationError,
        StatResult,
        StorageError,
        StoreCapabilities,
        UNCONDITIONAL,
        VersionConflictError,
        ViewerContext,
        WriteResult,
        _check_confined_lexical_path,
        _dual_read_meta_key,
        extract_epic_meta_prefix,
        is_relocation_control_key,
        is_split_control_key,
        is_split_engine_write_allowed,
        is_valid_scope_id,
        normalize_scope_id,
        parse_obj_ref,
        register_default_git_plain_factory,
        validate_mount_id,
        validate_purge_trashed_only,
        validate_scope_id,
    )
else:  # pragma: no cover - direct framework/ import path
    from cns_storage import (  # type: ignore[no-redef]
        AppendResult,
        ArtifactEntry,
        ArtifactLockedError,
        ArtifactMeta,
        ArtifactNotFoundError,
        CREATE_IF_ABSENT,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        DEFAULT_SCOPE_LATTICE,
        ExpectedVersion,
        Locked,
        MountNotFoundError,
        ObjRef,
        PathEscapeError,
        ReadResult,
        Readable,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        ScopeViolationError,
        StatResult,
        StorageError,
        StoreCapabilities,
        UNCONDITIONAL,
        VersionConflictError,
        ViewerContext,
        WriteResult,
        _check_confined_lexical_path,
        _dual_read_meta_key,
        extract_epic_meta_prefix,
        is_relocation_control_key,
        is_split_control_key,
        is_split_engine_write_allowed,
        is_valid_scope_id,
        normalize_scope_id,
        parse_obj_ref,
        register_default_git_plain_factory,
        validate_mount_id,
        validate_purge_trashed_only,
        validate_scope_id,
    )

_LOCAL_PRIVATE_PREFIXES: tuple[str, ...] = (
    ".cns-local/",
    ".eos-local/",
    ".cns-board/",
    ".eos-board/",
    ".cns-chat/",
    ".eos-chat/",
    "internal/private/",
)

_SCOPED_BOARD_SHARD_RE = re.compile(r"^(?:\.cns-board|\.eos-board)/scopes/[0-9a-f]{16}/[^/]")

_STREAM_CONFIG_CANDIDATES: tuple[str, ...] = (
    "cns/cns_repo_config.yaml",
    "eos/cns_repo_config.yaml",
    "eos/eos_repo_config.yaml",
    "framework/cns_repo_config.yaml",
    "cns_repo_config.yaml",
    "cns/cns_local_streams.yaml",
    "eos/cns_local_streams.yaml",
    "eos/eos_local_streams.yaml",
    ".cns-local/cns_local_streams.yaml",
    ".cns-local/eos_local_streams.yaml",
    ".eos-local/cns_local_streams.yaml",
    ".eos-local/eos_local_streams.yaml",
)

_POLICY_CONFIG_CANDIDATES: tuple[str, ...] = (
    "cns/cns_repo_config.yaml",
    "eos/cns_repo_config.yaml",
    "eos/eos_repo_config.yaml",
    "framework/cns_repo_config.yaml",
    "cns_repo_config.yaml",
    ".cns-local/privacy_policy.yaml",
    ".eos-local/privacy_policy.yaml",
)

# Pure-stdlib mirror of cns_privacy.DEFAULT_FORCE_PRIVATE_TAGS and
# cns_privacy._LOCAL_PRIVATE_ONLY_CATEGORIES so zero-config repos enforce
# built-in tag floors without importing cns_privacy/PyYAML.
_BUILTIN_FORCE_PRIVATE_TAGS: tuple[str, ...] = (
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
_BUILTIN_LOCAL_PRIVATE_ONLY_CATEGORIES: tuple[str, ...] = (
    "personal-phi",
    "personal-hr",
    "founder-only",
    "phi",
    "hr-private",
    "private-email",
)


def _global_master_policy_paths() -> tuple[str, ...]:
    """Return candidate global ``master_policy.yaml`` paths using pure stdlib."""
    global_home = (os.environ.get("CNS_GLOBAL_HOME") or os.environ.get("EOS_GLOBAL_HOME") or "").strip()
    if global_home:
        return (os.path.join(os.path.expanduser(global_home), "master_policy.yaml"),)
    home = os.path.expanduser("~")
    return (
        os.path.join(home, ".cns", "master_policy.yaml"),
        os.path.join(home, ".eos", "master_policy.yaml"),
    )

_SCOPE_SIDECAR_NAME_RE = re.compile(r"^storage_(?:scopes|idem)_[a-z0-9][a-z0-9._-]*\.json$")


def _is_scope_sidecar_path(repo_root: Path, candidate: Path) -> bool:
    """Return True for internal adapter scope sidecars directly under ``.cns-local/`` or ``.eos-local/``."""
    return (
        candidate.parent.parent == repo_root
        and candidate.parent.name in (".cns-local", ".eos-local")
        and bool(_SCOPE_SIDECAR_NAME_RE.match(candidate.name))
    )


def _is_broadening_scope_change(old_scope: ScopeId, new_scope: ScopeId) -> bool:
    """Return True when ``new_scope`` widens visibility relative to ``old_scope``."""
    if old_scope == new_scope:
        return False
    if old_scope == _SCOPE_CONFLICT or new_scope == _SCOPE_CONFLICT:
        return True
    if DEFAULT_SCOPE_LATTICE.lt(new_scope, old_scope):
        return True
    if new_scope in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE) and old_scope not in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE):
        return True
    return False

_SINGLETON_LOCK = threading.RLock()
_SINGLETON_STORES: dict[tuple[Path, str], GitPlainStore] = {}
_REPO_LOCKS: dict[Path, threading.RLock] = {}

O_APPEND_MAX_LINE_BYTES: int = 4096
VALID_FSYNC_MODES: tuple[str, ...] = ("strict", "batch", "checkpoint")
_CARD_EVENT_SHARD_RE = re.compile(
    r"(?:^|/)(?:_cns|_eos)/events/cards/[0-9a-f]{2}/[A-Za-z0-9][A-Za-z0-9._-]*\.jsonl$"
)


def is_card_event_shard_path(logical_key: str) -> bool:
    """Return True for sharded card event JSONL logs eligible for POSIX ``O_APPEND``."""
    return bool(_CARD_EVENT_SHARD_RE.search(str(logical_key or "").replace("\\", "/")))


def fast_o_append_line(
    target: Path,
    line_bytes: bytes,
    *,
    mode: int | None = None,
    fsync_mode: str = "strict",
) -> tuple[os.stat_result, int]:
    """Append a single ``<= 4 KiB`` JSONL line via POSIX ``O_APPEND`` without full-file rewrite.

    Returns ``(post_stat, bytes_written)``. Respects ``fsync_mode``:
      - ``"strict"``: calls ``os.fsync(fd)`` on every append.
      - ``"batch"`` / ``"checkpoint"``: skips per-line ``fsync`` so high-churn event
        logs avoid 2x fsync amplification; callers flush at wave/checkpoint boundaries.
    """
    if fsync_mode not in VALID_FSYNC_MODES:
        raise ValueError(f"Invalid fsync_mode {fsync_mode!r}; expected one of {VALID_FSYNC_MODES}")
    payload = line_bytes if line_bytes.endswith(b"\n") else line_bytes + b"\n"
    if len(payload) > O_APPEND_MAX_LINE_BYTES:
        raise ValueError(f"O_APPEND fast path requires <= {O_APPEND_MAX_LINE_BYTES} bytes, got {len(payload)}")
    if target.is_symlink():
        raise PathEscapeError(f"Refusing symlink target for O_APPEND: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    open_flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    file_mode = 0o600 if mode == 0o600 else (mode if mode is not None else 0o644)
    try:
        fd = os.open(str(target), open_flags, file_mode)
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.ELOOP:
            raise PathEscapeError(f"Refusing symlink traversal for O_APPEND: {target}") from exc
        raise StorageError(f"Failed to open {target} for O_APPEND: {exc}") from exc
    try:
        st_before = os.fstat(fd)
        if not stat.S_ISREG(st_before.st_mode):
            raise PathEscapeError(f"Refusing non-regular file for O_APPEND: {target}")
        if mode is not None:
            try:
                os.fchmod(fd, mode)
            except OSError:
                pass
        # O(1) tail-byte newline check only when file already has content
        write_buf = payload
        if st_before.st_size > 0:
            try:
                rfd = os.open(str(target), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                try:
                    os.lseek(rfd, -1, os.SEEK_END)
                    if os.read(rfd, 1) != b"\n":
                        write_buf = b"\n" + payload
                finally:
                    os.close(rfd)
            except OSError:
                pass
        written = os.write(fd, write_buf)
        if written != len(write_buf):
            # Finish short write defensively
            view = memoryview(write_buf)[written:]
            while view:
                n = os.write(fd, view)
                if n <= 0:
                    raise StorageError(f"Short O_APPEND write stalled for {target}")
                view = view[n:]
                written += n
        if fsync_mode == "strict":
            os.fsync(fd)
        post_st = os.fstat(fd)
        return post_st, written
    finally:
        os.close(fd)


def _import_atomic() -> Any:
    """Lazy-import ``_atomic`` only during mutations to keep read/startup paths yaml-free."""
    if __package__:
        from . import _atomic
        return _atomic
    import _atomic
    return _atomic


def _repo_lock_for(repo_root: Path) -> threading.RLock:
    with _SINGLETON_LOCK:
        lock = _REPO_LOCKS.get(repo_root)
        if lock is None:
            lock = threading.RLock()
            _REPO_LOCKS[repo_root] = lock
        return lock


def _compute_version_token(st: os.stat_result, content_hash: str) -> str:
    return f"{st.st_mtime_ns}:{st.st_size}:{content_hash[:16]}"


def _read_regular_nofollow(path: Path, *, max_bytes: int, ref_uri: str) -> tuple[bytes, os.stat_result]:
    """Read a regular non-symlink file atomically without following symlinks."""
    if path.is_symlink():
        raise PathEscapeError(f"Symlink target rejected: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except FileNotFoundError as exc:
        raise ArtifactNotFoundError(f"Artifact not found: {ref_uri}") from exc
    except OSError as exc:
        # ELOOP when O_NOFOLLOW hits a symlink on POSIX.
        if getattr(exc, "errno", None) == errno.ELOOP:
            raise PathEscapeError(f"Symlink traversal rejected: {path}") from exc
        raise StorageError(f"Failed to open artifact {ref_uri}: {exc}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise StorageError(f"Artifact {ref_uri} is not a regular file")
        if st.st_size > max_bytes:
            raise StorageError(
                f"Artifact {ref_uri} exceeds max_bytes={max_bytes} ({st.st_size} bytes)"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise StorageError(
                    f"Artifact {ref_uri} exceeds max_bytes={max_bytes}"
                )
            chunks.append(chunk)
        return b"".join(chunks), st
    finally:
        os.close(fd)


_SCOPE_CONFLICT = "__cns_scope_conflict__"
_ISOLATED_SCOPE_PREFIXES: tuple[str, ...] = ("mount:", "tenant:", "stream:")


def _is_isolated_scope(scope_id: str) -> bool:
    return scope_id.startswith(_ISOLATED_SCOPE_PREFIXES)


def _clamp_boundary_scope(a: str, b: str) -> str:
    """Combine scopes across boundary layers without collapsing incomparable conflicts.

    Matches ``cns_recall_shards._clamp_scope_with_floor`` / ``cns_housekeep._narrow_boundary_scope_id``:
    - Core tiers tighten monotonically (``public < repo_private < local_private``).
    - ``public`` / ``repo_private`` tighten up to an isolated scope (``mount:*``/``tenant:*``/``stream:*``).
    - Comparable lattice edges resolve to the upper bound.
    - Invalid or incomparable cross-boundary pairs (e.g. ``mount:vault`` vs ``mount:other``,
      ``mount:vault`` vs ``local_private``) return ``_SCOPE_CONFLICT`` so no viewer
      (including ``ViewerContext.local_cli()``) can read them.
    """
    if a == _SCOPE_CONFLICT or b == _SCOPE_CONFLICT:
        return _SCOPE_CONFLICT
    if not is_valid_scope_id(a) or not is_valid_scope_id(b):
        return _SCOPE_CONFLICT
    if a == b:
        return a
    if a == SCOPE_PUBLIC:
        return b
    if b == SCOPE_PUBLIC:
        return a
    if a == SCOPE_REPO_PRIVATE:
        return b
    if b == SCOPE_REPO_PRIVATE:
        return a
    if DEFAULT_SCOPE_LATTICE.leq(a, b):
        return b
    if DEFAULT_SCOPE_LATTICE.leq(b, a):
        return a
    return _SCOPE_CONFLICT


def _more_restrictive_scope(a: ScopeId, b: ScopeId) -> ScopeId:
    """Enforce monotonic scope floor: local_private > isolated (mount:*/tenant:*/stream:*) > repo_private > public."""
    if a == b:
        return a
    if a == SCOPE_LOCAL_PRIVATE or b == SCOPE_LOCAL_PRIVATE:
        return SCOPE_LOCAL_PRIVATE
    a_iso = _is_isolated_scope(a)
    b_iso = _is_isolated_scope(b)
    if a_iso and b_iso:
        return SCOPE_LOCAL_PRIVATE
    if a_iso:
        return a
    if b_iso:
        return b
    if a == SCOPE_REPO_PRIVATE or b == SCOPE_REPO_PRIVATE:
        return SCOPE_REPO_PRIVATE
    return SCOPE_PUBLIC


def _is_local_private_rel(rel_posix: str) -> bool:
    for prefix in _LOCAL_PRIVATE_PREFIXES:
        if rel_posix.startswith(prefix) or rel_posix == prefix.rstrip("/"):
            return True
    return False


def _is_scoped_board_shard_rel(rel_posix: str) -> bool:
    """Return True only for explicit ``(.cns-board|.eos-board)/scopes/<16-hex>/<file>`` shards."""
    return bool(_SCOPED_BOARD_SHARD_RE.match(rel_posix))


def _clamp_local_private_override(rel_posix: str, candidate: str) -> str:
    """Clamp scope overrides on local-private paths fail-closed.

    - ``_SCOPE_CONFLICT`` propagates unchanged.
    - Non-local-private paths: return ``candidate`` unchanged.
    - Explicit board scope shards (``^(\\.cns-board|\\.eos-board)/scopes/[0-9a-f]{16}/[^/]``):
      honor any explicit non-public ``scope_id`` (``repo_private``, ``mount:*``,
      ``tenant:*``, ``stream:*``, ``local_private``); never allow ``public``.
    - All other ``.cns-board/`` and ``.eos-board/`` paths: unconditionally ``local_private``.
    - Other local-private prefixes: reject ``public`` / ``repo_private`` overrides
      (clamping to ``local_private``) while preserving isolated mount/tenant/stream scopes.
    """
    if candidate == _SCOPE_CONFLICT:
        return _SCOPE_CONFLICT
    if not _is_local_private_rel(rel_posix):
        return candidate
    if _is_scoped_board_shard_rel(rel_posix):
        return SCOPE_LOCAL_PRIVATE if candidate == SCOPE_PUBLIC else candidate
    if rel_posix.startswith((".cns-board/", ".eos-board/")) or rel_posix in (".cns-board", ".eos-board"):
        return SCOPE_LOCAL_PRIVATE
    if candidate in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE):
        return SCOPE_LOCAL_PRIVATE
    return candidate


def _strip_yaml_scalar(raw_val: str) -> str:
    val = raw_val.strip()
    if not val:
        return ""
    if val[0] in ("'", '"'):
        quote = val[0]
        end = val.find(quote, 1)
        if end != -1:
            return val[1:end].strip()
        return val.strip(quote).strip()
    for idx, ch in enumerate(val):
        if ch == "#" and idx > 0 and val[idx - 1].isspace():
            val = val[:idx].rstrip()
            break
    return val.strip()


def _parse_inline_yaml_tags(raw_val: str) -> list[str]:
    """Parse inline YAML tags (flow list ``[a, b]``, comma-separated, or scalar) without PyYAML."""
    val = raw_val.strip()
    if not val or val.startswith("#"):
        return []
    # Strip trailing inline comment outside quotes/brackets.
    in_quote: str | None = None
    in_bracket = 0
    for idx, ch in enumerate(val):
        if in_quote:
            if ch == in_quote and (idx == 0 or val[idx - 1] != "\\"):
                in_quote = None
            continue
        if ch in ("'", '"'):
            in_quote = ch
        elif ch == "[":
            in_bracket += 1
        elif ch == "]" and in_bracket > 0:
            in_bracket -= 1
        elif ch == "#" and in_bracket == 0 and idx > 0 and val[idx - 1].isspace():
            val = val[:idx].rstrip()
            break
    if not val:
        return []
    if val.lower() in ("null", "none", "~", "[]"):
        return []
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        items: list[str] = []
        buf: list[str] = []
        q: str | None = None
        for idx, ch in enumerate(inner):
            if q:
                buf.append(ch)
                if ch == q and (idx == 0 or inner[idx - 1] != "\\"):
                    q = None
                continue
            if ch in ("'", '"'):
                q = ch
                buf.append(ch)
            elif ch == ",":
                tok = _strip_yaml_scalar("".join(buf)).lower()
                if tok and tok not in ("null", "none", "~"):
                    items.append(tok)
                buf = []
            else:
                buf.append(ch)
        if buf:
            tok = _strip_yaml_scalar("".join(buf)).lower()
            if tok and tok not in ("null", "none", "~"):
                items.append(tok)
        return items
    stripped = _strip_yaml_scalar(val)
    if not stripped or stripped.lower() in ("null", "none", "~"):
        return []
    if val[0] in ("'", '"'):
        return [t.strip().lower() for t in stripped.split(",") if t.strip()]
    return [t.strip().lower() for t in stripped.split(",") if t.strip()]


def _extract_front_matter_tags(rel_posix: str, data: bytes) -> tuple[str, ...]:
    """Extract normalized YAML front-matter ``tags`` from Markdown without importing PyYAML."""
    if not rel_posix.lower().endswith((".md", ".markdown")):
        return ()
    head = data[:8192]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    if not (head.startswith(b"---\n") or head.startswith(b"---\r\n")):
        return ()
    try:
        text = head.decode("utf-8", errors="ignore")
    except Exception:
        return ()
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ()

    tags: list[str] = []
    seen: set[str] = set()
    in_tags_list = False
    for line in lines[1:]:
        stripped = line.strip()
        if stripped == "---":
            break
        if in_tags_list:
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("- ") or stripped == "-" or stripped.startswith("-\t"):
                item_raw = stripped[1:].strip()
                item = _strip_yaml_scalar(item_raw).lower()
                if item and item not in ("null", "none", "~") and item not in seen:
                    seen.add(item)
                    tags.append(item)
                continue
            in_tags_list = False
        if not stripped or stripped.startswith("#") or line[0].isspace():
            continue
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        if key.strip().lower() == "tags":
            val_s = raw_val.strip()
            if not val_s or val_s.startswith("#"):
                in_tags_list = True
            else:
                for t in _parse_inline_yaml_tags(val_s):
                    if t and t not in seen:
                        seen.add(t)
                        tags.append(t)
    return tuple(tags)


def _infer_front_matter_scope(rel_posix: str, data: bytes) -> ScopeId | None:
    """Inspect full bounded YAML front-matter header without importing PyYAML.

    Precedence (deterministic, line-order independent, fail-closed):
      1. Evaluate explicit ``scope_id`` (validated via ``normalize_scope_id``;
         conflicting duplicate ``scope_id`` entries fail closed to ``local_private``)
         AND restrictive boolean/visibility markers (``is_private`` /
         ``local_private`` / ``private: true``, ``visibility: local_private|private``,
         ``visibility: repo_private``).
      2. Never allow a broader explicit ``scope_id`` (e.g. ``public`` or
         ``repo_private``) to downgrade a stricter privacy marker. Isolated
         ``mount:*`` / ``tenant:*`` / ``stream:*`` scopes are preserved so they
         cannot be collapsed into ``local_private``.
      3. Otherwise ``visibility: public`` -> ``public``.
    """
    if not rel_posix.lower().endswith((".md", ".markdown")):
        return None
    head = data[:8192]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    if not (head.startswith(b"---\n") or head.startswith(b"---\r\n")):
        return None
    try:
        text = head.decode("utf-8", errors="ignore")
    except Exception:
        return None
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None

    explicit_scope: ScopeId | None = None
    vis_isolated_scope: ScopeId | None = None
    vis_isolated_conflict = False
    saw_local_private = False
    saw_repo_private = False
    saw_public = False

    for line in lines[1:]:
        stripped = line.strip()
        if stripped == "---":
            break
        if not stripped or stripped.startswith("#") or line[0].isspace():
            continue
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key_norm = key.strip().lower()
        val_norm = _strip_yaml_scalar(raw_val)
        if key_norm == "scope_id":
            low = val_norm.lower()
            if val_norm and low not in ("null", "none", "~"):
                norm_sc = normalize_scope_id(low)
                if explicit_scope is None:
                    explicit_scope = norm_sc
                elif explicit_scope != norm_sc:
                    explicit_scope = SCOPE_LOCAL_PRIVATE
        elif key_norm == "visibility":
            low = val_norm.lower()
            if not low or low in ("null", "none", "~", "tracked", "false"):
                continue
            if low in ("private", "local_private"):
                saw_local_private = True
            elif low == "repo_private":
                saw_repo_private = True
            elif low == "public":
                saw_public = True
            elif low.startswith(("mount:", "tenant:", "stream:")):
                iso_sc = normalize_scope_id(low)
                if iso_sc == SCOPE_LOCAL_PRIVATE:
                    saw_local_private = True
                    vis_isolated_conflict = True
                elif vis_isolated_scope is None:
                    vis_isolated_scope = iso_sc
                elif vis_isolated_scope != iso_sc:
                    saw_local_private = True
                    vis_isolated_conflict = True
            else:
                saw_local_private = True
        elif key_norm in ("is_private", "local_private", "private") and val_norm.lower() in ("true", "yes", "1"):
            saw_local_private = True

    if explicit_scope is not None:
        if _is_isolated_scope(explicit_scope):
            if vis_isolated_conflict or (
                vis_isolated_scope is not None and vis_isolated_scope != explicit_scope
            ):
                return SCOPE_LOCAL_PRIVATE
            if saw_local_private:
                return _SCOPE_CONFLICT
            return explicit_scope
        if vis_isolated_scope is not None and (
            explicit_scope == SCOPE_LOCAL_PRIVATE or saw_local_private
        ):
            return _SCOPE_CONFLICT
        if saw_local_private:
            return SCOPE_LOCAL_PRIVATE
        if vis_isolated_scope is not None:
            return vis_isolated_scope
        if saw_repo_private and explicit_scope == SCOPE_PUBLIC:
            return SCOPE_REPO_PRIVATE
        return explicit_scope
    if saw_local_private:
        if vis_isolated_scope is not None and not vis_isolated_conflict:
            return _SCOPE_CONFLICT
        return SCOPE_LOCAL_PRIVATE
    if vis_isolated_scope is not None:
        return vis_isolated_scope
    if saw_repo_private:
        return SCOPE_REPO_PRIVATE
    if saw_public:
        return SCOPE_PUBLIC
    return None


def _default_scope_for_rel(rel_posix: str, default_scope: ScopeId) -> ScopeId:
    if _is_local_private_rel(rel_posix):
        return SCOPE_LOCAL_PRIVATE
    return default_scope


def _encode_content(content: bytes | str) -> bytes:
    if isinstance(content, (bytes, bytearray)):
        return bytes(content)
    if isinstance(content, str):
        return content.encode("utf-8")
    raise TypeError(f"Expected bytes or str content, got {type(content).__name__}")


def _guess_media_type(rel_posix: str, *, is_binary: bool) -> str:
    if is_binary:
        return "application/octet-stream"
    low = rel_posix.lower()
    if low.endswith(".json"):
        return "application/json"
    if low.endswith(".jsonl"):
        return "application/x-ndjson"
    if low.endswith((".yaml", ".yml")):
        return "application/yaml"
    return "text/markdown"


class GitPlainStore:
    """Default pure-stdlib Git/Markdown :class:`ArtifactStoreProvider` implementation."""

    def __init__(
        self,
        repo_root: Path | str,
        *,
        mount_id: str = DEFAULT_MOUNT,
        default_scope: ScopeId | None = None,
        scope_resolver: Callable[[ObjRef, Path], ScopeId] | None = None,
        fsync_mode: str = "strict",
        allow_plaintext_disk_index: bool = True,
    ) -> None:
        validate_mount_id(mount_id)
        if fsync_mode not in VALID_FSYNC_MODES:
            raise ValueError(f"Invalid fsync_mode {fsync_mode!r}; expected one of {VALID_FSYNC_MODES}")
        if default_scope is None:
            eff_default_scope: ScopeId = (
                SCOPE_PUBLIC if mount_id == DEFAULT_MOUNT else SCOPE_REPO_PRIVATE
            )
        else:
            eff_default_scope = validate_scope_id(default_scope)
        self._repo_root: Path = Path(repo_root).expanduser().resolve()
        self._mount_id: str = mount_id
        self._default_scope: ScopeId = eff_default_scope
        self._scope_resolver = scope_resolver
        self._fsync_mode: str = fsync_mode
        self._allow_plaintext_disk_index: bool = bool(allow_plaintext_disk_index)
        self._caps = StoreCapabilities(
            backend_id=DEFAULT_BACKEND,
            posix_path_backed=True,
            supports_cas=True,
            supports_append_log=True,
            supports_blobs=True,
            supports_worktrees=True,
            supports_git_history=True,
            supports_locking=True,
            allow_plaintext_disk_index=self._allow_plaintext_disk_index,
        )
        self._lock = _repo_lock_for(self._repo_root)
        self._repo_root_str: str = str(self._repo_root)
        self._stream_cfg_strs: tuple[tuple[str, str], ...] = tuple(
            (rel, os.path.join(self._repo_root_str, rel))
            for rel in _STREAM_CONFIG_CANDIDATES
        )
        self._stream_parent_dirs: tuple[str, ...] = tuple(
            dict.fromkeys(os.path.dirname(full) or self._repo_root_str for _, full in self._stream_cfg_strs)
        )
        self._stream_dir_cache: tuple[tuple[tuple[int, int, int] | None, ...], tuple[tuple[str, str], ...]] | None = None
        self._policy_cfg_strs: tuple[tuple[str, str], ...] = tuple(
            (rel, os.path.join(self._repo_root_str, rel))
            for rel in _POLICY_CONFIG_CANDIDATES
        )
        self._policy_parent_dirs: tuple[str, ...] = tuple(
            dict.fromkeys(os.path.dirname(full) or self._repo_root_str for _, full in self._policy_cfg_strs)
        )
        self._policy_dir_cache: tuple[tuple[tuple[int, int, int] | None, ...], tuple[tuple[str, str], ...]] | None = None
        self._policy_tags_cache: tuple[tuple[Any, ...], tuple[str, ...], tuple[str, ...], frozenset[str], bool] | None = None
        self._sidecar_raw_rel: str = f".cns-local/storage_scopes_{self._mount_id}.json"
        self._sidecar_cns_rel: str = self._sidecar_raw_rel
        self._sidecar_eos_rel: str = f".eos-local/storage_scopes_{self._mount_id}.json"
        self._sidecar_cns_dir: str = os.path.join(self._repo_root_str, ".cns-local")
        self._sidecar_eos_dir: str = os.path.join(self._repo_root_str, ".eos-local")
        self._sidecar_cns_path_str: str = os.path.join(
            self._sidecar_cns_dir, f"storage_scopes_{self._mount_id}.json"
        )
        self._sidecar_eos_path_str: str = os.path.join(
            self._sidecar_eos_dir, f"storage_scopes_{self._mount_id}.json"
        )
        self._sidecar_cns_path: Path = Path(self._sidecar_cns_path_str)
        self._sidecar_eos_path: Path = Path(self._sidecar_eos_path_str)
        self._sidecar_path_cache: tuple[tuple[int, int, int], tuple[int, int, int], str, Path] | None = None
        self._scope_map: dict[str, str] = {}
        self._scope_map_cns_raw: dict[str, ScopeId] = {}
        self._scope_map_cns_conflicts: dict[str, list[tuple[str, ScopeId]]] = {}
        self._scope_cache_sig: tuple[tuple[int, int, int] | None, tuple[int, int, int] | None] | None = None
        self._epic_scope_cache: dict[str, tuple[tuple[int, int, int] | None, str | None, tuple[str, ...]]] = {}
        self._stream_scope_cache: tuple[tuple[Any, ...], tuple[tuple[str, str], ...], bool] | None = None
        self._idempotency_map: dict[tuple[str, str, str], AppendResult] = {}
        self._idem_cache_sig: tuple[Path, int, int, int] | None = None

    @contextlib.contextmanager
    def _mount_mutex(self) -> Iterator[None]:
        """Acquire both in-process RLock and cross-process POSIX ``flock`` for this mount."""
        with self._lock:
            if _fcntl is None:
                yield
                return
            lock_hash = hashlib.sha256(f"{self._repo_root}:{self._mount_id}".encode("utf-8")).hexdigest()[:24]
            lock_path = Path(tempfile.gettempdir()) / f"cns_git_plain_{lock_hash}.lock"
            flags = os.O_CREAT | os.O_RDWR
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(str(lock_path), flags, 0o600)
            try:
                _fcntl.flock(fd, _fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    try:
                        _fcntl.flock(fd, _fcntl.LOCK_UN)
                    except OSError:
                        pass
            finally:
                os.close(fd)

    def _idem_sidecar_path(self, *, for_write: bool) -> tuple[str, Path]:
        raw_rel = f".cns-local/storage_idem_{self._mount_id}.json"
        eff_rel = _dual_read_meta_key(raw_rel, self._repo_root, for_write=for_write)
        target = _check_confined_lexical_path(self._repo_root, Path(eff_rel))
        return eff_rel, target

    def _load_idem_map_locked(self) -> dict[tuple[str, str, str], AppendResult]:
        eff_rel, sidecar_path = self._idem_sidecar_path(for_write=False)
        try:
            st = os.lstat(sidecar_path)
        except FileNotFoundError:
            self._idempotency_map = {}
            self._idem_cache_sig = None
            return self._idempotency_map
        except OSError:
            return self._idempotency_map
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return self._idempotency_map
        sig = (sidecar_path, st.st_ino, st.st_mtime_ns, st.st_size)
        if self._idem_cache_sig == sig:
            return self._idempotency_map
        try:
            raw_bytes, read_st = _read_regular_nofollow(
                sidecar_path,
                max_bytes=self._caps.max_artifact_bytes,
                ref_uri=f"cns://{DEFAULT_BACKEND}/{self._mount_id}/{eff_rel}",
            )
            decoded = json.loads(raw_bytes.decode("utf-8"))
        except (StorageError, UnicodeDecodeError, json.JSONDecodeError):
            return self._idempotency_map
        entries_raw = decoded.get("entries") if isinstance(decoded, dict) else None
        loaded: dict[tuple[str, str, str], AppendResult] = {}
        if isinstance(entries_raw, dict):
            for packed_key, meta in entries_raw.items():
                if not isinstance(packed_key, str) or not isinstance(meta, dict):
                    continue
                parts = packed_key.split("\x00", 2)
                if len(parts) != 3:
                    continue
                lkey, sc_id, idem_k = parts
                ref = ObjRef(backend=DEFAULT_BACKEND, mount=self._mount_id, logical_key=lkey)
                loaded[(lkey, sc_id, idem_k)] = AppendResult(
                    ref=ref,
                    scope_id=normalize_scope_id(meta.get("scope_id") or sc_id),
                    seq=int(meta.get("seq") or 0),
                    version_token=str(meta.get("version_token") or ""),
                    content_hash=str(meta.get("content_hash") or ""),
                    idempotency_key=idem_k,
                    deduplicated=True,
                )
        self._idempotency_map = loaded
        self._idem_cache_sig = (sidecar_path, read_st.st_ino, read_st.st_mtime_ns, read_st.st_size)
        return self._idempotency_map

    def _persist_idem_map_locked(self) -> None:
        eff_rel, sidecar_path = self._idem_sidecar_path(for_write=True)
        _check_confined_lexical_path(self._repo_root, Path(eff_rel))
        serial: dict[str, dict[str, Any]] = {}
        for (lkey, sc_id, idem_k), res in self._idempotency_map.items():
            serial[f"{lkey}\x00{sc_id}\x00{idem_k}"] = {
                "scope_id": res.scope_id,
                "seq": res.seq,
                "version_token": res.version_token,
                "content_hash": res.content_hash,
            }
        atomic = _import_atomic()
        atomic.atomic_write_json(sidecar_path, {"version": 1, "entries": serial}, mode=0o600)
        try:
            post_st = os.lstat(sidecar_path)
            self._idem_cache_sig = (sidecar_path, post_st.st_ino, post_st.st_mtime_ns, post_st.st_size)
        except OSError:
            self._idem_cache_sig = None

    @property
    def repo_root(self) -> Path:
        return self._repo_root

    @property
    def mount_id(self) -> str:
        return self._mount_id

    def capabilities(self) -> StoreCapabilities:
        return self._caps

    def _validate_ref_target(self, ref: ObjRef) -> ObjRef:
        if not isinstance(ref, ObjRef):
            ref = parse_obj_ref(ref, default_backend=DEFAULT_BACKEND, default_mount=self._mount_id)
        if ref.backend != self._caps.backend_id or ref.mount != self._mount_id:
            raise MountNotFoundError(
                f"GitPlainStore({self._mount_id!r}) cannot serve ref {ref.uri!r}"
            )
        return ref

    def _resolve_confined(
        self,
        ref: ObjRef,
        *,
        for_write: bool,
    ) -> tuple[ObjRef, Path, Path | None]:
        """Resolve ``ref`` with confinement and ``_cns``/``_eos`` dual-read."""
        self._validate_ref_target(ref)
        # First verify the raw logical key itself has no traversal or symlinks.
        raw_target = _check_confined_lexical_path(self._repo_root, Path(ref.logical_key))
        eff_rel = _dual_read_meta_key(ref.logical_key, self._repo_root, for_write=for_write)
        if eff_rel == ref.logical_key:
            target = raw_target
        else:
            target = _check_confined_lexical_path(self._repo_root, Path(eff_rel))
        eff_ref = ObjRef(backend=ref.backend, mount=ref.mount, logical_key=eff_rel)
        legacy_path = target if "_eos" in eff_rel.split("/") else None
        return eff_ref, target, legacy_path

    def _scope_sidecar_path(self, *, for_write: bool) -> tuple[str, Path]:
        eff_rel = _dual_read_meta_key(self._sidecar_raw_rel, self._repo_root, for_write=for_write)
        target = _check_confined_lexical_path(self._repo_root, Path(eff_rel))
        return eff_rel, target

    def _stat_scope_sidecar_pair(
        self,
        dir_str: str,
        rel_path: str,
        file_str: str,
        file_path: Path,
    ) -> tuple[int, int, int] | None:
        try:
            st_d = os.lstat(dir_str)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise StorageError(f"Failed to stat scope sidecar directory for {rel_path}: {exc}") from exc
        if stat.S_ISLNK(st_d.st_mode):
            raise PathEscapeError(f"Symlink scope sidecar directory rejected: {dir_str}")
        if not stat.S_ISDIR(st_d.st_mode):
            raise StorageError(f"Scope sidecar parent for {rel_path} is not a directory")
        try:
            st_f = os.lstat(file_str)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise StorageError(f"Failed to stat scope sidecar {rel_path}: {exc}") from exc
        if stat.S_ISLNK(st_f.st_mode):
            raise PathEscapeError(f"Symlink scope sidecar rejected: {file_path}")
        if not stat.S_ISREG(st_f.st_mode):
            raise StorageError(f"Scope sidecar {rel_path} is not a regular file")
        return (int(st_f.st_ino), int(st_f.st_mtime_ns), int(st_f.st_size))

    def _read_scope_sidecar_entries(
        self,
        rel_path: str,
        file_path: Path,
        *,
        raw_conflicts_out: dict[str, list[tuple[str, ScopeId]]] | None = None,
    ) -> tuple[dict[str, ScopeId], tuple[int, int, int]]:
        raw_bytes, read_st = _read_regular_nofollow(
            file_path,
            max_bytes=self._caps.max_artifact_bytes,
            ref_uri=f"cns://{DEFAULT_BACKEND}/{self._mount_id}/{rel_path}",
        )
        try:
            decoded = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise StorageError(f"Corrupt scope sidecar {rel_path}: {exc}") from exc

        if not isinstance(decoded, dict):
            raise StorageError(f"Scope sidecar {rel_path} must contain a JSON object")

        if (
            "scopes" in decoded
            and isinstance(decoded.get("scopes"), dict)
            and set(decoded.keys()) <= {"version", "scopes"}
        ):
            raw_entries: Mapping[str, Any] = decoded["scopes"]
        else:
            raw_entries = decoded

        loaded: dict[str, ScopeId] = {}
        seen_raw: dict[str, list[tuple[str, ScopeId]]] | None = (
            {} if raw_conflicts_out is not None else None
        )
        for key, val in raw_entries.items():
            if not isinstance(key, str) or not key.strip() or "\x00" in key:
                raise StorageError(f"Invalid key in scope sidecar {rel_path}: {key!r}")
            norm_key = key.replace("\\", "/").strip("/")
            if not norm_key or any(seg in ("", ".", "..") for seg in norm_key.split("/")):
                raise StorageError(f"Invalid key in scope sidecar {rel_path}: {key!r}")
            if not isinstance(val, str) or not val.strip():
                raise StorageError(
                    f"Invalid scope value in scope sidecar {rel_path} for {key!r}: {val!r}"
                )
            val_low = val.strip().lower()
            if not is_valid_scope_id(val_low):
                raise StorageError(
                    f"Invalid scope value in scope sidecar {rel_path} for {key!r}: {val!r}"
                )
            norm_val = val_low
            prev = loaded.get(norm_key)
            loaded[norm_key] = (
                _clamp_boundary_scope(prev, norm_val) if prev is not None else norm_val
            )
            if seen_raw is not None:
                seen_raw.setdefault(norm_key, []).append((key, norm_val))
        if raw_conflicts_out is not None and seen_raw is not None:
            for norm_k, merged_v in loaded.items():
                if merged_v == _SCOPE_CONFLICT:
                    raw_conflicts_out[norm_k] = seen_raw[norm_k]
        return loaded, (int(read_st.st_ino), int(read_st.st_mtime_ns), int(read_st.st_size))

    def _load_scope_map_locked(self) -> dict[str, ScopeId]:
        """Lazily load, stat-invalidate, and monotonically merge ``.cns-local`` and legacy ``.eos-local`` scope sidecars."""
        try:
            cns_sig = self._stat_scope_sidecar_pair(
                self._sidecar_cns_dir,
                self._sidecar_cns_rel,
                self._sidecar_cns_path_str,
                self._sidecar_cns_path,
            )
            eos_sig = self._stat_scope_sidecar_pair(
                self._sidecar_eos_dir,
                self._sidecar_eos_rel,
                self._sidecar_eos_path_str,
                self._sidecar_eos_path,
            )
        except StorageError:
            self._scope_map = {}
            self._scope_map_cns_raw = {}
            self._scope_map_cns_conflicts = {}
            self._scope_cache_sig = None
            raise

        if cns_sig is None and eos_sig is None:
            self._scope_map = {}
            self._scope_map_cns_raw = {}
            self._scope_map_cns_conflicts = {}
            self._scope_cache_sig = None
            return self._scope_map

        sig = (cns_sig, eos_sig)
        if self._scope_cache_sig == sig:
            return self._scope_map

        merged: dict[str, str] = {}
        cns_raw: dict[str, ScopeId] = {}
        cns_conflicts: dict[str, list[tuple[str, ScopeId]]] = {}
        read_cns_sig: tuple[int, int, int] | None = None
        read_eos_sig: tuple[int, int, int] | None = None
        try:
            if cns_sig is not None:
                cns_entries, read_cns_sig = self._read_scope_sidecar_entries(
                    self._sidecar_cns_rel,
                    self._sidecar_cns_path,
                    raw_conflicts_out=cns_conflicts,
                )
                cns_raw = dict(cns_entries)
                for key, val in cns_entries.items():
                    prev = merged.get(key)
                    merged[key] = _clamp_boundary_scope(prev, val) if prev is not None else val
            if eos_sig is not None:
                eos_entries, read_eos_sig = self._read_scope_sidecar_entries(
                    self._sidecar_eos_rel, self._sidecar_eos_path
                )
                for key, val in eos_entries.items():
                    prev = merged.get(key)
                    merged[key] = _clamp_boundary_scope(prev, val) if prev is not None else val
        except StorageError:
            self._scope_map = {}
            self._scope_map_cns_raw = {}
            self._scope_map_cns_conflicts = {}
            self._scope_cache_sig = None
            raise

        self._scope_map = merged
        self._scope_map_cns_raw = cns_raw
        self._scope_map_cns_conflicts = cns_conflicts
        self._scope_cache_sig = (read_cns_sig, read_eos_sig)
        return self._scope_map

    def _persist_scope_map_locked(self) -> None:
        eff_rel, sidecar_path = self._scope_sidecar_path(for_write=True)
        _check_confined_lexical_path(self._repo_root, Path(eff_rel))
        atomic = _import_atomic()
        safe_scopes: dict[str, str] = {}
        remaining_conflicts: dict[str, list[tuple[str, ScopeId]]] = {}
        for k, v in self._scope_map.items():
            if v == _SCOPE_CONFLICT:
                conflict_pairs = self._scope_map_cns_conflicts.get(k)
                if conflict_pairs:
                    for raw_k, raw_v in conflict_pairs:
                        safe_scopes[raw_k] = raw_v
                    remaining_conflicts[k] = list(conflict_pairs)
                else:
                    orig = self._scope_map_cns_raw.get(k)
                    if orig is not None and orig != _SCOPE_CONFLICT:
                        safe_scopes[k] = orig
            else:
                safe_scopes[k] = v
        payload = {
            "version": 1,
            "scopes": dict(sorted(safe_scopes.items())),
        }
        atomic.atomic_write_json(sidecar_path, payload, mode=0o600)
        self._scope_map_cns_raw = dict(safe_scopes)
        self._scope_map_cns_conflicts = remaining_conflicts
        cns_sig = self._stat_scope_sidecar_pair(
            self._sidecar_cns_dir,
            self._sidecar_cns_rel,
            self._sidecar_cns_path_str,
            self._sidecar_cns_path,
        )
        eos_sig = self._stat_scope_sidecar_pair(
            self._sidecar_eos_dir,
            self._sidecar_eos_rel,
            self._sidecar_eos_path_str,
            self._sidecar_eos_path,
        )
        self._scope_cache_sig = (cns_sig, eos_sig)

    def _apply_mount_scope_floor(self, candidate: str) -> str:
        """Prevent front matter, sidecars, or resolvers from downgrading isolated/local_private mounts."""
        if candidate == _SCOPE_CONFLICT:
            return _SCOPE_CONFLICT
        floor = self._default_scope
        if _is_isolated_scope(floor):
            if candidate in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE):
                return floor
            return candidate
        if floor == SCOPE_LOCAL_PRIVATE and candidate != SCOPE_LOCAL_PRIVATE:
            if _is_isolated_scope(candidate):
                return candidate
            return SCOPE_LOCAL_PRIVATE
        return candidate

    def _load_force_private_tags_policy(self) -> tuple[tuple[str, ...], tuple[str, ...], frozenset[str], bool]:
        """Lazily load ``force_private_tags`` policy with stat-validated caching.

        Returns ``(force_tags, hard_tags, repo_private_allowed, fail_closed)``.
        Performs zero ``cns_privacy``/``yaml`` imports when no local policy
        config files and no global ``master_policy.yaml`` exist, while still
        enforcing pure-stdlib built-in ``DEFAULT_FORCE_PRIVATE_TAGS`` and
        ``_LOCAL_PRIVATE_ONLY_CATEGORIES`` floors.
        """
        dir_sigs_list: list[tuple[int, int, int] | None] = []
        for parent_dir in self._policy_parent_dirs:
            try:
                st_d = os.lstat(parent_dir)
            except OSError:
                dir_sigs_list.append(None)
                continue
            if stat.S_ISLNK(st_d.st_mode):
                dir_sigs_list.append((-1, int(st_d.st_ino), int(st_d.st_mtime_ns)))
            else:
                dir_sigs_list.append((int(st_d.st_ino), int(st_d.st_mtime_ns), int(st_d.st_size)))
        dir_sigs = tuple(dir_sigs_list)

        dir_cached = self._policy_dir_cache
        if dir_cached is not None and dir_cached[0] == dir_sigs:
            present_candidates = dir_cached[1]
        else:
            found_cands: list[tuple[str, str]] = []
            for rel, full_str in self._policy_cfg_strs:
                try:
                    os.lstat(full_str)
                except OSError:
                    continue
                found_cands.append((rel, full_str))
            present_candidates = tuple(found_cands)
            self._policy_dir_cache = (dir_sigs, present_candidates)

        global_mp_sigs: list[Any] = []
        global_mp_present = False
        for mp_path in _global_master_policy_paths():
            mp_parent = os.path.dirname(mp_path)
            try:
                st_p = os.lstat(mp_parent)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                global_mp_present = True
                global_mp_sigs.append(("global_mp_parent_err", mp_parent))
                continue
            if stat.S_ISLNK(st_p.st_mode):
                global_mp_present = True
                global_mp_sigs.append(("global_mp_parent_symlink", mp_parent, int(st_p.st_ino), int(st_p.st_mtime_ns)))
                continue
            try:
                st_m = os.lstat(mp_path)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                global_mp_present = True
                global_mp_sigs.append(("global_mp_err", mp_path))
                continue
            global_mp_present = True
            if stat.S_ISLNK(st_m.st_mode):
                global_mp_sigs.append(("global_mp", mp_path, "symlink"))
            else:
                global_mp_sigs.append(("global_mp", mp_path, int(st_m.st_ino), int(st_m.st_mtime_ns), int(st_m.st_size)))

        if not present_candidates and not global_mp_present:
            self._policy_tags_cache = (
                (),
                _BUILTIN_FORCE_PRIVATE_TAGS,
                _BUILTIN_LOCAL_PRIVATE_ONLY_CATEGORIES,
                frozenset(),
                False,
            )
            return _BUILTIN_FORCE_PRIVATE_TAGS, _BUILTIN_LOCAL_PRIVATE_ONLY_CATEGORIES, frozenset(), False

        sig_parts: list[Any] = []
        for rel, full_str in present_candidates:
            try:
                st = os.lstat(full_str)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                sig_parts.append((rel, "symlink"))
            else:
                sig_parts.append((rel, int(st.st_ino), int(st.st_mtime_ns), int(st.st_size)))
        if present_candidates and not sig_parts:
            self._policy_dir_cache = None
            if not global_mp_present:
                self._policy_tags_cache = (
                    (),
                    _BUILTIN_FORCE_PRIVATE_TAGS,
                    _BUILTIN_LOCAL_PRIVATE_ONLY_CATEGORIES,
                    frozenset(),
                    False,
                )
                return _BUILTIN_FORCE_PRIVATE_TAGS, _BUILTIN_LOCAL_PRIVATE_ONLY_CATEGORIES, frozenset(), False
        sig_parts.extend(global_mp_sigs)
        sig = tuple(sig_parts)
        cached = self._policy_tags_cache
        if cached is not None and cached[0] == sig:
            return cached[1], cached[2], cached[3], cached[4]

        try:
            if __package__:
                from . import cns_privacy as _cns_priv
            else:
                import cns_privacy as _cns_priv  # type: ignore[no-redef]
            policy = _cns_priv.load_privacy_policy(self._repo_root)
        except Exception:  # noqa: BLE001 — fail closed on corrupt/symlinked privacy configs
            self._policy_tags_cache = (sig, (), (), frozenset(), True)
            return (), (), frozenset(), True

        force_tags = tuple(
            dict.fromkeys(
                [
                    *[str(t).strip().lower() for t in (policy.get("force_private_tags") or []) if str(t).strip()],
                    *[str(t).strip().lower() for t in (policy.get("builtin_force_private_tags") or []) if str(t).strip()],
                ]
            )
        )
        hard_tags = tuple(
            dict.fromkeys(
                [
                    *[str(t).strip().lower() for t in (policy.get("hard_floor_tags") or []) if str(t).strip()],
                    *[str(t).strip().lower() for t in getattr(_cns_priv, "_LOCAL_PRIVATE_ONLY_CATEGORIES", ())],
                ]
            )
        )
        posture = str(policy.get("repo_posture") or "private_may_publish").strip().lower()
        posture_source = str(policy.get("repo_posture_source") or "default").strip().lower()
        explicit_team_or_local = posture in ("private_team", "local_only") and posture_source in (
            "cns_repo_config",
            "local_privacy_policy",
            "policy",
            "pin",
        )
        repo_priv_allowed = (
            frozenset(str(t).strip().lower() for t in getattr(_cns_priv, "_REPO_PRIVATE_TEAM_CATEGORIES", ()))
            if explicit_team_or_local
            else frozenset()
        )
        self._policy_tags_cache = (sig, force_tags, hard_tags, repo_priv_allowed, False)
        return force_tags, hard_tags, repo_priv_allowed, False

    def _tags_trigger_local_private(self, tags: tuple[str, ...], scope_id: str) -> bool:
        """Apply deferred policy-only ``force_private_tags`` narrowing ONLY on ``public``/``repo_private``."""
        if not tags or scope_id not in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE):
            return False
        force_tags, hard_tags, repo_priv_allowed, fail_closed = self._load_force_private_tags_policy()
        if fail_closed:
            return True
        if not force_tags and not hard_tags:
            return False
        for t_low in tags:
            if any(fnmatch.fnmatchcase(t_low, ht) for ht in hard_tags):
                return True
            if t_low in repo_priv_allowed:
                continue
            for pat in force_tags:
                if fnmatch.fnmatchcase(t_low, pat):
                    return True
        return False

    def _apply_force_private_tags_policy(self, rel_posix: str, data: bytes | None, scope_id: str) -> str:
        """Narrow ``public``/``repo_private`` Markdown files matching ``force_private_tags`` to ``local_private``."""
        if data is None or scope_id not in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE):
            return scope_id
        tags = _extract_front_matter_tags(rel_posix, data)
        if self._tags_trigger_local_private(tags, scope_id):
            return SCOPE_LOCAL_PRIVATE
        return scope_id

    def _read_epic_fm_scope_and_tags_cached(self, epic_rel: str) -> tuple[bool, ScopeId | None, tuple[str, ...]]:
        """Return ``(found_epic_file, inferred_scope, fm_tags)`` with stat-validated caching."""
        cand_str = os.path.join(self._repo_root_str, epic_rel)
        try:
            st_l = os.lstat(cand_str)
        except OSError:
            self._epic_scope_cache.pop(epic_rel, None)
            return False, None, ()
        if stat.S_ISLNK(st_l.st_mode):
            self._epic_scope_cache.pop(epic_rel, None)
            return True, SCOPE_LOCAL_PRIVATE, ()
        if not stat.S_ISREG(st_l.st_mode):
            self._epic_scope_cache.pop(epic_rel, None)
            return False, None, ()
        sig = (int(st_l.st_ino), int(st_l.st_mtime_ns), int(st_l.st_size))
        cached = self._epic_scope_cache.get(epic_rel)
        if cached is not None and cached[0] == sig:
            return True, cached[1], cached[2]
        try:
            epic_path = _check_confined_lexical_path(self._repo_root, Path(epic_rel))
        except PathEscapeError:
            self._epic_scope_cache.pop(epic_rel, None)
            return True, SCOPE_LOCAL_PRIVATE, ()
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(str(epic_path), flags)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    return False, None, ()
                raw_epic = os.read(fd, 8192)
                post_sig = (int(st.st_ino), int(st.st_mtime_ns), int(st.st_size))
            finally:
                os.close(fd)
        except OSError as exc:
            if getattr(exc, "errno", None) == errno.ELOOP:
                self._epic_scope_cache.pop(epic_rel, None)
                return True, SCOPE_LOCAL_PRIVATE, ()
            return False, None, ()
        epic_fm = _infer_front_matter_scope(epic_rel, raw_epic)
        resolved = self._apply_mount_scope_floor(epic_fm) if epic_fm is not None else None
        ep_tags = _extract_front_matter_tags(epic_rel, raw_epic)
        if len(self._epic_scope_cache) >= 512:
            self._epic_scope_cache.clear()
        self._epic_scope_cache[epic_rel] = (post_sig, resolved, ep_tags)
        return True, resolved, ep_tags

    def _read_epic_fm_scope_cached(self, epic_rel: str) -> tuple[bool, ScopeId | None]:
        """Return ``(found_epic_file, inferred_scope)`` with stat-validated caching."""
        found, scope, _tags = self._read_epic_fm_scope_and_tags_cached(epic_rel)
        return found, scope

    def _infer_parent_epic_scope(
        self,
        logical_key: str,
        *,
        scope_map: Mapping[str, str] | None = None,
        exclude_self: bool = False,
        skip_self_fm: bool = False,
    ) -> str | None:
        """Inherit scope from an enclosing epic's ``_cns/EPIC.md`` (or ``_eos/EPIC.md``).

        Ensures unmarked epic-scoped artifacts (such as ``DECISIONS.md``,
        ``STATE.md``, master/child specs, and evidence logs inside a
        ``repo_private`` or ``local_private`` epic directory) fail closed to
        their enclosing epic's visibility rather than defaulting to ``public``.
        Also monotonically narrows against merged ``.eos-local`` + ``.cns-local``
        scope sidecar entries for ``<ep_rel>/_cns/EPIC.md``,
        ``<ep_rel>/_eos/EPIC.md``, ``<ep_rel>/EPIC.md``, and ``<ep_rel>``
        (including when reading ``*/_cns/EPIC.md`` or ``*/_eos/EPIC.md`` itself,
        and failing closed on corrupt or symlinked sidecars).
        """
        norm = logical_key.replace("\\", "/").strip("/")
        if not norm:
            return None
        if scope_map is None:
            with self._lock:
                eff_scope_map: Mapping[str, ScopeId] = self._load_scope_map_locked()
        else:
            eff_scope_map = scope_map
        parts = norm.split("/")
        # Walk up enclosing directories within repo_root (including repo_root itself
        # at depth=0 for repos where repo_root == epic.root, e.g. "_cns/DECISIONS.md").
        for depth in range(len(parts) - 1, -1, -1):
            anc_parts = parts[:depth]
            if anc_parts and anc_parts[-1] in ("_cns", "_eos", "work", "archive", "trash", "evidence"):
                continue
            anc_rel = "/".join(anc_parts)
            found_any = False
            epic_scope: str | None = None
            pending_tags: list[tuple[str, ...]] = []
            for meta_dir in ("_cns", "_eos"):
                epic_rel = f"{anc_rel}/{meta_dir}/EPIC.md" if anc_rel else f"{meta_dir}/EPIC.md"
                if exclude_self and epic_rel == norm:
                    continue
                if not (skip_self_fm and epic_rel == norm):
                    found, fm_sc, ep_tags = self._read_epic_fm_scope_and_tags_cached(epic_rel)
                    if found:
                        found_any = True
                        if fm_sc is not None:
                            epic_scope = fm_sc if epic_scope is None else _clamp_boundary_scope(epic_scope, fm_sc)
                        if ep_tags:
                            pending_tags.append(ep_tags)
                if eff_scope_map:
                    sc_ov = eff_scope_map.get(epic_rel)
                    if sc_ov is not None:
                        found_any = True
                        ov_floor = self._apply_mount_scope_floor(
                            _clamp_local_private_override(epic_rel, sc_ov)
                        )
                        epic_scope = ov_floor if epic_scope is None else _clamp_boundary_scope(epic_scope, ov_floor)
            if eff_scope_map:
                bare_epic_rel = f"{anc_rel}/EPIC.md" if anc_rel else "EPIC.md"
                if not (exclude_self and bare_epic_rel == norm):
                    bare_epic_ov = eff_scope_map.get(bare_epic_rel)
                    if bare_epic_ov is not None:
                        found_any = True
                        ov_floor = self._apply_mount_scope_floor(
                            _clamp_local_private_override(bare_epic_rel, bare_epic_ov)
                        )
                        epic_scope = ov_floor if epic_scope is None else _clamp_boundary_scope(epic_scope, ov_floor)
                if anc_rel and not (exclude_self and anc_rel == norm):
                    bare_ov = eff_scope_map.get(anc_rel)
                    if bare_ov is not None:
                        found_any = True
                        ov_floor = self._apply_mount_scope_floor(
                            _clamp_local_private_override(anc_rel, bare_ov)
                        )
                        epic_scope = ov_floor if epic_scope is None else _clamp_boundary_scope(epic_scope, ov_floor)
            if found_any:
                if pending_tags:
                    base_for_tags = (
                        epic_scope
                        if epic_scope is not None
                        else self._apply_mount_scope_floor(
                            _default_scope_for_rel(anc_rel or "EPIC.md", self._default_scope)
                        )
                    )
                    anc_stream = self._infer_stream_scope(anc_rel or norm)
                    if anc_stream is not None:
                        base_for_tags = _clamp_boundary_scope(base_for_tags, anc_stream)
                    if base_for_tags in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE):
                        for ep_tags in pending_tags:
                            if self._tags_trigger_local_private(ep_tags, base_for_tags):
                                epic_scope = SCOPE_LOCAL_PRIVATE
                                break
                return epic_scope
        if self._repo_root.name in ("_cns", "_eos") and not (exclude_self and norm == "EPIC.md"):
            found, fm_sc, ep_tags = self._read_epic_fm_scope_and_tags_cached("EPIC.md")
            sc_ov = eff_scope_map.get("EPIC.md") if eff_scope_map else None
            epic_scope = fm_sc
            if sc_ov is not None:
                ov_floor = self._apply_mount_scope_floor(
                    _clamp_local_private_override("EPIC.md", sc_ov)
                )
                epic_scope = ov_floor if epic_scope is None else _clamp_boundary_scope(epic_scope, ov_floor)
            if found or sc_ov is not None:
                if ep_tags:
                    base_for_tags = (
                        epic_scope
                        if epic_scope is not None
                        else self._apply_mount_scope_floor(
                            _default_scope_for_rel("EPIC.md", self._default_scope)
                        )
                    )
                    if self._tags_trigger_local_private(ep_tags, base_for_tags):
                        epic_scope = SCOPE_LOCAL_PRIVATE
                return epic_scope
        return None

    def _load_stream_scope_rules(self) -> tuple[tuple[tuple[str, str], ...], bool]:
        """Lazily load stream path->ScopeId floors with stat-validated caching.

        Returns ``(rules, fail_closed)``. Performs zero ``cns_privacy``/``yaml``
        imports when no stream config files exist in ``self._repo_root``.
        """
        dir_sigs_list: list[tuple[int, int, int] | None] = []
        for parent_dir in self._stream_parent_dirs:
            try:
                st_d = os.lstat(parent_dir)
            except OSError:
                dir_sigs_list.append(None)
                continue
            if stat.S_ISLNK(st_d.st_mode):
                dir_sigs_list.append((-1, int(st_d.st_ino), int(st_d.st_mtime_ns)))
            else:
                dir_sigs_list.append((int(st_d.st_ino), int(st_d.st_mtime_ns), int(st_d.st_size)))
        dir_sigs = tuple(dir_sigs_list)

        dir_cached = self._stream_dir_cache
        if dir_cached is not None and dir_cached[0] == dir_sigs:
            present_candidates = dir_cached[1]
        else:
            found_cands: list[tuple[str, str]] = []
            for rel, full_str in self._stream_cfg_strs:
                try:
                    os.lstat(full_str)
                except OSError:
                    continue
                found_cands.append((rel, full_str))
            present_candidates = tuple(found_cands)
            self._stream_dir_cache = (dir_sigs, present_candidates)

        if not present_candidates:
            self._stream_scope_cache = ((), (), False)
            return (), False

        sig_parts: list[Any] = []
        for rel, full_str in present_candidates:
            try:
                st = os.lstat(full_str)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                sig_parts.append((rel, "symlink"))
            else:
                sig_parts.append((rel, int(st.st_ino), int(st.st_mtime_ns), int(st.st_size)))
        if not sig_parts:
            self._stream_dir_cache = None
            self._stream_scope_cache = ((), (), False)
            return (), False
        sig = tuple(sig_parts)
        cached = self._stream_scope_cache
        if cached is not None and cached[0] == sig:
            return cached[1], cached[2]

        # Lazy import keeps pure-stdlib git_plain startup zero-overhead when unconfigured.
        try:
            if __package__:
                from . import cns_privacy as _cns_priv
            else:
                import cns_privacy as _cns_priv  # type: ignore[no-redef]
            configured = _cns_priv._load_all_configured_streams(self._repo_root)
        except Exception:  # noqa: BLE001 — fail closed on corrupt/symlinked stream configs
            self._stream_scope_cache = (sig, (), True)
            return (), True

        rules: list[tuple[str, str]] = []
        for entry in configured:
            if not isinstance(entry, dict):
                continue
            raw_vis = entry.get("_normalized_visibility")
            if raw_vis is None:
                raw_vis = entry.get("visibility")
            vis_str = str(raw_vis or "").strip().lower() if raw_vis is not True else "private"
            is_priv = _cns_priv._has_explicit_local_private_flag(entry)
            raw_scope = str(entry.get("scope_id") or "").strip()
            sc: str | None = None
            if vis_str in ("private", "local_private", "true", "yes", "1"):
                sc = SCOPE_LOCAL_PRIVATE
            elif vis_str == "repo_private":
                sc = SCOPE_REPO_PRIVATE
            elif vis_str.startswith(_ISOLATED_SCOPE_PREFIXES):
                try:
                    sc = normalize_scope_id(vis_str)
                except ValueError:
                    sc = SCOPE_LOCAL_PRIVATE
            elif vis_str not in ("", "public", "tracked"):
                sc = SCOPE_LOCAL_PRIVATE
            if is_priv:
                sc = SCOPE_LOCAL_PRIVATE if sc is None else _clamp_boundary_scope(sc, SCOPE_LOCAL_PRIVATE)
            if raw_scope:
                try:
                    norm_sc = normalize_scope_id(raw_scope.lower())
                except ValueError:
                    norm_sc = _SCOPE_CONFLICT
                sc = norm_sc if sc is None else _clamp_boundary_scope(sc, norm_sc)
            if sc is None or sc == SCOPE_PUBLIC:
                continue

            cand_rels: list[str] = list(_cns_priv._stream_paths(entry, self._repo_root))
            raw_ep_dir = entry.get("epic_dir")
            if raw_ep_dir:
                s_ep = str(raw_ep_dir).strip().replace("\\", "/")
                if s_ep and "\x00" not in s_ep:
                    try:
                        ep_p = (self._repo_root / s_ep).resolve()
                        if ep_p.is_relative_to(self._repo_root):
                            rel_ep = ep_p.relative_to(self._repo_root).as_posix().strip("/")
                            if rel_ep:
                                cand_rels.append(rel_ep)
                    except OSError:
                        pass
            for rel_p in cand_rels:
                norm_p = rel_p.replace("\\", "/").strip("/")
                if norm_p:
                    rules.append((norm_p, sc))

        frozen_rules = tuple(rules)
        self._stream_scope_cache = (sig, frozen_rules, False)
        return frozen_rules, False

    def _infer_stream_scope(self, logical_key: str) -> str | None:
        norm = logical_key.replace("\\", "/").strip("/")
        if not norm:
            return None
        rules, fail_closed = self._load_stream_scope_rules()
        if fail_closed:
            return SCOPE_LOCAL_PRIVATE
        eff: str | None = None
        for rel_prefix, sc in rules:
            if norm == rel_prefix or norm.startswith(rel_prefix + "/"):
                eff = sc if eff is None else _clamp_boundary_scope(eff, sc)
        return eff

    def _native_scope_for_rel(
        self,
        logical_key: str,
        data: bytes | None,
        *,
        scope_map: Mapping[str, ScopeId] | None = None,
        exclude_self_epic: bool = False,
    ) -> str:
        eff: str = _default_scope_for_rel(logical_key, self._default_scope)
        stream_scope = self._infer_stream_scope(logical_key)
        if stream_scope is not None:
            eff = _clamp_boundary_scope(eff, stream_scope)
        epic_scope = self._infer_parent_epic_scope(
            logical_key,
            scope_map=scope_map,
            exclude_self=exclude_self_epic,
            skip_self_fm=(data is not None),
        )
        if epic_scope is not None:
            eff = _clamp_boundary_scope(eff, epic_scope)
        if data is not None:
            fm_scope = _infer_front_matter_scope(logical_key, data)
            if fm_scope is not None:
                fm_scope = self._apply_mount_scope_floor(fm_scope)
                eff = _clamp_boundary_scope(eff, fm_scope)
            eff = self._apply_force_private_tags_policy(logical_key, data, eff)
        return eff

    def _record_scope_locked(self, logical_key: str, scope_id: ScopeId, payload: bytes) -> None:
        scopes = self._load_scope_map_locked()
        norm_key = logical_key.replace("\\", "/").strip("/")
        parent_scopes = (
            {k: v for k, v in scopes.items() if k.replace("\\", "/").strip("/") != norm_key}
            if scopes
            else scopes
        )
        native_scope = self._native_scope_for_rel(
            logical_key, payload, scope_map=parent_scopes, exclude_self_epic=True
        )
        eff_scope = _clamp_local_private_override(logical_key, scope_id)
        if eff_scope == native_scope:
            if logical_key in scopes:
                scopes.pop(logical_key, None)
                self._persist_scope_map_locked()
            return
        if scopes.get(logical_key) != eff_scope:
            scopes[logical_key] = eff_scope
            self._persist_scope_map_locked()

    def _record_transition_scope_locked(
        self, src_key: str, dst_key: str, dst_scope: ScopeId, dst_payload: bytes
    ) -> None:
        scopes = self._load_scope_map_locked()
        changed = False
        if src_key in scopes:
            scopes.pop(src_key, None)
            changed = True
        norm_dst_key = dst_key.replace("\\", "/").strip("/")
        dst_parent_scopes = (
            {k: v for k, v in scopes.items() if k.replace("\\", "/").strip("/") != norm_dst_key}
            if scopes
            else scopes
        )
        dst_native_scope = self._native_scope_for_rel(
            dst_key, dst_payload, scope_map=dst_parent_scopes, exclude_self_epic=True
        )
        eff_dst_scope = _clamp_local_private_override(dst_key, dst_scope)
        if eff_dst_scope == dst_native_scope:
            if dst_key in scopes:
                scopes.pop(dst_key, None)
                changed = True
        elif scopes.get(dst_key) != eff_dst_scope:
            scopes[dst_key] = eff_dst_scope
            changed = True
        if changed:
            self._persist_scope_map_locked()

    def read_local_path_bounded(
        self,
        path: Path | str,
        *,
        viewer: ViewerContext,
        max_bytes: int | None = None,
    ) -> tuple[bytes, bool]:
        """Read a local regular file confined to ``repo_root`` without ObjRef key regex limits.

        Supports valid POSIX repository filenames containing spaces, parentheses,
        ``@``, ``+``, or Unicode and files exceeding ``max_artifact_bytes`` by
        truncating cleanly at ``max_bytes`` while enforcing lexical symlink
        confinement, ``O_NOFOLLOW``, and fail-closed :class:`ViewerContext` scope
        checks.
        """
        eff_max = self._caps.max_artifact_bytes if max_bytes is None else int(max_bytes)
        if eff_max < 0:
            raise StorageError(f"max_bytes must be non-negative, got {max_bytes!r}")

        cand = Path(path).expanduser()
        if not cand.is_absolute():
            rel_path = cand
            target = self._repo_root / rel_path
        else:
            rel_path_opt: Path | None = None
            try:
                rel_path_opt = cand.relative_to(self._repo_root)
            except ValueError:
                # Match an ancestor symlink outside repo_root (e.g. /var -> /private/var)
                # without resolving any path component inside repo_root itself.
                abs_cand = Path(os.path.abspath(str(cand)))
                for ancestor in abs_cand.parents:
                    try:
                        if ancestor.resolve() == self._repo_root:
                            rel_path_opt = abs_cand.relative_to(ancestor)
                            break
                    except OSError:
                        continue
            if rel_path_opt is None:
                raise PathEscapeError(f"Path {cand} escapes repository root {self._repo_root}")
            rel_path = rel_path_opt
            target = self._repo_root / rel_path

        _check_confined_lexical_path(self._repo_root, rel_path)
        rel_posix = rel_path.as_posix()

        if target.is_symlink():
            raise PathEscapeError(f"Symlink target rejected: {target}")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(target), flags)
        except FileNotFoundError as exc:
            raise ArtifactNotFoundError(f"Artifact not found: {rel_posix}") from exc
        except OSError as exc:
            if getattr(exc, "errno", None) == errno.ELOOP:
                raise PathEscapeError(f"Symlink traversal rejected: {target}") from exc
            raise StorageError(f"Failed to open artifact {rel_posix}: {exc}") from exc

        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise StorageError(f"Artifact {rel_posix} is not a regular file")
            chunks: list[bytes] = []
            total = 0
            limit = eff_max + 1
            while total < limit:
                chunk = os.read(fd, min(65536, limit - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            buf = b"".join(chunks)
            truncated = len(buf) > eff_max or st.st_size > eff_max
            raw = buf[:eff_max] if truncated else buf

            scope_head = buf
            if (
                len(scope_head) < 8192
                and rel_posix.lower().endswith((".md", ".markdown"))
                and st.st_size > len(scope_head)
            ):
                extra = os.read(fd, 8192 - len(scope_head))
                if extra:
                    scope_head = scope_head + extra

            with self._lock:
                scope_map_local = self._load_scope_map_locked()
                recorded = scope_map_local.get(rel_posix)
                if recorded is not None:
                    clamped_recorded = _clamp_local_private_override(rel_posix, recorded)
                    scope_id = self._apply_mount_scope_floor(clamped_recorded)
                    stream_floor = self._infer_stream_scope(rel_posix)
                    if stream_floor is not None:
                        scope_id = _clamp_boundary_scope(scope_id, stream_floor)
                    epic_floor = self._infer_parent_epic_scope(rel_posix, scope_map=scope_map_local)
                    if epic_floor is not None:
                        scope_id = _clamp_boundary_scope(scope_id, epic_floor)
                    scope_id = self._apply_force_private_tags_policy(rel_posix, scope_head, scope_id)
                else:
                    scope_id = self._native_scope_for_rel(rel_posix, scope_head, scope_map=scope_map_local)
            if scope_id == _SCOPE_CONFLICT:
                raise ArtifactLockedError(
                    f"Artifact {rel_posix} is locked due to conflicting scope declarations",
                    ref=None,
                    scope_id=SCOPE_LOCAL_PRIVATE,
                    reason="scope_conflict",
                    unlock_hint="Resolve conflicting scope declarations for this artifact.",
                )
            if not viewer.can_see(scope_id):
                raise ArtifactLockedError(
                    f"Artifact {rel_posix} is locked (scope={scope_id!r})",
                    ref=None,
                    scope_id=scope_id,
                    reason="insufficient_viewer_clearance",
                    unlock_hint=f"Grant clearance for scope {scope_id!r}",
                )
            return raw, truncated
        finally:
            os.close(fd)

    def _resolve_scope(self, ref: ObjRef, target: Path, data: bytes | None = None) -> str:
        if self._scope_resolver is not None:
            cand = normalize_scope_id(self._scope_resolver(ref, target))
            clamped = _clamp_local_private_override(ref.logical_key, cand)
            return self._apply_mount_scope_floor(clamped)
        with self._lock:
            scope_map_res = self._load_scope_map_locked()
            recorded = scope_map_res.get(ref.logical_key)
            if recorded is not None:
                clamped_recorded = _clamp_local_private_override(ref.logical_key, recorded)
                scope_id = self._apply_mount_scope_floor(clamped_recorded)
                stream_floor = self._infer_stream_scope(ref.logical_key)
                if stream_floor is not None:
                    scope_id = _clamp_boundary_scope(scope_id, stream_floor)
                epic_floor = self._infer_parent_epic_scope(ref.logical_key, scope_map=scope_map_res)
                if epic_floor is not None:
                    scope_id = _clamp_boundary_scope(scope_id, epic_floor)
                return self._apply_force_private_tags_policy(ref.logical_key, data, scope_id)
            return self._native_scope_for_rel(ref.logical_key, data, scope_map=scope_map_res)

    def _read_internal(
        self,
        ref: ObjRef,
        *,
        viewer: ViewerContext,
        max_bytes: int | None,
        as_blob: bool,
    ) -> ReadResult:
        eff_max = self._caps.max_artifact_bytes
        if max_bytes is not None:
            if int(max_bytes) < 0:
                raise StorageError(f"max_bytes must be non-negative, got {max_bytes!r}")
            eff_max = min(int(max_bytes), self._caps.max_artifact_bytes)

        eff_ref, target, legacy_path = self._resolve_confined(ref, for_write=False)
        raw_bytes, st = _read_regular_nofollow(target, max_bytes=eff_max, ref_uri=eff_ref.uri)
        scope_id = self._resolve_scope(eff_ref, target, raw_bytes)

        if scope_id == _SCOPE_CONFLICT:
            return Locked(
                ref=eff_ref,
                scope_id=SCOPE_LOCAL_PRIVATE,
                reason="scope_conflict",
                unlock_hint="Resolve conflicting scope declarations for this artifact.",
            )
        if not viewer.can_see(scope_id):
            return Locked(
                ref=eff_ref,
                scope_id=scope_id,
                reason="insufficient_viewer_clearance",
                unlock_hint=f"Grant clearance for scope {scope_id!r}",
            )

        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        version_token = _compute_version_token(st, content_hash)

        content: bytes | str
        is_binary = as_blob
        if not as_blob:
            try:
                content = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                content = raw_bytes
                is_binary = True
        else:
            content = raw_bytes

        meta = ArtifactMeta(
            ref=eff_ref,
            scope_id=scope_id,
            size_bytes=len(raw_bytes),
            version_token=version_token,
            content_hash=content_hash,
            updated_epoch=float(st.st_mtime),
            media_type=_guess_media_type(eff_ref.logical_key, is_binary=is_binary),
            is_binary=is_binary,
            legacy_path=legacy_path,
        )
        return Readable(
            ref=eff_ref,
            content=content,
            meta=meta,
            version_token=version_token,
            content_hash=content_hash,
            scope_id=scope_id,
            legacy_path=legacy_path,
        )

    def read(
        self,
        ref: ObjRef,
        *,
        viewer: ViewerContext,
        max_bytes: int | None = None,
    ) -> ReadResult:
        return self._read_internal(ref, viewer=viewer, max_bytes=max_bytes, as_blob=False)

    def read_bootstrap_config_text(self, logical_key: str, *, max_bytes: int = 2 * 1024 * 1024) -> str:
        """Read a repo-confined bootstrap config file without loading scope sidecars.

        Preserves strict symlink/escape confinement and size caps while isolating
        ``StoreRegistry.for_repo()`` construction from corrupt or symlinked
        ``.cns-local/storage_scopes_default.json`` sidecars so normal SPI reads and
        sidecar loaders fail closed at their intended boundaries.
        """
        ref = ObjRef(backend=DEFAULT_BACKEND, mount=self.mount_id, logical_key=logical_key)
        eff_ref, target, _legacy_path = self._resolve_confined(ref, for_write=False)
        if not target.exists():
            raise ArtifactNotFoundError(f"Bootstrap config not found: {eff_ref.uri}")
        raw_bytes, _st = _read_regular_nofollow(target, max_bytes=max_bytes, ref_uri=eff_ref.uri)
        return raw_bytes.decode("utf-8")

    def stat(self, ref: ObjRef, *, viewer: ViewerContext) -> StatResult:
        eff_ref, target, legacy_path = self._resolve_confined(ref, for_write=False)
        if not target.exists():
            return None
        if not target.is_file():
            return None
        raw_bytes, st = _read_regular_nofollow(
            target, max_bytes=self._caps.max_artifact_bytes, ref_uri=eff_ref.uri
        )
        scope_id = self._resolve_scope(eff_ref, target, raw_bytes)
        if scope_id == _SCOPE_CONFLICT:
            return Locked(
                ref=eff_ref,
                scope_id=SCOPE_LOCAL_PRIVATE,
                reason="scope_conflict",
                unlock_hint="Resolve conflicting scope declarations for this artifact.",
            )
        if not viewer.can_see(scope_id):
            return Locked(
                ref=eff_ref,
                scope_id=scope_id,
                reason="insufficient_viewer_clearance",
                unlock_hint=f"Grant clearance for scope {scope_id!r}",
            )
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        version_token = _compute_version_token(st, content_hash)
        is_binary = False
        try:
            raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            is_binary = True
        return ArtifactMeta(
            ref=eff_ref,
            scope_id=scope_id,
            size_bytes=len(raw_bytes),
            version_token=version_token,
            content_hash=content_hash,
            updated_epoch=float(st.st_mtime),
            media_type=_guess_media_type(eff_ref.logical_key, is_binary=is_binary),
            is_binary=is_binary,
            legacy_path=legacy_path,
        )

    def list_refs(
        self,
        prefix: ObjRef | str,
        *,
        viewer: ViewerContext,
        recursive: bool = True,
    ) -> list[ArtifactEntry]:
        if isinstance(prefix, ObjRef):
            self._validate_ref_target(prefix)
            raw_prefix = prefix.logical_key
        elif isinstance(prefix, str):
            if "://" in prefix:
                parsed = ObjRef.from_uri(prefix)
                self._validate_ref_target(parsed)
                raw_prefix = parsed.logical_key
            else:
                raw_prefix = prefix.strip("/")
        else:
            raise TypeError(f"prefix must be ObjRef or str, got {type(prefix).__name__}")

        if not raw_prefix or raw_prefix == ".":
            start_dir = self._repo_root
        else:
            _check_confined_lexical_path(self._repo_root, Path(raw_prefix))
            eff_prefix = _dual_read_meta_key(raw_prefix, self._repo_root, for_write=False)
            start_dir = _check_confined_lexical_path(self._repo_root, Path(eff_prefix))

        if not start_dir.exists():
            return []

        file_paths: list[Path] = []
        if start_dir.is_file():
            file_paths.append(start_dir)
        elif start_dir.is_dir():
            if recursive:
                for dirpath, dirnames, filenames in os.walk(start_dir, followlinks=False):
                    cur_dir = Path(dirpath)
                    # Skip .git internals and symlinked directories.
                    kept_dirs: list[str] = []
                    for dname in sorted(dirnames):
                        if dname == ".git":
                            continue
                        cand_dir = cur_dir / dname
                        if cand_dir.is_symlink():
                            continue
                        kept_dirs.append(dname)
                    dirnames[:] = kept_dirs
                    for fname in sorted(filenames):
                        cand_file = cur_dir / fname
                        if (
                            not cand_file.is_symlink()
                            and cand_file.is_file()
                            and not _is_scope_sidecar_path(self._repo_root, cand_file)
                        ):
                            file_paths.append(cand_file)
            else:
                for child in sorted(start_dir.iterdir()):
                    if (
                        not child.is_symlink()
                        and child.is_file()
                        and not _is_scope_sidecar_path(self._repo_root, child)
                    ):
                        file_paths.append(child)

        entries: list[ArtifactEntry] = []
        for fpath in file_paths:
            rel_posix = fpath.resolve().relative_to(self._repo_root).as_posix()
            ref = ObjRef(backend=DEFAULT_BACKEND, mount=self._mount_id, logical_key=rel_posix)
            try:
                raw_bytes, st = _read_regular_nofollow(
                    fpath, max_bytes=self._caps.max_artifact_bytes, ref_uri=ref.uri
                )
            except (ArtifactNotFoundError, PathEscapeError):
                continue
            except StorageError as exc:
                if "exceeds max_bytes=" in str(exc):
                    continue
                raise
            scope_id = self._resolve_scope(ref, fpath, raw_bytes)
            if scope_id == _SCOPE_CONFLICT or not viewer.can_see(scope_id):
                continue
            content_hash = hashlib.sha256(raw_bytes).hexdigest()
            version_token = _compute_version_token(st, content_hash)
            is_binary = False
            try:
                raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                is_binary = True
            legacy_path = fpath if "_eos" in rel_posix.split("/") else None
            meta = ArtifactMeta(
                ref=ref,
                scope_id=scope_id,
                size_bytes=len(raw_bytes),
                version_token=version_token,
                content_hash=content_hash,
                updated_epoch=float(st.st_mtime),
                media_type=_guess_media_type(rel_posix, is_binary=is_binary),
                is_binary=is_binary,
                legacy_path=legacy_path,
            )
            entries.append(
                ArtifactEntry(
                    ref=ref,
                    scope_id=scope_id,
                    version_token=version_token,
                    content_hash=content_hash,
                    size_bytes=len(raw_bytes),
                    updated_epoch=float(st.st_mtime),
                    is_binary=is_binary,
                    legacy_path=legacy_path,
                    meta=meta,
                )
            )
        entries.sort(key=lambda item: item.ref.logical_key)
        return entries

    def write_cas(
        self,
        ref: ObjRef,
        content: bytes | str,
        *,
        expected_version: ExpectedVersion,
        scope_id: ScopeId,
        mode: int | None = None,
        actor: str = "",
    ) -> WriteResult:
        validated_scope = validate_scope_id(scope_id)
        payload = _encode_content(content)
        if len(payload) > self._caps.max_artifact_bytes:
            raise StorageError(
                f"Artifact {ref.uri} exceeds max_artifact_bytes={self._caps.max_artifact_bytes}"
            )

        with self._mount_mutex():
            eff_ref, target, _legacy = self._resolve_confined(ref, for_write=True)
            self._assert_prefix_not_relocated_locked(eff_ref.logical_key, actor=actor)
            eff_write_scope = _clamp_local_private_override(eff_ref.logical_key, validated_scope)
            existed = target.exists()
            prev_version: str | None = None
            existing_bytes = b""

            if existed:
                if target.is_symlink():
                    raise PathEscapeError(f"Symlink target rejected: {target}")
                existing_bytes, existing_st = _read_regular_nofollow(
                    target, max_bytes=self._caps.max_artifact_bytes, ref_uri=eff_ref.uri
                )
                existing_hash = hashlib.sha256(existing_bytes).hexdigest()
                prev_version = _compute_version_token(existing_st, existing_hash)

            if expected_version == CREATE_IF_ABSENT:
                if existed:
                    raise VersionConflictError(
                        f"Artifact {eff_ref.uri} already exists (expected CREATE_IF_ABSENT)"
                    )
            elif expected_version == UNCONDITIONAL:
                pass
            elif isinstance(expected_version, str):
                if not existed:
                    raise VersionConflictError(
                        f"Artifact {eff_ref.uri} does not exist (expected version {expected_version!r})"
                    )
                if prev_version != expected_version:
                    raise VersionConflictError(
                        f"CAS version mismatch for {eff_ref.uri}: expected {expected_version!r}, actual {prev_version!r}"
                    )
            else:
                raise TypeError(f"Invalid expected_version {expected_version!r}")

            eff_mode = mode
            if eff_mode is None and eff_write_scope == SCOPE_LOCAL_PRIVATE:
                eff_mode = 0o600

            prev_scope = (
                self._resolve_scope(eff_ref, target, existing_bytes) if existed else None
            )
            defer_scope_record = (
                existed
                and prev_scope is not None
                and _is_broadening_scope_change(prev_scope, eff_write_scope)
            )
            if not defer_scope_record:
                self._record_scope_locked(eff_ref.logical_key, eff_write_scope, payload)

            if expected_version == CREATE_IF_ABSENT:
                target.parent.mkdir(parents=True, exist_ok=True)
                create_flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
                if hasattr(os, "O_NOFOLLOW"):
                    create_flags |= os.O_NOFOLLOW
                create_mode = 0o666 if eff_mode is None else eff_mode
                try:
                    fd = os.open(str(target), create_flags, create_mode)
                except FileExistsError as exc:
                    raise VersionConflictError(
                        f"Artifact {eff_ref.uri} already exists (expected CREATE_IF_ABSENT)"
                    ) from exc
                try:
                    view = memoryview(payload)
                    written = 0
                    while written < len(view):
                        written += os.write(fd, view[written:])
                    os.fsync(fd)
                    if eff_mode is not None and hasattr(os, "fchmod"):
                        os.fchmod(fd, eff_mode)
                except Exception:
                    try:
                        os.close(fd)
                    finally:
                        try:
                            target.unlink()
                        except OSError:
                            pass
                    raise
                else:
                    os.close(fd)
            else:
                atomic = _import_atomic()
                if isinstance(content, str):
                    atomic.atomic_write_text(target, content, encoding="utf-8", mode=eff_mode)
                else:
                    atomic.atomic_write_bytes(target, payload, mode=eff_mode)

            if defer_scope_record:
                self._record_scope_locked(eff_ref.logical_key, eff_write_scope, payload)

            post_st = target.stat()
            new_hash = hashlib.sha256(payload).hexdigest()
            new_version = _compute_version_token(post_st, new_hash)
            return WriteResult(
                ref=eff_ref,
                version_token=new_version,
                content_hash=new_hash,
                scope_id=eff_write_scope,
                size_bytes=len(payload),
                created=not existed,
                previous_version_token=prev_version,
                local_path=target,
            )

    def _assert_prefix_not_relocated_locked(
        self,
        logical_key: str,
        *,
        actor: str = "",
        allow_relocated_tombstone: bool = False,
    ) -> None:
        """Fail closed when writing to a prefix locked by ``relocated_to.json``, ``.relocating_to.json``, or active ``.splitting_to.json``."""
        if is_relocation_control_key(logical_key) or is_split_control_key(logical_key):
            return
        extracted = extract_epic_meta_prefix(logical_key)
        if extracted is None:
            return
        epic_prefix, _meta_seg = extracted
        base_dir = (self._repo_root / epic_prefix) if epic_prefix else self._repo_root
        split_bypass = is_split_engine_write_allowed(self._mount_id, epic_prefix, actor=actor)
        for meta_dir in ("_cns", "_eos"):
            tomb = base_dir / meta_dir / "relocated_to.json"
            if not allow_relocated_tombstone and tomb.is_file() and not tomb.is_symlink():
                raise StorageError(
                    f"Mount {self._mount_id!r} prefix {epic_prefix or '.'!r} has been relocated "
                    f"(tombstone present at {meta_dir}/relocated_to.json); writes must target the authoritative mount."
                )
            reloc = base_dir / meta_dir / ".relocating_to.json"
            if reloc.is_file() and not reloc.is_symlink():
                try:
                    raw_bytes, _st = _read_regular_nofollow(
                        reloc, max_bytes=65536, ref_uri=f"cns://git_plain/{self._mount_id}/{meta_dir}/.relocating_to.json"
                    )
                    raw_m = json.loads(raw_bytes.decode("utf-8"))
                    if isinstance(raw_m, dict) and raw_m.get("read_only") is True:
                        if not (allow_relocated_tombstone and raw_m.get("state") in ("relocated", "relocated_opaque")):
                            raise StorageError(
                                f"Mount {self._mount_id!r} prefix {epic_prefix or '.'!r} is read-only "
                                f"(relocating_to={raw_m.get('relocating_to') or raw_m.get('relocated_to')!r}); "
                                "writes are blocked until cutover completes."
                            )
                except StorageError:
                    raise
                except Exception:  # noqa: BLE001
                    raise StorageError(
                        f"Mount {self._mount_id!r} prefix {epic_prefix or '.'!r} has an unreadable relocation lock "
                        f"({meta_dir}/.relocating_to.json); failing closed."
                    )
            if not split_bypass:
                split_j = base_dir / meta_dir / ".splitting_to.json"
                if split_j.is_symlink():
                    raise StorageError(
                        f"Mount {self._mount_id!r} prefix {epic_prefix or '.'!r} has a symlinked split journal "
                        f"({meta_dir}/.splitting_to.json); failing closed."
                    )
                if split_j.is_file():
                    try:
                        raw_s_bytes, _sst = _read_regular_nofollow(
                            split_j, max_bytes=65536, ref_uri=f"cns://git_plain/{self._mount_id}/{meta_dir}/.splitting_to.json"
                        )
                        raw_s = json.loads(raw_s_bytes.decode("utf-8"))
                        if isinstance(raw_s, dict) and raw_s.get("read_only") is True:
                            raise StorageError(
                                f"Mount {self._mount_id!r} prefix {epic_prefix or '.'!r} is read-only during active epic split "
                                f"(.splitting_to.json state={raw_s.get('state')!r}); writes are blocked until split cutover completes."
                            )
                    except StorageError:
                        raise
                    except Exception:  # noqa: BLE001
                        raise StorageError(
                            f"Mount {self._mount_id!r} prefix {epic_prefix or '.'!r} has an unreadable split lock "
                            f"({meta_dir}/.splitting_to.json); failing closed."
                        )

    def append_record(
        self,
        ref: ObjRef,
        entry: Mapping[str, Any] | str | bytes,
        *,
        idempotency_key: str | None = None,
        scope_id: ScopeId,
    ) -> AppendResult:
        validated_scope = validate_scope_id(scope_id)
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str) or not idempotency_key.strip():
                raise StorageError("idempotency_key must be a non-empty string when provided")

        if isinstance(entry, Mapping):
            line_bytes = (json.dumps(dict(entry), ensure_ascii=False) + "\n").encode("utf-8")
        elif isinstance(entry, str):
            text_line = entry if entry.endswith("\n") else entry + "\n"
            line_bytes = text_line.encode("utf-8")
        elif isinstance(entry, (bytes, bytearray)):
            raw = bytes(entry)
            line_bytes = raw if raw.endswith(b"\n") else raw + b"\n"
        else:
            raise TypeError(f"Unsupported append_record entry type: {type(entry).__name__}")

        with self._mount_mutex():
            eff_ref, target, _legacy = self._resolve_confined(ref, for_write=True)
            self._assert_prefix_not_relocated_locked(eff_ref.logical_key)
            eff_write_scope = _clamp_local_private_override(eff_ref.logical_key, validated_scope)

            if idempotency_key is not None:
                idem_map = self._load_idem_map_locked()
                cached = idem_map.get((eff_ref.logical_key, eff_write_scope, idempotency_key))
                if cached is not None and target.exists():
                    return AppendResult(
                        ref=eff_ref,
                        scope_id=cached.scope_id,
                        seq=cached.seq,
                        version_token=cached.version_token,
                        content_hash=cached.content_hash,
                        idempotency_key=idempotency_key,
                        deduplicated=True,
                    )

            # Fast POSIX O_APPEND path for <= 4 KiB sharded card event JSONL records
            # (eliminates O(N^2) full-file rewrite and 2x fsync amplification).
            if (
                idempotency_key is None
                and len(line_bytes) <= O_APPEND_MAX_LINE_BYTES
                and line_bytes.count(b"\n") == 1
                and is_card_event_shard_path(eff_ref.logical_key)
            ):
                eff_mode = 0o600 if eff_write_scope == SCOPE_LOCAL_PRIVATE else None
                fsync_mode = str(getattr(self, "_fsync_mode", "strict"))
                existed_fast = target.exists()
                prev_scope_fast = (
                    self._resolve_scope(eff_ref, target, b"") if existed_fast else None
                )
                defer_fast_scope = (
                    existed_fast
                    and prev_scope_fast is not None
                    and _is_broadening_scope_change(prev_scope_fast, eff_write_scope)
                )
                if not defer_fast_scope and eff_write_scope != SCOPE_REPO_PRIVATE:
                    self._record_scope_locked(eff_ref.logical_key, eff_write_scope, line_bytes)
                post_st, _written = fast_o_append_line(
                    target, line_bytes, mode=eff_mode, fsync_mode=fsync_mode
                )
                if defer_fast_scope:
                    self._record_scope_locked(eff_ref.logical_key, eff_write_scope, line_bytes)
                line_hash = hashlib.sha256(line_bytes).hexdigest()
                new_ver = _compute_version_token(post_st, line_hash)
                return AppendResult(
                    ref=eff_ref,
                    scope_id=eff_write_scope,
                    seq=0,
                    version_token=new_ver,
                    content_hash=line_hash,
                    idempotency_key=None,
                    deduplicated=False,
                )

            existing = b""
            if target.exists():
                existing, existing_st = _read_regular_nofollow(
                    target, max_bytes=self._caps.max_artifact_bytes, ref_uri=eff_ref.uri
                )
                # Detect pre-existing JSONL record carrying matching idempotency_key.
                if idempotency_key is not None and isinstance(entry, Mapping):
                    for idx, raw_line in enumerate(existing.splitlines(), start=1):
                        if not raw_line.strip():
                            continue
                        try:
                            parsed = json.loads(raw_line.decode("utf-8"))
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            continue
                        if isinstance(parsed, dict) and parsed.get("idempotency_key") == idempotency_key:
                            existing_hash = hashlib.sha256(existing).hexdigest()
                            existing_ver = _compute_version_token(existing_st, existing_hash)
                            res = AppendResult(
                                ref=eff_ref,
                                scope_id=eff_write_scope,
                                seq=idx,
                                version_token=existing_ver,
                                content_hash=existing_hash,
                                idempotency_key=idempotency_key,
                                deduplicated=True,
                            )
                            self._load_idem_map_locked()[(eff_ref.logical_key, eff_write_scope, idempotency_key)] = res
                            self._persist_idem_map_locked()
                            return res

            prefix_bytes = existing
            if prefix_bytes and not prefix_bytes.endswith(b"\n"):
                prefix_bytes += b"\n"
            new_bytes = prefix_bytes + line_bytes
            if len(new_bytes) > self._caps.max_artifact_bytes:
                raise StorageError(
                    f"Append to {eff_ref.uri} exceeds max_artifact_bytes={self._caps.max_artifact_bytes}"
                )

            existed_for_append = target.exists()
            prev_scope_append = (
                self._resolve_scope(eff_ref, target, existing) if existed_for_append else None
            )
            defer_append_scope = (
                existed_for_append
                and prev_scope_append is not None
                and _is_broadening_scope_change(prev_scope_append, eff_write_scope)
            )
            if not defer_append_scope:
                self._record_scope_locked(eff_ref.logical_key, eff_write_scope, new_bytes)

            eff_mode = 0o600 if eff_write_scope == SCOPE_LOCAL_PRIVATE else None
            atomic = _import_atomic()
            atomic.atomic_write_bytes(target, new_bytes, mode=eff_mode)

            if defer_append_scope:
                self._record_scope_locked(eff_ref.logical_key, eff_write_scope, new_bytes)

            post_st = target.stat()
            new_hash = hashlib.sha256(new_bytes).hexdigest()
            new_ver = _compute_version_token(post_st, new_hash)
            seq = sum(1 for ln in new_bytes.splitlines() if ln)
            result = AppendResult(
                ref=eff_ref,
                scope_id=eff_write_scope,
                seq=seq,
                version_token=new_ver,
                content_hash=new_hash,
                idempotency_key=idempotency_key,
                deduplicated=False,
            )
            if idempotency_key is not None:
                self._load_idem_map_locked()[(eff_ref.logical_key, eff_write_scope, idempotency_key)] = result
                self._persist_idem_map_locked()
            return result

    def transition_bucket(
        self,
        src_ref: ObjRef,
        dst_ref: ObjRef,
        updated_content: bytes | str | None,
        *,
        expected_src_version: ExpectedVersion,
        scope_id: ScopeId,
    ) -> WriteResult:
        validated_scope = validate_scope_id(scope_id)
        if expected_src_version == CREATE_IF_ABSENT:
            raise VersionConflictError("CREATE_IF_ABSENT is invalid for transition_bucket()")

        with self._mount_mutex():
            eff_src, src_path, _src_legacy = self._resolve_confined(src_ref, for_write=False)
            eff_dst, dst_path, _dst_legacy = self._resolve_confined(dst_ref, for_write=True)
            is_reloc_archive_move = (
                updated_content is None
                and eff_dst.logical_key.startswith(".cns-local/relocated_archive/")
            )
            self._assert_prefix_not_relocated_locked(
                eff_src.logical_key,
                allow_relocated_tombstone=is_reloc_archive_move,
            )
            self._assert_prefix_not_relocated_locked(eff_dst.logical_key)
            if src_path == dst_path:
                raise StorageError(f"Source and destination resolve to the same artifact: {eff_src.uri}")

            src_bytes, src_st = _read_regular_nofollow(
                src_path, max_bytes=self._caps.max_artifact_bytes, ref_uri=eff_src.uri
            )
            src_hash = hashlib.sha256(src_bytes).hexdigest()
            src_version = _compute_version_token(src_st, src_hash)

            if expected_src_version != UNCONDITIONAL:
                if not isinstance(expected_src_version, str):
                    raise TypeError(f"Invalid expected_src_version {expected_src_version!r}")
                if src_version != expected_src_version:
                    raise VersionConflictError(
                        f"Source CAS version mismatch for {eff_src.uri}: "
                        f"expected {expected_src_version!r}, actual {src_version!r}"
                    )

            if dst_path.exists():
                raise VersionConflictError(f"Destination artifact already exists: {eff_dst.uri}")

            payload = src_bytes if updated_content is None else _encode_content(updated_content)
            if len(payload) > self._caps.max_artifact_bytes:
                raise StorageError(
                    f"Artifact {eff_dst.uri} exceeds max_artifact_bytes={self._caps.max_artifact_bytes}"
                )

            src_scope = self._resolve_scope(eff_src, src_path, src_bytes)
            eff_dst_scope = _clamp_local_private_override(eff_dst.logical_key, validated_scope)
            defer_dst_scope = _is_broadening_scope_change(src_scope, eff_dst_scope)
            if not defer_dst_scope:
                # Fail-closed: record destination scope before creating destination file.
                self._record_scope_locked(eff_dst.logical_key, eff_dst_scope, payload)

            eff_mode = 0o600 if eff_dst_scope == SCOPE_LOCAL_PRIVATE else stat.S_IMODE(src_st.st_mode)
            atomic = _import_atomic()
            if isinstance(updated_content, str):
                atomic.atomic_write_text(dst_path, updated_content, encoding="utf-8", mode=eff_mode)
            else:
                atomic.atomic_write_bytes(dst_path, payload, mode=eff_mode)

            try:
                src_path.unlink()
            except OSError:
                try:
                    dst_path.unlink()
                except OSError:
                    pass
                raise

            self._record_transition_scope_locked(
                eff_src.logical_key, eff_dst.logical_key, eff_dst_scope, payload
            )

            dst_st = dst_path.stat()
            dst_hash = hashlib.sha256(payload).hexdigest()
            dst_version = _compute_version_token(dst_st, dst_hash)
            return WriteResult(
                ref=eff_dst,
                version_token=dst_version,
                content_hash=dst_hash,
                scope_id=eff_dst_scope,
                size_bytes=len(payload),
                created=True,
                previous_version_token=src_version,
                local_path=dst_path,
            )

    def read_blob(self, ref: ObjRef, *, viewer: ViewerContext) -> ReadResult:
        return self._read_internal(ref, viewer=viewer, max_bytes=None, as_blob=True)

    def write_blob(
        self,
        ref: ObjRef,
        data: bytes,
        *,
        expected_version: ExpectedVersion,
        scope_id: ScopeId,
        mode: int | None = None,
    ) -> WriteResult:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"write_blob requires bytes, got {type(data).__name__}")
        return self.write_cas(
            ref,
            bytes(data),
            expected_version=expected_version,
            scope_id=scope_id,
            mode=mode,
        )

    def purge_trashed_only(
        self,
        ref: ObjRef,
        *,
        actor: str,
        reason: str,
        gate_verdict: str,
    ) -> None:
        validate_purge_trashed_only(actor=actor, reason=reason, gate_verdict=gate_verdict)
        with self._mount_mutex():
            eff_ref, target, _legacy = self._resolve_confined(ref, for_write=False)
            parent_parts = eff_ref.logical_key.split("/")[:-1]
            if "trash" not in parent_parts:
                raise ScopeViolationError(
                    f"purge_trashed_only refuses non-trashed artifact {eff_ref.uri!r}"
                )
            if not target.exists():
                raise ArtifactNotFoundError(f"Trashed artifact not found: {eff_ref.uri}")
            if target.is_symlink() or not target.is_file():
                raise PathEscapeError(f"Refusing to purge non-regular target: {target}")
            target.unlink()
            scopes = self._load_scope_map_locked()
            if eff_ref.logical_key in scopes:
                scopes.pop(eff_ref.logical_key, None)
                self._persist_scope_map_locked()


def get_git_plain_store(repo_root: Path | str, *, mount_id: str = DEFAULT_MOUNT) -> GitPlainStore:
    """Return the O(1) per-repo singleton :class:`GitPlainStore` instance."""
    validate_mount_id(mount_id)
    resolved = Path(repo_root).expanduser().resolve()
    key = (resolved, mount_id)
    with _SINGLETON_LOCK:
        store = _SINGLETON_STORES.get(key)
        if store is None:
            store = GitPlainStore(resolved, mount_id=mount_id)
            _SINGLETON_STORES[key] = store
        return store


def clear_git_plain_store_cache() -> None:
    """Clear cached singleton :class:`GitPlainStore` instances (intended for tests)."""
    with _SINGLETON_LOCK:
        _SINGLETON_STORES.clear()


register_default_git_plain_factory(get_git_plain_store)


__all__ = [
    "GitPlainStore",
    "clear_git_plain_store_cache",
    "get_git_plain_store",
]
