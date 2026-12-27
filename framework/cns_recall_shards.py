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
import io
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
        ArtifactEntry,
        ArtifactNotFoundError,
        ArtifactStoreProvider,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        DEFAULT_SCOPE_LATTICE,
        Locked,
        ObjRef,
        PathEscapeError,
        Readable,
        Redacted,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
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
        ArtifactEntry,
        ArtifactNotFoundError,
        ArtifactStoreProvider,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        DEFAULT_SCOPE_LATTICE,
        Locked,
        ObjRef,
        PathEscapeError,
        Readable,
        Redacted,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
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
INGEST_META_PREFIX: str = "ingest_sig:"
CONSOLIDATION_META_PREFIX: str = "consolidation_pruned:"
EPISODIC_DIGEST_KIND: str = "episodic_digest"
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
        source TEXT NOT NULL DEFAULT 'organic',
        organic_hits REAL NOT NULL DEFAULT 0.0,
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
    (``purge_shard`` overwrites per-scope blobs with a purge tombstone).

    Each scope's opaque shard blob (``.shard``) and per-scope marker
    (``.scope.json``) are stored strictly under that scope's own ``scope_id`` —
    there is NO shared ``manifest.json`` under ``local_private`` — so viewers
    lacking ``local_private`` (e.g. ``{"public"}`` or ``{"mount:client_a"}``)
    can save, load, purge, and list their own shards with zero
    ``ArtifactLockedError``.
    """

    def __init__(
        self,
        store: ArtifactStoreProvider,
        *,
        prefix: str = DEFAULT_OPAQUE_PREFIX,
        backend: str | None = None,
        mount: str | None = None,
        manifest_scope: ScopeId | None = None,
        viewer: ViewerContext | None = None,
    ) -> None:
        self._store = store
        caps = store.capabilities()
        self._backend = str(backend or caps.backend_id or DEFAULT_BACKEND)
        self._mount = str(mount or getattr(store, "mount_id", None) or DEFAULT_MOUNT)
        clean_prefix = str(prefix or DEFAULT_OPAQUE_PREFIX).strip().strip("/")
        if not clean_prefix or ".." in clean_prefix or "\\" in clean_prefix:
            raise ShardSecurityError(f"Invalid opaque shard prefix: {prefix!r}")
        self._prefix = clean_prefix
        # Kept only for signature compatibility; never used for shared manifests.
        self._manifest_scope: ScopeId | None = (
            validate_scope_id(manifest_scope) if manifest_scope is not None else None
        )
        self._viewer = viewer
        self._known_scopes: set[ScopeId] = set()

    def _blob_ref(self, scope_id: ScopeId) -> ObjRef:
        return ObjRef(
            backend=self._backend,
            mount=self._mount,
            logical_key=f"{self._prefix}/{scope_shard_hash(scope_id)}.shard",
        )

    def _scope_meta_ref(self, scope_id: ScopeId) -> ObjRef:
        return ObjRef(
            backend=self._backend,
            mount=self._mount,
            logical_key=f"{self._prefix}/{scope_shard_hash(scope_id)}.scope.json",
        )

    def _viewer_for_scope(self, scope_id: ScopeId) -> ViewerContext:
        if self._viewer is not None:
            return self._viewer
        return ViewerContext(
            viewer_id="opaque-shard-store",
            visible=frozenset({scope_id}),
        )

    def _list_viewer(self) -> ViewerContext:
        if self._viewer is not None:
            return self._viewer
        fallback_scopes = set(self._known_scopes) | {
            SCOPE_PUBLIC,
            SCOPE_REPO_PRIVATE,
            SCOPE_LOCAL_PRIVATE,
        }
        return ViewerContext(
            viewer_id="opaque-shard-store",
            visible=frozenset(fallback_scopes),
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
        entry_meta = dict(meta or {})
        marker = {
            "format": "cns_opaque_shard_entry",
            "version": 1,
            "scope_id": valid,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "size_bytes": len(raw),
            "meta": entry_meta,
            "purged": False,
        }
        self._store.write_blob(
            self._scope_meta_ref(valid),
            _canonical_json_bytes(marker),
            expected_version=UNCONDITIONAL,
            scope_id=valid,
            mode=0o600,
        )
        self._known_scopes.add(valid)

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
        self._store.write_blob(
            self._scope_meta_ref(valid),
            _PURGED_TOMBSTONE,
            expected_version=UNCONDITIONAL,
            scope_id=valid,
            mode=0o600,
        )
        self._known_scopes.discard(valid)

    def _read_scope_marker(self, ref: ObjRef, viewer: ViewerContext) -> ScopeId | None:
        try:
            res = self._store.read_blob(ref, viewer=viewer)
        except ArtifactNotFoundError:
            return None
        if isinstance(res, (Locked, Redacted)):
            return None
        if not isinstance(res, Readable):
            return None
        raw = res.as_bytes()
        if not raw or raw == _PURGED_TOMBSTONE:
            return None
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(parsed, dict) or parsed.get("purged") is True:
            return None
        raw_sc = parsed.get("scope_id")
        try:
            sc = validate_scope_id(raw_sc)
        except ScopeViolationError:
            return None
        if validate_scope_id(res.scope_id) != sc:
            return None
        if self._viewer is not None and not self._viewer.can_see(sc):
            return None
        return sc

    def list_stored_scopes(self) -> list[ScopeId]:
        viewer = self._list_viewer()
        if not viewer.visible:
            return []
        discovered: set[ScopeId] = set()
        entries = self._store.list_refs(self._prefix, viewer=viewer, recursive=True)
        for entry in entries:
            if not entry.ref.logical_key.endswith(".scope.json"):
                continue
            try:
                entry_sc = validate_scope_id(entry.scope_id)
            except ScopeViolationError:
                continue
            if self._viewer is not None and not self._viewer.can_see(entry_sc):
                continue
            sc = self._read_scope_marker(entry.ref, viewer)
            if sc is not None and sc == entry_sc:
                discovered.add(sc)
        # Also verify scopes recorded on this instance (covers stores whose list_refs
        # may filter or remap dot-prefixed paths).
        for known_sc in list(self._known_scopes):
            if known_sc in discovered:
                continue
            if self._viewer is not None and not self._viewer.can_see(known_sc):
                continue
            sc = self._read_scope_marker(self._scope_meta_ref(known_sc), self._viewer_for_scope(known_sc))
            if sc is not None:
                discovered.add(sc)
        return sorted(discovered)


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


def _ensure_edge_reinforcement_columns(conn: sqlite3.Connection) -> bool:
    """Idempotently add ``source`` and ``organic_hits`` columns to ``edge_reinforcement``.

    Returns ``True`` if any column was added, ``False`` otherwise (including
    read-only shards where ``ALTER TABLE`` fails safely).
    """
    try:
        cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(edge_reinforcement)").fetchall()}
    except sqlite3.OperationalError:
        return False
    if not cols:
        return False
    added = False
    try:
        if "source" not in cols:
            conn.execute("ALTER TABLE edge_reinforcement ADD COLUMN source TEXT NOT NULL DEFAULT 'organic'")
            added = True
        if "organic_hits" not in cols:
            conn.execute("ALTER TABLE edge_reinforcement ADD COLUMN organic_hits REAL NOT NULL DEFAULT 0.0")
            added = True
    except sqlite3.OperationalError:
        return False
    return added


def init_shard_schema(conn: sqlite3.Connection, scope_id: ScopeId) -> None:
    """Create all per-scope recall shard tables and validate scope binding.

    Skips metadata writes and ``commit()`` when the schema and metadata are
    already initialized so read-only shard opens leave disk files 100%
    byte-for-byte immutable.
    """
    valid = validate_scope_id(scope_id)
    existing_tables = {
        str(r[0])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
    }
    schema_missing = not (set(SHARD_ROW_TABLES) <= existing_tables and set(SHARD_FTS_TABLES) <= existing_tables)
    dirty = False
    if schema_missing:
        for stmt in _SHARD_CORE_DDL:
            conn.execute(stmt)
        fts_mode = _create_fts_tables(conn)
        dirty = True
    else:
        fts_mode = _get_meta(conn, "fts_mode", "") or "fts5"
        if _ensure_edge_reinforcement_columns(conn):
            dirty = True
    existing_scope = _get_meta(conn, "scope_id", "")
    if existing_scope and existing_scope != valid:
        raise ScopeViolationError(
            f"Recall shard scope mismatch: shard belongs to {existing_scope!r}, requested {valid!r}"
        )
    if not existing_scope:
        _set_meta(conn, "scope_id", valid)
        dirty = True
    if _get_meta(conn, "schema_version", "") != SHARD_SCHEMA_VERSION:
        _set_meta(conn, "schema_version", SHARD_SCHEMA_VERSION)
        dirty = True
    if not _get_meta(conn, "fts_mode", ""):
        _set_meta(conn, "fts_mode", fts_mode)
        dirty = True
    if not _get_meta(conn, "fts_docs_dirty", ""):
        _set_meta(conn, "fts_docs_dirty", "0")
        dirty = True
    if not _get_meta(conn, "card_fts_dirty", ""):
        _set_meta(conn, "card_fts_dirty", "0")
        dirty = True
    if dirty:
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
        with gzip.GzipFile(fileobj=io.BytesIO(data[len(GZIP_BUNDLE_MAGIC) :]), mode="rb") as gzf:
            decompressed = gzf.read(MAX_BUNDLE_UNCOMPRESSED_BYTES + 1)
    except Exception as exc:  # noqa: BLE001
        raise ShardCodecError(f"Failed to decompress gzip_bundle shard: {exc}") from exc
    if len(decompressed) > MAX_BUNDLE_UNCOMPRESSED_BYTES:
        raise ShardCodecError(
            f"Decompressed shard bundle exceeds safety cap ({MAX_BUNDLE_UNCOMPRESSED_BYTES} bytes)"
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

    def list_known_scopes(self) -> set[ScopeId]:
        """Return known scope IDs across open connections, opaque storage, and disk shards.

        Disk shards are inspected strictly read-only without mutating files or
        polluting ``opened_scopes_history()``.
        """
        scopes: set[ScopeId] = set(self._conns.keys())
        if self._opaque_store is not None:
            for sc in self._opaque_store.list_stored_scopes():
                scopes.add(validate_scope_id(sc))
        if self._allow_plaintext_disk_index and self._shard_dir is not None:
            if _validate_existing_shard_dir_no_symlink(self._shard_dir, repo_root=self._repo_root):
                resolved_dir = self._shard_dir.resolve()
                for db_path in sorted(resolved_dir.glob("*.sqlite")):
                    if os.path.islink(str(db_path)) or db_path.is_symlink() or not db_path.is_file():
                        continue
                    try:
                        resolved_db = db_path.resolve()
                    except OSError:
                        continue
                    if not resolved_db.is_relative_to(resolved_dir):
                        continue
                    ro_conn: sqlite3.Connection | None = None
                    try:
                        ro_conn = sqlite3.connect(
                            f"{resolved_db.as_uri()}?mode=ro",
                            uri=True,
                            timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0,
                            check_same_thread=False,
                        )
                        if hasattr(ro_conn, "enable_load_extension"):
                            ro_conn.enable_load_extension(False)
                        row = ro_conn.execute(
                            "SELECT value FROM shard_meta WHERE key = 'scope_id'"
                        ).fetchone()
                        if row is not None and row[0]:
                            candidate = validate_scope_id(str(row[0]))
                            if scope_shard_hash(candidate) == db_path.stem:
                                scopes.add(candidate)
                    except (sqlite3.Error, OSError, ValueError):
                        continue
                    finally:
                        if ro_conn is not None:
                            try:
                                ro_conn.close()
                            except Exception:
                                pass
        return scopes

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

    # --- Per-Doc Content-Hash Ingest Tracking & Full-Table Eviction (S3-03) ---

    def get_ingest_state(
        self,
        scope_id: ScopeId,
        *,
        mode: ShardMode | None = None,
    ) -> dict[str, dict[str, str]]:
        """Return persisted ``{ref_uri: {doc_id, content_hash, version_token}}`` for ``scope_id``."""
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        rows = conn.execute(
            "SELECT key, value FROM shard_meta WHERE key LIKE ?",
            (f"{INGEST_META_PREFIX}%",),
        ).fetchall()
        out: dict[str, dict[str, str]] = {}
        for row in rows:
            ref_uri = str(row["key"])[len(INGEST_META_PREFIX) :]
            try:
                parsed = json.loads(str(row["value"]))
            except ValueError:
                continue
            if isinstance(parsed, dict):
                entry_meta = {
                    "doc_id": str(parsed.get("doc_id") or ""),
                    "content_hash": str(parsed.get("content_hash") or ""),
                    "version_token": str(parsed.get("version_token") or ""),
                }
                if parsed.get("card_path"):
                    entry_meta["card_path"] = str(parsed["card_path"])
                out[ref_uri] = entry_meta
        return out

    def set_ingest_state(
        self,
        scope_id: ScopeId,
        ref_uri: str,
        *,
        doc_id: str,
        content_hash: str,
        version_token: str,
        card_path: str | None = None,
        mode: ShardMode | None = None,
    ) -> None:
        """Persist per-doc ``(ref_uri, content_hash, version_token)`` in ``shard_meta``."""
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        meta_obj: dict[str, str] = {
            "doc_id": str(doc_id),
            "ref_uri": str(ref_uri),
            "content_hash": str(content_hash),
            "version_token": str(version_token),
        }
        if card_path:
            meta_obj["card_path"] = str(card_path)
        payload = json.dumps(
            meta_obj,
            sort_keys=True,
            separators=(",", ":"),
        )
        _set_meta(conn, f"{INGEST_META_PREFIX}{ref_uri}", payload)
        conn.commit()

    def remove_ingest_state(
        self,
        scope_id: ScopeId,
        ref_uri: str,
        *,
        mode: ShardMode | None = None,
    ) -> str | None:
        """Delete ``ingest_sig:<ref_uri>`` from ``shard_meta`` and return the prior ``doc_id``."""
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        key = f"{INGEST_META_PREFIX}{ref_uri}"
        row = conn.execute("SELECT value FROM shard_meta WHERE key = ?", (key,)).fetchone()
        prior_doc_id: str | None = None
        if row is not None:
            try:
                parsed = json.loads(str(row["value"]))
                if isinstance(parsed, dict) and parsed.get("doc_id"):
                    prior_doc_id = str(parsed["doc_id"])
            except ValueError:
                pass
            conn.execute("DELETE FROM shard_meta WHERE key = ?", (key,))
            conn.commit()
        return prior_doc_id

    def upsert_episodic_digest(
        self,
        scope_id: ScopeId,
        digest_doc: Mapping[str, Any],
        *,
        pruned_records: Sequence[Mapping[str, Any]] = (),
        meta: Mapping[str, Any] | None = None,
        consolidated_at: str = "",
        mode: ShardMode | None = None,
    ) -> str:
        """Persist a consolidated episodic digest and non-destructive pruning state in one scope shard."""
        valid = self._assert_scope_match(scope_id, digest_doc.get("scope_id"))
        doc_id = str(digest_doc.get("doc_id") or "").strip()
        if not doc_id:
            raise ShardError("upsert_episodic_digest requires a non-empty doc_id")
        doc_payload = dict(digest_doc)
        doc_payload["scope_id"] = valid
        doc_payload.setdefault("kind", EPISODIC_DIGEST_KIND)
        doc_payload.setdefault("status", "consolidated")
        doc_payload.setdefault("visibility", valid)
        doc_payload.setdefault("is_private", 0 if valid == SCOPE_PUBLIC else 1)
        body = str(doc_payload.get("body") or "")
        title = str(doc_payload.get("title") or "")
        tokens_meta = str(doc_payload.get("tokens_meta") or "")
        chunk_entries = [
            {
                "chunk_idx": 0,
                "title": title,
                "body": body,
                "tokens_meta": tokens_meta,
            }
        ]
        eff_meta = dict(meta or {})
        eff_meta.setdefault("scope_id", valid)
        eff_meta.setdefault("kind", EPISODIC_DIGEST_KIND)
        if consolidated_at:
            eff_meta.setdefault("consolidated_at", consolidated_at)
        self.upsert_doc(
            valid,
            doc_payload,
            meta=eff_meta,
            chunks=chunk_entries,
            mode=mode,
        )
        conn = self.open_shard(valid, mode=mode)
        meta_key = f"{CONSOLIDATION_META_PREFIX}{scope_shard_hash(valid)}"
        existing_raw = _get_meta(conn, meta_key, "")
        existing_state: dict[str, Any] = {}
        if existing_raw:
            try:
                parsed = json.loads(existing_raw)
                if isinstance(parsed, dict):
                    existing_state = parsed
            except ValueError:
                existing_state = {}
        merged_pruned: dict[str, dict[str, Any]] = {}
        for prev in existing_state.get("pruned_observations") or []:
            if isinstance(prev, dict) and prev.get("source_id"):
                merged_pruned[str(prev["source_id"])] = dict(prev)
        for rec in pruned_records:
            if isinstance(rec, Mapping) and rec.get("source_id"):
                entry = dict(rec)
                entry["scope_id"] = valid
                entry["archived"] = True
                merged_pruned[str(entry["source_id"])] = entry
        state_obj = {
            "scope_id": valid,
            "digest_doc_id": doc_id,
            "consolidated_at": consolidated_at or str(existing_state.get("consolidated_at") or ""),
            "pruned_count": len(merged_pruned),
            "pruned_observations": [merged_pruned[k] for k in sorted(merged_pruned.keys())],
        }
        _set_meta(conn, meta_key, json.dumps(state_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
        conn.commit()
        return doc_id

    def list_episodic_digests(
        self,
        scope_id: ScopeId,
        *,
        mode: ShardMode | None = None,
    ) -> list[dict[str, Any]]:
        """Return consolidated episodic digest rows strictly inside ``scope_id``'s shard."""
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        rows = conn.execute(
            "SELECT d.doc_id, d.title, d.body, d.status, d.visibility, d.scope_id, "
            "d.updated_epoch, d.sha256, d.tokens_meta, m.meta_json "
            "FROM docs d LEFT JOIN doc_meta m ON m.doc_id = d.doc_id "
            "WHERE d.kind = ? AND d.scope_id = ? ORDER BY d.updated_epoch DESC, d.doc_id ASC",
            (EPISODIC_DIGEST_KIND, valid),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            meta_obj: dict[str, Any] = {}
            raw_meta = str(row["meta_json"] or "")
            if raw_meta:
                try:
                    parsed = json.loads(raw_meta)
                    if isinstance(parsed, dict):
                        meta_obj = parsed
                except ValueError:
                    meta_obj = {}
            out.append(
                {
                    "doc_id": str(row["doc_id"]),
                    "title": str(row["title"]),
                    "body": str(row["body"]),
                    "status": str(row["status"]),
                    "visibility": str(row["visibility"]),
                    "scope_id": str(row["scope_id"]),
                    "updated_epoch": float(row["updated_epoch"]),
                    "sha256": str(row["sha256"]),
                    "tokens_meta": str(row["tokens_meta"]),
                    "meta": meta_obj,
                }
            )
        return out

    def get_consolidation_state(
        self,
        scope_id: ScopeId,
        *,
        mode: ShardMode | None = None,
    ) -> dict[str, Any]:
        """Return non-destructive consolidation/pruning metadata for ``scope_id``'s shard."""
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        meta_key = f"{CONSOLIDATION_META_PREFIX}{scope_shard_hash(valid)}"
        raw = _get_meta(conn, meta_key, "")
        if not raw:
            return {
                "scope_id": valid,
                "digest_doc_id": "",
                "consolidated_at": "",
                "pruned_count": 0,
                "pruned_observations": [],
            }
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {
                "scope_id": valid,
                "digest_doc_id": "",
                "consolidated_at": "",
                "pruned_count": 0,
                "pruned_observations": [],
            }
        if not isinstance(parsed, dict):
            return {
                "scope_id": valid,
                "digest_doc_id": "",
                "consolidated_at": "",
                "pruned_count": 0,
                "pruned_observations": [],
            }
        return dict(parsed)

    def evict_doc_all_tables(
        self,
        scope_id: ScopeId,
        doc_id: str,
        *,
        ref_uri: str | None = None,
        card_path: str | None = None,
        mode: ShardMode | None = None,
    ) -> dict[str, int]:
        """Immediately evict/tombstone ``doc_id`` across ALL tables inside ``scope_id``'s shard.

        Does NOT inspect or mutate any other scope shard.
        """
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        counts: dict[str, int] = {}

        counts["docs"] = conn.execute("DELETE FROM docs WHERE doc_id = ?", (doc_id,)).rowcount
        counts["doc_meta"] = conn.execute("DELETE FROM doc_meta WHERE doc_id = ?", (doc_id,)).rowcount
        counts["doc_chunks"] = conn.execute("DELETE FROM doc_chunks WHERE doc_id = ?", (doc_id,)).rowcount
        counts["doc_vectors"] = conn.execute("DELETE FROM doc_vectors WHERE doc_id = ?", (doc_id,)).rowcount
        if not is_fts_docs_dirty(conn):
            counts["fts_docs"] = conn.execute("DELETE FROM fts_docs WHERE doc_id = ?", (doc_id,)).rowcount
        else:
            counts["fts_docs"] = 0

        # Evict matching card_index / card_fts rows
        card_match_paths = [p for p in (card_path, ref_uri, doc_id) if p]
        card_rids: list[int] = []
        if card_match_paths:
            ph = ", ".join("?" for _ in card_match_paths)
            rrows = conn.execute(
                f"SELECT rid FROM card_index WHERE path IN ({ph}) OR uid = ?",
                (*card_match_paths, doc_id),
            ).fetchall()
            card_rids = [int(r[0]) for r in rrows]
        if card_rids:
            rph = ", ".join("?" for _ in card_rids)
            counts["card_index"] = conn.execute(
                f"DELETE FROM card_index WHERE rid IN ({rph})",
                tuple(card_rids),
            ).rowcount
            if not is_card_fts_dirty(conn):
                counts["card_fts"] = conn.execute(
                    f"DELETE FROM card_fts WHERE rowid IN ({rph})",
                    tuple(card_rids),
                ).rowcount
            else:
                counts["card_fts"] = 0
            self._recompute_epic_counts_conn(conn, valid)
        else:
            counts["card_index"] = 0
            counts["card_fts"] = 0

        counts["shard_edges"] = conn.execute(
            "DELETE FROM shard_edges WHERE src_id = ? OR dst_id = ?",
            (doc_id, doc_id),
        ).rowcount
        counts["edge_reinforcement"] = conn.execute(
            "DELETE FROM edge_reinforcement WHERE src_id = ? OR dst_id = ?",
            (doc_id, doc_id),
        ).rowcount
        counts["recall_recent_exposures"] = conn.execute(
            "DELETE FROM recall_recent_exposures WHERE target_doc_id = ? OR src_id = ? OR dst_id = ?",
            (doc_id, doc_id, doc_id),
        ).rowcount
        counts["consumed_exposures"] = conn.execute(
            "DELETE FROM consumed_exposures WHERE target_doc_id = ? OR src_id = ? OR dst_id = ?",
            (doc_id, doc_id, doc_id),
        ).rowcount

        meta_removed = 0
        if ref_uri:
            meta_removed += conn.execute(
                "DELETE FROM shard_meta WHERE key = ?",
                (f"{INGEST_META_PREFIX}{ref_uri}",),
            ).rowcount
        for mrow in conn.execute(
            "SELECT key, value FROM shard_meta WHERE key LIKE ?",
            (f"{INGEST_META_PREFIX}%",),
        ).fetchall():
            try:
                parsed = json.loads(str(mrow["value"]))
            except ValueError:
                continue
            if isinstance(parsed, dict) and str(parsed.get("doc_id") or "") == doc_id:
                meta_removed += conn.execute(
                    "DELETE FROM shard_meta WHERE key = ?",
                    (str(mrow["key"]),),
                ).rowcount
        counts["shard_meta"] = meta_removed
        conn.commit()
        return counts

    # --- Per-Scope Hebbian Reinforcement & Exposure Methods (S3-03) ---

    def upsert_hebbian_reinforcement(
        self,
        scope_id: ScopeId,
        src_id: str,
        dst_id: str,
        rel: str,
        *,
        delta_hits: float = 1.0,
        weight_boost: float = 0.0,
        now_epoch: float = 0.0,
        source: str = "organic",
        organic_delta: float | None = None,
        insert_only: bool = False,
        mode: ShardMode | None = None,
    ) -> None:
        """Insert or increment an edge reinforcement record strictly inside ``scope_id``'s shard."""
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        _ensure_edge_reinforcement_columns(conn)
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(edge_reinforcement)").fetchall()}
        has_src_cols = "source" in cols and "organic_hits" in cols
        eff_org_delta = float(delta_hits) if organic_delta is None else float(organic_delta)
        eff_src = str(source or "organic")

        if has_src_cols:
            existing = conn.execute(
                "SELECT hits, weight_boost, source, organic_hits FROM edge_reinforcement "
                "WHERE src_id = ? AND dst_id = ? AND rel = ?",
                (str(src_id), str(dst_id), str(rel)),
            ).fetchone()
        else:
            existing = conn.execute(
                "SELECT hits, weight_boost FROM edge_reinforcement WHERE src_id = ? AND dst_id = ? AND rel = ?",
                (str(src_id), str(dst_id), str(rel)),
            ).fetchone()
        if insert_only and existing is not None:
            return
        if existing is not None:
            new_hits = float(existing["hits"]) + float(delta_hits)
            new_boost = max(float(existing["weight_boost"]), float(weight_boost))
            if has_src_cols:
                prev_src = str(existing["source"] or "organic")
                prev_org = float(existing["organic_hits"] or 0.0)
                new_org = prev_org + eff_org_delta
                if eff_src == "backfill" and prev_src and prev_src != "backfill":
                    eff_src = prev_src
            else:
                new_org = eff_org_delta
        else:
            new_hits = float(delta_hits)
            new_boost = float(weight_boost)
            new_org = eff_org_delta

        sql_verb = "INSERT OR IGNORE" if insert_only else "INSERT OR REPLACE"
        if has_src_cols:
            conn.execute(
                f"""
                {sql_verb} INTO edge_reinforcement (
                    src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch, source, organic_hits
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (str(src_id), str(dst_id), str(rel), new_hits, new_boost, float(now_epoch), eff_src, new_org),
            )
        else:
            conn.execute(
                f"""
                {sql_verb} INTO edge_reinforcement (
                    src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(src_id), str(dst_id), str(rel), new_hits, new_boost, float(now_epoch)),
            )
        conn.commit()

    def get_hebbian_reinforcement(
        self,
        scope_id: ScopeId,
        *,
        src_id: str | None = None,
        dst_id: str | None = None,
        rel: str | None = None,
        mode: ShardMode | None = None,
    ) -> list[dict[str, Any]]:
        """Read ``edge_reinforcement`` rows strictly inside ``scope_id``'s shard."""
        valid = validate_scope_id(scope_id)
        conn = self.open_shard(valid, mode=mode)
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(edge_reinforcement)").fetchall()}
        has_source = "source" in cols
        has_organic = "organic_hits" in cols
        sel_cols = ["src_id", "dst_id", "rel", "hits", "weight_boost", "last_traversed_epoch"]
        if has_source:
            sel_cols.append("source")
        if has_organic:
            sel_cols.append("organic_hits")
        clauses: list[str] = []
        params: list[Any] = []
        if src_id is not None:
            clauses.append("src_id = ?")
            params.append(str(src_id))
        if dst_id is not None:
            clauses.append("dst_id = ?")
            params.append(str(dst_id))
        if rel is not None:
            clauses.append("rel = ?")
            params.append(str(rel))
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT {', '.join(sel_cols)} "
            f"FROM edge_reinforcement{where_sql} ORDER BY src_id, dst_id, rel",
            tuple(params),
        ).fetchall()
        return [
            {
                "scope_id": valid,
                "src_id": str(r["src_id"]),
                "dst_id": str(r["dst_id"]),
                "rel": str(r["rel"]),
                "hits": float(r["hits"]),
                "weight_boost": float(r["weight_boost"]),
                "last_traversed_epoch": float(r["last_traversed_epoch"]),
                "source": str(r["source"] or "organic") if has_source else "organic",
                "organic_hits": float(r["organic_hits"] or 0.0) if has_organic else 0.0,
            }
            for r in rows
        ]

    def record_recall_exposure(
        self,
        scope_id: ScopeId,
        target_doc_id: str,
        src_id: str,
        dst_id: str,
        rel: str,
        *,
        exposed_epoch: float = 0.0,
        exposure_scope: ScopeId | None = None,
        mode: ShardMode | None = None,
    ) -> None:
        """Record an unconfirmed neighbor exposure strictly inside ``scope_id``'s shard."""
        valid = validate_scope_id(scope_id)
        exp_sc = valid if exposure_scope is None else validate_scope_id(exposure_scope)
        if not self._lattice.allows_downward_ref(valid, exp_sc):
            raise ScopeViolationError(
                f"Cannot record exposure from higher/incomparable scope {exp_sc!r} in shard {valid!r}"
            )
        conn = self.open_shard(valid, mode=mode)
        conn.execute(
            """
            INSERT OR REPLACE INTO recall_recent_exposures (
                target_doc_id, src_id, dst_id, rel, exposed_epoch, exposure_scope
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (str(target_doc_id), str(src_id), str(dst_id), str(rel), float(exposed_epoch), exp_sc),
        )
        conn.commit()

    def has_consumed_exposure(
        self,
        scope_id: ScopeId,
        target_doc_id: str,
        src_id: str,
        dst_id: str,
        rel: str,
        source_scope: ScopeId,
        *,
        mode: ShardMode | None = None,
    ) -> bool:
        """Return True iff a consumed-exposure tombstone exists in ``scope_id``'s shard."""
        valid = validate_scope_id(scope_id)
        src_sc = validate_scope_id(source_scope)
        conn = self.open_shard(valid, mode=mode)
        row = conn.execute(
            """
            SELECT 1 FROM consumed_exposures
            WHERE target_doc_id = ? AND src_id = ? AND dst_id = ? AND rel = ? AND source_scope = ?
            """,
            (str(target_doc_id), str(src_id), str(dst_id), str(rel), src_sc),
        ).fetchone()
        return row is not None

    def record_consumed_exposure(
        self,
        scope_id: ScopeId,
        target_doc_id: str,
        src_id: str,
        dst_id: str,
        rel: str,
        source_scope: ScopeId,
        *,
        consumed_epoch: float = 0.0,
        mode: ShardMode | None = None,
    ) -> bool:
        """Insert a single-use consumed-exposure tombstone strictly in ``scope_id``.

        Returns ``True`` if newly recorded, ``False`` if already present (deduplicated).
        Never modifies ``source_scope``'s shard.
        """
        valid = validate_scope_id(scope_id)
        src_sc = validate_scope_id(source_scope)
        if not self._lattice.allows_downward_ref(valid, src_sc):
            raise ScopeViolationError(
                f"Cannot tombstone exposure from higher/incomparable scope {src_sc!r} in shard {valid!r}"
            )
        conn = self.open_shard(valid, mode=mode)
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO consumed_exposures (
                target_doc_id, src_id, dst_id, rel, source_scope, consumed_epoch
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (str(target_doc_id), str(src_id), str(dst_id), str(rel), src_sc, float(consumed_epoch)),
        )
        conn.commit()
        return cur.rowcount > 0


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
                    "(LOWER(title) LIKE ? ESCAPE '\\' OR LOWER(body) LIKE ? ESCAPE '\\' OR LOWER(tokens_meta) LIKE ? ESCAPE '\\')"
                    for _ in plain_tokens
                )
                params: list[Any] = []
                for tok in plain_tokens:
                    esc = tok.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    pat = f"%{esc}%"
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
                    "(LOWER(c.title) LIKE ? ESCAPE '\\' OR LOWER(c.body) LIKE ? ESCAPE '\\' OR LOWER(c.tokens_meta) LIKE ? ESCAPE '\\')"
                    for _ in tokens
                )
                like_params: list[Any] = []
                for tok in tokens:
                    esc = tok.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    pat = f"%{esc}%"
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


