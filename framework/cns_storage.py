"""Storage-Agnostic Multi-Backend SwarmCNS Substrate SPI Core.

Pure Python standard-library module defining the foundational contracts for
SwarmCNS storage providers without imposing import-time overhead on the
default ``git_plain`` path (zero ``sqlite3``, ``importlib.metadata``, or
third-party imports).

Provides:
  1. Canonical :class:`ObjRef` URI addressing (``cns://<backend>/<mount>/<logical_key>``)
     with strict key validation and traversal rejection.
  2. Multi-scope :data:`ScopeId` validation, fail-closed normalization to
     ``"local_private"``, and :class:`ScopeLattice` partial-order evaluation.
  3. Tamper-evident :class:`ViewerContext` with deterministic
     ``viewer_clearance_hash``, static-export clamping, and non-widening
     intersection helpers.
  4. Typed 3-state :data:`ReadResult` (:class:`Readable` | :class:`Redacted` |
     :class:`Locked`), fail-closed :func:`unwrap_readable`, and explicit CAS
     sentinels (:data:`CREATE_IF_ABSENT`, :data:`UNCONDITIONAL`).
  5. :class:`StoreCapabilities` and runtime-checkable
     :class:`ArtifactStoreProvider` protocol (no generic ``delete``/``unlink``;
     only reversible bucket transitions and human-gated ``purge_trashed_only``).
  6. :class:`StoreRegistry` for mount management, ``git_plain`` fast-path
     dispatch, and bidirectional ``Path <-> ObjRef`` mapping with ``_cns`` /
     legacy ``_eos`` dual-read support and ``None`` on non-POSIX backends.
"""

from __future__ import annotations

import contextlib
import contextvars
from dataclasses import dataclass, field
import copy
import functools
import os
import hashlib
from pathlib import Path
import re
import stat
import threading
from typing import (
    AbstractSet,
    Any,
    Callable,
    Iterable,
    Iterator,
    Literal,
    Mapping,
    Protocol,
    Sequence,
    Union,
    runtime_checkable,
)


CNS_URI_SCHEME: str = "cns"
DEFAULT_BACKEND: str = "git_plain"
DEFAULT_MOUNT: str = "default"
DEFAULT_MAX_ARTIFACT_BYTES: int = 16 * 1024 * 1024

SCOPE_PUBLIC: str = "public"
SCOPE_REPO_PRIVATE: str = "repo_private"
SCOPE_LOCAL_PRIVATE: str = "local_private"
CORE_SCOPE_TIERS: tuple[str, ...] = (
    SCOPE_PUBLIC,
    SCOPE_REPO_PRIVATE,
    SCOPE_LOCAL_PRIVATE,
)

ScopeId = str

_BACKEND_OR_MOUNT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_LOGICAL_KEY_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_SCOPE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,63}$")
_SCOPE_NAMESPACE_PREFIXES: tuple[str, ...] = ("mount:", "tenant:", "stream:")

PURGE_ALLOWED_GATE_VERDICT: str = "allow_human_permanent_purge"


class StorageError(RuntimeError):
    """Base exception for SwarmCNS substrate storage operations."""


class InvalidObjRefError(StorageError, ValueError):
    """Raised when an ObjRef URI, backend, mount, or logical_key is invalid."""


class PathEscapeError(StorageError, ValueError):
    """Raised when a path or symlink escapes the confined repository or mount root."""


class ArtifactNotFoundError(StorageError, FileNotFoundError):
    """Raised when a referenced artifact does not exist."""


