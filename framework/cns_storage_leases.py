"""Storage-Agnostic Lease, Snapshot, ChangeSet, and Workspace Capability SPI.

Pure Python standard-library module defining Stage-2 concurrency, rewind,
change-set proof, and workspace capability contracts for SwarmCNS without
imposing import-time overhead on the default ``git_plain`` path (zero
``sqlite3``, ``importlib.metadata``, raw filesystem IO, or third-party imports).

Provides:
  1. ``LockKind`` (``"os_lockfile" | "ttl_lease"``), ``LeaseCapabilities``,
     ``WorkspaceCapabilities``, and typed records (``MutexHandle``,
     ``LeaseRecord``, ``FenceVerdict``, ``SnapshotRecord``,
     ``SnapshotDiffStat``, ``ChangeSetRecord``).
  2. Runtime-checkable protocols: ``LeaseProvider``, ``SnapshotProvider``,
     and ``ChangeSetProvider``.
  3. Mount-scoped ``owns_refs`` overlap helpers (``refs_overlap``,
     ``scoped_paths_overlap``, ``normalize_owns_refs``, ``overlapping_refs``).
  4. Centralized ``acquire_multi_mount_mutexes()`` enforcing strict monotonic
     lexicographic ``mount_id`` acquisition order under ``ExitStack``.
  5. Pure 256-state finite decision function
     ``evaluate_multi_mount_lease_gate()`` for Lean 4 ``decide`` export.
  6. Reference adapters: ``GitPlainLeaseProvider``,
     ``RemoteGitCasLeaseAdapter``, ``GitSnapshotProvider``,
     ``GitChangeSetProvider``, ``StoreBackedSnapshotProvider``, and
     ``StoreBackedChangeSetProvider``.
"""

from __future__ import annotations

import base64
import contextlib
from dataclasses import dataclass, field
import fnmatch
import hashlib
import json
from pathlib import Path
import time
from typing import (
    Any,
    Callable,
    ContextManager,
    Iterator,
    Literal,
    Mapping,
    Protocol,
    Sequence,
    runtime_checkable,
)
import uuid

if __package__:
    from .cns_storage import (
        ArtifactLockedError,
        ArtifactNotFoundError,
        ArtifactRedactedError,
        ArtifactStoreProvider,
        CNS_URI_SCHEME,
        CREATE_IF_ABSENT,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        InvalidObjRefError,
        Locked,
        ObjRef,
        Readable,
        Redacted,
        SCOPE_LOCAL_PRIVATE,
        ScopeId,
        StorageError,
        UNCONDITIONAL,
        UnsupportedCapabilityError,
        VersionConflictError,
        ViewerContext,
        parse_obj_ref,
        validate_backend_id,
        validate_logical_key,
        validate_mount_id,
    )
else:  # pragma: no cover - direct framework/ import path
    from cns_storage import (  # type: ignore[no-redef]
        ArtifactLockedError,
        ArtifactNotFoundError,
        ArtifactRedactedError,
        ArtifactStoreProvider,
        CNS_URI_SCHEME,
        CREATE_IF_ABSENT,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        InvalidObjRefError,
        Locked,
        ObjRef,
        Readable,
        Redacted,
        SCOPE_LOCAL_PRIVATE,
        ScopeId,
        StorageError,
        UNCONDITIONAL,
        UnsupportedCapabilityError,
        VersionConflictError,
        ViewerContext,
        parse_obj_ref,
        validate_backend_id,
        validate_logical_key,
        validate_mount_id,
    )


LockKind = Literal["os_lockfile", "ttl_lease"]
MutexScope = Literal[
    "epic",
    "board",
    "chain",
    "followon",
    "worktree_lineage",
    "guard",
    "repo_claim",
]
AuthoritativeClock = Literal["local_monotonic", "db_server", "none"]
LockGranularity = Literal["file", "ref", "row", "global_db"]
LeaseStatus = Literal["active", "released", "revoked", "expired"]

VALID_LOCK_KINDS: tuple[str, ...] = ("os_lockfile", "ttl_lease")
VALID_MUTEX_SCOPES: tuple[str, ...] = (
    "epic",
    "board",
    "chain",
    "followon",
    "worktree_lineage",
    "guard",
    "repo_claim",
)
VALID_AUTHORITATIVE_CLOCKS: tuple[str, ...] = ("local_monotonic", "db_server", "none")
VALID_LOCK_GRANULARITIES: tuple[str, ...] = ("file", "ref", "row", "global_db")
VALID_LEASE_STATUSES: tuple[str, ...] = ("active", "released", "revoked", "expired")

MULTI_MOUNT_LEASE_GATE_DECISIONS: tuple[str, ...] = (
    "allow_write",
    "allow_revoke",
    "deny_mount_order",
    "deny_non_human_revoke",
    "deny_missing_lease",
    "deny_revoked_lease",
    "deny_expired_ttl",
    "deny_holder_mismatch",
    "deny_stale_fencing_token",
)

NON_GIT_SNAPSHOT_PREFIX: str = ".cns-local/pre-claim-snapshots"
NON_GIT_NEGATIVE_MEMORY_PREFIX: str = ".cns-local/negative-memory"
NON_GIT_REVISION_LEDGER_KEY: str = ".cns-local/revision-ledger.json"
DEFAULT_LEASE_TTL_S: int = 1800


class LockOrderViolationError(StorageError, ValueError):
    """Raised when multi-mount mutex acquisition violates monotonic mount_id ordering."""