# ---------------------------------------------------------------------------
# Incremental Cross-Silo Content-Hash Ingest (S3-03)
# ---------------------------------------------------------------------------


def _default_store_doc_builder(res: Readable) -> dict[str, Any]:
    """Build a shard ``docs`` payload from a :class:`Readable` artifact."""
    ref = res.ref
    if isinstance(res.content, bytes):
        try:
            body_text = res.content.decode(res.encoding or "utf-8", errors="strict")
        except UnicodeDecodeError:
            body_text = ""
    else:
        body_text = str(res.content)
    lines = body_text.splitlines()
    title = ref.logical_key
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip() or ref.logical_key
            break
    doc_id = f"ref:{ref.uri}"
    extra = dict(res.meta.extra) if getattr(res.meta, "extra", None) else {}
    return {
        "doc": {
            "doc_id": doc_id,
            "kind": str(extra.get("kind") or "doc"),
            "epic_id": str(extra.get("epic_id") or ""),
            "card_id": str(extra.get("card_id") or ""),
            "status": str(extra.get("status") or ""),
            "visibility": str(res.scope_id),
            "is_private": 0 if res.scope_id == SCOPE_PUBLIC else 1,
            "updated_epoch": float(getattr(res.meta, "updated_epoch", 0.0) or 0.0),
            "rel_path": ref.logical_key,
            "sha256": str(res.content_hash),
            "title": title,
            "body": body_text,
            "tokens_meta": f"{ref.backend} {ref.mount} {ref.logical_key}",
            "scope_id": res.scope_id,
        },
        "meta": {
            "ref_uri": ref.uri,
            "backend": ref.backend,
            "mount": ref.mount,
            "logical_key": ref.logical_key,
            "content_hash": str(res.content_hash),
            "version_token": str(res.version_token),
            "scope_id": res.scope_id,
        },
        "chunks": None,
        "card": None,
        "edges": [],
    }