class ArtifactLockedError(StorageError, PermissionError):
    """Raised when unwrapping a Locked ReadResult or reading an uncleared locked artifact."""

    def __init__(
        self,
        message: str,
        *,
        ref: ObjRef | None = None,
        scope_id: ScopeId | None = None,
        reason: str = "",
        unlock_hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.ref = ref
        self.scope_id = scope_id
        self.reason = reason
        self.unlock_hint = unlock_hint


class ArtifactRedactedError(StorageError, PermissionError):
    """Raised when unwrapping a Redacted ReadResult without sufficient clearance."""

    def __init__(
        self,
        message: str,
        *,
        ref: ObjRef | None = None,
        scope_id: ScopeId | None = None,
        reason: str = "",
        summary_meta: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.ref = ref
        self.scope_id = scope_id
        self.reason = reason
        self.summary_meta: Mapping[str, Any] = dict(summary_meta or {})


class VersionConflictError(StorageError):
    """Raised on compare-and-swap version token mismatch."""


class UnsupportedCapabilityError(StorageError, NotImplementedError):
    """Raised when a caller requests an operation unsupported by the mount's backend."""


class ScopeViolationError(StorageError, PermissionError, ValueError):
    """Raised on invalid scope IDs, clearance violations, or non-downward references."""


class MountNotFoundError(StorageError, LookupError):
    """Raised when a target mount_id or matching backend is not registered."""


class _CasSentinel:
    """Typed sentinel for write_cas expected_version preconditions."""

    __slots__ = ("name",)

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _CasSentinel) and self.name == other.name

    def __hash__(self) -> int:
        return hash((_CasSentinel, self.name))


CREATE_IF_ABSENT = _CasSentinel("CREATE_IF_ABSENT")
UNCONDITIONAL = _CasSentinel("UNCONDITIONAL")
ExpectedVersion = Union[str, _CasSentinel]


def validate_backend_id(backend: Any) -> str:
    """Validate canonical backend identifier (``^[a-z0-9][a-z0-9._-]{0,63}$``)."""
    if not isinstance(backend, str) or ".." in backend or not _BACKEND_OR_MOUNT_RE.fullmatch(backend):
        raise InvalidObjRefError(f"Invalid backend identifier {backend!r}")
    return backend


def validate_mount_id(mount: Any) -> str:
    """Validate canonical mount identifier (``^[a-z0-9][a-z0-9._-]{0,63}$``)."""
    if not isinstance(mount, str) or ".." in mount or not _BACKEND_OR_MOUNT_RE.fullmatch(mount):
        raise InvalidObjRefError(f"Invalid mount identifier {mount!r}")
    return mount


def validate_logical_key(logical_key: Any) -> str:
    """Validate normalized POSIX/entity logical key, rejecting traversal and unsafe characters."""
    if not isinstance(logical_key, str) or not logical_key:
        raise InvalidObjRefError(f"Invalid logical_key {logical_key!r}: must be a non-empty string")
    if "\x00" in logical_key or "\\" in logical_key or ".." in logical_key:
        raise InvalidObjRefError(f"Unsafe logical_key {logical_key!r}: forbidden sequence")
    if any(ch.isspace() for ch in logical_key):
        raise InvalidObjRefError(f"Invalid logical_key {logical_key!r}: whitespace is forbidden")
    if logical_key.startswith("/") or logical_key.endswith("/"):
        raise InvalidObjRefError(f"Invalid logical_key {logical_key!r}: leading/trailing '/' is forbidden")
    if not _LOGICAL_KEY_RE.fullmatch(logical_key):
        raise InvalidObjRefError(f"Invalid logical_key {logical_key!r}: illegal characters")
    segments = logical_key.split("/")
    for seg in segments:
        if seg in ("", ".", ".."):
            raise InvalidObjRefError(f"Invalid logical_key {logical_key!r}: empty or relative segment")
    return logical_key


@dataclass(frozen=True)
class ObjRef:
    """Canonical storage reference addressed as ``cns://<backend>/<mount>/<logical_key>``."""

    backend: str
    mount: str
    logical_key: str

    def __post_init__(self) -> None:
        validate_backend_id(self.backend)
        validate_mount_id(self.mount)
        validate_logical_key(self.logical_key)

    @property
    def uri(self) -> str:
        return f"{CNS_URI_SCHEME}://{self.backend}/{self.mount}/{self.logical_key}"

    def to_uri(self) -> str:
        return self.uri

    @classmethod
    def from_uri(cls, uri: str) -> ObjRef:
        if not isinstance(uri, str):
            raise InvalidObjRefError(f"Expected URI string, got {type(uri).__name__}")
        prefix = f"{CNS_URI_SCHEME}://"
        if not uri.startswith(prefix):
            raise InvalidObjRefError(f"ObjRef URI must start with {prefix!r}, got {uri!r}")
        remainder = uri[len(prefix) :]
        parts = remainder.split("/", 2)
        if len(parts) != 3 or not parts[0] or not parts[1] or not parts[2]:
            raise InvalidObjRefError(f"Malformed ObjRef URI {uri!r}; expected cns://<backend>/<mount>/<logical_key>")
        return cls(backend=parts[0], mount=parts[1], logical_key=parts[2])

    @classmethod
    def local(
        cls,
        logical_key: str,
        *,
        backend: str = DEFAULT_BACKEND,
        mount: str = DEFAULT_MOUNT,
    ) -> ObjRef:
        return cls(backend=backend, mount=mount, logical_key=logical_key)

    def with_mount(self, mount: str, *, backend: str | None = None) -> ObjRef:
        return ObjRef(
            backend=self.backend if backend is None else backend,
            mount=mount,
            logical_key=self.logical_key,
        )

    def with_logical_key(self, logical_key: str) -> ObjRef:
        return ObjRef(backend=self.backend, mount=self.mount, logical_key=logical_key)

    def __str__(self) -> str:
        return self.uri


def to_uri(ref: ObjRef) -> str:
    """Serialize an :class:`ObjRef` to its canonical ``cns://`` URI string."""
    if not isinstance(ref, ObjRef):
        raise InvalidObjRefError(f"Expected ObjRef, got {type(ref).__name__}")
    return ref.uri


def from_uri(uri: str) -> ObjRef:
    """Parse a canonical ``cns://<backend>/<mount>/<logical_key>`` URI into :class:`ObjRef`."""
    return ObjRef.from_uri(uri)


def parse_obj_ref(
    value: ObjRef | str,
    *,
    default_backend: str = DEFAULT_BACKEND,
    default_mount: str = DEFAULT_MOUNT,
) -> ObjRef:
    """Parse an :class:`ObjRef`, ``cns://`` URI, or normalized logical key into :class:`ObjRef`."""
    if isinstance(value, ObjRef):
        return value
    if not isinstance(value, str) or not value:
        raise InvalidObjRefError(f"Invalid ObjRef input {value!r}")
    if "://" in value:
        return ObjRef.from_uri(value)
    return ObjRef(backend=default_backend, mount=default_mount, logical_key=value)


def is_valid_scope_id(value: Any) -> bool:
    """Return True iff ``value`` is a canonical ASCII ScopeId."""
    if not isinstance(value, str) or not value:
        return False
    if ".." in value or not _SCOPE_ID_RE.fullmatch(value):
        return False
    if value in CORE_SCOPE_TIERS:
        return True
    for prefix in _SCOPE_NAMESPACE_PREFIXES:
        if value.startswith(prefix):
            suffix = value[len(prefix) :]
            return bool(suffix) and suffix[0].isalnum()
    return False


def validate_scope_id(value: Any) -> ScopeId:
    """Strictly validate a canonical ScopeId, raising :class:`ScopeViolationError` otherwise."""
    if not is_valid_scope_id(value):
        raise ScopeViolationError(
            f"Invalid or unknown ScopeId {value!r}; expected one of "
            "'public', 'repo_private', 'local_private', 'mount:<id>', 'tenant:<id>', 'stream:<id>'"
        )
    return value


def normalize_scope_id(value: Any) -> ScopeId:
    """Normalize ``value`` into a valid :data:`ScopeId`, failing closed to ``'local_private'``."""
    if is_valid_scope_id(value):
        return value
    return SCOPE_LOCAL_PRIVATE


class ScopeLattice:
    """Pure single-owner partial order ``(ScopeId, <=)`` for scope admissibility and LUB joins.

    Default ordering:
      ``public < repo_private < local_private``

    Namespaced scopes (``mount:<id>``, ``tenant:<id>``, ``stream:<id>``) are
    incomparable with each other and with core tiers unless explicitly linked
    by ``extra_edges`` (``(lower, upper)`` pairs) or ``policy``.
    """

    def __init__(
        self,
        extra_edges: Sequence[tuple[ScopeId, ScopeId]] = (),
        *,
        policy: Mapping[ScopeId, Sequence[ScopeId]] | None = None,
    ) -> None:
        raw_edges: list[tuple[ScopeId, ScopeId]] = [
            (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE),
            (SCOPE_REPO_PRIVATE, SCOPE_LOCAL_PRIVATE),
        ]
        nodes: set[ScopeId] = set(CORE_SCOPE_TIERS)
        for lo, hi in extra_edges:
            lo_v = validate_scope_id(lo)
            hi_v = validate_scope_id(hi)
            nodes.add(lo_v)
            nodes.add(hi_v)
            if lo_v != hi_v:
                raw_edges.append((lo_v, hi_v))
        if policy:
            for hi, lowers in policy.items():
                hi_v = validate_scope_id(hi)
                nodes.add(hi_v)
                for lo in lowers:
                    lo_v = validate_scope_id(lo)
                    nodes.add(lo_v)
                    if lo_v != hi_v:
                        raw_edges.append((lo_v, hi_v))

        # Transitive closure over known nodes.
        reach: dict[ScopeId, set[ScopeId]] = {n: {n} for n in nodes}
        for lo, hi in raw_edges:
            reach[lo].add(hi)

        changed = True
        while changed:
            changed = False
            for src in nodes:
                current = set(reach[src])
                for mid in list(current):
                    current |= reach[mid]
                if len(current) > len(reach[src]):
                    reach[src] = current
                    changed = True

        # Verify antisymmetry (acyclic partial order).
        for a in nodes:
            for b in reach[a]:
                if a != b and a in reach.get(b, ()):
                    raise ScopeViolationError(f"Cyclic ScopeLattice policy involving {a!r} and {b!r}")

        self._nodes: frozenset[ScopeId] = frozenset(nodes)
        self._upper_map: dict[ScopeId, frozenset[ScopeId]] = {
            k: frozenset(v) for k, v in reach.items()
        }

    def leq(self, a: ScopeId, b: ScopeId) -> bool:
        """Return True iff ``a <= b`` in the partial order."""
        a_v = validate_scope_id(a)
        b_v = validate_scope_id(b)
        if a_v == b_v:
            return True
        return b_v in self._upper_map.get(a_v, frozenset())

    def lt(self, a: ScopeId, b: ScopeId) -> bool:
        """Return True iff ``a < b`` strictly in the partial order."""
        return a != b and self.leq(a, b)

    def comparable(self, a: ScopeId, b: ScopeId) -> bool:
        """Return True iff ``a <= b`` or ``b <= a``."""
        return self.leq(a, b) or self.leq(b, a)

    def allows_downward_ref(self, source_scope: ScopeId, target_scope: ScopeId) -> bool:
        """PRIV-06 lattice rule: ``source_scope`` may reference ``target_scope`` iff ``target_scope <= source_scope``."""
        return self.leq(target_scope, source_scope)

    def least_upper_bound(self, *scopes: ScopeId) -> ScopeId | None:
        """Return unique least upper bound of ``scopes`` or ``None`` if incomparable."""
        if not scopes:
            return None
        validated = tuple(dict.fromkeys(validate_scope_id(s) for s in scopes))
        if len(validated) == 1:
            return validated[0]
        universe = set(self._nodes) | set(validated)
        upper_bounds = [u for u in universe if all(self.leq(s, u) for s in validated)]
        if not upper_bounds:
            return None
        minimal = [
            m
            for m in upper_bounds
            if not any(other != m and self.leq(other, m) for other in upper_bounds)
        ]
        if len(minimal) == 1:
            return minimal[0]
        return None


DEFAULT_SCOPE_LATTICE = ScopeLattice()

MULTI_SCOPE_VISIBILITY_TIERS: tuple[str, ...] = (
    "public",
    "repo_private",
    "local_private",
    "isolated_mount",
)
MULTI_SCOPE_VISIBILITY_RELATIONS: tuple[str, ...] = (
    "downward_or_eq",
    "incomparable_or_upward",
)
MULTI_SCOPE_VISIBILITY_OPS: tuple[str, ...] = (
    "read",
    "bm25",
    "hebbian",
    "cross_ref",
    "export",
)
MULTI_SCOPE_VISIBILITY_VERDICTS: tuple[str, ...] = (
    "allow",
    "deny_invisible_locked",
    "deny_static_export_nonpublic",
    "deny_cross_scope_incomparable",
    "deny_upward_priv06_ref",
)


def evaluate_multi_scope_visibility_gate(
    scope_tier: str,
    viewer_cleared: bool,
    target_relation: str,
    op: str,
    bridge_grant: bool,
) -> str:
    """Pure 160-state finite-domain gate for multi-scope visibility & PRIV-06 lattice admissibility.

    Domain: ``scope_tier`` (4) x ``viewer_cleared`` (2) x ``target_relation`` (2)
    x ``op`` (5) x ``bridge_grant`` (2) = 160 states, exported directly to
    ``formal/lean/CnsFormal/MultiScopeVisibilityMatrix.lean``.

    Safety invariants enforced across all 160 states:
      1. Static/public export on any non-public tier ALWAYS returns
         ``"deny_static_export_nonpublic"``.
      2. Invisible/uncleared scopes (``viewer_cleared=False``) NEVER allow
         read, BM25 query, Hebbian reinforcement, cross-ref, or export.
      3. Incomparable or upward ``hebbian`` operations ALWAYS deny when cleared
         (``"deny_cross_scope_incomparable"``), even with ``bridge_grant=True``
         — zero cross-scope Hebbian bleed.
      4. Incomparable or upward ``cross_ref`` operations ALWAYS deny when cleared
         (``"deny_upward_priv06_ref"``), enforcing strict downward ``PRIV-06``
         lattice admissibility.
      5. Incomparable or upward ``bm25`` queries without an explicit
         ``bridge_grant`` deny with ``"deny_cross_scope_incomparable"`` across
         all scope tiers.
    """
    if scope_tier not in MULTI_SCOPE_VISIBILITY_TIERS:
        raise ScopeViolationError(
            f"Invalid scope_tier {scope_tier!r}; expected one of {', '.join(MULTI_SCOPE_VISIBILITY_TIERS)}"
        )
    if target_relation not in MULTI_SCOPE_VISIBILITY_RELATIONS:
        raise ScopeViolationError(
            f"Invalid target_relation {target_relation!r}; expected one of {', '.join(MULTI_SCOPE_VISIBILITY_RELATIONS)}"
        )
    if op not in MULTI_SCOPE_VISIBILITY_OPS:
        raise ScopeViolationError(
            f"Invalid op {op!r}; expected one of {', '.join(MULTI_SCOPE_VISIBILITY_OPS)}"
        )

    cleared = bool(viewer_cleared)
    granted = bool(bridge_grant)

    if op == "export" and scope_tier != "public":
        return "deny_static_export_nonpublic"
    if not cleared:
        return "deny_invisible_locked"
    if target_relation == "incomparable_or_upward":
        if op == "hebbian":
            return "deny_cross_scope_incomparable"
        if op == "cross_ref":
            return "deny_upward_priv06_ref"
        if op == "bm25" and not granted:
            return "deny_cross_scope_incomparable"
    return "allow"


def compute_viewer_clearance_hash(visible: Iterable[ScopeId], is_static_export: bool) -> str:
    """Compute the deterministic 16-hex-char clearance digest for cache and ETag partitioning."""
    normalized_sorted = sorted(validate_scope_id(s) for s in frozenset(visible))
    payload = "|".join(normalized_sorted) + f"|static={int(bool(is_static_export))}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class ViewerContext:
    """Immutable caller scope clearance used to gate reads, caches, recall shards, and exports."""

    viewer_id: str
    visible: frozenset[ScopeId]
    is_static_export: bool = False
    multi_user: bool = False
    viewer_clearance_hash: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.viewer_id, str) or not self.viewer_id.strip():
            raise ScopeViolationError("ViewerContext.viewer_id must be a non-empty string")
        clean_id = self.viewer_id.strip()
        object.__setattr__(self, "viewer_id", clean_id)

        raw_visible = frozenset(validate_scope_id(s) for s in self.visible)
        static_flag = bool(self.is_static_export)
        object.__setattr__(self, "is_static_export", static_flag)
        object.__setattr__(self, "multi_user", bool(self.multi_user))

        if static_flag:
            clamped = raw_visible & frozenset({SCOPE_PUBLIC})
        else:
            clamped = raw_visible
        object.__setattr__(self, "visible", clamped)

        expected_hash = compute_viewer_clearance_hash(clamped, static_flag)
        if not self.viewer_clearance_hash:
            object.__setattr__(self, "viewer_clearance_hash", expected_hash)
        elif self.viewer_clearance_hash != expected_hash:
            raise ScopeViolationError(
                f"ViewerContext viewer_clearance_hash mismatch: expected {expected_hash!r}, got {self.viewer_clearance_hash!r}"
            )

    @classmethod
    def create(
        cls,
        viewer_id: str = "local",
        *,
        visible: Iterable[ScopeId] | None = None,
        is_static_export: bool = False,
        multi_user: bool = False,
    ) -> ViewerContext:
        """Create a validated :class:`ViewerContext` (defaults fail closed to ``{'public'}``)."""
        if is_static_export:
            base = frozenset({SCOPE_PUBLIC}) if visible is None else (frozenset(visible) & frozenset({SCOPE_PUBLIC}))
        elif visible is None:
            base = frozenset({SCOPE_PUBLIC})
        else:
            base = frozenset(visible)
        return cls(
            viewer_id=viewer_id,
            visible=base,
            is_static_export=is_static_export,
            multi_user=multi_user,
        )

    @classmethod
    def public_only(cls, viewer_id: str = "public", *, multi_user: bool = False) -> ViewerContext:
        return cls(
            viewer_id=viewer_id,
            visible=frozenset({SCOPE_PUBLIC}),
            is_static_export=False,
            multi_user=multi_user,
        )

    @classmethod
    def for_static_export(cls, viewer_id: str = "static_export") -> ViewerContext:
        return cls(
            viewer_id=viewer_id,
            visible=frozenset({SCOPE_PUBLIC}),
            is_static_export=True,
            multi_user=False,
        )

    @classmethod
    def local_cli(cls, viewer_id: str = "local_cli", *, multi_user: bool = False) -> ViewerContext:
        return cls(
            viewer_id=viewer_id,
            visible=frozenset(CORE_SCOPE_TIERS),
            is_static_export=False,
            multi_user=multi_user,
        )

    @classmethod
    def from_exclude_private(
        cls,
        exclude_private: bool,
        *,
        is_static_export: bool = False,
        multi_user: bool = False,
        viewer_id: str = "local",
    ) -> ViewerContext:
        if is_static_export or exclude_private:
            scopes = frozenset({SCOPE_PUBLIC})
        else:
            scopes = frozenset(CORE_SCOPE_TIERS)
        return cls(
            viewer_id=viewer_id,
            visible=scopes,
            is_static_export=is_static_export,
            multi_user=multi_user,
        )

    def restrict(
        self,
        requested: Iterable[ScopeId] | None = None,
        *,
        is_static_export: bool | None = None,
        multi_user: bool | None = None,
    ) -> ViewerContext:
        """Return a narrowed :class:`ViewerContext` via intersection; never widens clearance."""
        next_static = self.is_static_export or bool(is_static_export)
        next_multi = self.multi_user or bool(multi_user)
        if requested is None:
            next_visible = self.visible
        else:
            req_set = frozenset(validate_scope_id(s) for s in requested)
            next_visible = self.visible & req_set
        if next_static:
            next_visible = next_visible & frozenset({SCOPE_PUBLIC})
        return ViewerContext(
            viewer_id=self.viewer_id,
            visible=next_visible,
            is_static_export=next_static,
            multi_user=next_multi,
        )

    def intersect_scopes(self, *scope_sets: Iterable[ScopeId]) -> ViewerContext:
        """Intersect ``self.visible`` with one or more scope collections without ever widening."""
        current = self.visible
        for scope_set in scope_sets:
            validated = frozenset(validate_scope_id(s) for s in scope_set)
            current = current & validated
        return ViewerContext(
            viewer_id=self.viewer_id,
            visible=current,
            is_static_export=self.is_static_export,
            multi_user=self.multi_user,
        )

    def can_see(self, scope_id: Any) -> bool:
        """Return True iff ``scope_id`` is a valid canonical ScopeId present in ``self.visible``."""
        return is_valid_scope_id(scope_id) and scope_id in self.visible


