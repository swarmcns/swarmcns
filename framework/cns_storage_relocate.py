"""Safe Authoritative Mount Relocation Engine (Storage Substrate SPI v1.2).

Pure Python standard-library module (+ lazy ``yaml`` serialization only on
config cutover) implementing non-destructive, fail-closed epic/stream
relocation across ``git_plain``, ``companion_git``, ``sqlite_local``, and any
``swarmcns.plugins`` :class:`ArtifactStoreProvider`.

Zero raw file IO calls: every artifact, marker, tombstone, and config read or
write flows strictly through :class:`ArtifactStoreProvider` (never ``open()``,
``write_text()``, ``unlink()``, or ``shutil``). Zero ``sqlite3`` or
``importlib.metadata`` imports at module load time.

4-phase fail-closed state machine (mirrored by ``MountRelocationGateMatrix.lean``):
  1. ``QUIESCE`` — acquire canonical lexicographic mount mutexes via
     :func:`acquire_multi_mount_mutexes`, verify zero active claims/TTL leases
     on source, and mark source read-only (``relocating_to``).
  2. ``COPY_AND_VERIFY`` — stream every card, decision, log, blob, and
     snapshot through ``ArtifactStoreProvider`` / ``SnapshotProvider`` to the
     target mount, verify 100% object-count and SHA-256 content parity, and
     abort leaving source intact on any mismatch.
  3. ``ATOMIC_CUTOVER`` — update the epic/stream mount binding in
     ``cns/cns_repo_config.yaml`` atomically via CAS and record a tracked
     ``relocated_to.json`` tombstone on the old mount.
  4. ``POST_CUTOVER`` — NEVER autonomously delete source files (default leaves
     source read-only; ``--archive-source`` uses reversible
     ``transition_bucket``), emit exact manual cleanup steps, and invoke
     registered ``relocation_hooks``.
"""

from __future__ import annotations

import argparse
import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Iterator, Mapping, Sequence

if __package__:
    from . import cns_config
    from .cns_storage import (
        ArtifactEntry,
        ArtifactNotFoundError,
        ArtifactStoreProvider,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        Locked,
        MountNotFoundError,
        ObjRef,
        Readable,
        Redacted,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        ScopeViolationError,
        StorageError,
        StoreRegistry,
        UNCONDITIONAL,
        ViewerContext,
        validate_mount_id,
        validate_single_authoritative_mount_per_epic,
    )
    from .cns_storage_leases import (
        LeaseCapabilities,
        LeaseProvider,
        MutexHandle,
        MutexScope,
        SnapshotProvider,
        VALID_MUTEX_SCOPES,
        acquire_multi_mount_mutexes,
    )
else:  # pragma: no cover - direct framework/ import path
    import cns_config  # type: ignore[no-redef]
    from cns_storage import (  # type: ignore[no-redef]
        ArtifactEntry,
        ArtifactNotFoundError,
        ArtifactStoreProvider,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        Locked,
        MountNotFoundError,
        ObjRef,
        Readable,
        Redacted,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        ScopeViolationError,
        StorageError,
        StoreRegistry,
        UNCONDITIONAL,
        ViewerContext,
        validate_mount_id,
        validate_single_authoritative_mount_per_epic,
    )
    from cns_storage_leases import (  # type: ignore[no-redef]
        LeaseCapabilities,
        LeaseProvider,
        MutexHandle,
        MutexScope,
        SnapshotProvider,
        VALID_MUTEX_SCOPES,
        acquire_multi_mount_mutexes,
    )


MOUNT_RELOCATION_GATE_DECISIONS: tuple[str, ...] = (
    "deny_split_mount_epic",
    "deny_invalid_or_same_mount",
    "deny_mutex_order",
    "deny_active_lease",
    "deny_source_not_quiesced",
    "deny_parity_mismatch",
    "deny_cutover_not_atomic",
    "deny_destructive_cleanup",
    "allow_relocate",
)

RELOCATING_MARKER_FILENAME = ".relocating_to.json"
RELOCATED_TOMBSTONE_FILENAME = "relocated_to.json"
RELOCATED_ARCHIVE_ROOT = ".cns-local/relocated_archive"

_SKIP_FILENAMES: frozenset[str] = frozenset(
    {
        ".cns.lock",
        RELOCATING_MARKER_FILENAME,
        RELOCATED_TOMBSTONE_FILENAME,
    }
)

_INPROC_MOUNT_LOCKS_GUARD = threading.Lock()
_INPROC_MOUNT_LOCKS: dict[str, threading.RLock] = {}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def evaluate_mount_relocation_gate(
    single_mount_valid: bool,
    target_mount_valid: bool,
    mutex_order_monotonic: bool,
    no_active_leases: bool,
    source_quiesced: bool,
    parity_verified: bool,
    cutover_atomic: bool,
    no_destructive_cleanup: bool,
) -> str:
    """Pure 256-state finite decision gate mirroring ``MountRelocationGateMatrix.lean`` (#106).

    Exact positional booleans match the Lean 4 specification:
      1. ``single_mount_valid`` — epic/stream has a single authoritative mount.
      2. ``target_mount_valid`` — target mount is valid, registered, and distinct from source.
      3. ``mutex_order_monotonic`` — mount mutexes acquired strictly in lexicographic order.
      4. ``no_active_leases`` — zero active claims or TTL leases held on source.
      5. ``source_quiesced`` — source marked read-only (``relocating_to``).
      6. ``parity_verified`` — 100% object-count and SHA-256 content parity verified.
      7. ``cutover_atomic`` — repo config binding + ``relocated_to`` tombstone committed.
      8. ``no_destructive_cleanup`` — zero autonomous source file deletions.
    """
    if not bool(single_mount_valid):
        return "deny_split_mount_epic"
    if not bool(target_mount_valid):
        return "deny_invalid_or_same_mount"
    if not bool(mutex_order_monotonic):
        return "deny_mutex_order"
    if not bool(no_active_leases):
        return "deny_active_lease"
    if not bool(source_quiesced):
        return "deny_source_not_quiesced"
    if not bool(parity_verified):
        return "deny_parity_mismatch"
    if not bool(cutover_atomic):
        return "deny_cutover_not_atomic"
    if not bool(no_destructive_cleanup):
        return "deny_destructive_cleanup"
    return "allow_relocate"