_SKIP_INGEST_PREFIXES: tuple[str, ...] = (
    ".cns-local/recall_shards/",
    ".cns-local/opaque_recall_shards/",
    ".eos-local/recall_shards/",
    ".eos-local/opaque_recall_shards/",
)
_SKIP_INGEST_SUFFIXES: tuple[str, ...] = (
    ".sqlite",
    ".sqlite-wal",
    ".sqlite-shm",
    ".sqlite-journal",
    ".db-wal",
    ".db-shm",
)


def _should_skip_ingest_entry(entry: ArtifactEntry, *, has_custom_builder: bool) -> bool:
    """Skip internal recall shard artifacts/sidecars to prevent self-ingest loops."""
    key_low = entry.ref.logical_key.lower()
    if any(key_low.startswith(pfx) for pfx in _SKIP_INGEST_PREFIXES):
        return True
    if any(key_low.endswith(sfx) for sfx in _SKIP_INGEST_SUFFIXES):
        return True
    if entry.is_binary and not has_custom_builder:
        return True
    return False


def _clamp_scope_with_floor(
    scope_id: ScopeId,
    scope_floor: ScopeId | None,
    lattice: ScopeLattice,
) -> ScopeId | None:
    """Enforce a mount's ``default_scope`` as a non-downgradable isolation floor (fail-closed on incomparable conflicts)."""
    valid = validate_scope_id(scope_id)
    if scope_floor is None or scope_floor == SCOPE_PUBLIC:
        return valid
    core_tiers = (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE, SCOPE_LOCAL_PRIVATE)
    valid_isolated = valid not in core_tiers
    floor_isolated = scope_floor not in core_tiers
    if scope_floor in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE) and valid_isolated:
        return valid
    if floor_isolated and valid in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE):
        return scope_floor
    if lattice.leq(scope_floor, valid):
        return valid
    if lattice.leq(valid, scope_floor):
        return scope_floor
    return None