@dataclass(frozen=True)
class ArtifactMeta:
    """Metadata descriptor for a stored SwarmCNS artifact."""

    ref: ObjRef
    scope_id: ScopeId
    size_bytes: int = 0
    version_token: str = ""
    content_hash: str = ""
    updated_epoch: float = 0.0
    media_type: str = "text/markdown"
    is_binary: bool = False
    bucket: str = "active"
    legacy_path: Path | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        validate_scope_id(self.scope_id)


@dataclass(frozen=True)
class ArtifactEntry:
    """Directory/prefix listing entry returned by ``ArtifactStoreProvider.list_refs()``."""

    ref: ObjRef
    scope_id: ScopeId
    version_token: str = ""
    content_hash: str = ""
    size_bytes: int = 0
    updated_epoch: float = 0.0
    bucket: str = "active"
    is_binary: bool = False
    legacy_path: Path | None = None
    meta: ArtifactMeta | None = None

    def __post_init__(self) -> None:
        validate_scope_id(self.scope_id)


@dataclass(frozen=True)
class WriteResult:
    """Result returned by ``write_cas()``, ``transition_bucket()``, and ``write_blob()``."""

    ref: ObjRef
    version_token: str
    content_hash: str
    scope_id: ScopeId
    size_bytes: int = 0
    created: bool = False
    previous_version_token: str | None = None
    local_path: Path | None = None

    def __post_init__(self) -> None:
        validate_scope_id(self.scope_id)


@dataclass(frozen=True)
class AppendResult:
    """Result returned by ``append_record()``."""

    ref: ObjRef
    scope_id: ScopeId
    seq: int = 0
    version_token: str = ""
    content_hash: str = ""
    idempotency_key: str | None = None
    deduplicated: bool = False

    def __post_init__(self) -> None:
        validate_scope_id(self.scope_id)


@dataclass(frozen=True)
class Readable:
    """Typed ReadResult variant representing a cleared, readable artifact."""

    ref: ObjRef
    content: bytes | str
    meta: ArtifactMeta
    version_token: str
    content_hash: str
    scope_id: ScopeId
    encoding: str = "utf-8"
    legacy_path: Path | None = None

    def __post_init__(self) -> None:
        validate_scope_id(self.scope_id)

    @property
    def read_state(self) -> Literal["readable"]:
        return "readable"

    def as_text(self) -> str:
        if isinstance(self.content, str):
            return self.content
        return self.content.decode(self.encoding, errors="strict")

    def as_bytes(self) -> bytes:
        if isinstance(self.content, bytes):
            return self.content
        return self.content.encode(self.encoding)


@dataclass(frozen=True)
class Redacted:
    """Typed ReadResult variant representing a scope-redacted artifact summary."""

    ref: ObjRef
    scope_id: ScopeId
    summary_meta: Mapping[str, Any]
    reason: str

    def __post_init__(self) -> None:
        validate_scope_id(self.scope_id)

    @property
    def read_state(self) -> Literal["redacted"]:
        return "redacted"


@dataclass(frozen=True)
class Locked:
    """Typed ReadResult variant representing an uncleared or locked artifact."""

    ref: ObjRef
    scope_id: ScopeId
    reason: str
    unlock_hint: str | None = None

    def __post_init__(self) -> None:
        validate_scope_id(self.scope_id)

    @property
    def read_state(self) -> Literal["locked"]:
        return "locked"


ReadResult = Union[Readable, Redacted, Locked]
StatResult = Union[ArtifactMeta, Redacted, Locked, None]


def unwrap_readable(res: ReadResult) -> Readable:
    """Fail-closed extractor for :data:`ReadResult`.

    Returns ``res`` when it is :class:`Readable`; raises :class:`ArtifactLockedError`
    on :class:`Locked` and :class:`ArtifactRedactedError` on :class:`Redacted`.
    Never coerces non-readable results to ``""``.
    """
    if isinstance(res, Readable):
        return res
    if isinstance(res, Locked):
        raise ArtifactLockedError(
            f"Artifact {res.ref.uri} is locked (scope={res.scope_id}): {res.reason}",
            ref=res.ref,
            scope_id=res.scope_id,
            reason=res.reason,
            unlock_hint=res.unlock_hint,
        )
    if isinstance(res, Redacted):
        raise ArtifactRedactedError(
            f"Artifact {res.ref.uri} is redacted (scope={res.scope_id}): {res.reason}",
            ref=res.ref,
            scope_id=res.scope_id,
            reason=res.reason,
            summary_meta=res.summary_meta,
        )
    raise StorageError(f"Unexpected ReadResult type: {type(res).__name__}")


def validate_purge_trashed_only(
    *,
    actor: str,
    reason: str,
    gate_verdict: str,
) -> None:
    """Enforce the human-only trash purge gate verdict before permanent purge."""
    if gate_verdict != PURGE_ALLOWED_GATE_VERDICT:
        raise ScopeViolationError(
            f"Permanent purge denied by archive/trash gate (verdict={gate_verdict!r})"
        )
    if not isinstance(actor, str) or not actor.strip():
        raise ScopeViolationError("Permanent purge requires a non-empty human actor")
    if not isinstance(reason, str) or not reason.strip():
        raise ScopeViolationError("Permanent purge requires a non-empty reason")


@dataclass(frozen=True)
class StoreCapabilities:
    """Capability advertisement for an :class:`ArtifactStoreProvider` backend."""

    backend_id: str
    posix_path_backed: bool = False
    supports_cas: bool = True
    supports_append_log: bool = True
    supports_blobs: bool = True
    supports_worktrees: bool = False
    supports_git_history: bool = False
    supports_locking: bool = True
    allow_plaintext_disk_index: bool = True
    max_artifact_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES

    def __post_init__(self) -> None:
        validate_backend_id(self.backend_id)
        if self.max_artifact_bytes <= 0:
            raise StorageError(f"max_artifact_bytes must be positive, got {self.max_artifact_bytes!r}")


@runtime_checkable
class ArtifactStoreProvider(Protocol):
    """Unified storage provider interface.

    Deliberately omits any generic ``delete()`` or ``unlink()`` method:
    artifacts transition to archive/trash via ``transition_bucket()``, and
    permanent removal is allowed solely through human-gated
    ``purge_trashed_only()``.
    """

    def capabilities(self) -> StoreCapabilities: ...

    def read(
        self,
        ref: ObjRef,
        *,
        viewer: ViewerContext,
        max_bytes: int | None = None,
    ) -> ReadResult: ...

    def stat(self, ref: ObjRef, *, viewer: ViewerContext) -> StatResult: ...

    def list_refs(
        self,
        prefix: ObjRef | str,
        *,
        viewer: ViewerContext,
        recursive: bool = True,
    ) -> list[ArtifactEntry]: ...

    def write_cas(
        self,
        ref: ObjRef,
        content: bytes | str,
        *,
        expected_version: ExpectedVersion,
        scope_id: ScopeId,
        mode: int | None = None,
        actor: str = "",
    ) -> WriteResult: ...

    def append_record(
        self,
        ref: ObjRef,
        entry: Mapping[str, Any] | str | bytes,
        *,
        idempotency_key: str | None = None,
        scope_id: ScopeId,
    ) -> AppendResult: ...

    def transition_bucket(
        self,
        src_ref: ObjRef,
        dst_ref: ObjRef,
        updated_content: bytes | str | None,
        *,
        expected_src_version: ExpectedVersion,
        scope_id: ScopeId,
    ) -> WriteResult: ...

    def read_blob(self, ref: ObjRef, *, viewer: ViewerContext) -> ReadResult: ...

    def write_blob(
        self,
        ref: ObjRef,
        data: bytes,
        *,
        expected_version: ExpectedVersion,
        scope_id: ScopeId,
        mode: int | None = None,
    ) -> WriteResult: ...

    def purge_trashed_only(
        self,
        ref: ObjRef,
        *,
        actor: str,
        reason: str,
        gate_verdict: str,
    ) -> None: ...


class _GitPlainPathOnlyMount:
    """Lightweight POSIX path descriptor used by StoreRegistry before GitPlainStore is bound."""

    def __init__(self, repo_root: Path) -> None:
        self._repo_root = repo_root
        self._caps = StoreCapabilities(
            backend_id=DEFAULT_BACKEND,
            posix_path_backed=True,
            supports_cas=True,
            supports_append_log=True,
            supports_blobs=True,
            supports_worktrees=True,
            supports_git_history=True,
            supports_locking=True,
            allow_plaintext_disk_index=True,
        )

    def capabilities(self) -> StoreCapabilities:
        return self._caps

    def _unimplemented(self, op: str) -> Any:
        raise UnsupportedCapabilityError(
            f"Path-only mount for {self._repo_root} does not implement {op}; register GitPlainStore"
        )

    def read(self, ref: ObjRef, *, viewer: ViewerContext, max_bytes: int | None = None) -> ReadResult:
        return self._unimplemented("read")

    def stat(self, ref: ObjRef, *, viewer: ViewerContext) -> StatResult:
        return self._unimplemented("stat")

    def list_refs(
        self,
        prefix: ObjRef | str,
        *,
        viewer: ViewerContext,
        recursive: bool = True,
    ) -> list[ArtifactEntry]:
        return self._unimplemented("list_refs")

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
        return self._unimplemented("write_cas")

    def append_record(
        self,
        ref: ObjRef,
        entry: Mapping[str, Any] | str | bytes,
        *,
        idempotency_key: str | None = None,
        scope_id: ScopeId,
    ) -> AppendResult:
        return self._unimplemented("append_record")

    def transition_bucket(
        self,
        src_ref: ObjRef,
        dst_ref: ObjRef,
        updated_content: bytes | str | None,
        *,
        expected_src_version: ExpectedVersion,
        scope_id: ScopeId,
    ) -> WriteResult:
        return self._unimplemented("transition_bucket")

    def read_blob(self, ref: ObjRef, *, viewer: ViewerContext) -> ReadResult:
        return self._unimplemented("read_blob")

    def write_blob(
        self,
        ref: ObjRef,
        data: bytes,
        *,
        expected_version: ExpectedVersion,
        scope_id: ScopeId,
        mode: int | None = None,
    ) -> WriteResult:
        return self._unimplemented("write_blob")

    def purge_trashed_only(
        self,
        ref: ObjRef,
        *,
        actor: str,
        reason: str,
        gate_verdict: str,
    ) -> None:
        self._unimplemented("purge_trashed_only")


_DEFAULT_GIT_PLAIN_FACTORY: Callable[[Path], ArtifactStoreProvider] | None = None
_LAZY_STORAGE_CFG_CACHE: dict[str, tuple[tuple[Any, ...], Mapping[str, Any] | None]] = {}
_LAZY_STORAGE_CFG_LOCK = threading.Lock()
_LAZY_STORAGE_CFG_MAX = 512


def clear_lazy_storage_config_cache() -> None:
    """Clear the bounded stat-keyed cache for ``StoreRegistry._lazy_load_repo_storage_config``."""
    with _LAZY_STORAGE_CFG_LOCK:
        _LAZY_STORAGE_CFG_CACHE.clear()


def register_default_git_plain_factory(factory: Callable[[Path], ArtifactStoreProvider] | None) -> None:
    """Register the fast-path ``git_plain`` provider factory used by ``StoreRegistry.for_repo()``."""
    global _DEFAULT_GIT_PLAIN_FACTORY
    _DEFAULT_GIT_PLAIN_FACTORY = factory


@dataclass(frozen=True)
class MountRegistration:
    """Registered storage mount record inside :class:`StoreRegistry`."""

    mount_id: str
    provider: ArtifactStoreProvider
    root_path: Path | None = None
    default_scope: ScopeId = SCOPE_REPO_PRIVATE
    epics: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        validate_mount_id(self.mount_id)
        validate_scope_id(self.default_scope)


_RELOCATION_CONTROL_NAMES: frozenset[str] = frozenset({".relocating_to.json", "relocated_to.json"})
_SPLIT_CONTROL_NAMES: frozenset[str] = frozenset({".splitting_to.json"})
_SPLIT_ENGINE_ACTORS: frozenset[str] = frozenset({"cns_epic_split"})
_SPLIT_ENGINE_WRITE_BYPASS: contextvars.ContextVar[frozenset[tuple[str, str]]] = contextvars.ContextVar(
    "cns_split_engine_write_bypass",
    default=frozenset(),
)