@dataclass(frozen=True)
class RelocationObjectDigest:
    """Per-object parity receipt recorded during ``COPY_AND_VERIFY``."""

    logical_key: str
    scope_id: ScopeId
    size_bytes: int
    sha256: str
    is_binary: bool = False


@dataclass(frozen=True)
class RelocationResult:
    """Structured result emitted by :func:`relocate_mount`."""

    ok: bool
    decision: str
    dry_run: bool
    epic_id: str
    prefix: str
    source_mount: str
    source_backend: str
    target_mount: str
    target_backend: str
    phases_completed: tuple[str, ...] = ()
    object_count: int = 0
    verified_count: int = 0
    snapshot_count: int = 0
    source_manifest_sha256: str = ""
    target_manifest_sha256: str = ""
    archived_source_count: int = 0
    config_path: str = ""
    tombstone_ref: str = ""
    active_leases: tuple[str, ...] = ()
    manual_cleanup_steps: tuple[str, ...] = ()
    hook_summary: Mapping[str, Any] = field(default_factory=dict)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "decision": self.decision,
            "dry_run": self.dry_run,
            "epic_id": self.epic_id,
            "prefix": self.prefix,
            "source_mount": self.source_mount,
            "source_backend": self.source_backend,
            "target_mount": self.target_mount,
            "target_backend": self.target_backend,
            "phases_completed": list(self.phases_completed),
            "object_count": self.object_count,
            "verified_count": self.verified_count,
            "snapshot_count": self.snapshot_count,
            "source_manifest_sha256": self.source_manifest_sha256,
            "target_manifest_sha256": self.target_manifest_sha256,
            "archived_source_count": self.archived_source_count,
            "config_path": self.config_path,
            "tombstone_ref": self.tombstone_ref,
            "active_leases": list(self.active_leases),
            "manual_cleanup_steps": list(self.manual_cleanup_steps),
            "hook_summary": dict(self.hook_summary),
            "reason": self.reason,
        }


class _InProcessMountMutexProvider:
    """Lightweight in-process ``LeaseProvider`` shim for dry-runs or non-lease plugins."""

    def __init__(self, mount_id: str) -> None:
        self._mount_id = validate_mount_id(mount_id)
        self._caps = LeaseCapabilities(
            supports_fencing_tokens=False,
            supports_ttl=False,
            supports_remote_cas=False,
            authoritative_clock="local_monotonic",
            lock_granularity="file",
            lock_kind="os_lockfile",
        )

    def capabilities(self) -> LeaseCapabilities:
        return self._caps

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
        lock_key = f"{mid}:{scope}:{key}"
        with _INPROC_MOUNT_LOCKS_GUARD:
            lock = _INPROC_MOUNT_LOCKS.setdefault(lock_key, threading.RLock())
        with lock:
            yield MutexHandle(
                mount_id=mid,
                scope=scope,
                key=str(key),
                shared=bool(shared),
                lock_kind="os_lockfile",
                acquired_at_epoch=time.time(),
            )

    def acquire(self, *args: Any, **kwargs: Any) -> Any:
        raise StorageError("In-process relocation mutex shim does not support TTL leases.")

    def renew(self, *args: Any, **kwargs: Any) -> Any:
        raise StorageError("In-process relocation mutex shim does not support TTL leases.")

    def release(self, *args: Any, **kwargs: Any) -> Any:
        raise StorageError("In-process relocation mutex shim does not support TTL leases.")

    def inspect(self, resource: ObjRef) -> None:
        return None

    def revoke(self, *args: Any, **kwargs: Any) -> Any:
        raise StorageError("In-process relocation mutex shim does not support TTL leases.")

    def fence_check(self, *args: Any, **kwargs: Any) -> Any:
        raise StorageError("In-process relocation mutex shim does not support TTL leases.")


def _default_admin_viewer() -> ViewerContext:
    return ViewerContext(
        viewer_id="cns_storage_relocate",
        visible=frozenset({SCOPE_PUBLIC, SCOPE_REPO_PRIVATE, SCOPE_LOCAL_PRIVATE}),
    )


