"""Per-Scope Isolated SQLite FTS5 Recall Shards & OpaqueShardStore SPI (EPIC_055_SUB S3-02).

Pure Python standard-library module (zero third-party dependencies; zero
import-time overhead on default ``git_plain`` CLI startup — never imported
outside explicit recall-shard calls).

Provides:
  1. Runtime-checkable :class:`OpaqueShardStore` protocol with
     :class:`InMemoryOpaqueShardStore` and :class:`ArtifactStoreProvider`-backed
     :class:`StoreBackedOpaqueShardStore` (using ``read_blob`` / ``write_blob``
     with zero plaintext disk index writes).
  2. Runtime-checkable :class:`RecallShardProvider` protocol and
     :class:`SqliteRecallShardProvider` maintaining one strictly isolated
     SQLite shard per :data:`ScopeId`:
     - Hardened disk mode: ``.cns-local/recall_shards/<scope_hash>.sqlite``
       (``0o700`` dir, ``0o600`` file and ``-wal``/``-shm`` sidecars, lexical
       symlink-chain rejection + ``O_NOFOLLOW``, ``enable_load_extension(False)``,
       ``PRAGMA journal_mode=WAL; busy_timeout=5000``).
     - Ephemeral ``:memory:`` mode and opaque blob persistence mode (forced
       automatically whenever ``allow_plaintext_disk_index=False``).
  3. Dual Python 3.10+ serialization codecs:
     - Python 3.11+ binary fast path (:func:`serialize_shard_binary` /
       :func:`deserialize_shard_binary` using ``Connection.serialize()`` /
       ``deserialize()``).
     - Python 3.10 canonical ``gzip`` row-bundle fallback
       (:func:`serialize_shard_gzip_bundle` /
       :func:`deserialize_shard_gzip_bundle`, never raw ``iterdump()``) with
       lazy FTS5 population (:func:`ensure_fts_docs_ready` /
       :func:`ensure_card_fts_ready`) triggered only on non-empty full-text
       queries so structured ``find`` stays fast.
  4. Strict query isolation, scope-invariant RRF fusion
     (:func:`query_visible_shards`, :func:`search_cards_visible_shards`), and
     visible-only ``epic_index`` aggregation (:func:`aggregate_epic_index`).
"""

from __future__ import annotations

import base64
import errno
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from typing import (
    Any,
    Iterable,
    Literal,
    Mapping,
    Protocol,
    Sequence,
    runtime_checkable,
)

if __package__:
    from .cns_storage import (
        ArtifactNotFoundError,
        ArtifactStoreProvider,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        DEFAULT_SCOPE_LATTICE,
        ObjRef,
        PathEscapeError,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        ScopeId,
        ScopeLattice,
        ScopeViolationError,
        StorageError,
        UNCONDITIONAL,
        ViewerContext,
        _check_confined_lexical_path,
        unwrap_readable,
        validate_scope_id,
    )
else:  # pragma: no cover - direct framework/ import path
    from cns_storage import (  # type: ignore[no-redef]
        ArtifactNotFoundError,
        ArtifactStoreProvider,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        DEFAULT_SCOPE_LATTICE,
        ObjRef,
        PathEscapeError,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        ScopeId,
        ScopeLattice,
        ScopeViolationError,
        StorageError,
        UNCONDITIONAL,
        ViewerContext,
        _check_confined_lexical_path,
        unwrap_readable,
        validate_scope_id,
    )


SHARD_SCHEMA_VERSION: str = "1"
DEFAULT_RRF_K: int = 60
MAX_QUERY_TOKENS: int = 12
SQLITE_BUSY_TIMEOUT_MS: int = 5000
SHARDS_REL_DIR: str = ".cns-local/recall_shards"
DEFAULT_OPAQUE_PREFIX: str = ".cns-local/opaque_recall_shards"
MAX_BUNDLE_UNCOMPRESSED_BYTES: int = 256 * 1024 * 1024

CODEC_BINARY: str = "binary"
CODEC_GZIP_BUNDLE: str = "gzip_bundle"
BINARY_MAGIC: bytes = b"CNSSHRD\x01BIN\x00"
GZIP_BUNDLE_MAGIC: bytes = b"CNSSHRD\x01GZB\x00"
_PURGED_TOMBSTONE: bytes = b"CNSSHRD\x00PURGED\x00"
_BYTES_TAG_KEY: str = "__cns_bytes_b64__"
_BUNDLE_FORMAT_TAG: str = "cns_shard_gzip_bundle"
_BUNDLE_FORMAT_VERSION: int = 1

ShardMode = Literal["disk", "memory", "opaque"]
ShardCodec = Literal["auto", "binary", "gzip_bundle"]

SHARD_ROW_TABLES: tuple[str, ...] = (
    "docs",
    "doc_meta",
    "doc_chunks",
    "doc_vectors",
    "card_index",
    "epic_index",
    "shard_edges",
    "edge_reinforcement",
    "recall_recent_exposures",
    "consumed_exposures",
    "shard_meta",
)
SHARD_FTS_TABLES: tuple[str, ...] = ("fts_docs", "card_fts")

_SHARD_TABLE_ORDER_BY: Mapping[str, str] = {
    "docs": "doc_id",
    "doc_meta": "doc_id",
    "doc_chunks": "doc_id, chunk_idx",
    "doc_vectors": "doc_id, model",
    "card_index": "rid",
    "epic_index": "epic_dir",
    "shard_edges": "src_id, dst_id, rel",
    "edge_reinforcement": "src_id, dst_id, rel",
    "recall_recent_exposures": "target_doc_id, src_id, dst_id, rel",
    "consumed_exposures": "target_doc_id, src_id, dst_id, rel, source_scope",
    "shard_meta": "key",
}

_CARD_SEVERITY_ORDER_SQL: str = (
    "CASE c.severity WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 WHEN 'P3' THEN 3 ELSE 4 END"
)