def extract_epic_meta_prefix(logical_key: str) -> tuple[str, str] | None:
    """Return ``(epic_prefix, meta_dir_name)`` when ``logical_key`` lies under ``<prefix>/_cns/...`` or ``_eos/...``."""
    norm = str(logical_key or "").replace("\\", "/").strip("/")
    if not norm or norm.startswith(".cns-local/relocated_archive/") or norm.startswith(".eos-local/relocated_archive/"):
        return None
    parts = norm.split("/")
    for idx, seg in enumerate(parts):
        if seg in ("_cns", "_eos"):
            prefix = "/".join(parts[:idx])
            if prefix:
                return prefix, seg
            return "", seg
    return None


def is_relocation_control_key(logical_key: str) -> bool:
    """Return True strictly for relocation lock/tombstone marker keys inside ``_cns/`` or ``_eos/``."""
    norm = str(logical_key or "").replace("\\", "/").strip("/")
    parts = norm.split("/")
    if len(parts) < 2:
        return False
    return parts[-2] in ("_cns", "_eos") and parts[-1] in _RELOCATION_CONTROL_NAMES


def is_split_control_key(logical_key: str) -> bool:
    """Return True strictly for ``.splitting_to.json`` crash-safe split journal keys inside ``_cns/`` or ``_eos/``."""
    norm = str(logical_key or "").replace("\\", "/").strip("/")
    parts = norm.split("/")
    if len(parts) < 2:
        return False
    return parts[-2] in ("_cns", "_eos") and parts[-1] in _SPLIT_CONTROL_NAMES


@contextlib.contextmanager
def allow_split_engine_writes(mount_id: str, epic_prefix: str) -> Iterator[None]:
    """Temporarily authorize ``cns_epic_split`` tombstone/rollback writes under an active ``.splitting_to.json`` lock."""
    clean_mount = str(mount_id or "").strip()
    clean_prefix = str(epic_prefix or "").replace("\\", "/").strip("/")
    current = _SPLIT_ENGINE_WRITE_BYPASS.get()
    token = _SPLIT_ENGINE_WRITE_BYPASS.set(current | {(clean_mount, clean_prefix)})
    try:
        yield
    finally:
        _SPLIT_ENGINE_WRITE_BYPASS.reset(token)


def is_split_engine_write_allowed(
    mount_id: str,
    epic_prefix: str,
    *,
    actor: str = "",
) -> bool:
    """Return True when the active execution context or explicit ``actor`` is the split cutover engine."""
    if str(actor or "").strip() in _SPLIT_ENGINE_ACTORS:
        return True
    clean_mount = str(mount_id or "").strip()
    clean_prefix = str(epic_prefix or "").replace("\\", "/").strip("/")
    allowed = _SPLIT_ENGINE_WRITE_BYPASS.get()
    return (clean_mount, clean_prefix) in allowed or ("*", clean_prefix) in allowed


class _ClassOrInstanceMethod:
    """Descriptor allowing ``StoreRegistry.to_ref(...)`` as both classmethod and instance method."""

    def __init__(self, func: Any) -> None:
        self._func = func.__func__ if isinstance(func, staticmethod) else func

    def __get__(self, instance: Any, owner: type[Any]) -> Callable[..., ObjRef]:
        if instance is None:
            return functools.partial(self._func, None)
        return functools.partial(self._func, instance)


def _check_confined_lexical_path(base_root: Path, candidate: Path) -> Path:
    """Ensure ``candidate`` resolves inside ``base_root`` with zero symlink traversal."""
    cand_parts = candidate.parts
    # Reject explicit '..' traversal in raw path segments before resolution.
    if ".." in cand_parts:
        raise PathEscapeError(f"Path traversal ('..') rejected: {candidate!s}")

    base_str = os.path.realpath(os.path.expanduser(os.fspath(base_root)))

    # Fast path for relative logical keys (99%+ of calls from GitPlainStore):
    # base_str is canonical (realpath), candidate has no '..' / drive / root, and we verify
    # os.path.islink() on every lexical segment beneath base_str without re-walking OS ancestors.
    if not candidate.is_absolute() and not candidate.drive and not candidate.root:
        cur = base_str
        for part in cand_parts:
            if not part or part == ".":
                continue
            if part == "..":
                raise PathEscapeError(f"Path traversal ('..') rejected: {candidate!s}")
            cur = os.path.join(cur, part)
            if os.path.islink(cur):
                raise PathEscapeError(f"Symlink traversal rejected at {cur}")
        return Path(cur)

    base_resolved = Path(base_str)
    cand_raw = candidate

    cand_resolved = cand_raw.resolve()
    if not cand_resolved.is_relative_to(base_resolved):
        raise PathEscapeError(f"Path {candidate!s} escapes root {base_resolved}")

    # Determine lexical relative segments to catch symlinks inside base_resolved.
    rel_lexical: Path | None = None
    for anchor in (base_root.expanduser(), base_resolved):
        try:
            rel_lexical = cand_raw.relative_to(anchor)
            break
        except ValueError:
            continue
    if rel_lexical is None:
        # Match an unresolved OS root alias (e.g. /var/... vs /private/var/...)
        # walking shallowest-to-deepest so intra-repo symlink segments remain in
        # the lexical tail and are never stripped by cand_resolved.relative_to().
        for ancestor in (*reversed(cand_raw.parents), cand_raw):
            try:
                if ancestor.resolve() == base_resolved:
                    rel_lexical = cand_raw.relative_to(ancestor)
                    break
            except OSError:
                continue
    if rel_lexical is None:
        raise PathEscapeError(
            f"Path {candidate!s} cannot be lexically anchored inside root {base_resolved}"
        )

    cur = base_str
    for part in rel_lexical.parts:
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            raise PathEscapeError(f"Symlink traversal rejected at {cur}")

    if os.path.islink(os.fspath(cand_raw)) or os.path.islink(os.fspath(cand_resolved)):
        raise PathEscapeError(f"Symlink target rejected: {candidate!s}")

    return cand_resolved


_REPO_STATE_DIR_CANON_TO_LEGACY: dict[str, str] = {
    ".cns-local": ".eos-local",
    ".cns-board": ".eos-board",
    ".cns-site": ".eos-site",
    ".cns-chat": ".eos-chat",
    ".cns-public": ".eos-public",
}
_REPO_STATE_DIR_LEGACY_TO_CANON: dict[str, str] = {
    v: k for k, v in _REPO_STATE_DIR_CANON_TO_LEGACY.items()
}


def _dual_read_meta_key(rel_posix: str, base_resolved: Path, *, for_write: bool) -> str:
    """Resolve ``_cns``/``_eos`` and ``.cns-*``/``.eos-*`` dirs without split-brain writes.

    Matches ``cns_config.resolve_epic_meta_dir`` and ``resolve_repo_state_dir``:
      - If ``<epic>/_cns`` exists as a directory -> canonical ``_cns``.
      - Else if ``<epic>/_eos`` exists as a directory -> preserve legacy ``_eos``
        for both reads and writes so unmigrated epics are never split-brained.
      - Else (brand-new epic) -> canonical ``_cns``.
      - Repo-root ``.cns-*`` / ``.eos-*`` state dirs follow the same rule.
    """
    parts = rel_posix.split("/")
    has_state_dir = parts[0] in _REPO_STATE_DIR_CANON_TO_LEGACY or parts[0] in _REPO_STATE_DIR_LEGACY_TO_CANON
    has_cns = "_cns" in parts
    has_eos = "_eos" in parts
    if not has_state_dir and not has_cns and not has_eos:
        return rel_posix

    resolved_parts = list(parts)
    if has_state_dir:
        first = parts[0]
        canon = first if first in _REPO_STATE_DIR_CANON_TO_LEGACY else _REPO_STATE_DIR_LEGACY_TO_CANON[first]
        legacy = _REPO_STATE_DIR_CANON_TO_LEGACY[canon]
        other = legacy if first == canon else canon
        exact_first = base_resolved.joinpath(*parts)
        exact_first_parent = exact_first.parent
        canon_target = base_resolved.joinpath(canon, *parts[1:])
        legacy_target = base_resolved.joinpath(legacy, *parts[1:])
        # Preserve caller's explicit .cns-*/.eos-* directory when the target (or symlink)
        # exists there, or when writing into an existing parent subdir. On reads, check
        # target file presence before falling back to directory presence so a legacy
        # .eos-local/<file> is still discovered when .cns-local/ directory already exists.
        if os.path.lexists(exact_first) or (for_write and len(parts) > 2 and exact_first_parent.is_dir()):
            resolved_parts[0] = first
        elif not for_write and os.path.lexists(canon_target):
            resolved_parts[0] = canon
        elif not for_write and os.path.lexists(legacy_target):
            resolved_parts[0] = legacy
        elif len(parts) > 2 and exact_first_parent.is_dir():
            resolved_parts[0] = first
        elif (base_resolved / first).exists() and not base_resolved.joinpath(other, *parts[1:]).exists():
            resolved_parts[0] = first
        elif (base_resolved / canon).exists():
            resolved_parts[0] = canon
        elif (base_resolved / legacy).exists():
            resolved_parts[0] = legacy
        else:
            resolved_parts[0] = canon

    if has_cns or has_eos:
        for idx, seg in enumerate(parts):
            if seg not in ("_cns", "_eos"):
                continue
            epic_root = base_resolved.joinpath(*resolved_parts[:idx]) if idx > 0 else base_resolved
            if (epic_root / "_cns").is_dir():
                resolved_parts[idx] = "_cns"
            elif (epic_root / "_eos").is_dir():
                resolved_parts[idx] = "_eos"
            else:
                resolved_parts[idx] = "_cns"

    resolved_rel = "/".join(resolved_parts)
    if for_write:
        return resolved_rel

    if os.path.lexists(base_resolved / resolved_rel):
        return resolved_rel
    if os.path.lexists(base_resolved / rel_posix):
        return rel_posix
    if has_state_dir and len(resolved_parts) >= 2:
        st_first = resolved_parts[0]
        st_canon = st_first if st_first in _REPO_STATE_DIR_CANON_TO_LEGACY else _REPO_STATE_DIR_LEGACY_TO_CANON[st_first]
        st_legacy = _REPO_STATE_DIR_CANON_TO_LEGACY[st_canon]
        st_canon_rel = "/".join([st_canon, *resolved_parts[1:]])
        st_legacy_rel = "/".join([st_legacy, *resolved_parts[1:]])
        if os.path.lexists(base_resolved / st_canon_rel):
            return st_canon_rel
        if os.path.lexists(base_resolved / st_legacy_rel):
            return st_legacy_rel
    if has_cns or has_eos:
        cns_rel = "/".join("_cns" if p == "_eos" else p for p in resolved_parts)
        eos_rel = "/".join("_eos" if p == "_cns" else p for p in resolved_parts)
        if os.path.lexists(base_resolved / eos_rel):
            return eos_rel
        if os.path.lexists(base_resolved / cns_rel):
            return cns_rel
    return resolved_rel


