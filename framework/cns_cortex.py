# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Shared Cortex Blackboard, Semantic Leases & Cross-Pod Recall Sync.

Pure Python 3.9+ stdlib module (zero third-party deps, zero top-level
``sqlite3`` imports, zero raw filesystem IO — all persistence routes through
``cns_storage`` / ``cns_board._spi_*`` and lazy ``cns_storage_sqlite`` only
when Tier-1 ``git_indexed`` or an existing ``board.sqlite``/``leases.sqlite``
is active under ``.cns-local/tier1/``).

Core capabilities:
  1. Compact structured verified fact stream (``PROVED``, ``LANDED``,
     ``DEAD_END``, ``NEEDED_LEMMA``, ``STRATEGY_PIVOT``; target ``200-500B``,
     hard cap ``4096B``) stored in scope-partitioned JSONL, optional
     ``refs/cns/cortex/<scope_hash>`` Git ref export, and Tier-1
     ``board.sqlite::cortex_facts`` mirror.
  2. Semantic leases (``symbol:*``, ``subgoal:*``, ``approach:*``) validated
     with ``cns_path_trie.PathRadixTrie``:
       - ``exclusive`` (default): blocks duplicate symbol/subgoal claims
         across disjoint files.
       - ``race:<K>``: authorizes ``K`` distinct ``approach:*`` claims; the
         first verified ``PROVED``/``LANDED`` fact marks racing siblings
         ``superseded`` and emits ``card_superseded`` cancel/retarget wakeups.
  3. Strict ``PRIV-06`` scope partitioning via ``ViewerContext`` +
     ``ScopeLattice.leq`` on every read, write, export, and recall query.
  4. Open ``CortexSync`` / ``CortexSyncSPI`` Protocol (zero artificial
     agent-count caps) for multi-pod delta sync.
  5. Operator/Admin UI APIs:
       - ``list_cortex_facts``
       - ``list_semantic_leases``
       - ``invalidate_dead_end``
       - ``reclaim_semantic_lease`` (CAS ``expected_epoch`` + dirty backup check)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

if __package__:
    from . import cns_board
    from . import cns_hyperscale_gates
    from . import cns_path_trie
    from . import cns_storage
else:  # pragma: no cover - direct framework/ import path
    import cns_board  # type: ignore[no-redef]
    import cns_hyperscale_gates  # type: ignore[no-redef]
    import cns_path_trie  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]


VALID_FACT_TYPES: tuple[str, ...] = (
    "PROVED",
    "LANDED",
    "DEAD_END",
    "NEEDED_LEMMA",
    "STRATEGY_PIVOT",
    "ETA_CONFIDENCE",
    "FALSIFIED",
    "CONTRACT_CHANGED",
)
PROVED_FACT_TYPES: frozenset[str] = frozenset({"PROVED", "LANDED"})
NOTIFY_TRIGGER_FACT_TYPES: frozenset[str] = frozenset({"FALSIFIED", "CONTRACT_CHANGED"})
SEMANTIC_NAMESPACES: frozenset[str] = frozenset({"symbol", "subgoal", "approach"})
MAX_FACT_BYTES: int = 4096
MAX_RECEIPT_VERIFY_BYTES: int = 4 * 1024 * 1024
DEFAULT_RECALL_MAX_TOKENS: int = 4000
DEFAULT_SEMANTIC_LEASE_TTL_S: int = 1800
CORTEX_DIR_NAME: str = "cortex"
CORTEX_REF_PREFIX: str = "refs/cns/cortex"
SCOPED_NOTIFY_REF_PREFIX: str = "refs/cns/notify"

# Zero-Back-Edge Query + Scoped Notify (070_001_ADP §4.4)
MAX_SCOPED_NOTIFY_BYTES_FALLBACK: int = 240
MAX_SCOPED_NOTIFY_BYTES: int = MAX_SCOPED_NOTIFY_BYTES_FALLBACK
DEFAULT_NOTIFY_DEBOUNCE_MS_FALLBACK: int = 500
DEFAULT_COLD_SCOPE_IDLE_SECONDS_FALLBACK: int = 900
ALLOWED_SCOPED_NOTIFY_KEYS: frozenset[str] = frozenset(
    {"ev", "key", "old_sha8", "new_sha8", "rank", "epoch", "ts", "seq"}
)
VALID_CORTEX_QUERY_MODES: tuple[str, ...] = (
    "changed-since",
    "who-owns",
    "cold-scopes",
)
DEFAULT_CORTEX_NOTIFY_CONFIG_FALLBACK: dict[str, Any] = {
    "notify_max_bytes": MAX_SCOPED_NOTIFY_BYTES_FALLBACK,
    "notify_debounce_ms": DEFAULT_NOTIFY_DEBOUNCE_MS_FALLBACK,
    "cold_scope_idle_seconds": DEFAULT_COLD_SCOPE_IDLE_SECONDS_FALLBACK,
}
_WARNED_CORTEX_CONFIG_FALLBACK_ROOTS: set[str] = set()
_LOG = logging.getLogger(__name__)

# Hybrid Two-Tier depth 2..12 Ephemeral cortex_subtasks (070_001_ADP §3.3, §4)
MIN_SUBTASK_DEPTH: int = 2
DEFAULT_MAX_SUBTASK_DEPTH: int = 10
HARD_MAX_SUBTASK_DEPTH: int = 12
MAX_SUBTASKS_PER_GOAL: int = 2500
DEFAULT_MAX_CHILDREN_PER_NODE: int = 16
SPAWN_STALL_BREAKER_THRESHOLD: int = 32
VALID_SUBTASK_NODE_KINDS: frozenset[str] = frozenset({"AND", "OR", "RACE"})
VALID_SUBTASK_STATUSES: frozenset[str] = frozenset(
    {"todo", "in_progress", "verified", "superseded", "falsified"}
)

EPISTEMIC_RANK: dict[str, int] = {
    "claim": 0,
    "agreement": 1,
    "roundtrip": 2,
    "kernel": 3,
}

RACE_ROLLUP_COMMIT_GATE_DECISIONS: tuple[str, ...] = (
    "deny_unverified_fact",
    "deny_vacuous_proof",
    "deny_statement_sha_drift",
    "deny_scope_or_envelope_violation",
    "deny_stale_epoch",
    "deny_rollup_merkle_or_tiebreak",
    "deny_loser_branch_deletion",
    "allow_commit_and_supersede",
)

_SCOPE_LATTICE = cns_storage.ScopeLattice()
_RACE_MODE_RE = re.compile(r"^race:(\d+)$")
_TOKEN_RE = re.compile(r"[a-z0-9_-]{2,}")
_HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
_SHA256_PREFIXED_RE = re.compile(r"^(?:sha256:)?([0-9a-f]{64})$", re.IGNORECASE)
_RECEIPT_STATUS_RE = re.compile(r"(?im)^status\s*:\s*([A-Za-z0-9_-]+)\s*$")
_RECEIPT_EXIT_RE = re.compile(r"(?im)^exit\s+code\s*:\s*(-?\d+)\s*$")
_RECEIPT_HOLDOUT_RE = re.compile(r"(?im)^holdout\s+gate\s*:\s*([A-Za-z0-9_-]+)\s*$")
_RECEIPT_DURATION_RE = re.compile(r"(?im)^duration\s*\(s\)\s*:\s*([^\r\n]+)$")
_RECEIPT_VACUOUS_RE = re.compile(r"(?im)^(?:vacuous|has\s+sorry)\s*:\s*(true|yes|1)\s*$")
_RECEIPT_STMT_SHA_RE = re.compile(
    r"(?im)^statement\s+sha-?256\s*:\s*(?:sha256:)?([0-9a-f]{64})\s*$"
)


def evaluate_race_rollup_commit_gate(
    receipt_present: bool,
    receipt_valid: bool,
    no_vacuity_clean: bool,
    statement_sha_matched: bool,
    scope_and_envelope_valid: bool,
    fencing_epoch_matched: bool,
    merkle_rollup_and_tiebreak_valid: bool,
    no_loser_branch_deletion: bool,
) -> str:
    """Pure 256-state (2^8 -> 8 outcomes) finite gate mirroring ``RaceRollUpCommitGateMatrix.lean`` (#110).

    Positional boolean parameters match ``RaceRollUpCommitGateMatrix.lean`` 1:1:
      1. ``receipt_present`` — non-empty ``verify_receipt_sha`` attached.
      2. ``receipt_valid`` — on-disk/mirror receipt exists, hashes to ``verify_receipt_sha``, and passed.
      3. ``no_vacuity_clean`` — zero vacuous/incomplete proof markers on fact or receipt.
      4. ``statement_sha_matched`` — pinned ``statement_sha256`` / ``acceptance_sha256`` matches without drift.
      5. ``scope_and_envelope_valid`` — ``PRIV-06`` ``ScopeLattice.leq`` and non-widening subtask envelope hold.
      6. ``fencing_epoch_matched`` — winner's ``claim_epoch`` / ``pod_epoch`` matches active fencing state.
      7. ``merkle_rollup_and_tiebreak_valid`` — Merkle-folded child receipt digest and deterministic tie-break hold.
      8. ``no_loser_branch_deletion`` — superseded racing sibling branches/lemmas are retained non-destructively.
    """
    if not bool(receipt_present) or not bool(receipt_valid):
        return "deny_unverified_fact"
    if not bool(no_vacuity_clean):
        return "deny_vacuous_proof"
    if not bool(statement_sha_matched):
        return "deny_statement_sha_drift"
    if not bool(scope_and_envelope_valid):
        return "deny_scope_or_envelope_violation"
    if not bool(fencing_epoch_matched):
        return "deny_stale_epoch"
    if not bool(merkle_rollup_and_tiebreak_valid):
        return "deny_rollup_merkle_or_tiebreak"
    if not bool(no_loser_branch_deletion):
        return "deny_loser_branch_deletion"
    return "allow_commit_and_supersede"


class CortexError(RuntimeError):
    """Base error for Shared Cortex operations."""

    status_code: int = 400


class CortexCasConflictError(CortexError):
    """Raised when a semantic lease reclaim CAS epoch mismatches."""

    status_code: int = 409

    def __init__(
        self,
        message: str,
        *,
        lease_key: str = "",
        expected_epoch: int | None = None,
        actual_epoch: int | None = None,
    ) -> None:
        super().__init__(message)
        self.lease_key = lease_key
        self.expected_epoch = expected_epoch
        self.actual_epoch = actual_epoch


