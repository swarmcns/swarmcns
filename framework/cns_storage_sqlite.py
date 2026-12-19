"""``sqlite_local`` Zero-Dependency Reference Adapter for the SwarmCNS Storage SPI.

Pure Python standard-library adapter implementing :class:`ArtifactStoreProvider`,
:class:`LeaseProvider`, :class:`SnapshotProvider`, and :class:`ChangeSetProvider`
over a hardened 3-database WAL SQLite split per mount:

  - ``state.sqlite`` — ``artifacts``, ``append_log``, ``blobs``,
    ``pre_claim_snapshots``, ``revision_ledger`` (plus ``revision_blobs`` for
    historical point-in-time reads and owned-ref digests).
  - ``leases.sqlite`` — ``cns_leases`` (plus ``cns_lease_meta`` and
    ``cns_mutexes``) using atomic ``BEGIN IMMEDIATE`` CAS updates evaluated
    strictly against SQLite's universal ``CAST(strftime('%s', 'now') AS INTEGER)``
    clock (compatible with SQLite < 3.38 on Python 3.9/3.10; never trusts
    caller-supplied timestamps).
  - ``board.sqlite`` — scope-partitioned ``board_events``, ``board_messages``,
    ``sentinels``, and ``followons`` with fail-closed :class:`ViewerContext`
    filtering on every read helper.

Guarantees:
  - Zero third-party dependencies (stdlib ``sqlite3`` only).
  - Never imported on default ``git_plain`` CLI startup.
  - ``posix_path_backed=False``, ``supports_worktrees=False``,
    ``supports_git_history=False``, and configurable
    ``allow_plaintext_disk_index`` (default ``True``; supports ``False`` for
    ``:memory:`` / opaque-shard testing).
  - Mode ``0o700`` mount directory, ``0o600`` database/sidecar files,
    ``O_NOFOLLOW`` regular-file validation, symlink checks on DBs and
    ``-wal``/``-shm`` sidecars, ``enable_load_extension(False)``,
    ``PRAGMA journal_mode=WAL``, ``PRAGMA synchronous=NORMAL``,
    ``PRAGMA busy_timeout=5000``, and ``PRAGMA foreign_keys=ON``.
  - Bounded jittered retry (<= 4 attempts, 25-150ms backoff) on
    ``sqlite3.OperationalError`` locked/busy so 20-50 concurrent agents operate
    with zero double-claims and zero ``SQLITE_BUSY`` failures.
  - Zero generic ``delete()`` / ``unlink()`` methods; only reversible
    ``transition_bucket()`` -> ``trash`` and human-gated
    ``purge_trashed_only()``.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
import stat
import threading
import time
from typing import Any, Callable, Iterator, Mapping, Sequence
import uuid

if __package__:
    from .cns_storage import (
        AppendResult,
        ArtifactEntry,
        ArtifactMeta,
        ArtifactNotFoundError,
        CREATE_IF_ABSENT,
        DEFAULT_MAX_ARTIFACT_BYTES,
        ExpectedVersion,
        InvalidObjRefError,
        Locked,
        MountNotFoundError,
        ObjRef,
        PathEscapeError,
        ReadResult,
        Readable,
        SCOPE_LOCAL_PRIVATE,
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
        validate_backend_id,
        validate_mount_id,
        validate_purge_trashed_only,
        validate_scope_id,
    )
    from .cns_storage_leases import (
        DEFAULT_LEASE_TTL_S,
        FenceVerdict,
        LeaseCapabilities,
        LeaseConflictError,
        LeaseError,
        LeasePermissionError,
        LeaseRecord,
        LeaseStatus,
        MutexHandle,
        MutexScope,
        NON_GIT_NEGATIVE_MEMORY_PREFIX,
        ScopedRefPattern,
        SnapshotDiffStat,
        SnapshotRecord,
        VALID_MUTEX_SCOPES,
        WorkspaceCapabilities,
        _coerce_ref_or_pattern,
        evaluate_multi_mount_lease_gate,
        normalize_owns_refs,
        pattern_matches_ref,
    )
else:  # pragma: no cover - direct framework/ import path
    from cns_storage import (  # type: ignore[no-redef]
        AppendResult,
        ArtifactEntry,
        ArtifactMeta,
        ArtifactNotFoundError,
        CREATE_IF_ABSENT,
        DEFAULT_MAX_ARTIFACT_BYTES,
        ExpectedVersion,
        InvalidObjRefError,
        Locked,
        MountNotFoundError,
        ObjRef,
        PathEscapeError,
        ReadResult,
        Readable,
        SCOPE_LOCAL_PRIVATE,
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
        validate_backend_id,
        validate_mount_id,
        validate_purge_trashed_only,
        validate_scope_id,
    )
    from cns_storage_leases import (  # type: ignore[no-redef]
        DEFAULT_LEASE_TTL_S,
        FenceVerdict,
        LeaseCapabilities,
        LeaseConflictError,
        LeaseError,
        LeasePermissionError,
        LeaseRecord,
        LeaseStatus,
        MutexHandle,
        MutexScope,
        NON_GIT_NEGATIVE_MEMORY_PREFIX,
        ScopedRefPattern,
        SnapshotDiffStat,
        SnapshotRecord,
        VALID_MUTEX_SCOPES,
        WorkspaceCapabilities,
        _coerce_ref_or_pattern,
        evaluate_multi_mount_lease_gate,
        normalize_owns_refs,
        pattern_matches_ref,
    )


SQLITE_LOCAL_BACKEND: str = "sqlite_local"
SQLITE_BUSY_TIMEOUT_MS: int = 5000
SQLITE_MAX_RETRY_ATTEMPTS: int = 4
SQLITE_RETRY_MIN_S: float = 0.025
SQLITE_RETRY_MAX_S: float = 0.150
DEFAULT_MUTEX_TTL_S: int = 60
DEFAULT_CLOCK_SKEW_MARGIN_S: int = 1

STATE_DB_NAME: str = "state.sqlite"
LEASES_DB_NAME: str = "leases.sqlite"
BOARD_DB_NAME: str = "board.sqlite"

_SERVER_CLOCK_SQL: str = "CAST(strftime('%s', 'now') AS INTEGER)"
_BUSY_ERROR_SUBSTRINGS: tuple[str, ...] = ("locked", "busy")

_STATE_SCHEMA_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS artifacts (
        mount_id TEXT NOT NULL,
        logical_key TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        bucket TEXT NOT NULL DEFAULT 'active',
        content BLOB NOT NULL,
        content_hash TEXT NOT NULL,
        version_seq INTEGER NOT NULL,
        version_token TEXT NOT NULL,
        meta_json TEXT NOT NULL DEFAULT '{}',
        updated_at TEXT NOT NULL,
        PRIMARY KEY (mount_id, logical_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS append_log (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        mount_id TEXT NOT NULL,
        logical_key TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        entry_text TEXT NOT NULL,
        idempotency_key TEXT,
        created_at TEXT NOT NULL,
        UNIQUE (mount_id, logical_key, scope_id, idempotency_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS blobs (
        mount_id TEXT NOT NULL,
        logical_key TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        data BLOB NOT NULL,
        content_hash TEXT NOT NULL,
        version_seq INTEGER NOT NULL,
        version_token TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (mount_id, logical_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pre_claim_snapshots (
        mount_id TEXT NOT NULL,
        card_uid TEXT NOT NULL,
        claim_epoch INTEGER NOT NULL,
        state_blob_json TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (mount_id, card_uid, claim_epoch)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS revision_ledger (
        rev_seq INTEGER PRIMARY KEY AUTOINCREMENT,
        mount_id TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        logical_key TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        op TEXT NOT NULL,
        actor TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS revision_blobs (
        rev_seq INTEGER PRIMARY KEY,
        mount_id TEXT NOT NULL,
        logical_key TEXT NOT NULL,
        content BLOB NOT NULL,
        is_deleted INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (rev_seq) REFERENCES revision_ledger(rev_seq) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_artifacts_mount_scope
        ON artifacts(mount_id, scope_id, logical_key)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_append_log_mount_key
        ON append_log(mount_id, logical_key, seq)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_revision_ledger_mount_key
        ON revision_ledger(mount_id, logical_key, rev_seq)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_revision_blobs_mount_key
        ON revision_blobs(mount_id, logical_key, rev_seq)
    """,
)