def ingest_store_into_shards(
    store: ArtifactStoreProvider,
    provider: SqliteRecallShardProvider,
    *,
    viewer: ViewerContext,
    prefix: str = "",
    mount_id: str | None = None,
    backend_id: str | None = None,
    lattice: ScopeLattice | None = None,
    mode: ShardMode | None = None,
    force_full: bool = False,
    revoked_scopes: Iterable[ScopeId] = (),
    doc_builder: Any = None,
    scope_floor: ScopeId | None = None,
) -> dict[str, Any]:
    """Incrementally ingest an :class:`ArtifactStoreProvider` into per-scope shards.

    Uses ``list_refs(prefix, viewer=viewer)`` delta comparison on
    ``(ref.uri, content_hash, version_token)`` across heterogeneous mounts
    (``git_plain``, ``companion_git``, ``sqlite_local``, or plugin stores):
      - Unchanged artifacts skip ``read()``, parsing, and re-indexing.
      - Artifacts transitioned to ``trash``, ``Locked``, or ``Redacted``
        (fail-closed, never coerced to ``""``) or missing from ``list_refs``
        within this mount's scanned prefix are immediately evicted across ALL
        shard tables (``docs``, ``doc_meta``, ``fts_docs``, ``doc_chunks``,
        ``doc_vectors``, ``card_index``, ``card_fts``, ``shard_edges``,
        ``edge_reinforcement``, ``recall_recent_exposures``,
        ``consumed_exposures``, ``shard_meta``).
      - Explicitly revoked scopes are wiped via ``provider.purge(scope_id)``.
      - Materialized edges enforce ``PRIV-06`` downward-only lattice
        admissibility (``target_scope <= source_scope``).
    """
    eff_lattice = lattice if lattice is not None else provider._lattice
    caps = store.capabilities()
    eff_backend = str(backend_id or caps.backend_id or DEFAULT_BACKEND)
    inferred_mount = getattr(store, "mount_id", None) or getattr(store, "_mount_id", None)
    eff_mount = str(mount_id or inferred_mount or DEFAULT_MOUNT)
    clean_prefix = str(prefix or "").strip().strip("/")
    mount_uri_prefix = f"cns://{eff_backend}/{eff_mount}/"

    def _matches_scan_prefix(uri: str) -> bool:
        if not uri.startswith(mount_uri_prefix):
            return False
        if not clean_prefix:
            return True
        rel_key = uri[len(mount_uri_prefix) :]
        return rel_key == clean_prefix or rel_key.startswith(f"{clean_prefix}/")

    builder = doc_builder if callable(doc_builder) else _default_store_doc_builder

    purged_scopes: list[ScopeId] = []
    revoked_set: set[ScopeId] = set()
    for raw_rev in revoked_scopes:
        rev_sc = validate_scope_id(raw_rev)
        provider.purge(rev_sc)
        purged_scopes.append(rev_sc)
        revoked_set.add(rev_sc)
    eff_viewer = viewer.restrict(viewer.visible - revoked_set) if revoked_set else viewer
    eff_scope_floor = validate_scope_id(scope_floor) if scope_floor is not None else None

    if eff_scope_floor is not None and not eff_viewer.can_see(eff_scope_floor):
        return {
            "backend": eff_backend,
            "mount": eff_mount,
            "scopes_touched": [],
            "ingested": 0,
            "updated": 0,
            "skipped_unchanged": 0,
            "evicted": 0,
            "locked_evicted": 0,
            "redacted_evicted": 0,
            "edges_materialized": 0,
            "edges_rejected_priv06": 0,
            "purged_scopes": sorted(set(purged_scopes)),
            "reads_performed": 0,
        }

    entries: list[ArtifactEntry] = store.list_refs(clean_prefix, viewer=eff_viewer, recursive=True)
    visible_unlocked = set(_visible_unlocked_shards(provider, eff_viewer))
    if not visible_unlocked:
        return {
            "backend": eff_backend,
            "mount": eff_mount,
            "scopes_touched": [],
            "ingested": 0,
            "updated": 0,
            "skipped_unchanged": 0,
            "evicted": 0,
            "locked_evicted": 0,
            "redacted_evicted": 0,
            "edges_materialized": 0,
            "edges_rejected_priv06": 0,
            "purged_scopes": sorted(set(purged_scopes)),
            "reads_performed": 0,
        }

    # Group listed entries strictly by validated ScopeId
    by_scope: dict[ScopeId, list[ArtifactEntry]] = {}
    has_custom_builder = callable(doc_builder)
    for entry in entries:
        if _should_skip_ingest_entry(entry, has_custom_builder=has_custom_builder):
            continue
        sc = _clamp_scope_with_floor(entry.scope_id, eff_scope_floor, eff_lattice)
        if sc is None or sc not in visible_unlocked:
            continue
        by_scope.setdefault(sc, []).append(entry)

    # Also consider any visible_unlocked scopes that already have persisted ingest entries
    # so vanished/locked/re-scoped docs are evicted immediately.
    prev_states: dict[ScopeId, dict[str, dict[str, str]]] = {}
    scopes_to_scan: set[ScopeId] = set(by_scope.keys())
    for sc in sorted(visible_unlocked):
        st_map = provider.get_ingest_state(sc, mode=mode)
        prev_states[sc] = st_map
        if any(_matches_scan_prefix(uri) for uri in st_map):
            scopes_to_scan.add(sc)

    ingested = 0
    updated = 0
    skipped_unchanged = 0
    evicted = 0
    locked_evicted = 0
    redacted_evicted = 0
    edges_materialized = 0
    edges_rejected_priv06 = 0
    reads_performed = 0
    touched_scopes: set[ScopeId] = set()

    seen_uris_by_scope: dict[ScopeId, set[str]] = {sc: set() for sc in scopes_to_scan}
    evicted_uris_by_scope: dict[ScopeId, set[str]] = {sc: set() for sc in scopes_to_scan}

    for sc in sorted(scopes_to_scan):
        prev_map = prev_states.get(sc, {})
        seen_uris = seen_uris_by_scope.setdefault(sc, set())
        evicted_uris = evicted_uris_by_scope.setdefault(sc, set())
        scope_modified = False

        for entry in sorted(by_scope.get(sc, ()), key=lambda e: e.ref.uri):
            ref_uri = entry.ref.uri
            prev = prev_map.get(ref_uri)

            # Trashed artifacts are evicted immediately
            if str(entry.bucket or "active").lower() == "trash":
                if prev is not None:
                    provider.evict_doc_all_tables(
                        sc, prev["doc_id"], ref_uri=ref_uri, card_path=prev.get("card_path"), mode=mode
                    )
                    evicted += 1
                    evicted_uris.add(ref_uri)
                    scope_modified = True
                continue

            # Fast delta skip when list_refs supplies matching (content_hash, version_token)
            if (
                not force_full
                and prev is not None
                and entry.content_hash
                and prev["content_hash"] == entry.content_hash
                and prev["version_token"] == entry.version_token
            ):
                seen_uris.add(ref_uri)
                skipped_unchanged += 1
                continue

            res = store.read(entry.ref, viewer=eff_viewer)
            reads_performed += 1

            # Fail-closed Locked / Redacted handling (never coerce to "")
            if isinstance(res, Locked):
                if prev is not None:
                    provider.evict_doc_all_tables(
                        sc, prev["doc_id"], ref_uri=ref_uri, card_path=prev.get("card_path"), mode=mode
                    )
                    evicted += 1
                    locked_evicted += 1
                    evicted_uris.add(ref_uri)
                    scope_modified = True
                continue
            if isinstance(res, Redacted):
                if prev is not None:
                    provider.evict_doc_all_tables(
                        sc, prev["doc_id"], ref_uri=ref_uri, card_path=prev.get("card_path"), mode=mode
                    )
                    evicted += 1
                    redacted_evicted += 1
                    evicted_uris.add(ref_uri)
                    scope_modified = True
                continue
            if not isinstance(res, Readable):
                raise StorageError(f"Unexpected ReadResult type from store.read(): {type(res).__name__}")

            actual_scope = _clamp_scope_with_floor(res.scope_id, eff_scope_floor, eff_lattice)
            if actual_scope is None:
                if prev is not None:
                    provider.evict_doc_all_tables(
                        sc, prev["doc_id"], ref_uri=ref_uri, card_path=prev.get("card_path"), mode=mode
                    )
                    evicted += 1
                    evicted_uris.add(ref_uri)
                    scope_modified = True
                continue
            if actual_scope != sc:
                # Monotonic read-vs-list_refs guard: read() may narrow core -> stricter core or
                # core (public/repo_private) -> isolated (mount:*/tenant:*/stream:*), never broaden
                # list_refs()'s scope, and never cross-route incomparable isolated scopes into local_private.
                _core_tiers = (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE, SCOPE_LOCAL_PRIVATE)
                sc_isolated = sc not in _core_tiers
                act_isolated = actual_scope not in _core_tiers
                if sc in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE) and act_isolated:
                    pass
                elif sc_isolated and actual_scope in (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE):
                    actual_scope = sc
                elif eff_lattice.leq(sc, actual_scope):
                    pass
                elif eff_lattice.leq(actual_scope, sc):
                    actual_scope = sc
                else:
                    if prev is not None:
                        provider.evict_doc_all_tables(
                            sc, prev["doc_id"], ref_uri=ref_uri, card_path=prev.get("card_path"), mode=mode
                        )
                        evicted += 1
                        evicted_uris.add(ref_uri)
                        scope_modified = True
                    continue
            if actual_scope != sc:
                # Artifact changed scope mid-read; evict stale entry from old scope
                if prev is not None:
                    provider.evict_doc_all_tables(
                        sc, prev["doc_id"], ref_uri=ref_uri, card_path=prev.get("card_path"), mode=mode
                    )
                    evicted += 1
                    evicted_uris.add(ref_uri)
                    scope_modified = True
                if actual_scope not in visible_unlocked:
                    continue
                target_sc = actual_scope
            else:
                target_sc = sc

            # Secondary delta check in case list_refs omitted content_hash
            target_prev = prev if target_sc == sc else prev_states.get(target_sc, {}).get(ref_uri)
            if (
                not force_full
                and target_prev is not None
                and res.content_hash
                and target_prev["content_hash"] == res.content_hash
                and target_prev["version_token"] == res.version_token
            ):
                # Always mark seen under target_sc so cross-bucket redirects never self-evict.
                seen_uris_by_scope.setdefault(target_sc, set()).add(ref_uri)
                skipped_unchanged += 1
                continue

            built = builder(res)
            doc_dict = dict(built["doc"])
            doc_dict["scope_id"] = target_sc
            doc_id = str(doc_dict["doc_id"])
            meta_dict = dict(built.get("meta") or {})
            meta_dict.setdefault("ref_uri", ref_uri)
            meta_dict.setdefault("content_hash", str(res.content_hash))
            meta_dict.setdefault("version_token", str(res.version_token))
            chunks = built.get("chunks")

            card_payload = built.get("card")
            custom_card_path = (
                str(card_payload.get("path")).strip()
                if isinstance(card_payload, Mapping) and card_payload.get("path")
                else None
            )
            provider.upsert_doc(target_sc, doc_dict, meta=meta_dict, chunks=chunks, mode=mode)
            try:
                provider.set_ingest_state(
                    target_sc,
                    ref_uri,
                    doc_id=doc_id,
                    content_hash=str(res.content_hash),
                    version_token=str(res.version_token),
                    card_path=custom_card_path,
                    mode=mode,
                )
            except TypeError:
                provider.set_ingest_state(
                    target_sc,
                    ref_uri,
                    doc_id=doc_id,
                    content_hash=str(res.content_hash),
                    version_token=str(res.version_token),
                    mode=mode,
                )

            if isinstance(card_payload, Mapping):
                cd = dict(card_payload)
                cd["scope_id"] = target_sc
                provider.upsert_card(target_sc, cd, mode=mode)

            for edge_item in built.get("edges") or ():
                if len(edge_item) >= 5:
                    e_src, e_dst, e_rel, e_wt, e_dst_scope = edge_item[:5]
                else:
                    e_src, e_dst, e_rel, e_wt = edge_item[:4]
                    e_dst_scope = target_sc
                e_dst_sc = validate_scope_id(e_dst_scope)
                if not eff_lattice.allows_downward_ref(target_sc, e_dst_sc):
                    edges_rejected_priv06 += 1
                    continue
                provider.upsert_edge(
                    target_sc,
                    str(e_src),
                    str(e_dst),
                    str(e_rel),
                    float(e_wt),
                    target_scope=e_dst_sc,
                    mode=mode,
                )
                edges_materialized += 1

            seen_uris_by_scope.setdefault(target_sc, set()).add(ref_uri)
            if target_sc == sc:
                scope_modified = True
            else:
                touched_scopes.add(target_sc)

            if target_prev is not None:
                updated += 1
            else:
                ingested += 1

        if scope_modified:
            touched_scopes.add(sc)

    # Evict vanished/deleted/moved/re-scoped/locked artifacts AFTER all by_scope buckets
    # finish recording seen_uris_by_scope so list_refs-vs-read scope redirects never self-evict.
    for sc in sorted(scopes_to_scan):
        prev_map = prev_states.get(sc, {})
        seen_uris = seen_uris_by_scope.get(sc, set())
        evicted_uris = evicted_uris_by_scope.get(sc, set())
        scope_modified = False
        for prev_uri, prev_info in prev_map.items():
            if not _matches_scan_prefix(prev_uri):
                continue
            if prev_uri not in seen_uris and prev_uri not in evicted_uris:
                provider.evict_doc_all_tables(
                    sc, prev_info["doc_id"], ref_uri=prev_uri, card_path=prev_info.get("card_path"), mode=mode
                )
                evicted += 1
                scope_modified = True
        if scope_modified:
            touched_scopes.add(sc)

    for sc in sorted(touched_scopes):
        provider.flush(sc)

    return {
        "backend": eff_backend,
        "mount": eff_mount,
        "scopes_touched": sorted(touched_scopes),
        "ingested": ingested,
        "updated": updated,
        "skipped_unchanged": skipped_unchanged,
        "evicted": evicted,
        "locked_evicted": locked_evicted,
        "redacted_evicted": redacted_evicted,
        "edges_materialized": edges_materialized,
        "edges_rejected_priv06": edges_rejected_priv06,
        "purged_scopes": sorted(set(purged_scopes)),
        "reads_performed": reads_performed,
    }