def _compute_manifest_sha256(digests: Sequence[RelocationObjectDigest]) -> str:
    """Compute canonical SHA-256 digest over sorted ``(logical_key, sha256, size_bytes)`` tuples."""
    payload = "\n".join(
        f"{d.logical_key}|{d.sha256}|{d.size_bytes}"
        for d in sorted(digests, key=lambda item: item.logical_key)
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _resolve_epic_prefix(repo_root: Path, epic_or_stream: str) -> tuple[str, str]:
    """Normalize ``epic_or_stream`` into ``(prefix, epic_id)``."""
    raw = str(epic_or_stream or "").replace("\\", "/").strip().strip("/")
    if not raw or ".." in raw.split("/"):
        raise ValueError(f"Invalid epic_or_stream identifier: {epic_or_stream!r}")
    if "/" not in raw:
        if (repo_root / "specs" / raw).is_dir():
            return (f"specs/{raw}", raw)
        if (repo_root / raw).is_dir():
            return (raw, raw)
        return (f"specs/{raw}", raw)
    epic_id = raw.rsplit("/", 1)[-1]
    return (raw, epic_id)


def _meta_dir_rel_for_prefix(repo_root: Path, prefix: str, source_root: Path | None) -> str:
    base = source_root if source_root is not None else repo_root
    cand = base / prefix
    if (cand / "_cns").is_dir():
        return f"{prefix}/_cns"
    return f"{prefix}/_cns"


def _read_repo_config_via_spi(
    repo_root: Path,
    default_store: ArtifactStoreProvider,
    viewer: ViewerContext,
) -> tuple[str, dict[str, Any], str]:
    """Read ``cns/cns_repo_config.yaml`` through ``ArtifactStoreProvider`` (zero raw IO)."""
    cfg_path = cns_config.resolve_repo_config_file(repo_root)
    if cfg_path is not None:
        try:
            rel = cfg_path.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            rel = "cns/cns_repo_config.yaml"
    else:
        rel = "cns/cns_repo_config.yaml"

    caps = default_store.capabilities()
    ref = ObjRef(backend=caps.backend_id, mount=DEFAULT_MOUNT, logical_key=rel)
    try:
        res = default_store.read(ref, viewer=viewer)
    except Exception:  # noqa: BLE001
        return (rel, {}, "")
    if isinstance(res, Readable):
        text = res.as_text()
        loaded = cns_config.yaml_safe_load(text) if text.strip() else {}
        data = dict(loaded) if isinstance(loaded, dict) else {}
        return (rel, data, res.version_token)
    return (rel, {}, "")


def _detect_source_mount_from_config(
    cfg: Mapping[str, Any],
    epic_id: str,
    prefix: str,
) -> str:
    storage_cfg = cfg.get("storage")
    if not isinstance(storage_cfg, Mapping):
        return DEFAULT_MOUNT
    mounts = storage_cfg.get("mounts")
    if not isinstance(mounts, Mapping):
        return DEFAULT_MOUNT
    for mid, mspec in sorted(mounts.items()):
        if not isinstance(mspec, Mapping):
            continue
        epics = mspec.get("epics")
        if isinstance(epics, (list, tuple, set)):
            norm = {str(x).strip() for x in epics}
            if epic_id in norm or prefix in norm:
                return str(mid)
    return DEFAULT_MOUNT


def _parse_front_matter_minimal(text: str) -> dict[str, Any]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    raw = text[3:end].strip()
    if not raw:
        return {}
    try:
        loaded = cns_config.yaml_safe_load(raw)
        return dict(loaded) if isinstance(loaded, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _resolve_lease_provider_for_mount(
    mount_id: str,
    provider: ArtifactStoreProvider,
    mount_root: Path | None,
    *,
    repo_root: Path,
    prefix: str,
    dry_run: bool,
    explicit_providers: Mapping[str, LeaseProvider] | None = None,
) -> LeaseProvider:
    """Resolve an appropriate :class:`LeaseProvider` for ``mount_id`` without mutating dry-run targets."""
    if explicit_providers and mount_id in explicit_providers:
        return explicit_providers[mount_id]

    if dry_run:
        return _InProcessMountMutexProvider(mount_id)

    lp_fn = getattr(provider, "lease_provider", None)
    if callable(lp_fn):
        lp = lp_fn()
        if isinstance(lp, LeaseProvider):
            return lp

    caps = provider.capabilities()
    if caps.backend_id == DEFAULT_BACKEND and mount_root is not None:
        epic_dir = mount_root / prefix
        if epic_dir.is_dir():
            if __package__:
                from .cns_storage_leases import GitPlainLeaseProvider
            else:  # pragma: no cover - direct framework/ import path
                from cns_storage_leases import GitPlainLeaseProvider  # type: ignore[no-redef]
            return GitPlainLeaseProvider(mount_root, mount_id=mount_id)

    if caps.backend_id == "companion_git" and mount_root is not None:
        epic_dir = mount_root / prefix
        if epic_dir.is_dir():
            if __package__:
                from .cns_storage_companion_git import CompanionGitLeaseProvider
            else:  # pragma: no cover - direct framework/ import path
                from cns_storage_companion_git import CompanionGitLeaseProvider  # type: ignore[no-redef]
            return CompanionGitLeaseProvider(mount_root, mount_id=mount_id, primary_repo_root=repo_root)

    return _InProcessMountMutexProvider(mount_id)


def _key_for_mount(mount_id: str, mount_root: Path | None, prefix: str) -> str:
    if mount_root is not None and (mount_root / prefix).is_dir():
        return str(mount_root / prefix)
    return f"{mount_id}:{prefix}"


def _read_artifact_bytes(
    provider: ArtifactStoreProvider,
    ref: ObjRef,
    *,
    viewer: ViewerContext,
    is_binary: bool,
) -> tuple[bytes, ScopeId]:
    if is_binary:
        try:
            res = provider.read_blob(ref, viewer=viewer)
        except ArtifactNotFoundError:
            res = provider.read(ref, viewer=viewer)
    else:
        res = provider.read(ref, viewer=viewer)
    if isinstance(res, Readable):
        return (res.as_bytes(), res.scope_id)
    if isinstance(res, Locked):
        raise ScopeViolationError(f"Cannot relocate locked artifact {ref.uri}: {res.reason}")
    if isinstance(res, Redacted):
        raise ScopeViolationError(f"Cannot relocate redacted artifact {ref.uri}: {res.reason}")
    raise StorageError(f"Unexpected read result for {ref.uri}: {type(res).__name__}")


def _write_artifact_bytes(
    provider: ArtifactStoreProvider,
    ref: ObjRef,
    data: bytes,
    *,
    scope_id: ScopeId,
    is_binary: bool,
) -> None:
    if is_binary:
        provider.write_blob(ref, data, expected_version=UNCONDITIONAL, scope_id=scope_id)
    else:
        try:
            payload: str | bytes = data.decode("utf-8")
        except UnicodeDecodeError:
            payload = data
        provider.write_cas(ref, payload, expected_version=UNCONDITIONAL, scope_id=scope_id)


def _collect_active_leases(
    epic_id: str,
    entries: Sequence[ArtifactEntry],
    payload_by_key: Mapping[str, bytes],
    *,
    source_lease_provider: LeaseProvider | None,
    source_backend: str,
    source_mount: str,
) -> list[str]:
    """Detect any active card claim or active TTL lease on the source mount."""
    active: list[str] = []
    seen_cards: set[str] = set()
    for entry in entries:
        key = entry.ref.logical_key
        if "/work/" not in key or not key.endswith(".md"):
            continue
        raw = payload_by_key.get(key)
        if raw is None:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        fm = _parse_front_matter_minimal(text)
        card_id = str(fm.get("id") or Path(key).stem).strip()
        if not card_id:
            continue
        seen_cards.add(card_id)
        status = str(fm.get("status") or "").strip().lower()
        owner = str(fm.get("owner") or fm.get("agent") or "").strip()
        if status == "in_progress" and owner:
            active.append(f"claim:{epic_id}/{card_id} (holder={owner})")

    if source_lease_provider is not None:
        lp_caps = source_lease_provider.capabilities()
        if lp_caps.supports_ttl:
            for card_id in sorted(seen_cards):
                lease_ref = ObjRef(backend=source_backend, mount=source_mount, logical_key=f"{epic_id}/{card_id}")
                try:
                    rec = source_lease_provider.inspect(lease_ref)
                except Exception:  # noqa: BLE001
                    rec = None
                if rec is not None and rec.is_active():
                    active.append(f"ttl_lease:{epic_id}/{card_id} (holder={rec.holder})")
    return sorted(set(active))


def _update_config_binding(
    cfg: Mapping[str, Any],
    *,
    epic_id: str,
    source_mount: str,
    target_mount: str,
    source_backend: str,
    target_backend: str,
) -> dict[str, Any]:
    """Return a validated copy of ``cfg`` moving ``epic_id``'s binding to ``target_mount``."""
    out = dict(cfg)
    storage_cfg = dict(out.get("storage")) if isinstance(out.get("storage"), dict) else {}
    mounts_cfg = dict(storage_cfg.get("mounts")) if isinstance(storage_cfg.get("mounts"), dict) else {}

    if source_mount != DEFAULT_MOUNT and isinstance(mounts_cfg.get(source_mount), dict):
        src_entry = dict(mounts_cfg[source_mount])
        src_epics = [str(x).strip() for x in (src_entry.get("epics") or []) if str(x).strip() and str(x).strip() != epic_id]
        src_entry["epics"] = sorted(set(src_epics))
        mounts_cfg[source_mount] = src_entry

    if target_mount != DEFAULT_MOUNT:
        tgt_entry = dict(mounts_cfg.get(target_mount)) if isinstance(mounts_cfg.get(target_mount), dict) else {"backend": target_backend}
        tgt_epics = [str(x).strip() for x in (tgt_entry.get("epics") or []) if str(x).strip()]
        if epic_id not in tgt_epics:
            tgt_epics.append(epic_id)
        tgt_entry["epics"] = sorted(set(tgt_epics))
        mounts_cfg[target_mount] = tgt_entry

    storage_cfg["mounts"] = mounts_cfg
    out["storage"] = storage_cfg

    errs = cns_config.validate_storage_config(out)
    if errs:
        raise StorageError(f"Updated storage config failed validation: {'; '.join(errs)}")
    return out


def _invoke_relocation_hooks_if_active(repo_root: Path, event: Mapping[str, Any]) -> dict[str, Any]:
    """Invoke ``relocation_hooks`` ONLY when configured or already loaded (zero Tier-0 overhead)."""
    loaded = sys.modules.get("cns_extensions") or sys.modules.get(
        f"{__package__}.cns_extensions" if __package__ else ""
    )
    if loaded is None:
        return {"ok": True, "invoked": 0, "skipped_tier0": True}
    try:
        if not loaded.has_relocation_hooks():
            return {"ok": True, "invoked": 0, "skipped_tier0": True}
        return loaded.run_relocation_hooks(event, repo_root=repo_root)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "invoked": 0, "error": type(exc).__name__, "reason": str(exc)}


def _build_manual_cleanup_steps(
    repo_root: Path,
    prefix: str,
    source_mount: str,
    target_mount: str,
    *,
    archived: bool,
    suppress_source_markers: bool = False,
) -> tuple[str, ...]:
    if suppress_source_markers:
        if archived:
            return (
                "Verify all relocated artifacts on the destination mount before retiring the opaque source archive.",
                f"Inspect reversible archive under {repo_root / RELOCATED_ARCHIVE_ROOT / f'{source_mount}_opaque' / prefix}.",
                "Permanent removal is never automatic; run manual cleanup only after independent verification.",
            )
        return (
            f"Source mount '{source_mount}' remains read-only with destination pointers suppressed (opaque marker only).",
            "Verify destination parity and re-run `cns ready`, `cns find`, `cns recall`, and `cns validate --strict`.",
            "To reversibly archive the old source without deleting files, re-run with `--archive-source` or move manually after review.",
        )
    if archived:
        return (
            f"Verify all relocated artifacts on mount '{target_mount}' before retiring archive.",
            f"Inspect reversible archive under {repo_root / RELOCATED_ARCHIVE_ROOT / f'{source_mount}_to_{target_mount}' / prefix}.",
            "Permanent removal is never automatic; run manual cleanup only after independent verification.",
        )
    return (
        f"Source mount '{source_mount}' remains intact and read-only (tombstone at {prefix}/_cns/{RELOCATED_TOMBSTONE_FILENAME}).",
        f"Verify target mount '{target_mount}' parity and re-run `cns ready`, `cns find`, `cns recall`, and `cns validate --strict`.",
        f"To reversibly archive the old source without deleting files, re-run with `--archive-source` or move manually after review.",
    )


def _should_skip_entry(logical_key: str) -> bool:
    name = logical_key.rsplit("/", 1)[-1]
    return name in _SKIP_FILENAMES


def relocate_mount(
    repo_root: Path | str,
    epic_or_stream: str,
    *,
    to_mount: str,
    from_mount: str | None = None,
    dry_run: bool = True,
    archive_source: bool = False,
    registry: StoreRegistry | None = None,
    lease_providers: Mapping[str, LeaseProvider] | None = None,
    source_snapshot_provider: SnapshotProvider | None = None,
    target_snapshot_provider: SnapshotProvider | None = None,
    extra_authoritative_refs: Sequence[ObjRef | str] = (),
    viewer: ViewerContext | None = None,
    suppress_source_markers: bool = False,
    _allow_destructive_cleanup: bool = False,
    _parity_fault_injector: Callable[[dict[str, bytes]], None] | None = None,
) -> RelocationResult:
    """Safely relocate an authoritative epic/stream from its source mount to ``to_mount``.

    Implements the strict fail-closed 4-phase state machine:
      ``QUIESCE`` -> ``COPY_AND_VERIFY`` -> ``ATOMIC_CUTOVER`` -> ``POST_CUTOVER``.

    Never deletes source files autonomously.
    """
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _default_admin_viewer()
    prefix, epic_id = _resolve_epic_prefix(root, epic_or_stream)

    if _allow_destructive_cleanup:
        verdict = evaluate_mount_relocation_gate(True, True, True, True, True, True, True, False)
        return RelocationResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            epic_id=epic_id,
            prefix=prefix,
            source_mount=from_mount or DEFAULT_MOUNT,
            source_backend="",
            target_mount=str(to_mount or ""),
            target_backend="",
            reason="Autonomous destructive cleanup of source mount is forbidden.",
        )

    eff_registry = registry if registry is not None else StoreRegistry.for_repo(root)
    default_store = eff_registry.get_provider(DEFAULT_MOUNT)
    cfg_rel, cfg_data, cfg_ver = _read_repo_config_via_spi(root, default_store, eff_viewer)

    src_mount_raw = from_mount if from_mount is not None else _detect_source_mount_from_config(cfg_data, epic_id, prefix)
    try:
        src_mount = validate_mount_id(src_mount_raw)
        tgt_mount = validate_mount_id(to_mount)
    except Exception as exc:  # noqa: BLE001
        verdict = evaluate_mount_relocation_gate(True, False, True, True, True, True, True, True)
        return RelocationResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            epic_id=epic_id,
            prefix=prefix,
            source_mount=str(src_mount_raw),
            source_backend="",
            target_mount=str(to_mount),
            target_backend="",
            reason=f"Invalid mount identifier: {exc}",
        )

    if src_mount == tgt_mount or not eff_registry.has_mount(src_mount) or not eff_registry.has_mount(tgt_mount):
        verdict = evaluate_mount_relocation_gate(True, False, True, True, True, True, True, True)
        reason = (
            f"Source and target mount must differ (both {src_mount!r})."
            if src_mount == tgt_mount
            else f"Mount not registered (source={src_mount!r} present={eff_registry.has_mount(src_mount)}, target={tgt_mount!r} present={eff_registry.has_mount(tgt_mount)})."
        )
        return RelocationResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            epic_id=epic_id,
            prefix=prefix,
            source_mount=src_mount,
            source_backend="",
            target_mount=tgt_mount,
            target_backend="",
            reason=reason,
        )

    src_reg = eff_registry.get_mount(src_mount)
    tgt_reg = eff_registry.get_mount(tgt_mount)
    src_store = src_reg.provider
    tgt_store = tgt_reg.provider
    src_caps = src_store.capabilities()
    tgt_caps = tgt_store.capabilities()

    raw_entries = src_store.list_refs(prefix, viewer=eff_viewer, recursive=True)
    entries = [e for e in sorted(raw_entries, key=lambda x: x.ref.logical_key) if not _should_skip_entry(e.ref.logical_key)]

    # Enforce strict Single-Authoritative-Mount-Per-Epic invariant.
    auth_refs: list[ObjRef | str] = [e.ref for e in entries]
    auth_refs.extend(extra_authoritative_refs)
    try:
        validate_single_authoritative_mount_per_epic(
            epic_id,
            auth_refs,
            expected_mount=src_mount,
            expected_backend=src_caps.backend_id,
        )
    except ScopeViolationError as exc:
        verdict = evaluate_mount_relocation_gate(False, True, True, True, True, True, True, True)
        return RelocationResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            epic_id=epic_id,
            prefix=prefix,
            source_mount=src_mount,
            source_backend=src_caps.backend_id,
            target_mount=tgt_mount,
            target_backend=tgt_caps.backend_id,
            reason=str(exc),
        )

    if not entries:
        return RelocationResult(
            ok=False,
            decision="deny_invalid_or_same_mount",
            dry_run=dry_run,
            epic_id=epic_id,
            prefix=prefix,
            source_mount=src_mount,
            source_backend=src_caps.backend_id,
            target_mount=tgt_mount,
            target_backend=tgt_caps.backend_id,
            reason=f"No authoritative artifacts found under prefix {prefix!r} on mount {src_mount!r}.",
        )

    # Resolve lease providers & canonical lexicographic mount order.
    ordered_mounts = sorted([src_mount, tgt_mount])
    lp_map: dict[str, LeaseProvider] = {
        src_mount: _resolve_lease_provider_for_mount(
            src_mount,
            src_store,
            src_reg.root_path,
            repo_root=root,
            prefix=prefix,
            dry_run=dry_run,
            explicit_providers=lease_providers,
        ),
        tgt_mount: _resolve_lease_provider_for_mount(
            tgt_mount,
            tgt_store,
            tgt_reg.root_path,
            repo_root=root,
            prefix=prefix,
            dry_run=dry_run,
            explicit_providers=lease_providers,
        ),
    }

    phases_completed: list[str] = []
    meta_rel = _meta_dir_rel_for_prefix(root, prefix, src_reg.root_path)
    marker_ref = ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=f"{meta_rel}/{RELOCATING_MARKER_FILENAME}")
    tombstone_ref = ObjRef(backend=tgt_caps.backend_id, mount=tgt_mount, logical_key=f"{meta_rel}/{RELOCATED_TOMBSTONE_FILENAME}")
    src_tombstone_ref = ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=f"{meta_rel}/{RELOCATED_TOMBSTONE_FILENAME}")

    with acquire_multi_mount_mutexes(
        lp_map,
        ordered_mounts,
        "epic",
        key_for_mount=lambda mid: _key_for_mount(
            mid,
            src_reg.root_path if mid == src_mount else tgt_reg.root_path,
            prefix,
        ),
        shared=dry_run,
    ):
        # ------------------------------------------------------------------
        # Phase (a): QUIESCE
        # ------------------------------------------------------------------
        payload_by_key: dict[str, bytes] = {}
        src_digests: list[RelocationObjectDigest] = []
        for entry in entries:
            data, sc_id = _read_artifact_bytes(
                src_store,
                entry.ref,
                viewer=eff_viewer,
                is_binary=entry.is_binary,
            )
            payload_by_key[entry.ref.logical_key] = data
            src_digests.append(
                RelocationObjectDigest(
                    logical_key=entry.ref.logical_key,
                    scope_id=sc_id,
                    size_bytes=len(data),
                    sha256=hashlib.sha256(data).hexdigest(),
                    is_binary=entry.is_binary,
                )
            )

        active_leases = _collect_active_leases(
            epic_id,
            entries,
            payload_by_key,
            source_lease_provider=lp_map.get(src_mount),
            source_backend=src_caps.backend_id,
            source_mount=src_mount,
        )
        for mdir in ("_cns", "_eos"):
            split_key = f"{prefix}/{mdir}/.splitting_to.json" if prefix else f"{mdir}/.splitting_to.json"
            split_ref = ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=split_key)
            try:
                split_res = src_store.read(split_ref, viewer=eff_viewer)
            except ArtifactNotFoundError:
                continue
            except Exception:  # noqa: BLE001
                active_leases.append(f"corrupt_split_journal:{split_key}")
                continue
            if not isinstance(split_res, Readable):
                active_leases.append(f"locked_split_journal:{split_key}")
                continue
            try:
                split_doc = json.loads(split_res.as_text())
            except Exception:  # noqa: BLE001
                active_leases.append(f"corrupt_split_journal:{split_key}")
                continue
            if isinstance(split_doc, Mapping):
                s_state = str(split_doc.get("state") or "").strip().lower()
                if split_doc.get("read_only") is True or s_state in ("splitting", "quiesced"):
                    active_leases.append(f"split_journal:{split_key} (state={s_state or 'splitting'})")
            else:
                active_leases.append(f"corrupt_split_journal:{split_key}")
        active_leases = sorted(set(active_leases))
        if active_leases:
            verdict = evaluate_mount_relocation_gate(True, True, True, False, False, False, False, True)
            return RelocationResult(
                ok=False,
                decision=verdict,
                dry_run=dry_run,
                epic_id=epic_id,
                prefix=prefix,
                source_mount=src_mount,
                source_backend=src_caps.backend_id,
                target_mount=tgt_mount,
                target_backend=tgt_caps.backend_id,
                active_leases=tuple(active_leases),
                reason=f"Source mount {src_mount!r} has {len(active_leases)} active claim(s)/lease(s)/split journal(s); release or complete before relocating.",
            )

        if not dry_run:
            marker_obj: dict[str, Any] = {
                "state": "quiesced",
                "read_only": True,
                "source_mount": src_mount,
                "epic_id": epic_id,
                "prefix": prefix,
                "started_at": _utc_now_iso(),
            }
            if not suppress_source_markers:
                marker_obj["relocating_to"] = tgt_mount
            marker_payload = json.dumps(
                marker_obj,
                indent=2,
                sort_keys=True,
            ) + "\n"
            src_store.write_cas(
                marker_ref,
                marker_payload,
                expected_version=UNCONDITIONAL,
                scope_id=SCOPE_REPO_PRIVATE,
            )
        phases_completed.append("QUIESCE")

        # ------------------------------------------------------------------
        # Phase (b): COPY_AND_VERIFY
        # ------------------------------------------------------------------
        src_manifest_sha = _compute_manifest_sha256(src_digests)
        snapshot_count = 0

        if dry_run:
            tgt_manifest_sha = src_manifest_sha
            verified_count = len(src_digests)
            phases_completed.append("COPY_AND_VERIFY")
            cleanup_steps = _build_manual_cleanup_steps(
                root, prefix, src_mount, tgt_mount, archived=archive_source
            )
            return RelocationResult(
                ok=True,
                decision=evaluate_mount_relocation_gate(True, True, True, True, True, True, True, True),
                dry_run=True,
                epic_id=epic_id,
                prefix=prefix,
                source_mount=src_mount,
                source_backend=src_caps.backend_id,
                target_mount=tgt_mount,
                target_backend=tgt_caps.backend_id,
                phases_completed=tuple(phases_completed),
                object_count=len(src_digests),
                verified_count=verified_count,
                snapshot_count=snapshot_count,
                source_manifest_sha256=src_manifest_sha,
                target_manifest_sha256=tgt_manifest_sha,
                config_path=cfg_rel,
                manual_cleanup_steps=cleanup_steps,
                reason="Dry-run passed: zero active leases, single authoritative mount verified, manifest computed.",
            )

        # If the target mount previously held a stale relocation tombstone/lock for this epic
        # (e.g., an authorized reverse-relocation / undo back to the original mount), reversibly
        # archive those markers via transition_bucket (zero deletions) before writing artifacts.
        ts_slug = _utc_now_iso().replace(":", "").replace("-", "")
        for _ctrl_meta in ("_cns", "_eos"):
            for _ctrl_name in (RELOCATED_TOMBSTONE_FILENAME, RELOCATING_MARKER_FILENAME):
                _ctrl_key = f"{prefix}/{_ctrl_meta}/{_ctrl_name}"
                _ctrl_ref = ObjRef(backend=tgt_caps.backend_id, mount=tgt_mount, logical_key=_ctrl_key)
                try:
                    _ctrl_stat = tgt_store.stat(_ctrl_ref, viewer=eff_viewer)
                except Exception:  # noqa: BLE001
                    _ctrl_stat = None
                if _ctrl_stat is not None:
                    _arch_ctrl_ref = ObjRef(
                        backend=tgt_caps.backend_id,
                        mount=tgt_mount,
                        logical_key=f"{RELOCATED_ARCHIVE_ROOT}/superseded_tombstones/{ts_slug}/{_ctrl_key}",
                    )
                    tgt_store.transition_bucket(
                        _ctrl_ref,
                        _arch_ctrl_ref,
                        None,
                        expected_src_version=UNCONDITIONAL,
                        scope_id=SCOPE_REPO_PRIVATE,
                    )

        # Write every artifact to target mount.
        for digest in src_digests:
            data = payload_by_key[digest.logical_key]
            dst_ref = ObjRef(backend=tgt_caps.backend_id, mount=tgt_mount, logical_key=digest.logical_key)
            _write_artifact_bytes(
                tgt_store,
                dst_ref,
                data,
                scope_id=digest.scope_id,
                is_binary=digest.is_binary,
            )

        # Optionally stream snapshots when both SnapshotProviders are supplied.
        if source_snapshot_provider is not None and target_snapshot_provider is not None:
            for digest in src_digests:
                if "/work/" not in digest.logical_key or not digest.logical_key.endswith(".md"):
                    continue
                card_id = Path(digest.logical_key).stem
                card_uid = f"{epic_id}/{card_id}"
                snap = source_snapshot_provider.resolve_snapshot(card_uid, epic_id=epic_id, card_id=card_id)
                if snap is None:
                    continue
                target_snapshot_provider.stamp_pre_claim(
                    card_uid,
                    claim_epoch=snap.claim_epoch,
                    epic_id=epic_id,
                    card_id=card_id,
                    target_rev=snap.revision_token,
                    state_payload={"relocated_from_mount": src_mount, "content_sha256": snap.content_sha256},
                )
                snapshot_count += 1

        # Read back every copied artifact from target mount and verify 100% SHA-256 parity.
        target_payloads: dict[str, bytes] = {}
        dst_digests: list[RelocationObjectDigest] = []
        for digest in src_digests:
            dst_ref = ObjRef(backend=tgt_caps.backend_id, mount=tgt_mount, logical_key=digest.logical_key)
            rb_bytes, rb_scope = _read_artifact_bytes(
                tgt_store,
                dst_ref,
                viewer=eff_viewer,
                is_binary=digest.is_binary,
            )
            target_payloads[digest.logical_key] = rb_bytes
            dst_digests.append(
                RelocationObjectDigest(
                    logical_key=digest.logical_key,
                    scope_id=rb_scope,
                    size_bytes=len(rb_bytes),
                    sha256=hashlib.sha256(rb_bytes).hexdigest(),
                    is_binary=digest.is_binary,
                )
            )

        if _parity_fault_injector is not None:
            _parity_fault_injector(target_payloads)
            dst_digests = [
                RelocationObjectDigest(
                    logical_key=d.logical_key,
                    scope_id=d.scope_id,
                    size_bytes=len(target_payloads[d.logical_key]),
                    sha256=hashlib.sha256(target_payloads[d.logical_key]).hexdigest(),
                    is_binary=d.is_binary,
                )
                for d in dst_digests
            ]

        tgt_manifest_sha = _compute_manifest_sha256(dst_digests)
        verified_count = sum(
            1
            for s, d in zip(src_digests, dst_digests)
            if s.logical_key == d.logical_key and s.size_bytes == d.size_bytes and s.sha256 == d.sha256
        )
        if verified_count != len(src_digests) or src_manifest_sha != tgt_manifest_sha:
            abort_obj: dict[str, Any] = {
                "state": "aborted_parity_mismatch",
                "read_only": False,
                "source_manifest_sha256": src_manifest_sha,
                "target_manifest_sha256": tgt_manifest_sha,
                "aborted_at": _utc_now_iso(),
            }
            if not suppress_source_markers:
                abort_obj["relocating_to"] = tgt_mount
            abort_payload = json.dumps(
                abort_obj,
                indent=2,
                sort_keys=True,
            ) + "\n"
            src_store.write_cas(
                marker_ref,
                abort_payload,
                expected_version=UNCONDITIONAL,
                scope_id=SCOPE_REPO_PRIVATE,
            )
            verdict = evaluate_mount_relocation_gate(True, True, True, True, True, False, False, True)
            return RelocationResult(
                ok=False,
                decision=verdict,
                dry_run=False,
                epic_id=epic_id,
                prefix=prefix,
                source_mount=src_mount,
                source_backend=src_caps.backend_id,
                target_mount=tgt_mount,
                target_backend=tgt_caps.backend_id,
                phases_completed=tuple(phases_completed),
                object_count=len(src_digests),
                verified_count=verified_count,
                snapshot_count=snapshot_count,
                source_manifest_sha256=src_manifest_sha,
                target_manifest_sha256=tgt_manifest_sha,
                reason="COPY_AND_VERIFY parity mismatch; aborted cutover and left source intact.",
            )
        phases_completed.append("COPY_AND_VERIFY")

        # ------------------------------------------------------------------
        # Phase (c): ATOMIC_CUTOVER
        # ------------------------------------------------------------------
        import yaml

        updated_cfg = _update_config_binding(
            cfg_data,
            epic_id=epic_id,
            source_mount=src_mount,
            target_mount=tgt_mount,
            source_backend=src_caps.backend_id,
            target_backend=tgt_caps.backend_id,
        )
        cfg_ref = ObjRef(backend=default_store.capabilities().backend_id, mount=DEFAULT_MOUNT, logical_key=cfg_rel)
        cfg_yaml = yaml.safe_dump(updated_cfg, sort_keys=False, allow_unicode=True)
        expected_cfg_ver: Any = cfg_ver if cfg_ver else UNCONDITIONAL
        default_store.write_cas(
            cfg_ref,
            cfg_yaml,
            expected_version=expected_cfg_ver,
            scope_id=SCOPE_REPO_PRIVATE,
        )

        cutover_at = _utc_now_iso()
        if not suppress_source_markers:
            tombstone_doc = json.dumps(
                {
                    "tombstone": True,
                    "read_only": True,
                    "epic_id": epic_id,
                    "prefix": prefix,
                    "source_mount": src_mount,
                    "source_backend": src_caps.backend_id,
                    "target_mount": tgt_mount,
                    "target_backend": tgt_caps.backend_id,
                    "object_count": len(src_digests),
                    "manifest_sha256": tgt_manifest_sha,
                    "cutover_at": cutover_at,
                    "relocated_to": f"cns://{tgt_caps.backend_id}/{tgt_mount}/{prefix}",
                },
                indent=2,
                sort_keys=True,
            ) + "\n"
            src_store.write_cas(
                src_tombstone_ref,
                tombstone_doc,
                expected_version=UNCONDITIONAL,
                scope_id=SCOPE_REPO_PRIVATE,
            )
            # Clear active relocating marker to finalized relocated status.
            src_store.write_cas(
                marker_ref,
                json.dumps(
                    {
                        "state": "relocated",
                        "read_only": True,
                        "relocated_to": tgt_mount,
                        "cutover_at": cutover_at,
                    },
                    indent=2,
                    sort_keys=True,
                ) + "\n",
                expected_version=UNCONDITIONAL,
                scope_id=SCOPE_REPO_PRIVATE,
            )
        else:
            # Privacy-suppressed cutover (e.g. --shred-source): zero destination pointer on source.
            src_store.write_cas(
                marker_ref,
                json.dumps(
                    {
                        "state": "relocated_opaque",
                        "read_only": True,
                        "cutover_at": cutover_at,
                    },
                    indent=2,
                    sort_keys=True,
                ) + "\n",
                expected_version=UNCONDITIONAL,
                scope_id=SCOPE_REPO_PRIVATE,
            )
        phases_completed.append("ATOMIC_CUTOVER")

        # ------------------------------------------------------------------
        # Phase (d): POST_CUTOVER (strictly non-destructive)
        # ------------------------------------------------------------------
        archived_count = 0
        if archive_source:
            archive_base = (
                f"{RELOCATED_ARCHIVE_ROOT}/{src_mount}_opaque"
                if suppress_source_markers
                else f"{RELOCATED_ARCHIVE_ROOT}/{src_mount}_to_{tgt_mount}"
            )
            for digest in src_digests:
                s_ref = ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=digest.logical_key)
                a_ref = ObjRef(
                    backend=src_caps.backend_id,
                    mount=src_mount,
                    logical_key=f"{archive_base}/{digest.logical_key}",
                )
                src_store.transition_bucket(
                    s_ref,
                    a_ref,
                    None,
                    expected_src_version=UNCONDITIONAL,
                    scope_id=digest.scope_id,
                )
                archived_count += 1

        cleanup_steps = _build_manual_cleanup_steps(
            root,
            prefix,
            src_mount,
            tgt_mount,
            archived=archive_source,
            suppress_source_markers=suppress_source_markers,
        )
        hook_summary = _invoke_relocation_hooks_if_active(
            root,
            {
                "event": "mount_relocated",
                "epic_id": epic_id,
                "prefix": prefix,
                "source_mount": src_mount,
                "source_backend": src_caps.backend_id,
                "target_mount": tgt_mount,
                "target_backend": tgt_caps.backend_id,
                "object_count": len(src_digests),
                "manifest_sha256": tgt_manifest_sha,
                "archived_source_count": archived_count,
                "cutover_at": cutover_at,
            },
        )
        phases_completed.append("POST_CUTOVER")

        return RelocationResult(
            ok=True,
            decision=evaluate_mount_relocation_gate(True, True, True, True, True, True, True, True),
            dry_run=False,
            epic_id=epic_id,
            prefix=prefix,
            source_mount=src_mount,
            source_backend=src_caps.backend_id,
            target_mount=tgt_mount,
            target_backend=tgt_caps.backend_id,
            phases_completed=tuple(phases_completed),
            object_count=len(src_digests),
            verified_count=verified_count,
            snapshot_count=snapshot_count,
            source_manifest_sha256=src_manifest_sha,
            target_manifest_sha256=tgt_manifest_sha,
            archived_source_count=archived_count,
            config_path=cfg_rel,
            tombstone_ref=None if suppress_source_markers else src_tombstone_ref.uri,
            manual_cleanup_steps=cleanup_steps,
            hook_summary=hook_summary,
            reason=f"Relocated {len(src_digests)} object(s) from {src_mount!r} to {tgt_mount!r} with 100% SHA-256 parity.",
        )