_LEASES_SCHEMA_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS cns_leases (
        mount_id TEXT NOT NULL,
        resource_id TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        holder TEXT NOT NULL,
        fencing_token INTEGER NOT NULL,
        claim_epoch INTEGER,
        lease_ttl_s INTEGER NOT NULL,
        expires_at_epoch INTEGER NOT NULL,
        status TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (mount_id, resource_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cns_lease_meta (
        mount_id TEXT NOT NULL,
        resource_id TEXT NOT NULL,
        acquired_at_epoch INTEGER NOT NULL,
        renewed_at_epoch INTEGER NOT NULL,
        revoked_by TEXT,
        revoke_reason TEXT,
        lease_id TEXT NOT NULL,
        PRIMARY KEY (mount_id, resource_id),
        FOREIGN KEY (mount_id, resource_id)
            REFERENCES cns_leases(mount_id, resource_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cns_mutexes (
        mount_id TEXT NOT NULL,
        scope TEXT NOT NULL,
        mutex_key TEXT NOT NULL,
        owner_token TEXT NOT NULL,
        shared INTEGER NOT NULL DEFAULT 0,
        expires_at_epoch INTEGER NOT NULL,
        PRIMARY KEY (mount_id, scope, mutex_key, owner_token)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_cns_mutexes_lookup
        ON cns_mutexes(mount_id, scope, mutex_key, expires_at_epoch)
    """,
)

_BOARD_SCHEMA_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS board_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        mount_id TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        event_id TEXT,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (mount_id, event_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS board_messages (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        mount_id TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        msg_id TEXT,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (mount_id, msg_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sentinels (
        mount_id TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        epic_id TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (mount_id, scope_id, epic_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS followons (
        mount_id TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        followon_id TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (mount_id, scope_id, followon_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_board_events_mount_scope_seq
        ON board_events(mount_id, scope_id, seq)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_board_messages_mount_scope_seq
        ON board_messages(mount_id, scope_id, seq)
    """,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_json_bytes(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_iso_epoch(raw: Any) -> float:
    text = str(raw or "").strip()
    if not text:
        return 0.0
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _infer_bucket(logical_key: str) -> str:
    segs = logical_key.split("/")
    if "trash" in segs:
        return "trash"
    if "archive" in segs:
        return "archive"
    return "active"


def _infer_media_type(logical_key: str, is_binary: bool) -> str:
    if is_binary:
        return "application/octet-stream"
    lower = logical_key.lower()
    if lower.endswith(".json") or lower.endswith(".jsonl"):
        return "application/json"
    if lower.endswith(".yaml") or lower.endswith(".yml"):
        return "application/yaml"
    if lower.endswith(".md"):
        return "text/markdown"
    return "text/plain"


def _chmod_safe(path: Path, mode: int) -> None:
    try:
        os.chmod(str(path), mode)
    except OSError:
        pass


def _is_busy_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in _BUSY_ERROR_SUBSTRINGS)


def _run_with_retry(fn: Callable[[], Any], *, max_attempts: int = SQLITE_MAX_RETRY_ATTEMPTS) -> Any:
    """Execute a short SQLite operation with bounded jittered retry on lock/busy contention."""
    attempts = max(1, min(int(max_attempts), SQLITE_MAX_RETRY_ATTEMPTS))
    last_exc: sqlite3.OperationalError | None = None
    for idx in range(attempts):
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            if not _is_busy_error(exc):
                raise
            last_exc = exc
            if idx + 1 >= attempts:
                break
            time.sleep(random.uniform(SQLITE_RETRY_MIN_S, SQLITE_RETRY_MAX_S))
    assert last_exc is not None
    raise StorageError(f"SQLite busy/locked after {attempts} bounded retries: {last_exc}") from last_exc


def _check_no_symlink_chain(path: Path, *, stop_at: Path | None = None) -> None:
    """Reject symlinks on ``path`` and intermediate segments up to ``stop_at``."""
    if os.path.islink(str(path)) or path.is_symlink():
        raise PathEscapeError(f"Symlink rejected for sqlite_local path: {path}")
    if stop_at is None:
        return
    try:
        stop_resolved = stop_at.expanduser().resolve()
        cand_raw = path if path.is_absolute() else (stop_resolved / path)
        if ".." in cand_raw.parts:
            raise PathEscapeError(f"Path traversal ('..') rejected for sqlite_local path: {path}")
        _check_confined_lexical_path(stop_resolved, cand_raw)
    except PathEscapeError:
        raise


def _escape_sql_like(value: str) -> str:
    """Escape SQL LIKE wildcards (``\\``, ``%``, ``_``) for ``ESCAPE '\\'``."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _reject_external_intermediate_symlinks(path: Path) -> None:
    """Reject symlinks on ``path`` and non-root-alias intermediate segments (depth >= 2)."""
    if os.path.islink(str(path)) or path.is_symlink():
        raise PathEscapeError(f"Symlink sqlite_local db_dir rejected: {path}")
    abs_path = path if path.is_absolute() else (Path.cwd() / path)
    if ".." in abs_path.parts:
        raise PathEscapeError(f"Path traversal ('..') rejected in sqlite_local db_dir: {path}")
    # Skip only top-level OS aliases like /var -> /private/var and /tmp -> /private/tmp.
    cursor = Path(abs_path.parts[0]) if abs_path.parts else abs_path
    for idx, part in enumerate(abs_path.parts[1:], start=1):
        cursor = cursor / part
        if idx >= 2 and (os.path.islink(str(cursor)) or cursor.is_symlink()):
            raise PathEscapeError(f"Intermediate symlink rejected in sqlite_local db_dir: {cursor}")


def _reject_symlink_segments_under(anchor: Path, rel_lexical: Path) -> None:
    """Walk every lexical segment strictly below ``anchor`` and reject symlinks."""
    cursor = anchor
    for part in rel_lexical.parts:
        cursor = cursor / part
        if os.path.islink(str(cursor)) or cursor.is_symlink():
            raise PathEscapeError(f"Symlink rejected for sqlite_local path: {cursor}")


def _ensure_mount_dir(db_dir: Path, *, repo_root: Path | None) -> Path:
    """Create and harden ``db_dir`` (mode ``0o700``, zero symlink traversal)."""
    cand = db_dir.expanduser()
    if ".." in cand.parts:
        raise PathEscapeError(f"Path traversal ('..') rejected in sqlite_local db_dir: {db_dir}")

    if repo_root is not None:
        base_raw = repo_root.expanduser()
        base_resolved = base_raw.resolve()
        if not cand.is_absolute():
            cand = base_resolved / cand
        if ".." in cand.parts:
            raise PathEscapeError(f"Path traversal ('..') rejected in sqlite_local db_dir: {db_dir}")

        # Determine lexical containment BEFORE calling cand.resolve(), so an
        # intra-repo symlink pointing outside repo_root is caught instead of
        # silently reclassified as an external db_dir.
        rel_lexical: Path | None = None
        for anchor in (base_raw, base_resolved):
            try:
                rel_lexical = cand.relative_to(anchor)
                break
            except ValueError:
                continue
        if rel_lexical is None:
            for ancestor in reversed(cand.parents):
                try:
                    if ancestor.resolve() == base_resolved:
                        if os.path.islink(str(ancestor)) or ancestor.is_symlink():
                            raise PathEscapeError(
                                f"Symlink ancestor rejected for sqlite_local db_dir: {ancestor}"
                            )
                        rel_lexical = cand.relative_to(ancestor)
                        break
                except OSError:
                    continue

        if rel_lexical is not None:
            _reject_symlink_segments_under(base_resolved, rel_lexical)
            cursor = base_resolved
            for part in rel_lexical.parts:
                cursor = cursor / part
                if os.path.islink(str(cursor)) or cursor.is_symlink():
                    raise PathEscapeError(f"Symlink rejected for sqlite_local path: {cursor}")
                cursor.mkdir(mode=0o700, exist_ok=True)
                if os.path.islink(str(cursor)) or cursor.is_symlink():
                    raise PathEscapeError(f"Symlink rejected for sqlite_local path: {cursor}")
            cand_resolved = cursor.resolve()
            if not cand_resolved.is_relative_to(base_resolved):
                raise PathEscapeError(f"sqlite_local db_dir escapes repo_root: {db_dir}")
            _chmod_safe(cursor, 0o700)
            return cand_resolved

    _reject_external_intermediate_symlinks(cand)
    abs_cand = cand if cand.is_absolute() else (Path.cwd() / cand)
    cursor = Path(abs_cand.parts[0]) if abs_cand.parts else abs_cand
    for idx, part in enumerate(abs_cand.parts[1:], start=1):
        cursor = cursor / part
        if idx >= 2 and (os.path.islink(str(cursor)) or cursor.is_symlink()):
            raise PathEscapeError(f"Intermediate symlink rejected in sqlite_local db_dir: {cursor}")
        if not cursor.exists():
            cursor.mkdir(mode=0o700, exist_ok=True)
            if idx >= 2 and (os.path.islink(str(cursor)) or cursor.is_symlink()):
                raise PathEscapeError(f"Symlink sqlite_local db_dir rejected: {cursor}")
    if os.path.islink(str(abs_cand)) or abs_cand.is_symlink():
        raise PathEscapeError(f"Symlink sqlite_local db_dir rejected: {abs_cand}")
    _chmod_safe(abs_cand, 0o700)
    return abs_cand.resolve()


def _harden_sidecars(db_path: Path, *, conn: sqlite3.Connection | None = None) -> None:
    """Reject symlinked ``-wal``/``-shm`` sidecars and enforce ``0o600`` on real sidecars."""
    sidecars = (
        db_path.parent / f"{db_path.name}-wal",
        db_path.parent / f"{db_path.name}-shm",
    )
    for sc in sidecars:
        if os.path.islink(str(sc)) or sc.is_symlink():
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            raise PathEscapeError(f"Refusing symlinked sqlite_local sidecar file: {sc}")
        if sc.exists():
            _chmod_safe(sc, 0o600)


_INITIALIZED_DB_LOCK = threading.RLock()
_INITIALIZED_DB_SIGNATURES: dict[Path, tuple[int, int]] = {}


def _open_hardened_db(
    db_path: Path,
    schema_sql: Sequence[str],
    *,
    force_init: bool = False,
) -> sqlite3.Connection:
    """Open a hardened ``0o600`` WAL SQLite database with ``O_NOFOLLOW`` and no extensions."""
    if os.path.islink(str(db_path)) or db_path.is_symlink():
        raise PathEscapeError(f"Refusing symlinked sqlite_local DB path: {db_path}")

    resolved_path = db_path.resolve()
    schema_sig = hash(tuple(schema_sql))
    need_init = force_init

    if not need_init:
        try:
            pre_st = os.lstat(db_path)
            if stat.S_ISLNK(pre_st.st_mode) or not stat.S_ISREG(pre_st.st_mode):
                raise PathEscapeError(f"Refusing non-regular sqlite_local DB path: {db_path}")
            with _INITIALIZED_DB_LOCK:
                if _INITIALIZED_DB_SIGNATURES.get(resolved_path) != (pre_st.st_ino, schema_sig):
                    need_init = True
        except FileNotFoundError:
            need_init = True

    if need_init:
        _harden_sidecars(db_path)
        open_flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(db_path), open_flags, 0o600)
        except OSError as exc:
            if getattr(exc, "errno", None) == errno.ELOOP:
                raise PathEscapeError(f"Symlink traversal rejected for sqlite_local DB: {db_path}") from exc
            raise StorageError(f"Failed to open sqlite_local DB {db_path}: {exc}") from exc

        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise PathEscapeError(f"sqlite_local DB path is not a regular file: {db_path}")
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
            cur_ino = st.st_ino
        finally:
            os.close(fd)
    else:
        cur_ino = pre_st.st_ino

    if os.path.islink(str(db_path)) or db_path.is_symlink():
        raise PathEscapeError(f"Refusing symlinked sqlite_local DB path: {db_path}")

    conn = sqlite3.connect(
        str(db_path),
        timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0,
        isolation_level=None,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    if hasattr(conn, "enable_load_extension"):
        conn.enable_load_extension(False)

    def _init() -> None:
        conn.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS};")
        conn.execute("PRAGMA foreign_keys=ON;")
        if need_init:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            for stmt in schema_sql:
                conn.execute(stmt)

    try:
        _run_with_retry(_init)
    except Exception:
        conn.close()
        raise

    if need_init:
        _harden_sidecars(db_path, conn=conn)
        with _INITIALIZED_DB_LOCK:
            _INITIALIZED_DB_SIGNATURES[resolved_path] = (cur_ino, schema_sig)
    return conn


def _open_memory_db(schema_sql: Sequence[str]) -> sqlite3.Connection:
    """Open an isolated in-memory SQLite connection with extensions disabled."""
    conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if hasattr(conn, "enable_load_extension"):
        conn.enable_load_extension(False)
    conn.execute("PRAGMA foreign_keys=ON;")
    for stmt in schema_sql:
        conn.execute(stmt)
    return conn


def _parse_rev_token(rev: str) -> int | None:
    """Parse colon-free ``rev-<n>`` token into non-negative integer sequence, or ``None``."""
    clean = str(rev or "").strip()
    if not clean or ":" in clean:
        return None
    if not clean.startswith("rev-"):
        return None
    num_part = clean[4:]
    if not num_part.isdigit():
        return None
    return int(num_part)


def _format_rev_token(seq: int) -> str:
    return f"rev-{max(0, int(seq))}"


def _require_viewer(viewer: Any) -> ViewerContext:
    if not isinstance(viewer, ViewerContext):
        raise ScopeViolationError(f"Expected ViewerContext, got {type(viewer).__name__}")
    return viewer


def _compute_mapping_diffstat(before: Mapping[str, Any], after: Mapping[str, Any]) -> SnapshotDiffStat:
    keys = set(before.keys()) | set(after.keys())
    changed = 0
    insertions = 0
    deletions = 0
    for key in keys:
        in_b = key in before
        in_a = key in after
        if in_b and not in_a:
            changed += 1
            deletions += 1
        elif in_a and not in_b:
            changed += 1
            insertions += 1
        elif json.dumps(before[key], sort_keys=True, default=str) != json.dumps(
            after[key], sort_keys=True, default=str
        ):
            changed += 1
            insertions += 1
            deletions += 1
    return SnapshotDiffStat(
        files_changed=changed,
        insertions=insertions,
        deletions=deletions,
        untracked_files=0,
    )


class _DbHandle:
    """Manages either a hardened disk WAL SQLite DB (per-call conn) or persistent ``:memory:`` DB."""

    def __init__(
        self,
        *,
        db_path: Path | None,
        schema_sql: Sequence[str],
        in_memory: bool,
        lazy_open: bool = False,
        dir_initializer: Callable[[], Path] | None = None,
    ) -> None:
        self._db_path = db_path
        self._schema_sql = tuple(schema_sql)
        self._in_memory = bool(in_memory)
        self._lazy_open = bool(lazy_open)
        self._dir_initializer = dir_initializer
        self._initialized = False
        self._lock = threading.RLock()
        self._mem_conn: sqlite3.Connection | None = None
        if self._in_memory:
            self._mem_conn = _open_memory_db(self._schema_sql)
            self._initialized = True
        elif not self._lazy_open:
            assert self._db_path is not None
            conn = _open_hardened_db(self._db_path, self._schema_sql)
            conn.close()
            self._initialized = True

    def _ensure_ready(self) -> Path:
        with self._lock:
            if not self._initialized:
                if self._dir_initializer is not None:
                    self._dir_initializer()
                assert self._db_path is not None
                conn = _open_hardened_db(self._db_path, self._schema_sql)
                conn.close()
                self._initialized = True
            assert self._db_path is not None
            return self._db_path

    @property
    def db_path(self) -> Path | None:
        return self._db_path

    def run_read(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        if self._in_memory:
            with self._lock:
                assert self._mem_conn is not None
                return _run_with_retry(lambda: fn(self._mem_conn))
        db_path = self._ensure_ready()

        def _exec() -> Any:
            conn = _open_hardened_db(db_path, self._schema_sql)
            try:
                return fn(conn)
            finally:
                _harden_sidecars(db_path)
                conn.close()

        return _run_with_retry(_exec)

    def run_write(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        """Execute ``fn(conn)`` inside a short ``BEGIN IMMEDIATE ... COMMIT`` transaction."""
        if self._in_memory:
            with self._lock:
                assert self._mem_conn is not None
                conn = self._mem_conn

                def _exec_mem() -> Any:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        result = fn(conn)
                        conn.execute("COMMIT")
                        return result
                    except Exception:
                        try:
                            conn.execute("ROLLBACK")
                        except sqlite3.Error:
                            pass
                        raise

                return _run_with_retry(_exec_mem)

        db_path = self._ensure_ready()

        def _exec_disk() -> Any:
            conn = _open_hardened_db(db_path, self._schema_sql)
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    result = fn(conn)
                    conn.execute("COMMIT")
                    return result
                except Exception:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise
            finally:
                _harden_sidecars(db_path)
                conn.close()

        return _run_with_retry(_exec_disk)

    def close(self) -> None:
        if self._in_memory:
            with self._lock:
                if self._mem_conn is not None:
                    self._mem_conn.close()
                    self._mem_conn = None


class SqliteLocalStore:
    """Zero-dependency ``sqlite_local`` :class:`ArtifactStoreProvider` with 3-DB WAL split.

    Also exposes scope-partitioned ``board.sqlite`` helpers (``append_board_event``,
    ``read_board_events``, ``append_board_message``, ``read_board_messages``,
    ``upsert_sentinel``, ``list_sentinels``, ``upsert_followon``, ``list_followons``)
    and convenience accessors for paired :class:`SqliteLocalLeaseProvider`,
    :class:`SqliteLocalSnapshotProvider`, and :class:`SqliteLocalChangeSetProvider`.
    """

    def __init__(
        self,
        *,
        mount_id: str,
        repo_root: Path | str | None = None,
        db_dir: Path | str | None = None,
        default_scope: ScopeId = SCOPE_REPO_PRIVATE,
        allow_plaintext_disk_index: bool = True,
        in_memory: bool = False,
        max_artifact_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES,
        lazy_open: bool = False,
    ) -> None:
        validate_mount_id(mount_id)
        validate_scope_id(default_scope)
        self._mount_id = mount_id
        self._default_scope = default_scope
        self._repo_root = (
            Path(repo_root).expanduser().resolve() if repo_root is not None else None
        )
        self._in_memory = bool(in_memory) or (isinstance(db_dir, str) and db_dir.strip() == ":memory:")

        dir_init_cb: Callable[[], Path] | None = None
        if self._in_memory:
            self._db_dir: Path | None = None
            state_path: Path | None = None
            leases_path: Path | None = None
            board_path: Path | None = None
        else:
            if db_dir is not None:
                raw_dir = Path(db_dir)
            elif self._repo_root is not None:
                raw_dir = self._repo_root / ".cns-local" / "mounts" / mount_id
            else:
                raise StorageError("sqlite_local requires either repo_root, db_dir, or in_memory=True")
            if lazy_open:
                self._db_dir = raw_dir.expanduser().resolve()
                dir_init_cb = lambda: _ensure_mount_dir(raw_dir, repo_root=self._repo_root)
            else:
                self._db_dir = _ensure_mount_dir(raw_dir, repo_root=self._repo_root)
            state_path = self._db_dir / STATE_DB_NAME
            leases_path = self._db_dir / LEASES_DB_NAME
            board_path = self._db_dir / BOARD_DB_NAME

        self._caps = StoreCapabilities(
            backend_id=SQLITE_LOCAL_BACKEND,
            posix_path_backed=False,
            supports_cas=True,
            supports_append_log=True,
            supports_blobs=True,
            supports_worktrees=False,
            supports_git_history=False,
            supports_locking=True,
            allow_plaintext_disk_index=bool(allow_plaintext_disk_index),
            max_artifact_bytes=int(max_artifact_bytes),
        )
        self._workspace_caps = WorkspaceCapabilities(
            supports_worktrees=False,
            supports_branches=False,
            supports_signed_commits=False,
        )

        self._state_db = _DbHandle(
            db_path=state_path,
            schema_sql=_STATE_SCHEMA_SQL,
            in_memory=self._in_memory,
            lazy_open=lazy_open,
            dir_initializer=dir_init_cb,
        )
        self._leases_db = _DbHandle(
            db_path=leases_path,
            schema_sql=_LEASES_SCHEMA_SQL,
            in_memory=self._in_memory,
            lazy_open=lazy_open,
            dir_initializer=dir_init_cb,
        )
        self._board_db = _DbHandle(
            db_path=board_path,
            schema_sql=_BOARD_SCHEMA_SQL,
            in_memory=self._in_memory,
            lazy_open=lazy_open,
            dir_initializer=dir_init_cb,
        )

    @property
    def backend_id(self) -> str:
        return SQLITE_LOCAL_BACKEND

    @property
    def mount_id(self) -> str:
        return self._mount_id

    @property
    def db_dir(self) -> Path | None:
        return self._db_dir

    @property
    def state_db_path(self) -> Path | None:
        return self._state_db.db_path

    @property
    def leases_db_path(self) -> Path | None:
        return self._leases_db.db_path

    @property
    def board_db_path(self) -> Path | None:
        return self._board_db.db_path

    @property
    def in_memory(self) -> bool:
        return self._in_memory

    def capabilities(self) -> StoreCapabilities:
        return self._caps

    def workspace_capabilities(self) -> WorkspaceCapabilities:
        return self._workspace_caps

    def close(self) -> None:
        self._state_db.close()
        self._leases_db.close()
        self._board_db.close()

    def lease_provider(
        self,
        *,
        clock_skew_margin_s: int = DEFAULT_CLOCK_SKEW_MARGIN_S,
    ) -> SqliteLocalLeaseProvider:
        return SqliteLocalLeaseProvider(self, clock_skew_margin_s=clock_skew_margin_s)

    def snapshot_provider(self) -> SqliteLocalSnapshotProvider:
        return SqliteLocalSnapshotProvider(self)

    def changeset_provider(self) -> SqliteLocalChangeSetProvider:
        return SqliteLocalChangeSetProvider(self)

    def _validate_ref(self, ref: ObjRef) -> ObjRef:
        if not isinstance(ref, ObjRef):
            raise InvalidObjRefError(f"Expected ObjRef, got {type(ref).__name__}")
        if ref.backend != SQLITE_LOCAL_BACKEND or ref.mount != self._mount_id:
            raise MountNotFoundError(
                f"SqliteLocalStore({self._mount_id!r}) cannot serve ref {ref.uri!r}"
            )
        return ref

    def _record_revision(
        self,
        conn: sqlite3.Connection,
        *,
        scope_id: ScopeId,
        logical_key: str,
        content_hash: str,
        op: str,
        actor: str,
        content: bytes,
        is_deleted: bool = False,
        now_iso: str,
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO revision_ledger (
                mount_id, scope_id, logical_key, content_hash, op, actor, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (self._mount_id, scope_id, logical_key, content_hash, op, actor or "", now_iso),
        )
        rev_seq = int(cur.lastrowid or 0)
        conn.execute(
            """
            INSERT INTO revision_blobs (rev_seq, mount_id, logical_key, content, is_deleted)
            VALUES (?, ?, ?, ?, ?)
            """,
            (rev_seq, self._mount_id, logical_key, sqlite3.Binary(content), 1 if is_deleted else 0),
        )
        return rev_seq

    def _row_to_meta(self, row: sqlite3.Row) -> ArtifactMeta:
        ref = ObjRef(
            backend=SQLITE_LOCAL_BACKEND,
            mount=self._mount_id,
            logical_key=str(row["logical_key"]),
        )
        try:
            meta_dict = json.loads(str(row["meta_json"] or "{}"))
            if not isinstance(meta_dict, dict):
                meta_dict = {}
        except (ValueError, TypeError):
            meta_dict = {}
        raw_content = bytes(row["content"])
        is_binary = bool(meta_dict.get("is_binary", False))
        media_type = str(meta_dict.get("media_type") or _infer_media_type(ref.logical_key, is_binary))
        return ArtifactMeta(
            ref=ref,
            scope_id=str(row["scope_id"]),
            size_bytes=len(raw_content),
            version_token=str(row["version_token"]),
            content_hash=str(row["content_hash"]),
            updated_epoch=_parse_iso_epoch(row["updated_at"]),
            media_type=media_type,
            is_binary=is_binary,
            bucket=str(row["bucket"] or "active"),
            legacy_path=None,
            extra=meta_dict,
        )

    # ------------------------------------------------------------------
    # ArtifactStoreProvider methods (zero generic delete/unlink!)
    # ------------------------------------------------------------------

    def read(
        self,
        ref: ObjRef,
        *,
        viewer: ViewerContext,
        max_bytes: int | None = None,
    ) -> ReadResult:
        self._validate_ref(ref)
        v = _require_viewer(viewer)

        def _query(conn: sqlite3.Connection) -> sqlite3.Row | None:
            return conn.execute(
                "SELECT * FROM artifacts WHERE mount_id = ? AND logical_key = ?",
                (self._mount_id, ref.logical_key),
            ).fetchone()

        row = self._state_db.run_read(_query)
        if row is None:
            def _query_log(conn: sqlite3.Connection) -> list[sqlite3.Row]:
                return conn.execute(
                    """
                    SELECT seq, scope_id, entry_text, created_at
                    FROM append_log
                    WHERE mount_id = ? AND logical_key = ?
                    ORDER BY seq ASC
                    """,
                    (self._mount_id, ref.logical_key),
                ).fetchall()

            log_rows = self._state_db.run_read(_query_log)
            if not log_rows:
                raise ArtifactNotFoundError(f"Artifact not found: {ref.uri}")
            visible_rows = [r for r in log_rows if v.can_see(str(r["scope_id"]))]
            has_gaps = len(visible_rows) < len(log_rows)
            if not visible_rows:
                locked_scope = str(log_rows[0]["scope_id"])
                return Locked(
                    ref=ref,
                    scope_id=locked_scope,
                    reason=f"scope {locked_scope!r} is not visible to viewer {v.viewer_id!r}",
                    unlock_hint=f"Grant clearance for scope {locked_scope!r}",
                )
            joined_text = "\n".join(str(r["entry_text"]) for r in visible_rows) + "\n"
            raw_joined = joined_text.encode("utf-8")
            limit = self._caps.max_artifact_bytes if max_bytes is None else min(int(max_bytes), self._caps.max_artifact_bytes)
            if len(raw_joined) > limit:
                raise StorageError(f"Artifact {ref.uri} exceeds max_bytes={limit} ({len(raw_joined)} bytes)")
            last_row = visible_rows[-1]
            c_hash = _sha256_hex(raw_joined)
            v_tok = f"log-{int(last_row['seq'])}:{c_hash[:16]}"
            eff_scope = str(last_row["scope_id"])
            extra: dict[str, Any] = {"source": "append_log"}
            if has_gaps:
                extra["has_locked_gaps"] = True
            meta = ArtifactMeta(
                ref=ref,
                scope_id=eff_scope,
                size_bytes=len(raw_joined),
                version_token=v_tok,
                content_hash=c_hash,
                updated_epoch=_parse_iso_epoch(last_row["created_at"]),
                media_type="application/x-ndjson",
                is_binary=False,
                bucket=_infer_bucket(ref.logical_key),
                legacy_path=None,
                extra=extra,
            )
            return Readable(
                ref=ref,
                scope_id=eff_scope,
                content=joined_text,
                meta=meta,
                version_token=v_tok,
                content_hash=c_hash,
            )
        scope_id = str(row["scope_id"])
        if not v.can_see(scope_id):
            return Locked(
                ref=ref,
                scope_id=scope_id,
                reason=f"scope {scope_id!r} is not visible to viewer {v.viewer_id!r}",
                unlock_hint=f"Grant clearance for scope {scope_id!r}",
            )
        raw_bytes = bytes(row["content"])
        limit = self._caps.max_artifact_bytes if max_bytes is None else min(int(max_bytes), self._caps.max_artifact_bytes)
        if len(raw_bytes) > limit:
            raise StorageError(f"Artifact {ref.uri} exceeds max_bytes={limit} ({len(raw_bytes)} bytes)")
        meta = self._record_to_meta_with_size(row, len(raw_bytes))
        if meta.is_binary:
            content_val: bytes | str = raw_bytes
        else:
            content_val = raw_bytes.decode("utf-8", errors="strict")
        return Readable(
            ref=ref,
            content=content_val,
            meta=meta,
            version_token=meta.version_token,
            content_hash=meta.content_hash,
            scope_id=scope_id,
            encoding="utf-8",
            legacy_path=None,
        )

    def _record_to_meta_with_size(self, row: sqlite3.Row, size_bytes: int) -> ArtifactMeta:
        ref = ObjRef(
            backend=SQLITE_LOCAL_BACKEND,
            mount=self._mount_id,
            logical_key=str(row["logical_key"]),
        )
        try:
            meta_dict = json.loads(str(row["meta_json"] or "{}"))
            if not isinstance(meta_dict, dict):
                meta_dict = {}
        except (ValueError, TypeError):
            meta_dict = {}
        is_binary = bool(meta_dict.get("is_binary", False))
        media_type = str(meta_dict.get("media_type") or _infer_media_type(ref.logical_key, is_binary))
        return ArtifactMeta(
            ref=ref,
            scope_id=str(row["scope_id"]),
            size_bytes=size_bytes,
            version_token=str(row["version_token"]),
            content_hash=str(row["content_hash"]),
            updated_epoch=_parse_iso_epoch(row["updated_at"]),
            media_type=media_type,
            is_binary=is_binary,
            bucket=str(row["bucket"] or "active"),
            legacy_path=None,
            extra=meta_dict,
        )

    def stat(self, ref: ObjRef, *, viewer: ViewerContext) -> StatResult:
        self._validate_ref(ref)
        v = _require_viewer(viewer)

        def _query(conn: sqlite3.Connection) -> sqlite3.Row | None:
            return conn.execute(
                """
                SELECT logical_key, scope_id, bucket, length(content) AS content_len,
                       content_hash, version_token, meta_json, updated_at
                FROM artifacts
                WHERE mount_id = ? AND logical_key = ?
                """,
                (self._mount_id, ref.logical_key),
            ).fetchone()

        row = self._state_db.run_read(_query)
        if row is None:
            return None
        scope_id = str(row["scope_id"])
        if not v.can_see(scope_id):
            return Locked(
                ref=ref,
                scope_id=scope_id,
                reason=f"scope {scope_id!r} is not visible to viewer {v.viewer_id!r}",
                unlock_hint=f"Grant clearance for scope {scope_id!r}",
            )
        return self._record_to_meta_with_size(row, int(row["content_len"] or 0))

    def list_refs(
        self,
        prefix: ObjRef | str,
        *,
        viewer: ViewerContext,
        recursive: bool = True,
    ) -> list[ArtifactEntry]:
        v = _require_viewer(viewer)
        if not v.visible:
            return []

        if isinstance(prefix, ObjRef):
            self._validate_ref(prefix)
            raw_prefix = prefix.logical_key
        elif isinstance(prefix, str) and "://" in prefix:
            parsed = ObjRef.from_uri(prefix)
            self._validate_ref(parsed)
            raw_prefix = parsed.logical_key
        else:
            raw_prefix = str(prefix or "").replace("\\", "/").strip("/")

        visible_sorted = sorted(v.visible)
        placeholders = ",".join("?" for _ in visible_sorted)

        def _query(conn: sqlite3.Connection) -> list[sqlite3.Row]:
            params: list[Any] = [self._mount_id, *visible_sorted]
            sql = (
                "SELECT logical_key, scope_id, bucket, length(content) AS content_len, "
                "content_hash, version_token, meta_json, updated_at "
                f"FROM artifacts WHERE mount_id = ? AND scope_id IN ({placeholders})"
            )
            if raw_prefix:
                escaped_prefix = _escape_sql_like(raw_prefix)
                sql += " AND (logical_key = ? OR logical_key LIKE ? ESCAPE '\\')"
                params.extend([raw_prefix, f"{escaped_prefix}/%"])
            sql += " ORDER BY logical_key ASC"
            return conn.execute(sql, tuple(params)).fetchall()

        rows = self._state_db.run_read(_query)
        entries: list[ArtifactEntry] = []
        for row in rows:
            lkey = str(row["logical_key"])
            if not recursive and raw_prefix:
                if lkey != raw_prefix:
                    tail = lkey[len(raw_prefix) + 1 :]
                    if "/" in tail:
                        continue
            elif not recursive and not raw_prefix and "/" in lkey:
                continue
            meta = self._record_to_meta_with_size(row, int(row["content_len"] or 0))
            entries.append(
                ArtifactEntry(
                    ref=meta.ref,
                    scope_id=meta.scope_id,
                    version_token=meta.version_token,
                    content_hash=meta.content_hash,
                    size_bytes=meta.size_bytes,
                    updated_epoch=meta.updated_epoch,
                    bucket=meta.bucket,
                    is_binary=meta.is_binary,
                    legacy_path=None,
                    meta=meta,
                )
            )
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
        self._validate_ref(ref)
        clean_scope = validate_scope_id(scope_id)
        if isinstance(content, (bytes, bytearray)):
            is_binary = True
            raw_bytes = bytes(content)
        elif isinstance(content, str):
            is_binary = False
            raw_bytes = content.encode("utf-8")
        else:
            raise TypeError(f"Expected bytes or str content, got {type(content).__name__}")
        if len(raw_bytes) > self._caps.max_artifact_bytes:
            raise StorageError(
                f"Artifact {ref.uri} exceeds max_artifact_bytes={self._caps.max_artifact_bytes}"
            )
        content_hash = _sha256_hex(raw_bytes)
        now_iso = _utc_now_iso()
        meta_json = json.dumps(
            {
                "encoding": "utf-8",
                "is_binary": is_binary,
                "media_type": _infer_media_type(ref.logical_key, is_binary),
                "mode": int(mode) if mode is not None else None,
                "actor": actor or "",
            },
            sort_keys=True,
        )

        def _tx(conn: sqlite3.Connection) -> WriteResult:
            existing = conn.execute(
                "SELECT version_seq, version_token, bucket FROM artifacts WHERE mount_id = ? AND logical_key = ?",
                (self._mount_id, ref.logical_key),
            ).fetchone()

            if expected_version == CREATE_IF_ABSENT:
                if existing is not None:
                    raise VersionConflictError(
                        f"CREATE_IF_ABSENT conflict for {ref.uri}: already at {existing['version_token']}"
                    )
            elif expected_version == UNCONDITIONAL:
                pass
            elif isinstance(expected_version, str):
                if existing is None:
                    raise VersionConflictError(
                        f"CAS conflict for {ref.uri}: expected {expected_version!r}, artifact does not exist"
                    )
                if str(existing["version_token"]) != expected_version:
                    raise VersionConflictError(
                        f"CAS conflict for {ref.uri}: expected {expected_version!r}, "
                        f"found {existing['version_token']!r}"
                    )
            else:
                raise VersionConflictError(f"Invalid expected_version precondition: {expected_version!r}")

            created = existing is None
            prev_token = None if existing is None else str(existing["version_token"])
            next_seq = 1 if existing is None else int(existing["version_seq"]) + 1
            version_token = f"v{next_seq}:{content_hash[:16]}"
            bucket = _infer_bucket(ref.logical_key) if existing is None else str(existing["bucket"])

            if created:
                conn.execute(
                    """
                    INSERT INTO artifacts (
                        mount_id, logical_key, scope_id, bucket, content,
                        content_hash, version_seq, version_token, meta_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._mount_id,
                        ref.logical_key,
                        clean_scope,
                        bucket,
                        sqlite3.Binary(raw_bytes),
                        content_hash,
                        next_seq,
                        version_token,
                        meta_json,
                        now_iso,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE artifacts
                    SET scope_id = ?, bucket = ?, content = ?, content_hash = ?,
                        version_seq = ?, version_token = ?, meta_json = ?, updated_at = ?
                    WHERE mount_id = ? AND logical_key = ?
                    """,
                    (
                        clean_scope,
                        bucket,
                        sqlite3.Binary(raw_bytes),
                        content_hash,
                        next_seq,
                        version_token,
                        meta_json,
                        now_iso,
                        self._mount_id,
                        ref.logical_key,
                    ),
                )

            self._record_revision(
                conn,
                scope_id=clean_scope,
                logical_key=ref.logical_key,
                content_hash=content_hash,
                op="create" if created else "update",
                actor=actor,
                content=raw_bytes,
                is_deleted=False,
                now_iso=now_iso,
            )
            return WriteResult(
                ref=ref,
                version_token=version_token,
                content_hash=content_hash,
                scope_id=clean_scope,
                size_bytes=len(raw_bytes),
                created=created,
                previous_version_token=prev_token,
                local_path=None,
            )

        return self._state_db.run_write(_tx)

    def append_record(
        self,
        ref: ObjRef,
        entry: Mapping[str, Any] | str | bytes,
        *,
        idempotency_key: str | None = None,
        scope_id: ScopeId,
    ) -> AppendResult:
        self._validate_ref(ref)
        clean_scope = validate_scope_id(scope_id)
        if isinstance(entry, Mapping):
            entry_text = json.dumps(dict(entry), sort_keys=True, separators=(",", ":"), default=str)
        elif isinstance(entry, (bytes, bytearray)):
            entry_text = bytes(entry).decode("utf-8", errors="strict")
        elif isinstance(entry, str):
            entry_text = entry
        else:
            raise TypeError(f"Unsupported append_record entry type: {type(entry).__name__}")
        encoded_entry = entry_text.encode("utf-8")
        if len(encoded_entry) > self._caps.max_artifact_bytes:
            raise StorageError(
                f"Append entry for {ref.uri} exceeds max_artifact_bytes={self._caps.max_artifact_bytes}"
            )
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str) or not idempotency_key.strip():
                raise StorageError("idempotency_key must be a non-empty string when provided")
            clean_idem: str | None = idempotency_key
        else:
            clean_idem = None
        content_hash = _sha256_hex(encoded_entry)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> AppendResult:
            if clean_idem is not None:
                dup = conn.execute(
                    """
                    SELECT seq, scope_id, entry_text
                    FROM append_log
                    WHERE mount_id = ? AND logical_key = ? AND scope_id = ? AND idempotency_key = ?
                    """,
                    (self._mount_id, ref.logical_key, clean_scope, clean_idem),
                ).fetchone()
                if dup is not None:
                    dup_hash = _sha256_hex(str(dup["entry_text"]).encode("utf-8"))
                    dup_seq = int(dup["seq"])
                    return AppendResult(
                        ref=ref,
                        scope_id=str(dup["scope_id"]),
                        seq=dup_seq,
                        version_token=f"log-{dup_seq}:{dup_hash[:16]}",
                        content_hash=dup_hash,
                        idempotency_key=clean_idem,
                        deduplicated=True,
                    )

            try:
                cur = conn.execute(
                    """
                    INSERT INTO append_log (
                        mount_id, logical_key, scope_id, entry_text, idempotency_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (self._mount_id, ref.logical_key, clean_scope, entry_text, clean_idem, now_iso),
                )
            except sqlite3.IntegrityError as exc:
                raise StorageError(
                    f"Idempotency key conflict for {ref.uri} within requested scope"
                ) from exc
            seq = int(cur.lastrowid or 0)
            return AppendResult(
                ref=ref,
                scope_id=clean_scope,
                seq=seq,
                version_token=f"log-{seq}:{content_hash[:16]}",
                content_hash=content_hash,
                idempotency_key=clean_idem,
                deduplicated=False,
            )

        return self._state_db.run_write(_tx)

    def read_append_log(
        self,
        ref: ObjRef,
        *,
        viewer: ViewerContext,
        after_seq: int = 0,
        limit: int = 500,
        include_locked: bool = False,
    ) -> list[dict[str, Any]]:
        """Read scope-filtered entries from ``append_log`` for ``ref``.

        When ``include_locked=True``, rows outside ``viewer.visible`` are returned
        as metadata-only gap sentinels (``locked=True, entry_text=None``) in
        sequence order instead of being silently omitted.
        """
        self._validate_ref(ref)
        v = _require_viewer(viewer)
        if not include_locked:
            if not v.visible:
                return []
            visible_sorted = sorted(v.visible)
            placeholders = ",".join("?" for _ in visible_sorted)

            def _query(conn: sqlite3.Connection) -> list[sqlite3.Row]:
                return conn.execute(
                    f"""
                    SELECT seq, scope_id, entry_text, idempotency_key, created_at
                    FROM append_log
                    WHERE mount_id = ? AND logical_key = ? AND seq > ?
                      AND scope_id IN ({placeholders})
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (self._mount_id, ref.logical_key, int(after_seq), *visible_sorted, max(1, int(limit))),
                ).fetchall()

            rows = self._state_db.run_read(_query)
            return [
                {
                    "seq": int(r["seq"]),
                    "scope_id": str(r["scope_id"]),
                    "entry_text": str(r["entry_text"]),
                    "idempotency_key": r["idempotency_key"],
                    "created_at": str(r["created_at"]),
                }
                for r in rows
            ]

        def _query_all(conn: sqlite3.Connection) -> list[sqlite3.Row]:
            return conn.execute(
                """
                SELECT seq, scope_id, entry_text, idempotency_key, created_at
                FROM append_log
                WHERE mount_id = ? AND logical_key = ? AND seq > ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (self._mount_id, ref.logical_key, int(after_seq), max(1, int(limit))),
            ).fetchall()

        out: list[dict[str, Any]] = []
        for r in self._state_db.run_read(_query_all):
            sc = str(r["scope_id"])
            if v.can_see(sc):
                out.append(
                    {
                        "seq": int(r["seq"]),
                        "scope_id": sc,
                        "entry_text": str(r["entry_text"]),
                        "idempotency_key": r["idempotency_key"],
                        "created_at": str(r["created_at"]),
                        "locked": False,
                    }
                )
            else:
                out.append(
                    {
                        "seq": int(r["seq"]),
                        "scope_id": sc,
                        "entry_text": None,
                        "idempotency_key": None,
                        "created_at": str(r["created_at"]),
                        "locked": True,
                    }
                )
        return out

    def transition_bucket(
        self,
        src_ref: ObjRef,
        dst_ref: ObjRef,
        updated_content: bytes | str | None,
        *,
        expected_src_version: ExpectedVersion,
        scope_id: ScopeId,
    ) -> WriteResult:
        self._validate_ref(src_ref)
        self._validate_ref(dst_ref)
        clean_scope = validate_scope_id(scope_id)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> WriteResult:
            src_row = conn.execute(
                "SELECT * FROM artifacts WHERE mount_id = ? AND logical_key = ?",
                (self._mount_id, src_ref.logical_key),
            ).fetchone()
            if src_row is None:
                raise ArtifactNotFoundError(f"Source artifact not found: {src_ref.uri}")
            src_token = str(src_row["version_token"])
            if expected_version_mismatch(expected_src_version, src_token):
                raise VersionConflictError(
                    f"CAS conflict on transition_bucket for {src_ref.uri}: "
                    f"expected {expected_src_version!r}, found {src_token!r}"
                )

            if updated_content is None:
                raw_bytes = bytes(src_row["content"])
                try:
                    meta_dict = json.loads(str(src_row["meta_json"] or "{}"))
                    if not isinstance(meta_dict, dict):
                        meta_dict = {}
                except (ValueError, TypeError):
                    meta_dict = {}
                is_binary = bool(meta_dict.get("is_binary", False))
            else:
                is_binary = isinstance(updated_content, bytes)
                raw_bytes = updated_content if is_binary else str(updated_content).encode("utf-8")
                meta_dict = {
                    "encoding": "utf-8",
                    "is_binary": is_binary,
                    "media_type": _infer_media_type(dst_ref.logical_key, is_binary),
                }

            if len(raw_bytes) > self._caps.max_artifact_bytes:
                raise StorageError(
                    f"Artifact {dst_ref.uri} exceeds max_artifact_bytes={self._caps.max_artifact_bytes}"
                )

            dst_bucket = _infer_bucket(dst_ref.logical_key)
            content_hash = _sha256_hex(raw_bytes)
            next_seq = int(src_row["version_seq"]) + 1
            meta_json = json.dumps(meta_dict, sort_keys=True)

            if src_ref.logical_key != dst_ref.logical_key:
                existing_dst = conn.execute(
                    "SELECT version_seq FROM artifacts WHERE mount_id = ? AND logical_key = ?",
                    (self._mount_id, dst_ref.logical_key),
                ).fetchone()
                if existing_dst is not None:
                    raise VersionConflictError(
                        f"Destination artifact already exists for transition_bucket: {dst_ref.uri}"
                    )
                version_token = f"v{next_seq}:{content_hash[:16]}"
                conn.execute(
                    "DELETE FROM artifacts WHERE mount_id = ? AND logical_key = ?",
                    (self._mount_id, src_ref.logical_key),
                )
                conn.execute(
                    """
                    INSERT INTO artifacts (
                        mount_id, logical_key, scope_id, bucket, content,
                        content_hash, version_seq, version_token, meta_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._mount_id,
                        dst_ref.logical_key,
                        clean_scope,
                        dst_bucket,
                        sqlite3.Binary(raw_bytes),
                        content_hash,
                        next_seq,
                        version_token,
                        meta_json,
                        now_iso,
                    ),
                )
                self._record_revision(
                    conn,
                    scope_id=str(src_row["scope_id"]),
                    logical_key=src_ref.logical_key,
                    content_hash=str(src_row["content_hash"]),
                    op="move_out",
                    actor="",
                    content=b"",
                    is_deleted=True,
                    now_iso=now_iso,
                )
                self._record_revision(
                    conn,
                    scope_id=clean_scope,
                    logical_key=dst_ref.logical_key,
                    content_hash=content_hash,
                    op=f"move_to_{dst_bucket}",
                    actor="",
                    content=raw_bytes,
                    is_deleted=False,
                    now_iso=now_iso,
                )
            else:
                version_token = f"v{next_seq}:{content_hash[:16]}"
                conn.execute(
                    """
                    UPDATE artifacts
                    SET scope_id = ?, bucket = ?, content = ?, content_hash = ?,
                        version_seq = ?, version_token = ?, meta_json = ?, updated_at = ?
                    WHERE mount_id = ? AND logical_key = ?
                    """,
                    (
                        clean_scope,
                        dst_bucket,
                        sqlite3.Binary(raw_bytes),
                        content_hash,
                        next_seq,
                        version_token,
                        meta_json,
                        now_iso,
                        self._mount_id,
                        dst_ref.logical_key,
                    ),
                )
                self._record_revision(
                    conn,
                    scope_id=clean_scope,
                    logical_key=dst_ref.logical_key,
                    content_hash=content_hash,
                    op=f"transition_{dst_bucket}",
                    actor="",
                    content=raw_bytes,
                    is_deleted=False,
                    now_iso=now_iso,
                )

            return WriteResult(
                ref=dst_ref,
                version_token=version_token,
                content_hash=content_hash,
                scope_id=clean_scope,
                size_bytes=len(raw_bytes),
                created=False,
                previous_version_token=src_token,
                local_path=None,
            )

        return self._state_db.run_write(_tx)

    def read_blob(self, ref: ObjRef, *, viewer: ViewerContext) -> ReadResult:
        self._validate_ref(ref)
        v = _require_viewer(viewer)

        def _query(conn: sqlite3.Connection) -> sqlite3.Row | None:
            return conn.execute(
                "SELECT * FROM blobs WHERE mount_id = ? AND logical_key = ?",
                (self._mount_id, ref.logical_key),
            ).fetchone()

        row = self._state_db.run_read(_query)
        if row is None:
            raise ArtifactNotFoundError(f"Blob not found: {ref.uri}")
        scope_id = str(row["scope_id"])
        if not v.can_see(scope_id):
            return Locked(
                ref=ref,
                scope_id=scope_id,
                reason=f"scope {scope_id!r} is not visible to viewer {v.viewer_id!r}",
                unlock_hint=f"Grant clearance for scope {scope_id!r}",
            )
        raw_bytes = bytes(row["data"])
        meta = ArtifactMeta(
            ref=ref,
            scope_id=scope_id,
            size_bytes=len(raw_bytes),
            version_token=str(row["version_token"]),
            content_hash=str(row["content_hash"]),
            updated_epoch=_parse_iso_epoch(row["updated_at"]),
            media_type="application/octet-stream",
            is_binary=True,
            bucket=_infer_bucket(ref.logical_key),
            legacy_path=None,
        )
        return Readable(
            ref=ref,
            content=raw_bytes,
            meta=meta,
            version_token=meta.version_token,
            content_hash=meta.content_hash,
            scope_id=scope_id,
            encoding="utf-8",
            legacy_path=None,
        )

    def write_blob(
        self,
        ref: ObjRef,
        data: bytes,
        *,
        expected_version: ExpectedVersion,
        scope_id: ScopeId,
        mode: int | None = None,
    ) -> WriteResult:
        del mode
        self._validate_ref(ref)
        clean_scope = validate_scope_id(scope_id)
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError(f"write_blob requires bytes, got {type(data).__name__}")
        raw_bytes = bytes(data)
        if len(raw_bytes) > self._caps.max_artifact_bytes:
            raise StorageError(
                f"Blob {ref.uri} exceeds max_artifact_bytes={self._caps.max_artifact_bytes}"
            )
        content_hash = _sha256_hex(raw_bytes)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> WriteResult:
            existing = conn.execute(
                "SELECT version_seq, version_token FROM blobs WHERE mount_id = ? AND logical_key = ?",
                (self._mount_id, ref.logical_key),
            ).fetchone()
            if expected_version == CREATE_IF_ABSENT:
                if existing is not None:
                    raise VersionConflictError(
                        f"CREATE_IF_ABSENT conflict for blob {ref.uri}: already at {existing['version_token']}"
                    )
            elif expected_version == UNCONDITIONAL:
                pass
            elif isinstance(expected_version, str):
                if existing is None or str(existing["version_token"]) != expected_version:
                    found = None if existing is None else str(existing["version_token"])
                    raise VersionConflictError(
                        f"CAS conflict for blob {ref.uri}: expected {expected_version!r}, found {found!r}"
                    )
            else:
                raise VersionConflictError(f"Invalid expected_version precondition: {expected_version!r}")

            created = existing is None
            prev_token = None if existing is None else str(existing["version_token"])
            next_seq = 1 if existing is None else int(existing["version_seq"]) + 1
            version_token = f"b{next_seq}:{content_hash[:16]}"

            if created:
                conn.execute(
                    """
                    INSERT INTO blobs (
                        mount_id, logical_key, scope_id, data, content_hash,
                        version_seq, version_token, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._mount_id,
                        ref.logical_key,
                        clean_scope,
                        sqlite3.Binary(raw_bytes),
                        content_hash,
                        next_seq,
                        version_token,
                        now_iso,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE blobs
                    SET scope_id = ?, data = ?, content_hash = ?,
                        version_seq = ?, version_token = ?, updated_at = ?
                    WHERE mount_id = ? AND logical_key = ?
                    """,
                    (
                        clean_scope,
                        sqlite3.Binary(raw_bytes),
                        content_hash,
                        next_seq,
                        version_token,
                        now_iso,
                        self._mount_id,
                        ref.logical_key,
                    ),
                )
            return WriteResult(
                ref=ref,
                version_token=version_token,
                content_hash=content_hash,
                scope_id=clean_scope,
                size_bytes=len(raw_bytes),
                created=created,
                previous_version_token=prev_token,
                local_path=None,
            )

        return self._state_db.run_write(_tx)

    def purge_trashed_only(
        self,
        ref: ObjRef,
        *,
        actor: str,
        reason: str,
        gate_verdict: str,
    ) -> None:
        self._validate_ref(ref)
        validate_purge_trashed_only(actor=actor, reason=reason, gate_verdict=gate_verdict)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> None:
            row = conn.execute(
                "SELECT scope_id, bucket, content_hash FROM artifacts WHERE mount_id = ? AND logical_key = ?",
                (self._mount_id, ref.logical_key),
            ).fetchone()
            if row is None:
                raise ArtifactNotFoundError(f"Artifact not found for purge: {ref.uri}")
            bucket = str(row["bucket"] or _infer_bucket(ref.logical_key))
            if bucket != "trash":
                raise ScopeViolationError(
                    f"purge_trashed_only denied for {ref.uri}: bucket is {bucket!r}, expected 'trash'"
                )
            conn.execute(
                "DELETE FROM artifacts WHERE mount_id = ? AND logical_key = ?",
                (self._mount_id, ref.logical_key),
            )
            self._record_revision(
                conn,
                scope_id=str(row["scope_id"]),
                logical_key=ref.logical_key,
                content_hash="purged",
                op="purge",
                actor=actor,
                content=b"",
                is_deleted=True,
                now_iso=now_iso,
            )

        self._state_db.run_write(_tx)

    # ------------------------------------------------------------------
    # Scope-Partitioned board.sqlite Helpers (for S4-02 integration)
    # ------------------------------------------------------------------

    def append_board_event(
        self,
        event_id: str,
        payload: Mapping[str, Any],
        *,
        scope_id: ScopeId = SCOPE_LOCAL_PRIVATE,
    ) -> dict[str, Any]:
        clean_scope = validate_scope_id(scope_id)
        clean_id = str(event_id or "").strip()
        if not clean_id:
            raise ValueError("event_id must be a non-empty string")
        payload_json = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), default=str)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> dict[str, Any]:
            existing = conn.execute(
                """
                SELECT seq, scope_id, payload_json, created_at
                FROM board_events
                WHERE mount_id = ? AND event_id = ?
                """,
                (self._mount_id, clean_id),
            ).fetchone()
            if existing is not None:
                if str(existing["scope_id"]) != clean_scope:
                    raise ScopeViolationError(
                        f"event_id {clean_id!r} already exists in a different scope"
                    )
                return {
                    "seq": int(existing["seq"]),
                    "event_id": clean_id,
                    "scope_id": str(existing["scope_id"]),
                    "payload": json.loads(str(existing["payload_json"])),
                    "created_at": str(existing["created_at"]),
                    "deduplicated": True,
                }
            try:
                cur = conn.execute(
                    """
                    INSERT INTO board_events (mount_id, scope_id, event_id, payload_json, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (self._mount_id, clean_scope, clean_id, payload_json, now_iso),
                )
            except sqlite3.IntegrityError as exc:
                raise ScopeViolationError(
                    f"event_id {clean_id!r} already exists in a different scope"
                ) from exc
            return {
                "seq": int(cur.lastrowid or 0),
                "event_id": clean_id,
                "scope_id": clean_scope,
                "payload": json.loads(payload_json),
                "created_at": now_iso,
                "deduplicated": False,
            }

        return self._board_db.run_write(_tx)

    def read_board_events(
        self,
        *,
        viewer: ViewerContext,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        v = _require_viewer(viewer)
        if not v.visible:
            return []
        visible_sorted = sorted(v.visible)
        placeholders = ",".join("?" for _ in visible_sorted)

        def _query(conn: sqlite3.Connection) -> list[sqlite3.Row]:
            return conn.execute(
                f"""
                SELECT seq, scope_id, event_id, payload_json, created_at
                FROM board_events
                WHERE mount_id = ? AND seq > ? AND scope_id IN ({placeholders})
                ORDER BY seq ASC
                LIMIT ?
                """,
                (self._mount_id, int(after_seq), *visible_sorted, max(1, int(limit))),
            ).fetchall()

        return [
            {
                "seq": int(r["seq"]),
                "event_id": str(r["event_id"]),
                "scope_id": str(r["scope_id"]),
                "payload": json.loads(str(r["payload_json"])),
                "created_at": str(r["created_at"]),
            }
            for r in self._board_db.run_read(_query)
        ]

    def append_board_message(
        self,
        msg_id: str,
        payload: Mapping[str, Any],
        *,
        scope_id: ScopeId = SCOPE_LOCAL_PRIVATE,
    ) -> dict[str, Any]:
        clean_scope = validate_scope_id(scope_id)
        clean_id = str(msg_id or "").strip()
        if not clean_id:
            raise ValueError("msg_id must be a non-empty string")
        payload_json = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), default=str)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> dict[str, Any]:
            existing = conn.execute(
                """
                SELECT seq, scope_id, payload_json, created_at
                FROM board_messages
                WHERE mount_id = ? AND msg_id = ?
                """,
                (self._mount_id, clean_id),
            ).fetchone()
            if existing is not None:
                if str(existing["scope_id"]) != clean_scope:
                    raise ScopeViolationError(
                        f"msg_id {clean_id!r} already exists in a different scope"
                    )
                return {
                    "seq": int(existing["seq"]),
                    "msg_id": clean_id,
                    "scope_id": str(existing["scope_id"]),
                    "payload": json.loads(str(existing["payload_json"])),
                    "created_at": str(existing["created_at"]),
                    "deduplicated": True,
                }
            try:
                cur = conn.execute(
                    """
                    INSERT INTO board_messages (mount_id, scope_id, msg_id, payload_json, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (self._mount_id, clean_scope, clean_id, payload_json, now_iso),
                )
            except sqlite3.IntegrityError as exc:
                raise ScopeViolationError(
                    f"msg_id {clean_id!r} already exists in a different scope"
                ) from exc
            return {
                "seq": int(cur.lastrowid or 0),
                "msg_id": clean_id,
                "scope_id": clean_scope,
                "payload": json.loads(payload_json),
                "created_at": now_iso,
                "deduplicated": False,
            }

        return self._board_db.run_write(_tx)

    def read_board_messages(
        self,
        *,
        viewer: ViewerContext,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        v = _require_viewer(viewer)
        if not v.visible:
            return []
        visible_sorted = sorted(v.visible)
        placeholders = ",".join("?" for _ in visible_sorted)

        def _query(conn: sqlite3.Connection) -> list[sqlite3.Row]:
            return conn.execute(
                f"""
                SELECT seq, scope_id, msg_id, payload_json, created_at
                FROM board_messages
                WHERE mount_id = ? AND seq > ? AND scope_id IN ({placeholders})
                ORDER BY seq ASC
                LIMIT ?
                """,
                (self._mount_id, int(after_seq), *visible_sorted, max(1, int(limit))),
            ).fetchall()

        return [
            {
                "seq": int(r["seq"]),
                "msg_id": str(r["msg_id"]),
                "scope_id": str(r["scope_id"]),
                "payload": json.loads(str(r["payload_json"])),
                "created_at": str(r["created_at"]),
            }
            for r in self._board_db.run_read(_query)
        ]

    def upsert_sentinel(
        self,
        epic_id: str,
        payload: Mapping[str, Any],
        *,
        scope_id: ScopeId = SCOPE_LOCAL_PRIVATE,
    ) -> dict[str, Any]:
        clean_scope = validate_scope_id(scope_id)
        clean_epic = str(epic_id or "").strip()
        if not clean_epic:
            raise ValueError("epic_id must be a non-empty string")
        payload_json = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), default=str)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> dict[str, Any]:
            conn.execute(
                """
                INSERT INTO sentinels (mount_id, scope_id, epic_id, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(mount_id, scope_id, epic_id)
                DO UPDATE SET payload_json = excluded.payload_json, updated_at = excluded.updated_at
                """,
                (self._mount_id, clean_scope, clean_epic, payload_json, now_iso),
            )
            return {
                "epic_id": clean_epic,
                "scope_id": clean_scope,
                "payload": json.loads(payload_json),
                "updated_at": now_iso,
            }

        return self._board_db.run_write(_tx)

    def list_sentinels(self, *, viewer: ViewerContext) -> list[dict[str, Any]]:
        v = _require_viewer(viewer)
        if not v.visible:
            return []
        visible_sorted = sorted(v.visible)
        placeholders = ",".join("?" for _ in visible_sorted)

        def _query(conn: sqlite3.Connection) -> list[sqlite3.Row]:
            return conn.execute(
                f"""
                SELECT scope_id, epic_id, payload_json, updated_at
                FROM sentinels
                WHERE mount_id = ? AND scope_id IN ({placeholders})
                ORDER BY epic_id ASC, scope_id ASC
                """,
                (self._mount_id, *visible_sorted),
            ).fetchall()

        return [
            {
                "epic_id": str(r["epic_id"]),
                "scope_id": str(r["scope_id"]),
                "payload": json.loads(str(r["payload_json"])),
                "updated_at": str(r["updated_at"]),
            }
            for r in self._board_db.run_read(_query)
        ]

    def upsert_followon(
        self,
        followon_id: str,
        payload: Mapping[str, Any],
        *,
        scope_id: ScopeId = SCOPE_LOCAL_PRIVATE,
    ) -> dict[str, Any]:
        clean_scope = validate_scope_id(scope_id)
        clean_id = str(followon_id or "").strip()
        if not clean_id:
            raise ValueError("followon_id must be a non-empty string")
        payload_json = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), default=str)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> dict[str, Any]:
            conn.execute(
                """
                INSERT INTO followons (mount_id, scope_id, followon_id, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(mount_id, scope_id, followon_id)
                DO UPDATE SET payload_json = excluded.payload_json, updated_at = excluded.updated_at
                """,
                (self._mount_id, clean_scope, clean_id, payload_json, now_iso),
            )
            return {
                "followon_id": clean_id,
                "scope_id": clean_scope,
                "payload": json.loads(payload_json),
                "updated_at": now_iso,
            }

        return self._board_db.run_write(_tx)

    def list_followons(self, *, viewer: ViewerContext) -> list[dict[str, Any]]:
        v = _require_viewer(viewer)
        if not v.visible:
            return []
        visible_sorted = sorted(v.visible)
        placeholders = ",".join("?" for _ in visible_sorted)

        def _query(conn: sqlite3.Connection) -> list[sqlite3.Row]:
            return conn.execute(
                f"""
                SELECT scope_id, followon_id, payload_json, updated_at
                FROM followons
                WHERE mount_id = ? AND scope_id IN ({placeholders})
                ORDER BY followon_id ASC, scope_id ASC
                """,
                (self._mount_id, *visible_sorted),
            ).fetchall()

        return [
            {
                "followon_id": str(r["followon_id"]),
                "scope_id": str(r["scope_id"]),
                "payload": json.loads(str(r["payload_json"])),
                "updated_at": str(r["updated_at"]),
            }
            for r in self._board_db.run_read(_query)
        ]


def expected_version_mismatch(expected: ExpectedVersion, actual: str) -> bool:
    if expected == UNCONDITIONAL:
        return False
    if expected == CREATE_IF_ABSENT:
        return True
    if isinstance(expected, str):
        return expected != actual
    return True


class SqliteLocalLeaseProvider:
    """``LeaseProvider`` backed by ``leases.sqlite`` with SQLite-clock TTL CAS and skew margin.

    Uses SQLite's universal 1s-resolution ``CAST(strftime('%s', 'now') AS INTEGER)``
    UTC epoch clock (Python 3.9/3.10 compatible) paired with ``clock_skew_margin_s``
    so expiry strictly enforces ``now > expires_at_epoch + clock_skew_margin_s``
    (matching ``CnsMultiMountLeaseFencing.tla`` ``ExpireLeaseSafe``).
    """

    def __init__(
        self,
        store: SqliteLocalStore,
        *,
        clock_skew_margin_s: int = DEFAULT_CLOCK_SKEW_MARGIN_S,
    ) -> None:
        if isinstance(clock_skew_margin_s, bool) or int(clock_skew_margin_s) < 0:
            raise ValueError(
                f"clock_skew_margin_s must be a non-negative integer, got {clock_skew_margin_s!r}"
            )
        self._store = store
        self._mount_id = store.mount_id
        self._db = store._leases_db
        self._clock_skew_margin_s = int(clock_skew_margin_s)
        self._caps = LeaseCapabilities(
            supports_fencing_tokens=True,
            supports_ttl=True,
            supports_remote_cas=True,
            authoritative_clock="local_monotonic",
            lock_granularity="row",
            lock_kind="ttl_lease",
        )

    @property
    def backend_id(self) -> str:
        return SQLITE_LOCAL_BACKEND

    @property
    def mount_id(self) -> str:
        return self._mount_id

    @property
    def clock_skew_margin_s(self) -> int:
        return self._clock_skew_margin_s

    def capabilities(self) -> LeaseCapabilities:
        return self._caps

    def workspace_capabilities(self) -> WorkspaceCapabilities:
        return self._store.workspace_capabilities()

    def _is_lease_expired(self, raw_status: str, expires_at_epoch: int, now_s: int) -> bool:
        """Return True iff the lease is non-active or strictly past ``expires + clock_skew_margin_s``."""
        if raw_status != "active":
            return True
        return now_s > expires_at_epoch + self._clock_skew_margin_s

    def _validate_resource(self, resource: ObjRef) -> ObjRef:
        return self._store._validate_ref(resource)

    def _server_now_epoch(self, conn: sqlite3.Connection) -> int:
        row = conn.execute(f"SELECT {_SERVER_CLOCK_SQL} AS now_s").fetchone()
        return int(row["now_s"])

    def _fetch_lease_row(self, conn: sqlite3.Connection, resource_id: str) -> sqlite3.Row | None:
        return conn.execute(
            """
            SELECT l.mount_id, l.resource_id, l.scope_id, l.holder, l.fencing_token,
                   l.claim_epoch, l.lease_ttl_s, l.expires_at_epoch, l.status, l.updated_at,
                   m.acquired_at_epoch, m.renewed_at_epoch, m.revoked_by, m.revoke_reason, m.lease_id
            FROM cns_leases l
            LEFT JOIN cns_lease_meta m
              ON m.mount_id = l.mount_id AND m.resource_id = l.resource_id
            WHERE l.mount_id = ? AND l.resource_id = ?
            """,
            (self._mount_id, resource_id),
        ).fetchone()

    def _row_to_record(self, resource: ObjRef, row: sqlite3.Row, *, server_now: int) -> LeaseRecord:
        raw_status = str(row["status"])
        expires = int(row["expires_at_epoch"])
        eff_status: LeaseStatus
        if self._is_lease_expired(raw_status, expires, server_now) and raw_status == "active":
            eff_status = "expired"
        elif raw_status in ("active", "released", "revoked", "expired"):
            eff_status = raw_status  # type: ignore[assignment]
        else:
            eff_status = "expired"
        return LeaseRecord(
            resource=resource,
            holder=str(row["holder"]),
            fencing_token=int(row["fencing_token"]),
            status=eff_status,
            claim_epoch=int(row["claim_epoch"]) if row["claim_epoch"] is not None else None,
            ttl_s=int(row["lease_ttl_s"]),
            acquired_at_epoch=float(row["acquired_at_epoch"] or 0),
            renewed_at_epoch=float(row["renewed_at_epoch"] or 0),
            expires_at_epoch=float(expires),
            lease_id=str(row["lease_id"] or ""),
            revoked_by=row["revoked_by"],
            revoke_reason=row["revoke_reason"],
            lock_kind="ttl_lease",
            raw_ref=f"sqlite://{self._mount_id}/leases/{resource.logical_key}",
        )

    @contextlib.contextmanager
    def acquire_mutex(
        self,
        mount_id: str,
        scope: MutexScope,
        *,
        key: str,
        shared: bool = False,
    ) -> Iterator[MutexHandle]:
        mid = validate_mount_id(mount_id)
        if mid != self._mount_id:
            raise MountNotFoundError(
                f"SqliteLocalLeaseProvider({self._mount_id!r}) cannot lock mount {mid!r}"
            )
        if scope not in VALID_MUTEX_SCOPES:
            raise ValueError(f"Unsupported mutex scope: {scope!r}")
        clean_key = str(key or "").strip() or "__default__"
        owner_token = uuid.uuid4().hex
        is_shared = 1 if shared else 0
        deadline = time.monotonic() + 10.0

        acquired_epoch = 0
        while True:
            def _try_acquire(conn: sqlite3.Connection) -> int | None:
                now_s = self._server_now_epoch(conn)
                conn.execute(
                    "DELETE FROM cns_mutexes WHERE mount_id = ? AND expires_at_epoch <= ?",
                    (self._mount_id, now_s),
                )
                if is_shared:
                    blocker = conn.execute(
                        """
                        SELECT 1 FROM cns_mutexes
                        WHERE mount_id = ? AND scope = ? AND mutex_key = ?
                          AND shared = 0 AND expires_at_epoch > ?
                        LIMIT 1
                        """,
                        (self._mount_id, scope, clean_key, now_s),
                    ).fetchone()
                else:
                    blocker = conn.execute(
                        """
                        SELECT 1 FROM cns_mutexes
                        WHERE mount_id = ? AND scope = ? AND mutex_key = ?
                          AND expires_at_epoch > ?
                        LIMIT 1
                        """,
                        (self._mount_id, scope, clean_key, now_s),
                    ).fetchone()
                if blocker is not None:
                    return None
                conn.execute(
                    """
                    INSERT INTO cns_mutexes (
                        mount_id, scope, mutex_key, owner_token, shared, expires_at_epoch
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._mount_id,
                        scope,
                        clean_key,
                        owner_token,
                        is_shared,
                        now_s + DEFAULT_MUTEX_TTL_S + self._clock_skew_margin_s,
                    ),
                )
                return now_s

            res_epoch = self._db.run_write(_try_acquire)
            if res_epoch is not None:
                acquired_epoch = res_epoch
                break
            if time.monotonic() >= deadline:
                raise LeaseConflictError(
                    f"Timed out waiting for sqlite_local mutex ({mid}, {scope}, {clean_key})",
                    code="mutex_timeout",
                )
            time.sleep(random.uniform(SQLITE_RETRY_MIN_S, 0.080))

        # No SQLite transaction is held across the yielded critical section.
        # Keep the TTL mutex renewed via a daemon heartbeat thread for long sections.
        stop_heartbeat = threading.Event()
        renew_interval = max(1.0, float(DEFAULT_MUTEX_TTL_S) / 3.0)

        def _heartbeat() -> None:
            while not stop_heartbeat.wait(renew_interval):
                def _extend(conn: sqlite3.Connection) -> None:
                    now_hb = self._server_now_epoch(conn)
                    conn.execute(
                        """
                        UPDATE cns_mutexes
                        SET expires_at_epoch = ?
                        WHERE mount_id = ? AND scope = ? AND mutex_key = ? AND owner_token = ?
                        """,
                        (
                            now_hb + DEFAULT_MUTEX_TTL_S + self._clock_skew_margin_s,
                            self._mount_id,
                            scope,
                            clean_key,
                            owner_token,
                        ),
                    )
                try:
                    self._db.run_write(_extend)
                except Exception:
                    return

        hb_thread = threading.Thread(
            target=_heartbeat,
            name=f"cns-mutex-hb-{self._mount_id}-{clean_key[:16]}",
            daemon=True,
        )
        hb_thread.start()
        try:
            yield MutexHandle(
                mount_id=mid,
                scope=scope,
                key=clean_key,
                shared=bool(shared),
                lock_kind="ttl_lease",
                acquired_at_epoch=float(acquired_epoch),
                token=owner_token,
            )
        finally:
            stop_heartbeat.set()
            hb_thread.join(timeout=1.0)
            def _release(conn: sqlite3.Connection) -> None:
                conn.execute(
                    """
                    DELETE FROM cns_mutexes
                    WHERE mount_id = ? AND scope = ? AND mutex_key = ? AND owner_token = ?
                    """,
                    (self._mount_id, scope, clean_key, owner_token),
                )

            try:
                self._db.run_write(_release)
            except Exception:
                pass

    def acquire(
        self,
        resource: ObjRef,
        *,
        holder: str,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
        expected_epoch: int | None = None,
        expected_token: int | None = None,
        scope_id: ScopeId | None = None,
    ) -> LeaseRecord:
        self._validate_resource(resource)
        clean_holder = str(holder or "").strip()
        if not clean_holder:
            raise ValueError("Lease holder must be a non-empty string")
        if isinstance(ttl_s, bool) or int(ttl_s) <= 0:
            raise ValueError(f"Lease ttl_s must be a positive integer, got {ttl_s!r}")
        ttl_val = int(ttl_s)
        clean_scope = validate_scope_id(scope_id if scope_id is not None else self._store._default_scope)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> LeaseRecord:
            now_s = self._server_now_epoch(conn)
            existing = self._fetch_lease_row(conn, resource.logical_key)

            if expected_token is not None:
                if existing is None:
                    raise LeaseConflictError(
                        f"Lease {resource.uri} missing; expected_token={expected_token}",
                        code="deny_missing_lease",
                    )
                if int(existing["fencing_token"]) != int(expected_token):
                    raise LeaseConflictError(
                        f"Lease {resource.uri} token mismatch: expected {expected_token}, "
                        f"found {existing['fencing_token']}",
                        code="deny_stale_fencing_token",
                    )

            if existing is not None:
                prev_status = str(existing["status"])
                prev_expires = int(existing["expires_at_epoch"])
                prev_token = int(existing["fencing_token"])
                prev_epoch = int(existing["claim_epoch"]) if existing["claim_epoch"] is not None else None
                is_currently_active = not self._is_lease_expired(prev_status, prev_expires, now_s)
                if is_currently_active:
                    if (
                        expected_token is None
                        or int(expected_token) != prev_token
                        or str(existing["holder"]) != clean_holder
                    ):
                        raise LeaseConflictError(
                            f"Resource {resource.uri} is actively leased by {existing['holder']!r} "
                            f"(token={prev_token}, expires_at_epoch={prev_expires})",
                            code="lease_conflict",
                            details={"holder": str(existing["holder"]), "fencing_token": prev_token},
                        )
                if expected_epoch is not None and prev_epoch is not None and int(expected_epoch) < prev_epoch:
                    raise LeaseConflictError(
                        f"Lease {resource.uri} claim_epoch regression: expected {expected_epoch} < {prev_epoch}",
                        code="deny_epoch_regression",
                    )
                next_token = prev_token + 1
                next_epoch = int(expected_epoch) if expected_epoch is not None else (
                    prev_epoch if prev_epoch is not None else 1
                )
            else:
                next_token = 1
                next_epoch = int(expected_epoch) if expected_epoch is not None else 1

            expires_at = now_s + ttl_val
            lease_id = f"lease-{uuid.uuid4().hex[:16]}"
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO cns_leases (
                        mount_id, resource_id, scope_id, holder, fencing_token,
                        claim_epoch, lease_ttl_s, expires_at_epoch, status, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
                    """,
                    (
                        self._mount_id,
                        resource.logical_key,
                        clean_scope,
                        clean_holder,
                        next_token,
                        next_epoch,
                        ttl_val,
                        expires_at,
                        now_iso,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO cns_lease_meta (
                        mount_id, resource_id, acquired_at_epoch, renewed_at_epoch,
                        revoked_by, revoke_reason, lease_id
                    ) VALUES (?, ?, ?, ?, NULL, NULL, ?)
                    """,
                    (self._mount_id, resource.logical_key, now_s, now_s, lease_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE cns_leases
                    SET scope_id = ?, holder = ?, fencing_token = ?, claim_epoch = ?,
                        lease_ttl_s = ?, expires_at_epoch = ?, status = 'active', updated_at = ?
                    WHERE mount_id = ? AND resource_id = ?
                    """,
                    (
                        clean_scope,
                        clean_holder,
                        next_token,
                        next_epoch,
                        ttl_val,
                        expires_at,
                        now_iso,
                        self._mount_id,
                        resource.logical_key,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO cns_lease_meta (
                        mount_id, resource_id, acquired_at_epoch, renewed_at_epoch,
                        revoked_by, revoke_reason, lease_id
                    ) VALUES (?, ?, ?, ?, NULL, NULL, ?)
                    ON CONFLICT(mount_id, resource_id) DO UPDATE SET
                        acquired_at_epoch = excluded.acquired_at_epoch,
                        renewed_at_epoch = excluded.renewed_at_epoch,
                        revoked_by = NULL,
                        revoke_reason = NULL,
                        lease_id = excluded.lease_id
                    """,
                    (self._mount_id, resource.logical_key, now_s, now_s, lease_id),
                )

            row = self._fetch_lease_row(conn, resource.logical_key)
            assert row is not None
            return self._row_to_record(resource, row, server_now=now_s)

        return self._db.run_write(_tx)

    def renew(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
    ) -> LeaseRecord:
        self._validate_resource(resource)
        clean_holder = str(holder or "").strip()
        if isinstance(ttl_s, bool) or int(ttl_s) <= 0:
            raise ValueError(f"Lease ttl_s must be a positive integer, got {ttl_s!r}")
        ttl_val = int(ttl_s)
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> LeaseRecord:
            now_s = self._server_now_epoch(conn)
            row = self._fetch_lease_row(conn, resource.logical_key)
            if row is None:
                raise LeaseConflictError(f"Lease {resource.uri} does not exist", code="deny_missing_lease")
            cur_status = str(row["status"])
            cur_expires = int(row["expires_at_epoch"])
            cur_holder = str(row["holder"])
            cur_token = int(row["fencing_token"])
            verdict = evaluate_multi_mount_lease_gate(
                is_revoke_op=False,
                actor_is_human=False,
                mount_order_monotonic=True,
                lease_exists=True,
                lease_revoked=(cur_status == "revoked"),
                lease_expired=self._is_lease_expired(cur_status, cur_expires, now_s),
                holder_matches=(cur_holder == clean_holder),
                fencing_token_current=(cur_token == int(fencing_token)),
            )
            if verdict != "allow_write":
                raise LeaseConflictError(
                    f"Cannot renew lease {resource.uri}: {verdict}",
                    code=verdict,
                )
            new_expires = now_s + ttl_val
            conn.execute(
                """
                UPDATE cns_leases
                SET lease_ttl_s = ?, expires_at_epoch = ?, updated_at = ?
                WHERE mount_id = ? AND resource_id = ? AND fencing_token = ? AND status = 'active'
                """,
                (ttl_val, new_expires, now_iso, self._mount_id, resource.logical_key, int(fencing_token)),
            )
            conn.execute(
                """
                UPDATE cns_lease_meta
                SET renewed_at_epoch = ?
                WHERE mount_id = ? AND resource_id = ?
                """,
                (now_s, self._mount_id, resource.logical_key),
            )
            updated = self._fetch_lease_row(conn, resource.logical_key)
            assert updated is not None
            return self._row_to_record(resource, updated, server_now=now_s)

        return self._db.run_write(_tx)

    def release(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
    ) -> LeaseRecord:
        self._validate_resource(resource)
        clean_holder = str(holder or "").strip()
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> LeaseRecord:
            now_s = self._server_now_epoch(conn)
            row = self._fetch_lease_row(conn, resource.logical_key)
            if row is None:
                raise LeaseConflictError(f"Lease {resource.uri} does not exist", code="deny_missing_lease")
            if str(row["status"]) == "revoked":
                raise LeaseConflictError(
                    f"Cannot release lease {resource.uri}: lease is revoked",
                    code="deny_lease_revoked",
                )
            if str(row["holder"]) != clean_holder:
                raise LeaseConflictError(
                    f"Cannot release lease {resource.uri}: holder mismatch",
                    code="deny_holder_mismatch",
                )
            if int(row["fencing_token"]) != int(fencing_token):
                raise LeaseConflictError(
                    f"Cannot release lease {resource.uri}: stale fencing token",
                    code="deny_stale_fencing_token",
                )
            conn.execute(
                """
                UPDATE cns_leases
                SET status = 'released', expires_at_epoch = ?, updated_at = ?
                WHERE mount_id = ? AND resource_id = ? AND fencing_token = ?
                """,
                (now_s, now_iso, self._mount_id, resource.logical_key, int(fencing_token)),
            )
            updated = self._fetch_lease_row(conn, resource.logical_key)
            assert updated is not None
            return self._row_to_record(resource, updated, server_now=now_s)

        return self._db.run_write(_tx)

    def inspect(self, resource: ObjRef) -> LeaseRecord | None:
        self._validate_resource(resource)

        def _query(conn: sqlite3.Connection) -> LeaseRecord | None:
            now_s = self._server_now_epoch(conn)
            row = self._fetch_lease_row(conn, resource.logical_key)
            if row is None:
                return None
            return self._row_to_record(resource, row, server_now=now_s)

        return self._db.run_read(_query)

    def revoke(
        self,
        resource: ObjRef,
        *,
        actor: str,
        actor_kind: str,
        reason: str,
    ) -> LeaseRecord:
        self._validate_resource(resource)
        clean_actor = str(actor or "").strip()
        clean_kind = str(actor_kind or "").strip().lower()
        clean_reason = str(reason or "").strip()
        if clean_kind != "human":
            raise LeasePermissionError(
                f"Lease revoke requires actor_kind='human', got {actor_kind!r}",
                code="deny_non_human_revoke",
            )
        if not clean_actor:
            raise LeasePermissionError("Lease revoke requires a non-empty human actor", code="deny_non_human_revoke")
        if not clean_reason:
            raise LeaseError("Lease revoke requires a non-empty reason", code="deny_missing_reason")
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> LeaseRecord:
            now_s = self._server_now_epoch(conn)
            row = self._fetch_lease_row(conn, resource.logical_key)
            if row is None:
                raise LeaseError(
                    f"Lease {resource.uri} does not exist",
                    code="deny_missing_lease",
                )
            next_token = int(row["fencing_token"]) + 1
            conn.execute(
                """
                UPDATE cns_leases
                SET fencing_token = ?, status = 'revoked', expires_at_epoch = ?, updated_at = ?
                WHERE mount_id = ? AND resource_id = ?
                """,
                (next_token, now_s, now_iso, self._mount_id, resource.logical_key),
            )
            conn.execute(
                """
                INSERT INTO cns_lease_meta (
                    mount_id, resource_id, acquired_at_epoch, renewed_at_epoch,
                    revoked_by, revoke_reason, lease_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mount_id, resource_id) DO UPDATE SET
                    revoked_by = excluded.revoked_by,
                    revoke_reason = excluded.revoke_reason
                """,
                (
                    self._mount_id,
                    resource.logical_key,
                    int(row["acquired_at_epoch"] or now_s),
                    now_s,
                    clean_actor,
                    clean_reason,
                    str(row["lease_id"] or f"lease-{uuid.uuid4().hex[:16]}"),
                ),
            )
            updated = self._fetch_lease_row(conn, resource.logical_key)
            assert updated is not None
            return self._row_to_record(resource, updated, server_now=now_s)

        return self._db.run_write(_tx)

    def fence_check(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        claim_epoch: int | None = None,
    ) -> FenceVerdict:
        self._validate_resource(resource)
        clean_holder = str(holder or "").strip()

        def _query(conn: sqlite3.Connection) -> FenceVerdict:
            now_s = self._server_now_epoch(conn)
            row = self._fetch_lease_row(conn, resource.logical_key)
            if row is None:
                return FenceVerdict(
                    allowed=False,
                    code="deny_missing_lease",
                    reason=f"No lease exists for {resource.uri}",
                    resource=resource,
                    holder=clean_holder,
                    fencing_token=int(fencing_token),
                    current_token=None,
                    claim_epoch=claim_epoch,
                    lease=None,
                )
            rec = self._row_to_record(resource, row, server_now=now_s)
            raw_status = str(row["status"])
            is_revoked = raw_status == "revoked"
            is_expired = self._is_lease_expired(raw_status, int(row["expires_at_epoch"]), now_s)
            verdict = evaluate_multi_mount_lease_gate(
                is_revoke_op=False,
                actor_is_human=False,
                mount_order_monotonic=True,
                lease_exists=True,
                lease_revoked=is_revoked,
                lease_expired=is_expired,
                holder_matches=(rec.holder == clean_holder),
                fencing_token_current=(rec.fencing_token == int(fencing_token)),
            )
            if verdict != "allow_write":
                return FenceVerdict(
                    allowed=False,
                    code=verdict,
                    reason=f"Lease fence rejected for {resource.uri}: {verdict}",
                    resource=resource,
                    holder=clean_holder,
                    fencing_token=int(fencing_token),
                    current_token=rec.fencing_token,
                    claim_epoch=rec.claim_epoch,
                    lease=rec,
                )
            if claim_epoch is not None and rec.claim_epoch is not None and int(claim_epoch) != rec.claim_epoch:
                return FenceVerdict(
                    allowed=False,
                    code="deny_epoch_mismatch",
                    reason=f"claim_epoch mismatch for {resource.uri}: expected {rec.claim_epoch}, got {claim_epoch}",
                    resource=resource,
                    holder=clean_holder,
                    fencing_token=int(fencing_token),
                    current_token=rec.fencing_token,
                    claim_epoch=rec.claim_epoch,
                    lease=rec,
                )
            return FenceVerdict(
                allowed=True,
                code="allow_write",
                reason="Active lease matches holder, fencing token, and epoch",
                resource=resource,
                holder=clean_holder,
                fencing_token=int(fencing_token),
                current_token=rec.fencing_token,
                claim_epoch=rec.claim_epoch,
                lease=rec,
            )

        return self._db.run_read(_query)


class SqliteLocalSnapshotProvider:
    """``SnapshotProvider`` backed by immutable ``pre_claim_snapshots`` rows in ``state.sqlite``."""

    def __init__(self, store: SqliteLocalStore) -> None:
        self._store = store
        self._mount_id = store.mount_id
        self._db = store._state_db
        self._state_applier: Callable[[dict[str, Any]], None] | None = None

    def set_state_applier(self, applier: Callable[[dict[str, Any]], None]) -> None:
        self._state_applier = applier

    def stamp_pre_claim(
        self,
        card_uid: str,
        *,
        claim_epoch: int,
        epic_id: str = "",
        card_id: str = "",
        worktree_path: Path | str | None = None,
        target_rev: str = "HEAD",
        state_payload: Mapping[str, Any] | None = None,
    ) -> SnapshotRecord:
        del worktree_path
        clean_uid = str(card_uid or "").strip()
        if not clean_uid:
            raise ValueError("card_uid must be a non-empty string")
        ep = int(claim_epoch)
        if ep < 1:
            raise ValueError(f"claim_epoch must be >= 1, got {claim_epoch!r}")
        blob_dict = dict(state_payload or {})
        blob_bytes = _canonical_json_bytes(blob_dict)
        content_sha = f"sha256:{_sha256_hex(blob_bytes)}"
        now_iso = _utc_now_iso()

        def _tx(conn: sqlite3.Connection) -> SnapshotRecord:
            max_row = conn.execute(
                "SELECT COALESCE(MAX(rev_seq), 0) AS max_rev FROM revision_ledger WHERE mount_id = ?",
                (self._mount_id,),
            ).fetchone()
            rev_tok = (
                str(target_rev)
                if target_rev and target_rev != "HEAD" and ":" not in str(target_rev)
                else _format_rev_token(int(max_row["max_rev"]))
            )
            envelope = {
                "card_uid": clean_uid,
                "epic_id": epic_id,
                "card_id": card_id,
                "claim_epoch": ep,
                "revision_token": rev_tok,
                "state_blob": blob_dict,
            }
            content_sha = f"sha256:{_sha256_hex(_canonical_json_bytes(envelope))}"
            envelope_json = json.dumps(envelope, sort_keys=True, separators=(",", ":"), default=str)
            try:
                conn.execute(
                    """
                    INSERT INTO pre_claim_snapshots (
                        mount_id, card_uid, claim_epoch, state_blob_json, content_sha256, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (self._mount_id, clean_uid, ep, envelope_json, content_sha, now_iso),
                )
            except sqlite3.IntegrityError as exc:
                raise VersionConflictError(
                    f"Immutable pre_claim_snapshot already exists for ({self._mount_id}, {clean_uid}, epoch={ep})"
                ) from exc
            return SnapshotRecord(
                snapshot_id=f"{clean_uid}:epoch_{ep}",
                card_uid=clean_uid,
                claim_epoch=ep,
                revision_token=rev_tok,
                content_sha256=content_sha,
                created_at_epoch=_parse_iso_epoch(now_iso),
                ref_name=f"sqlite://{self._mount_id}/snapshots/{clean_uid}/epoch_{ep}",
                backend=SQLITE_LOCAL_BACKEND,
                mount=self._mount_id,
                secret_safe_manifest={"field_count": len(blob_dict)},
            )

        return self._db.run_write(_tx)

    def _row_to_snapshot(self, row: sqlite3.Row) -> tuple[SnapshotRecord, dict[str, Any]]:
        envelope = json.loads(str(row["state_blob_json"]))
        state_blob = dict(envelope.get("state_blob") or {})
        ep = int(row["claim_epoch"])
        uid = str(row["card_uid"])
        rev_tok = str(envelope.get("revision_token") or _format_rev_token(ep))
        rec = SnapshotRecord(
            snapshot_id=f"{uid}:epoch_{ep}",
            card_uid=uid,
            claim_epoch=ep,
            revision_token=rev_tok,
            content_sha256=str(row["content_sha256"]),
            created_at_epoch=_parse_iso_epoch(row["created_at"]),
            ref_name=f"sqlite://{self._mount_id}/snapshots/{uid}/epoch_{ep}",
            backend=SQLITE_LOCAL_BACKEND,
            mount=self._mount_id,
            secret_safe_manifest={"field_count": len(state_blob)},
        )
        return rec, state_blob

    def resolve_snapshot(
        self,
        card_uid: str,
        *,
        claim_epoch: int | None = None,
        epic_id: str = "",
        card_id: str = "",
    ) -> SnapshotRecord | None:
        del epic_id, card_id
        clean_uid = str(card_uid or "").strip()

        def _query(conn: sqlite3.Connection) -> sqlite3.Row | None:
            if claim_epoch is not None:
                return conn.execute(
                    """
                    SELECT * FROM pre_claim_snapshots
                    WHERE mount_id = ? AND card_uid = ? AND claim_epoch = ?
                    """,
                    (self._mount_id, clean_uid, int(claim_epoch)),
                ).fetchone()
            return conn.execute(
                """
                SELECT * FROM pre_claim_snapshots
                WHERE mount_id = ? AND card_uid = ?
                ORDER BY claim_epoch DESC
                LIMIT 1
                """,
                (self._mount_id, clean_uid),
            ).fetchone()

        row = self._db.run_read(_query)
        if row is None:
            return None
        rec, _ = self._row_to_snapshot(row)
        return rec

    def diff_since_snapshot(
        self,
        snapshot: SnapshotRecord,
        *,
        current_state: Mapping[str, Any] | None = None,
        worktree_path: Path | str | None = None,
    ) -> SnapshotDiffStat:
        del worktree_path

        def _query(conn: sqlite3.Connection) -> sqlite3.Row | None:
            return conn.execute(
                """
                SELECT * FROM pre_claim_snapshots
                WHERE mount_id = ? AND card_uid = ? AND claim_epoch = ?
                """,
                (self._mount_id, snapshot.card_uid, int(snapshot.claim_epoch)),
            ).fetchone()

        row = self._db.run_read(_query)
        if row is None:
            before: dict[str, Any] = {}
        else:
            _, before = self._row_to_snapshot(row)
        after = dict(current_state or {})
        return _compute_mapping_diffstat(before, after)

    def restore_snapshot(
        self,
        snapshot: SnapshotRecord,
        *,
        worktree_path: Path | str | None = None,
        gate_decision: str = "allow_rewind_archived",
        allow_primary_reset: bool = False,
        preserve_negative_memory: bool = True,
        negative_memory_entry: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        del worktree_path, allow_primary_reset
        if gate_decision not in ("allow_rewind_clean", "allow_rewind_archived"):
            return {
                "ok": False,
                "reset": False,
                "decision": gate_decision,
                "error": f"Rewind blocked by gate decision: {gate_decision}",
            }

        def _query(conn: sqlite3.Connection) -> sqlite3.Row | None:
            return conn.execute(
                """
                SELECT * FROM pre_claim_snapshots
                WHERE mount_id = ? AND card_uid = ? AND claim_epoch = ?
                """,
                (self._mount_id, snapshot.card_uid, int(snapshot.claim_epoch)),
            ).fetchone()

        row = self._db.run_read(_query)
        if row is None:
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_missing_checkpoint_ref",
                "error": f"Snapshot {snapshot.snapshot_id} not found",
            }
        rec, state_blob = self._row_to_snapshot(row)
        raw_envelope = json.loads(str(row["state_blob_json"]))
        env_sha = f"sha256:{_sha256_hex(_canonical_json_bytes(raw_envelope))}"
        blob_sha = f"sha256:{_sha256_hex(_canonical_json_bytes(state_blob))}"
        # Accept either full envelope hash (new snapshots) or legacy state_blob-only hash
        # while verifying caller-supplied snapshot.content_sha256 when provided.
        if rec.content_sha256 not in (env_sha, blob_sha):
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_corrupt_snapshot",
                "error": f"Snapshot {snapshot.snapshot_id} checksum mismatch",
            }
        if snapshot.content_sha256 and str(snapshot.content_sha256) != rec.content_sha256:
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_corrupt_snapshot",
                "error": f"Snapshot {snapshot.snapshot_id} content_sha256 mismatch with caller record",
            }
        if (
            str(raw_envelope.get("card_uid") or "") != rec.card_uid
            or int(raw_envelope.get("claim_epoch") or -1) != rec.claim_epoch
        ):
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_corrupt_snapshot",
                "error": f"Snapshot {snapshot.snapshot_id} identity metadata mismatch",
            }
        actual_sha = rec.content_sha256

        neg_mem_uri: str | None = None
        if preserve_negative_memory and negative_memory_entry is not None:
            safe_uid = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in snapshot.card_uid)
            nm_ref = ObjRef(
                backend=SQLITE_LOCAL_BACKEND,
                mount=self._mount_id,
                logical_key=f"{NON_GIT_NEGATIVE_MEMORY_PREFIX}/{safe_uid}/epoch_{snapshot.claim_epoch}.json",
            )
            nm_payload = {
                "version": 1,
                "card_uid": snapshot.card_uid,
                "claim_epoch": snapshot.claim_epoch,
                "recorded_at_epoch": time.time(),
                "summary": dict(negative_memory_entry),
            }
            self._store.write_cas(
                nm_ref,
                json.dumps(nm_payload, sort_keys=True, indent=2),
                expected_version=UNCONDITIONAL,
                scope_id=SCOPE_LOCAL_PRIVATE,
                mode=0o600,
                actor="rewind",
            )
            neg_mem_uri = nm_ref.uri

        restored_ref: str | None = None
        target_key = state_blob.get("logical_key")
        if isinstance(target_key, str) and target_key.strip() and "content" in state_blob:
            t_ref = ObjRef(
                backend=SQLITE_LOCAL_BACKEND,
                mount=self._mount_id,
                logical_key=target_key.strip(),
            )
            snap_scope = validate_scope_id(state_blob.get("scope_id") or self._store._default_scope)

            def _cur_scope(conn: sqlite3.Connection) -> str | None:
                r = conn.execute(
                    "SELECT scope_id FROM artifacts WHERE mount_id = ? AND logical_key = ?",
                    (self._mount_id, target_key.strip()),
                ).fetchone()
                return str(r["scope_id"]) if r is not None else None

            existing_scope = self._db.run_read(_cur_scope)
            if existing_scope is not None:
                # Monotonic scope floor: never downgrade current artifact scope on restore.
                if existing_scope.startswith(("mount:", "tenant:", "stream:")):
                    t_scope = existing_scope
                elif existing_scope == SCOPE_LOCAL_PRIVATE or snap_scope == SCOPE_LOCAL_PRIVATE:
                    t_scope = SCOPE_LOCAL_PRIVATE
                elif existing_scope == SCOPE_REPO_PRIVATE or snap_scope == SCOPE_REPO_PRIVATE:
                    t_scope = SCOPE_REPO_PRIVATE
                else:
                    t_scope = snap_scope
            else:
                t_scope = snap_scope
            self._store.write_cas(
                t_ref,
                state_blob["content"],
                expected_version=UNCONDITIONAL,
                scope_id=t_scope,
                actor="rewind",
            )
            restored_ref = t_ref.uri

        if self._state_applier is not None:
            self._state_applier(state_blob)

        return {
            "ok": True,
            "reset": True,
            "decision": gate_decision,
            "snapshot_id": rec.snapshot_id,
            "revision_token": rec.revision_token,
            "content_sha256": actual_sha,
            "state_blob": state_blob,
            "restored_ref": restored_ref,
            "negative_memory_ref": neg_mem_uri,
        }


class SqliteLocalChangeSetProvider:
    """``ChangeSetProvider`` backed by ``revision_ledger`` in ``state.sqlite``.

    Emits colon-free monotonic revision tokens ``rev-<n>`` (``rev-0`` when empty).
    """

    def __init__(self, store: SqliteLocalStore) -> None:
        self._store = store
        self._mount_id = store.mount_id
        self._db = store._state_db

    def is_available(self) -> bool:
        return True

    def _max_rev_seq(self, conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT COALESCE(MAX(rev_seq), 0) AS max_rev FROM revision_ledger WHERE mount_id = ?",
            (self._mount_id,),
        ).fetchone()
        return int(row["max_rev"])

    def _resolve_seq(self, conn: sqlite3.Connection, rev_ref: str) -> int | None:
        clean = str(rev_ref or "").strip()
        max_seq = self._max_rev_seq(conn)
        if clean == "HEAD":
            return max_seq
        seq = _parse_rev_token(clean)
        if seq is None or seq > max_seq:
            return None
        return seq

    def resolve_base_revision(self, base_ref: str, head_ref: str = "HEAD") -> str:
        del head_ref

        def _query(conn: sqlite3.Connection) -> str:
            seq = self._resolve_seq(conn, base_ref)
            if seq is None:
                raise StorageError(f"Revision {base_ref!r} not found in sqlite_local revision_ledger")
            return _format_rev_token(seq)

        return self._db.run_read(_query)

    def _blob_at_seq(self, conn: sqlite3.Connection, seq: int, logical_key: str) -> bytes | None:
        row = conn.execute(
            """
            SELECT content, is_deleted
            FROM revision_blobs
            WHERE mount_id = ? AND logical_key = ? AND rev_seq <= ?
            ORDER BY rev_seq DESC
            LIMIT 1
            """,
            (self._mount_id, logical_key, int(seq)),
        ).fetchone()
        if row is None or int(row["is_deleted"]) != 0:
            return None
        return bytes(row["content"])

    def changed_refs(self, base_ref: str, head_ref: str = "HEAD") -> list[ObjRef]:
        def _query(conn: sqlite3.Connection) -> list[ObjRef]:
            base_seq = self._resolve_seq(conn, base_ref)
            head_seq = self._resolve_seq(conn, head_ref)
            if base_seq is None or head_seq is None or head_seq <= base_seq:
                return []
            rows = conn.execute(
                """
                SELECT DISTINCT logical_key
                FROM revision_ledger
                WHERE mount_id = ? AND rev_seq > ? AND rev_seq <= ?
                ORDER BY logical_key ASC
                """,
                (self._mount_id, base_seq, head_seq),
            ).fetchall()
            return [
                ObjRef(backend=SQLITE_LOCAL_BACKEND, mount=self._mount_id, logical_key=str(r["logical_key"]))
                for r in rows
            ]

        return self._db.run_read(_query)

    def diff_line_count(self, base_ref: str | None, head_ref: str = "HEAD") -> int | None:
        def _query(conn: sqlite3.Connection) -> int | None:
            head_seq = self._resolve_seq(conn, head_ref)
            if head_seq is None:
                return None
            if base_ref is None:
                base_seq = 0
            else:
                base_seq = self._resolve_seq(conn, base_ref)
                if base_seq is None:
                    return None
            if head_seq < base_seq:
                return None
            if head_seq == base_seq:
                return 0
            rows = conn.execute(
                """
                SELECT DISTINCT logical_key
                FROM revision_ledger
                WHERE mount_id = ? AND rev_seq > ? AND rev_seq <= ?
                """,
                (self._mount_id, base_seq, head_seq),
            ).fetchall()
            total = 0
            for r in rows:
                lkey = str(r["logical_key"])
                old_b = self._blob_at_seq(conn, base_seq, lkey)
                new_b = self._blob_at_seq(conn, head_seq, lkey)
                old_lines = old_b.decode("utf-8", errors="replace").splitlines() if old_b is not None else []
                new_lines = new_b.decode("utf-8", errors="replace").splitlines() if new_b is not None else []
                # Count added/removed/changed lines conservatively without leaking content.
                prefix_len = 0
                min_len = min(len(old_lines), len(new_lines))
                while prefix_len < min_len and old_lines[prefix_len] == new_lines[prefix_len]:
                    prefix_len += 1
                suffix_len = 0
                while (
                    suffix_len < (min_len - prefix_len)
                    and old_lines[len(old_lines) - 1 - suffix_len]
                    == new_lines[len(new_lines) - 1 - suffix_len]
                ):
                    suffix_len += 1
                total += (len(old_lines) - prefix_len - suffix_len) + (len(new_lines) - prefix_len - suffix_len)
            return total

        return self._db.run_read(_query)

    def read_blob(self, revision: str, ref: ObjRef) -> bytes | None:
        self._store._validate_ref(ref)

        def _query(conn: sqlite3.Connection) -> bytes | None:
            seq = self._resolve_seq(conn, revision)
            if seq is None:
                return None
            return self._blob_at_seq(conn, seq, ref.logical_key)

        return self._db.run_read(_query)

    def is_ancestor(self, ancestor_rev: str, descendant_rev: str) -> bool:
        def _query(conn: sqlite3.Connection) -> bool:
            anc = self._resolve_seq(conn, ancestor_rev)
            desc = self._resolve_seq(conn, descendant_rev)
            if anc is None or desc is None:
                return False
            return anc <= desc

        return self._db.run_read(_query)

    def compute_owned_digest(
        self,
        owns_refs: Sequence[ObjRef | ScopedRefPattern | str],
        *,
        revision: str | None = None,
        case_insensitive: bool = False,
    ) -> str | None:
        norm_owns = normalize_owns_refs(
            owns_refs,
            default_backend=SQLITE_LOCAL_BACKEND,
            default_mount=self._mount_id,
        )
        scoped_owns = [
            pat for pat in norm_owns if (pat.backend, pat.mount) == (SQLITE_LOCAL_BACKEND, self._mount_id)
        ]
        if not scoped_owns:
            return "sha256:empty"
        target_rev = revision if revision is not None else "HEAD"

        def _query(conn: sqlite3.Connection) -> str | None:
            seq = self._resolve_seq(conn, target_rev)
            if seq is None:
                return None
            key_rows = conn.execute(
                """
                SELECT DISTINCT logical_key
                FROM revision_ledger
                WHERE mount_id = ? AND rev_seq <= ?
                ORDER BY logical_key ASC
                """,
                (self._mount_id, seq),
            ).fetchall()
            matched: list[tuple[str, bytes]] = []
            for r in key_rows:
                lkey = str(r["logical_key"])
                cand = _coerce_ref_or_pattern(SQLITE_LOCAL_BACKEND, self._mount_id, lkey)
                if any(pattern_matches_ref(cand, pat, case_insensitive=case_insensitive) for pat in scoped_owns):
                    data = self._blob_at_seq(conn, seq, lkey)
                    if data is not None:
                        matched.append((lkey, data))
            if not matched:
                return "sha256:empty"
            h = hashlib.sha256()
            for lkey, data in sorted(matched, key=lambda item: item[0]):
                h.update(lkey.encode("utf-8"))
                h.update(b"\x00")
                h.update(data)
                h.update(b"\x00")
            return f"sha256:{h.hexdigest()}"

        return self._db.run_read(_query)

    def load_base_policy(self, base_rev: str) -> tuple[dict[str, Any] | None, str | None]:
        def _query(conn: sqlite3.Connection) -> tuple[dict[str, Any] | None, str | None]:
            seq = self._resolve_seq(conn, base_rev)
            if seq is None:
                return None, None
            for candidate in ("cns/cns_repo_config.json", "cns_repo_config.json"):
                blob = self._blob_at_seq(conn, seq, candidate)
                if blob is not None:
                    try:
                        parsed = json.loads(blob.decode("utf-8"))
                        if isinstance(parsed, dict):
                            return parsed, f"{_format_rev_token(seq)}:{candidate}"
                    except (ValueError, UnicodeDecodeError):
                        pass
            for candidate in (
                "cns/cns_repo_config.yaml",
                "cns/cns_repo_config.yml",
                "framework/cns_repo_config.yaml",
                "cns_repo_config.yaml",
                "cns_repo_config.yml",
            ):
                blob = self._blob_at_seq(conn, seq, candidate)
                if blob is not None:
                    try:
                        import yaml  # type: ignore[import-untyped]
                        parsed = yaml.safe_load(blob.decode("utf-8"))
                        if isinstance(parsed, dict):
                            return parsed, f"{_format_rev_token(seq)}:{candidate}"
                    except Exception:
                        pass
            return None, None

        return self._db.run_read(_query)

    def blast_radius(self, base_ref: str, head_ref: str = "HEAD") -> int | None:
        return self.diff_line_count(base_ref, head_ref)


__all__ = [
    "BOARD_DB_NAME",
    "DEFAULT_CLOCK_SKEW_MARGIN_S",
    "DEFAULT_MUTEX_TTL_S",
    "LEASES_DB_NAME",
    "SQLITE_BUSY_TIMEOUT_MS",
    "SQLITE_LOCAL_BACKEND",
    "SQLITE_MAX_RETRY_ATTEMPTS",
    "STATE_DB_NAME",
    "SqliteLocalChangeSetProvider",
    "SqliteLocalLeaseProvider",
    "SqliteLocalSnapshotProvider",
    "SqliteLocalStore",
]