# ---------------------------------------------------------------------------
# Per-Scope Hebbian Noninterference (S3-03 / D-20261218-06)
# ---------------------------------------------------------------------------

HEBBIAN_DENY_INCOMPARABLE: str = "deny_cross_scope_incomparable"
HEBBIAN_DENY_INVISIBLE: str = "deny_invisible_locked"


def resolve_hebbian_target_scope(
    lattice: ScopeLattice,
    *,
    caller_scope: ScopeId | None = None,
    src_scope: ScopeId | None = None,
    dst_scope: ScopeId | None = None,
    target_scope: ScopeId | None = None,
    bm25_candidate_scopes: Iterable[ScopeId] = (),
    superseded_redirect_scopes: Iterable[ScopeId] = (),
    touched_anchor_scopes: Iterable[ScopeId] = (),
) -> ScopeId | None:
    """Compute ``least_upper_bound`` across all 7 Hebbian noninterference inputs (``D-20261218-06``).

    Returns ``None`` if the input set is empty or spans incomparable scopes
    (e.g. ``mount:client_a`` and ``mount:client_b``).
    """
    collected: list[ScopeId] = []
    for single in (caller_scope, src_scope, dst_scope, target_scope):
        if single is not None and str(single).strip():
            collected.append(validate_scope_id(single))
    for seq in (bm25_candidate_scopes, superseded_redirect_scopes, touched_anchor_scopes):
        for s in seq:
            if s is not None and str(s).strip():
                collected.append(validate_scope_id(s))
    if not collected:
        return None
    dedup = tuple(dict.fromkeys(collected))
    return lattice.least_upper_bound(*dedup)