def register_cli_subparsers(
    sub: argparse._SubParsersAction[Any],
    common: argparse.ArgumentParser | None = None,
) -> argparse.ArgumentParser:
    """Register ``relocate`` subcommand under ``cns storage`` (wired in ``epic.py``)."""
    parents = [common] if common is not None else []
    parser = sub.add_parser(
        "relocate",
        parents=parents,
        help="safely relocate an authoritative epic or stream to another storage mount",
    )
    parser.add_argument("epic_or_stream", help="epic ID or stream path prefix (e.g. EPIC_001_DEM)")
    parser.add_argument("--to-mount", required=True, help="registered target mount_id")
    parser.add_argument("--from-mount", default=None, help="optional explicit source mount_id")
    mode_grp = parser.add_mutually_exclusive_group()
    mode_grp.add_argument("--dry-run", action="store_true", default=False, help="simulate relocation without mutating (default)")
    mode_grp.add_argument("--apply", action="store_true", default=False, help="execute 4-phase relocation and cutover")
    parser.add_argument(
        "--archive-source",
        action="store_true",
        default=False,
        help="reversibly move source artifacts to .cns-local/relocated_archive via transition_bucket (never deletes)",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", default=False, help="emit structured JSON output")
    return parser


def cmd_storage_relocate(args: argparse.Namespace, *, repo_root: Path | None = None) -> int:
    """CLI handler for ``cns storage relocate``."""
    eff_root = Path(getattr(args, "repo", None) or repo_root or Path.cwd())
    dry_run = not bool(getattr(args, "apply", False))
    result = relocate_mount(
        eff_root,
        str(getattr(args, "epic_or_stream")),
        to_mount=str(getattr(args, "to_mount")),
        from_mount=getattr(args, "from_mount", None),
        dry_run=dry_run,
        archive_source=bool(getattr(args, "archive_source", False)),
    )
    if bool(getattr(args, "as_json", False)):
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        status = "OK" if result.ok else "DENIED"
        mode = "dry-run" if result.dry_run else "apply"
        print(
            f"[{status}] cns storage relocate ({mode}) {result.epic_id}: "
            f"{result.source_mount} -> {result.target_mount} "
            f"decision={result.decision} objects={result.verified_count}/{result.object_count}"
        )
        if result.reason:
            print(f"  {result.reason}")
        for step in result.manual_cleanup_steps:
            print(f"  - {step}")
    return 0 if result.ok else 1


__all__ = [
    "MOUNT_RELOCATION_GATE_DECISIONS",
    "RELOCATED_ARCHIVE_ROOT",
    "RELOCATED_TOMBSTONE_FILENAME",
    "RELOCATING_MARKER_FILENAME",
    "RelocationObjectDigest",
    "RelocationResult",
    "cmd_storage_relocate",
    "evaluate_mount_relocation_gate",
    "register_cli_subparsers",
    "relocate_mount",
]