class LeaseError(StorageError):
    """Base error for substrate lease operations."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "lease_error",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details: dict[str, Any] = dict(details or {})


class LeaseConflictError(LeaseError):
    """Raised when an active lease blocks acquisition or CAS update conflicts."""


class LeasePermissionError(LeaseError, PermissionError):
    """Raised when a non-human actor attempts a human-only lease operation."""


class LeaseFencingError(LeaseError, PermissionError):
    """Raised when a fencing check fails due to missing, revoked, expired, or stale token."""


@dataclass(frozen=True)
class LeaseCapabilities:
    """Capability descriptor advertised by a :class:`LeaseProvider`."""

    supports_fencing_tokens: bool
    supports_ttl: bool
    supports_remote_cas: bool
    authoritative_clock: AuthoritativeClock = "local_monotonic"
    lock_granularity: LockGranularity = "file"
    lock_kind: LockKind = "os_lockfile"

    def __post_init__(self) -> None:
        if self.authoritative_clock not in VALID_AUTHORITATIVE_CLOCKS:
            raise ValueError(f"Invalid authoritative_clock: {self.authoritative_clock!r}")
        if self.lock_granularity not in VALID_LOCK_GRANULARITIES:
            raise ValueError(f"Invalid lock_granularity: {self.lock_granularity!r}")
        if self.lock_kind not in VALID_LOCK_KINDS:
            raise ValueError(f"Invalid lock_kind: {self.lock_kind!r}")


@dataclass(frozen=True)
class WorkspaceCapabilities:
    """Capability descriptor for Git-style workspace isolation primitives."""

    supports_worktrees: bool
    supports_branches: bool
    supports_signed_commits: bool


@dataclass(frozen=True)
class MutexHandle:
    """Handle yielded by :meth:`LeaseProvider.acquire_mutex`."""

    mount_id: str
    scope: MutexScope
    key: str
    shared: bool = False
    lock_kind: LockKind = "os_lockfile"
    acquired_at_epoch: float = 0.0
    token: str = ""

    def __post_init__(self) -> None:
        validate_mount_id(self.mount_id)
        if self.scope not in VALID_MUTEX_SCOPES:
            raise ValueError(f"Invalid mutex scope: {self.scope!r}")
        if self.lock_kind not in VALID_LOCK_KINDS:
            raise ValueError(f"Invalid lock_kind: {self.lock_kind!r}")


@dataclass(frozen=True)
class LeaseRecord:
    """Typed record describing a fenced TTL lease."""

    resource: ObjRef
    holder: str
    fencing_token: int
    status: LeaseStatus
    claim_epoch: int | None = None
    ttl_s: int = 0
    acquired_at_epoch: float = 0.0
    renewed_at_epoch: float = 0.0
    expires_at_epoch: float = 0.0
    lease_id: str = ""
    revoked_by: str | None = None
    revoke_reason: str | None = None
    lock_kind: LockKind = "ttl_lease"
    raw_ref: str | None = None

    def __post_init__(self) -> None:
        if self.status not in VALID_LEASE_STATUSES:
            raise ValueError(f"Invalid lease status: {self.status!r}")
        if self.lock_kind not in VALID_LOCK_KINDS:
            raise ValueError(f"Invalid lock_kind: {self.lock_kind!r}")
        if isinstance(self.fencing_token, bool) or self.fencing_token < 1:
            raise ValueError(f"fencing_token must be a positive integer, got {self.fencing_token!r}")

    def is_expired(self, now_epoch: float | None = None) -> bool:
        now = time.time() if now_epoch is None else float(now_epoch)
        if self.expires_at_epoch <= 0:
            return True
        return now >= self.expires_at_epoch

    def is_active(self, now_epoch: float | None = None) -> bool:
        return self.status == "active" and not self.is_expired(now_epoch)


@dataclass(frozen=True)
class FenceVerdict:
    """Fail-closed result returned by :meth:`LeaseProvider.fence_check`."""

    allowed: bool
    code: str
    reason: str = ""
    resource: ObjRef | None = None
    holder: str = ""
    fencing_token: int = 0
    current_token: int | None = None
    claim_epoch: int | None = None
    lease: LeaseRecord | None = None


@dataclass(frozen=True)
class SnapshotRecord:
    """Immutable pre-claim snapshot descriptor."""

    snapshot_id: str
    card_uid: str
    claim_epoch: int
    revision_token: str
    content_sha256: str
    created_at_epoch: float = 0.0
    ref_name: str | None = None
    backend: str = DEFAULT_BACKEND
    mount: str = DEFAULT_MOUNT
    secret_safe_manifest: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SnapshotDiffStat:
    """Strictly count-only secret-safe diffstat (zero raw paths, names, or hunks)."""

    files_changed: int
    insertions: int
    deletions: int
    untracked_files: int = 0
    one_line: str = ""

    def __post_init__(self) -> None:
        if not self.one_line:
            noun = "file" if self.files_changed == 1 else "files"
            object.__setattr__(
                self,
                "one_line",
                f"diffstat: {self.files_changed} {noun} changed, +{self.insertions}/-{self.deletions}",
            )


@dataclass(frozen=True)
class ChangeSetRecord:
    """Summary of changes between two revisions on a backend mount."""

    base_revision: str
    head_revision: str
    changed_refs: tuple[ObjRef, ...] = ()
    line_count: int | None = None
    owned_digest: str = "sha256:empty"


def evaluate_multi_mount_lease_gate(
    is_revoke_op: bool,
    actor_is_human: bool,
    mount_order_monotonic: bool,
    lease_exists: bool,
    lease_revoked: bool,
    lease_expired: bool,
    holder_matches: bool,
    fencing_token_current: bool,
) -> str:
    """Pure 256-state finite decision gate for multi-mount lease & revoke checks.

    Domain: 8 booleans = 2^8 = 256 states (targeted for Stage-2 Lean 4
    ``MultiMountLeaseGateMatrix.lean`` export).

    Safety guarantees across all 256 states:
      - Out-of-order cross-mount locks are ALWAYS denied (``deny_mount_order``).
      - Non-human revoke attempts are ALWAYS denied (``deny_non_human_revoke``).
      - Revoked leases, expired TTLs, holder mismatches, missing leases, and
        stale fencing tokens are ALWAYS denied for write operations.
    """
    if not bool(mount_order_monotonic):
        return "deny_mount_order"

    if bool(is_revoke_op):
        if not bool(actor_is_human):
            return "deny_non_human_revoke"
        if not bool(lease_exists):
            return "deny_missing_lease"
        return "allow_revoke"

    if not bool(lease_exists):
        return "deny_missing_lease"
    if bool(lease_revoked):
        return "deny_revoked_lease"
    if bool(lease_expired):
        return "deny_expired_ttl"
    if not bool(holder_matches):
        return "deny_holder_mismatch"
    if not bool(fencing_token_current):
        return "deny_stale_fencing_token"
    return "allow_write"


def classify_lock_kind(target: Any) -> LockKind:
    """Determine ``LockKind`` for a provider, capability, lease record, or metadata mapping."""
    if isinstance(target, LeaseCapabilities):
        return target.lock_kind
    if isinstance(target, LeaseRecord):
        return target.lock_kind
    if isinstance(target, MutexHandle):
        return target.lock_kind
    if isinstance(target, Mapping):
        raw = str(target.get("lock_kind") or "").strip().lower()
        if raw in VALID_LOCK_KINDS:
            return raw  # type: ignore[return-value]
        if target.get("ttl_seconds") or target.get("ttl_s") or target.get("fencing_token") is not None:
            return "ttl_lease"
        return "os_lockfile"
    caps_fn = getattr(target, "capabilities", None)
    if callable(caps_fn):
        caps = caps_fn()
        if isinstance(caps, LeaseCapabilities):
            return caps.lock_kind
    return "os_lockfile"


def evaluate_doctor_stale_lock_dispatch(
    lock_kind: LockKind,
    *,
    is_active: bool = False,
    explicit_fix_flag: bool = False,
    os_gate_decision: str | None = None,
) -> str:
    """Dispatch stale-lock remediation strictly by ``LockKind``."""
    if lock_kind == "ttl_lease":
        if is_active:
            return "refuse_active_ttl_lease_requires_human_revoke"
        return "skip_ttl_lease_not_os_lockfile"
    if lock_kind != "os_lockfile":
        return "deny_unknown_lock_kind"
    if not bool(explicit_fix_flag):
        return "deny_missing_explicit_fix_flag"
    return os_gate_decision or "delegate_evaluate_stale_lock_gate"


@runtime_checkable
class LeaseProvider(Protocol):
    """Unified concurrency mutex and fenced TTL lease provider protocol."""

    def capabilities(self) -> LeaseCapabilities: ...

    def acquire_mutex(
        self,
        mount_id: str,
        scope: MutexScope,
        *,
        key: str,
        shared: bool = False,
    ) -> ContextManager[MutexHandle]: ...

    def acquire(
        self,
        resource: ObjRef,
        *,
        holder: str,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
        expected_epoch: int | None = None,
        expected_token: int | None = None,
    ) -> LeaseRecord: ...

    def renew(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
    ) -> LeaseRecord: ...

    def release(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
    ) -> LeaseRecord: ...

    def inspect(self, resource: ObjRef) -> LeaseRecord | None: ...

    def revoke(
        self,
        resource: ObjRef,
        *,
        actor: str,
        actor_kind: str,
        reason: str,
    ) -> LeaseRecord: ...

    def fence_check(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        claim_epoch: int | None = None,
    ) -> FenceVerdict: ...


# Canonical open Tier-2 SPI alias (zero artificial agent-count caps), aligned
# alongside ``cns_board.BoardTransportSPI`` and ``cns_cortex.CortexSyncSPI``.
LeaseProviderSPI = LeaseProvider


@runtime_checkable
class SnapshotProvider(Protocol):
    """Pre-claim snapshot, secret-safe diffstat, and rewind provider protocol."""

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
    ) -> SnapshotRecord: ...

    def resolve_snapshot(
        self,
        card_uid: str,
        *,
        claim_epoch: int | None = None,
        epic_id: str = "",
        card_id: str = "",
    ) -> SnapshotRecord | None: ...

    def diff_since_snapshot(
        self,
        snapshot: SnapshotRecord,
        *,
        current_state: Mapping[str, Any] | None = None,
        worktree_path: Path | str | None = None,
    ) -> SnapshotDiffStat: ...

    def restore_snapshot(
        self,
        snapshot: SnapshotRecord,
        *,
        worktree_path: Path | str | None = None,
        gate_decision: str = "allow_rewind_archived",
        allow_primary_reset: bool = False,
        preserve_negative_memory: bool = True,
        negative_memory_entry: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]: ...


@runtime_checkable
class ChangeSetProvider(Protocol):
    """Backend-agnostic diff, ancestry, owned-ref digest, and blast-radius protocol."""

    def is_available(self) -> bool: ...

    def resolve_base_revision(self, base_ref: str, head_ref: str = "HEAD") -> str: ...

    def changed_refs(self, base_ref: str, head_ref: str = "HEAD") -> list[ObjRef | ScopedRefPattern]: ...

    def diff_line_count(self, base_ref: str | None, head_ref: str = "HEAD") -> int | None: ...

    def read_blob(self, revision: str, ref: ObjRef | ScopedRefPattern) -> bytes | None: ...

    def is_ancestor(self, ancestor_rev: str, descendant_rev: str) -> bool: ...

    def compute_owned_digest(
        self,
        owns_refs: Sequence[ObjRef | ScopedRefPattern | str],
        *,
        revision: str | None = None,
        case_insensitive: bool = False,
    ) -> str | None: ...

    def load_base_policy(self, base_rev: str) -> tuple[dict[str, Any] | None, str | None]: ...

    def blast_radius(self, base_ref: str, head_ref: str = "HEAD") -> int | None: ...


# ---------------------------------------------------------------------------
# Mount-Scoped owns_refs Overlap Helpers
# ---------------------------------------------------------------------------


def validate_ref_pattern(pattern: Any) -> str:
    """Validate a glob-safe relative reference pattern, rejecting traversal and unsafe chars.

    Allows glob wildcards (``*``, ``?``, ``[``, ``]``) and valid repository path
    characters such as spaces, parentheses, ``@``, ``+``, and Unicode, while
    rejecting empty strings, NUL bytes, backslashes, control characters, ``..``,
    leading/trailing ``/``, and empty or ``.`` path segments.
    """
    if not isinstance(pattern, str) or not pattern:
        raise InvalidObjRefError(f"Invalid ref pattern {pattern!r}: must be a non-empty string")
    if "\x00" in pattern or "\\" in pattern or ".." in pattern:
        raise InvalidObjRefError(f"Unsafe ref pattern {pattern!r}: forbidden sequence")
    if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in pattern):
        raise InvalidObjRefError(f"Invalid ref pattern {pattern!r}: control characters are forbidden")
    if pattern.startswith("/") or pattern.endswith("/"):
        raise InvalidObjRefError(f"Invalid ref pattern {pattern!r}: leading/trailing '/' is forbidden")
    segments = pattern.split("/")
    for seg in segments:
        if seg in ("", ".", ".."):
            raise InvalidObjRefError(f"Invalid ref pattern {pattern!r}: empty or relative segment")
    return pattern


@dataclass(frozen=True)
class ScopedRefPattern:
    """Mount-scoped path or glob pattern safe for ``*?[``, spaces, ``()``, ``@``, and ``+``."""

    backend: str
    mount: str
    pattern: str

    def __post_init__(self) -> None:
        validate_backend_id(self.backend)
        validate_mount_id(self.mount)
        validate_ref_pattern(self.pattern)

    @property
    def logical_key(self) -> str:
        """Alias for ``pattern`` so uniform consumers can read ``.logical_key``."""
        return self.pattern

    @property
    def is_glob(self) -> bool:
        return any(ch in self.pattern for ch in "*?[")

    @property
    def uri(self) -> str:
        return f"{CNS_URI_SCHEME}://{self.backend}/{self.mount}/{self.pattern}"

    def to_uri(self) -> str:
        return self.uri

    def to_obj_ref(self) -> ObjRef:
        """Convert to a strict :class:`ObjRef` when this pattern is an exact logical key."""
        return ObjRef(backend=self.backend, mount=self.mount, logical_key=self.pattern)

    def __str__(self) -> str:
        return self.uri

    @classmethod
    def from_uri(cls, uri: str) -> ScopedRefPattern:
        if not isinstance(uri, str):
            raise InvalidObjRefError(f"Expected URI string, got {type(uri).__name__}")
        prefix = f"{CNS_URI_SCHEME}://"
        if not uri.startswith(prefix):
            raise InvalidObjRefError(f"ScopedRefPattern URI must start with {prefix!r}, got {uri!r}")
        remainder = uri[len(prefix) :]
        parts = remainder.split("/", 2)
        if len(parts) != 3 or not parts[0] or not parts[1] or not parts[2]:
            raise InvalidObjRefError(
                f"Malformed ScopedRefPattern URI {uri!r}; expected cns://<backend>/<mount>/<pattern>"
            )
        return cls(backend=parts[0], mount=parts[1], pattern=parts[2])


def _coerce_ref_or_pattern(backend: str, mount: str, key: str) -> ObjRef | ScopedRefPattern:
    """Return strict :class:`ObjRef` when valid, otherwise glob-safe :class:`ScopedRefPattern`."""
    try:
        validate_logical_key(key)
    except InvalidObjRefError:
        return ScopedRefPattern(backend=backend, mount=mount, pattern=key)
    return ObjRef(backend=backend, mount=mount, logical_key=key)


def parse_scoped_ref_pattern(
    value: ObjRef | ScopedRefPattern | str,
    *,
    default_backend: str = DEFAULT_BACKEND,
    default_mount: str = DEFAULT_MOUNT,
) -> ScopedRefPattern:
    """Parse an ``ObjRef``, ``ScopedRefPattern``, ``cns://`` URI, or relative path/glob pattern."""
    if isinstance(value, ScopedRefPattern):
        return value
    if isinstance(value, ObjRef):
        return ScopedRefPattern(backend=value.backend, mount=value.mount, pattern=value.logical_key)
    if not isinstance(value, str):
        raise InvalidObjRefError(f"Invalid scoped ref pattern input {value!r}")
    stripped = value.strip()
    if not stripped:
        raise InvalidObjRefError(f"Invalid ref pattern {value!r}: must be a non-empty string")
    if "://" in stripped:
        return ScopedRefPattern.from_uri(stripped)
    if "\\" in stripped or stripped.startswith("/"):
        raise InvalidObjRefError(f"Unsafe ref pattern {value!r}: leading '/' and '\\\\' are forbidden")
    while stripped.startswith("./"):
        stripped = stripped[2:]
    if stripped.endswith("/") and len(stripped) > 1:
        stripped = stripped.rstrip("/")
    return ScopedRefPattern(backend=default_backend, mount=default_mount, pattern=stripped)


def _norm_pattern_key(raw: str, *, case_insensitive: bool) -> str:
    norm = str(raw or "").strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.strip("/")
    return norm.lower() if case_insensitive else norm


def _pattern_overlap(a: str, b: str, *, case_insensitive: bool = False) -> bool:
    """Pure path/glob overlap check within a single ``(backend, mount)`` namespace."""
    pa = _norm_pattern_key(a, case_insensitive=case_insensitive)
    pb = _norm_pattern_key(b, case_insensitive=case_insensitive)
    if not pa or not pb:
        return False
    if pa == pb:
        return True
    if pa.startswith(pb + "/") or pb.startswith(pa + "/"):
        return True
    has_glob_a = any(ch in pa for ch in "*?[")
    has_glob_b = any(ch in pb for ch in "*?[")
    if has_glob_a and fnmatch.fnmatchcase(pb, pa):
        return True
    if has_glob_b and fnmatch.fnmatchcase(pa, pb):
        return True
    # Only fall back to static-prefix overlap when BOTH sides are globs so a
    # concrete file like ``framework/README.md`` never falsely matches ``framework/*.py``.
    if has_glob_a and has_glob_b:
        prefix_a = pa.split("*", 1)[0].split("?", 1)[0].split("[", 1)[0].rstrip("/")
        prefix_b = pb.split("*", 1)[0].split("?", 1)[0].split("[", 1)[0].rstrip("/")
        if prefix_a and (prefix_b == prefix_a or prefix_b.startswith(prefix_a + "/")):
            return True
        if prefix_b and (prefix_a == prefix_b or prefix_a.startswith(prefix_b + "/")):
            return True
    return False


def pattern_matches_ref(
    candidate: ObjRef | ScopedRefPattern,
    pattern: ObjRef | ScopedRefPattern,
    *,
    case_insensitive: bool | None = None,
) -> bool:
    """Return True iff concrete ``candidate`` matches ``pattern`` within the same ``(backend, mount)``.

    Unlike symmetric :func:`refs_overlap`, treats only ``pattern`` as a glob so
    literal brackets in filenames (e.g. ``app/[id]/page.tsx``) are never
    misinterpreted as character classes.
    """
    if not isinstance(candidate, (ObjRef, ScopedRefPattern)) or not isinstance(pattern, (ObjRef, ScopedRefPattern)):
        raise TypeError("pattern_matches_ref requires ObjRef or ScopedRefPattern instances")
    if (candidate.backend, candidate.mount) != (pattern.backend, pattern.mount):
        return False
    ci = bool(case_insensitive)
    cand = _norm_pattern_key(candidate.logical_key, case_insensitive=ci)
    pat = _norm_pattern_key(pattern.logical_key, case_insensitive=ci)
    if not cand or not pat:
        return False
    if cand == pat or cand.startswith(pat + "/"):
        return True
    if any(ch in pat for ch in "*?["):
        return fnmatch.fnmatchcase(cand, pat)
    return False


def refs_overlap(
    ref_a: ObjRef | ScopedRefPattern,
    ref_b: ObjRef | ScopedRefPattern,
    *,
    case_insensitive: bool | None = None,
) -> bool:
    """Return True iff ``ref_a`` and ``ref_b`` overlap within the SAME ``(backend, mount)``."""
    if not isinstance(ref_a, (ObjRef, ScopedRefPattern)) or not isinstance(ref_b, (ObjRef, ScopedRefPattern)):
        raise TypeError("refs_overlap requires ObjRef or ScopedRefPattern instances")
    if (ref_a.backend, ref_a.mount) != (ref_b.backend, ref_b.mount):
        return False
    return _pattern_overlap(
        ref_a.logical_key,
        ref_b.logical_key,
        case_insensitive=bool(case_insensitive),
    )


def scoped_paths_overlap(
    path_a: str,
    path_b: str,
    *,
    scope_a: tuple[str, str] = (DEFAULT_BACKEND, DEFAULT_MOUNT),
    scope_b: tuple[str, str] = (DEFAULT_BACKEND, DEFAULT_MOUNT),
    case_insensitive: bool | None = None,
) -> bool:
    """Scope path overlap strictly within equal ``(backend, mount_id)`` tuples."""
    backend_a, mount_a = validate_backend_id(scope_a[0]), validate_mount_id(scope_a[1])
    backend_b, mount_b = validate_backend_id(scope_b[0]), validate_mount_id(scope_b[1])
    if (backend_a, mount_a) != (backend_b, mount_b):
        return False
    return _pattern_overlap(path_a, path_b, case_insensitive=bool(case_insensitive))


def normalize_owns_refs(
    items: Sequence[ObjRef | ScopedRefPattern | str],
    *,
    default_backend: str = DEFAULT_BACKEND,
    default_mount: str = DEFAULT_MOUNT,
) -> list[ObjRef | ScopedRefPattern]:
    """Normalize paths, globs, URIs, or ref objects into a deduplicated sorted list.

    Returns strict :class:`ObjRef` instances for keys matching the strict key
    regex and :class:`ScopedRefPattern` instances for glob wildcards or valid
    repository filenames containing spaces, parentheses, ``@``, ``+``, etc.
    """
    seen: set[tuple[str, str, str]] = set()
    out: list[ObjRef | ScopedRefPattern] = []
    for raw in items:
        if isinstance(raw, ObjRef):
            item: ObjRef | ScopedRefPattern = raw
        elif isinstance(raw, ScopedRefPattern):
            item = _coerce_ref_or_pattern(raw.backend, raw.mount, raw.pattern)
        elif isinstance(raw, str):
            stripped = raw.strip()
            if not stripped:
                continue
            pat = parse_scoped_ref_pattern(
                stripped,
                default_backend=default_backend,
                default_mount=default_mount,
            )
            item = _coerce_ref_or_pattern(pat.backend, pat.mount, pat.pattern)
        else:
            continue
        key = (item.backend, item.mount, item.logical_key)
        if key not in seen:
            seen.add(key)
            out.append(item)
    out.sort(key=lambda r: (r.backend, r.mount, r.logical_key))
    return out


def overlapping_refs(
    refs_a: Sequence[ObjRef | ScopedRefPattern | str],
    refs_b: Sequence[ObjRef | ScopedRefPattern | str],
    *,
    default_backend: str = DEFAULT_BACKEND,
    default_mount: str = DEFAULT_MOUNT,
    case_insensitive: bool | None = None,
) -> list[ObjRef | ScopedRefPattern]:
    """Return deduplicated ref/pattern entries from ``refs_a`` overlapping ``refs_b`` within equal mounts."""
    norm_a = normalize_owns_refs(refs_a, default_backend=default_backend, default_mount=default_mount)
    norm_b = normalize_owns_refs(refs_b, default_backend=default_backend, default_mount=default_mount)
    if not norm_a or not norm_b:
        return []
    hits: list[ObjRef | ScopedRefPattern] = []
    seen: set[tuple[str, str, str]] = set()
    if len(norm_a) + len(norm_b) > 8:
        eff_ci = bool(case_insensitive) if case_insensitive is not None else False
        trie = build_lease_trie(norm_b, case_insensitive=eff_ci)
        by_key: dict[tuple[str, str, str], ObjRef | ScopedRefPattern] = {
            (rb.backend, rb.mount, rb.logical_key): rb for rb in norm_b
        }
        for ra in norm_a:
            key_str = ra.logical_key
            cand_hits = trie.overlaps(key_str, backend=ra.backend, mount=ra.mount)
            if not cand_hits:
                continue
            for hit in cand_hits:
                raw_rb_key = (hit.entry.key.backend, hit.entry.key.mount, hit.entry.meta.get("orig_key", hit.entry.key.raw))
                rb_obj = by_key.get(raw_rb_key)
                if rb_obj is not None and refs_overlap(ra, rb_obj, case_insensitive=case_insensitive):
                    key = (ra.backend, ra.mount, key_str)
                    if key not in seen:
                        seen.add(key)
                        hits.append(ra)
                    break
        return hits
    for ra in norm_a:
        if any(refs_overlap(ra, rb, case_insensitive=case_insensitive) for rb in norm_b):
            key = (ra.backend, ra.mount, ra.logical_key)
            if key not in seen:
                seen.add(key)
                hits.append(ra)
    return hits


def build_lease_trie(
    refs: Sequence[ObjRef | ScopedRefPattern | str],
    *,
    default_backend: str = DEFAULT_BACKEND,
    default_mount: str = DEFAULT_MOUNT,
    case_insensitive: bool = False,
) -> Any:
    """Build a :class:`cns_path_trie.PathRadixTrie` over normalized lease refs/patterns."""
    if __package__:
        from . import cns_path_trie
    else:  # pragma: no cover - direct framework/ import path
        import cns_path_trie  # type: ignore[no-redef]

    trie = cns_path_trie.PathRadixTrie(case_insensitive=case_insensitive)
    for item in normalize_owns_refs(refs, default_backend=default_backend, default_mount=default_mount):
        trie.insert(
            item.logical_key,
            backend=item.backend,
            mount=item.mount,
            meta={"orig_key": item.logical_key},
        )
    return trie


# ---------------------------------------------------------------------------
# Centralized Multi-Mount Mutex Ordering Helper
# ---------------------------------------------------------------------------


def _enter_mutex_literal_scope(
    provider: LeaseProvider,
    mount_id: str,
    scope: MutexScope,
    *,
    key: str,
    shared: bool,
) -> ContextManager[MutexHandle]:
    """Dispatch ``acquire_mutex`` using string-literal scopes for static lock-ordering verification."""
    if scope == "epic":
        return provider.acquire_mutex(mount_id, "epic", key=key, shared=shared)
    if scope == "board":
        return provider.acquire_mutex(mount_id, "board", key=key, shared=shared)
    if scope == "chain":
        return provider.acquire_mutex(mount_id, "chain", key=key, shared=shared)
    if scope == "followon":
        return provider.acquire_mutex(mount_id, "followon", key=key, shared=shared)
    if scope == "worktree_lineage":
        return provider.acquire_mutex(mount_id, "worktree_lineage", key=key, shared=shared)
    if scope == "guard":
        return provider.acquire_mutex(mount_id, "guard", key=key, shared=shared)
    if scope == "repo_claim":
        return provider.acquire_mutex(mount_id, "repo_claim", key=key, shared=shared)
    raise ValueError(f"Unsupported mutex scope: {scope!r}")


@contextlib.contextmanager
def acquire_multi_mount_mutexes(
    providers_by_mount: Mapping[str, LeaseProvider],
    mount_ids: Sequence[str],
    scope: MutexScope,
    *,
    key_for_mount: Callable[[str], str],
    shared: bool = False,
) -> Iterator[list[MutexHandle]]:
    """Acquire mutexes across multiple mounts strictly in monotonic lexicographic ``mount_id`` order.

    Raises :class:`LockOrderViolationError` if ``mount_ids`` contains duplicates,
    is unsorted, or violates strict lexicographic ordering.
    """
    if scope not in VALID_MUTEX_SCOPES:
        raise ValueError(f"Unsupported mutex scope: {scope!r}")

    ordered: list[str] = []
    prev: str | None = None
    for raw_mid in mount_ids:
        mid = validate_mount_id(raw_mid)
        if prev is not None and mid <= prev:
            raise LockOrderViolationError(
                f"Multi-mount mutex acquisition must be strictly sorted lexicographically "
                f"without duplicates (got {mid!r} after {prev!r})"
            )
        if mid not in providers_by_mount:
            raise StorageError(f"No LeaseProvider registered for mount {mid!r}")
        ordered.append(mid)
        prev = mid

    handles: list[MutexHandle] = []
    with contextlib.ExitStack() as stack:
        for mid in ordered:
            provider = providers_by_mount[mid]
            key = key_for_mount(mid)
            ctx = _enter_mutex_literal_scope(provider, mid, scope, key=key, shared=shared)
            handles.append(stack.enter_context(ctx))
        yield handles


# ---------------------------------------------------------------------------
# Reference Adapter: GitPlainLeaseProvider (Zero-Overhead POSIX flock)
# ---------------------------------------------------------------------------


def _import_epic() -> Any:
    if __package__:
        from . import epic
        return epic
    import epic  # type: ignore[no-redef]
    return epic


def _import_board() -> Any:
    if __package__:
        from . import cns_board
        return cns_board
    import cns_board  # type: ignore[no-redef]
    return cns_board


def _import_chain() -> Any:
    if __package__:
        from . import cns_chain
        return cns_chain
    import cns_chain  # type: ignore[no-redef]
    return cns_chain


def _import_followon() -> Any:
    if __package__:
        from . import cns_followon
        return cns_followon
    import cns_followon  # type: ignore[no-redef]
    return cns_followon


def _import_worktree() -> Any:
    if __package__:
        from . import cns_worktree
        return cns_worktree
    import cns_worktree  # type: ignore[no-redef]
    return cns_worktree


def _import_guard() -> Any:
    if __package__:
        from . import cns_guard
        return cns_guard
    import cns_guard  # type: ignore[no-redef]
    return cns_guard


def _import_remote_leases() -> Any:
    if __package__:
        from . import cns_remote_leases
        return cns_remote_leases
    import cns_remote_leases  # type: ignore[no-redef]
    return cns_remote_leases


def _import_rewind() -> Any:
    if __package__:
        from . import cns_rewind
        return cns_rewind
    import cns_rewind  # type: ignore[no-redef]
    return cns_rewind


def _import_proof() -> Any:
    if __package__:
        from . import cns_proof
        return cns_proof
    import cns_proof  # type: ignore[no-redef]
    return cns_proof


class GitPlainLeaseProvider:
    """Default ``git_plain`` :class:`LeaseProvider` delegating directly to existing POSIX ``flock`` helpers."""

    def __init__(self, repo_root: Path | str, *, mount_id: str = DEFAULT_MOUNT) -> None:
        validate_mount_id(mount_id)
        self._repo_root = Path(repo_root).expanduser().resolve()
        self._mount_id = mount_id
        self._caps = LeaseCapabilities(
            supports_fencing_tokens=False,
            supports_ttl=False,
            supports_remote_cas=False,
            authoritative_clock="local_monotonic",
            lock_granularity="file",
            lock_kind="os_lockfile",
        )
        self._workspace_caps = WorkspaceCapabilities(
            supports_worktrees=True,
            supports_branches=True,
            supports_signed_commits=True,
        )

    @property
    def repo_root(self) -> Path:
        return self._repo_root

    @property
    def mount_id(self) -> str:
        return self._mount_id

    def capabilities(self) -> LeaseCapabilities:
        return self._caps

    def workspace_capabilities(self) -> WorkspaceCapabilities:
        return self._workspace_caps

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
        if scope not in VALID_MUTEX_SCOPES:
            raise ValueError(f"Unsupported mutex scope: {scope!r}")
        now = time.time()
        handle = MutexHandle(
            mount_id=mid,
            scope=scope,
            key=str(key),
            shared=bool(shared),
            lock_kind="os_lockfile",
            acquired_at_epoch=now,
        )

        if scope == "epic":
            epic_mod = _import_epic()
            epic_dir = Path(key)
            if not epic_dir.is_absolute():
                epic_dir = self._repo_root / epic_dir
            ep_obj = epic_mod.Epic(epic_dir)
            with epic_mod.epic_lock(ep_obj, shared=shared):
                yield handle
            return
        if scope == "board":
            board_mod = _import_board()
            with board_mod.board_lock(self._repo_root):
                yield handle
            return
        if scope == "chain":
            chain_mod = _import_chain()
            with chain_mod.chain_lock(self._repo_root):
                yield handle
            return
        if scope == "followon":
            followon_mod = _import_followon()
            with followon_mod.followon_lock(self._repo_root):
                yield handle
            return
        if scope == "worktree_lineage":
            wt_mod = _import_worktree()
            with wt_mod.worktree_lineage_lock(self._repo_root):
                yield handle
            return
        if scope == "guard":
            guard_mod = _import_guard()
            with guard_mod._guard_lock(self._repo_root):
                yield handle
            return
        if scope == "repo_claim":
            epic_mod = _import_epic()
            with epic_mod._repo_claim_lock(self._repo_root):
                yield handle
            return
        raise ValueError(f"Unsupported mutex scope: {scope!r}")

    def acquire(
        self,
        resource: ObjRef,
        *,
        holder: str,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
        expected_epoch: int | None = None,
        expected_token: int | None = None,
    ) -> LeaseRecord:
        raise UnsupportedCapabilityError(
            "GitPlainLeaseProvider supports short-lived OS mutexes only; "
            "use RemoteGitCasLeaseAdapter or a TTL-capable backend for fenced leases."
        )

    def renew(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
    ) -> LeaseRecord:
        raise UnsupportedCapabilityError(
            "GitPlainLeaseProvider does not support TTL lease renewal."
        )

    def release(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
    ) -> LeaseRecord:
        raise UnsupportedCapabilityError(
            "GitPlainLeaseProvider does not support TTL lease release."
        )

    def inspect(self, resource: ObjRef) -> LeaseRecord | None:
        return None

    def revoke(
        self,
        resource: ObjRef,
        *,
        actor: str,
        actor_kind: str,
        reason: str,
    ) -> LeaseRecord:
        raise UnsupportedCapabilityError(
            "GitPlainLeaseProvider does not support TTL lease revocation."
        )

    def fence_check(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        claim_epoch: int | None = None,
    ) -> FenceVerdict:
        return FenceVerdict(
            allowed=False,
            code="unsupported_capability",
            reason="GitPlainLeaseProvider uses OS lockfiles, not fenced TTL leases.",
            resource=resource,
            holder=holder,
            fencing_token=fencing_token,
            claim_epoch=claim_epoch,
        )


# ---------------------------------------------------------------------------
# Reference Adapter: RemoteGitCasLeaseAdapter (wraps cns_remote_leases.py)
# ---------------------------------------------------------------------------


def _split_lease_resource(resource: ObjRef) -> tuple[str, str]:
    """Extract ``(epic_id, card_id)`` from ``ObjRef.logical_key``."""
    parts = [p for p in resource.logical_key.split("/") if p]
    if len(parts) == 2:
        return parts[0], parts[1]
    if len(parts) == 3 and parts[0] in ("cards", "leases"):
        return parts[1], parts[2]
    raise LeaseError(
        f"Lease resource key {resource.logical_key!r} must be '<epic_id>/<card_id>'",
        code="invalid_lease_resource",
    )


def _record_from_remote_dict(resource: ObjRef, payload: Mapping[str, Any], *, ref_name: str | None = None) -> LeaseRecord:
    lease_dict = payload.get("lease") if isinstance(payload.get("lease"), Mapping) else payload
    raw_status = str(lease_dict.get("status") or "active").strip().lower()
    if raw_status not in VALID_LEASE_STATUSES:
        raw_status = "expired"
    return LeaseRecord(
        resource=resource,
        holder=str(lease_dict.get("holder") or ""),
        fencing_token=int(lease_dict.get("fencing_token") or 1),
        status=raw_status,  # type: ignore[arg-type]
        ttl_s=int(lease_dict.get("ttl_seconds") or 0),
        acquired_at_epoch=float(lease_dict.get("acquired_at_epoch") or 0.0),
        renewed_at_epoch=float(lease_dict.get("renewed_at_epoch") or 0.0),
        expires_at_epoch=float(lease_dict.get("expires_at_epoch") or 0.0),
        lease_id=str(lease_dict.get("lease_id") or ""),
        revoked_by=lease_dict.get("revoked_by"),
        revoke_reason=lease_dict.get("revoke_reason"),
        lock_kind="ttl_lease",
        raw_ref=ref_name or (str(payload.get("ref")) if payload.get("ref") else None),
    )


class RemoteGitCasLeaseAdapter:
    """Adapter wrapping ``framework/cns_remote_leases.py`` behind :class:`LeaseProvider`."""

    def __init__(
        self,
        repo_root: Path | str,
        *,
        remote: str | None = None,
        remote_enabled: bool | None = None,
    ) -> None:
        self._repo_root = Path(repo_root).expanduser().resolve()
        self._remote = remote
        self._remote_enabled = remote_enabled
        self._caps = LeaseCapabilities(
            supports_fencing_tokens=True,
            supports_ttl=True,
            supports_remote_cas=True,
            authoritative_clock="none",
            lock_granularity="ref",
            lock_kind="ttl_lease",
        )

    def capabilities(self) -> LeaseCapabilities:
        return self._caps

    def acquire_mutex(
        self,
        mount_id: str,
        scope: MutexScope,
        *,
        key: str,
        shared: bool = False,
    ) -> ContextManager[MutexHandle]:
        raise UnsupportedCapabilityError(
            "RemoteGitCasLeaseAdapter provides fenced TTL leases, not short-lived POSIX mutexes."
        )

    def acquire(
        self,
        resource: ObjRef,
        *,
        holder: str,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
        expected_epoch: int | None = None,
        expected_token: int | None = None,
    ) -> LeaseRecord:
        rl = _import_remote_leases()
        epic_id, card_id = _split_lease_resource(resource)
        if expected_epoch is not None or expected_token is not None:
            existing = self.inspect(resource)
            if expected_token is not None:
                if existing is None:
                    raise LeaseConflictError(
                        f"Lease {resource.uri} missing; expected_token={expected_token}",
                        code="deny_missing_lease",
                    )
                if int(existing.fencing_token) != int(expected_token):
                    raise LeaseConflictError(
                        f"Lease {resource.uri} token mismatch: expected {expected_token}, "
                        f"found {existing.fencing_token}",
                        code="deny_stale_fencing_token",
                    )
            if (
                expected_epoch is not None
                and existing is not None
                and existing.claim_epoch is not None
                and int(expected_epoch) < int(existing.claim_epoch)
            ):
                raise LeaseConflictError(
                    f"Lease {resource.uri} claim_epoch regression: "
                    f"expected {expected_epoch} < {existing.claim_epoch}",
                    code="deny_epoch_regression",
                )
        try:
            res = rl.acquire_remote_lease(
                self._repo_root,
                epic_id,
                card_id,
                holder=holder,
                ttl_seconds=ttl_s,
                remote=self._remote,
                remote_enabled=self._remote_enabled,
            )
        except rl.LeaseConflictError as exc:
            raise LeaseConflictError(str(exc), code=exc.code, details=exc.details) from exc
        except rl.RemoteLeaseError as exc:
            raise LeaseError(str(exc), code=exc.code, details=exc.details) from exc
        if not res.get("ok") or not res.get("mutated"):
            raise LeaseError(
                str(res.get("reason") or res.get("decision") or "remote lease acquire declined"),
                code=str(res.get("decision") or "deny_remote_disabled"),
                details=res,
            )
        rec = _record_from_remote_dict(resource, res)
        if expected_epoch is not None and rec.claim_epoch is None:
            return LeaseRecord(
                resource=rec.resource,
                holder=rec.holder,
                fencing_token=rec.fencing_token,
                status=rec.status,
                claim_epoch=int(expected_epoch),
                ttl_s=rec.ttl_s,
                acquired_at_epoch=rec.acquired_at_epoch,
                renewed_at_epoch=rec.renewed_at_epoch,
                expires_at_epoch=rec.expires_at_epoch,
                lease_id=rec.lease_id,
                revoked_by=rec.revoked_by,
                revoke_reason=rec.revoke_reason,
                lock_kind=rec.lock_kind,
                raw_ref=rec.raw_ref,
            )
        return rec

    def renew(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
    ) -> LeaseRecord:
        rl = _import_remote_leases()
        epic_id, card_id = _split_lease_resource(resource)
        try:
            res = rl.renew_remote_lease(
                self._repo_root,
                epic_id,
                card_id,
                holder=holder,
                fencing_token=fencing_token,
                ttl_seconds=ttl_s,
                remote=self._remote,
                remote_enabled=self._remote_enabled,
            )
        except rl.LeaseConflictError as exc:
            raise LeaseConflictError(str(exc), code=exc.code, details=exc.details) from exc
        except rl.RemoteLeaseError as exc:
            raise LeaseError(str(exc), code=exc.code, details=exc.details) from exc
        if not res.get("ok") or not res.get("mutated"):
            raise LeaseError(
                str(res.get("reason") or res.get("decision") or "remote lease renew declined"),
                code=str(res.get("decision") or "deny_remote_disabled"),
                details=res,
            )
        return _record_from_remote_dict(resource, res)

    def release(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
    ) -> LeaseRecord:
        rl = _import_remote_leases()
        epic_id, card_id = _split_lease_resource(resource)
        try:
            res = rl.release_remote_lease(
                self._repo_root,
                epic_id,
                card_id,
                holder=holder,
                fencing_token=fencing_token,
                remote=self._remote,
                remote_enabled=self._remote_enabled,
            )
        except rl.LeaseConflictError as exc:
            raise LeaseConflictError(str(exc), code=exc.code, details=exc.details) from exc
        except rl.RemoteLeaseError as exc:
            raise LeaseError(str(exc), code=exc.code, details=exc.details) from exc
        if not res.get("ok") or not res.get("mutated"):
            raise LeaseError(
                str(res.get("reason") or res.get("decision") or "remote lease release declined"),
                code=str(res.get("decision") or "deny_remote_disabled"),
                details=res,
            )
        return _record_from_remote_dict(resource, res)

    def inspect(self, resource: ObjRef) -> LeaseRecord | None:
        rl = _import_remote_leases()
        epic_id, card_id = _split_lease_resource(resource)
        res = rl.inspect_remote_lease(
            self._repo_root,
            epic_id,
            card_id,
            remote=self._remote,
            remote_enabled=self._remote_enabled,
        )
        if not res.get("exists") or not isinstance(res.get("lease"), Mapping):
            return None
        return _record_from_remote_dict(resource, res)

    def revoke(
        self,
        resource: ObjRef,
        *,
        actor: str,
        actor_kind: str,
        reason: str,
    ) -> LeaseRecord:
        rl = _import_remote_leases()
        epic_id, card_id = _split_lease_resource(resource)
        try:
            res = rl.revoke_remote_lease(
                self._repo_root,
                epic_id,
                card_id,
                actor=actor,
                actor_kind=actor_kind,
                reason=reason,
                remote=self._remote,
                remote_enabled=self._remote_enabled,
            )
        except rl.RemoteLeasePermissionError as exc:
            raise LeasePermissionError(str(exc), code=exc.code, details=exc.details) from exc
        except rl.RemoteLeaseError as exc:
            raise LeaseError(str(exc), code=exc.code, details=exc.details) from exc
        if not res.get("ok") or not res.get("mutated"):
            raise LeaseError(
                str(res.get("reason") or res.get("decision") or "remote lease revoke declined"),
                code=str(res.get("decision") or "deny_remote_disabled"),
                details=res,
            )
        return _record_from_remote_dict(resource, res)

    def fence_check(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        claim_epoch: int | None = None,
    ) -> FenceVerdict:
        rl = _import_remote_leases()
        epic_id, card_id = _split_lease_resource(resource)
        res = rl.verify_fencing_token(
            self._repo_root,
            epic_id,
            card_id,
            holder=holder,
            fencing_token=fencing_token,
            remote=self._remote,
            remote_enabled=self._remote_enabled,
            raise_on_fail=False,
        )
        lease_rec = (
            _record_from_remote_dict(resource, res)
            if isinstance(res.get("lease"), Mapping)
            else None
        )
        current_token = lease_rec.fencing_token if lease_rec is not None else None
        allowed = bool(res.get("valid"))
        code = str(res.get("code") or "fence_denied")
        reason = str(res.get("reason") or "")
        if (
            allowed
            and claim_epoch is not None
            and lease_rec is not None
            and lease_rec.claim_epoch is not None
            and int(claim_epoch) < int(lease_rec.claim_epoch)
        ):
            allowed = False
            code = "deny_stale_claim_epoch"
            reason = (
                f"Stale claim_epoch {claim_epoch} < current lease claim_epoch {lease_rec.claim_epoch}"
            )
        return FenceVerdict(
            allowed=allowed,
            code=code,
            reason=reason,
            resource=resource,
            holder=holder,
            fencing_token=fencing_token,
            current_token=current_token,
            claim_epoch=claim_epoch,
            lease=lease_rec,
        )


# ---------------------------------------------------------------------------
# Reference Adapter: GitSnapshotProvider & GitChangeSetProvider
# ---------------------------------------------------------------------------


def _split_card_uid(card_uid: str, epic_id: str, card_id: str) -> tuple[str, str]:
    if epic_id and card_id:
        return epic_id, card_id
    raw = str(card_uid or "").strip()
    if ":" in raw:
        left, right = raw.split(":", 1)
        if left and right:
            return left, right
    if "/" in raw:
        left, right = raw.split("/", 1)
        if left and right:
            return left, right
    raise ValueError(f"Cannot derive (epic_id, card_id) from card_uid={card_uid!r}")


class GitSnapshotProvider:
    """Git-backed :class:`SnapshotProvider` delegating to ``framework/cns_rewind.py``."""

    def __init__(self, repo_root: Path | str, *, mount_id: str = DEFAULT_MOUNT) -> None:
        validate_mount_id(mount_id)
        self._repo_root = Path(repo_root).expanduser().resolve()
        self._mount_id = mount_id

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
        del state_payload
        rw = _import_rewind()
        ep_id, cid = _split_card_uid(card_uid, epic_id, card_id)
        res = rw.stamp_pre_claim_ref(
            self._repo_root,
            ep_id,
            cid,
            claim_epoch,
            target_sha=target_rev,
            worktree_path=worktree_path,
        )
        if not res.get("ok"):
            raise StorageError(f"Failed stamping pre-claim snapshot: {res.get('error') or 'unknown'}")
        sha = str(res.get("target_sha") or "")
        return SnapshotRecord(
            snapshot_id=f"{ep_id}:{cid}:epoch_{claim_epoch}",
            card_uid=card_uid or f"{ep_id}:{cid}",
            claim_epoch=int(claim_epoch),
            revision_token=sha,
            content_sha256=f"sha256:{hashlib.sha256(sha.encode('utf-8')).hexdigest()}",
            created_at_epoch=time.time(),
            ref_name=str(res.get("ref_name") or ""),
            backend=DEFAULT_BACKEND,
            mount=self._mount_id,
            secret_safe_manifest={"untracked_count": int(res.get("untracked_count") or 0)},
        )

    def resolve_snapshot(
        self,
        card_uid: str,
        *,
        claim_epoch: int | None = None,
        epic_id: str = "",
        card_id: str = "",
    ) -> SnapshotRecord | None:
        rw = _import_rewind()
        ep_id, cid = _split_card_uid(card_uid, epic_id, card_id)
        if claim_epoch is not None:
            sha = rw.resolve_pre_claim_ref(self._repo_root, ep_id, cid, epoch=claim_epoch)
            if not sha:
                return None
            ref_name = rw.pre_claim_ref_name(ep_id, cid, claim_epoch)
            ep_num = int(claim_epoch)
        else:
            info = rw.latest_pre_claim_ref_info(self._repo_root, ep_id, cid)
            if not info:
                return None
            sha = str(info["sha"])
            ref_name = str(info["ref_name"])
            ep_num = int(info["epoch"])
        return SnapshotRecord(
            snapshot_id=f"{ep_id}:{cid}:epoch_{ep_num}",
            card_uid=card_uid or f"{ep_id}:{cid}",
            claim_epoch=ep_num,
            revision_token=sha,
            content_sha256=f"sha256:{hashlib.sha256(sha.encode('utf-8')).hexdigest()}",
            ref_name=ref_name,
            backend=DEFAULT_BACKEND,
            mount=self._mount_id,
        )

    def diff_since_snapshot(
        self,
        snapshot: SnapshotRecord,
        *,
        current_state: Mapping[str, Any] | None = None,
        worktree_path: Path | str | None = None,
    ) -> SnapshotDiffStat:
        del current_state
        rw = _import_rewind()
        target = worktree_path if worktree_path is not None else self._repo_root
        base_ref = snapshot.ref_name or snapshot.revision_token or "HEAD"
        stat_dict = rw.compute_secret_safe_diffstat(target, base_ref=base_ref)
        return SnapshotDiffStat(
            files_changed=int(stat_dict.get("files_changed") or 0),
            insertions=int(stat_dict.get("insertions") or 0),
            deletions=int(stat_dict.get("deletions") or 0),
            untracked_files=int(stat_dict.get("untracked_files") or 0),
            one_line=str(stat_dict.get("one_line") or ""),
        )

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
        del preserve_negative_memory, negative_memory_entry
        rw = _import_rewind()
        ep_id, cid = _split_card_uid(snapshot.card_uid, "", "")
        target = worktree_path if worktree_path is not None else self._repo_root
        return rw.reset_worktree_to_pre_claim(
            self._repo_root,
            target,
            snapshot.ref_name or snapshot.revision_token,
            ep_id,
            cid,
            snapshot.claim_epoch,
            gate_decision,
            allow_primary_reset=allow_primary_reset,
        )


class GitChangeSetProvider:
    """Git-backed :class:`ChangeSetProvider` delegating to ``framework/cns_proof.py``."""

    def __init__(
        self,
        repo_root: Path | str,
        *,
        backend_id: str = DEFAULT_BACKEND,
        mount_id: str = DEFAULT_MOUNT,
    ) -> None:
        validate_backend_id(backend_id)
        validate_mount_id(mount_id)
        self._repo_root = Path(repo_root).expanduser().resolve()
        self._backend_id = backend_id
        self._mount_id = mount_id

    def is_available(self) -> bool:
        proof = _import_proof()
        return bool(proof._is_git_repo(self._repo_root))

    def resolve_base_revision(self, base_ref: str, head_ref: str = "HEAD") -> str:
        proof = _import_proof()
        return str(proof._resolve_approved_base_commit(self._repo_root, base_ref, head_ref))

    def changed_refs(self, base_ref: str, head_ref: str = "HEAD") -> list[ObjRef | ScopedRefPattern]:
        proof = _import_proof()
        paths = proof.collect_git_diff_paths(self._repo_root, base_ref, head_ref)
        return [
            _coerce_ref_or_pattern(self._backend_id, self._mount_id, p)
            for p in paths
        ]

    def diff_line_count(self, base_ref: str | None, head_ref: str = "HEAD") -> int | None:
        proof = _import_proof()
        return proof._collect_git_diff_line_count(self._repo_root, base_ref, head_ref)

    def read_blob(self, revision: str, ref: ObjRef | ScopedRefPattern) -> bytes | None:
        proof = _import_proof()
        safe_rev = proof._validate_git_ref(revision, label="revision")
        proc = proof._run_git(self._repo_root, ["show", f"{safe_rev}:{ref.logical_key}"], timeout=10.0)
        if proc.returncode != 0:
            return None
        return bytes(proc.stdout)

    def is_ancestor(self, ancestor_rev: str, descendant_rev: str) -> bool:
        proof = _import_proof()
        safe_anc = proof._validate_git_ref(ancestor_rev, label="ancestor")
        safe_desc = proof._validate_git_ref(descendant_rev, label="descendant")
        proc = proof._run_git(
            self._repo_root,
            ["merge-base", "--is-ancestor", safe_anc, safe_desc],
            timeout=10.0,
        )
        return proc.returncode == 0

    def compute_owned_digest(
        self,
        owns_refs: Sequence[ObjRef | ScopedRefPattern | str],
        *,
        revision: str | None = None,
        case_insensitive: bool = False,
    ) -> str | None:
        proof = _import_proof()
        rel_paths: list[str] = []
        for item in owns_refs:
            if isinstance(item, (ObjRef, ScopedRefPattern)):
                if (item.backend, item.mount) != (self._backend_id, self._mount_id):
                    continue
                rel_paths.append(item.logical_key)
            elif isinstance(item, str):
                if not item.strip():
                    continue
                pat = parse_scoped_ref_pattern(
                    item,
                    default_backend=self._backend_id,
                    default_mount=self._mount_id,
                )
                if (pat.backend, pat.mount) != (self._backend_id, self._mount_id):
                    continue
                rel_paths.append(pat.logical_key)
        return proof.compute_owned_files_sha256(
            self._repo_root,
            rel_paths,
            git_rev=revision,
            case_insensitive=case_insensitive,
        )

    def load_base_policy(self, base_rev: str) -> tuple[dict[str, Any] | None, str | None]:
        proof = _import_proof()
        return proof._load_approved_base_config(self._repo_root, base_rev)

    def blast_radius(self, base_ref: str, head_ref: str = "HEAD") -> int | None:
        return self.diff_line_count(base_ref, head_ref)


# ---------------------------------------------------------------------------
# Non-Git Store-Backed Reference Adapters (zero raw filesystem IO!)
# ---------------------------------------------------------------------------


def _canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _safe_key_token(raw: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in str(raw or "").strip())
    return cleaned.strip("._-") or "item"


def _compute_mapping_diffstat(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> SnapshotDiffStat:
    """Compute strictly count-only field diffstat with ZERO names, paths, or secret values."""
    all_keys = set(before.keys()) | set(after.keys())
    changed = 0
    insertions = 0
    deletions = 0
    for key in all_keys:
        in_b = key in before
        in_a = key in after
        if in_b and not in_a:
            changed += 1
            deletions += 1
        elif in_a and not in_b:
            changed += 1
            insertions += 1
        elif _canonical_json_bytes(before[key]) != _canonical_json_bytes(after[key]):
            changed += 1
            insertions += 1
            deletions += 1
    return SnapshotDiffStat(
        files_changed=changed,
        insertions=insertions,
        deletions=deletions,
        untracked_files=0,
    )


class StoreBackedSnapshotProvider:
    """Non-Git :class:`SnapshotProvider` persisted purely through :class:`ArtifactStoreProvider`.

    Stores immutable ``0o600`` ``local_private`` snapshot blobs and preserves
    secret-safe Negative Memory entries across rewind/restore operations.
    """

    def __init__(
        self,
        store: ArtifactStoreProvider,
        *,
        mount_id: str | None = None,
        viewer: ViewerContext | None = None,
        scope_id: ScopeId = SCOPE_LOCAL_PRIVATE,
    ) -> None:
        self._store = store
        caps = store.capabilities()
        self._backend_id = caps.backend_id
        self._mount_id = validate_mount_id(mount_id or getattr(store, "mount_id", None) or DEFAULT_MOUNT)
        self._scope_id = scope_id
        self._viewer = viewer or ViewerContext.local_cli()
        self._state_applier: Callable[[dict[str, Any]], None] | None = None

    def set_state_applier(self, applier: Callable[[dict[str, Any]], None]) -> None:
        self._state_applier = applier

    def _snapshot_ref(self, card_uid: str, claim_epoch: int) -> ObjRef:
        tok = _safe_key_token(card_uid)
        return ObjRef(
            backend=self._backend_id,
            mount=self._mount_id,
            logical_key=f"{NON_GIT_SNAPSHOT_PREFIX}/{tok}/epoch_{int(claim_epoch)}.json",
        )

    def _neg_mem_ref(self, card_uid: str, claim_epoch: int) -> ObjRef:
        tok = _safe_key_token(card_uid)
        return ObjRef(
            backend=self._backend_id,
            mount=self._mount_id,
            logical_key=f"{NON_GIT_NEGATIVE_MEMORY_PREFIX}/{tok}/epoch_{int(claim_epoch)}.json",
        )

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
        ep = int(claim_epoch)
        if ep < 1:
            raise ValueError(f"claim_epoch must be >= 1, got {claim_epoch!r}")
        blob_dict = dict(state_payload or {})
        blob_bytes = _canonical_json_bytes(blob_dict)
        content_sha = f"sha256:{hashlib.sha256(blob_bytes).hexdigest()}"
        created = time.time()
        snap_id = f"{_safe_key_token(card_uid)}:epoch_{ep}"
        rev_token = str(target_rev if target_rev and target_rev != "HEAD" else f"rev-{ep}")
        envelope = {
            "version": 1,
            "snapshot_id": snap_id,
            "card_uid": card_uid,
            "epic_id": epic_id,
            "card_id": card_id,
            "claim_epoch": ep,
            "revision_token": rev_token,
            "content_sha256": content_sha,
            "created_at_epoch": created,
            "state_blob": blob_dict,
        }
        ref = self._snapshot_ref(card_uid, ep)
        self._store.write_cas(
            ref,
            json.dumps(envelope, sort_keys=True, indent=2),
            expected_version=CREATE_IF_ABSENT,
            scope_id=self._scope_id,
            mode=0o600,
        )
        return SnapshotRecord(
            snapshot_id=snap_id,
            card_uid=card_uid,
            claim_epoch=ep,
            revision_token=rev_token,
            content_sha256=content_sha,
            created_at_epoch=created,
            ref_name=ref.uri,
            backend=self._backend_id,
            mount=self._mount_id,
            secret_safe_manifest={"field_count": len(blob_dict)},
        )

    def _read_envelope(self, ref: ObjRef) -> dict[str, Any] | None:
        try:
            res = self._store.read(ref, viewer=self._viewer)
        except (ArtifactNotFoundError, FileNotFoundError):
            return None
        if isinstance(res, Locked):
            raise ArtifactLockedError(
                f"Snapshot {ref.uri} is locked (scope={res.scope_id!r})",
                ref=ref,
                scope_id=res.scope_id,
                reason=res.reason,
                unlock_hint=res.unlock_hint,
            )
        if isinstance(res, Redacted):
            raise ArtifactRedactedError(
                f"Snapshot {ref.uri} is redacted (scope={res.scope_id!r})",
                ref=ref,
                scope_id=res.scope_id,
                reason=res.reason,
            )
        if not isinstance(res, Readable):
            raise StorageError(f"Snapshot {ref.uri} is not readable by current viewer")
        try:
            data = json.loads(res.as_text())
        except (ValueError, TypeError) as exc:
            raise StorageError(f"Corrupt snapshot envelope {ref.uri}: {exc}") from exc
        if not isinstance(data, dict):
            raise StorageError(f"Corrupt snapshot envelope {ref.uri}: expected JSON object")
        return data

    def resolve_snapshot(
        self,
        card_uid: str,
        *,
        claim_epoch: int | None = None,
        epic_id: str = "",
        card_id: str = "",
    ) -> SnapshotRecord | None:
        del epic_id, card_id
        if claim_epoch is not None:
            ref = self._snapshot_ref(card_uid, claim_epoch)
            env = self._read_envelope(ref)
            if env is None:
                return None
            return SnapshotRecord(
                snapshot_id=str(env["snapshot_id"]),
                card_uid=str(env["card_uid"]),
                claim_epoch=int(env["claim_epoch"]),
                revision_token=str(env["revision_token"]),
                content_sha256=str(env["content_sha256"]),
                created_at_epoch=float(env.get("created_at_epoch") or 0.0),
                ref_name=ref.uri,
                backend=self._backend_id,
                mount=self._mount_id,
                secret_safe_manifest={"field_count": len(env.get("state_blob") or {})},
            )
        prefix = f"{NON_GIT_SNAPSHOT_PREFIX}/{_safe_key_token(card_uid)}"
        entries = self._store.list_refs(prefix, viewer=self._viewer, recursive=False)
        best_env: dict[str, Any] | None = None
        best_ref: ObjRef | None = None
        for entry in entries:
            env = self._read_envelope(entry.ref)
            if env is None:
                continue
            if best_env is None or int(env.get("claim_epoch") or 0) > int(best_env.get("claim_epoch") or 0):
                best_env = env
                best_ref = entry.ref
        if best_env is None or best_ref is None:
            return None
        return SnapshotRecord(
            snapshot_id=str(best_env["snapshot_id"]),
            card_uid=str(best_env["card_uid"]),
            claim_epoch=int(best_env["claim_epoch"]),
            revision_token=str(best_env["revision_token"]),
            content_sha256=str(best_env["content_sha256"]),
            created_at_epoch=float(best_env.get("created_at_epoch") or 0.0),
            ref_name=best_ref.uri,
            backend=self._backend_id,
            mount=self._mount_id,
            secret_safe_manifest={"field_count": len(best_env.get("state_blob") or {})},
        )

    def diff_since_snapshot(
        self,
        snapshot: SnapshotRecord,
        *,
        current_state: Mapping[str, Any] | None = None,
        worktree_path: Path | str | None = None,
    ) -> SnapshotDiffStat:
        del worktree_path
        ref = self._snapshot_ref(snapshot.card_uid, snapshot.claim_epoch)
        env = self._read_envelope(ref)
        before = dict((env or {}).get("state_blob") or {})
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
        ref = self._snapshot_ref(snapshot.card_uid, snapshot.claim_epoch)
        try:
            env = self._read_envelope(ref)
        except (ArtifactLockedError, ArtifactRedactedError) as exc:
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_locked_snapshot",
                "error": str(exc),
            }
        if env is None:
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_missing_checkpoint_ref",
                "error": f"Snapshot {snapshot.snapshot_id} not found",
            }
        state_blob = dict(env.get("state_blob") or {})
        actual_sha = f"sha256:{hashlib.sha256(_canonical_json_bytes(state_blob)).hexdigest()}"
        env_sha = str(env.get("content_sha256") or "")
        if actual_sha != env_sha:
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_corrupt_snapshot",
                "error": f"Snapshot {snapshot.snapshot_id} checksum mismatch",
            }
        if snapshot.content_sha256 and str(snapshot.content_sha256) != env_sha:
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_corrupt_snapshot",
                "error": f"Snapshot {snapshot.snapshot_id} content_sha256 mismatch with caller record",
            }

        neg_mem_uri: str | None = None
        if preserve_negative_memory and negative_memory_entry is not None:
            nm_ref = self._neg_mem_ref(snapshot.card_uid, snapshot.claim_epoch)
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
            )
            neg_mem_uri = nm_ref.uri

        if self._state_applier is not None:
            self._state_applier(state_blob)

        return {
            "ok": True,
            "reset": True,
            "decision": gate_decision,
            "snapshot_id": snapshot.snapshot_id,
            "revision_token": snapshot.revision_token,
            "content_sha256": actual_sha,
            "state_blob": state_blob,
            "negative_memory_ref": neg_mem_uri,
        }