class StoreRegistry:
    """Mount registry, provider router, and bidirectional ``Path <-> ObjRef`` shim."""

    def __init__(self, *, repo_root: Path | str | None = None) -> None:
        self._repo_root: Path | None = (
            Path(repo_root).expanduser().resolve() if repo_root is not None else None
        )
        self._mounts: dict[str, MountRegistration] = {}
        self._lazy_mounts: dict[
            str,
            tuple[Callable[[], tuple[ArtifactStoreProvider, Path | None, ScopeId]], Path | None, str, ScopeId, tuple[str, ...]],
        ] = {}
        self._lazy_lock = threading.RLock()
        self._epic_to_mount: dict[str, str] = {}

    @property
    def repo_root(self) -> Path | None:
        return self._repo_root

    def _register_lazy_mount(
        self,
        mount_id: str,
        builder: Callable[[], tuple[ArtifactStoreProvider, Path | None, ScopeId]],
        *,
        hint_root_path: Path | None,
        backend_id: str,
        default_scope: ScopeId,
        epics: Iterable[str] = (),
    ) -> None:
        validate_mount_id(mount_id)
        validate_scope_id(default_scope)
        if mount_id in self._mounts or mount_id in self._lazy_mounts:
            raise StorageError(f"Mount {mount_id!r} is already registered")
        clean_epics = tuple(sorted({str(e).strip() for e in (epics or ()) if str(e).strip()}))
        for ep_id in clean_epics:
            prev_owner = self._epic_to_mount.get(ep_id)
            if prev_owner is not None and prev_owner != mount_id:
                raise StorageError(
                    f"Single-authoritative-mount violation: epic {ep_id!r} is bound to both "
                    f"{prev_owner!r} and {mount_id!r}"
                )
        self._lazy_mounts[mount_id] = (builder, hint_root_path, backend_id, default_scope, clean_epics)
        for ep_id in clean_epics:
            self._epic_to_mount[ep_id] = mount_id

    def register_mount(
        self,
        mount_id: str,
        provider: ArtifactStoreProvider,
        *,
        root_path: Path | str | None = None,
        default_scope: ScopeId = SCOPE_REPO_PRIVATE,
        epics: Iterable[str] = (),
        replace: bool = False,
    ) -> MountRegistration:
        validate_mount_id(mount_id)
        if not isinstance(provider, ArtifactStoreProvider):
            raise TypeError(f"provider must satisfy ArtifactStoreProvider Protocol, got {type(provider).__name__}")
        caps = provider.capabilities()
        if not isinstance(caps, StoreCapabilities):
            raise TypeError("provider.capabilities() must return StoreCapabilities")
        if (mount_id in self._mounts or mount_id in self._lazy_mounts) and not replace:
            raise StorageError(f"Mount {mount_id!r} is already registered")

        resolved_root: Path | None = None
        if caps.posix_path_backed:
            if root_path is not None:
                resolved_root = Path(root_path).expanduser().resolve()
        elif root_path is not None:
            raise StorageError(
                f"Non-POSIX backend {caps.backend_id!r} mount {mount_id!r} must not bind a local root_path"
            )

        clean_epics = tuple(sorted({str(e).strip() for e in (epics or ()) if str(e).strip()}))
        for ep_id in clean_epics:
            prev_owner = self._epic_to_mount.get(ep_id)
            if prev_owner is not None and prev_owner != mount_id:
                raise StorageError(
                    f"Single-authoritative-mount violation: epic {ep_id!r} is bound to both "
                    f"{prev_owner!r} and {mount_id!r}"
                )

        if replace:
            if mount_id in self._mounts:
                for prev_ep in self._mounts[mount_id].epics:
                    if self._epic_to_mount.get(prev_ep) == mount_id:
                        del self._epic_to_mount[prev_ep]
            if mount_id in self._lazy_mounts:
                for prev_ep in self._lazy_mounts[mount_id][4]:
                    if self._epic_to_mount.get(prev_ep) == mount_id:
                        del self._epic_to_mount[prev_ep]
                del self._lazy_mounts[mount_id]

        reg = MountRegistration(
            mount_id=mount_id,
            provider=provider,
            root_path=resolved_root,
            default_scope=default_scope,
            epics=clean_epics,
        )
        self._mounts[mount_id] = reg
        for ep_id in clean_epics:
            self._epic_to_mount[ep_id] = mount_id
        return reg

    def mount_for_epic(self, epic_id: str) -> str | None:
        """Return the authoritative mount ID explicitly bound to ``epic_id``, or ``None``."""
        clean = str(epic_id or "").strip()
        if not clean:
            return None
        return self._epic_to_mount.get(clean)

    def epic_bindings(self) -> dict[str, str]:
        """Return ``{epic_id: mount_id}`` in canonical lexicographic order."""
        return dict(sorted(self._epic_to_mount.items()))

    def mount_for_logical_key(self, logical_key: str) -> str | None:
        """Return the bound mount ID for ``logical_key`` if it targets an explicitly bound epic/stream."""
        if not self._epic_to_mount:
            return None
        norm = str(logical_key or "").replace("\\", "/").strip("/")
        if not norm or norm.startswith((".cns-local/", ".eos-local/")):
            return None
        parts = norm.split("/")
        # Match specs/<EPIC_ID>(/...), internal/specs/<EPIC_ID>(/...), internal/private/<EPIC_ID>(/...), or <EPIC_ID>(/...)
        candidates: list[str] = []
        if len(parts) >= 2 and parts[0] == "specs":
            candidates.append(parts[1])
            if len(parts) >= 3 and parts[1] in ("COMPLETE", "DEFERRED"):
                candidates.append(parts[2])
            if len(parts) >= 4 and parts[1] == "INCOMPLETE":
                candidates.append(parts[3])
        elif len(parts) >= 3 and parts[0] == "internal" and parts[1] in ("specs", "private"):
            candidates.append(parts[2])
        candidates.append(parts[0])
        for cand in candidates:
            owner = self._epic_to_mount.get(cand)
            if owner is not None:
                return owner
        return None

    def has_mount(self, mount_id: str) -> bool:
        return mount_id in self._mounts or mount_id in self._lazy_mounts

    def list_mounts(self) -> tuple[str, ...]:
        """Return registered mount IDs in canonical lexicographic order."""
        return tuple(sorted(set(self._mounts) | set(self._lazy_mounts)))

    def get_mount(self, mount_id: str = DEFAULT_MOUNT) -> MountRegistration:
        reg = self._mounts.get(mount_id)
        if reg is not None:
            return reg
        with self._lazy_lock:
            reg = self._mounts.get(mount_id)
            if reg is not None:
                return reg
            lazy_spec = self._lazy_mounts.get(mount_id)
            if lazy_spec is None:
                raise MountNotFoundError(f"Mount {mount_id!r} is not registered")
            builder, _hint_root, _backend_id, _def_scope, clean_epics = lazy_spec
            store, m_root, m_scope = builder()
            resolved_root = Path(m_root).expanduser().resolve() if (store.capabilities().posix_path_backed and m_root is not None) else None
            reg = MountRegistration(
                mount_id=mount_id,
                provider=store,
                root_path=resolved_root,
                default_scope=m_scope,
                epics=clean_epics,
            )
            self._mounts[mount_id] = reg
            del self._lazy_mounts[mount_id]
            return reg

    def get_provider(self, mount_id: str = DEFAULT_MOUNT) -> ArtifactStoreProvider:
        return self.get_mount(mount_id).provider

    def provider_for(self, ref: ObjRef) -> ArtifactStoreProvider:
        reg = self.get_mount(ref.mount)
        caps = reg.provider.capabilities()
        if caps.backend_id != ref.backend:
            raise MountNotFoundError(
                f"Mount {ref.mount!r} uses backend {caps.backend_id!r}, not {ref.backend!r}"
            )
        return reg.provider

    def get_mount_root(self, mount_id: str = DEFAULT_MOUNT) -> Path | None:
        reg = self.get_mount(mount_id)
        if not reg.provider.capabilities().posix_path_backed:
            return None
        return reg.root_path

    @classmethod
    def _lazy_load_repo_storage_config(cls, root: Path) -> Mapping[str, Any] | None:
        """Lazily read local ``cns_repo_config.yaml`` (or ``PORTABLE_EOS_CONFIG``) only if it declares ``storage:`` or ``extensions:``.

        Preserves zero ``yaml``/``sqlite3``/``cns_extensions``/``entry_points()`` overhead on
        default ``git_plain`` repositories. Uses a bounded stat-keyed cache invalidated on any
        candidate ``lstat`` change (mode/symlink/inode/size/mtime_ns), fails closed with
        :class:`StorageError` on unexpected read/parse errors, and never caches errors.
        """
        raw_env_override = ""
        has_config_env = any(
            k.endswith(("_CNS_CONFIG", "_EOS_CONFIG")) and os.environ.get(k, "").strip()
            for k in os.environ
        )
        if has_config_env:
            try:
                if __package__:
                    from . import cns_config as _env_cfg_mod
                else:
                    import cns_config as _env_cfg_mod  # type: ignore[no-redef]
                for env_name in (
                    getattr(_env_cfg_mod, "CONFIG_ENV_VAR", ""),
                    getattr(_env_cfg_mod, "LEGACY_CONFIG_ENV_VAR", ""),
                    "PORTABLE_CNS_CONFIG",
                    "PORTABLE_EOS_CONFIG",
                ):
                    if env_name and os.environ.get(env_name, "").strip():
                        raw_env_override = os.environ[env_name].strip()
                        break
            except ImportError:
                raw_env_override = (
                    os.environ.get("PORTABLE_CNS_CONFIG", "").strip()
                    or os.environ.get("PORTABLE_EOS_CONFIG", "").strip()
                )

        storage_or_ext_re = re.compile(
            r'(?:^\s*|[{\[,]\s*)["\']?(?:storage|extensions)["\']?\s*:',
            re.MULTILINE,
        )

        if raw_env_override:
            env_path = Path(raw_env_override).expanduser()
            if not env_path.is_absolute():
                env_path = Path.cwd() / env_path
            try:
                env_st = os.lstat(os.fspath(env_path))
            except FileNotFoundError as exc:
                raise StorageError(f"Configured PORTABLE/CNS config file does not exist: {env_path}") from exc
            except OSError as exc:
                raise StorageError(f"Failed stating configured PORTABLE/CNS config {env_path}: {exc}") from exc
            if stat.S_ISLNK(env_st.st_mode) or not stat.S_ISREG(env_st.st_mode):
                raise StorageError(f"Configured PORTABLE/CNS config must be a regular non-symlink file: {env_path}")
            try:
                if __package__:
                    from . import cns_storage_git as _gp_env_mod
                else:
                    import cns_storage_git as _gp_env_mod  # type: ignore[no-redef]
                env_store = _gp_env_mod.GitPlainStore(env_path.parent)
                env_res = env_store.read(
                    ObjRef(backend=DEFAULT_BACKEND, mount=DEFAULT_MOUNT, logical_key=env_path.name),
                    viewer=ViewerContext.local_cli(),
                )
            except Exception as exc:  # noqa: BLE001
                raise StorageError(f"Failed reading configured PORTABLE/CNS config {env_path}: {exc}") from exc
            if not isinstance(env_res, Readable):
                raise StorageError(f"Configured PORTABLE/CNS config {env_path} is not readable ({type(env_res).__name__})")
            env_text = env_res.as_text()
            if not storage_or_ext_re.search(env_text):
                return None
            try:
                if __package__:
                    from . import cns_config as _cfg_mod_env
                else:
                    import cns_config as _cfg_mod_env  # type: ignore[no-redef]
                parsed_env = _cfg_mod_env.yaml_safe_load(env_text)
            except Exception as exc:  # noqa: BLE001
                raise StorageError(f"Failed parsing storage config from {env_path}: {exc}") from exc
            if parsed_env is None:
                return None
            if not isinstance(parsed_env, Mapping):
                raise StorageError(f"Repository config {env_path} must be a YAML/JSON mapping")
            return dict(parsed_env)

        candidates = (
            "cns/cns_repo_config.yaml",
            "eos/cns_repo_config.yaml",
            "eos/eos_repo_config.yaml",
            "framework/cns_repo_config.yaml",
            "framework/eos_repo_config.yaml",
            "cns_repo_config.yaml",
        )
        raw_root_str = os.path.expanduser(os.fspath(root))
        root_str = os.path.realpath(raw_root_str)
        sig_items: list[tuple[str, tuple[int, int, int, int] | None]] = []
        cfg_rel: str | None = None
        cfg_path: Path | None = None
        has_symlink = os.path.islink(raw_root_str) or any(
            os.path.islink(os.path.join(root_str, _pdir))
            for _pdir in ("cns", "eos", "framework", ".cns-local", ".eos-local")
        )
        for rel in candidates:
            cand_str = os.path.join(root_str, rel)
            try:
                st = os.lstat(cand_str)
            except FileNotFoundError:
                sig_items.append((rel, None))
                continue
            except OSError as exc:
                raise StorageError(f"Failed stating repository config candidate {cand_str}: {exc}") from exc
            sig_items.append((rel, (st.st_mode, st.st_ino, st.st_size, st.st_mtime_ns)))
            if stat.S_ISLNK(st.st_mode):
                raise StorageError(f"Repository config file must not be a symlink: {cand_str}")
            if not stat.S_ISREG(st.st_mode):
                raise StorageError(f"Repository config candidate is not a regular file: {cand_str}")
            if cfg_rel is None:
                cfg_rel = rel
                cfg_path = root / rel
        if cfg_rel is None or cfg_path is None:
            return None
        # Include local scope-sidecar lstat signatures so sidecar edits/corruption/symlinks invalidate immediately.
        for sc_rel in (".cns-local/storage_scopes_default.json", ".eos-local/storage_scopes_default.json"):
            sc_str = os.path.join(root_str, sc_rel)
            try:
                st_sc = os.lstat(sc_str)
            except OSError:
                sig_items.append((sc_rel, None))
                continue
            sig_items.append((sc_rel, (st_sc.st_mode, st_sc.st_ino, st_sc.st_size, st_sc.st_mtime_ns)))
            if stat.S_ISLNK(st_sc.st_mode):
                has_symlink = True
        cache_sig = tuple(sig_items)
        if not has_symlink:
            with _LAZY_STORAGE_CFG_LOCK:
                hit = _LAZY_STORAGE_CFG_CACHE.get(root_str)
                if hit is not None and hit[0] == cache_sig:
                    return copy.deepcopy(hit[1]) if hit[1] is not None else None
        factory = _DEFAULT_GIT_PLAIN_FACTORY
        if factory is None:
            try:
                if __package__:
                    from . import cns_storage_git as _git_plain_mod
                else:
                    import cns_storage_git as _git_plain_mod  # type: ignore[no-redef]
                factory = getattr(_git_plain_mod, "get_git_plain_store", None)
            except ImportError:
                factory = None
        if factory is None:
            return None
        try:
            gp_store = factory(root)
            if hasattr(gp_store, "read_bootstrap_config_text"):
                raw_text = gp_store.read_bootstrap_config_text(cfg_rel)
            else:
                cfg_ref = ObjRef(backend=DEFAULT_BACKEND, mount=DEFAULT_MOUNT, logical_key=cfg_rel)
                read_res = gp_store.read(cfg_ref, viewer=ViewerContext.local_cli())
                if not isinstance(read_res, Readable):
                    raise StorageError(
                        f"Repository storage config {cfg_path} is not readable ({type(read_res).__name__})"
                    )
                raw_text = read_res.as_text()
        except ArtifactNotFoundError:
            return None
        except StorageError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"Failed reading repository storage config {cfg_path}: {exc}") from exc
        if not storage_or_ext_re.search(raw_text):
            if not has_symlink:
                with _LAZY_STORAGE_CFG_LOCK:
                    if len(_LAZY_STORAGE_CFG_CACHE) >= _LAZY_STORAGE_CFG_MAX:
                        _LAZY_STORAGE_CFG_CACHE.clear()
                    _LAZY_STORAGE_CFG_CACHE[root_str] = (cache_sig, None)
            return None
        try:
            if __package__:
                from . import cns_config as _cfg_mod
            else:
                import cns_config as _cfg_mod  # type: ignore[no-redef]
            loaded = _cfg_mod.yaml_safe_load(raw_text)
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"Failed to load storage config from {cfg_path}: {exc}") from exc
        if loaded is not None and not isinstance(loaded, Mapping):
            raise StorageError(f"Repository storage config {cfg_path} must be a YAML/JSON mapping")
        result = dict(loaded) if isinstance(loaded, Mapping) else None
        if not has_symlink:
            with _LAZY_STORAGE_CFG_LOCK:
                if len(_LAZY_STORAGE_CFG_CACHE) >= _LAZY_STORAGE_CFG_MAX:
                    _LAZY_STORAGE_CFG_CACHE.clear()
                _LAZY_STORAGE_CFG_CACHE[root_str] = (cache_sig, copy.deepcopy(result) if result is not None else None)
        return result

    @classmethod
    def _instantiate_plugin_store(
        cls,
        plugin_entry: Mapping[str, Any],
        *,
        mount_id: str,
        root: Path,
        mspec: Mapping[str, Any],
        default_scope: ScopeId,
    ) -> ArtifactStoreProvider:
        factory = plugin_entry.get("factory")
        provider = plugin_entry.get("provider")
        if callable(factory):
            try:
                inst = factory(
                    mount_id=mount_id,
                    repo_root=root,
                    config=dict(mspec),
                    default_scope=default_scope,
                )
            except TypeError:
                inst = factory(dict(mspec))
            return inst
        if provider is not None:
            return provider
        raise StorageError(f"Storage plugin backend for mount {mount_id!r} provides neither factory nor provider")

    @classmethod
    def for_repo(
        cls,
        repo_root: Path | str,
        *,
        default_provider: ArtifactStoreProvider | None = None,
        config: Mapping[str, Any] | None = None,
    ) -> StoreRegistry:
        """Return a lightweight :class:`StoreRegistry` for ``repo_root`` with zero DB/plugin imports."""
        root = Path(repo_root).expanduser().resolve()
        registry = cls(repo_root=root)

        eff_config = config
        if eff_config is None:
            eff_config = cls._lazy_load_repo_storage_config(root)

        storage_cfg = eff_config.get("storage") if isinstance(eff_config, Mapping) else None
        ext_cfg = eff_config.get("extensions") if isinstance(eff_config, Mapping) else None
        ext_enabled = bool(isinstance(ext_cfg, Mapping) and ext_cfg.get("enabled") is True)
        has_storage_plugins = bool(ext_enabled and isinstance(ext_cfg, Mapping) and ext_cfg.get("storage_plugins"))

        default_backend_val = ""
        top_allow_disk_idx = True
        if isinstance(storage_cfg, Mapping):
            default_backend_val = str(
                storage_cfg.get("default_backend") or storage_cfg.get("backend") or ""
            ).strip()
            top_allow_disk_idx = bool(storage_cfg.get("allow_plaintext_disk_index", True))

        raw_mounts = storage_cfg.get("mounts") if isinstance(storage_cfg, Mapping) else None
        mount_entries: list[tuple[str, Mapping[str, Any]]] = []
        if raw_mounts:
            if isinstance(raw_mounts, Mapping):
                for mid, mspec in sorted(raw_mounts.items()):
                    if isinstance(mspec, Mapping):
                        mount_entries.append((str(mid), mspec))
            elif isinstance(raw_mounts, Sequence) and not isinstance(raw_mounts, (str, bytes)):
                for mspec in raw_mounts:
                    if isinstance(mspec, Mapping):
                        mid = str(mspec.get("mount_id") or mspec.get("id") or "").strip()
                        if mid:
                            mount_entries.append((mid, mspec))

        builtin_backends = {DEFAULT_BACKEND, "companion_git", "sqlite_local"}
        needs_plugin_lookup = has_storage_plugins or (
            ext_enabled
            and (
                (default_backend_val and default_backend_val not in builtin_backends)
                or any(
                    str(mspec.get("backend") or "companion_git").strip() not in builtin_backends
                    for _, mspec in mount_entries
                )
            )
        )

        plugin_backends: dict[str, dict[str, Any]] = {}
        if needs_plugin_lookup:
            try:
                if __package__:
                    from . import cns_extensions as _ext_mod
                else:
                    import cns_extensions as _ext_mod  # type: ignore[no-redef]
                accepted_plugins, _rejections = _ext_mod.invoke_storage_backend_hooks(
                    context={"repo_root": str(root), "storage_config": dict(storage_cfg or {})},
                    repo_root=root,
                )
                plugin_backends = dict(accepted_plugins or {})
            except ImportError as exc:
                raise StorageError(f"extensions.storage_plugins requires cns_extensions: {exc}") from exc

        companion_mod: Any = None
        sqlite_mod: Any = None

        def _build_configured_store(
            backend_name: str,
            mid: str,
            mspec: Mapping[str, Any],
        ) -> tuple[ArtifactStoreProvider, Path | None, ScopeId]:
            nonlocal companion_mod, sqlite_mod
            m_scope_raw = mspec.get("default_scope")
            if backend_name == DEFAULT_BACKEND:
                raw_path = mspec.get("path")
                if not (isinstance(raw_path, str) and raw_path.strip()):
                    raw_path = mspec.get("root")
                if isinstance(raw_path, str) and raw_path.strip():
                    mount_path = Path(raw_path.strip()).expanduser()
                    if not mount_path.is_absolute():
                        mount_path = root / mount_path
                    if mid != DEFAULT_MOUNT:
                        try:
                            same_as_root = mount_path.expanduser().resolve() == root.expanduser().resolve()
                        except OSError:
                            same_as_root = False
                        if same_as_root:
                            raise StorageError(
                                f"git_plain mount {mid!r} cannot alias the default repository root: {mount_path}"
                            )
                elif mid != DEFAULT_MOUNT:
                    raise StorageError(f"git_plain mount {mid!r} requires a non-empty 'path'")
                else:
                    mount_path = root
                m_scope = validate_scope_id(m_scope_raw or SCOPE_PUBLIC)
                allow_disk_idx = top_allow_disk_idx and bool(
                    mspec.get("allow_plaintext_disk_index", True)
                )
                if __package__:
                    from . import cns_storage_git as _gp_mod
                else:
                    import cns_storage_git as _gp_mod  # type: ignore[no-redef]
                store = _gp_mod.GitPlainStore(
                    mount_path,
                    mount_id=mid,
                    default_scope=m_scope,
                    allow_plaintext_disk_index=allow_disk_idx,
                )
                return store, mount_path, m_scope
            if backend_name == "companion_git":
                raw_path = mspec.get("path")
                if not isinstance(raw_path, str) or not raw_path.strip():
                    raise StorageError(f"companion_git mount {mid!r} requires a non-empty 'path'")
                mount_path = Path(raw_path).expanduser()
                if not mount_path.is_absolute():
                    mount_path = root / mount_path
                m_scope = validate_scope_id(m_scope_raw or SCOPE_REPO_PRIVATE)
                allow_disk_idx = top_allow_disk_idx and bool(
                    mspec.get("allow_plaintext_disk_index", True)
                )
                if companion_mod is None:
                    if __package__:
                        from . import cns_storage_companion_git as companion_mod
                    else:
                        import cns_storage_companion_git as companion_mod  # type: ignore[no-redef]
                if allow_disk_idx and hasattr(companion_mod, "get_companion_git_store"):
                    store = companion_mod.get_companion_git_store(
                        mount_path,
                        mount_id=mid,
                        primary_repo_root=root,
                        default_scope=m_scope,
                    )
                else:
                    store = companion_mod.CompanionGitStore(
                        mount_path,
                        mount_id=mid,
                        primary_repo_root=root,
                        default_scope=m_scope,
                        allow_plaintext_disk_index=allow_disk_idx,
                    )
                return store, store.mount_root, m_scope
            if backend_name == "sqlite_local":
                raw_db_dir = mspec.get("db_dir")
                if raw_db_dir is None:
                    raw_db_dir = mspec.get("path")
                db_dir_path: Path | None = None
                in_mem = bool(mspec.get("in_memory", False))
                if isinstance(raw_db_dir, str) and raw_db_dir.strip():
                    if raw_db_dir.strip() == ":memory:":
                        in_mem = True
                    else:
                        cand = Path(raw_db_dir.strip()).expanduser()
                        db_dir_path = cand if cand.is_absolute() else (root / cand)
                m_scope = validate_scope_id(m_scope_raw or SCOPE_REPO_PRIVATE)
                allow_disk_idx = top_allow_disk_idx and bool(
                    mspec.get("allow_plaintext_disk_index", True)
                )
                if sqlite_mod is None:
                    if __package__:
                        from . import cns_storage_sqlite as sqlite_mod
                    else:
                        import cns_storage_sqlite as sqlite_mod  # type: ignore[no-redef]
                store = sqlite_mod.SqliteLocalStore(
                    mount_id=mid,
                    repo_root=root,
                    db_dir=db_dir_path,
                    default_scope=m_scope,
                    allow_plaintext_disk_index=allow_disk_idx,
                    in_memory=in_mem,
                    lazy_open=True,
                )
                return store, None, m_scope
            if backend_name in plugin_backends:
                m_scope = validate_scope_id(m_scope_raw or SCOPE_REPO_PRIVATE)
                store = cls._instantiate_plugin_store(
                    plugin_backends[backend_name],
                    mount_id=mid,
                    root=root,
                    mspec=mspec,
                    default_scope=m_scope,
                )
                s_caps = store.capabilities()
                s_root = getattr(store, "mount_root", None) if s_caps.posix_path_backed else None
                return store, (Path(s_root) if s_root is not None else None), m_scope
            raise StorageError(f"Unknown storage backend {backend_name!r} for mount {mid!r}")

        provider = default_provider
        default_root_override: Path | None = None
        default_scope_override: ScopeId | None = None
        if isinstance(storage_cfg, Mapping):
            raw_def_sc = storage_cfg.get("default_scope")
            if isinstance(raw_def_sc, str) and raw_def_sc.strip():
                default_scope_override = validate_scope_id(raw_def_sc.strip())
        if provider is None:
            if not default_backend_val or default_backend_val == DEFAULT_BACKEND:
                if default_scope_override is not None or not top_allow_disk_idx:
                    try:
                        if __package__:
                            from . import cns_storage_git as _git_plain_mod
                        else:
                            import cns_storage_git as _git_plain_mod  # type: ignore[no-redef]
                        provider = _git_plain_mod.GitPlainStore(
                            root,
                            mount_id=DEFAULT_MOUNT,
                            default_scope=default_scope_override,
                            allow_plaintext_disk_index=top_allow_disk_idx,
                        )
                    except ImportError:
                        provider = None
                else:
                    factory = _DEFAULT_GIT_PLAIN_FACTORY
                    if factory is None:
                        try:
                            if __package__:
                                from . import cns_storage_git as _git_plain_mod
                            else:
                                import cns_storage_git as _git_plain_mod  # type: ignore[no-redef]
                            factory = getattr(_git_plain_mod, "get_git_plain_store", None)
                        except ImportError:
                            factory = None
                    if factory is not None:
                        provider = factory(root)
            else:
                default_spec = (
                    dict(storage_cfg.get("default_mount"))
                    if isinstance(storage_cfg, Mapping) and isinstance(storage_cfg.get("default_mount"), Mapping)
                    else dict(storage_cfg or {})
                    if isinstance(storage_cfg, Mapping)
                    else {}
                )
                provider, default_root_override, default_scope_override = _build_configured_store(
                    default_backend_val,
                    DEFAULT_MOUNT,
                    default_spec,
                )
        if provider is None:
            provider = _GitPlainPathOnlyMount(root)

        caps = provider.capabilities()
        if default_scope_override is not None:
            registry.register_mount(
                DEFAULT_MOUNT,
                provider,
                root_path=(default_root_override if default_root_override is not None else (root if caps.posix_path_backed else None)),
                default_scope=default_scope_override,
            )
        else:
            prov_default = getattr(provider, "_default_scope", None) or getattr(
                provider, "default_scope", None
            )
            if isinstance(prov_default, str) and prov_default.strip():
                eff_reg_default = validate_scope_id(prov_default.strip())
            elif caps.backend_id == DEFAULT_BACKEND:
                eff_reg_default = SCOPE_PUBLIC
            else:
                eff_reg_default = SCOPE_REPO_PRIVATE
            registry.register_mount(
                DEFAULT_MOUNT,
                provider,
                root_path=root if caps.posix_path_backed else None,
                default_scope=eff_reg_default,
            )

        for mid, mspec in mount_entries:
            validate_mount_id(mid)
            if mid == DEFAULT_MOUNT:
                raise StorageError(f"storage.mounts cannot override reserved mount_id {DEFAULT_MOUNT!r}")
            backend = str(mspec.get("backend") or "companion_git").strip()
            raw_epics = mspec.get("epics")
            bound_epics: tuple[str, ...] = ()
            if isinstance(raw_epics, Sequence) and not isinstance(raw_epics, (str, bytes)):
                bound_epics = tuple(str(x).strip() for x in raw_epics if str(x).strip())
            if backend == "companion_git":
                raw_cpath = mspec.get("path")
                if not isinstance(raw_cpath, str) or not raw_cpath.strip():
                    raise StorageError(f"companion_git mount {mid!r} requires a non-empty 'path'")
                hint_cpath = Path(raw_cpath.strip()).expanduser()
                if not hint_cpath.is_absolute():
                    hint_cpath = root / hint_cpath
                c_scope = validate_scope_id(mspec.get("default_scope") or SCOPE_REPO_PRIVATE)
                mspec_copy = dict(mspec)
                registry._register_lazy_mount(
                    mid,
                    lambda _b=backend, _m=mid, _s=mspec_copy: _build_configured_store(_b, _m, _s),
                    hint_root_path=hint_cpath,
                    backend_id="companion_git",
                    default_scope=c_scope,
                    epics=bound_epics,
                )
                continue
            store, m_root, m_scope = _build_configured_store(backend, mid, mspec)
            registry.register_mount(
                mid,
                store,
                root_path=m_root,
                default_scope=m_scope,
                epics=bound_epics,
            )
        return registry

    @staticmethod
    def _to_ref_impl(
        self_or_none: StoreRegistry | None,
        path_or_uri: ObjRef | Path | str,
        *,
        repo_root: Path | str | None = None,
        mount: str = DEFAULT_MOUNT,
        backend: str | None = None,
        for_write: bool = False,
    ) -> ObjRef:
        if isinstance(path_or_uri, ObjRef):
            return path_or_uri
        if isinstance(path_or_uri, str):
            if "\x00" in path_or_uri:
                raise InvalidObjRefError("Path or URI contains NUL byte")
            if "://" in path_or_uri:
                return ObjRef.from_uri(path_or_uri)

        validate_mount_id(mount)
        raw_path = Path(path_or_uri)
        base_root: Path | None = Path(repo_root) if repo_root is not None else None

        if backend is None and self_or_none is not None:
            if mount == DEFAULT_MOUNT and raw_path.is_absolute():
                posix_candidates: list[tuple[int, int, str, Path, str]] = []
                for mid, m_reg in self_or_none._mounts.items():
                    m_caps = m_reg.provider.capabilities()
                    if not m_caps.posix_path_backed or m_reg.root_path is None:
                        continue
                    try:
                        m_root_res = m_reg.root_path.expanduser().resolve()
                    except OSError:
                        continue
                    posix_candidates.append(
                        (-len(m_root_res.parts), 0 if mid != DEFAULT_MOUNT else 1, mid, m_reg.root_path, m_caps.backend_id)
                    )
                for mid, (_builder, hint_root, lazy_backend, _lscope, _lepics) in list(self_or_none._lazy_mounts.items()):
                    if hint_root is None:
                        continue
                    try:
                        m_root_res = hint_root.expanduser().resolve()
                    except OSError:
                        continue
                    posix_candidates.append(
                        (-len(m_root_res.parts), 0 if mid != DEFAULT_MOUNT else 1, mid, hint_root, lazy_backend)
                    )
                posix_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
                for _depth, _prio, mid, m_root, m_backend in posix_candidates:
                    matched = False
                    for anchor in (m_root.expanduser(), m_root.expanduser().resolve()):
                        try:
                            raw_path.relative_to(anchor)
                            matched = True
                            break
                        except ValueError:
                            continue
                    if matched:
                        resolved_m = self_or_none.get_mount(mid)
                        mount = mid
                        base_root = resolved_m.root_path if resolved_m.root_path is not None else m_root
                        backend = resolved_m.provider.capabilities().backend_id
                        break
            if backend is None:
                if self_or_none.has_mount(mount):
                    backend = self_or_none.get_mount(mount).provider.capabilities().backend_id
                else:
                    backend = DEFAULT_BACKEND
        elif backend is None:
            backend = DEFAULT_BACKEND

        validate_backend_id(backend)

        if base_root is None and self_or_none is not None:
            if self_or_none.has_mount(mount):
                base_root = self_or_none.get_mount_root(mount)
            if base_root is None:
                base_root = self_or_none.repo_root
        if base_root is None:
            raise StorageError("repo_root is required to resolve a local path to ObjRef")

        base_resolved = base_root.expanduser().resolve()
        cand_resolved = _check_confined_lexical_path(base_root, raw_path)
        rel_posix = cand_resolved.relative_to(base_resolved).as_posix()
        if not rel_posix or rel_posix == ".":
            raise InvalidObjRefError("Cannot map repository root itself to ObjRef")

        norm_key = _dual_read_meta_key(rel_posix, base_resolved, for_write=for_write)
        if self_or_none is not None and mount == DEFAULT_MOUNT and self_or_none._epic_to_mount:
            bound_mount = self_or_none.mount_for_logical_key(norm_key)
            if bound_mount is not None and bound_mount != DEFAULT_MOUNT and self_or_none.has_mount(bound_mount):
                bound_backend = self_or_none.get_mount(bound_mount).provider.capabilities().backend_id
                return ObjRef(backend=bound_backend, mount=bound_mount, logical_key=norm_key)
        return ObjRef(backend=backend, mount=mount, logical_key=norm_key)

    to_ref = _ClassOrInstanceMethod(_to_ref_impl)

    def to_local_path(self, ref: ObjRef | str) -> Path | None:
        """Return confined local :class:`Path` strictly when backend ``posix_path_backed`` is True, else ``None``."""
        parsed = parse_obj_ref(ref)
        reg = self.get_mount(parsed.mount)
        caps = reg.provider.capabilities()
        if caps.backend_id != parsed.backend:
            raise MountNotFoundError(
                f"Mount {parsed.mount!r} uses backend {caps.backend_id!r}, not {parsed.backend!r}"
            )
        if not caps.posix_path_backed:
            return None
        base_root = reg.root_path if reg.root_path is not None else self._repo_root
        if base_root is None:
            return None
        base_resolved = base_root.expanduser().resolve()
        _check_confined_lexical_path(base_resolved, Path(parsed.logical_key))
        eff_rel = _dual_read_meta_key(parsed.logical_key, base_resolved, for_write=False)
        return _check_confined_lexical_path(base_resolved, Path(eff_rel))