_SHARD_CORE_DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS docs (
        doc_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL DEFAULT 'doc',
        epic_id TEXT NOT NULL DEFAULT '',
        card_id TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT '',
        visibility TEXT NOT NULL DEFAULT 'public',
        is_private INTEGER NOT NULL DEFAULT 0,
        standing INTEGER NOT NULL DEFAULT 0,
        updated_epoch REAL NOT NULL DEFAULT 0.0,
        rel_path TEXT NOT NULL DEFAULT '',
        mtime_ns INTEGER NOT NULL DEFAULT 0,
        sha256 TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL DEFAULT '',
        tokens_meta TEXT NOT NULL DEFAULT '',
        review_status TEXT NOT NULL DEFAULT 'unreviewed',
        reviewed_by TEXT NOT NULL DEFAULT '',
        reviewed_at TEXT NOT NULL DEFAULT '',
        author TEXT NOT NULL DEFAULT '',
        provenance_tier TEXT NOT NULL DEFAULT 'unverified_claim',
        has_receipt INTEGER NOT NULL DEFAULT 0,
        receipt_sha_valid INTEGER NOT NULL DEFAULT 0,
        scope_id TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS doc_meta (
        doc_id TEXT PRIMARY KEY,
        meta_json TEXT NOT NULL DEFAULT '{}'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS doc_chunks (
        doc_id TEXT NOT NULL,
        chunk_idx INTEGER NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL DEFAULT '',
        tokens_meta TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (doc_id, chunk_idx)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS doc_vectors (
        doc_id TEXT NOT NULL,
        model TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        vec BLOB NOT NULL,
        PRIMARY KEY (doc_id, model)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS card_index (
        rid INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL UNIQUE,
        uid TEXT NOT NULL DEFAULT '',
        epic_id TEXT NOT NULL DEFAULT '',
        card_id TEXT NOT NULL DEFAULT '',
        epic_dir TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'todo',
        stage TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT 'task',
        severity TEXT NOT NULL DEFAULT '',
        stream TEXT NOT NULL DEFAULT '',
        stream_aliases_json TEXT NOT NULL DEFAULT '[]',
        owner TEXT NOT NULL DEFAULT '',
        agent TEXT NOT NULL DEFAULT '',
        visibility TEXT NOT NULL DEFAULT 'public',
        is_private INTEGER NOT NULL DEFAULT 0,
        scope_id TEXT NOT NULL,
        fast_filed INTEGER NOT NULL DEFAULT 0,
        source_repo TEXT NOT NULL DEFAULT '',
        tags_json TEXT NOT NULL DEFAULT '[]',
        owns_paths_json TEXT NOT NULL DEFAULT '[]',
        depends_on_json TEXT NOT NULL DEFAULT '[]',
        priority TEXT NOT NULL DEFAULT '',
        updated TEXT NOT NULL DEFAULT '',
        updated_epoch REAL NOT NULL DEFAULT 0.0,
        author TEXT NOT NULL DEFAULT '',
        provenance_tier TEXT NOT NULL DEFAULT 'unverified_claim',
        has_receipt INTEGER NOT NULL DEFAULT 0,
        receipt_sha_valid INTEGER NOT NULL DEFAULT 0,
        claimed_by TEXT NOT NULL DEFAULT '',
        held INTEGER NOT NULL DEFAULT 0,
        awaiting TEXT NOT NULL DEFAULT '',
        reads_paths_json TEXT NOT NULL DEFAULT '[]',
        acceptance_present INTEGER NOT NULL DEFAULT 0,
        ord INTEGER NOT NULL DEFAULT 0,
        mtime INTEGER NOT NULL DEFAULT 0,
        size INTEGER NOT NULL DEFAULT 0,
        body TEXT NOT NULL DEFAULT '',
        tokens_meta TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_shard_card_uid ON card_index(uid)",
    "CREATE INDEX IF NOT EXISTS idx_shard_card_epic ON card_index(epic_dir, ord)",
    "CREATE INDEX IF NOT EXISTS idx_shard_card_status ON card_index(status, severity)",
    "CREATE INDEX IF NOT EXISTS idx_shard_card_scope ON card_index(scope_id)",
    """
    CREATE TABLE IF NOT EXISTS epic_index (
        epic_dir TEXT PRIMARY KEY,
        epic_id TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active',
        is_private INTEGER NOT NULL DEFAULT 0,
        scope_id TEXT NOT NULL,
        stream_kind TEXT NOT NULL DEFAULT '',
        stream_id TEXT NOT NULL DEFAULT '',
        stream_aliases_json TEXT NOT NULL DEFAULT '[]',
        todo_count INTEGER NOT NULL DEFAULT 0,
        in_progress_count INTEGER NOT NULL DEFAULT 0,
        blocked_count INTEGER NOT NULL DEFAULT 0,
        done_count INTEGER NOT NULL DEFAULT 0,
        total_count INTEGER NOT NULL DEFAULT 0,
        mtime INTEGER NOT NULL DEFAULT 0,
        size INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS shard_edges (
        src_id TEXT NOT NULL,
        dst_id TEXT NOT NULL,
        rel TEXT NOT NULL,
        weight REAL NOT NULL DEFAULT 1.0,
        target_scope TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (src_id, dst_id, rel)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_shard_edges_src ON shard_edges(src_id, dst_id)",
    "CREATE INDEX IF NOT EXISTS idx_shard_edges_dst ON shard_edges(dst_id, src_id)",
    """
    CREATE TABLE IF NOT EXISTS edge_reinforcement (
        src_id TEXT NOT NULL,
        dst_id TEXT NOT NULL,
        rel TEXT NOT NULL,
        hits REAL NOT NULL DEFAULT 0.0,
        weight_boost REAL NOT NULL DEFAULT 0.0,
        last_traversed_epoch REAL NOT NULL DEFAULT 0.0,
        PRIMARY KEY (src_id, dst_id, rel)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS recall_recent_exposures (
        target_doc_id TEXT NOT NULL,
        src_id TEXT NOT NULL,
        dst_id TEXT NOT NULL,
        rel TEXT NOT NULL,
        exposed_epoch REAL NOT NULL DEFAULT 0.0,
        exposure_scope TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (target_doc_id, src_id, dst_id, rel)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS consumed_exposures (
        target_doc_id TEXT NOT NULL,
        src_id TEXT NOT NULL,
        dst_id TEXT NOT NULL,
        rel TEXT NOT NULL,
        source_scope TEXT NOT NULL,
        consumed_epoch REAL NOT NULL DEFAULT 0.0,
        PRIMARY KEY (target_doc_id, src_id, dst_id, rel, source_scope)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS shard_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
)


class ShardError(StorageError):
    """Base exception for per-scope recall shard operations."""


class ShardSecurityError(PathEscapeError, ShardError):
    """Raised when shard path confinement, symlink, or file-mode checks fail."""


class ShardCodecError(ShardError):
    """Raised when shard serialization/deserialization fails or codec is unsupported."""


def scope_shard_hash(scope_id: ScopeId) -> str:
    """Return a deterministic collision-resistant filename stem for ``scope_id``."""
    valid = validate_scope_id(scope_id)
    return hashlib.sha256(valid.encode("utf-8")).hexdigest()[:24]


def _chmod_safe(path: Path, mode: int) -> None:
    try:
        os.chmod(str(path), mode)
    except OSError:
        pass


def _json_encode_cell(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        return {_BYTES_TAG_KEY: base64.b64encode(raw).decode("ascii")}
    return value


def _json_decode_cell(value: Any) -> Any:
    if isinstance(value, dict) and len(value) == 1 and _BYTES_TAG_KEY in value:
        raw_b64 = value[_BYTES_TAG_KEY]
        if not isinstance(raw_b64, str):
            raise ShardCodecError("Invalid encoded bytes cell in shard bundle")
        try:
            return base64.b64decode(raw_b64.encode("ascii"), validate=True)
        except Exception as exc:  # noqa: BLE001
            raise ShardCodecError(f"Corrupt base64 bytes cell in shard bundle: {exc}") from exc
    return value


def _canonical_json_bytes(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


# ---------------------------------------------------------------------------
# OpaqueShardStore Protocol & Implementations
# ---------------------------------------------------------------------------


@runtime_checkable
class OpaqueShardStore(Protocol):
    """Backend-supplied persistence hook for opaque serialized recall shards."""

    def save_shard_bytes(
        self,
        scope_id: ScopeId,
        data: bytes,
        *,
        meta: Mapping[str, Any] | None = None,
    ) -> None: ...

    def load_shard_bytes(self, scope_id: ScopeId) -> bytes | None: ...

    def purge_shard(self, scope_id: ScopeId) -> None: ...

    def list_stored_scopes(self) -> list[ScopeId]: ...


class InMemoryOpaqueShardStore:
    """Pure in-memory :class:`OpaqueShardStore` (zero disk writes)."""

    def __init__(self) -> None:
        self._blobs: dict[ScopeId, bytes] = {}
        self._meta: dict[ScopeId, dict[str, Any]] = {}

    def save_shard_bytes(
        self,
        scope_id: ScopeId,
        data: bytes,
        *,
        meta: Mapping[str, Any] | None = None,
    ) -> None:
        valid = validate_scope_id(scope_id)
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"save_shard_bytes requires bytes, got {type(data).__name__}")
        self._blobs[valid] = bytes(data)
        self._meta[valid] = dict(meta or {})

    def load_shard_bytes(self, scope_id: ScopeId) -> bytes | None:
        valid = validate_scope_id(scope_id)
        return self._blobs.get(valid)

    def purge_shard(self, scope_id: ScopeId) -> None:
        valid = validate_scope_id(scope_id)
        self._blobs.pop(valid, None)
        self._meta.pop(valid, None)

    def list_stored_scopes(self) -> list[ScopeId]:
        return sorted(self._blobs.keys())

    def get_shard_meta(self, scope_id: ScopeId) -> dict[str, Any] | None:
        valid = validate_scope_id(scope_id)
        entry = self._meta.get(valid)
        return dict(entry) if entry is not None else None


class StoreBackedOpaqueShardStore:
    """ :class:`OpaqueShardStore` backed by :class:`ArtifactStoreProvider` blobs.

    Uses ``read_blob`` / ``write_blob`` exclusively so backends with
    ``allow_plaintext_disk_index=False`` persist opaque/encrypted bytes with
    zero plaintext SQLite files on disk and honor the Zero-Deletion invariant
    (``purge_shard`` overwrites with a purge tombstone and drops the scope from
    the stored manifest).
    """

    def __init__(
        self,
        store: ArtifactStoreProvider,
        *,
        prefix: str = DEFAULT_OPAQUE_PREFIX,
        backend: str | None = None,
        mount: str = DEFAULT_MOUNT,
        manifest_scope: ScopeId = SCOPE_LOCAL_PRIVATE,
        viewer: ViewerContext | None = None,
    ) -> None:
        self._store = store
        caps = store.capabilities()
        self._backend = str(backend or caps.backend_id or DEFAULT_BACKEND)
        self._mount = str(mount or DEFAULT_MOUNT)
        clean_prefix = str(prefix or DEFAULT_OPAQUE_PREFIX).strip().strip("/")
        if not clean_prefix or ".." in clean_prefix or "\\" in clean_prefix:
            raise ShardSecurityError(f"Invalid opaque shard prefix: {prefix!r}")
        self._prefix = clean_prefix
        self._manifest_scope = validate_scope_id(manifest_scope)
        self._viewer = viewer
        self._known_scopes: set[ScopeId] = set()

    def _blob_ref(self, scope_id: ScopeId) -> ObjRef:
        return ObjRef(
            backend=self._backend,
            mount=self._mount,
            logical_key=f"{self._prefix}/{scope_shard_hash(scope_id)}.shard",
        )

    def _manifest_ref(self) -> ObjRef:
        return ObjRef(
            backend=self._backend,
            mount=self._mount,
            logical_key=f"{self._prefix}/manifest.json",
        )

    def _viewer_for_scope(self, scope_id: ScopeId) -> ViewerContext:
        if self._viewer is not None:
            return self._viewer
        return ViewerContext(
            viewer_id="opaque-shard-store",
            visible=frozenset({scope_id}),
        )

    def _read_manifest_scopes(self) -> dict[ScopeId, dict[str, Any]]:
        ref = self._manifest_ref()
        viewer = self._viewer_for_scope(self._manifest_scope)
        try:
            res = self._store.read_blob(ref, viewer=viewer)
        except ArtifactNotFoundError:
            return {}
        readable = unwrap_readable(res)
        raw = readable.as_bytes()
        if not raw or raw == _PURGED_TOMBSTONE:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ShardCodecError(f"Corrupt opaque shard manifest: {exc}") from exc
        entries = parsed.get("scopes") if isinstance(parsed, dict) else None
        if not isinstance(entries, dict):
            return {}
        out: dict[ScopeId, dict[str, Any]] = {}
        for k, v in entries.items():
            try:
                sk = validate_scope_id(k)
            except ScopeViolationError:
                continue
            out[sk] = dict(v) if isinstance(v, Mapping) else {}
        return out

    def _write_manifest_scopes(self, entries: Mapping[ScopeId, Mapping[str, Any]]) -> None:
        payload = {
            "format": "cns_opaque_shard_manifest",
            "version": 1,
            "scopes": {k: dict(entries[k]) for k in sorted(entries.keys())},
        }
        self._store.write_blob(
            self._manifest_ref(),
            _canonical_json_bytes(payload),
            expected_version=UNCONDITIONAL,
            scope_id=self._manifest_scope,
            mode=0o600,
        )

    def save_shard_bytes(
        self,
        scope_id: ScopeId,
        data: bytes,
        *,
        meta: Mapping[str, Any] | None = None,
    ) -> None:
        valid = validate_scope_id(scope_id)
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"save_shard_bytes requires bytes, got {type(data).__name__}")
        raw = bytes(data)
        self._store.write_blob(
            self._blob_ref(valid),
            raw,
            expected_version=UNCONDITIONAL,
            scope_id=valid,
            mode=0o600,
        )
        self._known_scopes.add(valid)
        entries = self._read_manifest_scopes()
        entry_meta = dict(meta or {})
        entry_meta["sha256"] = hashlib.sha256(raw).hexdigest()
        entry_meta["size_bytes"] = len(raw)
        entries[valid] = entry_meta
        self._write_manifest_scopes(entries)

    def load_shard_bytes(self, scope_id: ScopeId) -> bytes | None:
        valid = validate_scope_id(scope_id)
        ref = self._blob_ref(valid)
        viewer = self._viewer_for_scope(valid)
        try:
            res = self._store.read_blob(ref, viewer=viewer)
        except ArtifactNotFoundError:
            return None
        readable = unwrap_readable(res)
        raw = readable.as_bytes()
        if not raw or raw == _PURGED_TOMBSTONE:
            return None
        return raw

    def purge_shard(self, scope_id: ScopeId) -> None:
        valid = validate_scope_id(scope_id)
        self._store.write_blob(
            self._blob_ref(valid),
            _PURGED_TOMBSTONE,
            expected_version=UNCONDITIONAL,
            scope_id=valid,
            mode=0o600,
        )
        self._known_scopes.discard(valid)
        entries = self._read_manifest_scopes()
        if valid in entries:
            entries.pop(valid, None)
            self._write_manifest_scopes(entries)

    def list_stored_scopes(self) -> list[ScopeId]:
        entries = self._read_manifest_scopes()
        merged = set(entries.keys()) | set(self._known_scopes)
        # Filter against manifest entries when manifest is populated; fallback to known cache
        if entries:
            return sorted(entries.keys())
        return sorted(merged)


# ---------------------------------------------------------------------------
# RecallShardProvider Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class RecallShardProvider(Protocol):
    """Protocol for managing strictly isolated per-ScopeId recall shards."""

    def open_shard(
        self,
        scope_id: ScopeId,
        *,
        mode: ShardMode = "disk",
    ) -> sqlite3.Connection: ...

    def is_unlocked(self, scope_id: ScopeId) -> bool: ...

    def flush(self, scope_id: ScopeId) -> None: ...

    def close(self, scope_id: ScopeId) -> None: ...

    def purge(self, scope_id: ScopeId) -> None: ...


# ---------------------------------------------------------------------------
# Schema, FTS5 Detection & Lazy FTS Builders
# ---------------------------------------------------------------------------


def _create_fts_tables(conn: sqlite3.Connection) -> str:
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS fts_docs USING fts5(
                doc_id UNINDEXED,
                title,
                body,
                tokens_meta,
                tokenize='porter unicode61'
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS card_fts USING fts5(
                title,
                body,
                tokens_meta,
                tokenize='porter unicode61'
            )
            """
        )
        return "fts5"
    except sqlite3.OperationalError:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fts_docs (
                doc_id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                tokens_meta TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS card_fts (
                rowid INTEGER PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                tokens_meta TEXT NOT NULL DEFAULT ''
            )
            """
        )
        return "table"


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO shard_meta(key, value) VALUES (?, ?)",
        (key, value),
    )


def _get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM shard_meta WHERE key = ?", (key,)).fetchone()
    return str(row[0]) if row is not None else default


def init_shard_schema(conn: sqlite3.Connection, scope_id: ScopeId) -> None:
    """Create all per-scope recall shard tables and validate scope binding."""
    valid = validate_scope_id(scope_id)
    for stmt in _SHARD_CORE_DDL:
        conn.execute(stmt)
    fts_mode = _create_fts_tables(conn)
    existing_scope = _get_meta(conn, "scope_id", "")
    if existing_scope and existing_scope != valid:
        raise ScopeViolationError(
            f"Recall shard scope mismatch: shard belongs to {existing_scope!r}, requested {valid!r}"
        )
    if not existing_scope:
        _set_meta(conn, "scope_id", valid)
    _set_meta(conn, "schema_version", SHARD_SCHEMA_VERSION)
    if not _get_meta(conn, "fts_mode", ""):
        _set_meta(conn, "fts_mode", fts_mode)
    if not _get_meta(conn, "fts_docs_dirty", ""):
        _set_meta(conn, "fts_docs_dirty", "0")
    if not _get_meta(conn, "card_fts_dirty", ""):
        _set_meta(conn, "card_fts_dirty", "0")
    conn.commit()


def is_fts_docs_dirty(conn: sqlite3.Connection) -> bool:
    """Return True if ``fts_docs`` requires lazy rebuild before full-text search."""
    return _get_meta(conn, "fts_docs_dirty", "0") == "1"


def is_card_fts_dirty(conn: sqlite3.Connection) -> bool:
    """Return True if ``card_fts`` requires lazy rebuild before full-text card search."""
    return _get_meta(conn, "card_fts_dirty", "0") == "1"


def ensure_fts_docs_ready(conn: sqlite3.Connection) -> bool:
    """Lazily populate ``fts_docs`` from ``docs`` iff marked dirty.

    Returns ``True`` when a rebuild ran, ``False`` when already fresh.
    """
    if not is_fts_docs_dirty(conn):
        return False
    conn.execute("DELETE FROM fts_docs")
    rows = conn.execute(
        "SELECT doc_id, title, body, tokens_meta FROM docs ORDER BY doc_id"
    ).fetchall()
    if rows:
        conn.executemany(
            "INSERT INTO fts_docs(doc_id, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
            [(str(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in rows],
        )
    _set_meta(conn, "fts_docs_dirty", "0")
    conn.commit()
    return True


def ensure_card_fts_ready(conn: sqlite3.Connection) -> bool:
    """Lazily populate ``card_fts`` from ``card_index`` iff marked dirty.

    Returns ``True`` when a rebuild ran, ``False`` when already fresh.
    """
    if not is_card_fts_dirty(conn):
        return False
    conn.execute("DELETE FROM card_fts")
    rows = conn.execute(
        "SELECT rid, title, body, tokens_meta FROM card_index ORDER BY rid"
    ).fetchall()
    if rows:
        conn.executemany(
            "INSERT INTO card_fts(rowid, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
            [(int(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in rows],
        )
    _set_meta(conn, "card_fts_dirty", "0")
    conn.commit()
    return True


# ---------------------------------------------------------------------------
# Dual Serialization Codecs (Python 3.11+ Binary & Python 3.10 Gzip Bundle)
# ---------------------------------------------------------------------------


def supports_sqlite_binary_codec(conn: sqlite3.Connection | None = None) -> bool:
    """Return True iff the interpreter exposes both ``Connection.serialize`` and ``deserialize``."""
    target: Any = conn if conn is not None else sqlite3.Connection
    return hasattr(target, "serialize") and hasattr(sqlite3.Connection, "deserialize") and hasattr(target, "deserialize")


def select_shard_codec(
    conn: sqlite3.Connection | None = None,
    *,
    force_codec: ShardCodec = "auto",
) -> Literal["binary", "gzip_bundle"]:
    """Select the active shard serialization codec according to interpreter capability."""
    if force_codec == CODEC_GZIP_BUNDLE:
        return CODEC_GZIP_BUNDLE
    if force_codec == CODEC_BINARY:
        if not supports_sqlite_binary_codec(conn):
            raise ShardCodecError(
                "Binary SQLite shard codec requires Python 3.11+ Connection.serialize/deserialize"
            )
        return CODEC_BINARY
    if force_codec != "auto":
        raise ShardCodecError(f"Unknown shard codec {force_codec!r}; expected 'auto', 'binary', or 'gzip_bundle'")
    return CODEC_BINARY if supports_sqlite_binary_codec(conn) else CODEC_GZIP_BUNDLE


def serialize_shard_binary(conn: sqlite3.Connection) -> bytes:
    """Serialize a shard via Python 3.11+ ``conn.serialize()`` with tagged header."""
    if not hasattr(conn, "serialize"):
        raise ShardCodecError(
            "sqlite3.Connection.serialize() is unavailable on this Python version; use gzip_bundle codec"
        )
    conn.commit()
    raw = conn.serialize()
    if not isinstance(raw, (bytes, bytearray)):
        raise ShardCodecError(f"Expected bytes from conn.serialize(), got {type(raw).__name__}")
    return BINARY_MAGIC + bytes(raw)


def deserialize_shard_binary(data: bytes, *, scope_id: ScopeId) -> sqlite3.Connection:
    """Restore a shard from tagged Python 3.11+ ``conn.deserialize()`` binary bytes."""
    valid = validate_scope_id(scope_id)
    if not data.startswith(BINARY_MAGIC):
        raise ShardCodecError("Invalid binary recall shard header")
    if not hasattr(sqlite3.Connection, "deserialize"):
        raise ShardCodecError(
            "sqlite3.Connection.deserialize() is unavailable on this Python version; use gzip_bundle codec"
        )
    payload = data[len(BINARY_MAGIC) :]
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if hasattr(conn, "enable_load_extension"):
        conn.enable_load_extension(False)
    try:
        conn.deserialize(payload)
        stored_scope = _get_meta(conn, "scope_id", "")
        if stored_scope != valid:
            raise ScopeViolationError(
                f"Cross-scope binary shard rejected: expected {valid!r}, found {stored_scope!r}"
            )
    except Exception:
        conn.close()
        raise
    return conn


def serialize_shard_gzip_bundle(
    conn: sqlite3.Connection,
    *,
    scope_id: ScopeId,
) -> bytes:
    """Serialize a shard as a tagged ``gzip``-compressed canonical JSON row-bundle.

    Avoids ``iterdump()`` completely (which corrupts FTS5 shadow tables).
    Restoring marks ``fts_docs`` and ``card_fts`` dirty for lazy rebuild on the
    first non-empty full-text query.
    """
    valid = validate_scope_id(scope_id)
    stored_scope = _get_meta(conn, "scope_id", valid)
    if stored_scope != valid:
        raise ScopeViolationError(
            f"Cannot serialize shard with mismatched scope_id: expected {valid!r}, found {stored_scope!r}"
        )
    conn.commit()
    tables_payload: dict[str, dict[str, Any]] = {}
    for tbl in SHARD_ROW_TABLES:
        order_by = _SHARD_TABLE_ORDER_BY[tbl]
        cur = conn.execute(f"SELECT * FROM {tbl} ORDER BY {order_by}")
        cols = [str(desc[0]) for desc in (cur.description or ())]
        rows_out = [[_json_encode_cell(val) for val in row] for row in cur.fetchall()]
        tables_payload[tbl] = {"columns": cols, "rows": rows_out}
    bundle = {
        "format": _BUNDLE_FORMAT_TAG,
        "version": _BUNDLE_FORMAT_VERSION,
        "scope_id": valid,
        "schema_version": SHARD_SCHEMA_VERSION,
        "tables": tables_payload,
    }
    compressed = gzip.compress(_canonical_json_bytes(bundle), mtime=0)
    return GZIP_BUNDLE_MAGIC + compressed


def deserialize_shard_gzip_bundle(
    data: bytes,
    *,
    scope_id: ScopeId,
) -> sqlite3.Connection:
    """Restore a shard from a tagged Python 3.10 ``gzip`` canonical JSON row-bundle.

    Populates all relational tables directly and leaves ``fts_docs`` /
    ``card_fts`` empty with dirty flags set so structured queries stay fast and
    full-text queries rebuild FTS5 lazily on demand.
    """
    valid = validate_scope_id(scope_id)
    if not data.startswith(GZIP_BUNDLE_MAGIC):
        raise ShardCodecError("Invalid gzip_bundle recall shard header")
    try:
        decompressed = gzip.decompress(data[len(GZIP_BUNDLE_MAGIC) :])
    except Exception as exc:  # noqa: BLE001
        raise ShardCodecError(f"Failed to decompress gzip_bundle shard: {exc}") from exc
    if len(decompressed) > MAX_BUNDLE_UNCOMPRESSED_BYTES:
        raise ShardCodecError(
            f"Decompressed shard bundle exceeds safety cap ({len(decompressed)} bytes)"
        )
    try:
        bundle = json.loads(decompressed.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ShardCodecError(f"Failed to parse gzip_bundle JSON: {exc}") from exc
    if not isinstance(bundle, dict) or bundle.get("format") != _BUNDLE_FORMAT_TAG:
        raise ShardCodecError("Unexpected shard bundle format tag")
    bundle_scope = bundle.get("scope_id")
    if bundle_scope != valid:
        raise ScopeViolationError(
            f"Cross-scope gzip_bundle shard rejected: expected {valid!r}, found {bundle_scope!r}"
        )
    tables = bundle.get("tables")
    if not isinstance(tables, dict):
        raise ShardCodecError("Shard bundle missing 'tables' object")

    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if hasattr(conn, "enable_load_extension"):
        conn.enable_load_extension(False)
    try:
        init_shard_schema(conn, valid)
        for tbl in SHARD_ROW_TABLES:
            entry = tables.get(tbl)
            if not isinstance(entry, dict):
                continue
            cols = entry.get("columns")
            rows = entry.get("rows")
            if not isinstance(cols, list) or not isinstance(rows, list) or not cols:
                continue
            valid_cols_info = conn.execute(f"PRAGMA table_info({tbl})").fetchall()
            allowed_cols = {str(r[1]) for r in valid_cols_info}
            keep_indices = [i for i, c in enumerate(cols) if str(c) in allowed_cols]
            if not keep_indices:
                continue
            col_names = [str(cols[i]) for i in keep_indices]
            placeholders = ", ".join("?" for _ in col_names)
            col_sql = ", ".join(col_names)
            if tbl == "shard_meta":
                sql = f"INSERT OR REPLACE INTO {tbl}({col_sql}) VALUES ({placeholders})"
            else:
                sql = f"INSERT INTO {tbl}({col_sql}) VALUES ({placeholders})"
            decoded_rows = [
                tuple(_json_decode_cell(r[i]) for i in keep_indices)
                for r in rows
                if isinstance(r, list) and len(r) >= len(cols)
            ]
            if decoded_rows:
                conn.executemany(sql, decoded_rows)

        # Ensure scope_id matches and mark FTS tables dirty for lazy build
        _set_meta(conn, "scope_id", valid)
        _set_meta(conn, "schema_version", SHARD_SCHEMA_VERSION)
        _set_meta(conn, "fts_docs_dirty", "1")
        _set_meta(conn, "card_fts_dirty", "1")
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


def serialize_shard(
    conn: sqlite3.Connection,
    *,
    scope_id: ScopeId,
    force_codec: ShardCodec = "auto",
) -> tuple[bytes, Literal["binary", "gzip_bundle"]]:
    """Serialize a shard using the chosen codec, returning ``(bytes, codec_name)``."""
    codec = select_shard_codec(conn, force_codec=force_codec)
    if codec == CODEC_BINARY:
        return serialize_shard_binary(conn), CODEC_BINARY
    return serialize_shard_gzip_bundle(conn, scope_id=scope_id), CODEC_GZIP_BUNDLE


def deserialize_shard(
    data: bytes,
    *,
    scope_id: ScopeId,
    force_codec: ShardCodec = "auto",
) -> sqlite3.Connection:
    """Restore a shard from tagged serialized bytes."""
    if data.startswith(BINARY_MAGIC):
        if force_codec == CODEC_GZIP_BUNDLE:
            raise ShardCodecError("Stored shard uses binary codec, but force_codec='gzip_bundle'")
        return deserialize_shard_binary(data, scope_id=scope_id)
    if data.startswith(GZIP_BUNDLE_MAGIC):
        if force_codec == CODEC_BINARY:
            raise ShardCodecError("Stored shard uses gzip_bundle codec, but force_codec='binary'")
        return deserialize_shard_gzip_bundle(data, scope_id=scope_id)
    raise ShardCodecError("Unrecognized recall shard serialization header")


# ---------------------------------------------------------------------------
# Hardened Disk Path & Symlink Validation
# ---------------------------------------------------------------------------


def _reject_symlink_segments_under(anchor: Path, rel_lexical: Path) -> None:
    cursor = anchor
    for part in rel_lexical.parts:
        cursor = cursor / part
        if os.path.islink(str(cursor)) or cursor.is_symlink():
            raise ShardSecurityError(f"Symlink rejected in recall shard path: {cursor}")


def _reject_external_intermediate_symlinks(path: Path) -> None:
    if os.path.islink(str(path)) or path.is_symlink():
        raise ShardSecurityError(f"Symlink recall shard directory rejected: {path}")
    abs_path = path if path.is_absolute() else (Path.cwd() / path)
    if ".." in abs_path.parts:
        raise ShardSecurityError(f"Path traversal ('..') rejected in recall shard directory: {path}")
    # Skip only top-level OS aliases like /var -> /private/var and /tmp -> /private/tmp.
    cursor = Path(abs_path.parts[0]) if abs_path.parts else abs_path
    for idx, part in enumerate(abs_path.parts[1:], start=1):
        cursor = cursor / part
        if idx >= 2 and (os.path.islink(str(cursor)) or cursor.is_symlink()):
            raise ShardSecurityError(f"Intermediate symlink rejected in recall shard directory: {cursor}")


def _ensure_shard_dir(shard_dir: Path, *, repo_root: Path | None) -> Path:
    """Validate symlink safety and create ``shard_dir`` with mode ``0o700``."""
    cand = shard_dir.expanduser()
    if ".." in cand.parts:
        raise ShardSecurityError(f"Path traversal ('..') rejected in recall shard directory: {shard_dir}")

    if repo_root is not None:
        base_raw = repo_root.expanduser()
        base_resolved = base_raw.resolve()
        if not cand.is_absolute():
            cand = base_resolved / cand
        if ".." in cand.parts:
            raise ShardSecurityError(f"Path traversal ('..') rejected in recall shard directory: {shard_dir}")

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
                            raise ShardSecurityError(
                                f"Symlink ancestor rejected for recall shard directory: {ancestor}"
                            )
                        rel_lexical = cand.relative_to(ancestor)
                        break
                except OSError:
                    continue

        if rel_lexical is not None:
            _reject_symlink_segments_under(base_resolved, rel_lexical)
            _check_confined_lexical_path(base_resolved, base_resolved / rel_lexical)
            cursor = base_resolved
            for part in rel_lexical.parts:
                cursor = cursor / part
                if os.path.islink(str(cursor)) or cursor.is_symlink():
                    raise ShardSecurityError(f"Symlink rejected in recall shard directory: {cursor}")
                cursor.mkdir(mode=0o700, exist_ok=True)
                if os.path.islink(str(cursor)) or cursor.is_symlink():
                    raise ShardSecurityError(f"Symlink rejected in recall shard directory: {cursor}")
            resolved = cursor.resolve()
            if not resolved.is_relative_to(base_resolved):
                raise ShardSecurityError(f"Recall shard directory escapes repo_root: {shard_dir}")
            _chmod_safe(cursor, 0o700)
            return resolved

    _reject_external_intermediate_symlinks(cand)
    abs_cand = cand if cand.is_absolute() else (Path.cwd() / cand)
    cursor = Path(abs_cand.parts[0]) if abs_cand.parts else abs_cand
    for idx, part in enumerate(abs_cand.parts[1:], start=1):
        cursor = cursor / part
        if idx >= 2 and (os.path.islink(str(cursor)) or cursor.is_symlink()):
            raise ShardSecurityError(f"Intermediate symlink rejected in recall shard directory: {cursor}")
        if not cursor.exists():
            cursor.mkdir(mode=0o700, exist_ok=True)
            if idx >= 2 and (os.path.islink(str(cursor)) or cursor.is_symlink()):
                raise ShardSecurityError(f"Symlink recall shard directory rejected: {cursor}")
    if os.path.islink(str(abs_cand)) or abs_cand.is_symlink():
        raise ShardSecurityError(f"Symlink recall shard directory rejected: {abs_cand}")
    _chmod_safe(abs_cand, 0o700)
    return abs_cand.resolve()


def _validate_existing_shard_dir_no_symlink(shard_dir: Path, *, repo_root: Path | None) -> bool:
    """Validate symlink safety for an existing ``shard_dir`` without creating anything."""
    cand = shard_dir.expanduser()
    if ".." in cand.parts:
        raise ShardSecurityError(f"Path traversal ('..') rejected in recall shard directory: {shard_dir}")
    if repo_root is not None:
        base_raw = repo_root.expanduser()
        base_resolved = base_raw.resolve()
        if not cand.is_absolute():
            cand = base_resolved / cand
        for anchor in (base_raw, base_resolved):
            try:
                rel_lexical = cand.relative_to(anchor)
                _reject_symlink_segments_under(base_resolved, rel_lexical)
                return (base_resolved / rel_lexical).exists()
            except ValueError:
                continue
    _reject_external_intermediate_symlinks(cand)
    return cand.exists()


def _harden_shard_sidecars(db_path: Path, *, conn: sqlite3.Connection | None = None) -> None:
    for suffix in ("-wal", "-shm"):
        sc = db_path.parent / f"{db_path.name}{suffix}"
        if os.path.islink(str(sc)) or sc.is_symlink():
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            raise ShardSecurityError(f"Refusing symlinked recall shard sidecar: {sc}")
        if sc.exists():
            _chmod_safe(sc, 0o600)


def _open_hardened_shard_db(db_path: Path, scope_id: ScopeId) -> sqlite3.Connection:
    if os.path.islink(str(db_path)) or db_path.is_symlink():
        raise ShardSecurityError(f"Refusing symlinked recall shard DB: {db_path}")
    _harden_shard_sidecars(db_path)

    open_flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(db_path), open_flags, 0o600)
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.ELOOP:
            raise ShardSecurityError(f"Symlink traversal rejected for recall shard DB: {db_path}") from exc
        raise ShardError(f"Failed to open recall shard DB {db_path}: {exc}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ShardSecurityError(f"Recall shard DB path is not a regular file: {db_path}")
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
    finally:
        os.close(fd)

    if os.path.islink(str(db_path)) or db_path.is_symlink():
        raise ShardSecurityError(f"Refusing symlinked recall shard DB: {db_path}")

    conn = sqlite3.connect(
        str(db_path),
        timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    if hasattr(conn, "enable_load_extension"):
        conn.enable_load_extension(False)
    try:
        conn.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS};")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        init_shard_schema(conn, scope_id)
    except Exception:
        conn.close()
        raise
    _harden_shard_sidecars(db_path, conn=conn)
    return conn


def _open_memory_shard_db(scope_id: ScopeId) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if hasattr(conn, "enable_load_extension"):
        conn.enable_load_extension(False)
    conn.execute("PRAGMA foreign_keys=ON;")
    init_shard_schema(conn, scope_id)
    return conn


# ---------------------------------------------------------------------------
# SqliteRecallShardProvider
# ---------------------------------------------------------------------------


class SqliteRecallShardProvider:
    """Strictly isolated per-``ScopeId`` SQLite recall shard provider.

    Supports three modes:
      - ``"disk"``: hardened ``.cns-local/recall_shards/<scope_hash>.sqlite``
        (``0o700`` dir, ``0o600`` DB/WAL/SHM, symlink rejection, ``O_NOFOLLOW``).
      - ``"memory"``: ephemeral ``:memory:`` SQLite connection (zero disk IO).
      - ``"opaque"``: ephemeral ``:memory:`` backed by :class:`OpaqueShardStore`
        using Python 3.11+ binary or Python 3.10 ``gzip_bundle`` codecs.

    When ``allow_plaintext_disk_index=False``, disk mode is strictly forbidden
    and automatically coerced to ``"opaque"`` (if ``opaque_store`` is supplied)
    or ``"memory"`` — guaranteeing zero plaintext SQLite files on disk.
    """

    def __init__(
        self,
        repo_root: Path | str | None = None,
        *,
        shard_dir: Path | str | None = None,
        opaque_store: OpaqueShardStore | None = None,
        allow_plaintext_disk_index: bool = True,
        default_mode: ShardMode | None = None,
        unlocked_scopes: Iterable[ScopeId] | None = None,
        force_codec: ShardCodec = "auto",
        lattice: ScopeLattice | None = None,
    ) -> None:
        self._repo_root = Path(repo_root) if repo_root is not None else None
        if shard_dir is not None:
            self._shard_dir: Path | None = Path(shard_dir)
        elif self._repo_root is not None:
            self._shard_dir = self._repo_root / SHARDS_REL_DIR
        else:
            self._shard_dir = None
        self._opaque_store = opaque_store
        self._allow_plaintext_disk_index = bool(allow_plaintext_disk_index)
        self._force_codec: ShardCodec = force_codec
        self._lattice = lattice if lattice is not None else DEFAULT_SCOPE_LATTICE
        self._explicit_unlocked: set[ScopeId] | None = (
            {validate_scope_id(s) for s in unlocked_scopes}
            if unlocked_scopes is not None
            else None
        )
        self._locked_scopes: set[ScopeId] = set()
        if default_mode is not None:
            self._default_mode: ShardMode = default_mode
        elif not self._allow_plaintext_disk_index:
            self._default_mode = "opaque" if opaque_store is not None else "memory"
        elif self._shard_dir is not None:
            self._default_mode = "disk"
        elif opaque_store is not None:
            self._default_mode = "opaque"
        else:
            self._default_mode = "memory"

        self._conns: dict[ScopeId, sqlite3.Connection] = {}
        self._modes: dict[ScopeId, ShardMode] = {}
        self._opened_history: list[ScopeId] = []

    @property
    def allow_plaintext_disk_index(self) -> bool:
        return self._allow_plaintext_disk_index

    @property
    def default_mode(self) -> ShardMode:
        return self._default_mode

    @property
    def shard_dir(self) -> Path | None:
        return self._shard_dir

    def opened_scopes_history(self) -> list[ScopeId]:
        """Return ordered history of scopes actually opened by this provider."""
        return list(self._opened_history)

    def reset_opened_history(self) -> None:
        self._opened_history.clear()

    def _effective_mode(self, mode: ShardMode | None) -> ShardMode:
        chosen: ShardMode = self._default_mode if mode is None else mode
        if chosen not in ("disk", "memory", "opaque"):
            raise ShardError(f"Unsupported shard mode {chosen!r}; expected 'disk', 'memory', or 'opaque'")
        if chosen == "disk" and not self._allow_plaintext_disk_index:
            return "opaque" if self._opaque_store is not None else "memory"
        if chosen == "opaque" and self._opaque_store is None:
            raise ShardError("Shard mode 'opaque' requires an OpaqueShardStore instance")
        if chosen == "disk" and self._shard_dir is None:
            raise ShardError("Shard mode 'disk' requires repo_root or shard_dir")
        return chosen

    def shard_path(self, scope_id: ScopeId) -> Path:
        """Return the confined disk path for ``scope_id`` (does NOT create or touch disk)."""
        if self._shard_dir is None:
            raise ShardError("No shard_dir configured for this RecallShardProvider")
        valid = validate_scope_id(scope_id)
        return self._shard_dir / f"{scope_shard_hash(valid)}.sqlite"

    def has_disk_shard(self, scope_id: ScopeId) -> bool:
        """Return True if a plaintext disk shard file currently exists for ``scope_id``."""
        if self._shard_dir is None:
            return False
        return self.shard_path(scope_id).exists()

    def lock_scope(self, scope_id: ScopeId) -> None:
        valid = validate_scope_id(scope_id)
        self._locked_scopes.add(valid)
        if self._explicit_unlocked is not None:
            self._explicit_unlocked.discard(valid)
        self.close(valid)

    def unlock_scope(self, scope_id: ScopeId) -> None:
        valid = validate_scope_id(scope_id)
        self._locked_scopes.discard(valid)
        if self._explicit_unlocked is not None:
            self._explicit_unlocked.add(valid)

    def is_unlocked(self, scope_id: ScopeId) -> bool:
        valid = validate_scope_id(scope_id)
        if valid in self._locked_scopes:
            return False
        if self._explicit_unlocked is not None:
            return valid in self._explicit_unlocked
        return True

    def open_shard(
        self,
        scope_id: ScopeId,
        *,
        mode: ShardMode | None = None,
    ) -> sqlite3.Connection:
        valid = validate_scope_id(scope_id)
        if not self.is_unlocked(valid):
            raise ScopeViolationError(f"Refusing to open locked recall shard for scope {valid!r}")
        eff_mode = self._effective_mode(mode)
        existing = self._conns.get(valid)
        if existing is not None and self._modes.get(valid) == eff_mode:
            return existing
        if existing is not None:
            self.close(valid)

        if eff_mode == "disk":
            assert self._shard_dir is not None
            resolved_dir = _ensure_shard_dir(self._shard_dir, repo_root=self._repo_root)
            db_path = resolved_dir / f"{scope_shard_hash(valid)}.sqlite"
            conn = _open_hardened_shard_db(db_path, valid)
        elif eff_mode == "opaque":
            assert self._opaque_store is not None
            raw = self._opaque_store.load_shard_bytes(valid)
            if raw is not None:
                conn = deserialize_shard(raw, scope_id=valid, force_codec=self._force_codec)
            else:
                conn = _open_memory_shard_db(valid)
        else:
            conn = _open_memory_shard_db(valid)

        self._conns[valid] = conn
        self._modes[valid] = eff_mode
        self._opened_history.append(valid)
        return conn

    def flush(self, scope_id: ScopeId) -> None:
        valid = validate_scope_id(scope_id)
        conn = self._conns.get(valid)
        if conn is None:
            return
        conn.commit()
        mode = self._modes.get(valid)
        if mode == "opaque":
            assert self._opaque_store is not None
            data, used_codec = serialize_shard(conn, scope_id=valid, force_codec=self._force_codec)
            self._opaque_store.save_shard_bytes(
                valid,
                data,
                meta={"scope_id": valid, "codec": used_codec, "schema_version": SHARD_SCHEMA_VERSION},
            )

    def close(self, scope_id: ScopeId) -> None:
        valid = validate_scope_id(scope_id)
        conn = self._conns.pop(valid, None)
        self._modes.pop(valid, None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def close_all(self) -> None:
        for sid in list(self._conns.keys()):
            self.close(sid)

    def purge(self, scope_id: ScopeId) -> None:
        valid = validate_scope_id(scope_id)
        self.close(valid)
        if self._opaque_store is not None:
            self._opaque_store.purge_shard(valid)
        if self._allow_plaintext_disk_index and self._shard_dir is not None:
            exists = _validate_existing_shard_dir_no_symlink(self._shard_dir, repo_root=self._repo_root)
            if exists:
                resolved_dir = self._shard_dir.resolve()
                stem = f"{scope_shard_hash(valid)}.sqlite"
                for suffix in ("", "-wal", "-shm", "-journal"):
                    target = resolved_dir / f"{stem}{suffix}"
                    if os.path.islink(str(target)) or target.is_symlink():
                        raise ShardSecurityError(f"Refusing to purge symlinked shard file: {target}")
                    if target.exists():
                        # Verify strict containment inside resolved_dir before unlink.
                        if not target.resolve().is_relative_to(resolved_dir):
                            raise ShardSecurityError(f"Shard purge target escapes shard_dir: {target}")
                        target.unlink()

    # --- Strict Single-Scope Write Helpers ---

    def _assert_scope_match(self, shard_scope: ScopeId, row_scope: Any) -> ScopeId:
        expected = validate_scope_id(shard_scope)
        if row_scope is None or str(row_scope).strip() == "":
            return expected
        actual = validate_scope_id(str(row_scope).strip())
        if actual != expected:
            raise ScopeViolationError(
                f"Cannot write scope {actual!r} artifact into shard {expected!r}"
            )
        return expected

    def upsert_doc(
        self,
        scope_id: ScopeId,
        doc: Mapping[str, Any],
        *,
        meta: Mapping[str, Any] | None = None,
        chunks: Sequence[Mapping[str, Any]] | None = None,
        mode: ShardMode | None = None,
    ) -> None:
        valid = self._assert_scope_match(scope_id, doc.get("scope_id"))
        doc_id = str(doc.get("doc_id") or "").strip()
        if not doc_id:
            raise ShardError("upsert_doc requires a non-empty doc_id")
        conn = self.open_shard(valid, mode=mode)
        title = str(doc.get("title") or "")
        body = str(doc.get("body") or "")
        tokens_meta = str(doc.get("tokens_meta") or "")
        is_priv = 0 if valid == SCOPE_PUBLIC else 1
        conn.execute(
            """
            INSERT OR REPLACE INTO docs (
                doc_id, kind, epic_id, card_id, status, visibility, is_private,
                standing, updated_epoch, rel_path, mtime_ns, sha256, title, body,
                tokens_meta, review_status, reviewed_by, reviewed_at, author,
                provenance_tier, has_receipt, receipt_sha_valid, scope_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                str(doc.get("kind") or "doc"),
                str(doc.get("epic_id") or ""),
                str(doc.get("card_id") or ""),
                str(doc.get("status") or ""),
                str(doc.get("visibility") or valid),
                int(doc.get("is_private", is_priv)),
                int(bool(doc.get("standing", False))),
                float(doc.get("updated_epoch", 0.0)),
                str(doc.get("rel_path") or ""),
                int(doc.get("mtime_ns", 0)),
                str(doc.get("sha256") or ""),
                title,
                body,
                tokens_meta,
                str(doc.get("review_status") or "unreviewed"),
                str(doc.get("reviewed_by") or ""),
                str(doc.get("reviewed_at") or ""),
                str(doc.get("author") or ""),
                str(doc.get("provenance_tier") or "unverified_claim"),
                int(bool(doc.get("has_receipt", False))),
                int(bool(doc.get("receipt_sha_valid", False))),
                valid,
            ),
        )
        if meta is not None:
            conn.execute(
                "INSERT OR REPLACE INTO doc_meta(doc_id, meta_json) VALUES (?, ?)",
                (doc_id, json.dumps(dict(meta), sort_keys=True, ensure_ascii=False)),
            )
        if chunks is not None:
            conn.execute("DELETE FROM doc_chunks WHERE doc_id = ?", (doc_id,))
            if chunks:
                conn.executemany(
                    "INSERT INTO doc_chunks(doc_id, chunk_idx, title, body, tokens_meta) VALUES (?, ?, ?, ?, ?)",
                    [
                        (
                            doc_id,
                            int(c.get("chunk_idx", idx)),
                            str(c.get("title") or ""),
                            str(c.get("body") or ""),
                            str(c.get("tokens_meta") or ""),
                        )
                        for idx, c in enumerate(chunks)
                    ],
                )
        if not is_fts_docs_dirty(conn):
            conn.execute("DELETE FROM fts_docs WHERE doc_id = ?", (doc_id,))
            conn.execute(
                "INSERT INTO fts_docs(doc_id, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
                (doc_id, title, body, tokens_meta),
            )
        conn.commit()

    def delete_doc(
        self,
        scope_id: ScopeId,
        doc_id: str,
        *,
        mode: ShardMode | None = None,
    ) -> None:
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        conn.execute("DELETE FROM docs WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM doc_meta WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM doc_chunks WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM doc_vectors WHERE doc_id = ?", (doc_id,))
        if not is_fts_docs_dirty(conn):
            conn.execute("DELETE FROM fts_docs WHERE doc_id = ?", (doc_id,))
        conn.commit()

    def upsert_card(
        self,
        scope_id: ScopeId,
        card: Mapping[str, Any],
        *,
        body: str = "",
        tokens_meta: str = "",
        mode: ShardMode | None = None,
    ) -> int:
        valid = self._assert_scope_match(scope_id, card.get("scope_id"))
        path_val = str(card.get("path") or "").strip()
        if not path_val:
            raise ShardError("upsert_card requires a non-empty path")
        conn = self.open_shard(valid, mode=mode)
        existing = conn.execute("SELECT rid FROM card_index WHERE path = ?", (path_val,)).fetchone()
        if existing is not None:
            rid = int(existing[0])
            conn.execute("DELETE FROM card_index WHERE rid = ?", (rid,))
            if not is_card_fts_dirty(conn):
                conn.execute("DELETE FROM card_fts WHERE rowid = ?", (rid,))
        title = str(card.get("title") or "")
        body_text = str(body or card.get("body") or "")
        tok_text = str(tokens_meta or card.get("tokens_meta") or "")
        is_priv = 0 if valid == SCOPE_PUBLIC else 1
        cur = conn.execute(
            """
            INSERT INTO card_index (
                path, uid, epic_id, card_id, epic_dir, title, status, stage, kind,
                severity, stream, stream_aliases_json, owner, agent, visibility,
                is_private, scope_id, fast_filed, source_repo, tags_json,
                owns_paths_json, depends_on_json, priority, updated, updated_epoch,
                author, provenance_tier, has_receipt, receipt_sha_valid, claimed_by,
                held, awaiting, reads_paths_json, acceptance_present, ord, mtime,
                size, body, tokens_meta
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                path_val,
                str(card.get("uid") or ""),
                str(card.get("epic_id") or ""),
                str(card.get("card_id") or ""),
                str(card.get("epic_dir") or ""),
                title,
                str(card.get("status") or "todo").lower(),
                str(card.get("stage") or ""),
                str(card.get("kind") or "task").lower(),
                str(card.get("severity") or ""),
                str(card.get("stream") or ""),
                str(card.get("stream_aliases_json") or "[]"),
                str(card.get("owner") or ""),
                str(card.get("agent") or ""),
                str(card.get("visibility") or valid),
                int(card.get("is_private", is_priv)),
                valid,
                int(bool(card.get("fast_filed", False))),
                str(card.get("source_repo") or ""),
                str(card.get("tags_json") or "[]"),
                str(card.get("owns_paths_json") or "[]"),
                str(card.get("depends_on_json") or "[]"),
                str(card.get("priority") or ""),
                str(card.get("updated") or ""),
                float(card.get("updated_epoch", 0.0)),
                str(card.get("author") or ""),
                str(card.get("provenance_tier") or "unverified_claim"),
                int(bool(card.get("has_receipt", False))),
                int(bool(card.get("receipt_sha_valid", False))),
                str(card.get("claimed_by") or ""),
                int(bool(card.get("held", False))),
                str(card.get("awaiting") or ""),
                str(card.get("reads_paths_json") or "[]"),
                int(bool(card.get("acceptance_present", False))),
                int(card.get("ord", 0)),
                int(card.get("mtime", 0)),
                int(card.get("size", 0)),
                body_text,
                tok_text,
            ),
        )
        new_rid = int(cur.lastrowid)
        if not is_card_fts_dirty(conn):
            conn.execute(
                "INSERT INTO card_fts(rowid, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
                (new_rid, title, body_text, tok_text),
            )
        self._recompute_epic_counts_conn(conn, valid)
        conn.commit()
        return new_rid

    def delete_card(
        self,
        scope_id: ScopeId,
        path: str,
        *,
        mode: ShardMode | None = None,
    ) -> None:
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        existing = conn.execute("SELECT rid FROM card_index WHERE path = ?", (path,)).fetchone()
        if existing is not None:
            rid = int(existing[0])
            conn.execute("DELETE FROM card_index WHERE rid = ?", (rid,))
            if not is_card_fts_dirty(conn):
                conn.execute("DELETE FROM card_fts WHERE rowid = ?", (rid,))
            self._recompute_epic_counts_conn(conn, valid)
            conn.commit()

    def _recompute_epic_counts_conn(self, conn: sqlite3.Connection, scope_id: ScopeId) -> None:
        conn.execute(
            """
            UPDATE epic_index SET
                todo_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir AND c.scope_id = ? AND c.status = 'todo'),
                in_progress_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir AND c.scope_id = ? AND c.status = 'in_progress'),
                blocked_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir AND c.scope_id = ? AND c.status = 'blocked'),
                done_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir AND c.scope_id = ? AND c.status = 'done'),
                total_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir AND c.scope_id = ?)
            WHERE scope_id = ?
            """,
            (scope_id, scope_id, scope_id, scope_id, scope_id, scope_id),
        )

    def upsert_epic(
        self,
        scope_id: ScopeId,
        epic: Mapping[str, Any],
        *,
        mode: ShardMode | None = None,
    ) -> None:
        valid = self._assert_scope_match(scope_id, epic.get("scope_id"))
        epic_dir = str(epic.get("epic_dir") or "").strip()
        if not epic_dir:
            raise ShardError("upsert_epic requires a non-empty epic_dir")
        conn = self.open_shard(valid, mode=mode)
        is_priv = 0 if valid == SCOPE_PUBLIC else 1
        conn.execute(
            """
            INSERT OR REPLACE INTO epic_index (
                epic_dir, epic_id, title, status, is_private, scope_id,
                stream_kind, stream_id, stream_aliases_json,
                todo_count, in_progress_count, blocked_count, done_count, total_count,
                mtime, size
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 0, ?, ?)
            """,
            (
                epic_dir,
                str(epic.get("epic_id") or ""),
                str(epic.get("title") or ""),
                str(epic.get("status") or "active"),
                int(epic.get("is_private", is_priv)),
                valid,
                str(epic.get("stream_kind") or ""),
                str(epic.get("stream_id") or ""),
                str(epic.get("stream_aliases_json") or "[]"),
                int(epic.get("mtime", 0)),
                int(epic.get("size", 0)),
            ),
        )
        self._recompute_epic_counts_conn(conn, valid)
        conn.commit()

    def upsert_edge(
        self,
        scope_id: ScopeId,
        src_id: str,
        dst_id: str,
        rel: str,
        weight: float = 1.0,
        *,
        target_scope: ScopeId | None = None,
        mode: ShardMode | None = None,
    ) -> None:
        """Materialize a downward-only (PRIV-06) edge strictly inside ``scope_id``'s shard."""
        valid = validate_scope_id(scope_id)
        tgt = valid if target_scope is None else validate_scope_id(target_scope)
        if not self._lattice.allows_downward_ref(valid, tgt):
            raise ScopeViolationError(
                f"PRIV-06 forbids edge from {valid!r} to higher/incomparable scope {tgt!r}"
            )
        conn = self.open_shard(valid, mode=mode)
        conn.execute(
            "INSERT OR REPLACE INTO shard_edges(src_id, dst_id, rel, weight, target_scope) VALUES (?, ?, ?, ?, ?)",
            (str(src_id), str(dst_id), str(rel), float(weight), tgt),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Query Tokenizers & Scope-Invariant RRF Fusion
# ---------------------------------------------------------------------------


def tokenize_fts5_query(query: str) -> str:
    """Safely convert a natural-language query into an OR-joined FTS5 expression."""
    raw = str(query or "").strip()
    if not raw:
        return ""
    tokens: list[str] = []
    seen: set[str] = set()
    for part in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", raw):
        norm = part.lower().strip("._-")
        if not norm or norm in seen:
            continue
        seen.add(norm)
        tokens.append('"' + norm.replace('"', '""') + '"')
        if len(tokens) >= MAX_QUERY_TOKENS:
            break
    return " OR ".join(tokens)


def card_fts_match_expr(query: str) -> str:
    """AND-of-prefix-terms FTS5 expression for card search; hostile syntax quoted away."""
    raw = str(query or "").strip()
    if not raw:
        return ""
    terms: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"\s+", raw):
        cleaned = part.strip("\"'()[]{}*^+:")
        if not cleaned or not re.search(r"\w", cleaned, re.UNICODE):
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        terms.append('"' + cleaned.replace('"', '""') + '"*')
        if len(terms) >= MAX_QUERY_TOKENS:
            break
    return " AND ".join(terms)


def _visible_unlocked_shards(
    provider: RecallShardProvider,
    viewer: ViewerContext,
) -> list[ScopeId]:
    scopes = sorted(viewer.visible)
    if viewer.is_static_export:
        scopes = [s for s in scopes if s == SCOPE_PUBLIC]
    return [s for s in scopes if provider.is_unlocked(s)]


def _query_single_shard_docs(
    conn: sqlite3.Connection,
    scope_id: ScopeId,
    *,
    fts_query: str,
    epic: str | None,
    reviewed_only: bool,
    per_shard_limit: int,
) -> list[dict[str, Any]]:
    """Query strictly one shard and return ranked doc hits with shard-local BM25."""
    fts_mode = _get_meta(conn, "fts_mode", "fts5")
    epic_filter = str(epic or "").strip()
    hits_by_id: dict[str, tuple[float, str]] = {}

    if fts_query:
        ensure_fts_docs_ready(conn)
        if fts_mode == "fts5":
            sql = (
                "SELECT doc_id, bm25(fts_docs, 0.0, 2.0, 1.0, 1.5) AS raw_bm25, "
                "snippet(fts_docs, 2, '[', ']', '...', 14) AS snip "
                "FROM fts_docs WHERE fts_docs MATCH ? "
                "ORDER BY raw_bm25 ASC, doc_id ASC LIMIT ?"
            )
            for row in conn.execute(sql, (fts_query, per_shard_limit)).fetchall():
                did = str(row["doc_id"])
                raw_bm25 = float(row["raw_bm25"])
                snip = str(row["snip"] or "")
                prev = hits_by_id.get(did)
                if prev is None or raw_bm25 < prev[0]:
                    hits_by_id[did] = (raw_bm25, snip)
        else:
            plain_tokens = [
                tok.strip('"').replace('""', '"').lower()
                for tok in fts_query.split(" OR ")
                if tok.strip('"')
            ][:8]
            if plain_tokens:
                like_clauses = " OR ".join(
                    "(LOWER(title) LIKE ? OR LOWER(body) LIKE ? OR LOWER(tokens_meta) LIKE ?)"
                    for _ in plain_tokens
                )
                params: list[Any] = []
                for tok in plain_tokens:
                    pat = f"%{tok}%"
                    params.extend([pat, pat, pat])
                rows = conn.execute(
                    f"SELECT doc_id, title, body FROM fts_docs WHERE {like_clauses} LIMIT ?",
                    (*params, per_shard_limit),
                ).fetchall()
                for row in rows:
                    did = str(row["doc_id"])
                    hay = f"{row['title']} {row['body']}".lower()
                    matched = sum(1 for tok in plain_tokens if tok in hay)
                    raw_bm25 = -float(max(1, matched))
                    snip = str(row["body"] or row["title"] or "")[:160]
                    hits_by_id[did] = (raw_bm25, snip)

    if not hits_by_id:
        return []

    placeholders = ", ".join("?" for _ in hits_by_id)
    doc_rows = conn.execute(
        f"SELECT * FROM docs WHERE doc_id IN ({placeholders})",
        list(hits_by_id.keys()),
    ).fetchall()
    ranked: list[dict[str, Any]] = []
    for drow in doc_rows:
        # Defense-in-depth: never return a doc whose scope_id differs from shard scope_id.
        if str(drow["scope_id"]) != scope_id:
            continue
        if reviewed_only and str(drow["review_status"]) != "reviewed":
            continue
        if epic_filter and str(drow["epic_id"]) != epic_filter and epic_filter not in str(drow["rel_path"]):
            continue
        did = str(drow["doc_id"])
        raw_bm25, snip = hits_by_id[did]
        ranked.append(
            {
                "doc_id": did,
                "kind": str(drow["kind"]),
                "epic_id": str(drow["epic_id"]),
                "card_id": str(drow["card_id"]),
                "status": str(drow["status"]),
                "visibility": str(drow["visibility"]),
                "scope_id": scope_id,
                "is_private": bool(drow["is_private"]),
                "standing": bool(drow["standing"]),
                "updated_epoch": float(drow["updated_epoch"]),
                "rel_path": str(drow["rel_path"]),
                "title": str(drow["title"]),
                "snippet": snip or str(drow["title"]),
                "review_status": str(drow["review_status"]),
                "provenance_tier": str(drow["provenance_tier"]),
                "author": str(drow["author"]),
                "raw_bm25": raw_bm25,
            }
        )
    ranked.sort(key=lambda item: (item["raw_bm25"], -item["updated_epoch"], item["doc_id"]))
    return ranked


def query_visible_shards(
    provider: RecallShardProvider,
    viewer: ViewerContext,
    query: str,
    *,
    top_k: int = 12,
    epic: str | None = None,
    reviewed_only: bool = False,
    rrf_k: int = DEFAULT_RRF_K,
    mode: ShardMode | None = None,
) -> dict[str, Any]:
    """Query strictly visible, unlocked shards and fuse via scope-invariant RRF.

    For each shard ``s`` in ``visible_shards``:
      - Hidden/locked scopes are NEVER opened.
      - BM25 scores and ranks are computed strictly inside shard ``s``.
      - RRF contribution is ``1.0 / (rrf_k + rank_in_shard_s)`` (no global
        ``max_pos_bm25`` normalization).
      - Final order breaks ties deterministically on ``(-score, -updated_epoch, doc_id)``.
    """
    eff_top_k = max(1, int(top_k))
    eff_rrf_k = max(1, int(rrf_k))
    visible_shards = _visible_unlocked_shards(provider, viewer)
    fts_query = tokenize_fts5_query(query)
    if not visible_shards or not fts_query:
        return {
            "query": query,
            "results": [],
            "meta": {
                "visible_scopes": visible_shards,
                "viewer_clearance_hash": viewer.viewer_clearance_hash,
                "rrf_k": eff_rrf_k,
                "total_hits": 0,
                "shards_queried": len(visible_shards) if fts_query else 0,
                "fusion": "scope_invariant_rrf",
            },
        }

    per_shard_limit = max(eff_top_k * 6, 60)
    fused: dict[str, dict[str, Any]] = {}
    for scope_id in visible_shards:
        conn = provider.open_shard(scope_id, mode=mode)
        shard_hits = _query_single_shard_docs(
            conn,
            scope_id,
            fts_query=fts_query,
            epic=epic,
            reviewed_only=reviewed_only,
            per_shard_limit=per_shard_limit,
        )
        for rank_idx, item in enumerate(shard_hits, start=1):
            rrf_contrib = 1.0 / float(eff_rrf_k + rank_idx)
            did = item["doc_id"]
            existing = fused.get(did)
            if existing is None:
                entry = dict(item)
                entry["shard_rank"] = rank_idx
                entry["score"] = rrf_contrib
                entry["rrf_score"] = rrf_contrib
                fused[did] = entry
            else:
                existing["score"] = float(existing["score"]) + rrf_contrib
                existing["rrf_score"] = float(existing["rrf_score"]) + rrf_contrib

    ordered = sorted(
        fused.values(),
        key=lambda item: (-float(item["score"]), -float(item["updated_epoch"]), str(item["doc_id"])),
    )[:eff_top_k]
    return {
        "query": query,
        "results": ordered,
        "meta": {
            "visible_scopes": visible_shards,
            "viewer_clearance_hash": viewer.viewer_clearance_hash,
            "rrf_k": eff_rrf_k,
            "total_hits": len(ordered),
            "shards_queried": len(visible_shards),
            "fusion": "scope_invariant_rrf",
        },
    }


def search_cards_visible_shards(
    provider: RecallShardProvider,
    viewer: ViewerContext,
    query: str = "",
    *,
    epic: str | None = None,
    statuses: Sequence[str] | None = None,
    kind: str | None = None,
    limit: int = 30,
    rrf_k: int = DEFAULT_RRF_K,
    mode: ShardMode | None = None,
) -> dict[str, Any]:
    """Search structured cards strictly across visible, unlocked shards.

    When ``query`` is empty (structured ``find``), ``card_fts`` is NOT touched
    or rebuilt — preserving fast latency after Python 3.10 ``gzip_bundle``
    restore. When ``query`` is non-empty, ``ensure_card_fts_ready()`` runs
    lazily per visible shard.
    """
    eff_limit = max(1, int(limit))
    eff_rrf_k = max(1, int(rrf_k))
    visible_shards = _visible_unlocked_shards(provider, viewer)
    fts_expr = card_fts_match_expr(query)
    use_fts = bool(fts_expr)
    norm_statuses = [str(s).strip().lower() for s in statuses] if statuses else None

    if not visible_shards:
        return {
            "query": query,
            "matches": [],
            "indexed_cards": 0,
            "truncated": False,
            "meta": {
                "visible_scopes": [],
                "viewer_clearance_hash": viewer.viewer_clearance_hash,
                "shards_queried": 0,
                "fts_used": use_fts,
            },
        }

    total_indexed = 0
    matches_by_uid: dict[str, dict[str, Any]] = {}
    for scope_id in visible_shards:
        conn = provider.open_shard(scope_id, mode=mode)
        total_indexed += int(
            conn.execute("SELECT COUNT(*) FROM card_index WHERE scope_id = ?", (scope_id,)).fetchone()[0]
        )
        clauses = ["c.scope_id = ?"]
        params: list[Any] = [scope_id]
        if epic:
            ep_base = str(epic).strip().replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            clauses.append("(lower(c.epic_id) = lower(?) OR lower(c.epic_dir) = lower(?))")
            params.extend([ep_base, str(epic).strip()])
        if norm_statuses:
            clauses.append(f"c.status IN ({', '.join('?' for _ in norm_statuses)})")
            params.extend(norm_statuses)
        if kind:
            clauses.append("c.kind = lower(?)")
            params.append(str(kind).strip())
        where_sql = " AND ".join(clauses)

        if use_fts:
            ensure_card_fts_ready(conn)
            fts_mode = _get_meta(conn, "fts_mode", "fts5")
            if fts_mode == "fts5":
                sql = (
                    f"SELECT c.*, bm25(card_fts, 2.0, 1.0, 1.5) AS raw_bm25 "
                    f"FROM card_fts JOIN card_index c ON c.rid = card_fts.rowid "
                    f"WHERE card_fts MATCH ? AND {where_sql} "
                    f"ORDER BY raw_bm25 ASC, c.updated_epoch DESC, c.uid ASC LIMIT ?"
                )
                rows = conn.execute(sql, [fts_expr, *params, max(eff_limit * 4, 60)]).fetchall()
            else:
                tokens = [t.strip('"').rstrip("*").lower() for t in fts_expr.split(" AND ") if t.strip()]
                like_sql = " AND ".join(
                    "(LOWER(c.title) LIKE ? OR LOWER(c.body) LIKE ? OR LOWER(c.tokens_meta) LIKE ?)"
                    for _ in tokens
                )
                like_params: list[Any] = []
                for tok in tokens:
                    pat = f"%{tok}%"
                    like_params.extend([pat, pat, pat])
                sql = (
                    f"SELECT c.*, -1.0 AS raw_bm25 FROM card_index c "
                    f"WHERE {where_sql} AND {like_sql} "
                    f"ORDER BY c.updated_epoch DESC, c.uid ASC LIMIT ?"
                )
                rows = conn.execute(sql, [*params, *like_params, max(eff_limit * 4, 60)]).fetchall()
        else:
            sql = (
                f"SELECT c.*, 0.0 AS raw_bm25 FROM card_index c "
                f"WHERE {where_sql} "
                f"ORDER BY c.updated_epoch DESC, {_CARD_SEVERITY_ORDER_SQL}, c.epic_dir, c.ord, c.card_id "
                f"LIMIT ?"
            )
            rows = conn.execute(sql, [*params, eff_limit + 1]).fetchall()

        for rank_idx, row in enumerate(rows, start=1):
            uid = str(row["uid"] or row["path"])
            rrf_score = (1.0 / float(eff_rrf_k + rank_idx)) if use_fts else 0.0
            entry = {
                "uid": str(row["uid"]),
                "epic_id": str(row["epic_id"]),
                "card_id": str(row["card_id"]),
                "epic_dir": str(row["epic_dir"]),
                "path": str(row["path"]),
                "title": str(row["title"]),
                "status": str(row["status"]),
                "stage": str(row["stage"]),
                "kind": str(row["kind"]),
                "severity": str(row["severity"]),
                "stream": str(row["stream"]),
                "owner": str(row["owner"]),
                "agent": str(row["agent"]),
                "scope_id": scope_id,
                "private": bool(row["is_private"]),
                "updated_epoch": float(row["updated_epoch"]),
                "raw_bm25": float(row["raw_bm25"]),
                "score": rrf_score,
            }
            prev = matches_by_uid.get(uid)
            if prev is None:
                matches_by_uid[uid] = entry
            elif use_fts:
                prev["score"] = float(prev["score"]) + rrf_score

    if use_fts:
        ordered = sorted(
            matches_by_uid.values(),
            key=lambda m: (-float(m["score"]), -float(m["updated_epoch"]), str(m["uid"])),
        )
    else:
        ordered = sorted(
            matches_by_uid.values(),
            key=lambda m: (-float(m["updated_epoch"]), str(m["epic_dir"]), str(m["card_id"]), str(m["uid"])),
        )
    truncated = len(ordered) > eff_limit
    return {
        "query": query,
        "matches": ordered[:eff_limit],
        "indexed_cards": total_indexed,
        "truncated": truncated,
        "meta": {
            "visible_scopes": visible_shards,
            "viewer_clearance_hash": viewer.viewer_clearance_hash,
            "shards_queried": len(visible_shards),
            "fts_used": use_fts,
        },
    }


def aggregate_epic_index(
    provider: RecallShardProvider,
    viewer: ViewerContext,
    *,
    status: str | None = None,
    include_complete: bool = False,
    mode: ShardMode | None = None,
) -> dict[str, Any]:
    """Aggregate ``epic_index`` totals strictly across visible, unlocked shards.

    Each shard counts ONLY cards with ``scope_id == shard_scope``. Hidden-scope
    cards are never read or counted, eliminating cardinality side-channels.
    """
    closed_statuses = frozenset(
        {"complete", "completed", "superseded", "closed", "archived", "investigation-record"}
    )
    wanted = [s for s in re.split(r"[,\s]+", str(status or "").strip().lower()) if s]
    visible_shards = _visible_unlocked_shards(provider, viewer)
    if not visible_shards:
        return {
            "epics": [],
            "indexed_epics": 0,
            "indexed_cards": 0,
            "meta": {
                "visible_scopes": [],
                "viewer_clearance_hash": viewer.viewer_clearance_hash,
                "shards_queried": 0,
            },
        }

    epics_merged: dict[str, dict[str, Any]] = {}
    counts_by_epic: dict[str, dict[str, int]] = {}
    indexed_cards = 0

    for scope_id in visible_shards:
        conn = provider.open_shard(scope_id, mode=mode)
        # Count strictly cards owned by this shard's scope_id
        for crow in conn.execute(
            "SELECT epic_dir, status, COUNT(*) AS cnt FROM card_index WHERE scope_id = ? GROUP BY epic_dir, status",
            (scope_id,),
        ).fetchall():
            ed = str(crow["epic_dir"])
            st_key = str(crow["status"]).lower()
            cnt = int(crow["cnt"])
            indexed_cards += cnt
            bucket = counts_by_epic.setdefault(
                ed,
                {"todo": 0, "in_progress": 0, "blocked": 0, "done": 0, "total": 0},
            )
            bucket["total"] += cnt
            if st_key in bucket:
                bucket[st_key] += cnt

        for erow in conn.execute(
            "SELECT * FROM epic_index WHERE scope_id = ? ORDER BY epic_dir",
            (scope_id,),
        ).fetchall():
            ed = str(erow["epic_dir"])
            ep_status = str(erow["status"]).strip().lower()
            if wanted:
                if ep_status not in wanted:
                    continue
            elif not include_complete and ep_status in closed_statuses:
                continue
            if ed not in epics_merged:
                epics_merged[ed] = {
                    "epic_id": str(erow["epic_id"]),
                    "epic_dir": ed,
                    "title": str(erow["title"]),
                    "status": str(erow["status"]),
                    "private": bool(erow["is_private"]),
                    "scope_id": scope_id,
                    "stream_kind": str(erow["stream_kind"]),
                    "stream_id": str(erow["stream_id"]),
                    "visible_scopes_contributing": [scope_id],
                }
            else:
                if scope_id not in epics_merged[ed]["visible_scopes_contributing"]:
                    epics_merged[ed]["visible_scopes_contributing"].append(scope_id)

    epics_out: list[dict[str, Any]] = []
    for ed in sorted(epics_merged.keys()):
        entry = epics_merged[ed]
        b = counts_by_epic.get(ed, {"todo": 0, "in_progress": 0, "blocked": 0, "done": 0, "total": 0})
        open_n = b["todo"] + b["in_progress"] + b["blocked"]
        epics_out.append(
            {
                **entry,
                "open": open_n,
                "todo": b["todo"],
                "in_progress": b["in_progress"],
                "blocked": b["blocked"],
                "done": b["done"],
                "total": b["total"],
            }
        )

    return {
        "epics": epics_out,
        "indexed_epics": len(epics_out),
        "indexed_cards": indexed_cards,
        "meta": {
            "visible_scopes": visible_shards,
            "viewer_clearance_hash": viewer.viewer_clearance_hash,
            "shards_queried": len(visible_shards),
        },
    }


__all__ = [
    "BINARY_MAGIC",
    "CODEC_BINARY",
    "CODEC_GZIP_BUNDLE",
    "DEFAULT_OPAQUE_PREFIX",
    "DEFAULT_RRF_K",
    "GZIP_BUNDLE_MAGIC",
    "InMemoryOpaqueShardStore",
    "OpaqueShardStore",
    "RecallShardProvider",
    "SHARDS_REL_DIR",
    "SHARD_FTS_TABLES",
    "SHARD_ROW_TABLES",
    "SHARD_SCHEMA_VERSION",
    "ShardCodec",
    "ShardCodecError",
    "ShardError",
    "ShardMode",
    "ShardSecurityError",
    "SqliteRecallShardProvider",
    "StoreBackedOpaqueShardStore",
    "aggregate_epic_index",
    "card_fts_match_expr",
    "deserialize_shard",
    "deserialize_shard_binary",
    "deserialize_shard_gzip_bundle",
    "ensure_card_fts_ready",
    "ensure_fts_docs_ready",
    "init_shard_schema",
    "is_card_fts_dirty",
    "is_fts_docs_dirty",
    "query_visible_shards",
    "scope_shard_hash",
    "search_cards_visible_shards",
    "select_shard_codec",
    "serialize_shard",
    "serialize_shard_binary",
    "serialize_shard_gzip_bundle",
    "supports_sqlite_binary_codec",
    "tokenize_fts5_query",
]
