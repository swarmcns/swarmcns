# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Safe Multi-Mount Epic Split Engine (`cns epic split`).

Pure Python stdlib + lazy PyYAML module implementing fail-closed,
non-destructive `cns epic split <EPIC> --into <K> [--dry-run | --apply]`
across `git_plain`, `companion_git`, `sqlite_local`, and multi-pod mounts.

Zero raw file IO calls: every artifact, `.splitting_to.json` journal, card,
verify receipt, lineage manifest, and `cns/cns_repo_config.yaml` read or write
flows strictly through `ArtifactStoreProvider` (zero `open()`, `read_text()`,
`write_text()`, `unlink()`, `shutil`, or `_atomic` calls; zero `sqlite3`
imports at module load time; zero autonomous deletions).

Mirrors `formal/lean/CnsFormal/EpicSplitGateMatrix.lean` (#108) 1:1 via
:func:`evaluate_epic_split_gate` (`2^10 = 1,024` states -> `11` outcomes) and
`formal/tla/CnsEpicSplitAndSurge.tla` (#21).
"""

from __future__ import annotations

import argparse
from collections import deque
import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Iterator, Mapping, Sequence

if __package__:
    from . import cns_config
    from . import cns_path_trie
    from . import cns_privacy
    from .cns_storage import (
        ArtifactEntry,
        ArtifactNotFoundError,
        ArtifactStoreProvider,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        DEFAULT_SCOPE_LATTICE,
        Locked,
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
        VersionConflictError,
        ViewerContext,
        allow_split_engine_writes,
        is_valid_scope_id,
        validate_mount_id,
        validate_single_authoritative_mount_per_epic,
    )
    from .cns_storage_leases import (
        LeaseCapabilities,
        LeaseProvider,
        MutexHandle,
        MutexScope,
        VALID_MUTEX_SCOPES,
        acquire_multi_mount_mutexes,
    )
else:  # pragma: no cover - direct framework/ import path
    import cns_config  # type: ignore[no-redef]
    import cns_path_trie  # type: ignore[no-redef]
    import cns_privacy  # type: ignore[no-redef]
    from cns_storage import (  # type: ignore[no-redef]
        ArtifactEntry,
        ArtifactNotFoundError,
        ArtifactStoreProvider,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        DEFAULT_SCOPE_LATTICE,
        Locked,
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
        VersionConflictError,
        ViewerContext,
        allow_split_engine_writes,
        is_valid_scope_id,
        validate_mount_id,
        validate_single_authoritative_mount_per_epic,
    )
    from cns_storage_leases import (  # type: ignore[no-redef]
        LeaseCapabilities,
        LeaseProvider,
        MutexHandle,
        MutexScope,
        VALID_MUTEX_SCOPES,
        acquire_multi_mount_mutexes,
    )


EPIC_SPLIT_GATE_DECISIONS: tuple[str, ...] = (
    "deny_policy_pin_or_scope_widening",
    "deny_plaintext_index_leak",
    "deny_multi_mount_or_overlapping_partition",
    "deny_mutex_order",
    "deny_active_lease_or_split_journal",
    "deny_dag_or_wake_barrier_invalid",
    "deny_priv06_unredacted_narrowing",
    "deny_receipt_or_acceptance_mismatch",
    "deny_cutover_order_unsafe",
    "deny_destructive_cleanup",
    "allow_epic_split",
)

SPLITTING_JOURNAL_FILENAME = ".splitting_to.json"
SPLIT_LINEAGE_RECEIPT_FILENAME = "split_lineage_receipt.json"
RELOCATING_MARKER_FILENAME = ".relocating_to.json"
RELOCATED_TOMBSTONE_FILENAME = "relocated_to.json"

_EPIC_ID_CANON_RE = re.compile(r"^EPIC_(\d+)_([A-Z0-9]{3})$")
_EVIDENCE_LABEL_PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,15}:(.*)$")
_BASE36_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

_INPROC_SPLIT_LOCKS_GUARD = threading.Lock()
_INPROC_SPLIT_LOCKS: dict[str, threading.RLock] = {}


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _today_ymd() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def evaluate_epic_split_gate(
    privacy_pin_and_scope_leq: bool,
    plaintext_index_policy_honored: bool,
    partition_disjoint_and_single_mount: bool,
    mutex_order_monotonic: bool,
    no_active_leases_or_journal_on_moving: bool,
    dag_and_wake_barriers_valid: bool,
    lineage_links_priv06_safe: bool,
    receipts_and_acceptance_preserved: bool,
    cutover_tombstones_before_config_cas: bool,
    no_destructive_cleanup: bool,
) -> str:
    """Pure 1,024-state finite decision gate mirroring `EpicSplitGateMatrix.lean` (#108).

    Exact positional booleans match the Lean 4 specification:
      1. `privacy_pin_and_scope_leq` — human privacy pin valid and `scope(src) <= scope(dst)` for all children.
      2. `plaintext_index_policy_honored` — target mounts honor `allow_plaintext_disk_index: false`.
      3. `partition_disjoint_and_single_mount` — `K >= 2`, disjoint card partition, 1:1 epic-to-mount bindings (#107).
      4. `mutex_order_monotonic` — mount+epic mutexes acquired strictly in canonical lexicographic order.
      5. `no_active_leases_or_journal_on_moving` — zero active claims, TTL leases, or uncommitted `.splitting_to.json`.
      6. `dag_and_wake_barriers_valid` — rewritten cross-cut `depends_on` & `wake_on` edges acyclic + scope-valid + `split_children` barrier.
      7. `lineage_links_priv06_safe` — `status: moved` stubs & `split_children` use `private-ref:<sha8>` on upward scope narrowing.
      8. `receipts_and_acceptance_preserved` — 100% SHA-256 parity on copied `verify-*.log`/evidence blobs and card Acceptance.
      9. `cutover_tombstones_before_config_cas` — `.splitting_to.json` + child artifacts + `E_src` tombstones committed before config CAS.
     10. `no_destructive_cleanup` — zero autonomous deletions performed.
    """
    if not bool(privacy_pin_and_scope_leq):
        return "deny_policy_pin_or_scope_widening"
    if not bool(plaintext_index_policy_honored):
        return "deny_plaintext_index_leak"
    if not bool(partition_disjoint_and_single_mount):
        return "deny_multi_mount_or_overlapping_partition"
    if not bool(mutex_order_monotonic):
        return "deny_mutex_order"
    if not bool(no_active_leases_or_journal_on_moving):
        return "deny_active_lease_or_split_journal"
    if not bool(dag_and_wake_barriers_valid):
        return "deny_dag_or_wake_barrier_invalid"
    if not bool(lineage_links_priv06_safe):
        return "deny_priv06_unredacted_narrowing"
    if not bool(receipts_and_acceptance_preserved):
        return "deny_receipt_or_acceptance_mismatch"
    if not bool(cutover_tombstones_before_config_cas):
        return "deny_cutover_order_unsafe"
    if not bool(no_destructive_cleanup):
        return "deny_destructive_cleanup"
    return "allow_epic_split"


@dataclass(frozen=True)
class SplitChildSummary:
    """Per-child-epic summary produced by :func:`split_epic`."""

    child_epic_id: str
    target_mount: str
    target_backend: str
    target_prefix: str
    scope_id: str
    narrowed_from_source: bool
    barrier_token_on_source: str
    card_ids: tuple[str, ...]
    evidence_copied_count: int
    lineage_receipt_ref: str
    manifest_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "child_epic_id": self.child_epic_id,
            "target_mount": self.target_mount,
            "target_backend": self.target_backend,
            "target_prefix": self.target_prefix,
            "scope_id": self.scope_id,
            "narrowed_from_source": self.narrowed_from_source,
            "barrier_token_on_source": self.barrier_token_on_source,
            "card_ids": list(self.card_ids),
            "card_count": len(self.card_ids),
            "evidence_copied_count": self.evidence_copied_count,
            "lineage_receipt_ref": self.lineage_receipt_ref,
            "manifest_sha256": self.manifest_sha256,
        }


@dataclass(frozen=True)
class EpicSplitResult:
    """Structured result emitted by :func:`split_epic`."""

    ok: bool
    decision: str
    dry_run: bool
    applied: bool
    source_epic_id: str
    source_prefix: str
    source_mount: str
    source_scope: str
    into: int
    children: tuple[SplitChildSummary, ...] = ()
    split_children_barrier: tuple[str, ...] = ()
    rewritten_depends_on_count: int = 0
    rewritten_wake_on_count: int = 0
    evidence_copied_count: int = 0
    lock_order: tuple[str, ...] = ()
    phases_completed: tuple[str, ...] = ()
    active_leases: tuple[str, ...] = ()
    journal_ref: str = ""
    config_path: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "decision": self.decision,
            "dry_run": self.dry_run,
            "applied": self.applied,
            "source_epic_id": self.source_epic_id,
            "source_prefix": self.source_prefix,
            "source_mount": self.source_mount,
            "source_scope": self.source_scope,
            "into": self.into,
            "children": [c.to_dict() for c in self.children],
            "split_children_barrier": list(self.split_children_barrier),
            "rewritten_depends_on_count": self.rewritten_depends_on_count,
            "rewritten_wake_on_count": self.rewritten_wake_on_count,
            "evidence_copied_count": self.evidence_copied_count,
            "lock_order": list(self.lock_order),
            "phases_completed": list(self.phases_completed),
            "active_leases": list(self.active_leases),
            "journal_ref": self.journal_ref,
            "config_path": self.config_path,
            "reason": self.reason,
        }


class _InProcessSplitMutexProvider:
    """In-process `LeaseProvider` shim for dry-runs or mounts without external lease providers."""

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
        with _INPROC_SPLIT_LOCKS_GUARD:
            lock = _INPROC_SPLIT_LOCKS.setdefault(lock_key, threading.RLock())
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
        raise StorageError("In-process split mutex shim does not support TTL leases.")

    def renew(self, *args: Any, **kwargs: Any) -> Any:
        raise StorageError("In-process split mutex shim does not support TTL leases.")

    def release(self, *args: Any, **kwargs: Any) -> Any:
        raise StorageError("In-process split mutex shim does not support TTL leases.")

    def inspect(self, resource: ObjRef) -> None:
        return None

    def revoke(self, *args: Any, **kwargs: Any) -> Any:
        raise StorageError("In-process split mutex shim does not support TTL leases.")

    def fence_check(self, *args: Any, **kwargs: Any) -> Any:
        raise StorageError("In-process split mutex shim does not support TTL leases.")


def _admin_viewer() -> ViewerContext:
    return ViewerContext(
        viewer_id="cns_epic_split",
        visible=frozenset({SCOPE_PUBLIC, SCOPE_REPO_PRIVATE, SCOPE_LOCAL_PRIVATE}),
    )


def _scope_leq(a: str, b: str) -> bool:
    try:
        return bool(DEFAULT_SCOPE_LATTICE.leq(str(a).strip(), str(b).strip()))
    except Exception:  # noqa: BLE001
        return False


def _repo_default_scope(root: Path) -> str:
    try:
        policy = cns_privacy.load_privacy_policy(root)
        posture = str(policy.get("repo_posture") or "").strip().lower()
        return SCOPE_PUBLIC if posture == "public" else SCOPE_REPO_PRIVATE
    except Exception:  # noqa: BLE001
        return SCOPE_REPO_PRIVATE


def _scope_from_meta(meta: Mapping[str, Any], *, default_scope: str) -> str:
    if bool(meta.get("local_private")) or bool(meta.get("private")) or bool(meta.get("is_private")):
        return SCOPE_LOCAL_PRIVATE
    raw_orig = str(meta.get("scope_id") or meta.get("visibility") or "").strip()
    if not raw_orig or raw_orig.lower() in ("null", "none", "~"):
        return default_scope
    low = raw_orig.lower()
    if low in ("local_private", "private", "internal"):
        return SCOPE_LOCAL_PRIVATE
    if low in ("repo_private", "tracked"):
        return SCOPE_REPO_PRIVATE
    if low == "public":
        return SCOPE_PUBLIC
    if is_valid_scope_id(raw_orig):
        return raw_orig
    return SCOPE_LOCAL_PRIVATE


def _stricter_scope(a: str, b: str) -> str:
    if a == b:
        return a
    if _scope_leq(a, b):
        return b
    if _scope_leq(b, a):
        return a
    return SCOPE_LOCAL_PRIVATE


def _read_repo_config_via_spi(
    repo_root: Path,
    default_store: ArtifactStoreProvider,
    viewer: ViewerContext,
) -> tuple[str, dict[str, Any], str]:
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
        return (rel, dict(loaded) if isinstance(loaded, dict) else {}, res.version_token)
    return (rel, {}, "")


def _epic_mount_bindings(cfg: Mapping[str, Any]) -> tuple[dict[str, list[str]], list[str]]:
    storage_cfg = cfg.get("storage")
    mounts = storage_cfg.get("mounts") if isinstance(storage_cfg, Mapping) else None
    bindings: dict[str, list[str]] = {}
    if isinstance(mounts, Mapping):
        for mid, mspec in sorted(mounts.items()):
            if not isinstance(mspec, Mapping):
                continue
            epics = mspec.get("epics")
            if isinstance(epics, (list, tuple, set)):
                for ep in epics:
                    clean = str(ep).strip()
                    if clean:
                        bindings.setdefault(clean, []).append(str(mid))
    splits = sorted(ep for ep, mlist in bindings.items() if len(set(mlist)) > 1)
    return bindings, splits


def _resolve_source_epic_location(
    repo_root: Path,
    epic_or_stream: str,
    cfg: Mapping[str, Any],
    registry: StoreRegistry,
    viewer: ViewerContext,
) -> tuple[str, str, str]:
    """Return `(source_mount, prefix, epic_id)` or raise `ValueError`."""
    raw = str(epic_or_stream or "").replace("\\", "/").strip().strip("/")
    if not raw or ".." in raw.split("/"):
        raise ValueError(f"Invalid epic identifier: {epic_or_stream!r}")

    bindings, _ = _epic_mount_bindings(cfg)
    cand_id = raw.rsplit("/", 1)[-1]
    if cand_id in bindings and bindings[cand_id]:
        bound_mount = bindings[cand_id][0]
        if registry.has_mount(bound_mount):
            m_reg = registry.get_mount(bound_mount)
            for pfx in ([raw] if "/" in raw else [f"specs/{cand_id}", f"specs/INCOMPLETE/IN-PROCESS/{cand_id}"]):
                try:
                    if m_reg.provider.list_refs(pfx, viewer=viewer, recursive=True):
                        return (bound_mount, pfx, cand_id)
                except Exception:  # noqa: BLE001
                    pass
            return (bound_mount, raw if "/" in raw else f"specs/{cand_id}", cand_id)

    if "/" in raw:
        return (DEFAULT_MOUNT, raw, cand_id)

    default_store = registry.get_provider(DEFAULT_MOUNT)
    for pfx in (
        f"specs/{raw}",
        f"specs/INCOMPLETE/IN-PROCESS/{raw}",
        f"internal/private/{raw}",
        f"internal/founder-private/{raw}",
        f"internal/specs/{raw}",
    ):
        try:
            if default_store.list_refs(pfx, viewer=viewer, recursive=True):
                return (DEFAULT_MOUNT, pfx, raw)
        except Exception:  # noqa: BLE001
            continue

    # Search nested under specs/ via POSIX directory check (no raw file content IO).
    for base_rel in ("specs", "internal/private", "internal/founder-private", "internal/specs"):
        base_dir = repo_root / base_rel
        if not base_dir.is_dir():
            continue
        for pat in ("EPIC_*", "*/EPIC_*", "*/*/EPIC_*"):
            for cand in sorted(base_dir.glob(pat)):
                if cand.is_dir() and not cand.is_symlink() and cand.name == raw:
                    rel_pfx = cand.resolve().relative_to(repo_root.resolve()).as_posix()
                    return (DEFAULT_MOUNT, rel_pfx, raw)

    return (DEFAULT_MOUNT, f"specs/{raw}", raw)


def _discover_existing_epic_ids(
    repo_root: Path,
    cfg: Mapping[str, Any],
    registry: StoreRegistry,
) -> set[str]:
    existing: set[str] = set()
    bindings, _ = _epic_mount_bindings(cfg)
    existing.update(bindings.keys())
    roots_to_scan: list[Path] = [repo_root]
    storage_cfg = cfg.get("storage") if isinstance(cfg.get("storage"), Mapping) else {}
    mounts_cfg = storage_cfg.get("mounts") if isinstance(storage_cfg.get("mounts"), Mapping) else {}
    for mid in sorted(mounts_cfg.keys()):
        if registry.has_mount(mid):
            m_root = registry.get_mount(mid).root_path
            if m_root is not None:
                roots_to_scan.append(Path(m_root))
    for r in roots_to_scan:
        for sub in ("specs", "internal/private", "internal/founder-private", "internal/specs"):
            b = r / sub
            if not b.is_dir():
                continue
            for pat in ("EPIC_*", "*/EPIC_*", "*/*/EPIC_*"):
                for p in b.glob(pat):
                    if p.is_dir():
                        m = _EPIC_ID_CANON_RE.match(p.name)
                        if m:
                            existing.add(p.name)
    return existing


def _base36_2char(n: int) -> str:
    if n < 0 or n >= 36 * 36:
        raise ValueError(f"Split shard index {n} exceeds 2-char base-36 range")
    hi, lo = divmod(n, 36)
    return f"{_BASE36_ALPHABET[hi]}{_BASE36_ALPHABET[lo]}"


def _mint_child_epic_ids(
    source_epic_id: str,
    into: int,
    existing_epic_ids: set[str],
    explicit_child_epics: Sequence[str] | None = None,
) -> tuple[bool, list[str], str]:
    """Mint `into` distinct canonical `EPIC_<NNN>_<XXX>` child epic IDs."""
    if isinstance(into, bool) or not isinstance(into, int) or into < 2:
        return (False, [], f"--into must be an integer >= 2, got {into!r}")

    epic_re = cns_config.epic_id_re()
    if explicit_child_epics:
        cleaned = [str(x).strip() for x in explicit_child_epics if str(x).strip()]
        if len(cleaned) != into:
            return (False, [], f"--child-epics count ({len(cleaned)}) must equal --into ({into})")
        if len(set(cleaned)) != len(cleaned):
            return (False, [], "--child-epics contains duplicate epic IDs")
        for cid in cleaned:
            if cid == source_epic_id:
                return (False, [], f"Child epic ID {cid!r} collides with source epic {source_epic_id!r}")
            if cid in existing_epic_ids:
                return (False, [], f"Child epic ID {cid!r} already exists in repository")
            if not epic_re.match(cid) or not _EPIC_ID_CANON_RE.match(cid):
                return (False, [], f"Child epic ID {cid!r} must match canonical EPIC_<NNN>_<XXX>")
        return (True, cleaned, "")

    m = _EPIC_ID_CANON_RE.match(source_epic_id)
    base_num = m.group(1) if m else "900"
    minted: list[str] = []
    used = set(existing_epic_ids) | {source_epic_id}
    idx = 1
    while len(minted) < into and idx < 36 * 36:
        cand = f"EPIC_{base_num}_S{_base36_2char(idx)}"
        idx += 1
        if cand in used or not epic_re.match(cand):
            continue
        used.add(cand)
        minted.append(cand)
    if len(minted) != into:
        return (False, [], f"Unable to allocate {into} free child epic IDs for {source_epic_id!r}")
    return (True, minted, "")


def _split_yaml_front_matter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return ({}, text)
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            raw_fm = "".join(lines[1:idx])
            body = "".join(lines[idx + 1 :])
            try:
                loaded = cns_config.yaml_safe_load(raw_fm)
                return (dict(loaded) if isinstance(loaded, dict) else {}, body)
            except Exception:  # noqa: BLE001
                return ({}, text)
    return ({}, text)


def _dump_markdown_with_front_matter(meta: Mapping[str, Any], body: str) -> str:
    import yaml  # noqa: PLC0415

    fm_yaml = yaml.safe_dump(dict(meta), sort_keys=False, allow_unicode=True).rstrip("\n")
    clean_body = body if body.startswith("\n") else ("\n" + body if body else "\n")
    return f"---\n{fm_yaml}\n---{clean_body}"


def _extract_acceptance_sha256(body: str) -> str:
    """Compute canonical SHA-256 over the card's `## Acceptance` section (or full body fallback)."""
    lines = body.splitlines()
    in_acc = False
    acc_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            heading = stripped[3:].strip().lower()
            if heading == "acceptance":
                in_acc = True
                continue
            if in_acc:
                break
        elif in_acc:
            acc_lines.append(line.rstrip())
    payload = ("\n".join(acc_lines).strip() if acc_lines else body.strip()).encode("utf-8")
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def _append_history_line(body: str, history_entry: str) -> str:
    """Insert a bullet into `## History` without touching `## Acceptance`."""
    lines = body.splitlines()
    out: list[str] = []
    in_hist = False
    inserted = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            heading = stripped[3:].strip().lower()
            if in_hist and not inserted:
                out.append(history_entry)
                out.append("")
                inserted = True
            in_hist = heading == "history"
            out.append(line)
            continue
        out.append(line)
    if in_hist and not inserted:
        if out and out[-1].strip():
            out.append(history_entry)
        else:
            out.insert(len(out) - 1 if out else 0, history_entry)
        inserted = True
    if not inserted:
        out.extend(["", "## History", "", history_entry])
    return "\n".join(out) + "\n"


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
        raise ScopeViolationError(f"Cannot split locked artifact {ref.uri}: {res.reason}")
    if isinstance(res, Redacted):
        raise ScopeViolationError(f"Cannot split redacted artifact {ref.uri}: {res.reason}")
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
    if explicit_providers and mount_id in explicit_providers:
        return explicit_providers[mount_id]
    if dry_run:
        return _InProcessSplitMutexProvider(mount_id)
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
            else:  # pragma: no cover
                from cns_storage_leases import GitPlainLeaseProvider  # type: ignore[no-redef]
            return GitPlainLeaseProvider(mount_root, mount_id=mount_id)
    return _InProcessSplitMutexProvider(mount_id)


def _check_plaintext_index_policy(
    cfg_data: Mapping[str, Any],
    target_mounts: Sequence[str],
    mount_scopes: Mapping[str, str],
    registry: StoreRegistry,
) -> tuple[bool, str]:
    """Verify `allow_plaintext_disk_index: false` is never violated on non-public target mounts."""
    priv_cfg = cfg_data.get("privacy") if isinstance(cfg_data.get("privacy"), Mapping) else {}
    storage_cfg = cfg_data.get("storage") if isinstance(cfg_data.get("storage"), Mapping) else {}
    mounts_cfg = storage_cfg.get("mounts") if isinstance(storage_cfg.get("mounts"), Mapping) else {}
    repo_allow_pt = priv_cfg.get("allow_plaintext_disk_index")
    if repo_allow_pt is None:
        repo_allow_pt = storage_cfg.get("allow_plaintext_disk_index")

    for mid in target_mounts:
        m_scope = mount_scopes.get(mid, SCOPE_REPO_PRIVATE)
        if m_scope == SCOPE_PUBLIC:
            continue
        mspec = mounts_cfg.get(mid) if isinstance(mounts_cfg.get(mid), Mapping) else {}
        mount_allow_pt = mspec.get("allow_plaintext_disk_index", repo_allow_pt)
        if mount_allow_pt is False:
            m_reg = registry.get_mount(mid)
            backend_id = m_reg.provider.capabilities().backend_id
            db_path = str(mspec.get("path") or mspec.get("db_path") or "").strip()
            proj_mode = str(mspec.get("projection_mode") or storage_cfg.get("projection_mode") or "").strip()
            if backend_id == "sqlite_local" and db_path != ":memory:" and proj_mode != "metadata_only":
                return (
                    False,
                    f"Target mount {mid!r} (scope={m_scope}) uses on-disk sqlite_local while allow_plaintext_disk_index=false.",
                )
    return (True, "")


def _parse_evidence_rel(raw_ev: str) -> str:
    clean = str(raw_ev or "").strip()
    m = _EVIDENCE_LABEL_PREFIX_RE.match(clean)
    if m:
        clean = m.group(1).strip()
    return clean.replace("\\", "/").lstrip("./")


def _partition_cards_balanced(
    movable_cards: Mapping[str, Mapping[str, Any]],
    into: int,
    source_epic_id: str,
    mount_scopes: Sequence[str],
) -> list[list[str]]:
    """Deterministically partition `movable_cards` into `into` non-empty disjoint buckets.

    Uses `PathRadixTrie` (`path:*` + `symbol:*`) overlap + intra-epic DAG ordering
    and respects target mount scope ordering (upstream prerequisites placed on
    less-strict mounts before stricter mounts whenever scopes differ).
    """
    cids = sorted(movable_cards.keys())
    n = len(cids)
    # Build intra-epic topological order so upstream prerequisites are placed first.
    preds: dict[str, set[str]] = {cid: set() for cid in cids}
    succs: dict[str, set[str]] = {cid: set() for cid in cids}
    for cid in cids:
        raw_deps = movable_cards[cid].get("depends_on") or []
        if isinstance(raw_deps, list):
            for d in raw_deps:
                ds = str(d).strip()
                if ds.startswith(f"{source_epic_id}/"):
                    ds = ds.split("/", 1)[1]
                if ds in preds and ds != cid:
                    preds[cid].add(ds)
                    succs[ds].add(cid)

    in_deg = {cid: len(preds[cid]) for cid in cids}
    ready_q = deque(sorted(cid for cid, deg in in_deg.items() if deg == 0))
    topo_order: list[str] = []
    seen: set[str] = set()
    while ready_q:
        u = ready_q.popleft()
        if u in seen:
            continue
        seen.add(u)
        topo_order.append(u)
        for v in sorted(succs[u]):
            in_deg[v] -= 1
            if in_deg[v] <= 0 and v not in seen:
                ready_q.append(v)
    for cid in cids:
        if cid not in seen:
            topo_order.append(cid)

    buckets: list[list[str]] = [[] for _ in range(into)]
    bucket_tries = [cns_path_trie.PathRadixTrie() for _ in range(into)]
    card_bucket: dict[str, int] = {}
    target_size = n / float(into)

    # Order bucket indices by scope permissiveness so upstream tasks prefer less-strict buckets
    # when splitting across mixed-scope target mounts.
    scope_rank = {SCOPE_PUBLIC: 0, SCOPE_REPO_PRIVATE: 1, SCOPE_LOCAL_PRIVATE: 2}
    bucket_order = sorted(range(into), key=lambda idx: (scope_rank.get(mount_scopes[idx], 3), idx))

    remaining_cards = n
    for pos, cid in enumerate(topo_order):
        remaining_cards = n - pos
        empty_buckets = [b_idx for b_idx in bucket_order if len(buckets[b_idx]) == 0]
        raw_owns = movable_cards[cid].get("owns_paths") or []
        owns_list = [str(p).strip() for p in raw_owns if str(p).strip()] if isinstance(raw_owns, list) else []

        # Minimum bucket scope required by upstream dependencies already placed:
        # every upstream dep `p` in bucket `b_p` requires `_scope_leq(mount_scopes[b_p], mount_scopes[b_cand])`.
        valid_candidates: list[int] = []
        for b_idx in (empty_buckets if len(empty_buckets) >= remaining_cards else bucket_order):
            cand_scope = mount_scopes[b_idx]
            deps_ok = True
            for p_cid in preds[cid]:
                if p_cid in card_bucket:
                    p_scope = mount_scopes[card_bucket[p_cid]]
                    if not _scope_leq(p_scope, cand_scope):
                        deps_ok = False
                        break
            if deps_ok:
                valid_candidates.append(b_idx)
        if not valid_candidates:
            valid_candidates = list(empty_buckets if len(empty_buckets) >= remaining_cards else bucket_order)

        best_b = valid_candidates[0]
        best_score: tuple[float, int, int] | None = None
        for b_idx in valid_candidates:
            trie_hits = 0
            for pat in owns_list:
                trie_hits += len(bucket_tries[b_idx].overlaps(pat))
            dep_coloc = sum(1 for p_cid in preds[cid] if card_bucket.get(p_cid) == b_idx)
            load_pen = (len(buckets[b_idx]) + 1) / max(1.0, target_size)
            score = load_pen - (2.0 * trie_hits) - (1.25 * dep_coloc)
            cand_tuple = (score, len(buckets[b_idx]), b_idx)
            if best_score is None or cand_tuple < best_score:
                best_score = cand_tuple
                best_b = b_idx

        buckets[best_b].append(cid)
        card_bucket[cid] = best_b
        for pat in owns_list:
            bucket_tries[best_b].insert(pat, owner=cid)

    return [sorted(b) for b in buckets]


def _detect_dag_cycles(edges: Mapping[str, Sequence[str]]) -> list[list[str]]:
    state: dict[str, int] = {}
    stack: list[str] = []
    cycles: list[list[str]] = []

    def _dfs(u: str) -> None:
        state[u] = 1
        stack.append(u)
        for v in edges.get(u, ()):
            if v not in edges:
                continue
            st = state.get(v, 0)
            if st == 1:
                idx = stack.index(v)
                cycles.append(stack[idx:] + [v])
            elif st == 0:
                _dfs(v)
        stack.pop()
        state[u] = 2

    for node in sorted(edges.keys()):
        if state.get(node, 0) == 0:
            _dfs(node)
    return cycles


def _update_config_for_split_children(
    cfg: Mapping[str, Any],
    child_mount_bindings: Sequence[tuple[str, str, str]],
) -> dict[str, Any]:
    """Bind each non-default child epic `1:1` to its authoritative target mount in `storage.mounts`."""
    out = dict(cfg)
    non_default = [(cid, mid, backend) for cid, mid, backend in child_mount_bindings if mid != DEFAULT_MOUNT]
    if not non_default:
        return out

    storage_cfg = dict(out.get("storage")) if isinstance(out.get("storage"), dict) else {}
    mounts_cfg = dict(storage_cfg.get("mounts")) if isinstance(storage_cfg.get("mounts"), dict) else {}
    child_ids_set = {cid for cid, _m, _b in child_mount_bindings}

    # Ensure 1:1 uniqueness: strip child_ids from every other mount first.
    for mid_key, raw_mspec in list(mounts_cfg.items()):
        if not isinstance(raw_mspec, Mapping):
            continue
        entry = dict(raw_mspec)
        cur_epics = [str(x).strip() for x in (entry.get("epics") or []) if str(x).strip() and str(x).strip() not in child_ids_set]
        entry["epics"] = sorted(set(cur_epics))
        mounts_cfg[mid_key] = entry

    for cid, tgt_mount, tgt_backend in non_default:
        tgt_entry = dict(mounts_cfg.get(tgt_mount)) if isinstance(mounts_cfg.get(tgt_mount), Mapping) else {"backend": tgt_backend}
        tgt_epics = [str(x).strip() for x in (tgt_entry.get("epics") or []) if str(x).strip()]
        if cid not in tgt_epics:
            tgt_epics.append(cid)
        tgt_entry["epics"] = sorted(set(tgt_epics))
        mounts_cfg[tgt_mount] = tgt_entry

    storage_cfg["mounts"] = mounts_cfg
    out["storage"] = storage_cfg
    errs = cns_config.validate_storage_config(out)
    if errs:
        raise StorageError(f"Updated storage config failed validation: {'; '.join(errs)}")
    return out


def split_epic(
    repo_root: Path | str,
    epic_or_stream: str,
    *,
    into: int,
    target_mounts: Sequence[str] | None = None,
    child_epics: Sequence[str] | None = None,
    card_partitions: Sequence[Sequence[str]] | None = None,
    dry_run: bool = True,
    registry: StoreRegistry | None = None,
    lease_providers: Mapping[str, LeaseProvider] | None = None,
    viewer: ViewerContext | None = None,
    _allow_destructive_cleanup: bool = False,
    _force_non_monotonic_mutex: bool = False,
    _force_unredacted_narrowing: bool = False,
    _force_plaintext_index_leak: bool = False,
    _skip_tombstones_before_cas: bool = False,
    _receipt_fault_injector: Callable[[dict[str, bytes]], None] | None = None,
) -> EpicSplitResult:
    """Safely split `epic_or_stream` into `into` distinct single-mount child epics (`#108`, `#21`)."""
    root = Path(repo_root).expanduser().resolve()
    viewer_explicit = viewer is not None
    eff_viewer = viewer or _admin_viewer()

    def _display_ref_for_reason(raw_ref: str, *, owner_scope: str, target_scope: str) -> str:
        if not _scope_leq(target_scope, owner_scope):
            if not (viewer_explicit and eff_viewer.can_see(target_scope)):
                return cns_privacy.private_ref_token(raw_ref)
        return raw_ref

    if _allow_destructive_cleanup:
        verdict = evaluate_epic_split_gate(True, True, True, True, True, True, True, True, True, False)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=str(epic_or_stream),
            source_prefix="",
            source_mount=DEFAULT_MOUNT,
            source_scope="",
            into=int(into) if isinstance(into, int) and not isinstance(into, bool) else 0,
            reason="Autonomous destructive cleanup of source epic artifacts is forbidden.",
        )

    # 1. Privacy pin pre-check.
    pin_check = cns_privacy.verify_repo_privacy_pin(root)
    if pin_check.get("pinned") and not pin_check.get("valid"):
        verdict = evaluate_epic_split_gate(False, True, True, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=str(epic_or_stream),
            source_prefix="",
            source_mount=DEFAULT_MOUNT,
            source_scope="",
            into=int(into) if isinstance(into, int) and not isinstance(into, bool) else 0,
            reason=str(pin_check.get("message") or "Repository privacy pin mismatch."),
        )

    try:
        eff_registry = registry if registry is not None else StoreRegistry.for_repo(root)
    except StorageError as exc:
        verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=str(epic_or_stream),
            source_prefix="",
            source_mount=DEFAULT_MOUNT,
            source_scope="",
            into=int(into) if isinstance(into, int) and not isinstance(into, bool) else 0,
            reason=f"Multi-mount binding conflict in repository storage config: {exc}",
        )

    default_store = eff_registry.get_provider(DEFAULT_MOUNT)
    cfg_rel, cfg_data, cfg_ver = _read_repo_config_via_spi(root, default_store, eff_viewer)
    _bindings_map, split_epics_in_cfg = _epic_mount_bindings(cfg_data)

    try:
        src_mount, src_prefix, src_epic_id = _resolve_source_epic_location(
            root, epic_or_stream, cfg_data, eff_registry, eff_viewer
        )
    except ValueError as exc:
        verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=str(epic_or_stream),
            source_prefix="",
            source_mount=DEFAULT_MOUNT,
            source_scope="",
            into=int(into) if isinstance(into, int) and not isinstance(into, bool) else 0,
            reason=str(exc),
        )

    if src_epic_id in split_epics_in_cfg or not eff_registry.has_mount(src_mount):
        verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=src_epic_id,
            source_prefix=src_prefix,
            source_mount=src_mount,
            source_scope="",
            into=int(into) if isinstance(into, int) and not isinstance(into, bool) else 0,
            reason=f"Source epic {src_epic_id!r} violates single-authoritative-mount ownership.",
        )

    # Validate `--into` and `--target-mounts`.
    if isinstance(into, bool) or not isinstance(into, int) or into < 2:
        verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=src_epic_id,
            source_prefix=src_prefix,
            source_mount=src_mount,
            source_scope="",
            into=0,
            reason=f"--into must be an integer >= 2, got {into!r}.",
        )

    resolved_target_mounts: list[str] = []
    if target_mounts:
        raw_tms = [str(m).strip() for m in target_mounts if str(m).strip()]
        if len(raw_tms) == 1 and "," in raw_tms[0]:
            raw_tms = [x.strip() for x in raw_tms[0].split(",") if x.strip()]
        if len(raw_tms) == 1 and into > 1:
            resolved_target_mounts = [raw_tms[0]] * into
        elif len(raw_tms) == into:
            resolved_target_mounts = raw_tms
        else:
            verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
            return EpicSplitResult(
                ok=False,
                decision=verdict,
                dry_run=dry_run,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope="",
                into=into,
                reason=f"--target-mounts length ({len(raw_tms)}) must be 1 or equal to --into ({into}).",
            )
    else:
        resolved_target_mounts = [src_mount] * into

    for tm in resolved_target_mounts:
        try:
            validate_mount_id(tm)
        except Exception as exc:  # noqa: BLE001
            verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
            return EpicSplitResult(
                ok=False,
                decision=verdict,
                dry_run=dry_run,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope="",
                into=into,
                reason=f"Invalid target mount {tm!r}: {exc}",
            )
        if not eff_registry.has_mount(tm):
            verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
            return EpicSplitResult(
                ok=False,
                decision=verdict,
                dry_run=dry_run,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope="",
                into=into,
                reason=f"Target mount {tm!r} is not registered in storage.mounts.",
            )

    existing_ids = _discover_existing_epic_ids(root, cfg_data, eff_registry)
    ids_ok, child_ids, ids_err = _mint_child_epic_ids(src_epic_id, into, existing_ids, child_epics)
    if not ids_ok:
        verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=src_epic_id,
            source_prefix=src_prefix,
            source_mount=src_mount,
            source_scope="",
            into=into,
            reason=ids_err,
        )

    src_reg = eff_registry.get_mount(src_mount)
    src_store = src_reg.provider
    src_caps = src_store.capabilities()
    raw_entries = src_store.list_refs(src_prefix, viewer=eff_viewer, recursive=True)
    if not raw_entries:
        verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=src_epic_id,
            source_prefix=src_prefix,
            source_mount=src_mount,
            source_scope="",
            into=into,
            reason=f"Source epic {src_epic_id!r} not found at {src_prefix!r} on mount {src_mount!r}.",
        )

    try:
        validate_single_authoritative_mount_per_epic(
            src_epic_id,
            [e.ref for e in raw_entries],
            expected_mount=src_mount,
            expected_backend=src_caps.backend_id,
        )
    except ScopeViolationError as exc:
        verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=src_epic_id,
            source_prefix=src_prefix,
            source_mount=src_mount,
            source_scope="",
            into=into,
            reason=str(exc),
        )

    # Determine source epic scope & target mount scopes (Invariant 1: scope(src) <= scope(dst)).
    repo_def_scope = _repo_default_scope(root)
    src_disk_dir = (
        (Path(src_reg.root_path) / src_prefix)
        if src_reg.root_path is not None
        else (root / src_prefix)
    )
    src_is_priv = False
    try:
        src_is_priv = bool(cns_config._is_private_epic_root(src_disk_dir, repo_root=root))
    except Exception:  # noqa: BLE001
        src_is_priv = False
    src_scope = (
        SCOPE_LOCAL_PRIVATE
        if src_is_priv
        else (src_reg.default_scope if src_mount != DEFAULT_MOUNT else repo_def_scope)
    )

    # Check EPIC.md frontmatter on source to refine src_scope before locking.
    meta_sub = "_cns"
    for ent in raw_entries:
        parts = ent.ref.logical_key.split("/")
        if "_eos" in parts and "_cns" not in parts:
            meta_sub = "_eos"
        if ent.ref.logical_key.endswith(("/_cns/EPIC.md", "/_eos/EPIC.md")):
            raw_ep_b, _ = _read_artifact_bytes(src_store, ent.ref, viewer=eff_viewer, is_binary=False)
            ep_fm_pre, _ = _split_yaml_front_matter(raw_ep_b.decode("utf-8", errors="replace"))
            src_scope = _stricter_scope(src_scope, _scope_from_meta(ep_fm_pre, default_scope=src_scope))

    src_parent_prefix = src_prefix.rsplit("/", 1)[0] if "/" in src_prefix else "specs"
    default_prefix_is_private = (
        src_mount == DEFAULT_MOUNT
        and (
            src_parent_prefix.startswith(("internal/private", "internal/founder-private", ".cns-local", ".eos-local"))
            or src_is_priv
        )
    )
    mount_scopes_by_id: dict[str, str] = {}
    child_scopes_list: list[str] = []
    for tm in resolved_target_mounts:
        tm_reg = eff_registry.get_mount(tm)
        if tm != DEFAULT_MOUNT:
            tm_scope = tm_reg.default_scope
        else:
            tm_scope = SCOPE_LOCAL_PRIVATE if default_prefix_is_private else repo_def_scope
        mount_scopes_by_id[tm] = tm_scope
        child_scopes_list.append(tm_scope)
        if not _scope_leq(src_scope, tm_scope):
            verdict = evaluate_epic_split_gate(False, True, True, True, True, True, True, True, True, True)
            return EpicSplitResult(
                ok=False,
                decision=verdict,
                dry_run=dry_run,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope=src_scope,
                into=into,
                reason=(
                    f"Scope widening denied: cannot split {src_epic_id!r} (scope={src_scope!r}) "
                    f"onto less-strict mount {tm!r} (scope={tm_scope!r})."
                ),
            )

    # Invariant 2: plaintext disk index policy honored on all target mounts.
    pt_ok, pt_err = _check_plaintext_index_policy(cfg_data, resolved_target_mounts, mount_scopes_by_id, eff_registry)
    if _force_plaintext_index_leak or not pt_ok:
        verdict = evaluate_epic_split_gate(True, False, True, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=src_epic_id,
            source_prefix=src_prefix,
            source_mount=src_mount,
            source_scope=src_scope,
            into=into,
            reason=pt_err or "Target mount violates allow_plaintext_disk_index=false policy.",
        )

    # Invariant 4: canonical lexicographic `(mount_id, epic_id)` lock ordering.
    raw_lock_pairs: list[tuple[str, str]] = [(src_mount, src_epic_id)]
    for cid_ep, tm in zip(child_ids, resolved_target_mounts):
        raw_lock_pairs.append((tm, cid_ep))
    ordered_lock_pairs = sorted(set(raw_lock_pairs))
    if _force_non_monotonic_mutex:
        ordered_lock_pairs = list(reversed(ordered_lock_pairs))
    is_monotonic = ordered_lock_pairs == sorted(ordered_lock_pairs)
    lock_order_labels = tuple(f"{m}:{e}" for m, e in ordered_lock_pairs)
    if not is_monotonic:
        verdict = evaluate_epic_split_gate(True, True, True, False, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=False,
            decision=verdict,
            dry_run=dry_run,
            applied=False,
            source_epic_id=src_epic_id,
            source_prefix=src_prefix,
            source_mount=src_mount,
            source_scope=src_scope,
            into=into,
            lock_order=lock_order_labels,
            reason="Non-lexicographic mount+epic mutex acquisition order denied.",
        )

    unique_ordered_mounts = sorted({m for m, _e in ordered_lock_pairs})
    lp_map: dict[str, LeaseProvider] = {}
    for mid in unique_ordered_mounts:
        m_reg = eff_registry.get_mount(mid)
        lp_map[mid] = _resolve_lease_provider_for_mount(
            mid,
            m_reg.provider,
            m_reg.root_path,
            repo_root=root,
            prefix=src_prefix if mid == src_mount else f"specs/{src_epic_id}",
            dry_run=dry_run,
            explicit_providers=lease_providers,
        )

    src_meta_rel = f"{src_prefix}/{meta_sub}"
    journal_ref = ObjRef(
        backend=src_caps.backend_id,
        mount=src_mount,
        logical_key=f"{src_meta_rel}/{SPLITTING_JOURNAL_FILENAME}",
    )

    phases_completed: list[str] = []

    def _lock_key_for_mount(mid: str) -> str:
        m_reg = eff_registry.get_mount(mid)
        if mid == src_mount and m_reg.root_path is not None and (Path(m_reg.root_path) / src_prefix).is_dir():
            return str(Path(m_reg.root_path) / src_prefix)
        return "|".join(e for m, e in ordered_lock_pairs if m == mid)

    with acquire_multi_mount_mutexes(
        lp_map,
        unique_ordered_mounts,
        "epic",
        key_for_mount=_lock_key_for_mount,
        shared=dry_run,
    ):

        # Re-read all source epic entries under mutex.
        entries_locked = sorted(
            src_store.list_refs(src_prefix, viewer=eff_viewer, recursive=True),
            key=lambda e: e.ref.logical_key,
        )
        payloads: dict[str, bytes] = {}
        entry_by_key: dict[str, ArtifactEntry] = {}
        for ent in entries_locked:
            key = ent.ref.logical_key
            if key.rsplit("/", 1)[-1] == ".cns.lock":
                continue
            data_b, _sc = _read_artifact_bytes(src_store, ent.ref, viewer=eff_viewer, is_binary=ent.is_binary)
            payloads[key] = data_b
            entry_by_key[key] = ent

        # Invariant 5: Check uncommitted `.splitting_to.json` / `.relocating_to.json` / `relocated_to.json` and active leases.
        active_blockers: list[str] = []
        for ctrl_name in (SPLITTING_JOURNAL_FILENAME, RELOCATING_MARKER_FILENAME, RELOCATED_TOMBSTONE_FILENAME):
            for mdir in ("_cns", "_eos"):
                ckey = f"{src_prefix}/{mdir}/{ctrl_name}"
                if ckey not in payloads:
                    continue
                if ctrl_name == RELOCATED_TOMBSTONE_FILENAME:
                    active_blockers.append(f"relocated_tombstone:{ckey}")
                    continue
                try:
                    jdoc = json.loads(payloads[ckey].decode("utf-8"))
                except Exception:  # noqa: BLE001
                    active_blockers.append(f"corrupt_journal:{ckey}")
                    continue
                jstate = str(jdoc.get("state") or "").strip().lower()
                if ctrl_name == SPLITTING_JOURNAL_FILENAME and (
                    jstate in ("splitting", "quiesced") or bool(jdoc.get("read_only"))
                ):
                    active_blockers.append(f"active_split_journal:{ckey} (state={jstate or 'splitting'})")
                elif ctrl_name == RELOCATING_MARKER_FILENAME and bool(jdoc.get("read_only")):
                    active_blockers.append(f"active_relocation_marker:{ckey} (state={jstate})")

        # Parse all cards in E_src.
        all_cards_meta: dict[str, dict[str, Any]] = {}
        all_cards_body: dict[str, str] = {}
        all_cards_key: dict[str, str] = {}
        movable_cards: dict[str, dict[str, Any]] = {}
        staying_cards: dict[str, dict[str, Any]] = {}

        work_prefix = f"{src_meta_rel}/work/"
        for key, raw_b in sorted(payloads.items()):
            if not key.startswith(work_prefix) or not key.endswith(".md"):
                continue
            rel_after = key[len(work_prefix) :]
            if "/" in rel_after:
                continue
            text_c = raw_b.decode("utf-8", errors="replace")
            fm_c, body_c = _split_yaml_front_matter(text_c)
            cid = str(fm_c.get("id") or Path(key).stem).strip()
            if not cid:
                continue
            fm_c["id"] = cid
            all_cards_meta[cid] = fm_c
            all_cards_body[cid] = body_c
            all_cards_key[cid] = key
            st_c = str(fm_c.get("status") or "").strip().lower()
            if st_c == "moved":
                staying_cards[cid] = fm_c
            else:
                movable_cards[cid] = fm_c

        # Resolve partition across `1..into`.
        partition_lists: list[list[str]] = []
        if card_partitions is not None:
            if len(card_partitions) != into:
                verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
                return EpicSplitResult(
                    ok=False,
                    decision=verdict,
                    dry_run=dry_run,
                    applied=False,
                    source_epic_id=src_epic_id,
                    source_prefix=src_prefix,
                    source_mount=src_mount,
                    source_scope=src_scope,
                    into=into,
                    lock_order=lock_order_labels,
                    reason=f"card_partitions count ({len(card_partitions)}) must equal --into ({into}).",
                )
            seen_part_cards: set[str] = set()
            for idx_p, plist in enumerate(card_partitions):
                clean_p = [str(x).strip() for x in plist if str(x).strip()]
                if not clean_p:
                    verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
                    return EpicSplitResult(
                        ok=False,
                        decision=verdict,
                        dry_run=dry_run,
                        applied=False,
                        source_epic_id=src_epic_id,
                        source_prefix=src_prefix,
                        source_mount=src_mount,
                        source_scope=src_scope,
                        into=into,
                        lock_order=lock_order_labels,
                        reason=f"Partition {idx_p + 1} is empty; every child epic must receive >= 1 card.",
                    )
                for cid in clean_p:
                    if cid in seen_part_cards or cid not in movable_cards:
                        verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
                        return EpicSplitResult(
                            ok=False,
                            decision=verdict,
                            dry_run=dry_run,
                            applied=False,
                            source_epic_id=src_epic_id,
                            source_prefix=src_prefix,
                            source_mount=src_mount,
                            source_scope=src_scope,
                            into=into,
                            lock_order=lock_order_labels,
                            reason=f"Card {cid!r} is duplicated across partitions or not a movable card in {src_epic_id!r}.",
                        )
                    seen_part_cards.add(cid)
                partition_lists.append(sorted(clean_p))
            for cid, fm_c in movable_cards.items():
                if cid not in seen_part_cards:
                    staying_cards[cid] = fm_c
        else:
            if len(movable_cards) < into:
                verdict = evaluate_epic_split_gate(True, True, False, True, True, True, True, True, True, True)
                return EpicSplitResult(
                    ok=False,
                    decision=verdict,
                    dry_run=dry_run,
                    applied=False,
                    source_epic_id=src_epic_id,
                    source_prefix=src_prefix,
                    source_mount=src_mount,
                    source_scope=src_scope,
                    into=into,
                    lock_order=lock_order_labels,
                    reason=f"Source epic {src_epic_id!r} has only {len(movable_cards)} movable card(s); cannot split --into {into}.",
                )
            partition_lists = _partition_cards_balanced(movable_cards, into, src_epic_id, child_scopes_list)

        moving_card_to_child: dict[str, str] = {}
        child_to_scope: dict[str, str] = {}
        child_to_mount: dict[str, str] = {}
        for idx_c, child_id in enumerate(child_ids):
            child_to_scope[child_id] = child_scopes_list[idx_c]
            child_to_mount[child_id] = resolved_target_mounts[idx_c]
            for cid in partition_lists[idx_c]:
                moving_card_to_child[cid] = child_id

        # Check active claims and TTL leases across all moving cards (and check card-level scope <= child scope).
        src_lp = lp_map.get(src_mount)
        src_lp_ttl = bool(src_lp is not None and src_lp.capabilities().supports_ttl)
        for cid, child_id in sorted(moving_card_to_child.items()):
            fm_c = all_cards_meta[cid]
            card_sc = _scope_from_meta(fm_c, default_scope=src_scope)
            if not _scope_leq(card_sc, child_to_scope[child_id]):
                verdict = evaluate_epic_split_gate(False, True, True, True, True, True, True, True, True, True)
                disp_child = _display_ref_for_reason(
                    child_id,
                    owner_scope=src_scope,
                    target_scope=child_to_scope[child_id],
                )
                return EpicSplitResult(
                    ok=False,
                    decision=verdict,
                    dry_run=dry_run,
                    applied=False,
                    source_epic_id=src_epic_id,
                    source_prefix=src_prefix,
                    source_mount=src_mount,
                    source_scope=src_scope,
                    into=into,
                    lock_order=lock_order_labels,
                    reason=(
                        f"Card {cid!r} (scope={card_sc!r}) cannot move into less-strict child {disp_child!r} "
                        f"(scope={child_to_scope[child_id]!r})."
                    ),
                )
            st_c = str(fm_c.get("status") or "").strip().lower()
            holder_c = str(fm_c.get("owner") or fm_c.get("agent") or "").strip()
            if st_c == "in_progress" and holder_c:
                active_blockers.append(f"claim:{src_epic_id}/{cid} (holder={holder_c})")
            if src_lp_ttl and src_lp is not None:
                lref = ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=f"{src_epic_id}/{cid}")
                try:
                    lrec = src_lp.inspect(lref)
                except Exception:  # noqa: BLE001
                    lrec = None
                if lrec is not None and lrec.is_active():
                    active_blockers.append(f"ttl_lease:{src_epic_id}/{cid} (holder={lrec.holder})")

        if active_blockers:
            verdict = evaluate_epic_split_gate(True, True, True, True, False, True, True, True, True, True)
            return EpicSplitResult(
                ok=False,
                decision=verdict,
                dry_run=dry_run,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope=src_scope,
                into=into,
                lock_order=lock_order_labels,
                active_leases=tuple(sorted(set(active_blockers))),
                reason=f"Split blocked by {len(active_blockers)} active lease(s) or split/relocation journal(s).",
            )

        # Invariant 6: Rewrite cross-cut `depends_on` and `wake_on.card_done` edges + validate DAG & scope flow.
        rewritten_deps_count = 0
        rewritten_wake_count = 0
        dag_edges: dict[str, list[str]] = {}
        dag_errors: list[str] = []

        rewritten_child_cards: dict[str, dict[str, tuple[dict[str, Any], str, str]]] = {
            ch_id: {} for ch_id in child_ids
        }
        rewritten_staying_cards: dict[str, tuple[dict[str, Any], str]] = {}

        def _rewrite_card_edges(
            cid: str,
            owner_epic_id: str,
            owner_scope: str,
            fm_orig: Mapping[str, Any],
        ) -> tuple[dict[str, Any], int, int]:
            nonlocal dag_errors
            fm_new = dict(fm_orig)
            dep_rewrites = 0
            wake_rewrites = 0
            q_self = f"{owner_epic_id}/{cid}"
            out_neighbors: list[str] = []

            raw_deps = fm_new.get("depends_on")
            if isinstance(raw_deps, list):
                new_deps: list[str] = []
                for raw_d in raw_deps:
                    ds = str(raw_d).strip()
                    if not ds:
                        continue
                    local_target: str | None = None
                    if "/" not in ds:
                        local_target = ds
                    elif ds.startswith(f"{src_epic_id}/"):
                        local_target = ds.split("/", 1)[1]

                    if local_target is not None:
                        if local_target in moving_card_to_child:
                            tgt_ep = moving_card_to_child[local_target]
                            tgt_sc = child_to_scope[tgt_ep]
                            if not _scope_leq(tgt_sc, owner_scope):
                                disp_dep_tgt = _display_ref_for_reason(
                                    f"{tgt_ep}/{local_target}",
                                    owner_scope=owner_scope,
                                    target_scope=tgt_sc,
                                )
                                dag_errors.append(
                                    f"Cross-scope dependency leak: {q_self} (scope={owner_scope}) depends on "
                                    f"{disp_dep_tgt} (stricter scope={tgt_sc})."
                                )
                            rew_d = local_target if tgt_ep == owner_epic_id else f"{tgt_ep}/{local_target}"
                            if rew_d != ds:
                                dep_rewrites += 1
                            new_deps.append(rew_d)
                            out_neighbors.append(f"{tgt_ep}/{local_target}")
                        elif local_target in all_cards_meta:
                            rew_d = local_target if owner_epic_id == src_epic_id else f"{src_epic_id}/{local_target}"
                            if rew_d != ds:
                                dep_rewrites += 1
                            new_deps.append(rew_d)
                            out_neighbors.append(f"{src_epic_id}/{local_target}")
                        else:
                            dag_errors.append(f"{q_self}: dangling depends_on reference {ds!r}")
                            new_deps.append(ds)
                    else:
                        new_deps.append(ds)
                        out_neighbors.append(ds)
                fm_new["depends_on"] = new_deps

            raw_wo = fm_new.get("wake_on")
            if isinstance(raw_wo, Mapping) and "card_done" in raw_wo:
                wo_new = dict(raw_wo)
                cd_raw = str(wo_new["card_done"]).strip()
                cd_local: str | None = None
                if "/" not in cd_raw:
                    cd_local = cd_raw
                elif cd_raw.startswith(f"{src_epic_id}/"):
                    cd_local = cd_raw.split("/", 1)[1]
                if cd_local is not None:
                    if cd_local in moving_card_to_child:
                        tgt_ep = moving_card_to_child[cd_local]
                        tgt_sc = child_to_scope[tgt_ep]
                        if not _scope_leq(tgt_sc, owner_scope):
                            disp_wake_tgt = _display_ref_for_reason(
                                f"{tgt_ep}/{cd_local}",
                                owner_scope=owner_scope,
                                target_scope=tgt_sc,
                            )
                            dag_errors.append(
                                f"Cross-scope wake_on.card_done leak: {q_self} (scope={owner_scope}) references "
                                f"{disp_wake_tgt} (stricter scope={tgt_sc})."
                            )
                        rew_cd = cd_local if tgt_ep == owner_epic_id else f"{tgt_ep}/{cd_local}"
                        if rew_cd != cd_raw:
                            wake_rewrites += 1
                        wo_new["card_done"] = rew_cd
                        out_neighbors.append(f"{tgt_ep}/{cd_local}")
                    elif cd_local in all_cards_meta:
                        rew_cd = cd_local if owner_epic_id == src_epic_id else f"{src_epic_id}/{cd_local}"
                        if rew_cd != cd_raw:
                            wake_rewrites += 1
                        wo_new["card_done"] = rew_cd
                    else:
                        dag_errors.append(f"{q_self}: dangling wake_on.card_done reference {cd_raw!r}")
                fm_new["wake_on"] = wo_new

            dag_edges[q_self] = out_neighbors
            return (fm_new, dep_rewrites, wake_rewrites)

        today_str = _today_ymd()
        for idx_c, child_id in enumerate(child_ids):
            ch_scope = child_to_scope[child_id]
            for cid in partition_lists[idx_c]:
                orig_fm = all_cards_meta[cid]
                orig_body = all_cards_body[cid]
                src_acc_sha = _extract_acceptance_sha256(orig_body)
                fm_rew, d_cnt, w_cnt = _rewrite_card_edges(cid, child_id, ch_scope, orig_fm)
                rewritten_deps_count += d_cnt
                rewritten_wake_count += w_cnt
                fm_rew["promoted_from"] = f"{src_epic_id}/{cid}"
                fm_rew["updated"] = today_str
                if ch_scope == SCOPE_LOCAL_PRIVATE:
                    fm_rew["visibility"] = SCOPE_LOCAL_PRIVATE
                    fm_rew["scope_id"] = SCOPE_LOCAL_PRIVATE
                elif ch_scope == SCOPE_REPO_PRIVATE and src_scope == SCOPE_PUBLIC:
                    fm_rew["visibility"] = SCOPE_REPO_PRIVATE
                    fm_rew["scope_id"] = SCOPE_REPO_PRIVATE
                body_rew = _append_history_line(
                    orig_body,
                    f"- {today_str} — promoted from {src_epic_id}/{cid} via `cns epic split`.",
                )
                rewritten_child_cards[child_id][cid] = (fm_rew, body_rew, src_acc_sha)

        for cid, st_fm in sorted(staying_cards.items()):
            if str(st_fm.get("status") or "").strip().lower() == "moved":
                continue
            fm_st_rew, d_cnt, w_cnt = _rewrite_card_edges(cid, src_epic_id, src_scope, st_fm)
            if d_cnt > 0 or w_cnt > 0:
                rewritten_deps_count += d_cnt
                rewritten_wake_count += w_cnt
                fm_st_rew["updated"] = today_str
                rewritten_staying_cards[cid] = (fm_st_rew, all_cards_body[cid])

        cycles = _detect_dag_cycles(dag_edges)
        if cycles:
            safe_cycle_nodes: list[str] = []
            for cnode in cycles[0]:
                node_ep = cnode.split("/", 1)[0] if "/" in cnode else ""
                node_sc = child_to_scope.get(node_ep, src_scope)
                safe_cycle_nodes.append(
                    _display_ref_for_reason(cnode, owner_scope=src_scope, target_scope=node_sc)
                )
            dag_errors.append("Dependency cycle introduced across split cut: " + " -> ".join(safe_cycle_nodes))

        # Build `split_children` barrier for `E_src` (Invariant 6 + Invariant 7 PRIV-06 redaction).
        split_children_barrier: list[str] = []
        child_narrowed: dict[str, bool] = {}
        for child_id in child_ids:
            ch_scope = child_to_scope[child_id]
            narrowed = not _scope_leq(ch_scope, src_scope)
            child_narrowed[child_id] = narrowed
            if narrowed and not _force_unredacted_narrowing:
                split_children_barrier.append(cns_privacy.private_ref_token(child_id))
            else:
                split_children_barrier.append(child_id)

        if dag_errors or len(split_children_barrier) != into:
            verdict = evaluate_epic_split_gate(True, True, True, True, True, False, True, True, True, True)
            return EpicSplitResult(
                ok=False,
                decision=verdict,
                dry_run=dry_run,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope=src_scope,
                into=into,
                lock_order=lock_order_labels,
                reason="; ".join(dag_errors) if dag_errors else "Invalid split_children wake barrier.",
            )

        # Invariant 7: Build read-only `status: moved` stubs for `E_src` and verify PRIV-06 non-interference.
        source_stubs: dict[str, tuple[dict[str, Any], str, str]] = {}
        priv06_leaks: list[str] = []
        for idx_c, child_id in enumerate(child_ids):
            narrowed = child_narrowed[child_id]
            for cid in partition_lists[idx_c]:
                orig_fm = dict(all_cards_meta[cid])
                orig_body = all_cards_body[cid]
                raw_target_ref = f"{child_id}/{cid}"
                stub_target = (
                    cns_privacy.private_ref_token(raw_target_ref)
                    if (narrowed and not _force_unredacted_narrowing)
                    else raw_target_ref
                )
                old_st = str(orig_fm.get("status") or "todo").strip()
                stub_fm = dict(orig_fm)
                stub_fm["status"] = "moved"
                stub_fm["moved_to"] = stub_target
                stub_fm["updated"] = today_str
                for clr_key in (
                    "owner",
                    "agent",
                    "started",
                    "claimed_at",
                    "claimed_session_id",
                    "owner_pid",
                    "worktree",
                    "branch",
                    "awaiting",
                    "question",
                ):
                    if clr_key in stub_fm:
                        stub_fm[clr_key] = None
                if "hold" in stub_fm:
                    stub_fm["hold"] = False
                # Closed (`moved`) cards cannot carry `wake_on` per `validate_wake_on_schema`.
                stub_fm.pop("wake_on", None)
                stub_body = _append_history_line(
                    orig_body,
                    f"- {today_str} — status {old_st} -> moved ({stub_target}) via `cns epic split`.",
                )
                rendered_stub = _dump_markdown_with_front_matter(stub_fm, stub_body)
                if narrowed and child_id in rendered_stub:
                    disp_leak_child = _display_ref_for_reason(
                        child_id,
                        owner_scope=src_scope,
                        target_scope=child_to_scope[child_id],
                    )
                    priv06_leaks.append(f"Stub {src_epic_id}/{cid} leaked stricter child ID {disp_leak_child!r}")
                source_stubs[cid] = (stub_fm, stub_body, rendered_stub)

        for child_id, b_tok in zip(child_ids, split_children_barrier):
            if child_narrowed[child_id] and child_id in b_tok:
                disp_bar_child = _display_ref_for_reason(
                    child_id,
                    owner_scope=src_scope,
                    target_scope=child_to_scope[child_id],
                )
                priv06_leaks.append(f"split_children barrier on {src_epic_id!r} leaked stricter child ID {disp_bar_child!r}")

        if priv06_leaks:
            verdict = evaluate_epic_split_gate(True, True, True, True, True, True, False, True, True, True)
            return EpicSplitResult(
                ok=False,
                decision=verdict,
                dry_run=dry_run,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope=src_scope,
                into=into,
                lock_order=lock_order_labels,
                reason="; ".join(priv06_leaks),
            )

        # Invariant 8: Collect referenced `verify-*.log` & `evidence` blobs and check source SHA-256 + acceptance parity.
        # Map evidence rel path (under `evidence/...`) -> `(src_logical_key, bytes, sha256_prefixed, is_binary)`.
        child_evidence_blobs: dict[str, dict[str, tuple[bytes, str, bool]]] = {ch_id: {} for ch_id in child_ids}
        child_lineage_manifests: dict[str, dict[str, Any]] = {}
        receipt_errors: list[str] = []

        for idx_c, child_id in enumerate(child_ids):
            ch_mount = child_to_mount[child_id]
            lineage_children_rows: list[dict[str, Any]] = []
            for cid in partition_lists[idx_c]:
                fm_rew, body_rew, src_acc_sha = rewritten_child_cards[child_id][cid]
                dst_acc_sha = _extract_acceptance_sha256(body_rew)
                if src_acc_sha != dst_acc_sha:
                    receipt_errors.append(f"Acceptance SHA-256 drifted on {child_id}/{cid}: {src_acc_sha} != {dst_acc_sha}")

                ev_refs: list[str] = []
                raw_ev_list = fm_rew.get("evidence")
                if isinstance(raw_ev_list, list):
                    for item in raw_ev_list:
                        rel_ev = _parse_evidence_rel(str(item))
                        if rel_ev:
                            ev_refs.append(rel_ev)
                rec_ev_hashes = fm_rew.get("evidence_hashes")
                if isinstance(rec_ev_hashes, Mapping):
                    for k_ev in rec_ev_hashes.keys():
                        rel_ev = _parse_evidence_rel(str(k_ev))
                        if rel_ev and rel_ev not in ev_refs:
                            ev_refs.append(rel_ev)
                # Also auto-include canonical `evidence/verify-<cid>.log` if present on source.
                default_v_rel = f"evidence/verify-{cid}.log"
                if (
                    f"{src_meta_rel}/{default_v_rel}" in payloads
                    or f"{src_prefix}/{default_v_rel}" in payloads
                ) and default_v_rel not in ev_refs:
                    ev_refs.append(default_v_rel)

                card_ev_hashes_pinned: dict[str, str] = {}
                verify_log_shas: list[str] = []
                for rel_ev in ev_refs:
                    norm_ev = rel_ev if rel_ev.startswith("evidence/") else f"evidence/{rel_ev.lstrip('/')}"
                    cand_keys = (
                        f"{src_meta_rel}/{norm_ev}",
                        f"{src_prefix}/{norm_ev}",
                        f"{src_meta_rel}/{rel_ev}",
                        f"{src_prefix}/{rel_ev}",
                    )
                    matched_key = next((ck for ck in cand_keys if ck in payloads), None)
                    if matched_key is None:
                        receipt_errors.append(f"Missing referenced evidence {rel_ev!r} for card {src_epic_id}/{cid}")
                        continue
                    ev_bytes = payloads[matched_key]
                    ev_sha = f"sha256:{hashlib.sha256(ev_bytes).hexdigest()}"
                    if isinstance(rec_ev_hashes, Mapping):
                        for hk, hv in rec_ev_hashes.items():
                            if _parse_evidence_rel(str(hk)) == rel_ev:
                                exp_hv = str(hv).strip()
                                if exp_hv and not exp_hv.startswith("sha256:"):
                                    exp_hv = f"sha256:{exp_hv}"
                                if exp_hv and exp_hv.lower() != ev_sha.lower():
                                    receipt_errors.append(
                                        f"Source evidence SHA-256 mismatch for {src_epic_id}/{cid} ({rel_ev}): "
                                        f"recorded={exp_hv} actual={ev_sha}"
                                    )
                    is_bin = bool(entry_by_key[matched_key].is_binary) if matched_key in entry_by_key else False
                    child_evidence_blobs[child_id][norm_ev] = (ev_bytes, ev_sha, is_bin)
                    card_ev_hashes_pinned[norm_ev] = ev_sha
                    if Path(norm_ev).name.startswith("verify-") and norm_ev.endswith(".log"):
                        verify_log_shas.append(ev_sha)

                if card_ev_hashes_pinned and isinstance(fm_rew.get("evidence_hashes"), Mapping):
                    merged_eh = dict(fm_rew["evidence_hashes"])
                    for k_pin, v_pin in card_ev_hashes_pinned.items():
                        merged_eh.setdefault(k_pin, v_pin)
                    fm_rew["evidence_hashes"] = merged_eh

                row_entry: dict[str, Any] = {
                    "source_epic": src_epic_id,
                    "target_epic": child_id,
                    "source_card": cid,
                    "target_card": cid,
                    "acceptance_sha256": dst_acc_sha,
                    "evidence_hashes": card_ev_hashes_pinned,
                }
                if len(verify_log_shas) == 1:
                    row_entry["receipt_sha256"] = verify_log_shas[0]
                lineage_children_rows.append(row_entry)

            child_lineage_manifests[child_id] = {
                "schema": "cns.split_lineage_receipt.v1",
                "source_epic": src_epic_id,
                "target_epic": child_id,
                "source_mount": src_mount,
                "target_mount": ch_mount,
                "split_at": _utc_now_iso(),
                "children": lineage_children_rows,
            }

        if receipt_errors:
            verdict = evaluate_epic_split_gate(True, True, True, True, True, True, True, False, True, True)
            return EpicSplitResult(
                ok=False,
                decision=verdict,
                dry_run=dry_run,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope=src_scope,
                into=into,
                lock_order=lock_order_labels,
                reason="; ".join(receipt_errors),
            )

        # Compute target prefix & dry-run / apply child summaries.
        src_parent_prefix = src_prefix.rsplit("/", 1)[0] if "/" in src_prefix else "specs"
        child_prefixes: dict[str, str] = {}
        for child_id in child_ids:
            tm = child_to_mount[child_id]
            child_prefixes[child_id] = f"specs/{child_id}" if tm != DEFAULT_MOUNT else f"{src_parent_prefix}/{child_id}"

        # Build child artifact maps `(logical_key -> (bytes, scope_id, is_binary))` for each child epic.
        src_epic_md_key = next(
            (k for k in (f"{src_meta_rel}/EPIC.md", f"{src_prefix}/_cns/EPIC.md", f"{src_prefix}/_eos/EPIC.md") if k in payloads),
            None,
        )
        src_epic_fm: dict[str, Any] = {}
        src_epic_body = "\n"
        if src_epic_md_key is not None:
            src_epic_fm, src_epic_body = _split_yaml_front_matter(
                payloads[src_epic_md_key].decode("utf-8", errors="replace")
            )
        src_title = str(src_epic_fm.get("title") or src_epic_id).strip()
        src_scope_line = str(src_epic_fm.get("scope") or f"Split shard of {src_epic_id}").strip()
        src_decisions_bytes = payloads.get(f"{src_meta_rel}/DECISIONS.md") or (
            f"# {src_epic_id} Decisions\n"
        ).encode("utf-8")

        child_object_maps: dict[str, dict[str, tuple[bytes, ScopeId, bool]]] = {}
        child_manifest_shas: dict[str, str] = {}
        for idx_c, child_id in enumerate(child_ids):
            ch_mount = child_to_mount[child_id]
            ch_scope = child_to_scope[child_id]
            ch_pfx = child_prefixes[child_id]
            ch_meta_pfx = f"{ch_pfx}/_cns"
            obj_map: dict[str, tuple[bytes, ScopeId, bool]] = {}

            all_child_closed = all(
                str(rewritten_child_cards[child_id][cid][0].get("status") or "").strip().lower()
                in ("done", "dropped", "moved")
                for cid in partition_lists[idx_c]
            )
            ch_ep_fm: dict[str, Any] = {
                "id": child_id,
                "title": f"{src_title} (Shard {idx_c + 1}/{into})",
                "status": "complete" if all_child_closed else "active",
                "scope": f"{src_scope_line} — shard {idx_c + 1}/{into} split from {src_epic_id}",
                "supersedes": [],
                "superseded_by": [],
                "tracked_by": ["_cns/STATE.md"],
                "open_items": [],
                "split_parent": src_epic_id,
            }
            if ch_scope in (SCOPE_LOCAL_PRIVATE, SCOPE_REPO_PRIVATE):
                ch_ep_fm["visibility"] = ch_scope
                ch_ep_fm["scope_id"] = ch_scope
            ch_epic_md_bytes = _dump_markdown_with_front_matter(
                ch_ep_fm,
                src_epic_body if src_epic_body.strip() else f"\n# {child_id}\n",
            ).encode("utf-8")
            obj_map[f"{ch_meta_pfx}/EPIC.md"] = (ch_epic_md_bytes, ch_scope, False)
            obj_map[f"{ch_meta_pfx}/DECISIONS.md"] = (src_decisions_bytes, ch_scope, False)
            state_stub = (
                f"# {child_id} — State\n\n"
                "<!-- eos:auto:start -->\n"
                f"_Split shard {idx_c + 1}/{into} from {src_epic_id}._\n"
                "<!-- eos:auto:end -->\n"
            ).encode("utf-8")
            obj_map[f"{ch_meta_pfx}/STATE.md"] = (state_stub, ch_scope, False)

            for cid in partition_lists[idx_c]:
                fm_c, body_c, _acc = rewritten_child_cards[child_id][cid]
                card_bytes = _dump_markdown_with_front_matter(fm_c, body_c).encode("utf-8")
                obj_map[f"{ch_meta_pfx}/work/{cid}.md"] = (card_bytes, ch_scope, False)

            for norm_ev, (ev_bytes, _ev_sha, is_bin) in sorted(child_evidence_blobs[child_id].items()):
                obj_map[f"{ch_meta_pfx}/{norm_ev}"] = (ev_bytes, ch_scope, is_bin)
                # Mirror under `<epic>/evidence/` if source also stored evidence at `<epic>/evidence/`.
                if f"{src_prefix}/{norm_ev}" in payloads:
                    obj_map[f"{ch_pfx}/{norm_ev}"] = (ev_bytes, ch_scope, is_bin)

            lineage_bytes = (
                json.dumps(child_lineage_manifests[child_id], indent=2, sort_keys=True) + "\n"
            ).encode("utf-8")
            obj_map[f"{ch_meta_pfx}/{SPLIT_LINEAGE_RECEIPT_FILENAME}"] = (lineage_bytes, ch_scope, False)

            manifest_lines = [
                f"{k}|{hashlib.sha256(v[0]).hexdigest()}|{len(v[0])}"
                for k, v in sorted(obj_map.items())
            ]
            child_manifest_shas[child_id] = hashlib.sha256(
                "\n".join(manifest_lines).encode("utf-8")
            ).hexdigest()
            child_object_maps[child_id] = obj_map

        summaries: list[SplitChildSummary] = []
        total_ev_copied = 0
        for idx_c, child_id in enumerate(child_ids):
            tm = child_to_mount[child_id]
            tm_caps = eff_registry.get_mount(tm).provider.capabilities()
            ev_n = len(child_evidence_blobs[child_id])
            total_ev_copied += ev_n
            summaries.append(
                SplitChildSummary(
                    child_epic_id=child_id,
                    target_mount=tm,
                    target_backend=tm_caps.backend_id,
                    target_prefix=child_prefixes[child_id],
                    scope_id=child_to_scope[child_id],
                    narrowed_from_source=child_narrowed[child_id],
                    barrier_token_on_source=split_children_barrier[idx_c],
                    card_ids=tuple(partition_lists[idx_c]),
                    evidence_copied_count=ev_n,
                    lineage_receipt_ref=f"cns://{tm_caps.backend_id}/{tm}/{child_prefixes[child_id]}/_cns/{SPLIT_LINEAGE_RECEIPT_FILENAME}",
                    manifest_sha256=child_manifest_shas[child_id],
                )
            )

        if dry_run:
            phases_completed.extend(["PREFLIGHT", "DRY_RUN_PLAN"])
            verdict = evaluate_epic_split_gate(True, True, True, True, True, True, True, True, True, True)
            return EpicSplitResult(
                ok=True,
                decision=verdict,
                dry_run=True,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope=src_scope,
                into=into,
                children=tuple(summaries),
                split_children_barrier=tuple(split_children_barrier),
                rewritten_depends_on_count=rewritten_deps_count,
                rewritten_wake_on_count=rewritten_wake_count,
                evidence_copied_count=total_ev_copied,
                lock_order=lock_order_labels,
                phases_completed=tuple(phases_completed),
                config_path=cfg_rel,
                reason=f"Dry-run passed: {src_epic_id} splits cleanly into {into} single-mount child epics.",
            )

        if _skip_tombstones_before_cas:
            verdict = evaluate_epic_split_gate(True, True, True, True, True, True, True, True, False, True)
            return EpicSplitResult(
                ok=False,
                decision=verdict,
                dry_run=False,
                applied=False,
                source_epic_id=src_epic_id,
                source_prefix=src_prefix,
                source_mount=src_mount,
                source_scope=src_scope,
                into=into,
                lock_order=lock_order_labels,
                reason="Cutover denied: tombstones on E_src must be committed before config CAS.",
            )

        # ------------------------------------------------------------------
        # Phase 1: QUIESCE — Write `.splitting_to.json` crash-safe journal on `E_src`
        # (PRIV-06 safe: uses `split_children_barrier` tokens so stricter child IDs never leak!)
        # ------------------------------------------------------------------
        journal_started_at = _utc_now_iso()
        journal_children_public_safe = [
            {
                "barrier_ref": split_children_barrier[idx_c],
                "target_mount": (
                    cns_privacy.private_ref_token(child_to_mount[child_id])
                    if child_narrowed[child_id]
                    else child_to_mount[child_id]
                ),
                "card_count": len(partition_lists[idx_c]),
                "manifest_sha256": child_manifest_shas[child_id],
            }
            for idx_c, child_id in enumerate(child_ids)
        ]
        src_store.write_cas(
            journal_ref,
            json.dumps(
                {
                    "schema": "cns.splitting_to.v1",
                    "state": "splitting",
                    "read_only": True,
                    "source_epic": src_epic_id,
                    "source_mount": src_mount,
                    "into": into,
                    "children": journal_children_public_safe,
                    "started_at": journal_started_at,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            expected_version=UNCONDITIONAL,
            scope_id=src_scope,
        )
        phases_completed.append("QUIESCE_JOURNAL")

        # ------------------------------------------------------------------
        # Phase 2: COPY_AND_VERIFY — Materialize `E_dst_1..K` & verify 100% SHA-256 readback parity
        # ------------------------------------------------------------------
        for child_id in child_ids:
            tm = child_to_mount[child_id]
            tm_store = eff_registry.get_mount(tm).provider
            tm_caps = tm_store.capabilities()
            obj_map = child_object_maps[child_id]
            for lkey, (data_b, sc_id, is_bin) in sorted(obj_map.items()):
                dref = ObjRef(backend=tm_caps.backend_id, mount=tm, logical_key=lkey)
                _write_artifact_bytes(tm_store, dref, data_b, scope_id=sc_id, is_binary=is_bin)

            readback_map: dict[str, bytes] = {}
            for lkey, (_data_b, _sc_id, is_bin) in sorted(obj_map.items()):
                dref = ObjRef(backend=tm_caps.backend_id, mount=tm, logical_key=lkey)
                rb_b, _rb_sc = _read_artifact_bytes(tm_store, dref, viewer=eff_viewer, is_binary=is_bin)
                readback_map[lkey] = rb_b

            if _receipt_fault_injector is not None:
                _receipt_fault_injector(readback_map)

            rb_lines = [
                f"{k}|{hashlib.sha256(rb).hexdigest()}|{len(rb)}"
                for k, rb in sorted(readback_map.items())
            ]
            rb_sha = hashlib.sha256("\n".join(rb_lines).encode("utf-8")).hexdigest()
            if rb_sha != child_manifest_shas[child_id]:
                src_store.write_cas(
                    journal_ref,
                    json.dumps(
                        {
                            "schema": "cns.splitting_to.v1",
                            "state": "aborted_parity_mismatch",
                            "read_only": False,
                            "source_epic": src_epic_id,
                            "failed_child": (
                                cns_privacy.private_ref_token(child_id)
                                if child_narrowed[child_id]
                                else child_id
                            ),
                            "aborted_at": _utc_now_iso(),
                        },
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n",
                    expected_version=UNCONDITIONAL,
                    scope_id=src_scope,
                )
                verdict = evaluate_epic_split_gate(True, True, True, True, True, True, True, False, True, True)
                return EpicSplitResult(
                    ok=False,
                    decision=verdict,
                    dry_run=False,
                    applied=False,
                    source_epic_id=src_epic_id,
                    source_prefix=src_prefix,
                    source_mount=src_mount,
                    source_scope=src_scope,
                    into=into,
                    lock_order=lock_order_labels,
                    phases_completed=tuple(phases_completed),
                    journal_ref=journal_ref.uri,
                    reason="Child epic SHA-256 parity mismatch during COPY_AND_VERIFY; rolled back before tombstones/CAS.",
                )
        phases_completed.append("COPY_AND_VERIFY")

        # ------------------------------------------------------------------
        # Phase 3: TOMBSTONES_BEFORE_CAS — Write `status: moved` stubs + `split_children` barrier on `E_src`
        # ------------------------------------------------------------------
        target_ep_md_key = src_epic_md_key or f"{src_meta_rel}/EPIC.md"
        pre_phase3_card_texts: dict[str, str] = {
            all_cards_key[cid]: payloads[all_cards_key[cid]].decode("utf-8", errors="replace")
            for cid in (set(source_stubs) | set(rewritten_staying_cards))
            if all_cards_key.get(cid) in payloads
        }
        pre_phase3_epic_md_text: str | None = (
            payloads[target_ep_md_key].decode("utf-8", errors="replace")
            if target_ep_md_key in payloads
            else None
        )

        updated_src_ep_fm = dict(src_epic_fm)
        updated_src_ep_fm.setdefault("id", src_epic_id)
        updated_src_ep_fm.setdefault("status", "active")
        updated_src_ep_fm.setdefault("scope", src_scope_line)
        updated_src_ep_fm.setdefault("supersedes", [])
        updated_src_ep_fm.setdefault("superseded_by", [])
        updated_src_ep_fm.setdefault("tracked_by", [f"{meta_sub}/STATE.md"])
        updated_src_ep_fm.setdefault("open_items", [])
        existing_sc = [
            str(x).strip()
            for x in (updated_src_ep_fm.get("split_children") or [])
            if str(x).strip()
        ]
        for b_tok in split_children_barrier:
            if b_tok not in existing_sc:
                existing_sc.append(b_tok)
        updated_src_ep_fm["split_children"] = existing_sc

        with allow_split_engine_writes(src_mount, src_prefix):
            for cid, (_stub_fm, _stub_body, rendered_stub) in sorted(source_stubs.items()):
                ckey = all_cards_key[cid]
                cref = ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=ckey)
                src_store.write_cas(
                    cref,
                    rendered_stub,
                    expected_version=UNCONDITIONAL,
                    scope_id=src_scope,
                    actor="cns_epic_split",
                )

            for cid, (st_fm_rew, st_body_rew) in sorted(rewritten_staying_cards.items()):
                ckey = all_cards_key[cid]
                cref = ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=ckey)
                src_store.write_cas(
                    cref,
                    _dump_markdown_with_front_matter(st_fm_rew, st_body_rew),
                    expected_version=UNCONDITIONAL,
                    scope_id=src_scope,
                    actor="cns_epic_split",
                )

            src_store.write_cas(
                ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=target_ep_md_key),
                _dump_markdown_with_front_matter(updated_src_ep_fm, src_epic_body),
                expected_version=UNCONDITIONAL,
                scope_id=src_scope,
                actor="cns_epic_split",
            )
        phases_completed.append("TOMBSTONES_BEFORE_CAS")

        # ------------------------------------------------------------------
        # Phase 4: ATOMIC_CONFIG_CAS — Bind non-default child epics `1:1` in `cns/cns_repo_config.yaml`
        # ------------------------------------------------------------------
        child_mount_triples = [
            (
                child_id,
                child_to_mount[child_id],
                eff_registry.get_mount(child_to_mount[child_id]).provider.capabilities().backend_id,
            )
            for child_id in child_ids
        ]
        if any(tm != DEFAULT_MOUNT for _c, tm, _b in child_mount_triples):
            import yaml  # noqa: PLC0415

            try:
                updated_cfg = _update_config_for_split_children(cfg_data, child_mount_triples)
                cfg_ref = ObjRef(
                    backend=default_store.capabilities().backend_id,
                    mount=DEFAULT_MOUNT,
                    logical_key=cfg_rel,
                )
                cfg_yaml = yaml.safe_dump(updated_cfg, sort_keys=False, allow_unicode=True)
                exp_cfg_ver: Any = cfg_ver if cfg_ver else UNCONDITIONAL
                default_store.write_cas(
                    cfg_ref,
                    cfg_yaml,
                    expected_version=exp_cfg_ver,
                    scope_id=SCOPE_PUBLIC,
                )
                if __package__:
                    from . import cns_storage as _cs_mod
                else:  # pragma: no cover
                    import cns_storage as _cs_mod  # type: ignore[no-redef]
                _cs_mod.clear_lazy_storage_config_cache()
            except (VersionConflictError, StorageError) as exc:
                with allow_split_engine_writes(src_mount, src_prefix):
                    for ckey, orig_text in sorted(pre_phase3_card_texts.items()):
                        src_store.write_cas(
                            ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=ckey),
                            orig_text,
                            expected_version=UNCONDITIONAL,
                            scope_id=src_scope,
                            actor="cns_epic_split",
                        )
                    if pre_phase3_epic_md_text is not None:
                        src_store.write_cas(
                            ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=target_ep_md_key),
                            pre_phase3_epic_md_text,
                            expected_version=UNCONDITIONAL,
                            scope_id=src_scope,
                            actor="cns_epic_split",
                        )
                    else:
                        rollback_ep_fm = dict(updated_src_ep_fm)
                        rollback_ep_fm["split_children"] = [
                            str(x).strip()
                            for x in (src_epic_fm.get("split_children") or [])
                            if str(x).strip()
                        ]
                        src_store.write_cas(
                            ObjRef(backend=src_caps.backend_id, mount=src_mount, logical_key=target_ep_md_key),
                            _dump_markdown_with_front_matter(rollback_ep_fm, src_epic_body),
                            expected_version=UNCONDITIONAL,
                            scope_id=src_scope,
                            actor="cns_epic_split",
                        )
                src_store.write_cas(
                    journal_ref,
                    json.dumps(
                        {
                            "schema": "cns.splitting_to.v1",
                            "state": "aborted_config_cas_conflict",
                            "read_only": False,
                            "source_epic": src_epic_id,
                            "source_mount": src_mount,
                            "into": into,
                            "children": journal_children_public_safe,
                            "started_at": journal_started_at,
                            "aborted_at": _utc_now_iso(),
                            "reason": "Rolled back Phase 3 source tombstones after Phase 4 config CAS failure.",
                        },
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n",
                    expected_version=UNCONDITIONAL,
                    scope_id=src_scope,
                    actor="cns_epic_split",
                )
                verdict = evaluate_epic_split_gate(True, True, True, True, True, True, True, True, False, True)
                return EpicSplitResult(
                    ok=False,
                    decision=verdict,
                    dry_run=False,
                    applied=False,
                    source_epic_id=src_epic_id,
                    source_prefix=src_prefix,
                    source_mount=src_mount,
                    source_scope=src_scope,
                    into=into,
                    lock_order=lock_order_labels,
                    phases_completed=tuple(p for p in phases_completed if p != "TOMBSTONES_BEFORE_CAS"),
                    journal_ref=journal_ref.uri,
                    config_path=cfg_rel,
                    reason=(
                        f"Config CAS conflict during ATOMIC_CONFIG_CAS ({exc}); "
                        "rolled back Phase 3 tombstones and cleared read_only split lock."
                    ),
                )
        phases_completed.append("ATOMIC_CONFIG_CAS")

        # Finalize `.splitting_to.json` journal to `committed` (`read_only: False`).
        src_store.write_cas(
            journal_ref,
            json.dumps(
                {
                    "schema": "cns.splitting_to.v1",
                    "state": "committed",
                    "read_only": False,
                    "source_epic": src_epic_id,
                    "source_mount": src_mount,
                    "into": into,
                    "children": journal_children_public_safe,
                    "started_at": journal_started_at,
                    "committed_at": _utc_now_iso(),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            expected_version=UNCONDITIONAL,
            scope_id=src_scope,
        )

        # Rewrite external epics' qualified `<E_src>/<moved_cid>` `depends_on` & `wake_on.card_done` edges
        # whenever `ScopeLattice.leq(child_scope, consumer_scope)` holds.
        ext_dep_rew, ext_wake_rew = _rewrite_external_epic_references(
            root,
            cfg_data,
            eff_registry,
            eff_viewer,
            source_epic_id=src_epic_id,
            moving_card_to_child=moving_card_to_child,
            child_to_scope=child_to_scope,
            skip_epics={src_epic_id, *child_ids},
            today_str=today_str,
        )
        rewritten_deps_count += ext_dep_rew
        rewritten_wake_count += ext_wake_rew

        # Refresh `epic.py` folder lookup cache and best-effort render `generated/` + `STATE.md` via SPI.
        _refresh_epic_caches_and_render(
            root,
            eff_registry,
            eff_viewer,
            [(src_mount, src_prefix, src_scope)]
            + [(child_to_mount[cid], child_prefixes[cid], child_to_scope[cid]) for cid in child_ids],
        )
        phases_completed.append("COMMITTED")

        verdict = evaluate_epic_split_gate(True, True, True, True, True, True, True, True, True, True)
        return EpicSplitResult(
            ok=True,
            decision=verdict,
            dry_run=False,
            applied=True,
            source_epic_id=src_epic_id,
            source_prefix=src_prefix,
            source_mount=src_mount,
            source_scope=src_scope,
            into=into,
            children=tuple(summaries),
            split_children_barrier=tuple(split_children_barrier),
            rewritten_depends_on_count=rewritten_deps_count,
            rewritten_wake_on_count=rewritten_wake_count,
            evidence_copied_count=total_ev_copied,
            lock_order=lock_order_labels,
            phases_completed=tuple(phases_completed),
            journal_ref=journal_ref.uri,
            config_path=cfg_rel,
            reason=(
                f"Split {src_epic_id} into {into} single-mount child epics "
                f"({', '.join(child_ids)}) with 100% SHA-256 parity and zero deletions."
            ),
        )


def _rewrite_external_epic_references(
    repo_root: Path,
    cfg_data: Mapping[str, Any],
    registry: StoreRegistry,
    viewer: ViewerContext,
    *,
    source_epic_id: str,
    moving_card_to_child: Mapping[str, str],
    child_to_scope: Mapping[str, str],
    skip_epics: set[str],
    today_str: str,
) -> tuple[int, int]:
    """Rewrite qualified `<E_src>/<CARD>` `depends_on` and `wake_on.card_done` in sibling epics (PRIV-06 gated)."""
    dep_cnt = 0
    wake_cnt = 0
    repo_def_scope = _repo_default_scope(repo_root)
    bindings, _ = _epic_mount_bindings(cfg_data)

    candidate_locations: list[tuple[str, str, str]] = []
    for base_rel in ("specs", "internal/private", "internal/founder-private", "internal/specs"):
        base_dir = repo_root / base_rel
        if not base_dir.is_dir():
            continue
        for pat in ("EPIC_*", "*/EPIC_*", "*/*/EPIC_*"):
            for cand in sorted(base_dir.glob(pat)):
                if not cand.is_dir() or cand.is_symlink():
                    continue
                eid = cand.name
                if eid in skip_epics or eid in bindings:
                    continue
                rel_pfx = cand.resolve().relative_to(repo_root.resolve()).as_posix()
                candidate_locations.append((DEFAULT_MOUNT, rel_pfx, eid))

    for eid, mlist in sorted(bindings.items()):
        if eid in skip_epics or not mlist:
            continue
        mid = mlist[0]
        if registry.has_mount(mid):
            candidate_locations.append((mid, f"specs/{eid}", eid))

    src_prefix_tok = f"{source_epic_id}/"
    for mid, pfx, _eid in candidate_locations:
        m_reg = registry.get_mount(mid)
        store = m_reg.provider
        caps = store.capabilities()
        ep_disk = (Path(m_reg.root_path) / pfx) if m_reg.root_path is not None else (repo_root / pfx)
        ep_priv = False
        try:
            ep_priv = bool(cns_config._is_private_epic_root(ep_disk, repo_root=repo_root))
        except Exception:  # noqa: BLE001
            ep_priv = False
        ep_scope = (
            SCOPE_LOCAL_PRIVATE
            if ep_priv
            else (m_reg.default_scope if mid != DEFAULT_MOUNT else repo_def_scope)
        )
        try:
            entries = store.list_refs(pfx, viewer=viewer, recursive=True)
        except Exception:  # noqa: BLE001
            continue
        for ent in entries:
            lkey = ent.ref.logical_key
            if "/work/" not in lkey or not lkey.endswith(".md"):
                continue
            try:
                raw_b, sc_card = _read_artifact_bytes(store, ent.ref, viewer=viewer, is_binary=False)
            except Exception:  # noqa: BLE001
                continue
            txt = raw_b.decode("utf-8", errors="replace")
            if src_prefix_tok not in txt:
                continue
            fm_c, body_c = _split_yaml_front_matter(txt)
            eff_c_scope = _scope_from_meta(fm_c, default_scope=ep_scope)
            changed = False

            raw_deps = fm_c.get("depends_on")
            if isinstance(raw_deps, list):
                new_deps: list[str] = []
                for d in raw_deps:
                    ds = str(d).strip()
                    if ds.startswith(src_prefix_tok):
                        mcid = ds.split("/", 1)[1]
                        if mcid in moving_card_to_child:
                            tgt_ch = moving_card_to_child[mcid]
                            if _scope_leq(child_to_scope[tgt_ch], eff_c_scope):
                                new_deps.append(f"{tgt_ch}/{mcid}")
                                dep_cnt += 1
                                changed = True
                                continue
                    new_deps.append(ds)
                if changed:
                    fm_c["depends_on"] = new_deps

            raw_wo = fm_c.get("wake_on")
            if isinstance(raw_wo, Mapping) and "card_done" in raw_wo:
                cd_s = str(raw_wo["card_done"]).strip()
                if cd_s.startswith(src_prefix_tok):
                    mcid = cd_s.split("/", 1)[1]
                    if mcid in moving_card_to_child:
                        tgt_ch = moving_card_to_child[mcid]
                        if _scope_leq(child_to_scope[tgt_ch], eff_c_scope):
                            wo_copy = dict(raw_wo)
                            wo_copy["card_done"] = f"{tgt_ch}/{mcid}"
                            fm_c["wake_on"] = wo_copy
                            wake_cnt += 1
                            changed = True

            if changed:
                fm_c["updated"] = today_str
                store.write_cas(
                    ObjRef(backend=caps.backend_id, mount=mid, logical_key=lkey),
                    _dump_markdown_with_front_matter(fm_c, body_c),
                    expected_version=UNCONDITIONAL,
                    scope_id=sc_card,
                )
    return (dep_cnt, wake_cnt)


def _refresh_epic_caches_and_render(
    repo_root: Path,
    registry: StoreRegistry,
    viewer: ViewerContext,
    targets: Sequence[tuple[str, str, str]],
) -> None:
    """Clear `epic.py` folder lookup caches and render `generated/*` + `STATE.md` via Storage SPI."""
    try:
        if __package__:
            from . import epic as epic_mod
        else:  # pragma: no cover
            import epic as epic_mod  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return

    cache_fn = getattr(epic_mod, "_find_epic_folder_cached", None)
    if cache_fn is not None and hasattr(cache_fn, "cache_clear"):
        cache_fn.cache_clear()

    fresh_reg = StoreRegistry.for_repo(repo_root)
    for mid, pfx, sc_id in targets:
        if not fresh_reg.has_mount(mid):
            continue
        m_reg = fresh_reg.get_mount(mid)
        store = m_reg.provider
        caps = store.capabilities()
        if not caps.posix_path_backed:
            continue
        base_root = Path(m_reg.root_path) if m_reg.root_path is not None else repo_root
        ep_dir = base_root / pfx
        if not ep_dir.is_dir():
            continue
        try:
            ep_obj = epic_mod.Epic(ep_dir)
            cards, _errs = epic_mod.load_cards(ep_obj)
            follow = epic_mod.moved_follow(ep_obj, cards)
            rendered = epic_mod.render_all(ep_obj, cards, follow=follow)
            meta_sub = ep_obj.eos.name
            for fname, content in rendered.items():
                gref = ObjRef(backend=caps.backend_id, mount=mid, logical_key=f"{pfx}/{meta_sub}/generated/{fname}")
                store.write_cas(gref, content, expected_version=UNCONDITIONAL, scope_id=sc_id)
            st_ref = ObjRef(backend=caps.backend_id, mount=mid, logical_key=f"{pfx}/{meta_sub}/STATE.md")
            st_res = store.read(st_ref, viewer=viewer)
            if isinstance(st_res, Readable):
                st_txt = st_res.as_text()
                if epic_mod.STATE_AUTO_START in st_txt and epic_mod.STATE_AUTO_END in st_txt:
                    new_st = epic_mod.update_state_text(
                        st_txt,
                        epic_mod.render_state_auto(ep_obj, cards, follow=follow),
                    )
                    store.write_cas(st_ref, new_st, expected_version=UNCONDITIONAL, scope_id=sc_id)
        except Exception:  # noqa: BLE001
            continue


def register_cli_subparsers(
    sub: argparse._SubParsersAction[Any],
    common: argparse.ArgumentParser | None = None,
) -> argparse.ArgumentParser:
    """Register `cns epic` subcommand tree (imported lazily in `epic.py`)."""
    parents = [common] if common is not None else []
    ep_p = sub.add_parser(
        "epic",
        parents=parents,
        help="Safe multi-mount epic lifecycle operations (cns epic split)",
    )
    ep_sub = ep_p.add_subparsers(dest="epic_cmd", required=True)

    sp = ep_sub.add_parser(
        "split",
        parents=parents,
        help="Safely split an epic into K distinct single-mount child epics (dry-run by default)",
    )
    sp.add_argument("source_epic", help="source epic ID or path prefix (e.g. EPIC_070_ADP)")
    sp.add_argument("--into", type=int, required=True, help="number of child epics K >= 2")
    sp.add_argument(
        "--target-mounts",
        dest="target_mounts",
        nargs="+",
        default=None,
        help="target authoritative mount IDs (1 shared mount or K mounts, e.g. pod-1 pod-2)",
    )
    sp.add_argument(
        "--child-epics",
        dest="child_epics",
        nargs="+",
        default=None,
        help="optional explicit canonical child epic IDs (length K)",
    )
    sp.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    mode_grp = sp.add_mutually_exclusive_group()
    mode_grp.add_argument("--dry-run", action="store_true", default=False, help="preview split without mutating (default)")
    mode_grp.add_argument("--apply", action="store_true", default=False, help="execute crash-safe split and config CAS cutover")
    sp.add_argument("--json", dest="as_json", action="store_true", default=False, help="emit structured JSON output")
    return ep_p


def cmd_epic(args: argparse.Namespace, *, repo_root: Path | None = None) -> int:
    """CLI handler for `cns epic <subcommand>`."""
    eff_root = Path(getattr(args, "repo", None) or repo_root or Path.cwd())
    subcmd = str(getattr(args, "epic_cmd", "") or "")
    as_json = bool(getattr(args, "as_json", False))

    if subcmd != "split":
        return 2

    do_apply = bool(getattr(args, "apply", False)) and not bool(getattr(args, "dry_run", False))
    result = split_epic(
        eff_root,
        str(getattr(args, "source_epic")),
        into=int(getattr(args, "into")),
        target_mounts=getattr(args, "target_mounts", None),
        child_epics=getattr(args, "child_epics", None),
        dry_run=not do_apply,
    )
    if as_json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        status = "OK" if result.ok else "DENIED"
        mode = "dry-run" if result.dry_run else "apply"
        print(
            f"[{status}] cns epic split ({mode}) {result.source_epic_id} --into {result.into}: "
            f"decision={result.decision}"
        )
        if result.reason:
            print(f"  {result.reason}")
        for ch in result.children:
            print(
                f"  - {ch.child_epic_id} (mount={ch.target_mount}, scope={ch.scope_id}, "
                f"cards={len(ch.card_ids)}, evidence={ch.evidence_copied_count})"
            )
    return 0 if result.ok else 1


__all__ = [
    "EPIC_SPLIT_GATE_DECISIONS",
    "EpicSplitResult",
    "SPLITTING_JOURNAL_FILENAME",
    "SPLIT_LINEAGE_RECEIPT_FILENAME",
    "SplitChildSummary",
    "cmd_epic",
    "evaluate_epic_split_gate",
    "register_cli_subparsers",
    "split_epic",
]