def validate_single_authoritative_mount_per_epic(
    epic_id: str,
    artifacts: Iterable[ObjRef | str] | Mapping[str, ObjRef | str],
    *,
    expected_mount: str | None = None,
    expected_backend: str | None = None,
) -> tuple[str, str]:
    """Assert all authoritative artifacts for an epic reside on ONE storage mount.

    Enforces the Single-Authoritative-Mount-Per-Epic invariant: an epic's
    authoritative cards, ``DECISIONS.md``, ``STATE.md``, ``claim_epoch``, and
    snapshots MUST share a single ``(backend, mount_id)``. Cross-mount links
    must use read-only ``ObjRef`` or ``depends_on_repo:`` references instead of
    splitting epic authority across stores.

    Raises :class:`ScopeViolationError` if authoritative artifacts span
    multiple mounts or conflict with ``expected_mount`` / ``expected_backend``.
    Returns the single authoritative ``(backend_id, mount_id)`` tuple.
    """
    clean_epic = str(epic_id or "").strip() or "<unknown>"
    eff_expected_mount = validate_mount_id(expected_mount) if expected_mount is not None else None
    eff_expected_backend = validate_backend_id(expected_backend) if expected_backend is not None else None

    items: list[tuple[str, ObjRef]] = []
    if isinstance(artifacts, Mapping):
        for label, raw_ref in artifacts.items():
            parsed = parse_obj_ref(
                raw_ref,
                default_backend=eff_expected_backend or DEFAULT_BACKEND,
                default_mount=eff_expected_mount or DEFAULT_MOUNT,
            )
            items.append((str(label), parsed))
    else:
        for idx, raw_ref in enumerate(artifacts):
            parsed = parse_obj_ref(
                raw_ref,
                default_backend=eff_expected_backend or DEFAULT_BACKEND,
                default_mount=eff_expected_mount or DEFAULT_MOUNT,
            )
            items.append((f"artifact[{idx}]", parsed))

    if not items:
        return (eff_expected_backend or DEFAULT_BACKEND, eff_expected_mount or DEFAULT_MOUNT)

    auth_backend = eff_expected_backend if eff_expected_backend is not None else items[0][1].backend
    auth_mount = eff_expected_mount if eff_expected_mount is not None else items[0][1].mount

    conflicts: list[str] = []
    for label, ref in items:
        if ref.mount != auth_mount or ref.backend != auth_backend:
            conflicts.append(f"{label}={ref.uri}")

    if conflicts:
        raise ScopeViolationError(
            f"Single-Authoritative-Mount-Per-Epic violation for epic {clean_epic!r}: "
            f"expected ({auth_backend}, {auth_mount}), found conflicting artifact(s): "
            f"{', '.join(conflicts[:5])}. Cross-mount links must use read-only ObjRef "
            f"or depends_on_repo: references."
        )
    return (auth_backend, auth_mount)