def _lookup_doc_scope_in_shard(
    conn: sqlite3.Connection,
    doc_id: str,
) -> ScopeId | None:
    row = conn.execute("SELECT scope_id FROM docs WHERE doc_id = ?", (doc_id,)).fetchone()
    if row is not None and row[0]:
        return validate_scope_id(str(row[0]))
    return None


def record_sharded_hebbian_query_outcome(
    provider: SqliteRecallShardProvider,
    viewer: ViewerContext,
    *,
    anchor_edges: Sequence[tuple[str, str, str, ScopeId, ScopeId]] = (),
    neighbor_exposures: Sequence[tuple[str, str, str, str, ScopeId, ScopeId, ScopeId]] = (),
    caller_scope: ScopeId | None = None,
    bm25_candidate_scopes: Iterable[ScopeId] = (),
    superseded_redirect_scopes: Iterable[ScopeId] = (),
    touched_anchor_scopes: Iterable[ScopeId] = (),
    now_epoch: float = 0.0,
    lattice: ScopeLattice | None = None,
    writable_scopes: Iterable[ScopeId] | None = None,
    mode: ShardMode | None = None,
) -> dict[str, Any]:
    """Record query-time Hebbian reinforcements and exposures strictly in LUB ``target_scope``.

    Each item in ``anchor_edges`` is ``(src_id, dst_id, rel, src_scope, dst_scope)``.
    Each item in ``neighbor_exposures`` is
    ``(target_doc_id, src_id, dst_id, rel, target_scope, src_scope, dst_scope)``.

    If ANY combination across all 7 inputs spans incomparable scopes, returns
    ``decision="deny_cross_scope_incomparable"`` with ZERO writes to ANY shard.
    """
    eff_lattice = lattice if lattice is not None else provider._lattice
    if viewer.is_static_export or not viewer.visible:
        return {
            "ok": False,
            "decision": HEBBIAN_DENY_INVISIBLE,
            "target_scope": None,
            "edges_reinforced": 0,
            "exposures_recorded": 0,
        }
    eff_caller = validate_scope_id(caller_scope) if caller_scope is not None else None
    if eff_caller is not None and not viewer.can_see(eff_caller):
        return {
            "ok": False,
            "decision": HEBBIAN_DENY_INVISIBLE,
            "target_scope": None,
            "edges_reinforced": 0,
            "exposures_recorded": 0,
        }

    all_context_scopes: list[ScopeId] = []
    if eff_caller is not None:
        all_context_scopes.append(eff_caller)
    for seq in (bm25_candidate_scopes, superseded_redirect_scopes, touched_anchor_scopes):
        for s in seq:
            if s is not None and str(s).strip():
                all_context_scopes.append(validate_scope_id(s))
    for _u, _v, _r, u_sc, v_sc in anchor_edges:
        all_context_scopes.append(validate_scope_id(u_sc))
        all_context_scopes.append(validate_scope_id(v_sc))
    for _t, _u, _v, _r, t_sc, u_sc, v_sc in neighbor_exposures:
        all_context_scopes.append(validate_scope_id(t_sc))
        all_context_scopes.append(validate_scope_id(u_sc))
        all_context_scopes.append(validate_scope_id(v_sc))

    if not all_context_scopes:
        return {
            "ok": True,
            "decision": "allow",
            "target_scope": None,
            "edges_reinforced": 0,
            "exposures_recorded": 0,
        }

    lub_scope = eff_lattice.least_upper_bound(*tuple(dict.fromkeys(all_context_scopes)))
    if lub_scope is None:
        return {
            "ok": False,
            "decision": HEBBIAN_DENY_INCOMPARABLE,
            "target_scope": None,
            "edges_reinforced": 0,
            "exposures_recorded": 0,
        }

    if not viewer.can_see(lub_scope) or not provider.is_unlocked(lub_scope):
        return {
            "ok": False,
            "decision": HEBBIAN_DENY_INVISIBLE,
            "target_scope": None,
            "edges_reinforced": 0,
            "exposures_recorded": 0,
        }

    if writable_scopes is not None:
        writable_set = {validate_scope_id(s) for s in writable_scopes}
        if lub_scope not in writable_set:
            return {
                "ok": False,
                "decision": "skip_read_only",
                "target_scope": lub_scope,
                "edges_reinforced": 0,
                "exposures_recorded": 0,
            }

    edges_reinforced = 0
    for u, v, rel, _u_sc, _v_sc in anchor_edges:
        provider.upsert_hebbian_reinforcement(
            lub_scope,
            u,
            v,
            rel,
            delta_hits=1.0,
            now_epoch=now_epoch,
            source="anchor_coactivation",
            mode=mode,
        )
        edges_reinforced += 1

    exposures_recorded = 0
    for tdid, u, v, rel, _t_sc, _u_sc, _v_sc in neighbor_exposures:
        provider.record_recall_exposure(
            lub_scope,
            tdid,
            u,
            v,
            rel,
            exposed_epoch=now_epoch,
            exposure_scope=lub_scope,
            mode=mode,
        )
        exposures_recorded += 1

    if edges_reinforced or exposures_recorded:
        provider.flush(lub_scope)

    return {
        "ok": True,
        "decision": "allow",
        "target_scope": lub_scope,
        "edges_reinforced": edges_reinforced,
        "exposures_recorded": exposures_recorded,
    }