_MAX_LEDGER_CAS_RETRIES = 8


def _encode_ledger_blob(data: bytes) -> dict[str, str]:
    """Encode arbitrary raw blob bytes losslessly for JSON ledger persistence."""
    return {"content_b64": base64.b64encode(data).decode("ascii")}


def _decode_ledger_blob(entry: Any) -> bytes:
    """Decode tagged base64, tagged text, or legacy string ledger blob entries."""
    if isinstance(entry, Mapping):
        if "content_b64" in entry:
            return base64.b64decode(str(entry["content_b64"]).encode("ascii"), validate=True)
        if "content" in entry:
            return str(entry["content"]).encode("utf-8")
        raise StorageError("Corrupt ledger blob entry: missing 'content_b64' or 'content'")
    return str(entry).encode("utf-8")


class StoreBackedChangeSetProvider:
    """Non-Git :class:`ChangeSetProvider` backed by an :class:`ArtifactStoreProvider` revision ledger."""

    def __init__(
        self,
        store: ArtifactStoreProvider,
        *,
        mount_id: str | None = None,
        viewer: ViewerContext | None = None,
        scope_id: ScopeId = SCOPE_LOCAL_PRIVATE,
    ) -> None:
        self._store = store
        caps = store.capabilities()
        self._backend_id = caps.backend_id
        self._mount_id = validate_mount_id(mount_id or getattr(store, "mount_id", None) or DEFAULT_MOUNT)
        self._scope_id = scope_id
        self._viewer = viewer or ViewerContext.local_cli()
        self._ledger_ref = ObjRef(
            backend=self._backend_id,
            mount=self._mount_id,
            logical_key=NON_GIT_REVISION_LEDGER_KEY,
        )

    def _load_ledger_with_version(self) -> tuple[list[dict[str, Any]], str | None]:
        try:
            res = self._store.read(self._ledger_ref, viewer=self._viewer)
        except (ArtifactNotFoundError, FileNotFoundError):
            return [], None
        if isinstance(res, Locked):
            raise ArtifactLockedError(
                f"Revision ledger {self._ledger_ref.uri} is locked (scope={res.scope_id!r})",
                ref=self._ledger_ref,
                scope_id=res.scope_id,
                reason=res.reason,
                unlock_hint=res.unlock_hint,
            )
        if isinstance(res, Redacted):
            raise ArtifactRedactedError(
                f"Revision ledger {self._ledger_ref.uri} is redacted (scope={res.scope_id!r})",
                ref=self._ledger_ref,
                scope_id=res.scope_id,
                reason=res.reason,
            )
        if not isinstance(res, Readable):
            raise StorageError(
                f"Revision ledger {self._ledger_ref.uri} is not readable by current viewer"
            )
        try:
            raw = json.loads(res.as_text())
        except (ValueError, TypeError) as exc:
            raise StorageError(f"Corrupt revision ledger {self._ledger_ref.uri}: {exc}") from exc
        revs = raw.get("revisions") if isinstance(raw, dict) else None
        if not isinstance(revs, list):
            raise StorageError(f"Corrupt revision ledger {self._ledger_ref.uri}: missing 'revisions' list")
        return [dict(r) for r in revs if isinstance(r, Mapping)], res.version_token

    def _load_ledger(self) -> list[dict[str, Any]]:
        revs, _version = self._load_ledger_with_version()
        return revs

    def _save_ledger(self, revisions: list[dict[str, Any]], *, expected_version: str | None = None) -> None:
        eff_expected = CREATE_IF_ABSENT if expected_version is None else expected_version
        self._store.write_cas(
            self._ledger_ref,
            json.dumps({"version": 1, "revisions": revisions}, sort_keys=True, indent=2),
            expected_version=eff_expected,
            scope_id=self._scope_id,
            mode=0o600,
        )

    def record_revision(
        self,
        revision_id: str | None = None,
        *,
        parent_revision: str | None = None,
        changed_refs: Sequence[ObjRef | ScopedRefPattern | str] = (),
        blobs: Mapping[str, bytes | str] | None = None,
        line_count: int = 0,
        policy: Mapping[str, Any] | None = None,
    ) -> str:
        """Append an immutable revision entry to the store-backed revision ledger via bounded CAS retry."""
        norm_changed = [
            r.uri
            for r in normalize_owns_refs(
                changed_refs,
                default_backend=self._backend_id,
                default_mount=self._mount_id,
            )
        ]
        encoded_blobs: dict[str, dict[str, str]] = {}
        if blobs:
            for k, v in blobs.items():
                pat = parse_scoped_ref_pattern(
                    k,
                    default_backend=self._backend_id,
                    default_mount=self._mount_id,
                )
                data = v if isinstance(v, (bytes, bytearray)) else str(v).encode("utf-8")
                encoded_blobs[pat.uri] = _encode_ledger_blob(bytes(data))

        last_err: VersionConflictError | None = None
        for _attempt in range(_MAX_LEDGER_CAS_RETRIES):
            revs, current_version = self._load_ledger_with_version()
            seq = len(revs) + 1
            rev_id = str(revision_id or f"rev-{seq}").strip()
            if not rev_id or ":" in rev_id:
                raise ValueError(f"Invalid revision_id {rev_id!r} (must be non-empty and colon-free)")
            if any(r.get("revision_id") == rev_id for r in revs):
                raise ValueError(f"Revision {rev_id!r} already exists in ledger")
            parent = parent_revision if parent_revision is not None else (revs[-1]["revision_id"] if revs else None)
            # Snapshot carries forward parent blobs and overlays updated blobs.
            merged_blobs: dict[str, Any] = {}
            if parent:
                parent_rec = next((r for r in revs if r.get("revision_id") == parent), None)
                if parent_rec and isinstance(parent_rec.get("blobs"), dict):
                    merged_blobs.update(parent_rec["blobs"])
            merged_blobs.update(encoded_blobs)

            revs.append(
                {
                    "revision_id": rev_id,
                    "parent_revision": parent,
                    "seq": seq,
                    "created_at_epoch": time.time(),
                    "changed_refs": norm_changed,
                    "line_count": max(0, int(line_count)),
                    "blobs": merged_blobs,
                    "policy": dict(policy) if isinstance(policy, Mapping) else None,
                }
            )
            try:
                self._save_ledger(revs, expected_version=current_version)
                return rev_id
            except VersionConflictError as exc:
                last_err = exc
        assert last_err is not None
        raise last_err

    def _find_rev(self, rev: str) -> dict[str, Any] | None:
        revs = self._load_ledger()
        if not revs:
            return None
        if rev == "HEAD":
            return revs[-1]
        for r in revs:
            if r.get("revision_id") == rev:
                return r
        return None

    def is_available(self) -> bool:
        return bool(self._load_ledger())

    def resolve_base_revision(self, base_ref: str, head_ref: str = "HEAD") -> str:
        del head_ref
        found = self._find_rev(base_ref)
        if found is None:
            raise StorageError(f"Revision {base_ref!r} not found in store-backed ledger")
        return str(found["revision_id"])

    def _revisions_between(self, base_ref: str, head_ref: str) -> list[dict[str, Any]]:
        revs = self._load_ledger()
        by_id = {str(r["revision_id"]): r for r in revs}
        head = revs[-1] if head_ref == "HEAD" and revs else by_id.get(head_ref)
        if head is None:
            return []
        if base_ref not in by_id:
            return []
        chain: list[dict[str, Any]] = []
        cursor: dict[str, Any] | None = head
        visited: set[str] = set()
        while cursor is not None:
            cid = str(cursor["revision_id"])
            if cid == base_ref:
                chain.reverse()
                return chain
            if cid in visited:
                break
            visited.add(cid)
            chain.append(cursor)
            parent = cursor.get("parent_revision")
            cursor = by_id.get(str(parent)) if parent else None
        return []

    def changed_refs(self, base_ref: str, head_ref: str = "HEAD") -> list[ObjRef | ScopedRefPattern]:
        chain = self._revisions_between(base_ref, head_ref)
        seen: set[tuple[str, str, str]] = set()
        out: list[ObjRef | ScopedRefPattern] = []
        for rev in chain:
            for uri in rev.get("changed_refs") or []:
                pat = parse_scoped_ref_pattern(str(uri))
                ref = _coerce_ref_or_pattern(pat.backend, pat.mount, pat.pattern)
                key = (ref.backend, ref.mount, ref.logical_key)
                if key not in seen:
                    seen.add(key)
                    out.append(ref)
        out.sort(key=lambda r: (r.backend, r.mount, r.logical_key))
        return out

    def diff_line_count(self, base_ref: str | None, head_ref: str = "HEAD") -> int | None:
        if base_ref is None:
            rec = self._find_rev(head_ref)
            return int(rec.get("line_count") or 0) if rec is not None else None
        chain = self._revisions_between(base_ref, head_ref)
        if not chain and base_ref != head_ref:
            base_rec = self._find_rev(base_ref)
            head_rec = self._find_rev(head_ref)
            if base_rec is None or head_rec is None:
                return None
            if base_rec["revision_id"] == head_rec["revision_id"]:
                return 0
            return None
        return sum(int(r.get("line_count") or 0) for r in chain)

    def read_blob(self, revision: str, ref: ObjRef | ScopedRefPattern) -> bytes | None:
        rec = self._find_rev(revision)
        if rec is None:
            return None
        blobs = rec.get("blobs") or {}
        if ref.uri in blobs:
            return _decode_ledger_blob(blobs[ref.uri])
        return None

    def is_ancestor(self, ancestor_rev: str, descendant_rev: str) -> bool:
        revs = self._load_ledger()
        by_id = {str(r["revision_id"]): r for r in revs}
        anc = by_id.get(ancestor_rev)
        desc = revs[-1] if descendant_rev == "HEAD" and revs else by_id.get(descendant_rev)
        if anc is None or desc is None:
            return False
        target_id = str(anc["revision_id"])
        cursor: dict[str, Any] | None = desc
        visited: set[str] = set()
        while cursor is not None:
            cid = str(cursor["revision_id"])
            if cid == target_id:
                return True
            if cid in visited:
                return False
            visited.add(cid)
            parent = cursor.get("parent_revision")
            cursor = by_id.get(str(parent)) if parent else None
        return False

    def compute_owned_digest(
        self,
        owns_refs: Sequence[ObjRef | ScopedRefPattern | str],
        *,
        revision: str | None = None,
        case_insensitive: bool = False,
    ) -> str | None:
        norm_owns = normalize_owns_refs(
            owns_refs,
            default_backend=self._backend_id,
            default_mount=self._mount_id,
        )
        if not norm_owns:
            return "sha256:empty"
        target_rev = revision if revision is not None else "HEAD"
        rec = self._find_rev(target_rev)
        if rec is None:
            return None
        blobs = rec.get("blobs") or {}
        matched: list[tuple[str, bytes]] = []
        for uri in sorted(blobs.keys()):
            pat_entry = parse_scoped_ref_pattern(uri)
            ref = _coerce_ref_or_pattern(pat_entry.backend, pat_entry.mount, pat_entry.pattern)
            if any(pattern_matches_ref(ref, pat, case_insensitive=case_insensitive) for pat in norm_owns):
                matched.append((ref.logical_key, _decode_ledger_blob(blobs[uri])))
        if not matched:
            return "sha256:empty"
        h = hashlib.sha256()
        for rel, data in sorted(matched, key=lambda item: item[0]):
            h.update(rel.encode("utf-8"))
            h.update(b"\x00")
            h.update(data)
            h.update(b"\x00")
        return f"sha256:{h.hexdigest()}"

    def load_base_policy(self, base_rev: str) -> tuple[dict[str, Any] | None, str | None]:
        rec = self._find_rev(base_rev)
        if rec is None or not isinstance(rec.get("policy"), dict):
            return None, None
        return dict(rec["policy"]), f"revision:{rec['revision_id']}:policy"

    def blast_radius(self, base_ref: str, head_ref: str = "HEAD") -> int | None:
        return self.diff_line_count(base_ref, head_ref)