# ---------------------------------------------------------------------------
# Neutral Read-Only Materialized Projection Sink SPI (API v1.2)
# ---------------------------------------------------------------------------

PROJECTION_SINK_REQUIRED_METHODS: tuple[str, ...] = (
    "capabilities",
    "upsert_projection",
    "remove_projection",
    "rebuild_projection",
)

PROJECTION_FORBIDDEN_WRITE_METHODS: frozenset[str] = frozenset(
    {
        "write_cas",
        "append_record",
        "write_blob",
        "transition_bucket",
        "purge_trashed_only",
        "delete",
        "unlink",
    }
)

DEFAULT_ALLOWED_NON_CONTENT_METADATA_FIELDS: frozenset[str] = frozenset(
    {
        "epic_id",
        "card_id",
        "card_uid",
        "scope_id",
        "status",
        "owner",
        "claim_epoch",
        "priority",
        "stage",
        "depends_on",
        "updated_at",
        "event_type",
        "ts",
        "content_hash",
        "version_token",
        "bucket",
    }
)

FORBIDDEN_CONTENT_METADATA_FIELDS: frozenset[str] = frozenset(
    {
        "title",
        "body",
        "content",
        "description",
        "notes",
        "summary",
        "reason",
        "details",
        "prompt",
        "entry_text",
        "text",
        "raw",
        "secret",
        "token",
        "password",
        "payload",
        "meta",
        "data",
        "owns_paths",
    }
)