def confirm_sharded_hebbian_followup(
    provider: SqliteRecallShardProvider,
    viewer: ViewerContext,
    *,
    target_doc_ids: Iterable[str],
    signal_kind: str = "followup_open",
    caller_scope: ScopeId | None = None,
    involved_doc_scopes: Mapping[str, ScopeId] | None = None,
    bm25_candidate_scopes: Iterable[ScopeId] = (),
    superseded_redirect_scopes: Iterable[ScopeId] = (),
    touched_anchor_scopes: Iterable[ScopeId] = (),
    ttl_seconds: float = 900.0,
    now_epoch: float = 0.0,
    lattice: ScopeLattice | None = None,
    writable_scopes: Iterable[ScopeId] | None = None,
    mode: ShardMode | None = None,
) -> dict[str, Any]:
    """Confirm pending exposures strictly under per-scope Hebbian noninterference (``D-20261218-06``).

    Computes ``target_scope = least_upper_bound(...)`` across ALL 7 inputs:
      1. ``caller_scope``
      2. ``scope(src)``
      3. ``scope(dst)``
      4. ``scope(target)``
      5. ``scope(bm25_candidates)`` (pre-truncation)
      6. ``scope(superseded_redirects)``
      7. ``scope(touched_anchors)``

    Enforces:
      - If ``target_scope is None`` (incomparable scopes), returns
        ``decision="deny_cross_scope_incomparable"`` with ZERO writes to ANY shard.
      - Cross-shard exposure confirmation (``target_scope > exposure_shard_scope``)
        writes reinforcement and a single-use tombstone in ``target_scope``'s
        ``consumed_exposures`` table **WITHOUT** executing ``DELETE`` or any
        mutation on ``exposure_shard_scope`` (lower-shard immutability!).
      - Single-use deduplication rejects duplicate confirmations via
        ``target_scope``'s ``consumed_exposures``.
    """
    eff_lattice = lattice if lattice is not None else provider._lattice
    eff_signal = str(signal_kind or "").strip().lower()
    eff_ttl = max(0.0, float(ttl_seconds))
    eff_now = float(now_epoch)

    def _deny(decision: str, tgt: ScopeId | None = None) -> dict[str, Any]:
        return {
            "ok": False,
            "decision": decision,
            "target_scope": tgt,
            "signal_kind": eff_signal,
            "confirmed_targets": [],
            "hebbian_edges_reinforced": 0,
            "tombstones_recorded": 0,
            "lower_shards_mutated": 0,
        }

    if viewer.is_static_export or not viewer.visible or eff_signal not in ("followup_open", "verified_citation"):
        return _deny(HEBBIAN_DENY_INVISIBLE)

    eff_caller = validate_scope_id(caller_scope) if caller_scope is not None else None
    if eff_caller is not None and not viewer.can_see(eff_caller):
        return _deny(HEBBIAN_DENY_INVISIBLE)

    norm_bm25 = tuple(validate_scope_id(s) for s in bm25_candidate_scopes if s is not None and str(s).strip())
    norm_redir = tuple(validate_scope_id(s) for s in superseded_redirect_scopes if s is not None and str(s).strip())
    norm_anchors = tuple(validate_scope_id(s) for s in touched_anchor_scopes if s is not None and str(s).strip())
    doc_scope_map: dict[str, ScopeId] = {
        str(k): validate_scope_id(v) for k, v in (involved_doc_scopes or {}).items()
    }

    # Check context comparability upfront across caller, pre-truncation bm25, redirects, anchors.
    context_scopes: list[ScopeId] = []
    if eff_caller is not None:
        context_scopes.append(eff_caller)
    context_scopes.extend(norm_bm25)
    context_scopes.extend(norm_redir)
    context_scopes.extend(norm_anchors)
    if context_scopes:
        ctx_lub = eff_lattice.least_upper_bound(*tuple(dict.fromkeys(context_scopes)))
        if ctx_lub is None:
            return _deny(HEBBIAN_DENY_INCOMPARABLE)
    else:
        ctx_lub = None

    clean_targets = sorted({str(t).strip() for t in target_doc_ids if str(t).strip()})
    if not clean_targets:
        return {
            "ok": True,
            "decision": "allow",
            "target_scope": ctx_lub,
            "signal_kind": eff_signal,
            "confirmed_targets": [],
            "hebbian_edges_reinforced": 0,
            "tombstones_recorded": 0,
            "lower_shards_mutated": 0,
        }

    visible_unlocked = _visible_unlocked_shards(provider, viewer)
    if not visible_unlocked:
        return _deny(HEBBIAN_DENY_INVISIBLE)

    open_conns: dict[ScopeId, sqlite3.Connection] = {
        shard_sc: provider.open_shard(shard_sc, mode=mode) for shard_sc in visible_unlocked
    }

    def _resolve_endpoint_scope(
        doc_id: str,
        exp_shard_sc: ScopeId,
        exp_conn: sqlite3.Connection,
    ) -> ScopeId | None:
        if doc_id in doc_scope_map:
            return doc_scope_map[doc_id]
        direct = _lookup_doc_scope_in_shard(exp_conn, doc_id)
        if direct is not None:
            return direct
        for other_sc in visible_unlocked:
            if other_sc == exp_shard_sc:
                continue
            if not eff_lattice.allows_downward_ref(exp_shard_sc, other_sc):
                continue
            found = _lookup_doc_scope_in_shard(open_conns[other_sc], doc_id)
            if found is not None:
                return found
        return None

    placeholders = ", ".join("?" for _ in clean_targets)
    matched: list[dict[str, Any]] = []
    observed_scopes: list[ScopeId] = []
    for shard_sc in visible_unlocked:
        conn = open_conns[shard_sc]
        rows = conn.execute(
            f"SELECT target_doc_id, src_id, dst_id, rel, exposed_epoch, exposure_scope "
            f"FROM recall_recent_exposures WHERE target_doc_id IN ({placeholders})",
            tuple(clean_targets),
        ).fetchall()
        for r in rows:
            exp_epoch = float(r["exposed_epoch"])
            age = eff_now - exp_epoch
            within_window = (-5.0 <= age <= eff_ttl) if eff_ttl > 0.0 else (age == 0.0)
            if not within_window:
                continue
            tdid = str(r["target_doc_id"])
            src = str(r["src_id"])
            dst = str(r["dst_id"])
            rel = str(r["rel"])
            row_exp_sc = validate_scope_id(str(r["exposure_scope"] or shard_sc))
            src_sc = _resolve_endpoint_scope(src, shard_sc, conn)
            dst_sc = _resolve_endpoint_scope(dst, shard_sc, conn)
            tgt_sc = _resolve_endpoint_scope(tdid, shard_sc, conn)
            observed_scopes.append(shard_sc)
            observed_scopes.append(row_exp_sc)
            for ep_sc in (src_sc, dst_sc, tgt_sc):
                if ep_sc is not None:
                    observed_scopes.append(ep_sc)
            if src_sc is None or dst_sc is None or tgt_sc is None:
                continue
            if not (
                eff_lattice.allows_downward_ref(shard_sc, src_sc)
                and eff_lattice.allows_downward_ref(shard_sc, dst_sc)
                and eff_lattice.allows_downward_ref(shard_sc, tgt_sc)
            ):
                continue
            matched.append(
                {
                    "exposure_shard_scope": shard_sc,
                    "exposure_scope": row_exp_sc,
                    "target_doc_id": tdid,
                    "src_id": src,
                    "dst_id": dst,
                    "rel": rel,
                    "src_scope": src_sc,
                    "dst_scope": dst_sc,
                    "target_doc_scope": tgt_sc,
                }
            )

    if observed_scopes:
        obs_all = tuple(dict.fromkeys([*context_scopes, *observed_scopes]))
        if eff_lattice.least_upper_bound(*obs_all) is None:
            return _deny(HEBBIAN_DENY_INCOMPARABLE)

    if not matched:
        return {
            "ok": True,
            "decision": "allow",
            "target_scope": ctx_lub,
            "signal_kind": eff_signal,
            "confirmed_targets": [],
            "hebbian_edges_reinforced": 0,
            "tombstones_recorded": 0,
            "lower_shards_mutated": 0,
        }

    # Gather ALL 7 inputs across ALL matched exposures before writing ANY byte!
    all_involved: list[ScopeId] = list(context_scopes)
    for item in matched:
        all_involved.append(item["exposure_shard_scope"])
        all_involved.append(item["exposure_scope"])
        all_involved.append(item["src_scope"])
        all_involved.append(item["dst_scope"])
        all_involved.append(item["target_doc_scope"])

    target_scope = eff_lattice.least_upper_bound(*tuple(dict.fromkeys(all_involved)))
    if target_scope is None:
        return _deny(HEBBIAN_DENY_INCOMPARABLE)

    if not viewer.can_see(target_scope) or not provider.is_unlocked(target_scope):
        return _deny(HEBBIAN_DENY_INVISIBLE, target_scope)

    if writable_scopes is not None:
        writable_set = {validate_scope_id(s) for s in writable_scopes}
        if target_scope not in writable_set:
            return _deny("skip_read_only", target_scope)

    # Confirm strictly inside target_scope; NEVER mutate any lower shard!
    confirmed_targets: set[str] = set()
    confirmed_edges_list: list[list[str]] = []
    reinforced_count = 0
    tombstones_count = 0
    same_shard_deletes: list[tuple[str, str, str, str]] = []

    for item in matched:
        exp_shard_sc = item["exposure_shard_scope"]
        tdid = item["target_doc_id"]
        src = item["src_id"]
        dst = item["dst_id"]
        rel = item["rel"]

        # Single-use deduplication tombstone check strictly inside target_scope
        if provider.has_consumed_exposure(target_scope, tdid, src, dst, rel, exp_shard_sc, mode=mode):
            continue

        inserted = provider.record_consumed_exposure(
            target_scope,
            tdid,
            src,
            dst,
            rel,
            exp_shard_sc,
            consumed_epoch=eff_now,
            mode=mode,
        )
        if not inserted:
            continue
        tombstones_count += 1
        provider.upsert_hebbian_reinforcement(
            target_scope,
            src,
            dst,
            rel,
            delta_hits=1.0,
            now_epoch=eff_now,
            source="confirmed_exposure",
            mode=mode,
        )
        reinforced_count += 1
        confirmed_targets.add(tdid)
        confirmed_edges_list.append([src, dst, rel])

        # Only delete from recall_recent_exposures when it lives in target_scope itself.
        # Lower shards (exp_shard_sc < target_scope) remain 100% immutable!
        if exp_shard_sc == target_scope:
            same_shard_deletes.append((tdid, src, dst, rel))

    if same_shard_deletes:
        tgt_conn = provider.open_shard(target_scope, mode=mode)
        for tdid, src, dst, rel in same_shard_deletes:
            tgt_conn.execute(
                "DELETE FROM recall_recent_exposures "
                "WHERE target_doc_id = ? AND src_id = ? AND dst_id = ? AND rel = ?",
                (tdid, src, dst, rel),
            )
        tgt_conn.commit()

    if reinforced_count > 0 or tombstones_count > 0 or same_shard_deletes:
        provider.flush(target_scope)

    return {
        "ok": True,
        "decision": "allow",
        "target_scope": target_scope,
        "signal_kind": eff_signal,
        "confirmed_targets": sorted(confirmed_targets),
        "confirmed_edges": confirmed_edges_list,
        "hebbian_edges_reinforced": reinforced_count,
        "tombstones_recorded": tombstones_count,
        "lower_shards_mutated": 0,
    }