# ---------------------------------------------------------------------------
# Workspace Capability Helper
# ---------------------------------------------------------------------------


def resolve_lease_provider(
    repo_root: Path | str,
    *,
    provider_id: str | None = None,
    config: Mapping[str, Any] | None = None,
) -> LeaseProvider:
    """Resolve the active :class:`LeaseProvider`, invoking plugin hooks only when enabled.

    Default ``git_plain`` repositories never import ``cns_extensions`` or scan
    ``importlib.metadata.entry_points()``.
    """
    root = Path(repo_root).expanduser().resolve()
    ext_cfg = config.get("extensions") if isinstance(config, Mapping) else None
    ext_enabled = bool(isinstance(ext_cfg, Mapping) and ext_cfg.get("enabled") is True)
    clean_pid = str(provider_id or "").strip()
    if ext_enabled and (clean_pid not in ("", "git_plain") or (isinstance(ext_cfg, Mapping) and ext_cfg.get("lease_plugins"))):
        try:
            if __package__:
                from . import cns_extensions as _ext_mod
            else:
                import cns_extensions as _ext_mod  # type: ignore[no-redef]
            accepted, _rejections = _ext_mod.invoke_lease_provider_hooks(
                context={"repo_root": str(root), "provider_id": clean_pid},
                repo_root=root,
            )
            if clean_pid and clean_pid in accepted:
                entry = accepted[clean_pid]
                prov = entry.get("provider")
                factory = entry.get("factory")
                if callable(factory):
                    try:
                        return factory(repo_root=root, config=dict(config or {}))
                    except TypeError:
                        return factory(dict(config or {}))
                if prov is not None:
                    return prov
            elif clean_pid and clean_pid not in ("", "git_plain"):
                raise LeaseError(f"Lease provider plugin {clean_pid!r} is not registered or failed validation")
        except ImportError as exc:
            raise LeaseError(f"extensions.lease_plugins requires cns_extensions: {exc}") from exc
    return GitPlainLeaseProvider(root)