class CortexLeaseConflictError(CortexError):
    """Raised when an exclusive or race semantic lease claim conflicts."""

    status_code: int = 409

    def __init__(
        self,
        message: str,
        *,
        lease_key: str = "",
        conflicts: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        super().__init__(message)
        self.lease_key = lease_key
        self.conflicts = [dict(c) for c in conflicts]


class CortexNotFoundError(CortexError):
    """Raised when a cortex fact or semantic lease does not exist."""

    status_code: int = 404


class CortexPermissionError(CortexError, PermissionError):
    """Raised when a viewer lacks PRIV-06 clearance for a cortex operation."""

    status_code: int = 403


@runtime_checkable
class CortexSync(Protocol):
    """Open Tier-2 cross-pod Shared Cortex delta sync protocol (zero agent-count caps)."""

    def push_facts(self, facts: Sequence[Mapping[str, Any]]) -> dict[str, Any]: ...

    def pull_facts(
        self,
        since_seq: int = 0,
        *,
        scope_id: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]: ...

    def sync_snapshot(
        self,
        repo_root: Path | str,
        *,
        viewer: cns_storage.ViewerContext | None = None,
    ) -> dict[str, Any]: ...


# Canonical SPI alias alongside BoardTransportSPI and LeaseProviderSPI.
CortexSyncSPI = CortexSync


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _now_epoch() -> int:
    return int(time.time())


def _estimate_tokens(text: str) -> int:
    clean = str(text or "")
    if not clean:
        return 0
    return max(1, (len(clean) + 3) // 4)


def _resolve_root(repo_root: Path | str) -> Path:
    return cns_board.resolve_primary_repo_root(repo_root)


def _cortex_dir(root: Path) -> Path:
    return cns_board.board_dir(root) / CORTEX_DIR_NAME


def _cortex_lock_path(root: Path) -> Path:
    return _cortex_dir(root) / "cortex.lock"


def _scope_hash(scope_id: str) -> str:
    norm = cns_storage.normalize_scope_id(scope_id)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _normalize_scope(scope_id: str | None, *, default: str = cns_storage.SCOPE_PUBLIC) -> str:
    raw = str(scope_id or "").strip()
    if not raw:
        return default
    return cns_storage.normalize_scope_id(raw)


def _effective_viewer(viewer: cns_storage.ViewerContext | None) -> cns_storage.ViewerContext:
    return viewer if viewer is not None else cns_storage.ViewerContext.local_cli()


def _scope_visible_to_viewer(
    item_scope: str,
    viewer: cns_storage.ViewerContext,
    *,
    target_scope: str | None = None,
) -> bool:
    norm_item = _normalize_scope(item_scope, default=cns_storage.SCOPE_LOCAL_PRIVATE)
    if not viewer.can_see(norm_item):
        return False
    if target_scope is not None:
        norm_target = _normalize_scope(target_scope, default=cns_storage.SCOPE_PUBLIC)
        if norm_item != norm_target and not _SCOPE_LATTICE.leq(norm_item, norm_target):
            return False
    return True


def _facts_path(root: Path, scope_id: str) -> Path:
    norm = _normalize_scope(scope_id)
    if norm == cns_storage.SCOPE_PUBLIC:
        return _cortex_dir(root) / "facts.jsonl"
    return _cortex_dir(root) / "scopes" / _scope_hash(norm) / "facts.jsonl"


def _tombstones_path(root: Path, scope_id: str) -> Path:
    norm = _normalize_scope(scope_id)
    if norm == cns_storage.SCOPE_PUBLIC:
        return _cortex_dir(root) / "invalidations.jsonl"
    return _cortex_dir(root) / "scopes" / _scope_hash(norm) / "invalidations.jsonl"


def _wakeups_path(root: Path, scope_id: str) -> Path:
    norm = _normalize_scope(scope_id)
    if norm == cns_storage.SCOPE_PUBLIC:
        return _cortex_dir(root) / "superseded_wakeups.jsonl"
    return _cortex_dir(root) / "scopes" / _scope_hash(norm) / "superseded_wakeups.jsonl"


def _leases_path(root: Path) -> Path:
    return _cortex_dir(root) / "semantic_leases.json"


def _state_meta_path(root: Path, scope_id: str | None = None) -> Path:
    """Return scope-partitioned ``meta.json`` path (legacy root path for ``public``)."""
    if scope_id is None:
        return _cortex_dir(root) / "meta.json"
    norm = _normalize_scope(scope_id)
    if norm == cns_storage.SCOPE_PUBLIC:
        return _cortex_dir(root) / "meta.json"
    return _cortex_dir(root) / "scopes" / _scope_hash(norm) / "meta.json"


def _tier1_db_dir(root: Path) -> Path:
    return root / ".cns-local" / "tier1"


def _should_use_sqlite(root: Path, *, force: bool = False) -> bool:
    """Return True only when Tier-1 SQLite is explicitly enabled or already initialized."""
    if force:
        return True
    try:
        if __package__:
            from . import cns_scale
        else:  # pragma: no cover
            import cns_scale  # type: ignore[no-redef]
        if cns_scale.is_tier1_indexed(root):
            return True
    except Exception:  # noqa: BLE001
        pass
    db_dir = _tier1_db_dir(root)
    return (db_dir / "board.sqlite").is_file() or (db_dir / "leases.sqlite").is_file()


def _open_sqlite_store(
    root: Path,
    *,
    cfg: Mapping[str, Any] | None = None,
    mount_id: str | None = None,
) -> Any | None:
    """Lazy-import ``cns_storage_sqlite`` so Tier-0 git_plain avoids ``sqlite3`` import."""
    try:
        if __package__:
            from . import cns_scale
            from . import cns_storage_sqlite
        else:  # pragma: no cover
            import cns_scale  # type: ignore[no-redef]
            import cns_storage_sqlite  # type: ignore[no-redef]
        eff_cfg = cns_scale._effective_cfg(root, cfg)
        allow_plain, _meta_allowlist = cns_scale._projection_policy_from_cfg(
            eff_cfg,
            mount_id=mount_id or cns_scale.TIER1_MOUNT_ID,
        )
        in_memory = not allow_plain
        db_dir = None if in_memory else _tier1_db_dir(root)
        return cns_storage_sqlite.SqliteLocalStore(
            mount_id=cns_scale.TIER1_MOUNT_ID,
            repo_root=root,
            db_dir=db_dir,
            allow_plaintext_disk_index=allow_plain,
            in_memory=in_memory,
        )
    except Exception:  # noqa: BLE001
        return None


def _parse_race_k(lease_mode: str) -> int | None:
    raw = str(lease_mode or "exclusive").strip().lower()
    if raw == "exclusive":
        return None
    m = _RACE_MODE_RE.match(raw)
    if not m:
        raise ValueError(
            f"Invalid lease_mode {lease_mode!r}; expected 'exclusive' or 'race:<K>' (K >= 1)"
        )
    k = int(m.group(1))
    if k < 1:
        raise ValueError(f"race:<K> requires K >= 1, got {k}")
    return k


def _validate_semantic_key(raw_key: str) -> cns_path_trie.LeaseKey:
    parsed = cns_path_trie.parse_lease_key(raw_key)
    if parsed.namespace not in SEMANTIC_NAMESPACES:
        raise ValueError(
            f"Semantic lease key {raw_key!r} must use one of: "
            + ", ".join(f"{ns}:*" for ns in sorted(SEMANTIC_NAMESPACES))
        )
    if not parsed.segments:
        raise ValueError(f"Semantic lease key {raw_key!r} must include a non-empty target")
    return parsed


def _load_json_dict(root: Path, path: Path, default: dict[str, Any]) -> dict[str, Any]:
    raw = cns_board._spi_read_text(root, path)
    if not raw:
        return dict(default)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    return dict(default)


def _load_jsonl_records(root: Path, path: Path) -> list[dict[str, Any]]:
    raw = cns_board._spi_read_text(root, path)
    if not raw:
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


def _discover_scope_files(root: Path, filename: str) -> list[tuple[str, Path]]:
    """Return ``(hint_scope_or_hash, path)`` for public + non-public cortex JSONL files."""
    cdir = _cortex_dir(root)
    results: list[tuple[str, Path]] = []
    pub = cdir / filename
    if pub.is_file() and not pub.is_symlink():
        results.append((cns_storage.SCOPE_PUBLIC, pub))
    scopes_dir = cdir / "scopes"
    if scopes_dir.is_dir() and not scopes_dir.is_symlink():
        for child in sorted(scopes_dir.iterdir()):
            if not child.is_dir() or child.is_symlink():
                continue
            cand = child / filename
            if cand.is_file() and not cand.is_symlink():
                results.append((child.name, cand))
    return results


def _next_fact_seq_unlocked(
    root: Path,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
) -> int:
    """Return the next monotonic sequence ID partitioned strictly per scope hash.

    ``public`` continues to use legacy ``cortex/meta.json`` ``next_seq`` for
    backward compatibility. Non-public scopes store their counters inside
    ``cortex/scopes/<scope_hash>/meta.json`` so private fact volume never
    touches or leaks into ``public`` sequence IDs or timestamps.
    """
    norm_scope = _normalize_scope(scope_id)
    meta_path = _state_meta_path(root, norm_scope)
    meta = _load_json_dict(root, meta_path, {})
    if "next_seq" in meta and meta.get("next_seq") is not None:
        seq = max(1, int(meta.get("next_seq") or 1))
    else:
        # Seed past any pre-existing records in this scope's log (never reuse seq).
        existing_max = 0
        for rec in _load_jsonl_records(root, _facts_path(root, norm_scope)):
            try:
                existing_max = max(existing_max, int(rec.get("seq") or 0))
            except (TypeError, ValueError):
                continue
        seq = existing_max + 1
    meta["next_seq"] = seq + 1
    now_iso = _utc_now_iso()
    meta["updated_at"] = now_iso
    meta["last_activity_epoch"] = max(int(meta.get("last_activity_epoch") or 0), _now_epoch())
    write_kwargs: dict[str, Any] = {"scope_id": norm_scope, "indent": None}
    if norm_scope != cns_storage.SCOPE_PUBLIC:
        write_kwargs["mode"] = 0o600
    cns_board._spi_write_json(root, meta_path, meta, **write_kwargs)
    return seq


def _build_fact_id(
    seq: int,
    fact_type: str,
    target_key: str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
) -> str:
    norm_scope = _normalize_scope(scope_id)
    seed = (
        f"{seq}|{fact_type}|{target_key}"
        if norm_scope == cns_storage.SCOPE_PUBLIC
        else f"{norm_scope}|{seq}|{fact_type}|{target_key}"
    )
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]
    return f"CTX-{seq:06d}-{digest}"


def _load_leases_doc_unlocked(root: Path) -> dict[str, Any]:
    doc = _load_json_dict(root, _leases_path(root), {"version": 1, "leases": {}})
    if not isinstance(doc.get("leases"), dict):
        doc["leases"] = {}
    return doc


def _save_leases_doc_unlocked(root: Path, doc: dict[str, Any]) -> None:
    doc["updated_at"] = _utc_now_iso()
    cns_board._spi_write_json(
        root,
        _leases_path(root),
        doc,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        indent=2,
        mode=0o600,
    )


def _load_invalidations_map(
    root: Path,
    viewer: cns_storage.ViewerContext,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for _hint, path in _discover_scope_files(root, "invalidations.jsonl"):
        for rec in _load_jsonl_records(root, path):
            rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
            if not _scope_visible_to_viewer(rec_scope, viewer):
                continue
            fid = str(rec.get("fact_id") or "").strip()
            if fid:
                out[fid] = rec
    return out


def _sync_lease_to_sqlite(root: Path, lease: Mapping[str, Any], *, use_sqlite: bool) -> None:
    if not _should_use_sqlite(root, force=use_sqlite):
        return
    store = _open_sqlite_store(root)
    if store is None:
        return
    try:
        allow_plain = bool(getattr(store.capabilities(), "allow_plaintext_disk_index", True))
        if not allow_plain:
            return
        store.upsert_path_trie_lease(
            pattern=str(lease["lease_key"]),
            card_uid=str(lease.get("card_uid") or lease.get("card_id") or lease["holder"]),
            scope_id=_normalize_scope(lease.get("scope_id"), default=cns_storage.SCOPE_PUBLIC),
            holder=str(lease.get("holder") or ""),
            claim_epoch=int(lease.get("claim_epoch") or 1),
            fencing_token=int(lease.get("fencing_token") or lease.get("claim_epoch") or 1),
            lease_mode=str(lease.get("lease_mode") or "exclusive"),
            expires_at_epoch=int(lease.get("expires_at_epoch") or 0),
            status=str(lease.get("status") or "active"),
        )
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            store.close()
        except Exception:  # noqa: BLE001
            pass


def _sync_fact_to_sqlite(root: Path, fact: Mapping[str, Any], *, use_sqlite: bool) -> None:
    if not _should_use_sqlite(root, force=use_sqlite):
        return
    store = _open_sqlite_store(root)
    if store is None:
        return
    try:
        allow_plain = bool(getattr(store.capabilities(), "allow_plaintext_disk_index", True))
        if not allow_plain and not bool(getattr(store, "in_memory", False)):
            return
        raw_type = str(fact["fact_type"]).upper()
        # board.sqlite::cortex_facts CHECK accepts PROVED|DEAD_END|NEEDED_LEMMA|STRATEGY_PIVOT.
        if raw_type == "LANDED":
            db_type = "PROVED"
        elif raw_type == "FALSIFIED":
            db_type = "DEAD_END"
        elif raw_type in ("ETA_CONFIDENCE", "CONTRACT_CHANGED"):
            db_type = "STRATEGY_PIVOT"
        else:
            db_type = raw_type
        db_payload = dict(fact.get("payload") or {})
        db_payload["fact_id"] = str(fact["fact_id"])
        db_payload["event_kind"] = raw_type
        db_payload["seq"] = int(fact["seq"])
        if not allow_plain:
            db_payload = cns_storage.filter_projection_record_metadata(
                db_payload,
                sorted(cns_storage.DEFAULT_ALLOWED_NON_CONTENT_METADATA_FIELDS),
            )
        append_fn = getattr(store, "append_cortex_fact", None) or getattr(store, "insert_cortex_fact", None)
        if not callable(append_fn):
            return
        append_fn(
            scope_id=_normalize_scope(fact.get("scope_id"), default=cns_storage.SCOPE_PUBLIC),
            fact_type=db_type,
            target_key=str(fact["target_key"]) if allow_plain else "",
            approach_hash=str(fact.get("approach_hash") or ""),
            payload=db_payload,
            verify_receipt_sha=str(fact.get("verify_receipt_sha") or ""),
        )
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            store.close()
        except Exception:  # noqa: BLE001
            pass


def _safe_ref_token(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(raw or "").strip())


def _check_worktree_dirty_backup(
    root: Path,
    worktree_path: str | None,
    *,
    lease_key: str = "",
    card_id: str = "",
    claim_epoch: int | None = None,
) -> dict[str, Any]:
    """Check whether a repo-confined worktree is dirty and has a lease-specific ``refs/cns-backups/*`` ref."""
    if not worktree_path:
        return {"has_worktree": False, "confined": True, "dirty": False, "backup_refs": [], "lease_backup_refs": []}
    wt_raw = Path(worktree_path).expanduser()
    try:
        root_res = root.resolve()
        wt = wt_raw.resolve()
    except OSError:
        return {"has_worktree": False, "confined": False, "dirty": True, "backup_refs": [], "lease_backup_refs": []}
    if wt_raw.is_symlink() or not wt.is_relative_to(root_res):
        raise CortexPermissionError(
            f"Refusing worktree_path outside repository root: {worktree_path!r}"
        )
    if not wt.is_dir():
        return {"has_worktree": False, "confined": True, "dirty": False, "backup_refs": [], "lease_backup_refs": []}
    dirty = False
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(wt),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        dirty = proc.returncode == 0 and bool((proc.stdout or "").strip())
    except (OSError, subprocess.SubprocessError):
        dirty = True

    backup_refs: list[str] = []
    try:
        bproc = subprocess.run(
            ["git", "for-each-ref", "--format=%(refname)", "refs/cns-backups/"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if bproc.returncode == 0:
            backup_refs = [ln.strip() for ln in (bproc.stdout or "").splitlines() if ln.strip()]
    except (OSError, subprocess.SubprocessError):
        backup_refs = []

    tokens = {
        tok
        for tok in (
            _safe_ref_token(lease_key),
            _safe_ref_token(card_id),
        )
        if tok
    }
    epoch_suffix = f"-e{int(claim_epoch)}" if claim_epoch is not None else ""
    lease_backup_refs = [
        ref
        for ref in backup_refs
        if any(tok in ref for tok in tokens) and (not epoch_suffix or ref.endswith(epoch_suffix))
    ]
    return {
        "has_worktree": True,
        "confined": True,
        "dirty": dirty,
        "backup_refs": backup_refs,
        "lease_backup_refs": lease_backup_refs,
    }


def export_cortex_git_ref(
    repo_root: Path | str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Write a compact scope-partitioned cortex snapshot blob to ``refs/cns/cortex/<scope_hash>``."""
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    norm_scope = _normalize_scope(scope_id)
    if not eff_viewer.can_see(norm_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to export scope {norm_scope!r}"
        )
    path = _facts_path(root, norm_scope)
    raw_lines: list[str] = []
    for rec in _load_jsonl_records(root, path):
        rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if _scope_visible_to_viewer(rec_scope, eff_viewer, target_scope=norm_scope):
            raw_lines.append(json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    blob_bytes = ("\n".join(raw_lines) + ("\n" if raw_lines else "")).encode("utf-8")
    sh = _scope_hash(norm_scope)
    ref_name = f"{CORTEX_REF_PREFIX}/{sh}"
    try:
        hp = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=str(root),
            input=blob_bytes,
            capture_output=True,
            timeout=15,
            check=False,
        )
        if hp.returncode != 0:
            raise CortexError(f"git hash-object failed: {hp.stderr.decode('utf-8', errors='replace').strip()}")
        oid = hp.stdout.decode("utf-8", errors="replace").strip()
        if not _HEX_OID_RE.match(oid):
            raise CortexError(f"git hash-object returned invalid OID: {oid!r}")
        up = subprocess.run(
            ["git", "update-ref", ref_name, oid],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if up.returncode != 0:
            raise CortexError(f"git update-ref {ref_name} failed: {(up.stderr or '').strip()}")
    except (OSError, subprocess.SubprocessError) as exc:
        raise CortexError(f"Failed to export cortex ref {ref_name}: {exc}") from exc
    return {
        "ok": True,
        "ref_name": ref_name,
        "oid": oid,
        "scope_id": norm_scope,
        "fact_count": len(raw_lines),
        "bytes": len(blob_bytes),
    }


def _emit_superseded_wakeups(
    root: Path,
    *,
    fact: Mapping[str, Any],
    superseded_leases: Sequence[Mapping[str, Any]],
    post_board_message: bool = False,
) -> list[dict[str, Any]]:
    """Persist ``card_superseded`` wakeup records and notify racing sibling agents."""
    wakeups: list[dict[str, Any]] = []
    fact_scope = _normalize_scope(fact.get("scope_id"), default=cns_storage.SCOPE_PUBLIC)
    winner_holder = str((fact.get("payload") or {}).get("holder") or fact.get("author") or "winner")
    for lease in superseded_leases:
        lease_scope = _normalize_scope(lease.get("scope_id"), default=fact_scope)
        sibling_holder = str(lease.get("holder") or "").strip()
        sibling_card = str(lease.get("card_id") or lease.get("card_uid") or "").strip()
        approach = str(lease.get("approach") or "")
        wakeup = {
            "event": "card_superseded",
            "fact_id": str(fact["fact_id"]),
            "fact_type": str(fact["fact_type"]),
            "target_key": str(fact["target_key"]),
            "winner_holder": winner_holder,
            "superseded_lease_key": str(lease["lease_key"]),
            "superseded_holder": sibling_holder,
            "superseded_card_id": sibling_card,
            "superseded_approach": approach,
            "scope_id": lease_scope,
            "created_at": _utc_now_iso(),
        }
        cns_board._spi_append_jsonl(
            root,
            _wakeups_path(root, lease_scope),
            wakeup,
            scope_id=lease_scope,
        )
        # Emit board directive wakeup strictly outside cortex_lock (non-nested locking).
        if post_board_message and sibling_holder:
            target_handle = sibling_holder if sibling_holder.startswith("@") else f"@{sibling_holder}"
            try:
                cns_board.post_message(
                    root,
                    from_agent=winner_holder or "cortex",
                    to=target_handle,
                    kind="directive",
                    card=sibling_card or None,
                    allow_offline=True,
                    update_presence=False,
                    message=(
                        f"[card_superseded] {fact['target_key']} resolved by {fact['fact_type']} "
                        f"({fact['fact_id']}). Cancel/retarget {sibling_card or lease['lease_key']} "
                        f"(approach={approach or 'n/a'})."
                    ),
                )
            except Exception:  # noqa: BLE001
                # Board wakeup is best-effort; durable wakeup JSONL is already recorded.
                pass
        wakeups.append(wakeup)
    return wakeups


def _normalize_sha256_hex(raw: Any) -> str | None:
    text = str(raw or "").strip()
    if not text:
        return None
    m = _SHA256_PREFIXED_RE.fullmatch(text)
    return m.group(1).lower() if m else None


def fold_rollup_merkle_sha256(child_receipt_shas: Sequence[str]) -> str:
    """Deterministic Merkle-fold SHA-256 over child verification receipt digests."""
    cleaned: list[str] = []
    for item in child_receipt_shas:
        norm = _normalize_sha256_hex(item)
        if norm is None:
            raise ValueError(f"Invalid child receipt SHA-256 in roll-up fold: {item!r}")
        cleaned.append(norm)
    joined = "\n".join(cleaned).encode("utf-8")
    return hashlib.sha256(joined).hexdigest()


def _receipt_cache_path(root: Path, scope_id: str, sha256_hex: str) -> Path:
    norm_scope = _normalize_scope(scope_id)
    return _cortex_dir(root) / "receipts" / _scope_hash(norm_scope) / f"{sha256_hex}.json"


def _is_confined_nonsymlink_file(
    root: Path,
    candidate: Path,
    *,
    max_bytes: int = MAX_RECEIPT_VERIFY_BYTES,
) -> Path | None:
    try:
        root_res = root.resolve()
    except OSError:
        return None
    if candidate.is_symlink():
        return None
    try:
        rel_check = candidate.relative_to(root)
        cur = root
        for part in rel_check.parts:
            cur = cur / part
            if cur.is_symlink():
                return None
    except ValueError:
        try:
            cand_res_pre = candidate.resolve()
            rel_res = cand_res_pre.relative_to(root_res)
        except (OSError, ValueError):
            return None
        cur = root_res
        for part in rel_res.parts:
            cur = cur / part
            if cur.is_symlink():
                return None
    try:
        cand_res = candidate.resolve()
        if not cand_res.is_relative_to(root_res):
            return None
        if not cand_res.is_file():
            return None
        st = cand_res.stat()
        if st.st_size <= 0 or st.st_size > max_bytes:
            return None
        return cand_res
    except OSError:
        return None


def _spi_read_confined_bytes(
    root: Path,
    candidate: Path,
    *,
    max_bytes: int = MAX_RECEIPT_VERIFY_BYTES,
) -> bytes | None:
    safe_path = _is_confined_nonsymlink_file(root, candidate, max_bytes=max_bytes)
    if safe_path is None:
        return None
    try:
        cs_mod, prov = cns_board._spi_provider(root)
        ref = cns_board._spi_obj_ref(cs_mod, prov, root, safe_path)
        blob = cs_mod.unwrap_readable(
            prov.read_blob(ref, viewer=cs_mod.ViewerContext.local_cli())
        ).as_bytes()
        if len(blob) > max_bytes:
            return None
        return blob
    except Exception:  # noqa: BLE001
        return None


def _parse_and_validate_receipt_bytes(
    raw_bytes: bytes,
    expected_hex64: str,
) -> dict[str, Any]:
    """Cryptographically verify receipt SHA-256 and parse passing receipt semantics."""
    if not raw_bytes or len(raw_bytes) > MAX_RECEIPT_VERIFY_BYTES:
        return {
            "valid": False,
            "reason": "receipt_empty_or_too_large",
            "no_vacuity_clean": False,
            "statement_sha256": None,
        }
    actual_hex = hashlib.sha256(raw_bytes).hexdigest()
    if actual_hex != expected_hex64:
        return {
            "valid": False,
            "reason": "receipt_sha256_mismatch",
            "actual_sha256": actual_hex,
            "no_vacuity_clean": False,
            "statement_sha256": None,
        }
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "valid": False,
            "reason": "receipt_not_utf8",
            "no_vacuity_clean": False,
            "statement_sha256": None,
        }

    stripped = text.lstrip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            return {
                "valid": False,
                "reason": "invalid_receipt_json",
                "no_vacuity_clean": False,
                "statement_sha256": None,
            }
        if not isinstance(obj, dict):
            return {
                "valid": False,
                "reason": "receipt_json_not_object",
                "no_vacuity_clean": False,
                "statement_sha256": None,
            }
        if obj.get("valid") is False:
            return {
                "valid": False,
                "reason": "receipt_marked_invalid",
                "no_vacuity_clean": False,
                "statement_sha256": None,
            }
        st_str = str(obj.get("status") or "").strip().upper()
        passed_flag = obj.get("passed") is True or obj.get("kernel_verified") is True
        if st_str:
            status_ok = st_str == "PASS"
        else:
            status_ok = bool(passed_flag)
        has_receipt_marker = bool(
            st_str
            or "exit_code" in obj
            or "kernel_verified" in obj
            or str(obj.get("schema") or "").startswith("cns.")
        )
        raw_exit = obj.get("exit_code", 0 if passed_flag else None)
        exit_ok = not isinstance(raw_exit, bool) and raw_exit == 0
        holdout_ok = str(obj.get("holdout_gate") or "").strip().upper() != "FAIL"
        vac_bad = bool(
            obj.get("vacuous")
            or obj.get("has_sorry")
            or obj.get("unapproved_axioms")
            or obj.get("scan_vacuity_passed") is False
        )
        stmt_sha = _normalize_sha256_hex(obj.get("statement_sha256"))
        if not (has_receipt_marker and status_ok and exit_ok and holdout_ok):
            return {
                "valid": False,
                "reason": "receipt_json_not_passing",
                "no_vacuity_clean": not vac_bad,
                "statement_sha256": stmt_sha,
            }
        return {
            "valid": True,
            "reason": "ok",
            "sha256": expected_hex64,
            "no_vacuity_clean": not vac_bad,
            "statement_sha256": stmt_sha,
        }

    # Constitutional SwarmCNS / EOS Verification Receipt log format (headers before STDOUT).
    header_text = text.split("\n--- STDOUT ---\n", 1)[0]
    has_banner = stripped.startswith("EOS Verification Receipt") or stripped.startswith(
        "SwarmCNS Verification Receipt"
    )
    status_m = _RECEIPT_STATUS_RE.search(header_text)
    exit_m = _RECEIPT_EXIT_RE.search(header_text)
    if not (status_m and exit_m and (has_banner or "Card:" in header_text or "Command:" in header_text)):
        return {
            "valid": False,
            "reason": "unrecognized_receipt_format",
            "no_vacuity_clean": False,
            "statement_sha256": None,
        }
    status_val = status_m.group(1).strip().upper()
    try:
        exit_val = int(exit_m.group(1))
    except ValueError:
        exit_val = -1
    holdout_m = _RECEIPT_HOLDOUT_RE.search(header_text)
    holdout_val = holdout_m.group(1).strip().upper() if holdout_m else "NONE"
    dur_m = _RECEIPT_DURATION_RE.search(header_text)
    dur_ok = True
    if dur_m:
        try:
            dval = float(dur_m.group(1).strip())
            import math as _math

            dur_ok = _math.isfinite(dval) and dval >= 0.0
        except ValueError:
            dur_ok = False
    vac_bad = bool(_RECEIPT_VACUOUS_RE.search(header_text))
    stmt_m = _RECEIPT_STMT_SHA_RE.search(header_text)
    stmt_sha = stmt_m.group(1).lower() if stmt_m else None
    if status_val != "PASS" or exit_val != 0 or holdout_val == "FAIL" or not dur_ok:
        return {
            "valid": False,
            "reason": "receipt_status_not_pass",
            "no_vacuity_clean": not vac_bad,
            "statement_sha256": stmt_sha,
        }
    return {
        "valid": True,
        "reason": "ok",
        "sha256": expected_hex64,
        "no_vacuity_clean": not vac_bad,
        "statement_sha256": stmt_sha,
    }


def _path_is_private_evidence(root: Path, candidate: Path) -> bool:
    try:
        rel = candidate.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return True
    parts = rel.split("/")
    if parts and parts[0] in (".cns-local", ".eos-local"):
        if len(parts) >= 2 and parts[1] in ("private", "streams"):
            return True
    if "/private/" in f"/{rel}/":
        return True
    return False


def _iter_candidate_receipt_files(root: Path) -> list[Path]:
    out: list[Path] = []
    seen: set[Path] = set()

    def _collect_dir(d: Path) -> None:
        if d.is_symlink() or not d.is_dir():
            return
        try:
            entries = sorted(d.iterdir())
        except OSError:
            return
        for child in entries:
            if child.is_symlink() or not child.is_file():
                continue
            if child.suffix.lower() in (".log", ".json", ".receipt", ".txt"):
                if child not in seen:
                    seen.add(child)
                    out.append(child)

    for rel_dir in (
        "_cns/evidence",
        "_eos/evidence",
        ".cns-local/receipts",
        ".eos-local/receipts",
        ".cns-local/evidence",
        ".eos-local/evidence",
    ):
        _collect_dir(root / rel_dir)

    specs_dir = root / "specs"
    if specs_dir.is_dir() and not specs_dir.is_symlink():
        try:
            lvl1 = sorted(specs_dir.iterdir())
        except OSError:
            lvl1 = []
        for d1 in lvl1:
            if d1.is_symlink() or not d1.is_dir():
                continue
            _collect_dir(d1 / "evidence")
            _collect_dir(d1 / "_cns" / "evidence")
            _collect_dir(d1 / "_eos" / "evidence")
            try:
                lvl2 = sorted(d1.iterdir())
            except OSError:
                lvl2 = []
            for d2 in lvl2:
                if d2.is_symlink() or not d2.is_dir():
                    continue
                _collect_dir(d2 / "evidence")
                _collect_dir(d2 / "_cns" / "evidence")

    for local_name in (".cns-local", ".eos-local"):
        for sub in ("streams", "private"):
            sroot = root / local_name / sub
            if not sroot.is_dir() or sroot.is_symlink():
                continue
            try:
                schildren = sorted(sroot.iterdir())
            except OSError:
                schildren = []
            for sc in schildren:
                if sc.is_symlink() or not sc.is_dir():
                    continue
                _collect_dir(sc / "evidence")
                try:
                    grandchildren = sorted(sc.iterdir())
                except OSError:
                    grandchildren = []
                for gc in grandchildren:
                    if not gc.is_symlink() and gc.is_dir():
                        _collect_dir(gc / "evidence")
    return out


def cache_verified_cortex_receipt_bytes(
    repo_root: Path | str,
    raw_bytes: bytes,
    verify_receipt_sha: str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
) -> dict[str, Any]:
    """Validate receipt bytes against ``verify_receipt_sha`` and persist to scope-partitioned cache."""
    root = _resolve_root(repo_root)
    norm_scope = _normalize_scope(scope_id)
    expected_hex = _normalize_sha256_hex(verify_receipt_sha)
    if expected_hex is None:
        return {"valid": False, "reason": "malformed_sha256"}
    parsed = _parse_and_validate_receipt_bytes(raw_bytes, expected_hex)
    if not parsed.get("valid"):
        return parsed
    cache_path = _receipt_cache_path(root, norm_scope, expected_hex)
    doc = {
        "version": 1,
        "scope_id": norm_scope,
        "sha256": expected_hex,
        "raw_text": raw_bytes.decode("utf-8"),
        "cached_at": _utc_now_iso(),
    }
    write_kwargs: dict[str, Any] = {"scope_id": norm_scope, "indent": 2}
    if norm_scope != cns_storage.SCOPE_PUBLIC:
        write_kwargs["mode"] = 0o600
    cns_board._spi_write_json(root, cache_path, doc, **write_kwargs)
    return {
        **parsed,
        "present": True,
        "normalized_sha": f"sha256:{expected_hex}",
        "sha256_hex": expected_hex,
        "scope_id": norm_scope,
    }


def _read_cached_receipt_bytes(
    root: Path,
    target_scope: str,
    expected_hex: str,
    *,
    viewer: cns_storage.ViewerContext,
) -> bytes | None:
    receipts_root = _cortex_dir(root) / "receipts"
    candidate_scopes = [target_scope]
    if target_scope != cns_storage.SCOPE_PUBLIC:
        candidate_scopes.append(cns_storage.SCOPE_PUBLIC)
    if target_scope == cns_storage.SCOPE_LOCAL_PRIVATE:
        candidate_scopes.append(cns_storage.SCOPE_REPO_PRIVATE)

    seen_hashes: set[str] = set()
    for cand_scope in candidate_scopes:
        if not viewer.can_see(cand_scope):
            continue
        if cand_scope != target_scope and not _SCOPE_LATTICE.leq(cand_scope, target_scope):
            continue
        sh = _scope_hash(cand_scope)
        if sh in seen_hashes:
            continue
        seen_hashes.add(sh)
        cpath = receipts_root / sh / f"{expected_hex}.json"
        if _is_confined_nonsymlink_file(root, cpath) is None:
            continue
        raw = cns_board._spi_read_text(root, cpath, max_bytes=MAX_RECEIPT_VERIFY_BYTES + 4096)
        if not raw:
            continue
        try:
            doc = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(doc, dict):
            continue
        doc_scope = _normalize_scope(doc.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not _scope_visible_to_viewer(doc_scope, viewer, target_scope=target_scope):
            continue
        raw_text = doc.get("raw_text")
        if not isinstance(raw_text, str):
            continue
        raw_bytes = raw_text.encode("utf-8")
        if _parse_and_validate_receipt_bytes(raw_bytes, expected_hex).get("valid"):
            return raw_bytes
    return None


def verify_cortex_receipt(
    repo_root: Path | str,
    verify_receipt_sha: str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    receipt_path: Path | str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Verify an on-disk or mirror-cached receipt against ``verify_receipt_sha`` under ``PRIV-06``."""
    root = _resolve_root(repo_root)
    norm_scope = _normalize_scope(scope_id)
    eff_viewer = _effective_viewer(viewer)
    clean_sha = str(verify_receipt_sha or "").strip()

    if not clean_sha and receipt_path is None:
        return {
            "present": False,
            "valid": False,
            "reason": "missing_verify_receipt_sha",
            "no_vacuity_clean": True,
            "statement_sha256": None,
            "normalized_sha": "",
        }

    expected_hex = _normalize_sha256_hex(clean_sha) if clean_sha else None
    if clean_sha and expected_hex is None:
        return {
            "present": True,
            "valid": False,
            "reason": "malformed_verify_receipt_sha",
            "no_vacuity_clean": False,
            "statement_sha256": None,
            "normalized_sha": "",
        }

    # 1. Explicit receipt_path (fail-closed if supplied and invalid/escaped/mismatched).
    if receipt_path is not None and str(receipt_path).strip():
        raw_rp = str(receipt_path).strip()
        if "\x00" in raw_rp:
            return {
                "present": True,
                "valid": False,
                "reason": "invalid_receipt_path",
                "no_vacuity_clean": False,
                "statement_sha256": None,
                "normalized_sha": "",
            }
        rp = Path(raw_rp)
        if not rp.is_absolute():
            rp = root / rp
        if _path_is_private_evidence(root, rp) and norm_scope != cns_storage.SCOPE_LOCAL_PRIVATE:
            return {
                "present": True,
                "valid": False,
                "reason": "private_receipt_scope_violation",
                "no_vacuity_clean": False,
                "statement_sha256": None,
                "normalized_sha": "",
            }
        raw_bytes = _spi_read_confined_bytes(root, rp)
        if raw_bytes is None:
            return {
                "present": True,
                "valid": False,
                "reason": "receipt_path_not_found_or_unsafe",
                "no_vacuity_clean": False,
                "statement_sha256": None,
                "normalized_sha": "",
            }
        eff_hex = expected_hex or hashlib.sha256(raw_bytes).hexdigest()
        parsed = _parse_and_validate_receipt_bytes(raw_bytes, eff_hex)
        if not parsed.get("valid"):
            return {
                **parsed,
                "present": True,
                "normalized_sha": "",
            }
        return cache_verified_cortex_receipt_bytes(
            root,
            raw_bytes,
            eff_hex,
            scope_id=norm_scope,
        )

    assert expected_hex is not None
    # 2. Scope-visible Cortex receipt cache (local or synced from mirror).
    cached_bytes = _read_cached_receipt_bytes(
        root,
        norm_scope,
        expected_hex,
        viewer=eff_viewer,
    )
    if cached_bytes is not None:
        parsed = _parse_and_validate_receipt_bytes(cached_bytes, expected_hex)
        if parsed.get("valid"):
            return {
                **parsed,
                "present": True,
                "normalized_sha": f"sha256:{expected_hex}",
                "sha256_hex": expected_hex,
                "scope_id": norm_scope,
            }

    # 3. Repo-confined evidence directories matching expected_hex.
    for cand in _iter_candidate_receipt_files(root):
        if _path_is_private_evidence(root, cand) and norm_scope != cns_storage.SCOPE_LOCAL_PRIVATE:
            continue
        raw_bytes = _spi_read_confined_bytes(root, cand)
        if raw_bytes is None:
            continue
        if hashlib.sha256(raw_bytes).hexdigest() != expected_hex:
            continue
        parsed = _parse_and_validate_receipt_bytes(raw_bytes, expected_hex)
        if parsed.get("valid"):
            return cache_verified_cortex_receipt_bytes(
                root,
                raw_bytes,
                expected_hex,
                scope_id=norm_scope,
            )

    return {
        "present": True,
        "valid": False,
        "reason": "receipt_not_found_on_disk_or_mirror",
        "no_vacuity_clean": False,
        "statement_sha256": None,
        "normalized_sha": "",
    }


def read_verified_cortex_receipt_bytes(
    repo_root: Path | str,
    verify_receipt_sha: str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    viewer: cns_storage.ViewerContext | None = None,
) -> bytes | None:
    """Return verified raw receipt bytes iff present, hash-matched, passing, and scope-exportable."""
    root = _resolve_root(repo_root)
    norm_scope = _normalize_scope(scope_id)
    if norm_scope == cns_storage.SCOPE_LOCAL_PRIVATE:
        return None
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        return None
    expected_hex = _normalize_sha256_hex(verify_receipt_sha)
    if expected_hex is None:
        return None
    ver = verify_cortex_receipt(
        root,
        expected_hex,
        scope_id=norm_scope,
        viewer=eff_viewer,
    )
    if not ver.get("valid"):
        return None
    return _read_cached_receipt_bytes(root, norm_scope, expected_hex, viewer=eff_viewer)


def _evaluate_rollup_gate_for_fact_unlocked(
    root: Path,
    *,
    target_key: str,
    scope_id: str,
    winner_holder: str | None,
    winner_approach: str | None,
    norm_payload: Mapping[str, Any],
    receipt_check: Mapping[str, Any],
    now_epoch: int,
) -> str:
    """Compute all 8 boolean inputs and evaluate ``evaluate_race_rollup_commit_gate`` (#110)."""
    receipt_present = bool(receipt_check.get("present"))
    receipt_valid = bool(receipt_check.get("valid"))

    payload_vacuous = bool(
        norm_payload.get("vacuous")
        or norm_payload.get("has_sorry")
        or norm_payload.get("axiom_violation")
        or norm_payload.get("scan_vacuity_passed") is False
    )
    no_vacuity_clean = (not payload_vacuous) and bool(receipt_check.get("no_vacuity_clean", True))

    doc = _load_leases_doc_unlocked(root)
    leases: dict[str, dict[str, Any]] = doc["leases"]
    norm_target = cns_path_trie.parse_lease_key(target_key)
    trie = cns_path_trie.PathRadixTrie()
    for lkey, rec in leases.items():
        if str(rec.get("status") or "active") != "active":
            continue
        exp = int(rec.get("expires_at_epoch") or 0)
        if exp > 0 and exp <= now_epoch:
            continue
        parent_key = str(rec.get("parent_target_key") or "")
        trie.insert(lkey, owner=str(rec.get("holder") or ""), meta={"record_key": lkey})
        if parent_key:
            trie.insert(parent_key, owner=str(rec.get("holder") or ""), meta={"record_key": lkey})

    hits = trie.overlaps(norm_target)
    matched_keys = {str(h.entry.meta.get("record_key") or "") for h in hits}
    matched_keys.discard("")

    expected_stmt_shas: set[str] = set()
    raw_exp_stmt = norm_payload.get("expected_statement_sha256")
    if raw_exp_stmt is not None and str(raw_exp_stmt).strip():
        norm_exp = _normalize_sha256_hex(raw_exp_stmt)
        expected_stmt_shas.add(norm_exp or "__invalid_expected_stmt_sha__")

    scope_and_envelope_valid = norm_payload.get("envelope_valid", True) is not False
    fencing_epoch_matched = norm_payload.get("fencing_epoch_matched", True) is not False
    claimed_epoch_raw = norm_payload.get("claim_epoch")
    winner_lease_rec: dict[str, Any] | None = None

    for rkey in sorted(matched_keys):
        rec = leases.get(rkey)
        if not isinstance(rec, dict) or str(rec.get("status") or "") != "active":
            continue
        rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_PUBLIC)
        rec_holder = str(rec.get("holder") or "")
        rec_approach = str(rec.get("approach") or "")
        is_winner = (
            bool(winner_holder)
            and rec_holder == winner_holder
            and (not winner_approach or rec_approach == winner_approach)
        )
        if is_winner:
            winner_lease_rec = rec
            if rec_scope != scope_id and not _SCOPE_LATTICE.leq(scope_id, rec_scope):
                scope_and_envelope_valid = False
        lease_stmt = str(rec.get("expected_statement_sha256") or "").strip()
        if lease_stmt and (rec_scope == scope_id or _SCOPE_LATTICE.leq(scope_id, rec_scope)):
            norm_ls = _normalize_sha256_hex(lease_stmt)
            expected_stmt_shas.add(norm_ls or "__invalid_lease_stmt_sha__")

    if claimed_epoch_raw is not None:
        if isinstance(claimed_epoch_raw, bool):
            fencing_epoch_matched = False
        else:
            try:
                claimed_ep = int(claimed_epoch_raw)
            except (TypeError, ValueError):
                fencing_epoch_matched = False
            else:
                if claimed_ep < 1:
                    fencing_epoch_matched = False
                elif winner_lease_rec is not None and int(winner_lease_rec.get("claim_epoch") or 0) != claimed_ep:
                    fencing_epoch_matched = False

    statement_sha_matched = norm_payload.get("statement_sha_matched", True) is not False
    if expected_stmt_shas:
        if len(expected_stmt_shas) > 1 or any(s.startswith("__invalid") for s in expected_stmt_shas):
            statement_sha_matched = False
        else:
            pinned_stmt = next(iter(expected_stmt_shas))
            actual_stmt = _normalize_sha256_hex(
                norm_payload.get("statement_sha256") or receipt_check.get("statement_sha256")
            )
            if actual_stmt != pinned_stmt:
                statement_sha_matched = False

    merkle_rollup_and_tiebreak_valid = (
        norm_payload.get("tiebreak_valid", True) is not False
        and norm_payload.get("merkle_rollup_valid", True) is not False
    )
    raw_merkle = norm_payload.get("merkle_rollup_sha256")
    raw_children = norm_payload.get("child_receipt_shas")
    if raw_merkle is not None or raw_children is not None:
        norm_merkle = _normalize_sha256_hex(raw_merkle)
        if norm_merkle is None or not isinstance(raw_children, (list, tuple)) or not raw_children:
            merkle_rollup_and_tiebreak_valid = False
        else:
            try:
                folded = fold_rollup_merkle_sha256([str(x) for x in raw_children])
                if folded != norm_merkle:
                    merkle_rollup_and_tiebreak_valid = False
            except ValueError:
                merkle_rollup_and_tiebreak_valid = False
    elif norm_payload.get("rollup_merkle_root_sha256") is not None:
        norm_root_merkle = _normalize_sha256_hex(norm_payload.get("rollup_merkle_root_sha256"))
        if norm_root_merkle is None:
            merkle_rollup_and_tiebreak_valid = False

    no_loser_branch_deletion = not bool(
        norm_payload.get("delete_loser_branches", False)
        or norm_payload.get("request_delete_loser_branches", False)
    )

    return evaluate_race_rollup_commit_gate(
        receipt_present,
        receipt_valid,
        no_vacuity_clean,
        statement_sha_matched,
        scope_and_envelope_valid,
        fencing_epoch_matched,
        merkle_rollup_and_tiebreak_valid,
        no_loser_branch_deletion,
    )


def _supersede_racing_siblings_unlocked(
    root: Path,
    *,
    target_key: str,
    scope_id: str,
    winner_holder: str | None,
    winner_approach: str | None,
    fact_id: str,
    now_epoch: int,
) -> list[dict[str, Any]]:
    """Mark active semantic leases covering ``target_key`` as ``superseded``."""
    doc = _load_leases_doc_unlocked(root)
    leases: dict[str, dict[str, Any]] = doc["leases"]
    norm_target = cns_path_trie.parse_lease_key(target_key)
    trie = cns_path_trie.PathRadixTrie()
    for lkey, rec in leases.items():
        if str(rec.get("status") or "active") != "active":
            continue
        exp = int(rec.get("expires_at_epoch") or 0)
        if exp > 0 and exp <= now_epoch:
            continue
        parent_key = str(rec.get("parent_target_key") or "")
        trie.insert(lkey, owner=str(rec.get("holder") or ""), meta={"record_key": lkey})
        if parent_key:
            trie.insert(parent_key, owner=str(rec.get("holder") or ""), meta={"record_key": lkey})

    hits = trie.overlaps(norm_target)
    matched_keys: set[str] = {str(h.entry.meta.get("record_key") or "") for h in hits}
    matched_keys.discard("")

    superseded: list[dict[str, Any]] = []
    changed = False
    for rkey in sorted(matched_keys):
        rec = leases.get(rkey)
        if not isinstance(rec, dict) or str(rec.get("status") or "") != "active":
            continue
        rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_PUBLIC)
        # Never leak or cross-cancel incomparable scopes.
        if rec_scope != scope_id and not _SCOPE_LATTICE.leq(scope_id, rec_scope):
            continue
        rec_holder = str(rec.get("holder") or "")
        rec_approach = str(rec.get("approach") or "")
        is_winner = (
            bool(winner_holder)
            and rec_holder == winner_holder
            and (not winner_approach or rec_approach == winner_approach)
        )
        if is_winner:
            rec["status"] = "completed"
            rec["completed_by_fact"] = fact_id
            rec["updated_at"] = _utc_now_iso()
            changed = True
            continue
        rec["status"] = "superseded"
        rec["superseded_by_fact"] = fact_id
        rec["superseded_by_holder"] = winner_holder or ""
        rec["claim_epoch"] = int(rec.get("claim_epoch") or 1) + 1
        rec["updated_at"] = _utc_now_iso()
        superseded.append(dict(rec))
        changed = True

    if changed:
        _save_leases_doc_unlocked(root, doc)
    return superseded


def publish_fact(
    repo_root: Path | str,
    *,
    fact_type: str,
    target_key: str,
    payload: Mapping[str, Any] | None = None,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    approach_hash: str = "",
    verify_receipt_sha: str = "",
    receipt_path: Path | str | None = None,
    author: str = "",
    holder: str | None = None,
    winner_approach: str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    use_sqlite: bool = False,
    export_ref: bool = False,
    post_board_message: bool = False,
) -> dict[str, Any]:
    """Publish a compact verified fact to the Shared Cortex Blackboard."""
    clean_type = str(fact_type or "").strip().upper()
    if clean_type not in VALID_FACT_TYPES:
        raise ValueError(
            f"Invalid fact_type {fact_type!r}; expected one of {', '.join(VALID_FACT_TYPES)}"
        )
    clean_target = str(target_key or "").strip()
    if not clean_target:
        raise ValueError("target_key is required")
    norm_scope = _normalize_scope(scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to publish into scope {norm_scope!r}"
        )

    root = _resolve_root(repo_root)
    norm_payload = dict(payload or {})
    if holder and "holder" not in norm_payload:
        norm_payload["holder"] = str(holder)

    clean_receipt_sha = str(verify_receipt_sha or "").strip()
    eff_receipt_path = receipt_path
    if eff_receipt_path is None:
        raw_p_rcpt = norm_payload.get("verify_receipt_path") or norm_payload.get("receipt_path")
        if isinstance(raw_p_rcpt, str) and raw_p_rcpt.strip():
            eff_receipt_path = raw_p_rcpt.strip()

    receipt_check: dict[str, Any] = {
        "present": bool(clean_receipt_sha or eff_receipt_path),
        "valid": False,
        "no_vacuity_clean": True,
        "statement_sha256": None,
        "normalized_sha": "",
    }
    if clean_type in PROVED_FACT_TYPES or clean_receipt_sha or eff_receipt_path is not None:
        receipt_check = verify_cortex_receipt(
            root,
            clean_receipt_sha,
            scope_id=norm_scope,
            receipt_path=eff_receipt_path,
            viewer=eff_viewer,
        )
        if not clean_receipt_sha and receipt_check.get("valid") and receipt_check.get("normalized_sha"):
            clean_receipt_sha = str(receipt_check["normalized_sha"])

    superseded_leases: list[dict[str, Any]] = []
    rollup_gate_decision: str | None = None
    scoped_notify_delta: dict[str, Any] | None = None
    with cns_board._flock_path(_cortex_lock_path(root)):
        seq = _next_fact_seq_unlocked(root, scope_id=norm_scope)
        fact_id = _build_fact_id(seq, clean_type, clean_target, scope_id=norm_scope)
        if clean_type == "FALSIFIED":
            if receipt_check.get("valid"):
                norm_payload["receipt_verified"] = True
                norm_payload["rank"] = 3
                norm_payload["epistemic_mark"] = "kernel"
            elif clean_receipt_sha:
                # Fail-closed when an invalid/forged verify_receipt_sha was supplied.
                norm_payload["receipt_verified"] = False
                norm_payload["rank"] = min(
                    2,
                    int(norm_payload.get("rank") or 0)
                    if isinstance(norm_payload.get("rank"), int) and not isinstance(norm_payload.get("rank"), bool)
                    else 0,
                )
        fact: dict[str, Any] = {
            "seq": seq,
            "fact_id": fact_id,
            "fact_type": clean_type,
            "target_key": clean_target,
            "approach_hash": str(approach_hash or "").strip(),
            "scope_id": norm_scope,
            "author": str(author or holder or "").strip(),
            "verify_receipt_sha": clean_receipt_sha,
            "payload": norm_payload,
            "created_at": _utc_now_iso(),
        }
        encoded = json.dumps(fact, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_FACT_BYTES:
            raise ValueError(
                f"Cortex fact exceeds MAX_FACT_BYTES ({len(encoded)} > {MAX_FACT_BYTES} bytes); "
                "store large artifacts outside cortex and pass a compact summary + ref."
            )
        cns_board._spi_append_jsonl(
            root,
            _facts_path(root, norm_scope),
            fact,
            scope_id=norm_scope,
        )
        if clean_type in NOTIFY_TRIGGER_FACT_TYPES:
            raw_old_sha = str(
                norm_payload.get("old_sha")
                or norm_payload.get("old_contract_sha")
                or norm_payload.get("old_sha8")
                or ""
            )
            raw_new_sha = str(
                norm_payload.get("new_sha")
                or norm_payload.get("new_contract_sha")
                or norm_payload.get("contract_sha")
                or norm_payload.get("new_sha8")
                or clean_receipt_sha.replace("sha256:", "")
            )
            raw_rank_val = norm_payload.get("rank", norm_payload.get("epistemic_mark", 3 if receipt_check.get("valid") else 0))
            try:
                eff_notify_rank = _parse_epistemic_rank_value(raw_rank_val)
            except ValueError:
                eff_notify_rank = 3 if receipt_check.get("valid") else 0
            raw_ep_val = norm_payload.get("invalidation_epoch", norm_payload.get("epoch", seq))
            try:
                eff_notify_epoch = max(1, int(raw_ep_val))
            except (TypeError, ValueError):
                eff_notify_epoch = seq
            scoped_notify_delta = _append_scoped_notify_unlocked(
                root,
                scope_id=norm_scope,
                ev=clean_type,
                key=clean_target,
                old_sha=raw_old_sha,
                new_sha=raw_new_sha,
                rank=eff_notify_rank,
                epoch=eff_notify_epoch,
            )
        if clean_type in PROVED_FACT_TYPES:
            now_ep = _now_epoch()
            winner_id = str(holder or author or "").strip() or None
            rollup_gate_decision = _evaluate_rollup_gate_for_fact_unlocked(
                root,
                target_key=clean_target,
                scope_id=norm_scope,
                winner_holder=winner_id,
                winner_approach=winner_approach,
                norm_payload=norm_payload,
                receipt_check=receipt_check,
                now_epoch=now_ep,
            )
            if rollup_gate_decision == "allow_commit_and_supersede":
                superseded_leases = _supersede_racing_siblings_unlocked(
                    root,
                    target_key=clean_target,
                    scope_id=norm_scope,
                    winner_holder=winner_id,
                    winner_approach=winner_approach,
                    fact_id=fact_id,
                    now_epoch=now_ep,
                )

    _sync_fact_to_sqlite(root, fact, use_sqlite=use_sqlite)
    for sle in superseded_leases:
        _sync_lease_to_sqlite(root, sle, use_sqlite=use_sqlite)

    wakeups: list[dict[str, Any]] = []
    if superseded_leases:
        wakeups = _emit_superseded_wakeups(
            root,
            fact=fact,
            superseded_leases=superseded_leases,
            post_board_message=post_board_message,
        )

    ref_info: dict[str, Any] | None = None
    if export_ref:
        ref_info = export_cortex_git_ref(root, scope_id=norm_scope, viewer=eff_viewer)

    return {
        "ok": True,
        "fact": fact,
        "fact_bytes": len(encoded),
        "receipt_verified": bool(receipt_check.get("valid")),
        "rollup_gate_decision": rollup_gate_decision,
        "superseded_leases": superseded_leases,
        "superseded_wakeups": wakeups,
        "scoped_notify": scoped_notify_delta,
        "git_ref": ref_info,
    }


def list_cortex_facts(
    repo_root: Path | str,
    *,
    kind: str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    limit: int = 100,
    cursor: str | int | None = None,
) -> dict[str, Any]:
    """List Shared Cortex facts strictly filtered by ``PRIV-06`` ``ViewerContext``."""
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    clean_kind = str(kind or "").strip().upper() or None
    if clean_kind is not None and clean_kind not in VALID_FACT_TYPES:
        raise ValueError(
            f"Invalid kind {kind!r}; expected one of {', '.join(VALID_FACT_TYPES)}"
        )
    eff_limit = max(1, min(1000, int(limit)))
    after_seq: int | None = None
    if cursor is not None and str(cursor).strip():
        raw_c = str(cursor).strip()
        if raw_c.isdigit():
            after_seq = int(raw_c)
        else:
            raise ValueError(f"Invalid cursor {cursor!r}; expected numeric seq cursor")

    invalidations = _load_invalidations_map(root, eff_viewer)
    facts: list[dict[str, Any]] = []
    for _hint, path in _discover_scope_files(root, "facts.jsonl"):
        for rec in _load_jsonl_records(root, path):
            rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
            if not _scope_visible_to_viewer(rec_scope, eff_viewer):
                continue
            if clean_kind is not None and str(rec.get("fact_type") or "").upper() != clean_kind:
                continue
            fid = str(rec.get("fact_id") or "")
            inv = invalidations.get(fid)
            item = dict(rec)
            if inv is not None:
                item["invalidated"] = True
                item["invalidation"] = {
                    "actor": str(inv.get("actor") or ""),
                    "reason": str(inv.get("reason") or ""),
                    "invalidated_at": str(inv.get("created_at") or ""),
                }
            else:
                item["invalidated"] = False
            facts.append(item)

    facts.sort(key=lambda r: int(r.get("seq") or 0), reverse=True)
    if after_seq is not None:
        facts = [f for f in facts if int(f.get("seq") or 0) < after_seq]

    page = facts[:eff_limit]
    has_more = len(facts) > eff_limit
    next_cursor = str(page[-1]["seq"]) if (has_more and page) else None
    return {
        "ok": True,
        "facts": page,
        "count": len(page),
        "total_visible": len(facts),
        "has_more": has_more,
        "next_cursor": next_cursor,
        "viewer_id": eff_viewer.viewer_id,
    }


def _parse_epistemic_rank_value(raw: Any) -> int:
    if isinstance(raw, bool):
        raise ValueError(f"Invalid epistemic rank {raw!r}; expected 0..3 or mark name")
    if isinstance(raw, int):
        if 0 <= raw <= 3:
            return raw
        raise ValueError(f"Invalid integer epistemic rank {raw!r}; expected 0..3")
    clean = str(raw or "").strip().lower()
    if clean in EPISTEMIC_RANK:
        return EPISTEMIC_RANK[clean]
    if clean in ("0", "1", "2", "3"):
        return int(clean)
    raise ValueError(
        f"Invalid epistemic rank {raw!r}; expected one of {', '.join(EPISTEMIC_RANK)} or 0..3"
    )


def _infer_dead_end_original_rank_and_parity(
    root: Path,
    fact: Mapping[str, Any],
    *,
    scope_id: str,
    viewer: cns_storage.ViewerContext,
) -> tuple[int, bool]:
    """Return ``(original_rank, original_requires_verified_receipt)`` failing closed high."""
    rank = 0
    payload = fact.get("payload") if isinstance(fact.get("payload"), Mapping) else {}
    for src in (fact, payload):
        for key in ("epistemic_rank", "rank", "epistemic_mark"):
            val = src.get(key)
            if val is None or (isinstance(val, str) and not val.strip()):
                continue
            try:
                rank = max(rank, _parse_epistemic_rank_value(val))
            except ValueError:
                rank = 3
    raw_sha = str(fact.get("verify_receipt_sha") or "").strip()
    raw_path = payload.get("verify_receipt_path") or payload.get("receipt_path")
    has_receipt_claim = bool(raw_sha or (isinstance(raw_path, str) and raw_path.strip()))
    if has_receipt_claim:
        ver = verify_cortex_receipt(
            root,
            raw_sha,
            scope_id=scope_id,
            receipt_path=raw_path if isinstance(raw_path, str) else None,
            viewer=viewer,
        )
        if ver.get("valid"):
            rank = max(rank, 3)
        else:
            rank = max(rank, 3)
    requires_receipt = bool(has_receipt_claim or rank >= 2)
    return rank, requires_receipt


def invalidate_dead_end(
    repo_root: Path | str,
    fact_id: str,
    *,
    actor: str,
    reason: str,
    overturn_rank: int | str | None = None,
    verify_receipt_sha: str = "",
    verify_receipt_path: Path | str | None = None,
    roundtrip_receipt: Mapping[str, Any] | Path | str | None = None,
    independent_models: Sequence[str] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Non-destructively invalidate a ``DEAD_END`` fact enforcing ``rank(overturn) >= rank(original)`` and receipt parity."""
    clean_fid = str(fact_id or "").strip()
    clean_actor = str(actor or "").strip()
    clean_reason = str(reason or "").strip()
    if not clean_fid:
        raise ValueError("fact_id is required")
    if not clean_actor:
        raise ValueError("actor is required")
    if len(clean_reason) < 3:
        raise ValueError("reason must be at least 3 characters")

    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    found: dict[str, Any] | None = None
    found_scope = cns_storage.SCOPE_PUBLIC
    for _hint, path in _discover_scope_files(root, "facts.jsonl"):
        for rec in _load_jsonl_records(root, path):
            if str(rec.get("fact_id") or "") == clean_fid:
                rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
                if not _scope_visible_to_viewer(rec_scope, eff_viewer):
                    raise CortexPermissionError(
                        f"Viewer {eff_viewer.viewer_id!r} cannot invalidate fact {clean_fid!r} outside visible scope"
                    )
                found = rec
                found_scope = rec_scope
                break
        if found is not None:
            break

    if found is None:
        raise CortexNotFoundError(f"Cortex fact {clean_fid!r} not found")
    if str(found.get("fact_type") or "").upper() != "DEAD_END":
        raise ValueError(
            f"Fact {clean_fid!r} has type {found.get('fact_type')!r}; only DEAD_END facts can be invalidated"
        )

    original_rank, original_requires_receipt = _infer_dead_end_original_rank_and_parity(
        root,
        found,
        scope_id=found_scope,
        viewer=eff_viewer,
    )

    proven_rank = 0
    overturn_receipt_verified = False
    resolved_receipt_sha = ""

    distinct_models = {
        str(m or "").strip().lower()
        for m in (independent_models or ())
        if str(m or "").strip()
    }
    if len(distinct_models) >= 2:
        proven_rank = max(proven_rank, 1)

    if roundtrip_receipt is not None:
        rt_target: Mapping[str, Any] | Path | str = roundtrip_receipt
        if isinstance(roundtrip_receipt, (Path, str)) and not str(roundtrip_receipt).lstrip().startswith("{"):
            rt_cand = Path(roundtrip_receipt)
            if not rt_cand.is_absolute():
                rt_cand = root / rt_cand
            if _path_is_private_evidence(root, rt_cand) and found_scope != cns_storage.SCOPE_LOCAL_PRIVATE:
                raise CortexPermissionError(
                    "Refusing private roundtrip receipt for non-local_private DEAD_END overturn"
                )
            rt_bytes = _spi_read_confined_bytes(root, rt_cand)
            if rt_bytes is None:
                raise CortexError("Roundtrip receipt path not found or unsafe for DEAD_END overturn")
            rt_sha_hex = hashlib.sha256(rt_bytes).hexdigest()
            rt_target = rt_bytes.decode("utf-8", errors="replace")
        else:
            rt_encoded = (
                json.dumps(roundtrip_receipt, sort_keys=True, separators=(",", ":")).encode("utf-8")
                if isinstance(roundtrip_receipt, Mapping)
                else str(roundtrip_receipt).encode("utf-8")
            )
            rt_sha_hex = hashlib.sha256(rt_encoded).hexdigest()

        try:
            if __package__:
                from . import cns_frontier
            else:  # pragma: no cover
                import cns_frontier  # type: ignore[no-redef]
            rt_val = cns_frontier.parse_roundtrip_receipt(rt_target)
        except Exception as exc:  # noqa: BLE001
            raise CortexError(f"Failed to validate roundtrip receipt: {exc}") from exc
        if not rt_val.get("valid") or rt_val.get("epistemic_mark") != "roundtrip":
            raise CortexError(
                f"Invalid or unverified roundtrip receipt on DEAD_END overturn: {rt_val.get('reasons')}"
            )
        proven_rank = max(proven_rank, 2)
        overturn_receipt_verified = True
        resolved_receipt_sha = f"sha256:{rt_sha_hex}"

    clean_overturn_sha = str(verify_receipt_sha or "").strip()
    if clean_overturn_sha or verify_receipt_path is not None:
        rcpt_check = verify_cortex_receipt(
            root,
            clean_overturn_sha,
            scope_id=found_scope,
            receipt_path=verify_receipt_path,
            viewer=eff_viewer,
        )
        if not rcpt_check.get("valid"):
            raise CortexError(
                f"Unverified or invalid receipt on DEAD_END overturn ({clean_fid}): {rcpt_check.get('reason')}"
            )
        proven_rank = max(proven_rank, 3)
        overturn_receipt_verified = True
        resolved_receipt_sha = str(rcpt_check.get("normalized_sha") or "")

    if overturn_rank is not None:
        req_rank = _parse_epistemic_rank_value(overturn_rank)
        if req_rank >= 2 and proven_rank < req_rank:
            raise CortexError(
                f"Unverified DEAD_END overturn on {clean_fid!r}: requested rank {req_rank} "
                f"exceeds verified evidence rank {proven_rank}"
            )
        if req_rank == 1 and proven_rank < 1:
            raise CortexError(
                f"Unverified DEAD_END overturn on {clean_fid!r}: agreement rank (1) requires "
                "at least 2 independent models or a verified receipt"
            )
        eff_overturn_rank = req_rank
    else:
        eff_overturn_rank = proven_rank

    if eff_overturn_rank < original_rank:
        raise CortexError(
            f"Refusing lower-rank DEAD_END overturn on {clean_fid!r}: "
            f"rank(overturn)={eff_overturn_rank} < rank(original)={original_rank}"
        )
    if original_requires_receipt and not overturn_receipt_verified:
        raise CortexError(
            f"Refusing unverified DEAD_END overturn on {clean_fid!r}: "
            "original DEAD_END requires verified on-disk receipt parity"
        )

    tombstone = {
        "fact_id": clean_fid,
        "scope_id": found_scope,
        "actor": clean_actor,
        "reason": clean_reason,
        "original_rank": original_rank,
        "overturn_rank": eff_overturn_rank,
        "verify_receipt_sha": resolved_receipt_sha,
        "receipt_verified": overturn_receipt_verified,
        "created_at": _utc_now_iso(),
    }
    with cns_board._flock_path(_cortex_lock_path(root)):
        cns_board._spi_append_jsonl(
            root,
            _tombstones_path(root, found_scope),
            tombstone,
            scope_id=found_scope,
        )
    return {
        "ok": True,
        "fact_id": clean_fid,
        "status": "invalidated",
        "invalidation": tombstone,
    }


def claim_semantic_lease(
    repo_root: Path | str,
    lease_key: str,
    *,
    holder: str,
    card_id: str = "",
    file_path: str = "",
    lease_mode: str = "exclusive",
    approach: str = "",
    parent_target_key: str = "",
    expected_statement_sha256: str = "",
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    ttl_seconds: int = DEFAULT_SEMANTIC_LEASE_TTL_S,
    worktree_path: str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    use_sqlite: bool = False,
) -> dict[str, Any]:
    """Acquire an ``exclusive`` or ``race:<K>`` semantic lease validated via Radix Trie."""
    parsed = _validate_semantic_key(lease_key)
    race_k = _parse_race_k(lease_mode)
    clean_holder = str(holder or "").strip()
    if not clean_holder:
        raise ValueError("holder is required")
    norm_scope = _normalize_scope(scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance for scope {norm_scope!r}"
        )
    eff_ttl = max(1, int(ttl_seconds))
    now_ep = _now_epoch()
    root = _resolve_root(repo_root)

    clean_approach = str(approach or "").strip()
    clean_parent = str(parent_target_key or "").strip()
    if race_k is not None and not clean_parent:
        # For race:<K> on a subgoal/symbol, treat normalized lease_key as the parent target.
        if parsed.namespace in ("subgoal", "symbol"):
            clean_parent = parsed.normalized
    norm_parent = cns_path_trie.parse_lease_key(clean_parent).normalized if clean_parent else ""

    # Key stored in the lease map: race slots differentiate by approach so K racers coexist cleanly.
    if race_k is not None and clean_approach:
        record_key = f"{parsed.normalized}|approach:{clean_approach}"
    else:
        record_key = parsed.normalized

    with cns_board._flock_path(_cortex_lock_path(root)):
        doc = _load_leases_doc_unlocked(root)
        leases: dict[str, dict[str, Any]] = doc["leases"]

        # Build Radix Trie over active, unexpired leases.
        trie = cns_path_trie.PathRadixTrie()
        active_by_key: dict[str, dict[str, Any]] = {}
        for rkey, rec in leases.items():
            if str(rec.get("status") or "active") != "active":
                continue
            exp = int(rec.get("expires_at_epoch") or 0)
            if exp > 0 and exp <= now_ep:
                rec["status"] = "expired"
                continue
            rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_PUBLIC)
            if rec_scope != norm_scope:
                continue
            active_by_key[rkey] = rec
            trie.insert(str(rec["lease_key"]), owner=str(rec.get("holder") or ""), meta={"record_key": rkey})
            if rec.get("parent_target_key"):
                trie.insert(
                    str(rec["parent_target_key"]),
                    owner=str(rec.get("holder") or ""),
                    meta={"record_key": rkey},
                )

        # Check overlaps against parsed semantic key (and parent target if supplied).
        hit_keys: set[str] = {str(h.entry.meta.get("record_key") or "") for h in trie.overlaps(parsed)}
        if norm_parent:
            hit_keys |= {
                str(h.entry.meta.get("record_key") or "")
                for h in trie.overlaps(cns_path_trie.parse_lease_key(norm_parent))
            }
        hit_keys.discard("")
        conflicts = [active_by_key[hk] for hk in sorted(hit_keys) if hk in active_by_key]

        if race_k is None:
            # Exclusive mode: block ANY conflicting active holder (even across disjoint files).
            blocking = [
                c for c in conflicts
                if not (str(c.get("holder") or "") == clean_holder and str(c.get("card_id") or "") == str(card_id or ""))
            ]
            if blocking:
                raise CortexLeaseConflictError(
                    f"Semantic lease conflict on {parsed.normalized!r}: already held by "
                    f"{blocking[0].get('holder')} (card={blocking[0].get('card_id') or 'n/a'}, "
                    f"file={blocking[0].get('file_path') or 'n/a'})",
                    lease_key=parsed.normalized,
                    conflicts=blocking,
                )
        else:
            # Race mode: block if exclusive holder exists, race:<K> cap escalation is attempted,
            # duplicate holder already holds a slot on this target, duplicate approach, or >= K racers.
            exclusive_blocks = [
                c for c in conflicts if _parse_race_k(str(c.get("lease_mode") or "exclusive")) is None
            ]
            if exclusive_blocks:
                raise CortexLeaseConflictError(
                    f"Cannot start race on {parsed.normalized!r}: held exclusively by {exclusive_blocks[0].get('holder')}",
                    lease_key=parsed.normalized,
                    conflicts=exclusive_blocks,
                )
            existing_ks = [
                ek
                for ek in (
                    _parse_race_k(str(c.get("lease_mode") or "exclusive")) for c in conflicts
                )
                if ek is not None
            ]
            if existing_ks:
                min_existing_k = min(existing_ks)
                if race_k > min_existing_k:
                    raise CortexLeaseConflictError(
                        f"Cannot escalate race cap on {parsed.normalized!r} from race:{min_existing_k} to race:{race_k}",
                        lease_key=parsed.normalized,
                        conflicts=conflicts,
                    )
            same_holder_other_slot = [
                c for c in conflicts
                if str(c.get("holder") or "") == clean_holder
                and str(c.get("record_key") or "") != record_key
            ]
            if same_holder_other_slot:
                raise CortexLeaseConflictError(
                    f"Duplicate race holder {clean_holder!r} already holds a slot on {parsed.normalized!r}",
                    lease_key=parsed.normalized,
                    conflicts=same_holder_other_slot,
                )
            same_approach = [
                c for c in conflicts
                if clean_approach and str(c.get("approach") or "") == clean_approach
                and str(c.get("holder") or "") != clean_holder
            ]
            if same_approach:
                raise CortexLeaseConflictError(
                    f"Duplicate race approach {clean_approach!r} on {parsed.normalized!r}",
                    lease_key=parsed.normalized,
                    conflicts=same_approach,
                )
            distinct_racers = {
                str(c.get("holder") or "")
                for c in conflicts
                if str(c.get("holder") or "") != clean_holder
            }
            if len(distinct_racers) >= race_k:
                raise CortexLeaseConflictError(
                    f"Race capacity reached ({race_k}/{race_k}) on {parsed.normalized!r}",
                    lease_key=parsed.normalized,
                    conflicts=conflicts,
                )

        clean_stmt_sha = str(expected_statement_sha256 or "").strip()
        if clean_stmt_sha and _normalize_sha256_hex(clean_stmt_sha) is None:
            raise ValueError(
                f"Invalid expected_statement_sha256 {expected_statement_sha256!r}; expected 64-char hex SHA-256"
            )
        prev = leases.get(record_key) or {}
        next_epoch = int(prev.get("claim_epoch") or 0) + 1
        lease_rec: dict[str, Any] = {
            "record_key": record_key,
            "lease_key": parsed.normalized,
            "namespace": parsed.namespace,
            "static_prefix": parsed.static_prefix_str,
            "parent_target_key": norm_parent,
            "expected_statement_sha256": _normalize_sha256_hex(clean_stmt_sha) or "",
            "approach": clean_approach,
            "lease_mode": f"race:{race_k}" if race_k is not None else "exclusive",
            "holder": clean_holder,
            "card_id": str(card_id or "").strip(),
            "card_uid": str(card_id or clean_holder).strip(),
            "file_path": str(file_path or "").strip(),
            "worktree_path": str(worktree_path or "").strip() or None,
            "scope_id": norm_scope,
            "claim_epoch": next_epoch,
            "fencing_token": next_epoch,
            "ttl_seconds": eff_ttl,
            "acquired_at_epoch": now_ep,
            "expires_at_epoch": now_ep + eff_ttl,
            "status": "active",
            "updated_at": _utc_now_iso(),
        }
        leases[record_key] = lease_rec
        _save_leases_doc_unlocked(root, doc)

    _sync_lease_to_sqlite(root, lease_rec, use_sqlite=use_sqlite)
    return {"ok": True, "lease": lease_rec}


def claim_semantic_race(
    repo_root: Path | str,
    target_key: str,
    *,
    k: int,
    approach: str,
    holder: str,
    card_id: str = "",
    file_path: str = "",
    expected_statement_sha256: str = "",
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    ttl_seconds: int = DEFAULT_SEMANTIC_LEASE_TTL_S,
    viewer: cns_storage.ViewerContext | None = None,
    use_sqlite: bool = False,
) -> dict[str, Any]:
    """Convenience helper to claim one of ``K`` distinct ``approach:*`` slots in a race."""
    eff_k = int(k)
    if eff_k < 1:
        raise ValueError("k must be >= 1")
    clean_approach = str(approach or "").strip()
    if not clean_approach:
        raise ValueError("approach is required for race:<K> claims")
    norm_approach = (
        clean_approach if clean_approach.startswith("approach:") else f"approach:{clean_approach}"
    )
    return claim_semantic_lease(
        repo_root,
        target_key,
        holder=holder,
        card_id=card_id,
        file_path=file_path,
        lease_mode=f"race:{eff_k}",
        approach=norm_approach,
        parent_target_key=target_key,
        expected_statement_sha256=expected_statement_sha256,
        scope_id=scope_id,
        ttl_seconds=ttl_seconds,
        viewer=viewer,
        use_sqlite=use_sqlite,
    )


def list_semantic_leases(
    repo_root: Path | str,
    *,
    namespace: str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """List semantic leases strictly filtered by ``PRIV-06`` ``ViewerContext``."""
    clean_ns = str(namespace or "").strip().lower() or None
    if clean_ns is not None and clean_ns not in cns_path_trie.KNOWN_SEMANTIC_NAMESPACES:
        raise ValueError(
            f"Invalid namespace {namespace!r}; expected one of "
            + ", ".join(sorted(cns_path_trie.KNOWN_SEMANTIC_NAMESPACES))
        )
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    eff_limit = max(1, min(1000, int(limit)))
    now_ep = _now_epoch()

    doc = _load_leases_doc_unlocked(root)
    rows: list[dict[str, Any]] = []
    for rec in (doc.get("leases") or {}).values():
        if not isinstance(rec, dict):
            continue
        rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not _scope_visible_to_viewer(rec_scope, eff_viewer):
            continue
        if clean_ns is not None and str(rec.get("namespace") or "") != clean_ns:
            continue
        item = dict(rec)
        exp = int(item.get("expires_at_epoch") or 0)
        if item.get("status") == "active" and exp > 0 and exp <= now_ep:
            item["status"] = "expired"
        rows.append(item)

    rows.sort(key=lambda r: (str(r.get("status") != "active"), str(r.get("lease_key") or ""), str(r.get("approach") or "")))
    page = rows[:eff_limit]
    return {
        "ok": True,
        "leases": page,
        "count": len(page),
        "total_visible": len(rows),
        "viewer_id": eff_viewer.viewer_id,
    }


def reclaim_semantic_lease(
    repo_root: Path | str,
    lease_key: str,
    *,
    expected_epoch: int,
    actor: str,
    reason: str,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """CAS-reclaim a semantic lease via Lean #97 gate, bumping ``claim_epoch + 1`` after dirty backup check."""
    clean_key = str(lease_key or "").strip()
    clean_actor = str(actor or "").strip()
    clean_reason = str(reason or "").strip()
    if not clean_key:
        raise ValueError("lease_key is required")
    if not clean_actor:
        raise ValueError("actor is required")
    if len(clean_reason) < 3:
        raise ValueError("reason must be at least 3 characters")

    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    with cns_board._flock_path(_cortex_lock_path(root)):
        doc = _load_leases_doc_unlocked(root)
        leases: dict[str, dict[str, Any]] = doc["leases"]
        rec = leases.get(clean_key)
        if rec is None:
            # Allow matching by normalized lease_key when unambiguous.
            matches = [v for v in leases.values() if str(v.get("lease_key") or "") == clean_key]
            if len(matches) == 1:
                rec = matches[0]
        if rec is None:
            raise CortexNotFoundError(f"Semantic lease {clean_key!r} not found")

        rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not _scope_visible_to_viewer(rec_scope, eff_viewer):
            raise CortexPermissionError(
                f"Viewer {eff_viewer.viewer_id!r} lacks clearance to reclaim lease {clean_key!r}"
            )
        actual_epoch = int(rec.get("claim_epoch") or 0)
        token_match = actual_epoch == int(expected_epoch)
        if not token_match:
            gate_dec = cns_hyperscale_gates.evaluate_lease_reap_fencing_gate(
                holder_alive=False,
                ttl_expired=True,
                skew_grace_elapsed=True,
                fencing_token_match=False,
                human_revoked=bool(rec.get("human_revoked", False)),
                dirty_backup_present=False,
            )
            raise CortexCasConflictError(
                f"CAS mismatch reclaiming {clean_key!r} ({gate_dec}): expected_epoch={expected_epoch}, actual_epoch={actual_epoch}",
                lease_key=clean_key,
                expected_epoch=int(expected_epoch),
                actual_epoch=actual_epoch,
            )

        backup_info = _check_worktree_dirty_backup(
            root,
            rec.get("worktree_path"),
            lease_key=str(rec.get("lease_key") or clean_key),
            card_id=str(rec.get("card_id") or ""),
            claim_epoch=actual_epoch,
        )
        dirty_backup_ok = (not bool(backup_info.get("dirty"))) or bool(backup_info.get("lease_backup_refs"))
        gate_dec = cns_hyperscale_gates.evaluate_lease_reap_fencing_gate(
            holder_alive=False,
            ttl_expired=True,
            skew_grace_elapsed=True,
            fencing_token_match=True,
            human_revoked=bool(rec.get("human_revoked", False)),
            dirty_backup_present=dirty_backup_ok,
        )
        if gate_dec != "allow_reap_and_reset":
            err = CortexLeaseConflictError(
                f"Refusing to reclaim semantic lease {clean_key!r} ({gate_dec}): "
                "dirty worktree requires a lease-specific backup ref under refs/cns-backups/ before reap.",
                lease_key=clean_key,
            )
            raise err

        new_epoch = actual_epoch + 1
        rec["status"] = "reclaimed"
        rec["claim_epoch"] = new_epoch
        rec["fencing_token"] = new_epoch
        rec["reclaimed_by"] = clean_actor
        rec["reclaim_reason"] = clean_reason
        rec["dirty_backup_check"] = backup_info
        rec["updated_at"] = _utc_now_iso()
        _save_leases_doc_unlocked(root, doc)

    _sync_lease_to_sqlite(root, rec, use_sqlite=False)
    return {
        "ok": True,
        "lease": dict(rec),
        "new_epoch": new_epoch,
        "dirty_backup_check": backup_info,
    }


def _tokenize_for_recall(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(str(text or "").lower()))


def query_cortex_for_recall(
    repo_root: Path | str,
    query_text: str,
    *,
    target_keys: Sequence[str] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    target_scope: str | None = None,
    max_tokens: int = DEFAULT_RECALL_MAX_TOKENS,
    limit: int = 12,
) -> dict[str, Any]:
    """Sub-10ms local Shared Cortex recall query bounded to ``<= max_tokens`` and PRIV-06 partitioned.

    Surfaces:
      - ``proved_lemmas``: neighboring ``PROVED`` / ``LANDED`` facts
      - ``dead_ends``: active (non-invalidated) ``DEAD_END`` traps
      - ``needed_lemmas``: open ``NEEDED_LEMMA`` contracts
      - ``strategy_pivots``: latest ``STRATEGY_PIVOT`` notices
      - ``active_leases``: in-flight semantic sibling claims
    """
    t0 = time.perf_counter()
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    eff_budget = max(64, min(DEFAULT_RECALL_MAX_TOKENS, int(max_tokens)))
    eff_limit = max(1, min(50, int(limit)))

    q_tokens = _tokenize_for_recall(query_text)
    t_keys = {str(k or "").strip().lower() for k in (target_keys or ()) if str(k or "").strip()}
    for tk in list(t_keys):
        q_tokens |= _tokenize_for_recall(tk)

    invalidations = _load_invalidations_map(root, eff_viewer)
    proved: list[tuple[float, dict[str, Any]]] = []
    dead_ends: list[tuple[float, dict[str, Any]]] = []
    needed: list[tuple[float, dict[str, Any]]] = []
    pivots: list[tuple[float, dict[str, Any]]] = []

    def _score(target: str, payload: Mapping[str, Any]) -> float:
        t_low = target.lower()
        score = 0.0
        if t_low in t_keys:
            score += 5.0
        elif any(tk in t_low or t_low in tk for tk in t_keys if tk):
            score += 3.0
        hay = _tokenize_for_recall(f"{target} {json.dumps(payload, default=str)}")
        if q_tokens and hay:
            overlap = len(q_tokens & hay)
            score += overlap / max(1.0, float(len(q_tokens)) ** 0.5)
        return score

    for _hint, path in _discover_scope_files(root, "facts.jsonl"):
        for rec in _load_jsonl_records(root, path):
            rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
            if not _scope_visible_to_viewer(rec_scope, eff_viewer, target_scope=target_scope):
                continue
            fid = str(rec.get("fact_id") or "")
            ftype = str(rec.get("fact_type") or "").upper()
            if ftype == "DEAD_END" and fid in invalidations:
                continue
            s = _score(str(rec.get("target_key") or ""), rec.get("payload") or {})
            if q_tokens or t_keys:
                if s <= 0.0 and ftype not in ("STRATEGY_PIVOT", "CONTRACT_CHANGED"):
                    continue
            if ftype in PROVED_FACT_TYPES:
                proved.append((s, rec))
            elif ftype in ("DEAD_END", "FALSIFIED"):
                dead_ends.append((s, rec))
            elif ftype == "NEEDED_LEMMA":
                needed.append((s, rec))
            elif ftype in ("STRATEGY_PIVOT", "CONTRACT_CHANGED"):
                pivots.append((s, rec))

    now_ep = _now_epoch()
    leases_doc = _load_leases_doc_unlocked(root)
    active_claims: list[tuple[float, dict[str, Any]]] = []
    for rec in (leases_doc.get("leases") or {}).values():
        if not isinstance(rec, dict) or str(rec.get("status") or "") != "active":
            continue
        exp = int(rec.get("expires_at_epoch") or 0)
        if exp > 0 and exp <= now_ep:
            continue
        rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not _scope_visible_to_viewer(rec_scope, eff_viewer, target_scope=target_scope):
            continue
        s = _score(str(rec.get("lease_key") or ""), rec)
        if (q_tokens or t_keys) and s <= 0.0:
            continue
        active_claims.append((s, rec))

    def _sort_pick(items: list[tuple[float, dict[str, Any]]], cap: int) -> list[dict[str, Any]]:
        items.sort(key=lambda pair: (pair[0], int(pair[1].get("seq") or pair[1].get("claim_epoch") or 0)), reverse=True)
        return [pair[1] for pair in items[:cap]]

    used_tokens = 0
    truncated = False

    def _trim_bucket(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nonlocal used_tokens, truncated
        kept: list[dict[str, Any]] = []
        for item in items:
            cost = _estimate_tokens(json.dumps(item, ensure_ascii=False, separators=(",", ":")))
            if used_tokens + cost > eff_budget:
                truncated = True
                break
            used_tokens += cost
            kept.append(item)
        return kept

    sel_dead = _trim_bucket(_sort_pick(dead_ends, eff_limit))
    sel_proved = _trim_bucket(_sort_pick(proved, eff_limit))
    sel_claims = _trim_bucket(_sort_pick(active_claims, eff_limit))
    sel_needed = _trim_bucket(_sort_pick(needed, eff_limit))
    sel_pivots = _trim_bucket(_sort_pick(pivots, min(4, eff_limit)))

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "ok": True,
        "dead_ends": sel_dead,
        "proved_lemmas": sel_proved,
        "active_leases": sel_claims,
        "needed_lemmas": sel_needed,
        "strategy_pivots": sel_pivots,
        "estimated_tokens": used_tokens,
        "max_tokens": eff_budget,
        "truncated": truncated,
        "elapsed_ms": round(elapsed_ms, 3),
        "viewer_id": eff_viewer.viewer_id,
    }


def format_cortex_recall_markdown(result: Mapping[str, Any], *, max_chars: int = 1200) -> str:
    """Render a compact Markdown summary of Shared Cortex recall results."""
    lines: list[str] = []
    if result.get("dead_ends"):
        lines.append("DEAD_END traps:")
        for d in list(result["dead_ends"])[:3]:
            p = d.get("payload") or {}
            blocker = str(p.get("blocker") or p.get("reason") or p.get("summary") or "").strip()[:120]
            lines.append(f"- [DEAD_END] {d.get('target_key')}: {blocker or d.get('fact_id')}")
    if result.get("proved_lemmas"):
        lines.append("PROVED neighbors:")
        for f in list(result["proved_lemmas"])[:3]:
            p = f.get("payload") or {}
            sig = str(p.get("signature") or p.get("summary") or "").strip()[:120]
            lines.append(f"- [{f.get('fact_type')}] {f.get('target_key')}: {sig or f.get('fact_id')}")
    if result.get("active_leases"):
        lines.append("Active semantic claims:")
        for ls in list(result["active_leases"])[:3]:
            lines.append(
                f"- [{ls.get('lease_mode')}] {ls.get('lease_key')} held by {ls.get('holder')}"
            )
    if result.get("strategy_pivots"):
        lines.append("STRATEGY_PIVOT:")
        for pv in list(result["strategy_pivots"])[:2]:
            p = pv.get("payload") or {}
            lines.append(f"- {pv.get('target_key')}: {str(p.get('summary') or pv.get('fact_id'))[:120]}")
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max(16, max_chars - 3)].rstrip() + "..."
    return text


class LocalGitRefCortexSync:
    """Default local-repo implementation of :class:`CortexSync`."""

    def __init__(self, repo_root: Path | str) -> None:
        self.repo_root = _resolve_root(repo_root)

    def push_facts(self, facts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        pushed = 0
        for fact in facts:
            publish_fact(
                self.repo_root,
                fact_type=str(fact["fact_type"]),
                target_key=str(fact["target_key"]),
                payload=fact.get("payload") or {},
                scope_id=str(fact.get("scope_id") or cns_storage.SCOPE_PUBLIC),
                approach_hash=str(fact.get("approach_hash") or ""),
                verify_receipt_sha=str(fact.get("verify_receipt_sha") or ""),
                author=str(fact.get("author") or ""),
                post_board_message=False,
            )
            pushed += 1
        return {"ok": True, "pushed": pushed}

    def pull_facts(
        self,
        since_seq: int = 0,
        *,
        scope_id: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        eff_scope = _normalize_scope(scope_id) if scope_id else cns_storage.SCOPE_PUBLIC
        eff_limit = max(1, int(limit))
        min_seq = int(since_seq)
        viewer = cns_storage.ViewerContext.create("cortex_sync", visible=frozenset({eff_scope}))
        invalidations = _load_invalidations_map(self.repo_root, viewer)
        rows: list[dict[str, Any]] = []
        for _hint, path in _discover_scope_files(self.repo_root, "facts.jsonl"):
            for rec in _load_jsonl_records(self.repo_root, path):
                rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
                if not _scope_visible_to_viewer(rec_scope, viewer, target_scope=eff_scope):
                    continue
                if int(rec.get("seq") or 0) <= min_seq:
                    continue
                item = dict(rec)
                fid = str(rec.get("fact_id") or "")
                inv = invalidations.get(fid)
                if inv is not None:
                    item["invalidated"] = True
                    item["invalidation"] = {
                        "actor": str(inv.get("actor") or ""),
                        "reason": str(inv.get("reason") or ""),
                        "invalidated_at": str(inv.get("created_at") or ""),
                    }
                else:
                    item["invalidated"] = False
                rows.append(item)
        rows.sort(key=lambda f: int(f.get("seq") or 0))
        return rows[:eff_limit]

    def sync_snapshot(
        self,
        repo_root: Path | str,
        *,
        viewer: cns_storage.ViewerContext | None = None,
    ) -> dict[str, Any]:
        eff_viewer = _effective_viewer(viewer)
        scope = (
            cns_storage.SCOPE_PUBLIC
            if eff_viewer.can_see(cns_storage.SCOPE_PUBLIC)
            else sorted(eff_viewer.visible)[0]
        )
        return export_cortex_git_ref(repo_root, scope_id=scope, viewer=eff_viewer)


# ---------------------------------------------------------------------------
# Hybrid Two-Tier depth 2..12 Ephemeral cortex_subtasks & 6-Tuple Envelope
# ---------------------------------------------------------------------------


class CortexEnvelopeViolationError(CortexPermissionError):
    """Raised when a child subtask attempts to widen its inherited 6-tuple envelope."""

    status_code: int = 403


class CortexSubtaskLimitError(CortexError):
    """Raised when subtask depth (>12), goal count (>2500), fanout, or stall breaker trips."""

    status_code: int = 400

    def __init__(self, message: str, *, gate_decision: str = "") -> None:
        super().__init__(message)
        self.gate_decision = gate_decision


def _hash_run_token(raw_token: str) -> str:
    clean = str(raw_token or "").strip()
    if not clean:
        raise CortexEnvelopeViolationError("CNS_RUN_TOKEN in 6-tuple subtask envelope must be non-empty")
    if clean.startswith("token_sha256:"):
        hex_part = clean.split(":", 1)[1].strip().lower()
        if len(hex_part) == 64 and all(ch in "0123456789abcdef" for ch in hex_part):
            return hex_part
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()


def _normalize_owns_prefix_tuple(raw_owns: Any) -> tuple[str, ...]:
    if isinstance(raw_owns, str):
        items = [raw_owns] if raw_owns.strip() else []
    elif isinstance(raw_owns, (list, tuple, set, frozenset)):
        items = [str(x).strip() for x in raw_owns if str(x).strip()]
    else:
        items = []
    if not items:
        raise CortexEnvelopeViolationError(
            "owns_paths_trie_prefix in 6-tuple subtask envelope must be non-empty"
        )
    normalized: list[str] = []
    for item in items:
        parsed = cns_path_trie.parse_lease_key(item)
        if not parsed.segments or ".." in parsed.segments:
            raise CortexEnvelopeViolationError(
                f"Invalid or escaping pattern in owns_paths_trie_prefix: {item!r}"
            )
        if parsed.normalized not in normalized:
            normalized.append(parsed.normalized)
    return tuple(normalized)


@dataclass(frozen=True)
class SubtaskEnvelope:
    """Non-widening 6-tuple security envelope inherited across ``depth 2..12`` ``cortex_subtasks``.

    Components:
      1. ``scope_id`` — ``PRIV-06`` scope obeying ``ScopeLattice.leq(parent, child)``.
      2. ``owns_paths_trie_prefix`` — non-empty path/semantic prefixes validated via :class:`PathRadixTrie`.
      3. ``parent_budget_pool_id`` — immutable depth-1 budget reservation pool identifier.
      4. ``parent_acceptance_sha256`` — immutable 64-hex SHA-256 of depth-1 acceptance/statement.
      5. ``parent_claim_epoch`` — immutable positive fencing epoch of the depth-1 checkpoint claim.
      6. ``run_token_sha256`` — SHA-256 digest of ``CNS_RUN_TOKEN`` (zero plaintext token storage on disk).
    """

    scope_id: str
    owns_paths_trie_prefix: tuple[str, ...]
    parent_budget_pool_id: str
    parent_acceptance_sha256: str
    parent_claim_epoch: int
    run_token_sha256: str

    @classmethod
    def coerce(cls, obj: SubtaskEnvelope | Mapping[str, Any] | Sequence[Any]) -> SubtaskEnvelope:
        if isinstance(obj, cls):
            return obj
        if isinstance(obj, Mapping):
            raw_scope = str(obj.get("scope_id") or "").strip()
            if not raw_scope or not cns_storage.is_valid_scope_id(raw_scope):
                raise CortexEnvelopeViolationError(f"Invalid scope_id in 6-tuple envelope: {raw_scope!r}")
            owns = _normalize_owns_prefix_tuple(
                obj.get("owns_paths_trie_prefix")
                if obj.get("owns_paths_trie_prefix") is not None
                else obj.get("owns_paths")
            )
            pool_id = str(obj.get("parent_budget_pool_id") or "").strip()
            if not pool_id:
                raise CortexEnvelopeViolationError("parent_budget_pool_id is required in 6-tuple envelope")
            acc_sha = _normalize_sha256_hex(obj.get("parent_acceptance_sha256"))
            if acc_sha is None:
                raise CortexEnvelopeViolationError(
                    f"Invalid parent_acceptance_sha256 in 6-tuple envelope: {obj.get('parent_acceptance_sha256')!r}"
                )
            raw_ep = obj.get("parent_claim_epoch")
            if isinstance(raw_ep, bool) or not isinstance(raw_ep, int) or raw_ep < 1:
                raise CortexEnvelopeViolationError(
                    f"Invalid parent_claim_epoch in 6-tuple envelope: {raw_ep!r}"
                )
            raw_tok_hash = str(obj.get("run_token_sha256") or "").strip().lower()
            if len(raw_tok_hash) == 64 and all(c in "0123456789abcdef" for c in raw_tok_hash):
                tok_sha = raw_tok_hash
            else:
                raw_tok = (
                    obj.get("CNS_RUN_TOKEN")
                    if obj.get("CNS_RUN_TOKEN") is not None
                    else obj.get("cns_run_token", obj.get("run_token"))
                )
                tok_sha = _hash_run_token(str(raw_tok or ""))
            return cls(
                scope_id=cns_storage.normalize_scope_id(raw_scope),
                owns_paths_trie_prefix=owns,
                parent_budget_pool_id=pool_id,
                parent_acceptance_sha256=acc_sha,
                parent_claim_epoch=int(raw_ep),
                run_token_sha256=tok_sha,
            )
        if isinstance(obj, (tuple, list)) and len(obj) == 6:
            return cls.coerce(
                {
                    "scope_id": obj[0],
                    "owns_paths_trie_prefix": obj[1],
                    "parent_budget_pool_id": obj[2],
                    "parent_acceptance_sha256": obj[3],
                    "parent_claim_epoch": obj[4],
                    "CNS_RUN_TOKEN": obj[5],
                }
            )
        raise CortexEnvelopeViolationError(
            f"Expected SubtaskEnvelope, dict, or 6-tuple, got {type(obj).__name__}"
        )

    def as_tuple(self) -> tuple[str, tuple[str, ...], str, str, int, str]:
        return (
            self.scope_id,
            self.owns_paths_trie_prefix,
            self.parent_budget_pool_id,
            self.parent_acceptance_sha256,
            self.parent_claim_epoch,
            f"token_sha256:{self.run_token_sha256}",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "scope_id": self.scope_id,
            "owns_paths_trie_prefix": list(self.owns_paths_trie_prefix),
            "parent_budget_pool_id": self.parent_budget_pool_id,
            "parent_acceptance_sha256": self.parent_acceptance_sha256,
            "parent_claim_epoch": self.parent_claim_epoch,
            "run_token_sha256": self.run_token_sha256,
        }


def validate_subtask_envelope_narrowing(
    parent_envelope: SubtaskEnvelope | Mapping[str, Any] | Sequence[Any],
    child_envelope: SubtaskEnvelope | Mapping[str, Any] | Sequence[Any],
) -> SubtaskEnvelope:
    """Enforce monotonic non-widening across all 6 components of ``SubtaskEnvelope``."""
    p_env = SubtaskEnvelope.coerce(parent_envelope)
    c_env = SubtaskEnvelope.coerce(child_envelope)

    # 1. scope_id obeys ScopeLattice.leq(parent, child): child can never widen visibility
    #    (e.g. local_private -> public or tenant:a -> tenant:b is forbidden).
    if c_env.scope_id != p_env.scope_id and not _SCOPE_LATTICE.leq(p_env.scope_id, c_env.scope_id):
        raise CortexEnvelopeViolationError(
            f"Subtask scope widening denied (PRIV-06): parent={p_env.scope_id!r} -> child={c_env.scope_id!r}"
        )

    # 2. owns_paths_trie_prefix can only narrow, never widen (validated via PathRadixTrie).
    narrow_ok, violations = cns_path_trie.check_prefix_narrowing(
        c_env.owns_paths_trie_prefix,
        p_env.owns_paths_trie_prefix,
    )
    if not narrow_ok:
        raise CortexEnvelopeViolationError(
            f"Subtask owns_paths_trie_prefix widening denied: {violations} outside parent {list(p_env.owns_paths_trie_prefix)}"
        )

    # 3. parent_budget_pool_id invariant
    if c_env.parent_budget_pool_id != p_env.parent_budget_pool_id:
        raise CortexEnvelopeViolationError(
            f"Subtask parent_budget_pool_id drift denied: {c_env.parent_budget_pool_id!r} != {p_env.parent_budget_pool_id!r}"
        )

    # 4. parent_acceptance_sha256 invariant
    if c_env.parent_acceptance_sha256 != p_env.parent_acceptance_sha256:
        raise CortexEnvelopeViolationError(
            f"Subtask parent_acceptance_sha256 drift denied: {c_env.parent_acceptance_sha256!r} != {p_env.parent_acceptance_sha256!r}"
        )

    # 5. parent_claim_epoch invariant
    if c_env.parent_claim_epoch != p_env.parent_claim_epoch:
        raise CortexEnvelopeViolationError(
            f"Subtask parent_claim_epoch mismatch denied: {c_env.parent_claim_epoch} != {p_env.parent_claim_epoch}"
        )

    # 6. CNS_RUN_TOKEN constant-time digest match
    if not hmac.compare_digest(c_env.run_token_sha256, p_env.run_token_sha256):
        raise CortexEnvelopeViolationError("Subtask CNS_RUN_TOKEN mismatch denied")

    return c_env


_CORTEX_SUBTASKS_SCHEMA_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS cortex_subtasks (
        mount_id TEXT NOT NULL,
        goal_id TEXT NOT NULL,
        subtask_id TEXT NOT NULL,
        subtask_key TEXT NOT NULL,
        parent_id TEXT NOT NULL,
        depth INTEGER NOT NULL,
        node_kind TEXT NOT NULL DEFAULT 'AND',
        status TEXT NOT NULL DEFAULT 'todo',
        scope_id TEXT NOT NULL,
        owns_paths_json TEXT NOT NULL,
        parent_budget_pool_id TEXT NOT NULL,
        parent_acceptance_sha256 TEXT NOT NULL,
        parent_claim_epoch INTEGER NOT NULL,
        run_token_sha256 TEXT NOT NULL,
        wave INTEGER NOT NULL DEFAULT 0,
        verify_receipt_sha TEXT NOT NULL DEFAULT '',
        axiom_count INTEGER NOT NULL DEFAULT 0,
        proof_tokens INTEGER NOT NULL DEFAULT 0,
        check_time_ms REAL NOT NULL DEFAULT 0.0,
        payload_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (mount_id, goal_id, parent_claim_epoch, subtask_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_cortex_subtasks_goal
        ON cortex_subtasks(mount_id, goal_id, parent_claim_epoch, depth, parent_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_cortex_subtasks_scope
        ON cortex_subtasks(mount_id, scope_id, goal_id, parent_claim_epoch)
    """,
)

_SUBTASK_POOL_LOCK = threading.RLock()
_SUBTASK_SQLITE_POOL: dict[str, tuple[int, Any]] = {}
_SUBTASK_JSONL_INDEX: dict[str, tuple[tuple[int, int], dict[tuple[str, int, str], dict[str, Any]]]] = {}
_SCOPE_SUB_TRIE_CACHE: dict[tuple[str, str], tuple[tuple[int, int], cns_path_trie.PathRadixTrie]] = {}
_NOTIFY_DELTAS_TAIL_CACHE: dict[str, tuple[int, int, list[dict[str, Any]]]] = {}


def close_subtask_stores() -> None:
    """Close pooled subtask SQLite handles and clear in-memory JSONL/trie caches."""
    with _SUBTASK_POOL_LOCK:
        for _key, (_ino, store) in list(_SUBTASK_SQLITE_POOL.items()):
            try:
                store.close()
            except Exception:  # noqa: BLE001
                pass
        _SUBTASK_SQLITE_POOL.clear()
        _SUBTASK_JSONL_INDEX.clear()
        _SCOPE_SUB_TRIE_CACHE.clear()
        _NOTIFY_DELTAS_TAIL_CACHE.clear()


def _scope_allows_plaintext_disk_index(
    eff_cfg: Mapping[str, Any],
    *,
    scope_id: str | None = None,
) -> bool:
    if __package__:
        from . import cns_scale
    else:  # pragma: no cover
        import cns_scale  # type: ignore[no-redef]
    if not cns_scale._all_mounts_allow_plaintext(eff_cfg):
        return False
    allow_top, _ = cns_scale._projection_policy_from_cfg(eff_cfg)
    if not allow_top:
        return False
    if scope_id:
        storage_cfg = eff_cfg.get("storage") if isinstance(eff_cfg, Mapping) else None
        raw_mounts = storage_cfg.get("mounts") if isinstance(storage_cfg, Mapping) else None
        if isinstance(raw_mounts, Mapping):
            for _mid, mspec in raw_mounts.items():
                if isinstance(mspec, Mapping) and mspec.get("default_scope") == scope_id:
                    if mspec.get("allow_plaintext_disk_index") is False or mspec.get("in_memory") is True:
                        return False
    return True


def _subtask_allow_plaintext_sqlite(
    root: Path,
    *,
    cfg: Mapping[str, Any] | None = None,
    scope_id: str | None = None,
    for_write: bool = True,
) -> bool:
    if __package__:
        from . import cns_scale
    else:  # pragma: no cover
        import cns_scale  # type: ignore[no-redef]
    eff_cfg = cns_scale._effective_cfg(root, cfg)
    if not _scope_allows_plaintext_disk_index(eff_cfg, scope_id=scope_id):
        return False
    board_db = _tier1_db_dir(root) / "board.sqlite"
    tier1_active = cns_scale.is_tier1_indexed(root, cfg=eff_cfg)
    if cns_scale._is_storage_mode_pinned(eff_cfg) and not tier1_active:
        # Pinned Tier-0 git_plain repos never create or write .cns-local/tier1/*.sqlite.
        return False
    if not for_write and not tier1_active and not board_db.is_file():
        return False
    return True


def _get_subtask_sqlite_store(root: Path, *, cfg: Mapping[str, Any] | None = None) -> Any:
    """Return a WAL ``SqliteLocalStore`` initialized with ``board.sqlite::cortex_subtasks``."""
    if __package__:
        from . import cns_scale
        from . import cns_storage_sqlite
    else:  # pragma: no cover
        import cns_scale  # type: ignore[no-redef]
        import cns_storage_sqlite  # type: ignore[no-redef]

    eff_cfg = cns_scale._effective_cfg(root, cfg)
    allow_plain = _scope_allows_plaintext_disk_index(eff_cfg)
    if not allow_plain:
        raise CortexPermissionError(
            "Plaintext disk SQLite index is disabled by storage.allow_plaintext_disk_index=false"
        )
    db_dir = _tier1_db_dir(root)
    board_db_path = db_dir / "board.sqlite"
    key = str(root.resolve())

    with _SUBTASK_POOL_LOCK:
        cached = _SUBTASK_SQLITE_POOL.get(key)
        if cached is not None:
            cached_ino, cached_store = cached
            try:
                st = board_db_path.stat()
                if st.st_ino == cached_ino:
                    return cached_store
            except OSError:
                pass
            try:
                cached_store.close()
            except Exception:  # noqa: BLE001
                pass
            _SUBTASK_SQLITE_POOL.pop(key, None)

        store = cns_storage_sqlite.SqliteLocalStore(
            mount_id=cns_scale.TIER1_MOUNT_ID,
            repo_root=root,
            db_dir=db_dir,
            allow_plaintext_disk_index=allow_plain,
            in_memory=False,
            fsync_mode="batch",
        )

        def _init_table(conn: Any) -> None:
            cols = conn.execute("PRAGMA table_info(cortex_subtasks)").fetchall()
            if cols:
                pk_cols = [str(c["name"]) for c in cols if int(c["pk"] or 0) > 0]
                if "parent_claim_epoch" not in pk_cols:
                    conn.execute("ALTER TABLE cortex_subtasks RENAME TO _cortex_subtasks_v1")
                    for stmt in _CORTEX_SUBTASKS_SCHEMA_SQL:
                        conn.execute(stmt)
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO cortex_subtasks (
                            mount_id, goal_id, subtask_id, subtask_key, parent_id, depth,
                            node_kind, status, scope_id, owns_paths_json, parent_budget_pool_id,
                            parent_acceptance_sha256, parent_claim_epoch, run_token_sha256,
                            wave, verify_receipt_sha, axiom_count, proof_tokens, check_time_ms,
                            payload_json, created_at, updated_at
                        )
                        SELECT
                            mount_id, goal_id, subtask_id, subtask_key, parent_id, depth,
                            node_kind, status, scope_id, owns_paths_json, parent_budget_pool_id,
                            parent_acceptance_sha256, parent_claim_epoch, run_token_sha256,
                            wave, verify_receipt_sha, axiom_count, proof_tokens, check_time_ms,
                            payload_json, created_at, updated_at
                        FROM _cortex_subtasks_v1
                        """
                    )
                    conn.execute("DROP TABLE _cortex_subtasks_v1")
                    return
            for stmt in _CORTEX_SUBTASKS_SCHEMA_SQL:
                conn.execute(stmt)

        store._board_db.run_write(_init_table)
        cur_ino = board_db_path.stat().st_ino if board_db_path.is_file() else 0
        _SUBTASK_SQLITE_POOL[key] = (cur_ino, store)
        return store


def _subtasks_jsonl_path(root: Path, scope_id: str) -> Path:
    norm = _normalize_scope(scope_id)
    return _cortex_dir(root) / "scopes" / _scope_hash(norm) / "subtasks.jsonl"


def _load_subtasks_jsonl_scope_unlocked(root: Path, scope_id: str) -> dict[tuple[str, int, str], dict[str, Any]]:
    path = _subtasks_jsonl_path(root, scope_id)
    cache_key = str(path)
    if not path.is_file() or path.is_symlink():
        _SUBTASK_JSONL_INDEX.pop(cache_key, None)
        return {}
    st = path.stat()
    sig = (st.st_mtime_ns, st.st_size)
    cached = _SUBTASK_JSONL_INDEX.get(cache_key)
    if cached is not None and cached[0] == sig:
        return cached[1]

    records: dict[tuple[str, int, str], dict[str, Any]] = {}
    for rec in _load_jsonl_records(root, path):
        gid = str(rec.get("goal_id") or "").strip()
        sid = str(rec.get("subtask_id") or "").strip()
        ep = int(rec.get("parent_claim_epoch") or 1)
        if gid and sid:
            if rec.get("status") == "expired_epoch":
                records.pop((gid, ep, sid), None)
            else:
                records[(gid, ep, sid)] = rec
    _SUBTASK_JSONL_INDEX[cache_key] = (sig, records)
    return records


def _append_subtask_jsonl_unlocked(root: Path, scope_id: str, record: dict[str, Any]) -> None:
    if __package__:
        from . import cns_storage_git
    else:  # pragma: no cover
        import cns_storage_git  # type: ignore[no-redef]

    norm_scope = _normalize_scope(scope_id)
    path = _subtasks_jsonl_path(root, norm_scope)
    existing = dict(_load_subtasks_jsonl_scope_unlocked(root, norm_scope))
    line_bytes = (
        json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    post_st, _written = cns_storage_git.fast_o_append_line(
        path,
        line_bytes,
        fsync_mode="batch",
        mode=0o600,
    )
    triple = (str(record["goal_id"]), int(record.get("parent_claim_epoch") or 1), str(record["subtask_id"]))
    if record.get("status") == "expired_epoch":
        existing.pop(triple, None)
    else:
        existing[triple] = dict(record)
    _SUBTASK_JSONL_INDEX[str(path)] = ((post_st.st_mtime_ns, post_st.st_size), existing)


def _load_all_subtasks_for_goal_unlocked(
    root: Path,
    goal_id: str,
    *,
    use_sqlite_backend: bool,
    claim_epoch: int | None = None,
    active_epoch_only: bool = True,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    all_epoch_rows: list[dict[str, Any]] = []
    if use_sqlite_backend:
        store = _get_subtask_sqlite_store(root, cfg=cfg)
        mount_id = store.mount_id

        def _q(conn: Any) -> list[Any]:
            if claim_epoch is not None:
                return conn.execute(
                    """
                    SELECT * FROM cortex_subtasks
                    WHERE mount_id = ? AND goal_id = ? AND parent_claim_epoch = ? AND status != 'expired_epoch'
                    ORDER BY depth ASC, subtask_id ASC
                    """,
                    (mount_id, goal_id, int(claim_epoch)),
                ).fetchall()
            return conn.execute(
                """
                SELECT * FROM cortex_subtasks
                WHERE mount_id = ? AND goal_id = ? AND status != 'expired_epoch'
                ORDER BY parent_claim_epoch ASC, depth ASC, subtask_id ASC
                """,
                (mount_id, goal_id),
            ).fetchall()

        rows = store._board_db.run_read(_q)
        all_epoch_rows = [_sqlite_row_to_subtask_dict(r) for r in rows]
    else:
        scopes_dir = _cortex_dir(root) / "scopes"
        if scopes_dir.is_dir() and not scopes_dir.is_symlink():
            for child in sorted(scopes_dir.iterdir()):
                if not child.is_dir() or child.is_symlink():
                    continue
                cand = child / "subtasks.jsonl"
                if not cand.is_file() or cand.is_symlink():
                    continue
                cache_key = str(cand)
                st = cand.stat()
                sig = (st.st_mtime_ns, st.st_size)
                cached = _SUBTASK_JSONL_INDEX.get(cache_key)
                if cached is not None and cached[0] == sig:
                    by_triple = cached[1]
                else:
                    by_triple = {}
                    for rec in _load_jsonl_records(root, cand):
                        g = str(rec.get("goal_id") or "").strip()
                        s = str(rec.get("subtask_id") or "").strip()
                        ep = int(rec.get("parent_claim_epoch") or 1)
                        if g and s:
                            if rec.get("status") == "expired_epoch":
                                by_triple.pop((g, ep, s), None)
                            else:
                                by_triple[(g, ep, s)] = rec
                    _SUBTASK_JSONL_INDEX[cache_key] = (sig, by_triple)
                for (g, ep, _s), rec in by_triple.items():
                    if g != goal_id:
                        continue
                    if claim_epoch is not None and ep != int(claim_epoch):
                        continue
                    all_epoch_rows.append(dict(rec))

    if not all_epoch_rows:
        return {}
    if claim_epoch is not None:
        return {str(r["subtask_id"]): r for r in all_epoch_rows}
    if active_epoch_only:
        max_ep = max(int(r.get("parent_claim_epoch") or 1) for r in all_epoch_rows)
        return {
            str(r["subtask_id"]): r
            for r in all_epoch_rows
            if int(r.get("parent_claim_epoch") or 1) == max_ep
        }
    merged: dict[str, dict[str, Any]] = {}
    for r in sorted(all_epoch_rows, key=lambda x: (int(x.get("parent_claim_epoch") or 1), int(x["depth"]), str(x["subtask_id"]))):
        merged[f"{int(r.get('parent_claim_epoch') or 1)}:{r['subtask_id']}"] = r
    return merged


def _sqlite_row_to_subtask_dict(row: Any) -> dict[str, Any]:
    owns_list = json.loads(str(row["owns_paths_json"] or "[]"))
    payload_dict = json.loads(str(row["payload_json"] or "{}"))
    return {
        "goal_id": str(row["goal_id"]),
        "subtask_id": str(row["subtask_id"]),
        "subtask_key": str(row["subtask_key"]),
        "parent_id": str(row["parent_id"]),
        "depth": int(row["depth"]),
        "node_kind": str(row["node_kind"]),
        "status": str(row["status"]),
        "scope_id": str(row["scope_id"]),
        "owns_paths_trie_prefix": list(owns_list),
        "parent_budget_pool_id": str(row["parent_budget_pool_id"]),
        "parent_acceptance_sha256": str(row["parent_acceptance_sha256"]),
        "parent_claim_epoch": int(row["parent_claim_epoch"]),
        "run_token_sha256": str(row["run_token_sha256"]),
        "wave": int(row["wave"]),
        "verify_receipt_sha": str(row["verify_receipt_sha"] or ""),
        "axiom_count": int(row["axiom_count"]),
        "proof_tokens": int(row["proof_tokens"]),
        "check_time_ms": float(row["check_time_ms"]),
        "payload": payload_dict,
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _normalize_subtask_key(subtask_id_or_key: str) -> tuple[str, str]:
    raw = str(subtask_id_or_key or "").strip()
    if not raw:
        raise ValueError("subtask_id / subtask_key is required")
    if raw.startswith("subgoal:"):
        subtask_id = raw[len("subgoal:") :].strip()
    else:
        subtask_id = raw
    if not subtask_id:
        raise ValueError(f"Invalid empty subgoal identifier: {subtask_id_or_key!r}")
    parsed = _validate_semantic_key(f"subgoal:{subtask_id}")
    return subtask_id, parsed.normalized


def spawn_cortex_subtask(
    repo_root: Path | str,
    *,
    goal_id: str,
    subtask_id: str,
    parent_id: str,
    depth: int,
    envelope: SubtaskEnvelope | Mapping[str, Any] | Sequence[Any],
    parent_envelope: SubtaskEnvelope | Mapping[str, Any] | Sequence[Any] | None = None,
    node_kind: str = "AND",
    wave: int = 0,
    payload: Mapping[str, Any] | None = None,
    max_depth: int = HARD_MAX_SUBTASK_DEPTH,
    max_subtasks_per_goal: int = MAX_SUBTASKS_PER_GOAL,
    max_children_per_node: int | None = None,
    check_spawn_stall_breaker: bool = False,
    stall_breaker_max_spawns: int = SPAWN_STALL_BREAKER_THRESHOLD,
    ceremony_level: str = "c0_frontier_primitives",
    spend_band: str = "green",
    viewer: cns_storage.ViewerContext | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Spawn a ``depth 2..12`` ephemeral ``subgoal:*`` row in Cortex SQLite (or JSONL fallback).

    Decoupled from static YAML ``6/40`` blueprint caps, creates **zero** ``_cns/work/*.md``
    files, and mechanically enforces the non-widening 6-tuple ``SubtaskEnvelope``.
    """
    if __package__:
        from . import cns_scale
    else:  # pragma: no cover
        import cns_scale  # type: ignore[no-redef]

    clean_goal = str(goal_id or "").strip()
    if not clean_goal:
        raise ValueError("goal_id is required")
    clean_parent = str(parent_id or "").strip()
    if not clean_parent:
        raise ValueError("parent_id is required")
    norm_subtask_id, norm_subtask_key = _normalize_subtask_key(subtask_id)

    if isinstance(depth, bool) or not isinstance(depth, int):
        raise ValueError(f"depth must be an integer in 2..12, got {depth!r}")
    if depth < MIN_SUBTASK_DEPTH:
        raise ValueError(
            f"depth {depth} < {MIN_SUBTASK_DEPTH}: depth 0..1 are tracked _cns/work/<ID>.md checkpoint cards"
        )

    eff_max_depth = min(HARD_MAX_SUBTASK_DEPTH, int(max_depth))
    depth_ok = depth <= eff_max_depth and depth <= HARD_MAX_SUBTASK_DEPTH
    gate_dec = cns_scale.evaluate_dynamic_surge_ceremony_gate(
        ceremony_level=ceremony_level,
        spend_band=spend_band,
        mechanical_gates_valid=True,
        depth_within_ceiling_12=depth_ok,
        impossibility_triggered=False,
        autonomous_reframe_mandate=False,
        surge_triggered=False,
        subtree_stall_detected=False,
    )
    if not depth_ok or gate_dec == "deny_depth_above_12":
        raise CortexSubtaskLimitError(
            f"Subtask depth {depth} exceeds allowed ceiling {eff_max_depth} (hard ceiling {HARD_MAX_SUBTASK_DEPTH})",
            gate_decision="deny_depth_above_12",
        )
    if gate_dec == "deny_non_green_budget_surge":
        raise CortexSubtaskLimitError(
            f"Subtask spawn blocked by red spend_band ({gate_dec})",
            gate_decision=gate_dec,
        )

    clean_kind = str(node_kind or "AND").strip().upper()
    if clean_kind not in VALID_SUBTASK_NODE_KINDS:
        raise ValueError(f"Invalid node_kind {node_kind!r}; expected one of {sorted(VALID_SUBTASK_NODE_KINDS)}")

    child_env = SubtaskEnvelope.coerce(envelope)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(child_env.scope_id):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to spawn subtask in scope {child_env.scope_id!r}"
        )

    if parent_envelope is not None:
        validate_subtask_envelope_narrowing(parent_envelope, child_env)

    root = _resolve_root(repo_root)
    use_sqlite_backend = _subtask_allow_plaintext_sqlite(
        root,
        cfg=cfg,
        scope_id=child_env.scope_id,
        for_write=True,
    )
    eff_goal_cap = max(1, min(MAX_SUBTASKS_PER_GOAL, int(max_subtasks_per_goal)))
    now_iso = _utc_now_iso()
    active_ep = int(child_env.parent_claim_epoch)

    with cns_board._flock_path(_cortex_lock_path(root)):
        parent_lookup_id = (
            clean_parent[len("subgoal:") :].strip()
            if clean_parent.startswith("subgoal:")
            else clean_parent
        )

        if use_sqlite_backend:
            store = _get_subtask_sqlite_store(root, cfg=cfg)
            mount_id = store.mount_id

            def _preflight_sql(conn: Any) -> tuple[bool, int, dict[str, Any] | None, int, int, int, int]:
                max_ep_row = conn.execute(
                    "SELECT COALESCE(MAX(parent_claim_epoch), 0) AS mep FROM cortex_subtasks WHERE mount_id = ? AND goal_id = ? AND status != 'expired_epoch'",
                    (mount_id, clean_goal),
                ).fetchone()
                max_seen_ep = int(max_ep_row["mep"] or 0)
                dup_row = conn.execute(
                    "SELECT 1 FROM cortex_subtasks WHERE mount_id = ? AND goal_id = ? AND parent_claim_epoch = ? AND subtask_id = ? AND status != 'expired_epoch'",
                    (mount_id, clean_goal, active_ep, norm_subtask_id),
                ).fetchone()
                total_cnt = int(
                    conn.execute(
                        "SELECT COUNT(*) AS c FROM cortex_subtasks WHERE mount_id = ? AND goal_id = ? AND parent_claim_epoch = ? AND status != 'expired_epoch'",
                        (mount_id, clean_goal, active_ep),
                    ).fetchone()["c"]
                )
                p_dict: dict[str, Any] | None = None
                if depth > MIN_SUBTASK_DEPTH:
                    prow = conn.execute(
                        "SELECT * FROM cortex_subtasks WHERE mount_id = ? AND goal_id = ? AND parent_claim_epoch = ? AND subtask_id = ? AND status != 'expired_epoch'",
                        (mount_id, clean_goal, active_ep, parent_lookup_id),
                    ).fetchone()
                    if prow is not None:
                        p_dict = _sqlite_row_to_subtask_dict(prow)
                sib_cnt = 0
                if max_children_per_node is not None:
                    sib_cnt = int(
                        conn.execute(
                            "SELECT COUNT(*) AS c FROM cortex_subtasks WHERE mount_id = ? AND goal_id = ? AND parent_claim_epoch = ? AND parent_id IN (?, ?) AND status != 'expired_epoch'",
                            (mount_id, clean_goal, active_ep, clean_parent, parent_lookup_id),
                        ).fetchone()["c"]
                    )
                distinct_waves_cnt = 0
                verified_cnt = 0
                if check_spawn_stall_breaker:
                    sb_row = conn.execute(
                        """
                        SELECT
                            COUNT(DISTINCT wave) AS wcnt,
                            COALESCE(SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END), 0) AS vcnt,
                            MAX(CASE WHEN wave = ? THEN 1 ELSE 0 END) AS has_cur_wave
                        FROM cortex_subtasks
                        WHERE mount_id = ? AND goal_id = ? AND parent_claim_epoch = ? AND status != 'expired_epoch'
                        """,
                        (int(wave), mount_id, clean_goal, active_ep),
                    ).fetchone()
                    distinct_waves_cnt = int(sb_row["wcnt"] or 0) + (
                        0 if int(sb_row["has_cur_wave"] or 0) else 1
                    )
                    verified_cnt = int(sb_row["vcnt"] or 0)
                return (
                    dup_row is not None,
                    total_cnt,
                    p_dict,
                    sib_cnt,
                    distinct_waves_cnt,
                    verified_cnt,
                    max_seen_ep,
                )

            (
                is_dup,
                total_existing,
                parent_row,
                sibling_count,
                distinct_waves_count,
                verified_wins,
                max_seen_epoch,
            ) = store._board_db.run_read(_preflight_sql)
        else:
            all_epochs_map = _load_all_subtasks_for_goal_unlocked(
                root,
                clean_goal,
                use_sqlite_backend=False,
                claim_epoch=None,
                active_epoch_only=False,
                cfg=cfg,
            )
            max_seen_epoch = max(
                (int(r.get("parent_claim_epoch") or 1) for r in all_epochs_map.values()),
                default=0,
            )
            existing_all = {
                str(r["subtask_id"]): r
                for r in all_epochs_map.values()
                if int(r.get("parent_claim_epoch") or 1) == active_ep
            }
            is_dup = norm_subtask_id in existing_all
            total_existing = len(existing_all)
            parent_row = existing_all.get(parent_lookup_id) if depth > MIN_SUBTASK_DEPTH else None
            sibling_count = (
                sum(
                    1
                    for r in existing_all.values()
                    if str(r.get("parent_id")) in (clean_parent, parent_lookup_id)
                )
                if max_children_per_node is not None
                else 0
            )
            if check_spawn_stall_breaker:
                verified_wins = sum(1 for r in existing_all.values() if r.get("status") == "verified")
                distinct_waves_count = len(
                    {int(r.get("wave") or 0) for r in existing_all.values()} | {int(wave)}
                )
            else:
                verified_wins = 0
                distinct_waves_count = 0

        if max_seen_epoch > active_ep:
            raise CortexEnvelopeViolationError(
                f"Stale subtask parent_claim_epoch {active_ep} < active epoch {max_seen_epoch} on goal {clean_goal!r}"
            )

        if is_dup:
            raise CortexLeaseConflictError(
                f"Duplicate cortex_subtask {norm_subtask_id!r} under goal {clean_goal!r} (epoch={active_ep})",
                lease_key=norm_subtask_key,
            )

        if total_existing >= eff_goal_cap:
            raise CortexSubtaskLimitError(
                f"Goal {clean_goal!r} reached max_subtasks_per_goal ceiling ({eff_goal_cap})",
                gate_decision="deny_subtask_count_exceeded",
            )

        if depth > MIN_SUBTASK_DEPTH:
            if parent_row is None:
                raise CortexNotFoundError(
                    f"Parent subtask {clean_parent!r} not found under goal {clean_goal!r} for depth-{depth} child"
                )
            if int(parent_row["depth"]) != depth - 1:
                raise ValueError(
                    f"Parent subtask {clean_parent!r} has depth {parent_row['depth']}, expected {depth - 1}"
                )
            stored_parent_env = SubtaskEnvelope.coerce(parent_row)
            validate_subtask_envelope_narrowing(stored_parent_env, child_env)

        if max_children_per_node is not None:
            fanout_cap = max(1, int(max_children_per_node))
            if sibling_count >= fanout_cap:
                raise CortexSubtaskLimitError(
                    f"Parent {clean_parent!r} reached max_children_per_node ({fanout_cap})",
                    gate_decision="deny_max_children_exceeded",
                )

        if check_spawn_stall_breaker:
            if __package__:
                from . import cns_adaptive
            else:  # pragma: no cover
                import cns_adaptive  # type: ignore[no-redef]
            projected_spawns = total_existing + 1
            sb_res = cns_adaptive.check_spawn_stall_breaker(
                total_spawns=projected_spawns,
                distinct_waves=distinct_waves_count,
                verified_wins=verified_wins,
                config={"stall_breaker": {"max_spawns": int(stall_breaker_max_spawns), "min_waves": 2}},
            )
            if sb_res["tripped"]:
                raise CortexSubtaskLimitError(
                    f"spawn_stall_breaker tripped on {clean_goal!r}: {projected_spawns} spawns (>{int(stall_breaker_max_spawns)}) across "
                    f"{distinct_waves_count} waves with 0 verified completions",
                    gate_decision="freeze_spawn_stall_breaker",
                )

        rec: dict[str, Any] = {
            "goal_id": clean_goal,
            "subtask_id": norm_subtask_id,
            "subtask_key": norm_subtask_key,
            "parent_id": parent_lookup_id if depth > MIN_SUBTASK_DEPTH else clean_parent,
            "depth": depth,
            "node_kind": clean_kind,
            "status": "todo",
            "scope_id": child_env.scope_id,
            "owns_paths_trie_prefix": list(child_env.owns_paths_trie_prefix),
            "parent_budget_pool_id": child_env.parent_budget_pool_id,
            "parent_acceptance_sha256": child_env.parent_acceptance_sha256,
            "parent_claim_epoch": child_env.parent_claim_epoch,
            "run_token_sha256": child_env.run_token_sha256,
            "wave": int(wave),
            "verify_receipt_sha": "",
            "axiom_count": 0,
            "proof_tokens": 0,
            "check_time_ms": 0.0,
            "payload": dict(payload or {}),
            "created_at": now_iso,
            "updated_at": now_iso,
        }

        if use_sqlite_backend:
            store = _get_subtask_sqlite_store(root, cfg=cfg)
            mount_id = store.mount_id
            owns_json = json.dumps(rec["owns_paths_trie_prefix"], ensure_ascii=False, separators=(",", ":"))
            payload_json = json.dumps(rec["payload"], sort_keys=True, ensure_ascii=False, separators=(",", ":"))

            def _insert(conn: Any) -> None:
                conn.execute(
                    """
                    INSERT INTO cortex_subtasks (
                        mount_id, goal_id, subtask_id, subtask_key, parent_id, depth,
                        node_kind, status, scope_id, owns_paths_json, parent_budget_pool_id,
                        parent_acceptance_sha256, parent_claim_epoch, run_token_sha256,
                        wave, verify_receipt_sha, axiom_count, proof_tokens, check_time_ms,
                        payload_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mount_id,
                        rec["goal_id"],
                        rec["subtask_id"],
                        rec["subtask_key"],
                        rec["parent_id"],
                        rec["depth"],
                        rec["node_kind"],
                        rec["status"],
                        rec["scope_id"],
                        owns_json,
                        rec["parent_budget_pool_id"],
                        rec["parent_acceptance_sha256"],
                        rec["parent_claim_epoch"],
                        rec["run_token_sha256"],
                        rec["wave"],
                        rec["verify_receipt_sha"],
                        rec["axiom_count"],
                        rec["proof_tokens"],
                        rec["check_time_ms"],
                        payload_json,
                        rec["created_at"],
                        rec["updated_at"],
                    ),
                )

            store._board_db.run_write(_insert)
        else:
            _append_subtask_jsonl_unlocked(root, child_env.scope_id, rec)

    return {
        "ok": True,
        "backend": "sqlite" if use_sqlite_backend else "jsonl_fallback",
        "gate_decision": gate_dec,
        "subtask": rec,
    }


def expire_stale_subtask_epochs(
    repo_root: Path | str,
    *,
    goal_id: str,
    active_claim_epoch: int,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Fence/expire ``cortex_subtasks`` rows with ``parent_claim_epoch < active_claim_epoch``."""
    clean_goal = str(goal_id or "").strip()
    if not clean_goal:
        raise ValueError("goal_id is required")
    min_ep = int(active_claim_epoch)
    root = _resolve_root(repo_root)
    use_sqlite_backend = _subtask_allow_plaintext_sqlite(root, cfg=cfg, for_write=False)
    expired = 0
    now_iso = _utc_now_iso()

    with cns_board._flock_path(_cortex_lock_path(root)):
        if use_sqlite_backend:
            store = _get_subtask_sqlite_store(root, cfg=cfg)
            mount_id = store.mount_id

            def _exp_sql(conn: Any) -> int:
                cur = conn.execute(
                    """
                    UPDATE cortex_subtasks
                    SET status = 'expired_epoch', updated_at = ?
                    WHERE mount_id = ? AND goal_id = ? AND parent_claim_epoch < ? AND status != 'expired_epoch'
                    """,
                    (now_iso, mount_id, clean_goal, min_ep),
                )
                return int(cur.rowcount or 0)

            expired += store._board_db.run_write(_exp_sql)

        all_jsonl = _load_all_subtasks_for_goal_unlocked(
            root,
            clean_goal,
            use_sqlite_backend=False,
            claim_epoch=None,
            active_epoch_only=False,
            cfg=cfg,
        )
        for rec in all_jsonl.values():
            if int(rec.get("parent_claim_epoch") or 1) < min_ep:
                tomb = dict(rec)
                tomb["status"] = "expired_epoch"
                tomb["updated_at"] = now_iso
                _append_subtask_jsonl_unlocked(root, str(rec.get("scope_id") or cns_storage.SCOPE_PUBLIC), tomb)
                expired += 1

    return {"ok": True, "goal_id": clean_goal, "active_claim_epoch": min_ep, "expired_count": expired}


def complete_cortex_subtask(
    repo_root: Path | str,
    *,
    goal_id: str,
    subtask_id: str,
    claim_epoch: int | None = None,
    verify_receipt_sha: str = "",
    receipt_path: Path | str | None = None,
    receipt_bytes: bytes | None = None,
    axiom_count: int = 0,
    proof_tokens: int = 0,
    check_time_ms: float = 0.0,
    helper_lemmas: Sequence[Any] | None = None,
    statement_sha256: str | None = None,
    no_vacuity_clean: bool = True,
    viewer: cns_storage.ViewerContext | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Mark an ephemeral ``cortex_subtask`` ``verified`` strictly upon cryptographic receipt validation."""
    clean_goal = str(goal_id or "").strip()
    norm_subtask_id, _norm_key = _normalize_subtask_key(subtask_id)
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    use_sqlite_backend = _subtask_allow_plaintext_sqlite(root, cfg=cfg, for_write=False)

    with cns_board._flock_path(_cortex_lock_path(root)):
        existing_all = _load_all_subtasks_for_goal_unlocked(
            root,
            clean_goal,
            use_sqlite_backend=use_sqlite_backend,
            claim_epoch=int(claim_epoch) if claim_epoch is not None else None,
            active_epoch_only=True,
            cfg=cfg,
        )
        rec = existing_all.get(norm_subtask_id)
        if rec is None and use_sqlite_backend:
            # Also check JSONL fallback in case subtask was spawned under non-SQLite scope policy.
            jsonl_all = _load_all_subtasks_for_goal_unlocked(
                root,
                clean_goal,
                use_sqlite_backend=False,
                claim_epoch=int(claim_epoch) if claim_epoch is not None else None,
                active_epoch_only=True,
                cfg=cfg,
            )
            if norm_subtask_id in jsonl_all:
                rec = jsonl_all[norm_subtask_id]
                use_sqlite_backend = False
        if rec is None:
            raise CortexNotFoundError(
                f"cortex_subtask {norm_subtask_id!r} not found under goal {clean_goal!r}"
            )
        rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not eff_viewer.can_see(rec_scope):
            raise CortexPermissionError(
                f"Viewer {eff_viewer.viewer_id!r} lacks clearance for subtask {norm_subtask_id!r}"
            )

        if receipt_bytes is not None:
            eff_sha = str(verify_receipt_sha or "").strip() or hashlib.sha256(receipt_bytes).hexdigest()
            rcpt_check = cache_verified_cortex_receipt_bytes(
                root,
                receipt_bytes,
                eff_sha,
                scope_id=rec_scope,
            )
        else:
            rcpt_check = verify_cortex_receipt(
                root,
                verify_receipt_sha,
                scope_id=rec_scope,
                receipt_path=receipt_path,
                viewer=eff_viewer,
            )

        if not rcpt_check.get("valid"):
            raise CortexError(
                f"Refusing unverified subtask completion on {norm_subtask_id!r}: {rcpt_check.get('reason')}"
            )
        if not no_vacuity_clean or not rcpt_check.get("no_vacuity_clean", True):
            raise CortexError(f"Refusing vacuous subtask completion on {norm_subtask_id!r}")

        pinned_acc_sha = str(rec["parent_acceptance_sha256"])
        if statement_sha256 is not None:
            norm_stmt = _normalize_sha256_hex(statement_sha256)
            if norm_stmt != pinned_acc_sha:
                raise CortexError(
                    f"Statement/acceptance SHA-256 drift on {norm_subtask_id!r}: {norm_stmt!r} != {pinned_acc_sha!r}"
                )

        norm_rcpt_sha = str(rcpt_check.get("normalized_sha") or f"sha256:{rcpt_check['sha256']}")
        updated = dict(rec)
        updated["status"] = "verified"
        updated["verify_receipt_sha"] = norm_rcpt_sha
        updated["axiom_count"] = max(0, int(axiom_count))
        updated["proof_tokens"] = max(0, int(proof_tokens))
        updated["check_time_ms"] = max(0.0, float(check_time_ms))
        payload_dict = dict(updated.get("payload") or {})
        if helper_lemmas is not None:
            payload_dict["helper_lemmas"] = list(helper_lemmas)
        updated["payload"] = payload_dict
        updated["updated_at"] = _utc_now_iso()

        if use_sqlite_backend:
            store = _get_subtask_sqlite_store(root, cfg=cfg)
            mount_id = store.mount_id
            payload_json = json.dumps(payload_dict, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            rec_ep = int(updated["parent_claim_epoch"])

            def _upd(conn: Any) -> None:
                conn.execute(
                    """
                    UPDATE cortex_subtasks
                    SET status = ?, verify_receipt_sha = ?, axiom_count = ?,
                        proof_tokens = ?, check_time_ms = ?, payload_json = ?, updated_at = ?
                    WHERE mount_id = ? AND goal_id = ? AND parent_claim_epoch = ? AND subtask_id = ?
                    """,
                    (
                        updated["status"],
                        updated["verify_receipt_sha"],
                        updated["axiom_count"],
                        updated["proof_tokens"],
                        updated["check_time_ms"],
                        payload_json,
                        updated["updated_at"],
                        mount_id,
                        clean_goal,
                        rec_ep,
                        norm_subtask_id,
                    ),
                )

            store._board_db.run_write(_upd)
        else:
            _append_subtask_jsonl_unlocked(root, rec_scope, updated)

    return {
        "ok": True,
        "subtask": updated,
        "verify_receipt_sha": norm_rcpt_sha,
    }


def list_cortex_subtasks(
    repo_root: Path | str,
    *,
    goal_id: str,
    parent_id: str | None = None,
    status: str | None = None,
    claim_epoch: int | None = None,
    include_stale_epochs: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """List ``cortex_subtasks`` for ``goal_id`` strictly filtered by ``PRIV-06`` ``ViewerContext``."""
    clean_goal = str(goal_id or "").strip()
    if not clean_goal:
        raise ValueError("goal_id is required")
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    use_sqlite_backend = _subtask_allow_plaintext_sqlite(root, cfg=cfg, for_write=False)
    clean_parent = (
        (parent_id[len("subgoal:") :].strip() if parent_id.startswith("subgoal:") else parent_id.strip())
        if isinstance(parent_id, str) and parent_id.strip()
        else None
    )
    clean_status = str(status).strip().lower() if status else None

    with cns_board._flock_path(_cortex_lock_path(root)):
        all_rows = _load_all_subtasks_for_goal_unlocked(
            root,
            clean_goal,
            use_sqlite_backend=use_sqlite_backend,
            claim_epoch=int(claim_epoch) if claim_epoch is not None else None,
            active_epoch_only=not bool(include_stale_epochs),
            cfg=cfg,
        )
        if not all_rows and use_sqlite_backend:
            jsonl_rows = _load_all_subtasks_for_goal_unlocked(
                root,
                clean_goal,
                use_sqlite_backend=False,
                claim_epoch=int(claim_epoch) if claim_epoch is not None else None,
                active_epoch_only=not bool(include_stale_epochs),
                cfg=cfg,
            )
            if jsonl_rows:
                all_rows = jsonl_rows
                use_sqlite_backend = False

    visible: list[dict[str, Any]] = []
    for rec in all_rows.values():
        rec_scope = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not eff_viewer.can_see(rec_scope):
            continue
        if clean_parent is not None and str(rec.get("parent_id")) != clean_parent:
            continue
        if clean_status is not None and str(rec.get("status") or "").lower() != clean_status:
            continue
        visible.append(dict(rec))

    visible.sort(key=lambda r: (int(r["depth"]), str(r["subtask_id"])))
    return {
        "ok": True,
        "goal_id": clean_goal,
        "backend": "sqlite" if use_sqlite_backend else "jsonl_fallback",
        "count": len(visible),
        "subtasks": visible,
    }


def rollup_cortex_subtasks(
    repo_root: Path | str,
    *,
    goal_id: str,
    target_scope_id: str | None = None,
    expected_acceptance_sha256: str | None = None,
    expected_claim_epoch: int | None = None,
    publish_rollup_fact: bool = True,
    author: str = "rollup-decision-node",
    viewer: cns_storage.ViewerContext | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a ``depth 2..12`` ``cortex_subtasks`` tree via ``RollUpDecisionNode`` and mint a Merkle-folded depth-1 receipt.

    - ``AND`` nodes require all children resolved.
    - ``OR`` / ``RACE`` nodes select ``argmin(axiom_count, proof_tokens, check_time_ms, subtask_id)``
      across verified children while non-destructively retaining ``helper_lemmas`` from superseded branches.
    - Evaluates ``evaluate_race_rollup_commit_gate`` (#110) across all 8 booleans before committing.
    """
    clean_goal = str(goal_id or "").strip()
    if not clean_goal:
        raise ValueError("goal_id is required")
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    use_sqlite_backend = _subtask_allow_plaintext_sqlite(root, cfg=cfg, for_write=False)

    with cns_board._flock_path(_cortex_lock_path(root)):
        all_rows = _load_all_subtasks_for_goal_unlocked(
            root,
            clean_goal,
            use_sqlite_backend=use_sqlite_backend,
            active_epoch_only=True,
            cfg=cfg,
        )
        if not all_rows and use_sqlite_backend:
            all_rows = _load_all_subtasks_for_goal_unlocked(
                root,
                clean_goal,
                use_sqlite_backend=False,
                active_epoch_only=True,
                cfg=cfg,
            )

    if not all_rows:
        raise CortexNotFoundError(f"No cortex_subtasks found for goal {clean_goal!r}")

    # Enforce PRIV-06 visibility & target scope flow (never roll a private child into a public parent).
    scopes_seen: set[str] = set()
    for rec in all_rows.values():
        sc = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not eff_viewer.can_see(sc):
            raise CortexPermissionError(
                f"Viewer {eff_viewer.viewer_id!r} lacks clearance to roll up subtask {rec['subtask_id']!r} in scope {sc!r}"
            )
        scopes_seen.add(sc)

    if target_scope_id is not None:
        eff_target_scope = _normalize_scope(target_scope_id)
    elif len(scopes_seen) == 1:
        eff_target_scope = next(iter(scopes_seen))
    elif cns_storage.SCOPE_LOCAL_PRIVATE in scopes_seen:
        eff_target_scope = cns_storage.SCOPE_LOCAL_PRIVATE
    elif cns_storage.SCOPE_REPO_PRIVATE in scopes_seen:
        eff_target_scope = cns_storage.SCOPE_REPO_PRIVATE
    else:
        eff_target_scope = sorted(scopes_seen)[0]

    scope_flow_ok = all(
        sc == eff_target_scope or _SCOPE_LATTICE.leq(sc, eff_target_scope)
        for sc in scopes_seen
    )
    if not scope_flow_ok:
        gate = evaluate_race_rollup_commit_gate(True, True, True, True, False, True, True, True)
        raise CortexPermissionError(
            f"PRIV-06 scope violation rolling up {sorted(scopes_seen)} into {eff_target_scope!r} ({gate})"
        )

    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    depth2_roots: list[dict[str, Any]] = []
    acc_shas: set[str] = set()
    epochs_seen: set[int] = set()
    max_depth_seen = 0

    for rec in sorted(all_rows.values(), key=lambda r: (int(r["depth"]), str(r["subtask_id"]))):
        d = int(rec["depth"])
        max_depth_seen = max(max_depth_seen, d)
        acc_shas.add(str(rec["parent_acceptance_sha256"]))
        epochs_seen.add(int(rec["parent_claim_epoch"]))
        if d == MIN_SUBTASK_DEPTH:
            depth2_roots.append(rec)
        else:
            children_by_parent.setdefault(str(rec["parent_id"]), []).append(rec)

    if not depth2_roots:
        raise CortexError(f"Subtask tree for {clean_goal!r} has no depth-2 entry roots")

    stmt_sha_ok = len(acc_shas) == 1
    pinned_acc_sha = next(iter(acc_shas)) if len(acc_shas) == 1 else ""
    if expected_acceptance_sha256 is not None:
        if _normalize_sha256_hex(expected_acceptance_sha256) != pinned_acc_sha:
            stmt_sha_ok = False

    epoch_ok = len(epochs_seen) == 1
    if expected_claim_epoch is not None and (not epoch_ok or next(iter(epochs_seen)) != int(expected_claim_epoch)):
        epoch_ok = False

    retained_helper_lemmas: list[Any] = []
    superseded_subtasks: list[str] = []

    def _resolve_node(node: dict[str, Any]) -> tuple[bool, list[str], tuple[int, int, float, str]]:
        sid = str(node["subtask_id"])
        kids = children_by_parent.get(sid, [])
        own_verified = str(node.get("status")) == "verified" and bool(node.get("verify_receipt_sha"))
        own_key = (
            int(node.get("axiom_count") or 0),
            int(node.get("proof_tokens") or 0),
            float(node.get("check_time_ms") or 0.0),
            sid,
        )

        if not kids:
            if not own_verified:
                return False, [], own_key
            return True, [str(node["verify_receipt_sha"])], own_key

        kind = str(node.get("node_kind") or "AND").upper()
        resolved_kids: list[tuple[tuple[int, int, float, str], dict[str, Any], list[str]]] = []
        for k in kids:
            k_ok, k_shas, k_metric = _resolve_node(k)
            if k_ok:
                resolved_kids.append((k_metric, k, k_shas))
            elif kind == "AND":
                return False, [], own_key

        if not resolved_kids:
            return False, [], own_key

        if kind in ("OR", "RACE"):
            resolved_kids.sort(key=lambda item: item[0])
            win_metric, _win_kid, win_shas = resolved_kids[0]
            for _m, loser_kid, _shas in resolved_kids[1:]:
                superseded_subtasks.append(str(loser_kid["subtask_id"]))
                l_helpers = (loser_kid.get("payload") or {}).get("helper_lemmas") or []
                for h in l_helpers:
                    if h not in retained_helper_lemmas:
                        retained_helper_lemmas.append(h)
            out_shas = list(win_shas)
            if own_verified:
                out_shas.append(str(node["verify_receipt_sha"]))
            return True, out_shas, win_metric

        # AND-node: require every child resolved, aggregate metrics & receipt digests deterministically.
        agg_shas: list[str] = []
        tot_ax = 0
        tot_tok = 0
        tot_ms = 0.0
        for km, _k, k_shas in resolved_kids:
            agg_shas.extend(k_shas)
            tot_ax += km[0]
            tot_tok += km[1]
            tot_ms += km[2]
        if own_verified:
            agg_shas.append(str(node["verify_receipt_sha"]))
        return True, agg_shas, (tot_ax, tot_tok, tot_ms, sid)

    collected_receipt_shas: list[str] = []
    all_roots_ok = True
    for rnode in depth2_roots:
        r_ok, r_shas, _rmetric = _resolve_node(rnode)
        if not r_ok:
            all_roots_ok = False
            break
        collected_receipt_shas.extend(r_shas)

    merkle_sha = fold_rollup_merkle_sha256(collected_receipt_shas) if (all_roots_ok and collected_receipt_shas) else ""
    gate_dec = evaluate_race_rollup_commit_gate(
        receipt_present=bool(collected_receipt_shas),
        receipt_valid=bool(all_roots_ok and collected_receipt_shas),
        no_vacuity_clean=True,
        statement_sha_matched=stmt_sha_ok,
        scope_and_envelope_valid=scope_flow_ok,
        fencing_epoch_matched=epoch_ok,
        merkle_rollup_and_tiebreak_valid=bool(merkle_sha),
        no_loser_branch_deletion=True,
    )
    if gate_dec != "allow_commit_and_supersede":
        raise CortexError(f"RollUpDecisionNode commit gate denied for {clean_goal!r}: {gate_dec}")

    rollup_receipt_obj: dict[str, Any] = {
        "schema": "cns.rollup_decision_receipt.v1",
        "status": "PASS",
        "exit_code": 0,
        "kernel_verified": True,
        "holdout_gate": "NONE",
        "goal_id": clean_goal,
        "scope_id": eff_target_scope,
        "statement_sha256": pinned_acc_sha,
        "merkle_rollup_sha256": merkle_sha,
        "child_receipt_shas": collected_receipt_shas,
        "subtask_count": len(all_rows),
        "max_depth": max_depth_seen,
        "superseded_subtasks": superseded_subtasks,
        "retained_helper_lemmas": retained_helper_lemmas,
        "created_at": _utc_now_iso(),
    }
    rollup_bytes = (
        json.dumps(rollup_receipt_obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    rollup_sha_hex = hashlib.sha256(rollup_bytes).hexdigest()
    cached = cache_verified_cortex_receipt_bytes(
        root,
        rollup_bytes,
        rollup_sha_hex,
        scope_id=eff_target_scope,
    )
    norm_rollup_sha = str(cached.get("normalized_sha") or f"sha256:{rollup_sha_hex}")

    pub_info: dict[str, Any] | None = None
    if publish_rollup_fact:
        target_key = clean_goal if clean_goal.startswith(("subgoal:", "symbol:")) else f"subgoal:{clean_goal}"
        fact_payload: dict[str, Any] = {
            "goal_id": clean_goal,
            "statement_sha256": pinned_acc_sha,
            "subtask_count": len(all_rows),
            "verified_leaf_receipt_count": len(collected_receipt_shas),
            "max_depth": max_depth_seen,
            "retained_helper_lemmas": retained_helper_lemmas[:16],
        }
        if len(collected_receipt_shas) <= 32:
            fact_payload["merkle_rollup_sha256"] = merkle_sha
            fact_payload["child_receipt_shas"] = collected_receipt_shas
        else:
            fact_payload["rollup_merkle_root_sha256"] = merkle_sha
        pub_info = publish_fact(
            root,
            fact_type="PROVED",
            target_key=target_key,
            payload=fact_payload,
            scope_id=eff_target_scope,
            verify_receipt_sha=norm_rollup_sha,
            author=author,
            viewer=eff_viewer,
            post_board_message=False,
        )

    return {
        "ok": True,
        "goal_id": clean_goal,
        "scope_id": eff_target_scope,
        "gate_decision": gate_dec,
        "merkle_rollup_sha256": merkle_sha,
        "rollup_verify_receipt_sha": norm_rollup_sha,
        "rollup_receipt": rollup_receipt_obj,
        "subtask_count": len(all_rows),
        "verified_leaf_receipt_count": len(collected_receipt_shas),
        "max_depth": max_depth_seen,
        "superseded_subtasks": superseded_subtasks,
        "retained_helper_lemmas": retained_helper_lemmas,
        "published_fact": pub_info.get("fact") if isinstance(pub_info, Mapping) else None,
    }


# ---------------------------------------------------------------------------
# Zero-Back-Edge Reverse-Dependency Tries, Scoped Notify (<=240B) & Pull Query
# ---------------------------------------------------------------------------


def load_cortex_notify_config(
    repo_root: Path | str,
    *,
    cfg: Mapping[str, Any] | None = None,
    warn_on_fallback: bool = True,
) -> dict[str, Any]:
    """Load declarative ``cortex:`` query/notify settings from ``cns_repo_config.yaml``."""
    root = _resolve_root(repo_root)
    has_valid_repo_cfg = isinstance(cfg, Mapping) and bool(cfg)
    eff_cfg: Mapping[str, Any] = cfg if isinstance(cfg, Mapping) else {}
    if not eff_cfg:
        try:
            if __package__:
                from . import cns_config as _ccfg
            else:  # pragma: no cover
                import cns_config as _ccfg  # type: ignore[no-redef]
            cfg_file = _ccfg.resolve_repo_config_file(root)
            if cfg_file is not None and cfg_file.is_file() and not cfg_file.is_symlink():
                loaded = _ccfg.load_repo_config(cfg_file, repo_root=root)
                if isinstance(loaded, Mapping) and loaded:
                    eff_cfg = loaded
                    has_valid_repo_cfg = True
        except Exception:  # noqa: BLE001
            eff_cfg = {}

    raw_cortex = eff_cfg.get("cortex") if isinstance(eff_cfg, Mapping) else None
    used_fallback = not isinstance(raw_cortex, Mapping)
    if used_fallback:
        if warn_on_fallback and not has_valid_repo_cfg:
            key = str(root)
            if key not in _WARNED_CORTEX_CONFIG_FALLBACK_ROOTS:
                _WARNED_CORTEX_CONFIG_FALLBACK_ROOTS.add(key)
                _LOG.warning(
                    "Using DEFAULT_CORTEX_NOTIFY_CONFIG_FALLBACK for %s (configure 'cortex:' in cns_repo_config.yaml)",
                    root,
                )
        src: Mapping[str, Any] = DEFAULT_CORTEX_NOTIFY_CONFIG_FALLBACK
    else:
        src = raw_cortex  # type: ignore[assignment]

    max_b = max(
        96,
        min(
            MAX_SCOPED_NOTIFY_BYTES_FALLBACK,
            int(src.get("notify_max_bytes", MAX_SCOPED_NOTIFY_BYTES_FALLBACK)),
        ),
    )
    debounce_ms = max(
        0,
        int(src.get("notify_debounce_ms", DEFAULT_NOTIFY_DEBOUNCE_MS_FALLBACK)),
    )
    cold_idle_s = max(
        1,
        int(src.get("cold_scope_idle_seconds", DEFAULT_COLD_SCOPE_IDLE_SECONDS_FALLBACK)),
    )
    return {
        "notify_max_bytes": max_b,
        "notify_debounce_ms": debounce_ms,
        "cold_scope_idle_seconds": cold_idle_s,
        "used_fallback": used_fallback,
    }


def _subscriptions_path(root: Path, subscriber_scope_id: str) -> Path:
    norm = _normalize_scope(subscriber_scope_id)
    return _cortex_dir(root) / "scopes" / _scope_hash(norm) / "subscriptions.json"


def _notify_deltas_path(root: Path, emitter_scope_id: str) -> Path:
    norm = _normalize_scope(emitter_scope_id)
    return _cortex_dir(root) / "scopes" / _scope_hash(norm) / "notify_deltas.jsonl"


def _notify_cursor_path(root: Path, subscriber_scope_id: str) -> Path:
    norm = _normalize_scope(subscriber_scope_id)
    return _cortex_dir(root) / "scopes" / _scope_hash(norm) / "notify_cursor.json"


def _holder_notifications_path(root: Path, subscriber_scope_id: str) -> Path:
    norm = _normalize_scope(subscriber_scope_id)
    return _cortex_dir(root) / "scopes" / _scope_hash(norm) / "holder_notifications.jsonl"


def _normalize_subscription_key(raw_key: str) -> str:
    clean = str(raw_key or "").strip()
    if not clean:
        raise ValueError("Subscription key must be non-empty")
    parsed = cns_path_trie.parse_lease_key(clean)
    if not parsed.segments or ".." in parsed.segments:
        raise ValueError(f"Invalid subscription key: {raw_key!r}")
    return parsed.normalized


def _load_scope_subscriptions_unlocked(root: Path, scope_id: str) -> dict[str, Any]:
    norm = _normalize_scope(scope_id)
    doc = _load_json_dict(
        root,
        _subscriptions_path(root, norm),
        {"version": 1, "scope_id": norm, "subscriptions": {}},
    )
    if not isinstance(doc.get("subscriptions"), dict):
        doc["subscriptions"] = {}
    doc["scope_id"] = norm
    return doc


def _save_scope_subscriptions_unlocked(root: Path, scope_id: str, doc: dict[str, Any]) -> None:
    norm = _normalize_scope(scope_id)
    doc["scope_id"] = norm
    doc["updated_at"] = _utc_now_iso()
    write_kw: dict[str, Any] = {"scope_id": norm, "indent": 2}
    if norm != cns_storage.SCOPE_PUBLIC:
        write_kw["mode"] = 0o600
    cns_board._spi_write_json(root, _subscriptions_path(root, norm), doc, **write_kw)
    _SCOPE_SUB_TRIE_CACHE.pop((str(root.resolve()), norm), None)


def _parse_iso_epoch_safe(raw: Any) -> int:
    s = str(raw or "").strip()
    if not s:
        return 0
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return 0


def unregister_reverse_dependency(
    repo_root: Path | str,
    *,
    holder: str = "",
    card_id: str = "",
    branch: str = "",
    subscription_id: str = "",
    imported_keys: Sequence[str] | None = None,
    subscriber_scope_id: str = cns_storage.SCOPE_PUBLIC,
    ttl_seconds: int | None = None,
    now_epoch: int | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Deregister or TTL-prune reverse-dependency subscriptions inside ``subscriber_scope_id`` (0 back-edges)."""
    norm_sub_scope = _normalize_scope(subscriber_scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_sub_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance for subscriber scope {norm_sub_scope!r}"
        )
    clean_holder = str(holder or "").strip()
    clean_card = str(card_id or "").strip()
    clean_branch = str(branch or "").strip()
    clean_sub_id = str(subscription_id or "").strip()
    norm_remove_keys = (
        {_normalize_subscription_key(k) for k in imported_keys if str(k).strip()}
        if imported_keys is not None
        else None
    )
    if not any((clean_holder, clean_card, clean_branch, clean_sub_id, ttl_seconds is not None)):
        raise ValueError(
            "unregister_reverse_dependency requires at least one of holder, card_id, branch, subscription_id, or ttl_seconds"
        )
    cur_ep = int(now_epoch) if now_epoch is not None else _now_epoch()
    root = _resolve_root(repo_root)
    removed_ids: list[str] = []
    updated_ids: list[str] = []

    with cns_board._flock_path(_cortex_lock_path(root)):
        doc = _load_scope_subscriptions_unlocked(root, norm_sub_scope)
        subs: dict[str, Any] = dict(doc.get("subscriptions") or {})
        changed = False
        for sid, rec in list(subs.items()):
            if not isinstance(rec, Mapping):
                subs.pop(sid, None)
                changed = True
                continue
            ttl_expired = False
            if ttl_seconds is not None:
                upd_ep = _parse_iso_epoch_safe(rec.get("updated_at"))
                if upd_ep > 0 and (cur_ep - upd_ep) >= max(1, int(ttl_seconds)):
                    ttl_expired = True
            has_selector = bool(clean_holder or clean_card or clean_branch or clean_sub_id)
            selector_match = has_selector and (
                (not clean_sub_id or sid == clean_sub_id)
                and (not clean_holder or str(rec.get("holder") or "") == clean_holder)
                and (not clean_card or str(rec.get("card_id") or "") == clean_card)
                and (not clean_branch or str(rec.get("branch") or "") == clean_branch)
            )
            if ttl_expired or (selector_match and norm_remove_keys is None):
                subs.pop(sid, None)
                removed_ids.append(sid)
                changed = True
            elif selector_match and norm_remove_keys is not None:
                rem_keys = sorted(set(rec.get("imported_keys") or ()) - norm_remove_keys)
                if not rem_keys:
                    subs.pop(sid, None)
                    removed_ids.append(sid)
                    changed = True
                elif rem_keys != list(rec.get("imported_keys") or ()):
                    new_rec = dict(rec)
                    new_rec["imported_keys"] = rem_keys
                    shas_map = dict(new_rec.get("contract_shas") or {})
                    for rk in norm_remove_keys:
                        shas_map.pop(rk, None)
                    new_rec["contract_shas"] = shas_map
                    new_rec["updated_at"] = _utc_now_iso()
                    subs[sid] = new_rec
                    updated_ids.append(sid)
                    changed = True
        if changed:
            doc["subscriptions"] = subs
            _save_scope_subscriptions_unlocked(root, norm_sub_scope, doc)

    return {
        "ok": True,
        "scope_id": norm_sub_scope,
        "removed_count": len(removed_ids),
        "removed_subscription_ids": removed_ids,
        "updated_subscription_ids": updated_ids,
    }


def _get_cached_scope_subscription_trie_unlocked(
    root: Path,
    norm_scope: str,
) -> cns_path_trie.PathRadixTrie:
    """Stat-cached per-scope subscription ``PathRadixTrie`` keyed by ``(mtime_ns, size)``."""
    sub_path = _subscriptions_path(root, norm_scope)
    cache_key = (str(root.resolve()), norm_scope)
    try:
        st = sub_path.stat() if sub_path.is_file() and not sub_path.is_symlink() else None
    except OSError:
        st = None
    sig = (int(st.st_mtime_ns), int(st.st_size)) if st is not None else (0, 0)
    cached = _SCOPE_SUB_TRIE_CACHE.get(cache_key)
    if cached is not None and cached[0] == sig:
        return cached[1]

    doc = _load_scope_subscriptions_unlocked(root, norm_scope)
    trie = cns_path_trie.PathRadixTrie()
    for sub_id, rec in sorted((doc.get("subscriptions") or {}).items()):
        if not isinstance(rec, Mapping):
            continue
        holder = str(rec.get("holder") or "").strip()
        if not holder:
            continue
        for key in rec.get("imported_keys") or ():
            trie.insert(
                str(key),
                owner=holder,
                meta={
                    "subscription_id": sub_id,
                    "holder": holder,
                    "card_id": str(rec.get("card_id") or ""),
                    "branch": str(rec.get("branch") or ""),
                    "scope_id": norm_scope,
                },
            )
    _SCOPE_SUB_TRIE_CACHE[cache_key] = (sig, trie)
    return trie


def _load_notify_deltas_incremental_unlocked(
    root: Path,
    emit_sc: str,
    *,
    since_seq: int = 0,
) -> list[dict[str, Any]]:
    """Stat- and byte-offset-cached incremental reader for ``notify_deltas.jsonl`` (0 raw IO)."""
    path = _notify_deltas_path(root, emit_sc)
    cache_key = str(path)
    try:
        st = path.stat() if path.is_file() and not path.is_symlink() else None
    except OSError:
        st = None
    if st is None:
        _NOTIFY_DELTAS_TAIL_CACHE.pop(cache_key, None)
        return []
    cur_mtime, cur_size = int(st.st_mtime_ns), int(st.st_size)
    cached = _NOTIFY_DELTAS_TAIL_CACHE.get(cache_key)
    if cached is not None and cached[0] == cur_mtime and cached[1] == cur_size:
        all_recs = cached[2]
    elif cached is not None and cur_size > cached[1]:
        prev_size = cached[1]
        all_recs = list(cached[2])
        raw_text = cns_board._spi_read_text(root, path) or ""
        raw_bytes = raw_text.encode("utf-8")
        tail_bytes = raw_bytes[prev_size:] if len(raw_bytes) >= prev_size else raw_bytes
        if len(raw_bytes) < prev_size:
            all_recs = []
        for line in tail_bytes.decode("utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    all_recs.append(obj)
            except json.JSONDecodeError:
                continue
        _NOTIFY_DELTAS_TAIL_CACHE[cache_key] = (cur_mtime, len(raw_bytes), all_recs)
    else:
        all_recs = [dict(r) for r in _load_jsonl_records(root, path)]
        _NOTIFY_DELTAS_TAIL_CACHE[cache_key] = (cur_mtime, cur_size, all_recs)
    if since_seq <= 0:
        return all_recs
    return [r for r in all_recs if int(r.get("seq") or 0) > since_seq]


def register_reverse_dependency(
    repo_root: Path | str,
    *,
    holder: str,
    imported_keys: Sequence[str],
    subscriber_scope_id: str = cns_storage.SCOPE_PUBLIC,
    imported_scope_id: str | None = None,
    card_id: str = "",
    branch: str = "",
    contract_shas: Mapping[str, str] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Register reverse dependencies strictly in ``trie[scope_hash(subscriber_scope_id)]`` (Zero-Back-Edge).

    A ``local_private`` branch importing a ``public`` symbol records that subscription ONLY in
    ``cortex/scopes/<scope_hash('local_private')>/subscriptions.json`` — never touching ``public``.
    Conversely, a ``public`` branch attempting to import a ``local_private`` symbol is denied fail-closed.
    """
    clean_holder = str(holder or "").strip()
    if not clean_holder:
        raise ValueError("holder is required")
    norm_sub_scope = _normalize_scope(subscriber_scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_sub_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance for subscriber scope {norm_sub_scope!r}"
        )
    if imported_scope_id is not None and str(imported_scope_id).strip():
        norm_imp_scope = _normalize_scope(imported_scope_id)
        if norm_imp_scope != norm_sub_scope and not _SCOPE_LATTICE.leq(norm_imp_scope, norm_sub_scope):
            raise CortexPermissionError(
                f"PRIV-06 violation: scope {norm_sub_scope!r} cannot subscribe to stricter/incomparable scope {norm_imp_scope!r}"
            )

    norm_keys = sorted({_normalize_subscription_key(k) for k in imported_keys if str(k).strip()})
    if not norm_keys:
        raise ValueError("imported_keys must contain at least one valid path/symbol/subgoal key")

    norm_shas: dict[str, str] = {}
    for k, sha in (contract_shas or {}).items():
        if str(k).strip() and str(sha).strip():
            norm_shas[_normalize_subscription_key(k)] = str(sha).strip().lower().replace("sha256:", "")

    root = _resolve_root(repo_root)
    sub_id = f"{clean_holder}|{str(branch or card_id or 'default').strip()}"
    with cns_board._flock_path(_cortex_lock_path(root)):
        doc = _load_scope_subscriptions_unlocked(root, norm_sub_scope)
        prev = doc["subscriptions"].get(sub_id) or {}
        merged_keys = sorted(set(prev.get("imported_keys") or ()) | set(norm_keys))
        merged_shas = dict(prev.get("contract_shas") or {})
        merged_shas.update(norm_shas)
        entry = {
            "subscription_id": sub_id,
            "holder": clean_holder,
            "card_id": str(card_id or prev.get("card_id") or "").strip(),
            "branch": str(branch or prev.get("branch") or "").strip(),
            "scope_id": norm_sub_scope,
            "scope_hash": _scope_hash(norm_sub_scope),
            "imported_keys": merged_keys,
            "contract_shas": merged_shas,
            "updated_at": _utc_now_iso(),
        }
        doc["subscriptions"][sub_id] = entry
        _save_scope_subscriptions_unlocked(root, norm_sub_scope, doc)

    return {
        "ok": True,
        "scope_id": norm_sub_scope,
        "scope_hash": _scope_hash(norm_sub_scope),
        "subscription": entry,
    }


def build_scope_reverse_dependency_trie(
    repo_root: Path | str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    viewer: cns_storage.ViewerContext | None = None,
) -> cns_path_trie.PathRadixTrie:
    """Build ``trie[scope_hash]`` strictly from ``scope_id``'s own subscription table (0 back-edges)."""
    root = _resolve_root(repo_root)
    norm_scope = _normalize_scope(scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to read subscription trie for {norm_scope!r}"
        )
    return _get_cached_scope_subscription_trie_unlocked(root, norm_scope)


def list_scope_reverse_dependencies(
    repo_root: Path | str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """List reverse-dependency subscriptions registered strictly inside ``scope_id``."""
    root = _resolve_root(repo_root)
    norm_scope = _normalize_scope(scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance for scope {norm_scope!r}"
        )
    doc = _load_scope_subscriptions_unlocked(root, norm_scope)
    subs = [
        dict(v)
        for _k, v in sorted((doc.get("subscriptions") or {}).items())
        if isinstance(v, Mapping)
    ]
    return {
        "ok": True,
        "scope_id": norm_scope,
        "scope_hash": _scope_hash(norm_scope),
        "subscriber_count": len(subs),
        "subscriptions": subs,
    }


def _clean_sha8(raw: Any) -> str:
    clean = str(raw or "").strip().lower()
    if clean.startswith("sha256:"):
        clean = clean[len("sha256:") :]
    clean = re.sub(r"[^0-9a-z_-]", "", clean)
    return clean[:8]


def validate_scoped_notify_delta(
    delta: Mapping[str, Any],
    *,
    max_bytes: int = MAX_SCOPED_NOTIFY_BYTES,
) -> bytes:
    """Enforce zero-prose structured ``Scoped Notify`` schema and ``<= 240B`` hard wire budget."""
    if not isinstance(delta, Mapping):
        raise ValueError("Scoped Notify delta must be a mapping")
    unknown = set(delta.keys()) - ALLOWED_SCOPED_NOTIFY_KEYS
    if unknown:
        raise ValueError(
            f"Scoped Notify forbids prose or non-schema fields: {sorted(unknown)}"
        )
    for req_k in ("ev", "key", "old_sha8", "new_sha8", "rank", "epoch", "ts"):
        if req_k not in delta:
            raise ValueError(f"Scoped Notify missing required field {req_k!r}")
    ev = str(delta["ev"]).strip()
    if not ev or re.search(r"\s", ev) or len(ev) > 24:
        raise ValueError(f"Scoped Notify 'ev' must be a compact event token, got {delta['ev']!r}")
    key = str(delta["key"]).strip()
    if not key or "\n" in key or "\r" in key or " " in key:
        raise ValueError(f"Scoped Notify 'key' must be a zero-prose key token, got {delta['key']!r}")
    rank = delta["rank"]
    if isinstance(rank, bool) or not isinstance(rank, int) or not (0 <= rank <= 3):
        raise ValueError(f"Scoped Notify 'rank' must be int in 0..3, got {rank!r}")
    epoch = delta["epoch"]
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 0:
        raise ValueError(f"Scoped Notify 'epoch' must be non-negative int, got {epoch!r}")
    ts = delta["ts"]
    if isinstance(ts, bool) or not isinstance(ts, int) or ts < 0:
        raise ValueError(f"Scoped Notify 'ts' must be non-negative epoch seconds, got {ts!r}")
    encoded = json.dumps(dict(delta), sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > int(max_bytes):
        raise ValueError(
            f"Scoped Notify delta exceeds {max_bytes}B hard wire ceiling ({len(encoded)}B)"
        )
    return encoded


def build_scoped_notify_delta(
    ev: str,
    key: str,
    *,
    old_sha: str = "",
    new_sha: str = "",
    rank: int | str = 3,
    epoch: int = 1,
    ts: int | None = None,
    seq: int | None = None,
    extra_fields: Mapping[str, Any] | None = None,
    max_bytes: int = MAX_SCOPED_NOTIFY_BYTES,
) -> dict[str, Any]:
    """Construct a validated ``<= 240B`` zero-prose ``Scoped Notify`` JSON object."""
    if extra_fields:
        raise ValueError(
            f"Scoped Notify forbids prose or extra fields: {sorted(extra_fields.keys())}"
        )
    clean_ev = str(ev or "").strip().upper()
    if not clean_ev or re.search(r"\s", clean_ev):
        raise ValueError(f"Invalid Scoped Notify event code: {ev!r}")
    raw_key = str(key or "").strip()
    if not raw_key or "\n" in raw_key or "\r" in raw_key or " " in raw_key:
        raise ValueError(f"Scoped Notify key must be a single zero-prose token, got {key!r}")
    norm_key = _normalize_subscription_key(raw_key)
    eff_rank = _parse_epistemic_rank_value(rank)
    eff_epoch = max(0, int(epoch))
    eff_ts = int(ts) if ts is not None else _now_epoch()

    delta: dict[str, Any] = {
        "ev": clean_ev[:24],
        "key": norm_key,
        "old_sha8": _clean_sha8(old_sha),
        "new_sha8": _clean_sha8(new_sha),
        "rank": eff_rank,
        "epoch": eff_epoch,
        "ts": eff_ts,
    }
    if seq is not None:
        delta["seq"] = max(1, int(seq))

    # Deterministically compact overlong deep keys so total UTF-8 wire bytes stay <= max_bytes.
    raw_bytes = json.dumps(delta, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw_bytes) > int(max_bytes):
        key_hash8 = hashlib.sha256(norm_key.encode("utf-8")).hexdigest()[:8]
        ns_prefix = norm_key.split(":", 1)[0] + ":" if ":" in norm_key else "path:"
        body_full = norm_key[len(ns_prefix) :]
        over = len(raw_bytes) - int(max_bytes)
        keep_budget = max(0, len(body_full) - over - 10)
        while True:
            body_tail = body_full[:keep_budget].rstrip("/")
            delta["key"] = f"{ns_prefix}{body_tail}~{key_hash8}"
            raw_bytes = json.dumps(delta, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(raw_bytes) <= int(max_bytes) or keep_budget == 0:
                break
            keep_budget = max(0, keep_budget - max(1, len(raw_bytes) - int(max_bytes)))

    validate_scoped_notify_delta(delta, max_bytes=max_bytes)
    return delta


def _next_notify_seq_unlocked(root: Path, scope_id: str, *, activity_ts: int | None = None) -> int:
    norm_scope = _normalize_scope(scope_id)
    meta_path = _state_meta_path(root, norm_scope)
    meta = _load_json_dict(root, meta_path, {})
    if "next_notify_seq" in meta and meta.get("next_notify_seq") is not None:
        nseq = max(1, int(meta.get("next_notify_seq") or 1))
    else:
        existing_max = 0
        for rec in _load_jsonl_records(root, _notify_deltas_path(root, norm_scope)):
            try:
                existing_max = max(existing_max, int(rec.get("seq") or 0))
            except (TypeError, ValueError):
                continue
        nseq = existing_max + 1
    meta["next_notify_seq"] = nseq + 1
    meta["updated_at"] = _utc_now_iso()
    eff_act = int(activity_ts) if activity_ts is not None else _now_epoch()
    meta["last_activity_epoch"] = max(int(meta.get("last_activity_epoch") or 0), eff_act)
    write_kw: dict[str, Any] = {"scope_id": norm_scope, "indent": None}
    if norm_scope != cns_storage.SCOPE_PUBLIC:
        write_kw["mode"] = 0o600
    cns_board._spi_write_json(root, meta_path, meta, **write_kw)
    return nseq


def _append_scoped_notify_unlocked(
    root: Path,
    *,
    scope_id: str,
    ev: str,
    key: str,
    old_sha: str = "",
    new_sha: str = "",
    rank: int | str = 3,
    epoch: int = 1,
    ts: int | None = None,
    max_bytes: int = MAX_SCOPED_NOTIFY_BYTES,
) -> dict[str, Any]:
    norm_scope = _normalize_scope(scope_id)
    nseq = _next_notify_seq_unlocked(root, norm_scope, activity_ts=ts)
    delta = build_scoped_notify_delta(
        ev,
        key,
        old_sha=old_sha,
        new_sha=new_sha,
        rank=rank,
        epoch=epoch,
        ts=ts,
        seq=nseq,
        max_bytes=max_bytes,
    )
    cns_board._spi_append_jsonl(
        root,
        _notify_deltas_path(root, norm_scope),
        delta,
        scope_id=norm_scope,
    )
    return delta


def emit_scoped_notify(
    repo_root: Path | str,
    *,
    ev: str,
    key: str,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    old_sha: str = "",
    new_sha: str = "",
    rank: int | str = 3,
    epoch: int = 1,
    ts: int | None = None,
    extra_fields: Mapping[str, Any] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a ``<= 240B`` zero-prose ``Scoped Notify`` delta strictly to ``scope_id``'s own notify log."""
    if extra_fields:
        raise ValueError(
            f"Scoped Notify forbids prose or extra fields: {sorted(extra_fields.keys())}"
        )
    root = _resolve_root(repo_root)
    norm_scope = _normalize_scope(scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to emit Scoped Notify in {norm_scope!r}"
        )
    ncfg = load_cortex_notify_config(root, cfg=cfg)
    with cns_board._flock_path(_cortex_lock_path(root)):
        delta = _append_scoped_notify_unlocked(
            root,
            scope_id=norm_scope,
            ev=ev,
            key=key,
            old_sha=old_sha,
            new_sha=new_sha,
            rank=rank,
            epoch=epoch,
            ts=ts,
            max_bytes=int(ncfg["notify_max_bytes"]),
        )
    wire = validate_scoped_notify_delta(delta, max_bytes=int(ncfg["notify_max_bytes"]))
    return {
        "ok": True,
        "scope_id": norm_scope,
        "scope_hash": _scope_hash(norm_scope),
        "delta": delta,
        "wire_bytes": len(wire),
    }


def list_scoped_notify_deltas(
    repo_root: Path | str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    since_seq: int = 0,
    viewer: cns_storage.ViewerContext | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Read ``<= 240B`` notify deltas from ``scope_id``'s own notify log under ``PRIV-06``."""
    root = _resolve_root(repo_root)
    norm_scope = _normalize_scope(scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to read notify deltas for {norm_scope!r}"
        )
    min_seq = max(0, int(since_seq))
    eff_limit = max(1, min(5000, int(limit)))
    rows = [
        dict(r)
        for r in _load_jsonl_records(root, _notify_deltas_path(root, norm_scope))
        if int(r.get("seq") or 0) > min_seq
    ]
    rows.sort(key=lambda r: int(r.get("seq") or 0))
    return rows[:eff_limit]


def _discover_known_scopes_for_viewer(
    root: Path,
    viewer: cns_storage.ViewerContext,
) -> list[str]:
    """Return all distinct scopes visible to ``viewer`` that have local Cortex artifacts."""
    found: set[str] = set()
    if viewer.can_see(cns_storage.SCOPE_PUBLIC):
        if (_cortex_dir(root) / "facts.jsonl").is_file() or (
            _notify_deltas_path(root, cns_storage.SCOPE_PUBLIC).is_file()
        ) or (_subscriptions_path(root, cns_storage.SCOPE_PUBLIC).is_file()):
            found.add(cns_storage.SCOPE_PUBLIC)

    # Map known viewer-visible scopes to their deterministic scope_hash directories.
    hash_to_scope = {_scope_hash(sc): sc for sc in viewer.visible}
    scopes_dir = _cortex_dir(root) / "scopes"
    if scopes_dir.is_dir() and not scopes_dir.is_symlink():
        for child in sorted(scopes_dir.iterdir()):
            if not child.is_dir() or child.is_symlink():
                continue
            sc = hash_to_scope.get(child.name)
            if sc is not None and viewer.can_see(sc):
                found.add(sc)

    leases_doc = _load_leases_doc_unlocked(root)
    for rec in (leases_doc.get("leases") or {}).values():
        if not isinstance(rec, Mapping):
            continue
        rec_sc = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if viewer.can_see(rec_sc):
            found.add(rec_sc)
    return sorted(found)


def poll_scoped_notifications(
    repo_root: Path | str,
    *,
    subscriber_scope_id: str = cns_storage.SCOPE_PUBLIC,
    viewer: cns_storage.ViewerContext | None = None,
    now_ms: int | float | None = None,
    debounce_ms: int | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Pull visible ``ScopeLattice.leq`` notify logs and deliver debounced (``500ms``) local wakeups.

    Zero-Back-Edge guarantee:
      - Reads ``trie[scope_hash(subscriber_scope_id)]`` and active leases strictly in ``subscriber_scope_id``.
      - Pulls emitter deltas only from scopes ``S_emit`` with ``ScopeLattice.leq(S_emit, subscriber_scope_id)``.
      - Writes cursors and delivered holder wakeups ONLY inside ``subscriber_scope_id``'s directory.
      - Never mutates ``S_emit`` (e.g. ``public``) when ``local_private`` subscribers poll!
    """
    root = _resolve_root(repo_root)
    norm_sub_scope = _normalize_scope(subscriber_scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_sub_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to poll notifications for {norm_sub_scope!r}"
        )
    ncfg = load_cortex_notify_config(root, cfg=cfg)
    eff_debounce_ms = (
        max(0, int(debounce_ms))
        if debounce_ms is not None
        else int(ncfg["notify_debounce_ms"])
    )
    eff_max_bytes = int(ncfg["notify_max_bytes"])
    cur_ms = int(now_ms) if now_ms is not None else int(time.time() * 1000.0)
    now_ep = max(0, cur_ms // 1000)

    deliveries: list[dict[str, Any]] = []
    key_deliveries: list[dict[str, Any]] = []
    with cns_board._flock_path(_cortex_lock_path(root)):
        # Reuse stat-cached subscriber scope trie + overlay active semantic leases if any exist.
        sub_trie = _get_cached_scope_subscription_trie_unlocked(root, norm_sub_scope)
        leases_doc = _load_leases_doc_unlocked(root)
        active_scope_leases: list[tuple[str, dict[str, Any]]] = []
        for _lkey, lrec in sorted((leases_doc.get("leases") or {}).items()):
            if not isinstance(lrec, Mapping) or str(lrec.get("status") or "") != "active":
                continue
            exp = int(lrec.get("expires_at_epoch") or 0)
            if exp > 0 and exp <= now_ep:
                continue
            l_sc = _normalize_scope(lrec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
            if l_sc != norm_sub_scope:
                continue
            holder_val = str(lrec.get("holder") or "").strip()
            if holder_val:
                active_scope_leases.append((holder_val, lrec))

        if not active_scope_leases:
            trie = sub_trie
        else:
            sub_doc = _load_scope_subscriptions_unlocked(root, norm_sub_scope)
            trie = cns_path_trie.PathRadixTrie()
            for sub_id, rec in sorted((sub_doc.get("subscriptions") or {}).items()):
                if not isinstance(rec, Mapping):
                    continue
                holder_val = str(rec.get("holder") or "").strip()
                if not holder_val:
                    continue
                for key in rec.get("imported_keys") or ():
                    trie.insert(str(key), owner=holder_val, meta={"holder": holder_val, "subscription_id": sub_id})
            for holder_val, lrec in active_scope_leases:
                trie.insert(str(lrec["lease_key"]), owner=holder_val, meta={"holder": holder_val})
                if lrec.get("parent_target_key"):
                    trie.insert(str(lrec["parent_target_key"]), owner=holder_val, meta={"holder": holder_val})

        cursor_path = _notify_cursor_path(root, norm_sub_scope)
        cursor_exists = cursor_path.is_file() and not cursor_path.is_symlink()
        cursor_doc = _load_json_dict(
            root,
            cursor_path,
            {
                "version": 1,
                "scope_id": norm_sub_scope,
                "cursors_by_emitter_hash": {},
                "last_notified_ms_by_holder": {},
                "buffered_by_holder": {},
            },
        )
        orig_cursors_map: dict[str, int] = {
            str(k): int(v or 0)
            for k, v in (cursor_doc.get("cursors_by_emitter_hash") or {}).items()
        }
        orig_last_ms_map: dict[str, int] = {
            str(k): int(v)
            for k, v in (cursor_doc.get("last_notified_ms_by_holder") or {}).items()
        }
        orig_buffered_map: dict[str, list[dict[str, Any]]] = {
            str(k): [dict(x) for x in v if isinstance(x, Mapping)]
            for k, v in (cursor_doc.get("buffered_by_holder") or {}).items()
            if isinstance(v, list)
        }
        cursors_map = dict(orig_cursors_map)
        last_ms_map = dict(orig_last_ms_map)
        buffered_map = {k: list(v) for k, v in orig_buffered_map.items()}

        emitter_scopes = [
            sc
            for sc in _discover_known_scopes_for_viewer(root, eff_viewer)
            if sc == norm_sub_scope or _SCOPE_LATTICE.leq(sc, norm_sub_scope)
        ]

        for emit_sc in emitter_scopes:
            emit_hash = _scope_hash(emit_sc)
            last_seq = cursors_map.get(emit_hash, 0)
            max_seen = last_seq
            for rec in _load_notify_deltas_incremental_unlocked(root, emit_sc, since_seq=last_seq):
                rseq = int(rec.get("seq") or 0)
                if rseq <= last_seq:
                    continue
                max_seen = max(max_seen, rseq)
                rkey = str(rec.get("key") or "").strip()
                if not rkey:
                    continue
                try:
                    parsed_key = cns_path_trie.parse_lease_key(rkey.split("~", 1)[0])
                except ValueError:
                    continue
                matched_holders = sorted(
                    {
                        str(hit.entry.owner)
                        for hit in trie.overlaps(parsed_key)
                        if str(hit.entry.owner).strip()
                    }
                )
                for h in matched_holders:
                    buffered_map.setdefault(h, []).append(dict(rec))
            if max_seen > last_seq:
                cursors_map[emit_hash] = max_seen

        # Flush per-holder buffers whose debounce window is open, coalescing strictly per (holder, key)
        # so old_sha8 and new_sha8 are NEVER mixed across distinct keys!
        for holder in sorted(list(buffered_map.keys())):
            pending = buffered_map.get(holder) or []
            if not pending:
                buffered_map.pop(holder, None)
                continue
            prev_ms = last_ms_map.get(holder)
            if prev_ms is not None and eff_debounce_ms > 0 and (cur_ms - prev_ms) < eff_debounce_ms:
                # Hold in per-holder buffer until the debounce cooldown elapses.
                continue

            by_key_pending: dict[str, list[dict[str, Any]]] = {}
            for d_item in pending:
                k_raw = str(d_item.get("key") or "path:unknown").strip() or "path:unknown"
                by_key_pending.setdefault(k_raw, []).append(d_item)

            per_key_wires: list[dict[str, Any]] = []
            per_key_wire_map: dict[str, dict[str, Any]] = {}
            max_wire_len = 0
            for k_name, k_deltas in by_key_pending.items():
                k_first = k_deltas[0]
                k_latest = k_deltas[-1]
                k_rank = max(int(d.get("rank") or 0) for d in k_deltas)
                k_epoch = max(int(d.get("epoch") or 0) for d in k_deltas)
                kwire = build_scoped_notify_delta(
                    str(k_latest.get("ev") or "CONTRACT_CHANGED"),
                    k_name,
                    old_sha=str(k_first.get("old_sha8") or ""),
                    new_sha=str(k_latest.get("new_sha8") or ""),
                    rank=k_rank,
                    epoch=k_epoch,
                    ts=int(k_latest.get("ts") or now_ep),
                    max_bytes=eff_max_bytes,
                )
                kwire_bytes = validate_scoped_notify_delta(kwire, max_bytes=eff_max_bytes)
                max_wire_len = max(max_wire_len, len(kwire_bytes))
                per_key_wires.append(kwire)
                per_key_wire_map[kwire["key"]] = kwire
                key_deliveries.append(
                    {
                        "holder": holder,
                        "key": kwire["key"],
                        "scope_id": norm_sub_scope,
                        "coalesced_count": len(k_deltas),
                        "wire_delta": kwire,
                        "wire_bytes": len(kwire_bytes),
                        "delivered_at_ms": cur_ms,
                    }
                )

            primary_wire = per_key_wires[-1]
            delivery_rec = {
                "holder": holder,
                "scope_id": norm_sub_scope,
                "coalesced_count": len(pending),
                "keys": list(by_key_pending.keys()),
                "wire_delta": primary_wire,
                "wire_deltas": per_key_wires,
                "wire_deltas_by_key": per_key_wire_map,
                "wire_bytes": max_wire_len,
                "delivered_at_ms": cur_ms,
            }
            cns_board._spi_append_jsonl(
                root,
                _holder_notifications_path(root, norm_sub_scope),
                delivery_rec,
                scope_id=norm_sub_scope,
            )
            deliveries.append(delivery_rec)
            last_ms_map[holder] = cur_ms
            buffered_map.pop(holder, None)

        # Prune stale last_notified_ms_by_holder entries older than 2 * debounce_ms when unbuffered.
        if eff_debounce_ms > 0:
            prune_cutoff = cur_ms - (2 * eff_debounce_ms)
            for h_key in list(last_ms_map.keys()):
                if h_key not in buffered_map and last_ms_map[h_key] < prune_cutoff:
                    last_ms_map.pop(h_key, None)

        cursor_changed = (
            cursors_map != orig_cursors_map
            or last_ms_map != orig_last_ms_map
            or buffered_map != orig_buffered_map
        )
        if cursor_changed or (not cursor_exists and (cursors_map or last_ms_map or buffered_map)):
            cursor_doc["cursors_by_emitter_hash"] = cursors_map
            cursor_doc["last_notified_ms_by_holder"] = last_ms_map
            cursor_doc["buffered_by_holder"] = buffered_map
            cursor_doc["updated_at"] = _utc_now_iso()
            write_kw: dict[str, Any] = {"scope_id": norm_sub_scope, "indent": 2}
            if norm_sub_scope != cns_storage.SCOPE_PUBLIC:
                write_kw["mode"] = 0o600
            cns_board._spi_write_json(root, cursor_path, cursor_doc, **write_kw)

    return {
        "ok": True,
        "subscriber_scope_id": norm_sub_scope,
        "debounce_ms": eff_debounce_ms,
        "delivered_count": len(deliveries),
        "delivered_key_count": len(key_deliveries),
        "deliveries": deliveries,
        "key_deliveries": key_deliveries,
        "buffered_holders": sorted(buffered_map.keys()),
    }


def retarget_or_cancel_leases_for_percolation(
    repo_root: Path | str,
    *,
    target_key: str,
    scope_id: str,
    retarget_to_key: str | None = None,
    invalidation_epoch: int = 1,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Cancel or retarget active semantic leases in ``scope_id`` upon authorized percolation."""
    root = _resolve_root(repo_root)
    norm_scope = _normalize_scope(scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to modify leases in {norm_scope!r}"
        )
    parsed_target = cns_path_trie.parse_lease_key(target_key)
    now_ep = _now_epoch()
    affected: list[dict[str, Any]] = []

    with cns_board._flock_path(_cortex_lock_path(root)):
        doc = _load_leases_doc_unlocked(root)
        leases: dict[str, dict[str, Any]] = doc["leases"]
        trie = cns_path_trie.PathRadixTrie()
        for rkey, rec in leases.items():
            if not isinstance(rec, dict) or str(rec.get("status") or "") != "active":
                continue
            exp = int(rec.get("expires_at_epoch") or 0)
            if exp > 0 and exp <= now_ep:
                continue
            rec_sc = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
            if rec_sc != norm_scope:
                continue
            trie.insert(str(rec["lease_key"]), owner=str(rec.get("holder") or ""), meta={"record_key": rkey})
            if rec.get("parent_target_key"):
                trie.insert(str(rec["parent_target_key"]), owner=str(rec.get("holder") or ""), meta={"record_key": rkey})

        hit_rkeys = sorted({str(h.entry.meta.get("record_key") or "") for h in trie.overlaps(parsed_target)} - {""})
        changed = False
        for rkey in hit_rkeys:
            rec = leases.get(rkey)
            if not isinstance(rec, dict) or str(rec.get("status") or "") != "active":
                continue
            rec["claim_epoch"] = int(rec.get("claim_epoch") or 1) + 1
            rec["fencing_token"] = rec["claim_epoch"]
            rec["invalidation_epoch"] = max(1, int(invalidation_epoch))
            if retarget_to_key:
                rec["status"] = "retargeted"
                rec["retargeted_to_key"] = str(retarget_to_key)
            else:
                rec["status"] = "falsified_cancelled"
            rec["updated_at"] = _utc_now_iso()
            affected.append(dict(rec))
            changed = True

        if changed:
            _save_leases_doc_unlocked(root, doc)

    for item in affected:
        _sync_lease_to_sqlite(root, item, use_sqlite=False)
    return {
        "ok": True,
        "scope_id": norm_scope,
        "affected_count": len(affected),
        "affected_leases": affected,
    }


def query_changed_since(
    repo_root: Path | str,
    *,
    since_seq: int = 0,
    since_notify_seq: int = 0,
    since_ts: int | None = None,
    scope_id: str | None = None,
    keys: Sequence[str] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """Pull-based ``cns cortex query changed-since`` helper obeying Zero-Back-Edge ``PRIV-06``."""
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    target_scope = _normalize_scope(scope_id) if scope_id else None
    if target_scope is not None and not eff_viewer.can_see(target_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance for scope {target_scope!r}"
        )
    min_seq = max(0, int(since_seq))
    min_nseq = max(0, int(since_notify_seq))
    eff_limit = max(1, min(1000, int(limit)))

    filter_trie: cns_path_trie.PathRadixTrie | None = None
    if keys:
        filter_trie = cns_path_trie.PathRadixTrie()
        for k in keys:
            if str(k).strip():
                filter_trie.insert(_normalize_subscription_key(k), owner="query")

    def _matches_keys(raw_k: str) -> bool:
        if filter_trie is None:
            return True
        try:
            pk = cns_path_trie.parse_lease_key(raw_k.split("~", 1)[0])
        except ValueError:
            return False
        return len(filter_trie.overlaps(pk)) > 0

    invalidations = _load_invalidations_map(root, eff_viewer)
    facts_out: list[dict[str, Any]] = []
    for _hint, path in _discover_scope_files(root, "facts.jsonl"):
        for rec in _load_jsonl_records(root, path):
            rec_sc = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
            if not _scope_visible_to_viewer(rec_sc, eff_viewer, target_scope=target_scope):
                continue
            if int(rec.get("seq") or 0) <= min_seq:
                continue
            if not _matches_keys(str(rec.get("target_key") or "")):
                continue
            fid = str(rec.get("fact_id") or "")
            item = dict(rec)
            item["invalidated"] = fid in invalidations
            facts_out.append(item)

    facts_out.sort(key=lambda r: (int(r.get("seq") or 0), str(r.get("fact_id") or "")))

    notify_out: list[dict[str, Any]] = []
    for sc in _discover_known_scopes_for_viewer(root, eff_viewer):
        if not _scope_visible_to_viewer(sc, eff_viewer, target_scope=target_scope):
            continue
        for rec in _load_jsonl_records(root, _notify_deltas_path(root, sc)):
            if int(rec.get("seq") or 0) <= min_nseq:
                continue
            if since_ts is not None and int(rec.get("ts") or 0) < int(since_ts):
                continue
            if not _matches_keys(str(rec.get("key") or "")):
                continue
            notify_out.append(dict(rec))

    notify_out.sort(key=lambda r: (int(r.get("ts") or 0), int(r.get("seq") or 0)))

    return {
        "ok": True,
        "mode": "changed-since",
        "scope_id": target_scope,
        "facts": facts_out[:eff_limit],
        "notify_deltas": notify_out[:eff_limit],
        "fact_count": min(len(facts_out), eff_limit),
        "notify_count": min(len(notify_out), eff_limit),
    }


def query_who_owns(
    repo_root: Path | str,
    target_key: str,
    *,
    scope_id: str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Pull-based ``cns cortex query who-owns`` helper strictly clamped to visible scopes (0 back-edges)."""
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    target_scope = _normalize_scope(scope_id) if scope_id else None
    if target_scope is not None and not eff_viewer.can_see(target_scope):
        raise CortexPermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance for scope {target_scope!r}"
        )
    parsed_key = cns_path_trie.parse_lease_key(_normalize_subscription_key(target_key))
    now_ep = _now_epoch()

    owners: list[dict[str, Any]] = []
    leases_doc = _load_leases_doc_unlocked(root)
    lease_trie = cns_path_trie.PathRadixTrie()
    active_map: dict[str, dict[str, Any]] = {}
    for rkey, rec in sorted((leases_doc.get("leases") or {}).items()):
        if not isinstance(rec, dict) or str(rec.get("status") or "") != "active":
            continue
        exp = int(rec.get("expires_at_epoch") or 0)
        if exp > 0 and exp <= now_ep:
            continue
        rec_sc = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not _scope_visible_to_viewer(rec_sc, eff_viewer, target_scope=target_scope):
            continue
        active_map[rkey] = rec
        lease_trie.insert(str(rec["lease_key"]), owner=str(rec.get("holder") or ""), meta={"record_key": rkey})
        if rec.get("parent_target_key"):
            lease_trie.insert(str(rec["parent_target_key"]), owner=str(rec.get("holder") or ""), meta={"record_key": rkey})

    matched_rkeys = sorted({str(h.entry.meta.get("record_key") or "") for h in lease_trie.overlaps(parsed_key)} - {""})
    for rkey in matched_rkeys:
        rec = active_map[rkey]
        owners.append(
            {
                "holder": str(rec.get("holder") or ""),
                "lease_key": str(rec.get("lease_key") or ""),
                "lease_mode": str(rec.get("lease_mode") or "exclusive"),
                "card_id": str(rec.get("card_id") or ""),
                "scope_id": str(rec.get("scope_id") or cns_storage.SCOPE_PUBLIC),
                "claim_epoch": int(rec.get("claim_epoch") or 1),
            }
        )

    subscribers: list[dict[str, Any]] = []
    for sc in _discover_known_scopes_for_viewer(root, eff_viewer):
        if not _scope_visible_to_viewer(sc, eff_viewer, target_scope=target_scope):
            continue
        sc_trie = build_scope_reverse_dependency_trie(root, scope_id=sc, viewer=eff_viewer)
        seen_subs: set[str] = set()
        for hit in sc_trie.overlaps(parsed_key):
            sid = str(hit.entry.meta.get("subscription_id") or "")
            if sid and sid not in seen_subs:
                seen_subs.add(sid)
                subscribers.append(
                    {
                        "holder": str(hit.entry.meta.get("holder") or ""),
                        "card_id": str(hit.entry.meta.get("card_id") or ""),
                        "branch": str(hit.entry.meta.get("branch") or ""),
                        "scope_id": sc,
                    }
                )

    return {
        "ok": True,
        "mode": "who-owns",
        "target_key": parsed_key.normalized,
        "scope_id": target_scope,
        "owners": owners,
        "owner_count": len(owners),
        "subscribers": subscribers,
        "subscriber_count": len(subscribers),
    }


def query_cold_scopes(
    repo_root: Path | str,
    *,
    idle_seconds: int | None = None,
    now_epoch: int | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Pull-based ``cns cortex query cold-scopes`` helper strictly filtered by ``ViewerContext``."""
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    ncfg = load_cortex_notify_config(root, cfg=cfg)
    eff_idle = (
        max(1, int(idle_seconds))
        if idle_seconds is not None
        else int(ncfg["cold_scope_idle_seconds"])
    )
    cur_ep = int(now_epoch) if now_epoch is not None else _now_epoch()

    known_scopes = _discover_known_scopes_for_viewer(root, eff_viewer)
    if eff_viewer.can_see(cns_storage.SCOPE_PUBLIC) and cns_storage.SCOPE_PUBLIC not in known_scopes:
        known_scopes = [cns_storage.SCOPE_PUBLIC, *known_scopes]

    leases_doc = _load_leases_doc_unlocked(root)
    active_by_scope: dict[str, int] = {}
    for rec in (leases_doc.get("leases") or {}).values():
        if not isinstance(rec, Mapping) or str(rec.get("status") or "") != "active":
            continue
        exp = int(rec.get("expires_at_epoch") or 0)
        if exp > 0 and exp <= cur_ep:
            continue
        rec_sc = _normalize_scope(rec.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not eff_viewer.can_see(rec_sc):
            continue
        active_by_scope[rec_sc] = active_by_scope.get(rec_sc, 0) + 1

    cold_scopes: list[dict[str, Any]] = []
    hot_scopes: list[dict[str, Any]] = []
    for sc in sorted(set(known_scopes)):
        if not eff_viewer.can_see(sc):
            continue
        active_cnt = active_by_scope.get(sc, 0)
        meta_doc = _load_json_dict(root, _state_meta_path(root, sc), {})
        latest_ts = max(
            int(meta_doc.get("last_activity_epoch") or 0),
            _parse_iso_epoch_safe(meta_doc.get("updated_at")),
        )
        if latest_ts == 0:
            for rec in _load_notify_deltas_incremental_unlocked(root, sc):
                latest_ts = max(latest_ts, int(rec.get("ts") or 0))
            for rec in _load_jsonl_records(root, _facts_path(root, sc)):
                latest_ts = max(latest_ts, _parse_iso_epoch_safe(rec.get("created_at")))
        is_cold = (active_cnt == 0) and (latest_ts == 0 or (cur_ep - latest_ts) >= eff_idle)
        info = {
            "scope_id": sc,
            "scope_hash": _scope_hash(sc),
            "active_leases": active_cnt,
            "last_activity_epoch": latest_ts,
            "idle_for_seconds": (cur_ep - latest_ts) if latest_ts > 0 else None,
            "cold": is_cold,
        }
        if is_cold:
            cold_scopes.append(info)
        else:
            hot_scopes.append(info)

    return {
        "ok": True,
        "mode": "cold-scopes",
        "idle_seconds": eff_idle,
        "cold_scopes": cold_scopes,
        "hot_scopes": hot_scopes,
        "cold_count": len(cold_scopes),
    }


def cortex_query(
    repo_root: Path | str,
    mode: str,
    *,
    target_key: str = "",
    since_seq: int = 0,
    since_notify_seq: int = 0,
    since_ts: int | None = None,
    idle_seconds: int | None = None,
    now_epoch: int | None = None,
    scope_id: str | None = None,
    keys: Sequence[str] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    limit: int = 200,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Unified pull dispatcher for ``cns cortex query {changed-since,who-owns,cold-scopes}``."""
    clean_mode = str(mode or "").strip().lower().replace("_", "-")
    if clean_mode == "changed-since":
        eff_keys: Sequence[str] | None = (
            [str(target_key).strip()]
            if (not keys and str(target_key or "").strip())
            else keys
        )
        return query_changed_since(
            repo_root,
            since_seq=since_seq,
            since_notify_seq=since_notify_seq,
            since_ts=since_ts,
            scope_id=scope_id,
            keys=eff_keys,
            viewer=viewer,
            limit=limit,
        )
    if clean_mode == "who-owns":
        return query_who_owns(
            repo_root,
            target_key,
            scope_id=scope_id,
            viewer=viewer,
        )
    if clean_mode == "cold-scopes":
        return query_cold_scopes(
            repo_root,
            idle_seconds=idle_seconds,
            now_epoch=now_epoch,
            viewer=viewer,
            cfg=cfg,
        )
    raise ValueError(
        f"Invalid cortex query mode {mode!r}; expected one of {', '.join(VALID_CORTEX_QUERY_MODES)}"
    )