def reinforce_sharded_verified_citations(
    provider: SqliteRecallShardProvider,
    viewer: ViewerContext,
    *,
    source_doc_ids: Iterable[str],
    allowed_relations: Iterable[str],
    caller_scope: ScopeId | None = None,
    involved_doc_scopes: Mapping[str, ScopeId] | None = None,
    skip_edges: Iterable[tuple[str, str, str]] = (),
    max_edges: int = 16,
    cooldown_seconds: float = 900.0,
    now_epoch: float = 0.0,
    lattice: ScopeLattice | None = None,
    writable_scopes: Iterable[ScopeId] | None = None,
    mode: ShardMode | None = None,
    cap_includes_existing: bool = False,
    source: str = "verified_citation",
    organic_delta: float | None = None,
    insert_only: bool = False,
) -> dict[str, Any]:
    """Directly reinforce verified structural citations of a completed card in sharded mode.

    Enforces ``D-20261218-06`` per-scope noninterference:
      - Computes ``target_scope = least_upper_bound(...)`` across ``caller_scope``,
        ``scope(src)``, and ``scope(dst)`` for all matched visible citation edges.
      - Returns ``decision="deny_cross_scope_incomparable"`` with ZERO writes if
        incomparable scopes are encountered.
      - Writes strictly inside ``target_scope``; lower shards are 100% immutable
        (``lower_shards_mutated == 0``).
      - Enforces per-edge cooldown deduplication via ``edge_reinforcement.last_traversed_epoch``
        and a hard ``max_edges`` cap per release.
    """
    eff_lattice = lattice if lattice is not None else provider._lattice
    eff_now = float(now_epoch)
    eff_cooldown = max(0.0, float(cooldown_seconds))
    eff_cap = max(0, int(max_edges))
    skip_set = {(str(s), str(d), str(r)) for s, d, r in skip_edges}

    def _deny(decision: str, tgt: ScopeId | None = None) -> dict[str, Any]:
        return {
            "ok": False,
            "decision": decision,
            "target_scope": tgt,
            "signal_kind": "verified_citation",
            "reinforced_edges": [],
            "hebbian_edges_reinforced": 0,
            "edges_skipped_existing": 0,
            "lower_shards_mutated": 0,
        }

    if viewer.is_static_export or not viewer.visible or eff_cap <= 0:
        return _deny(HEBBIAN_DENY_INVISIBLE)

    eff_caller = validate_scope_id(caller_scope) if caller_scope is not None else None
    if eff_caller is not None and not viewer.can_see(eff_caller):
        return _deny(HEBBIAN_DENY_INVISIBLE)

    clean_sources = sorted({str(s).strip() for s in source_doc_ids if str(s).strip()})
    clean_rels = sorted({str(r).strip() for r in allowed_relations if str(r).strip()})
    if not clean_sources or not clean_rels:
        return {
            "ok": True,
            "decision": "allow",
            "target_scope": eff_caller,
            "signal_kind": "verified_citation",
            "reinforced_edges": [],
            "hebbian_edges_reinforced": 0,
            "edges_skipped_existing": 0,
            "lower_shards_mutated": 0,
        }

    visible_unlocked = _visible_unlocked_shards(provider, viewer)
    if not visible_unlocked:
        return _deny(HEBBIAN_DENY_INVISIBLE)

    doc_scope_map: dict[str, ScopeId] = {
        str(k): validate_scope_id(v) for k, v in (involved_doc_scopes or {}).items()
    }
    open_conns: dict[ScopeId, sqlite3.Connection] = {
        shard_sc: provider.open_shard(shard_sc, mode=mode) for shard_sc in visible_unlocked
    }

    def _resolve_ep_scope(
        doc_id: str,
        edge_shard_sc: ScopeId,
        edge_conn: sqlite3.Connection,
    ) -> ScopeId | None:
        if doc_id in doc_scope_map:
            return doc_scope_map[doc_id]
        direct = _lookup_doc_scope_in_shard(edge_conn, doc_id)
        if direct is not None:
            return direct
        for other_sc in visible_unlocked:
            if other_sc == edge_shard_sc:
                continue
            if not eff_lattice.allows_downward_ref(edge_shard_sc, other_sc):
                continue
            found = _lookup_doc_scope_in_shard(open_conns[other_sc], doc_id)
            if found is not None:
                return found
        return None

    src_ph = ", ".join("?" for _ in clean_sources)
    rel_ph = ", ".join("?" for _ in clean_rels)
    seen_edges: dict[tuple[str, str, str], tuple[ScopeId, ScopeId, ScopeId]] = {}
    observed_scopes: list[ScopeId] = [eff_caller] if eff_caller is not None else []

    for shard_sc in visible_unlocked:
        conn = open_conns[shard_sc]
        rows = conn.execute(
            f"SELECT src_id, dst_id, rel FROM shard_edges "
            f"WHERE src_id IN ({src_ph}) AND rel IN ({rel_ph}) "
            f"ORDER BY src_id ASC, dst_id ASC, rel ASC",
            tuple(clean_sources) + tuple(clean_rels),
        ).fetchall()
        for r in rows:
            src = str(r["src_id"])
            dst = str(r["dst_id"])
            rel = str(r["rel"])
            if not src or not dst or src == dst or (src, dst, rel) in skip_set:
                continue
            src_sc = _resolve_ep_scope(src, shard_sc, conn)
            dst_sc = _resolve_ep_scope(dst, shard_sc, conn)
            observed_scopes.append(shard_sc)
            if src_sc is not None:
                observed_scopes.append(src_sc)
            if dst_sc is not None:
                observed_scopes.append(dst_sc)
            if src_sc is None or dst_sc is None:
                continue
            if not (viewer.can_see(src_sc) and viewer.can_see(dst_sc)):
                continue
            if not (
                eff_lattice.allows_downward_ref(shard_sc, src_sc)
                and eff_lattice.allows_downward_ref(shard_sc, dst_sc)
            ):
                continue
            if (src, dst, rel) not in seen_edges:
                seen_edges[(src, dst, rel)] = (shard_sc, src_sc, dst_sc)

    if observed_scopes:
        if eff_lattice.least_upper_bound(*tuple(dict.fromkeys(observed_scopes))) is None:
            return _deny(HEBBIAN_DENY_INCOMPARABLE)

    if not seen_edges:
        return {
            "ok": True,
            "decision": "allow",
            "target_scope": eff_caller,
            "signal_kind": "verified_citation",
            "reinforced_edges": [],
            "hebbian_edges_reinforced": 0,
            "edges_skipped_existing": 0,
            "lower_shards_mutated": 0,
        }

    all_involved: list[ScopeId] = [eff_caller] if eff_caller is not None else []
    for shard_sc, src_sc, dst_sc in seen_edges.values():
        all_involved.extend((shard_sc, src_sc, dst_sc))
    target_scope = eff_lattice.least_upper_bound(*tuple(dict.fromkeys(all_involved)))
    if target_scope is None:
        return _deny(HEBBIAN_DENY_INCOMPARABLE)
    if not viewer.can_see(target_scope) or not provider.is_unlocked(target_scope):
        return _deny(HEBBIAN_DENY_INVISIBLE, target_scope)
    if writable_scopes is not None:
        writable_set = {validate_scope_id(s) for s in writable_scopes}
        if target_scope not in writable_set:
            return _deny("skip_read_only", target_scope)

    tgt_conn = open_conns[target_scope]
    reinforced: list[list[str]] = []
    skipped_existing = 0
    candidate_keys = sorted(seen_edges.keys())
    if cap_includes_existing:
        candidate_keys = candidate_keys[:eff_cap]
    for src, dst, rel in candidate_keys:
        if not cap_includes_existing and len(reinforced) >= eff_cap:
            break
        if insert_only:
            prev = tgt_conn.execute(
                "SELECT last_traversed_epoch FROM edge_reinforcement "
                "WHERE src_id = ? AND dst_id = ? AND rel = ?",
                (src, dst, rel),
            ).fetchone()
            if prev is not None:
                skipped_existing += 1
                continue
        elif eff_cooldown > 0.0:
            prev = tgt_conn.execute(
                "SELECT last_traversed_epoch FROM edge_reinforcement "
                "WHERE src_id = ? AND dst_id = ? AND rel = ?",
                (src, dst, rel),
            ).fetchone()
            if prev is not None and abs(eff_now - float(prev["last_traversed_epoch"])) < eff_cooldown:
                skipped_existing += 1
                continue
        provider.upsert_hebbian_reinforcement(
            target_scope,
            src,
            dst,
            rel,
            delta_hits=1.0,
            now_epoch=eff_now,
            source=source,
            organic_delta=organic_delta,
            insert_only=insert_only,
            mode=mode,
        )
        reinforced.append([src, dst, rel])

    if reinforced:
        provider.flush(target_scope)

    return {
        "ok": True,
        "decision": "allow",
        "target_scope": target_scope,
        "signal_kind": "verified_citation",
        "reinforced_edges": reinforced,
        "hebbian_edges_reinforced": len(reinforced),
        "edges_skipped_existing": skipped_existing,
        "lower_shards_mutated": 0,
    }


__all__ = [
    "BINARY_MAGIC",
    "CODEC_BINARY",
    "CODEC_GZIP_BUNDLE",
    "CONSOLIDATION_META_PREFIX",
    "DEFAULT_OPAQUE_PREFIX",
    "DEFAULT_RRF_K",
    "EPISODIC_DIGEST_KIND",
    "GZIP_BUNDLE_MAGIC",
    "HEBBIAN_DENY_INCOMPARABLE",
    "HEBBIAN_DENY_INVISIBLE",
    "INGEST_META_PREFIX",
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
    "confirm_sharded_hebbian_followup",
    "deserialize_shard",
    "deserialize_shard_binary",
    "deserialize_shard_gzip_bundle",
    "ensure_card_fts_ready",
    "ensure_fts_docs_ready",
    "ingest_store_into_shards",
    "init_shard_schema",
    "is_card_fts_dirty",
    "is_fts_docs_dirty",
    "query_visible_shards",
    "record_sharded_hebbian_query_outcome",
    "reinforce_sharded_verified_citations",
    "resolve_hebbian_target_scope",
    "scope_shard_hash",
    "search_cards_visible_shards",
    "select_shard_codec",
    "serialize_shard",
    "serialize_shard_binary",
    "serialize_shard_gzip_bundle",
    "supports_sqlite_binary_codec",
    "tokenize_fts5_query",
]