def default_workspace_capabilities(supports_worktrees: bool) -> WorkspaceCapabilities:
    """Construct a :class:`WorkspaceCapabilities` descriptor for Git vs non-Git mounts."""
    flag = bool(supports_worktrees)
    return WorkspaceCapabilities(
        supports_worktrees=flag,
        supports_branches=flag,
        supports_signed_commits=flag,
    )


__all__ = [
    "AuthoritativeClock",
    "ChangeSetProvider",
    "ChangeSetRecord",
    "DEFAULT_LEASE_TTL_S",
    "FenceVerdict",
    "GitChangeSetProvider",
    "GitPlainLeaseProvider",
    "GitSnapshotProvider",
    "LeaseCapabilities",
    "LeaseConflictError",
    "LeaseError",
    "LeaseFencingError",
    "LeasePermissionError",
    "LeaseProvider",
    "LeaseRecord",
    "LeaseStatus",
    "LockGranularity",
    "LockKind",
    "LockOrderViolationError",
    "MULTI_MOUNT_LEASE_GATE_DECISIONS",
    "MutexHandle",
    "MutexScope",
    "NON_GIT_NEGATIVE_MEMORY_PREFIX",
    "NON_GIT_REVISION_LEDGER_KEY",
    "NON_GIT_SNAPSHOT_PREFIX",
    "RemoteGitCasLeaseAdapter",
    "ScopedRefPattern",
    "SnapshotDiffStat",
    "SnapshotProvider",
    "SnapshotRecord",
    "StoreBackedChangeSetProvider",
    "StoreBackedSnapshotProvider",
    "VALID_AUTHORITATIVE_CLOCKS",
    "VALID_LEASE_STATUSES",
    "VALID_LOCK_GRANULARITIES",
    "VALID_LOCK_KINDS",
    "VALID_MUTEX_SCOPES",
    "WorkspaceCapabilities",
    "acquire_multi_mount_mutexes",
    "classify_lock_kind",
    "default_workspace_capabilities",
    "evaluate_doctor_stale_lock_dispatch",
    "evaluate_multi_mount_lease_gate",
    "normalize_owns_refs",
    "overlapping_refs",
    "parse_scoped_ref_pattern",
    "pattern_matches_ref",
    "refs_overlap",
    "resolve_lease_provider",
    "scoped_paths_overlap",
    "validate_ref_pattern",
]
