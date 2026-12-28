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

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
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
)
PROVED_FACT_TYPES: frozenset[str] = frozenset({"PROVED", "LANDED"})
SEMANTIC_NAMESPACES: frozenset[str] = frozenset({"symbol", "subgoal", "approach"})
MAX_FACT_BYTES: int = 4096
MAX_RECEIPT_VERIFY_BYTES: int = 4 * 1024 * 1024
DEFAULT_RECALL_MAX_TOKENS: int = 4000
DEFAULT_SEMANTIC_LEASE_TTL_S: int = 1800
CORTEX_DIR_NAME: str = "cortex"
CORTEX_REF_PREFIX: str = "refs/cns/cortex"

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
    meta["updated_at"] = _utc_now_iso()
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
        db_type = "PROVED" if raw_type == "LANDED" else raw_type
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
    with cns_board._flock_path(_cortex_lock_path(root)):
        seq = _next_fact_seq_unlocked(root, scope_id=norm_scope)
        fact_id = _build_fact_id(seq, clean_type, clean_target, scope_id=norm_scope)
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
                if s <= 0.0 and ftype != "STRATEGY_PIVOT":
                    continue
            if ftype in PROVED_FACT_TYPES:
                proved.append((s, rec))
            elif ftype == "DEAD_END":
                dead_ends.append((s, rec))
            elif ftype == "NEEDED_LEMMA":
                needed.append((s, rec))
            elif ftype == "STRATEGY_PIVOT":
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