@dataclass(frozen=True)
class ProjectionSinkCapabilities:
    """Capability descriptor for a strict single-SoT read-only :class:`ProjectionSinkProvider`.

    Projection sinks are materialized read-only views (e.g., search indexes,
    analytics replicas, dashboards) and can NEVER accept authoritative writes
    or bypass ``ScopeLattice`` / ``allow_plaintext_disk_index=False`` gates.
    """

    sink_id: str
    read_only: bool = True
    supports_incremental: bool = True
    supports_rebuild: bool = True
    allowed_scopes: tuple[ScopeId, ...] = (SCOPE_PUBLIC, SCOPE_REPO_PRIVATE)
    metadata_only: bool = False
    metadata_allowlist: tuple[str, ...] = ()
    authoritative_writes: bool = False

    def __post_init__(self) -> None:
        validate_backend_id(self.sink_id)
        if not self.read_only or self.authoritative_writes:
            raise ScopeViolationError(
                f"ProjectionSink {self.sink_id!r} must be strictly read-only "
                "(read_only=True, authoritative_writes=False); split-brain dual-writes are forbidden."
            )
        norm_scopes = tuple(validate_scope_id(s) for s in self.allowed_scopes)
        if not norm_scopes:
            raise ScopeViolationError(
                f"ProjectionSink {self.sink_id!r} must declare at least one allowed ScopeId."
            )
        object.__setattr__(self, "allowed_scopes", norm_scopes)
        if self.metadata_allowlist:
            clean_allow = validate_projection_metadata_allowlist(self.metadata_allowlist)
            object.__setattr__(self, "metadata_allowlist", clean_allow)


@runtime_checkable
class ProjectionSinkProvider(Protocol):
    """Neutral read-only materialized projection sink contract (single-SoT safe)."""

    def capabilities(self) -> ProjectionSinkCapabilities: ...

    def upsert_projection(
        self,
        record: Mapping[str, Any],
        *,
        scope_id: ScopeId,
        source_ref: ObjRef | None = None,
        metadata_only: bool = False,
    ) -> dict[str, Any]: ...

    def remove_projection(
        self,
        entity_id: str,
        *,
        scope_id: ScopeId,
    ) -> dict[str, Any]: ...

    def rebuild_projection(
        self,
        records: Sequence[Mapping[str, Any]],
        *,
        scope_id: ScopeId,
        metadata_only: bool = False,
    ) -> dict[str, Any]: ...


def validate_projection_metadata_allowlist(
    allowlist: Sequence[str] | None,
    *,
    allowed_fields: AbstractSet[str] = DEFAULT_ALLOWED_NON_CONTENT_METADATA_FIELDS,
) -> tuple[str, ...]:
    """Validate an explicit non-content metadata projection field allowlist (fail-closed)."""
    if allowlist is None:
        raise ScopeViolationError(
            "Non-content metadata projection allowlist is required when allow_plaintext_disk_index=False."
        )
    if isinstance(allowlist, (str, bytes)):
        raise ScopeViolationError("metadata_allowlist must be a sequence of field names, not a string.")
    seen: list[str] = []
    for raw in allowlist:
        if not isinstance(raw, str):
            raise ScopeViolationError(f"Invalid metadata allowlist entry {raw!r}; expected string.")
        field_name = raw.strip()
        if not field_name:
            raise ScopeViolationError("Metadata allowlist entries must be non-empty strings.")
        if field_name in FORBIDDEN_CONTENT_METADATA_FIELDS:
            raise ScopeViolationError(
                f"Metadata allowlist field {field_name!r} is forbidden because it may carry plaintext content."
            )
        if field_name not in allowed_fields:
            raise ScopeViolationError(
                f"Metadata allowlist field {field_name!r} is not in the approved non-content metadata set."
            )
        if field_name not in seen:
            seen.append(field_name)
    if not seen:
        raise ScopeViolationError("Metadata projection allowlist must declare at least one approved field.")
    return tuple(seen)


def filter_projection_record_metadata(
    record: Mapping[str, Any],
    allowlist: Sequence[str],
) -> dict[str, Any]:
    """Return a copy of ``record`` containing ONLY validated non-content allowlisted fields."""
    clean_allow = validate_projection_metadata_allowlist(allowlist)
    return {k: copy.deepcopy(record[k]) for k in clean_allow if k in record}


def assert_projection_sink_read_only(
    sink: Any,
    *,
    operation: str = "write",
) -> None:
    """Refuse authoritative write-back or dual-write capabilities on a projection sink."""
    if sink is None:
        raise ScopeViolationError("Projection sink cannot be None.")
    for forbidden in PROJECTION_FORBIDDEN_WRITE_METHODS:
        if callable(getattr(sink, forbidden, None)):
            raise ScopeViolationError(
                f"Projection sink exposes forbidden authoritative write method {forbidden!r}; "
                "projection sinks must be strictly read-only single-SoT views."
            )
    caps_fn = getattr(sink, "capabilities", None)
    if not callable(caps_fn):
        raise ScopeViolationError(f"Projection sink missing capabilities() for {operation}.")
    caps = caps_fn()
    if not isinstance(caps, ProjectionSinkCapabilities):
        raise ScopeViolationError(
            f"Projection sink capabilities() must return ProjectionSinkCapabilities, got {type(caps).__name__}."
        )
    if not caps.read_only or caps.authoritative_writes:
        raise ScopeViolationError(
            f"Projection sink {caps.sink_id!r} refuses {operation}: authoritative writes are forbidden."
        )


def check_projection_sink_admissibility(
    *,
    sink_caps: ProjectionSinkCapabilities,
    record_scope: ScopeId,
    source_allow_plaintext_disk_index: bool = True,
    manifest_metadata_allowlist: Sequence[str] | None = None,
    lattice: ScopeLattice = DEFAULT_SCOPE_LATTICE,
    is_write_back: bool = False,
) -> tuple[bool, str, tuple[str, ...]]:
    """Enforce single-SoT read-only, ``ScopeLattice``, and ``allow_plaintext_disk_index=False`` rules.

    Returns ``(allowed, verdict, effective_metadata_allowlist)``.
    When ``verdict == "allow_metadata_only"``, callers MUST filter records through
    :func:`filter_projection_record_metadata` with ``effective_metadata_allowlist``.
    """
    if is_write_back or not sink_caps.read_only or sink_caps.authoritative_writes:
        return (False, "deny_projection_write_back", ())

    rec_scope = validate_scope_id(record_scope)
    if not any(rec_scope == s or lattice.leq(rec_scope, s) for s in sink_caps.allowed_scopes):
        return (False, "deny_scope_lattice", ())

    eff_allow_raw: Sequence[str] | None = None
    if manifest_metadata_allowlist is not None:
        eff_allow_raw = manifest_metadata_allowlist
    elif sink_caps.metadata_allowlist:
        eff_allow_raw = sink_caps.metadata_allowlist

    if not source_allow_plaintext_disk_index:
        if eff_allow_raw is None:
            return (False, "deny_plaintext_projection_disallowed", ())
        try:
            validated_allow = validate_projection_metadata_allowlist(eff_allow_raw)
        except ScopeViolationError:
            return (False, "deny_plaintext_projection_disallowed", ())
        return (True, "allow_metadata_only", validated_allow)

    if sink_caps.metadata_only:
        if eff_allow_raw is None:
            return (False, "deny_metadata_allowlist_missing", ())
        try:
            validated_allow = validate_projection_metadata_allowlist(eff_allow_raw)
        except ScopeViolationError:
            return (False, "deny_metadata_allowlist_invalid", ())
        return (True, "allow_metadata_only", validated_allow)

    return (True, "allow_full_projection", ())


__all__ = [
    "AppendResult",
    "ArtifactEntry",
    "ArtifactLockedError",
    "ArtifactMeta",
    "ArtifactNotFoundError",
    "ArtifactRedactedError",
    "ArtifactStoreProvider",
    "CNS_URI_SCHEME",
    "CORE_SCOPE_TIERS",
    "CREATE_IF_ABSENT",
    "DEFAULT_ALLOWED_NON_CONTENT_METADATA_FIELDS",
    "DEFAULT_BACKEND",
    "DEFAULT_MAX_ARTIFACT_BYTES",
    "DEFAULT_MOUNT",
    "DEFAULT_SCOPE_LATTICE",
    "ExpectedVersion",
    "FORBIDDEN_CONTENT_METADATA_FIELDS",
    "InvalidObjRefError",
    "Locked",
    "MULTI_SCOPE_VISIBILITY_OPS",
    "MULTI_SCOPE_VISIBILITY_RELATIONS",
    "MULTI_SCOPE_VISIBILITY_TIERS",
    "MULTI_SCOPE_VISIBILITY_VERDICTS",
    "MountNotFoundError",
    "MountRegistration",
    "ObjRef",
    "PROJECTION_FORBIDDEN_WRITE_METHODS",
    "PROJECTION_SINK_REQUIRED_METHODS",
    "PURGE_ALLOWED_GATE_VERDICT",
    "PathEscapeError",
    "ProjectionSinkCapabilities",
    "ProjectionSinkProvider",
    "ReadResult",
    "Readable",
    "Redacted",
    "SCOPE_LOCAL_PRIVATE",
    "SCOPE_PUBLIC",
    "SCOPE_REPO_PRIVATE",
    "ScopeId",
    "ScopeLattice",
    "ScopeViolationError",
    "StatResult",
    "StorageError",
    "StoreCapabilities",
    "StoreRegistry",
    "UNCONDITIONAL",
    "UnsupportedCapabilityError",
    "VersionConflictError",
    "ViewerContext",
    "WriteResult",
    "allow_split_engine_writes",
    "assert_projection_sink_read_only",
    "check_projection_sink_admissibility",
    "compute_viewer_clearance_hash",
    "evaluate_multi_scope_visibility_gate",
    "extract_epic_meta_prefix",
    "filter_projection_record_metadata",
    "from_uri",
    "is_relocation_control_key",
    "is_split_control_key",
    "is_split_engine_write_allowed",
    "is_valid_scope_id",
    "normalize_scope_id",
    "parse_obj_ref",
    "register_default_git_plain_factory",
    "to_uri",
    "unwrap_readable",
    "validate_backend_id",
    "validate_logical_key",
    "validate_mount_id",
    "validate_projection_metadata_allowlist",
    "validate_purge_trashed_only",
    "validate_scope_id",
    "validate_single_authoritative_mount_per_epic",
]
