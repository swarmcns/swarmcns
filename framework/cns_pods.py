# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Hyperscale Pod Topology Planner, Auto-Provisioner, Drain/Rebalance & Undo.

Pure Python stdlib + lazy PyYAML module (zero Tier-0 startup overhead when
unused; zero raw config/state file writes outside ``cns_storage`` SPI; zero
autonomous deletions; zero artificial agent-count caps).

Mirrors ``formal/lean/CnsFormal/PodLifecycleGateMatrix.lean`` (#107) 1:1 via
:func:`evaluate_pod_lifecycle_gate`.

Capabilities:
  - ``plan_pods``: recommends Tier 0 (``git_plain``, <= 20 agents), Tier 1
    (``git_indexed``, 21..1000 agents), or Tier 2 (``federated_refs``, > 1000
    agents multi-pod) and computes a balanced epic-to-pod partition minimizing
    cross-pod ``owns_paths`` overlap.
  - ``bootstrap_pods``: dry-run by default; with ``apply=True`` verifies human
    privacy pins upfront (fail-closed on ``deny_policy_pin_tampered``), creates
    bare ``reftable``/fallback mirrors via ``cns_multipod.init_pod_mirror``,
    updates ``cns/cns_repo_config.yaml`` through ``StoreRegistry.write_cas``,
    relocates assigned epics cleanly via ``cns_storage_relocate.relocate_mount``,
    and registers pod heartbeats.
  - ``doctor_pods``: checks privacy pin validity, bare mirror health, unique
    epic-to-mount bindings, and pod operational status.
  - ``drain_pod``: non-destructively moves every epic off a pod to a sibling
    pod (or ``default``) with 100% SHA-256 parity, pauses the drained pod, and
    cleanly collapses back to Tier 0 (``git_plain``) when zero epics remain on
    non-default pods.
  - ``rebalance_pods``: recomputes the balanced partition and moves drifted
    epics safely with active-lease fail-closed checks.
"""

from __future__ import annotations

import argparse
from collections import Counter, deque
from datetime import datetime, timezone
import hashlib
import logging
import os
import json
import math
from pathlib import Path
import re
import time
from typing import Any, Mapping, Sequence

if __package__:
    from . import cns_board
    from . import cns_config
    from . import cns_cortex
    from . import cns_multipod
    from . import cns_path_trie
    from . import cns_privacy
    from . import cns_remote_lease_provider
    from . import cns_storage
    from . import cns_storage_relocate
else:  # pragma: no cover - direct framework/ import path
    import cns_board  # type: ignore[no-redef]
    import cns_config  # type: ignore[no-redef]
    import cns_cortex  # type: ignore[no-redef]
    import cns_multipod  # type: ignore[no-redef]
    import cns_path_trie  # type: ignore[no-redef]
    import cns_privacy  # type: ignore[no-redef]
    import cns_remote_lease_provider  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]
    import cns_storage_relocate  # type: ignore[no-redef]

StalePodEpochError = cns_multipod.StalePodEpochError
PodCheckpointPrivacyError = cns_multipod.PodCheckpointPrivacyError
current_pod_epoch = cns_multipod.current_pod_epoch
fence_pod_epoch = cns_multipod.fence_pod_epoch
install_pod_eviction_handler = cns_multipod.install_pod_eviction_handler
uninstall_pod_eviction_handler = cns_multipod.uninstall_pod_eviction_handler
flush_pod_checkpoint_on_eviction = cns_multipod.flush_pod_checkpoint_on_eviction


POD_LIFECYCLE_GATE_DECISIONS: tuple[str, ...] = (
    "deny_policy_pin_tampered",
    "deny_invalid_topology",
    "deny_mirror_unhealthy",
    "deny_split_epic_assignment",
    "deny_active_lease",
    "deny_parity_mismatch",
    "deny_cutover_not_atomic",
    "deny_destructive_cleanup",
    "allow_lifecycle_op",
)

POD_CHECKPOINT_FAILOVER_GATE_DECISIONS: tuple[str, ...] = (
    "deny_policy_pin_tampered",
    "deny_pod_still_live_within_grace",
    "deny_pod_epoch_not_fenced",
    "deny_checkpoint_unverified_or_corrupt",
    "deny_priv06_scope_or_clearance_violation",
    "deny_target_pod_unhealthy",
    "deny_split_epic_rebind",
    "deny_orphan_leases_unreaped",
    "deny_destructive_cleanup",
    "allow_pod_failover",
)

POD_WRITE_FENCE_DECISIONS: tuple[str, ...] = (
    "deny_stale_pod_epoch",
    "allow_current_pod_epoch",
)

UNTRUSTED_CLOUD_WORKER_TAG: str = "<untrusted_cloud_worker>"
_UNTRUSTED_CLOSE_TAG_RE = re.compile(r"<\s*/\s*untrusted_cloud_worker\s*>", re.IGNORECASE)

_LOG = logging.getLogger("cns.pods")

TIER0_MAX_AGENTS_FALLBACK: int = 20
TIER1_MAX_AGENTS_FALLBACK: int = 1000
DEFAULT_MAX_AGENTS_PER_POD_FALLBACK: int = 200
EPIC_SPLIT_CARD_CEILING_FALLBACK: int = 500
EPIC_SPLIT_POD_FACTOR_FALLBACK: float = 1.5

TIER0_MAX_AGENTS: int = TIER0_MAX_AGENTS_FALLBACK
TIER1_MAX_AGENTS: int = TIER1_MAX_AGENTS_FALLBACK
DEFAULT_MAX_AGENTS_PER_POD: int = DEFAULT_MAX_AGENTS_PER_POD_FALLBACK
EPIC_SPLIT_CARD_CEILING: int = EPIC_SPLIT_CARD_CEILING_FALLBACK
EPIC_SPLIT_POD_FACTOR: float = EPIC_SPLIT_POD_FACTOR_FALLBACK

DEFAULT_POD_PLANNER_CONFIG_FALLBACK: dict[str, Any] = {
    "tier0_max_agents": TIER0_MAX_AGENTS_FALLBACK,
    "tier1_max_agents": TIER1_MAX_AGENTS_FALLBACK,
    "max_agents_per_pod": DEFAULT_MAX_AGENTS_PER_POD_FALLBACK,
    "epic_split_card_ceiling": EPIC_SPLIT_CARD_CEILING_FALLBACK,
    "epic_split_pod_factor": EPIC_SPLIT_POD_FACTOR_FALLBACK,
}
_WARNED_PLANNER_FALLBACK_KEYS: set[str] = set()


def load_pod_planner_config(
    repo_root: Path | str | None = None,
    *,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Load unified pod planner sizing thresholds from repo config with ``*_FALLBACK`` defaults."""
    root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    eff_cfg: Mapping[str, Any] = {}
    if isinstance(cfg, Mapping):
        eff_cfg = cfg
    elif root is not None:
        loaded = cns_board._load_repo_cfg(root)
        if isinstance(loaded, Mapping):
            eff_cfg = loaded

    merged = dict(DEFAULT_POD_PLANNER_CONFIG_FALLBACK)
    found_configured = False
    for blk_name in ("pods", "scale"):
        blk = eff_cfg.get(blk_name)
        if isinstance(blk, Mapping):
            for key in tuple(DEFAULT_POD_PLANNER_CONFIG_FALLBACK.keys()):
                if blk.get(key) is not None:
                    merged[key] = blk[key]
                    found_configured = True

    if not found_configured:
        warn_key = str(root) if root is not None else "<global>"
        if warn_key not in _WARNED_PLANNER_FALLBACK_KEYS:
            _WARNED_PLANNER_FALLBACK_KEYS.add(warn_key)
            _LOG.warning(
                "Using DEFAULT_POD_PLANNER_CONFIG_FALLBACK for %s (configure 'pods:'/'scale:' in cns_repo_config.yaml to customize pod sizing).",
                warn_key,
            )

    return {
        "tier0_max_agents": max(1, int(merged["tier0_max_agents"])),
        "tier1_max_agents": max(int(merged["tier0_max_agents"]), int(merged["tier1_max_agents"])),
        "max_agents_per_pod": max(1, int(merged["max_agents_per_pod"])),
        "epic_split_card_ceiling": max(2, int(merged["epic_split_card_ceiling"])),
        "epic_split_pod_factor": max(0.5, float(merged["epic_split_pod_factor"])),
        "used_fallback": not found_configured,
    }


def _effective_storage_mode_for_pods(root: Path, cfg: Mapping[str, Any] | None = None) -> str:
    try:
        if __package__:
            from . import cns_scale as _cs_pods
        else:  # pragma: no cover
            import cns_scale as _cs_pods  # type: ignore[no-redef]
        return str(_cs_pods.effective_storage_mode(root, cfg=cfg))
    except Exception:  # noqa: BLE001
        scfg = cns_config.load_storage_config(dict(cfg) if isinstance(cfg, Mapping) else {})
        return str(scfg.get("mode") or "git_plain")
DEFAULT_STRATEGY: str = "balanced"
DEFAULT_MIRROR_SUBDIR: str = ".cns-local/pod-mirrors"
DEFAULT_MOUNTS_SUBDIR: str = ".cns-local/pods"
_SAFE_POD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_EPIC_REF_PREFIX_RE = re.compile(r"^(EPIC_\d+_[A-Z0-9]{3})(?:/(.+))?$")
_CLOSED_CARD_STATUSES: frozenset[str] = frozenset({"done", "dropped", "moved"})
_SCOPE_RANK: dict[str, int] = {"public": 0, "repo_private": 1, "local_private": 2}


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def evaluate_pod_lifecycle_gate(
    privacy_pin_valid: bool,
    topology_valid: bool,
    mirror_healthy: bool,
    epic_partition_unique: bool,
    no_active_leases: bool,
    parity_verified: bool,
    cutover_atomic: bool,
    no_destructive_cleanup: bool,
) -> str:
    """Pure 256-state finite decision gate mirroring ``PodLifecycleGateMatrix.lean`` (#107).

    Exact positional booleans match the Lean 4 specification:
      1. ``privacy_pin_valid`` — human privacy pin valid (or unpinned safe).
      2. ``topology_valid`` — target agents, pod count, strategy, and IDs valid.
      3. ``mirror_healthy`` — pod bare mirror initialized and healthy.
      4. ``epic_partition_unique`` — each epic bound to at most one authoritative pod.
      5. ``no_active_leases`` — zero active claims or TTL leases blocking migration.
      6. ``parity_verified`` — 100% object-count and SHA-256 parity verified.
      7. ``cutover_atomic`` — config binding and tombstone cutover committed atomically.
      8. ``no_destructive_cleanup`` — zero autonomous deletions performed.
    """
    if not bool(privacy_pin_valid):
        return "deny_policy_pin_tampered"
    if not bool(topology_valid):
        return "deny_invalid_topology"
    if not bool(mirror_healthy):
        return "deny_mirror_unhealthy"
    if not bool(epic_partition_unique):
        return "deny_split_epic_assignment"
    if not bool(no_active_leases):
        return "deny_active_lease"
    if not bool(parity_verified):
        return "deny_parity_mismatch"
    if not bool(cutover_atomic):
        return "deny_cutover_not_atomic"
    if not bool(no_destructive_cleanup):
        return "deny_destructive_cleanup"
    return "allow_lifecycle_op"


def evaluate_pod_checkpoint_failover_gate(
    privacy_pin_valid: bool,
    ttl_and_skew_grace_elapsed_or_evicted: bool,
    pod_epoch_fenced_cas: bool,
    carrier_checkpoint_verified: bool,
    scope_and_clearance_valid: bool,
    target_pod_healthy: bool,
    single_mount_rebind_unique: bool,
    orphan_leases_reaped_at_fenced_epoch: bool,
    no_destructive_cleanup: bool,
) -> str:
    """Pure 512-state (2^9 -> 10 outcomes) finite gate mirroring ``PodCheckpointFailoverGateMatrix.lean`` (#112) 1:1."""
    if not bool(privacy_pin_valid):
        return "deny_policy_pin_tampered"
    if not bool(ttl_and_skew_grace_elapsed_or_evicted):
        return "deny_pod_still_live_within_grace"
    if not bool(pod_epoch_fenced_cas):
        return "deny_pod_epoch_not_fenced"
    if not bool(carrier_checkpoint_verified):
        return "deny_checkpoint_unverified_or_corrupt"
    if not bool(scope_and_clearance_valid):
        return "deny_priv06_scope_or_clearance_violation"
    if not bool(target_pod_healthy):
        return "deny_target_pod_unhealthy"
    if not bool(single_mount_rebind_unique):
        return "deny_split_epic_rebind"
    if not bool(orphan_leases_reaped_at_fenced_epoch):
        return "deny_orphan_leases_unreaped"
    if not bool(no_destructive_cleanup):
        return "deny_destructive_cleanup"
    return "allow_pod_failover"


def evaluate_pod_epoch_write_fence(writer_epoch: int, current_epoch: int) -> str:
    """Pure monotonic ``pod_epoch`` write fence matching ``PodCheckpointFailoverGateMatrix.lean`` (#112)."""
    if (
        not isinstance(writer_epoch, bool)
        and not isinstance(current_epoch, bool)
        and isinstance(writer_epoch, int)
        and isinstance(current_epoch, int)
        and writer_epoch >= 0
        and writer_epoch == current_epoch
    ):
        return "allow_current_pod_epoch"
    return "deny_stale_pod_epoch"


def _admin_viewer() -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(
        viewer_id="cns_pods",
        visible=frozenset(
            {
                cns_storage.SCOPE_PUBLIC,
                cns_storage.SCOPE_REPO_PRIVATE,
                cns_storage.SCOPE_LOCAL_PRIVATE,
            }
        ),
    )


def _validate_pod_id(pod_id: str) -> str:
    clean = str(pod_id or "").strip()
    if not clean or ".." in clean or not _SAFE_POD_ID_RE.match(clean):
        raise ValueError(f"Invalid pod_id {pod_id!r}: must match {_SAFE_POD_ID_RE.pattern}")
    return clean


def _resolve_confined_repo_subdir(
    repo_root: Path,
    raw_path: str | Path,
    *,
    label: str = "path",
) -> tuple[Path, str]:
    """Confine a relative or in-repo subdir strictly inside ``repo_root`` with zero traversal or symlinks."""
    if not isinstance(raw_path, (str, Path)):
        raise ValueError(f"{label} must be a string path")
    raw_str = str(raw_path).strip()
    if not raw_str or "\x00" in raw_str:
        raise ValueError(f"{label} must be a non-empty path without NUL bytes")
    if raw_str.startswith("~"):
        raise ValueError(f"{label} cannot use '~' home expansion: {raw_str!r}")
    norm_raw = raw_str.replace("\\", "/")
    raw_parts = [p for p in Path(norm_raw).parts if p not in ("", ".")]
    if ".." in raw_parts:
        raise ValueError(f"{label} cannot contain '..' traversal segments: {raw_str!r}")

    root_res = repo_root.expanduser().resolve()
    cand = Path(norm_raw)
    if cand.is_absolute():
        try:
            rel_path = cand.relative_to(root_res)
        except ValueError:
            try:
                rel_path = cand.relative_to(repo_root.expanduser())
            except ValueError as exc:
                raise ValueError(f"{label} escapes repository root: {raw_str!r}") from exc
    else:
        rel_path = cand

    rel_parts = [p for p in rel_path.parts if p not in ("", ".")]
    if not rel_parts:
        raise ValueError(f"{label} must name a subdirectory inside the repository, not the repo root itself")
    if any(p == ".." for p in rel_parts):
        raise ValueError(f"{label} cannot contain '..' traversal segments: {raw_str!r}")
    if rel_parts[0] == ".git":
        raise ValueError(f"{label} cannot target '.git': {raw_str!r}")

    # Walk lexical components from root_res checking os.path.islink at every step.
    cur = root_res
    for part in rel_parts:
        cur = cur / part
        if os.path.islink(str(cur)):
            raise ValueError(f"{label} traverses symlink component: {part!r}")
    resolved = cur.resolve()
    try:
        rel_final = resolved.relative_to(root_res)
    except ValueError as exc:
        raise ValueError(f"{label} resolves outside repository root: {raw_str!r}") from exc
    if not rel_final.parts or rel_final.parts[0] == ".git":
        raise ValueError(f"{label} resolves to forbidden target inside repository: {raw_str!r}")
    return resolved, rel_final.as_posix()


def _read_repo_config_spi(
    repo_root: Path,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> tuple[str, dict[str, Any], str]:
    """Read ``cns/cns_repo_config.yaml`` through ``StoreRegistry`` (with structural fallback for public viewers)."""
    eff_viewer = viewer or _admin_viewer()
    cfg_path = cns_config.resolve_repo_config_file(repo_root)
    if cfg_path is not None:
        try:
            rel = cfg_path.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            rel = "cns/cns_repo_config.yaml"
    else:
        rel = "cns/cns_repo_config.yaml"
    try:
        registry = cns_storage.StoreRegistry.for_repo(repo_root)
        store = registry.get_provider(cns_storage.DEFAULT_MOUNT)
    except cns_storage.StorageError:
        # When storage.mounts contains a split epic binding, read repo config directly
        # from the default git_plain store so diagnostic callers (e.g. doctor_pods)
        # do not crash or leak hidden-scope epic IDs in exception text.
        if __package__:
            from . import cns_storage_git as _csg
        else:  # pragma: no cover - direct framework/ import path
            import cns_storage_git as _csg  # type: ignore[no-redef]
        store = _csg.get_git_plain_store(repo_root)
    caps = store.capabilities()
    ref = cns_storage.ObjRef(backend=caps.backend_id, mount=cns_storage.DEFAULT_MOUNT, logical_key=rel)
    try:
        res = store.read(ref, viewer=eff_viewer)
    except Exception:  # noqa: BLE001
        return (rel, {}, "")
    if isinstance(res, cns_storage.Readable):
        text = res.as_text()
        loaded = cns_config.yaml_safe_load(text) if text.strip() else {}
        return (rel, dict(loaded) if isinstance(loaded, dict) else {}, res.version_token)
    # Tracked cns_repo_config.yaml may be stamped repo_private on older repos; allow structural
    # config reading (storage/pods topology only; private epics are filtered separately by viewer).
    try:
        res_struct = store.read(ref, viewer=_admin_viewer())
        if isinstance(res_struct, cns_storage.Readable):
            text = res_struct.as_text()
            loaded = cns_config.yaml_safe_load(text) if text.strip() else {}
            return (rel, dict(loaded) if isinstance(loaded, dict) else {}, res_struct.version_token)
    except Exception:  # noqa: BLE001
        pass
    return (rel, {}, "")


def _write_repo_config_spi(
    repo_root: Path,
    cfg_rel: str,
    cfg_data: Mapping[str, Any],
    *,
    expected_version: str = "",
) -> str:
    """Persist validated ``cns/cns_repo_config.yaml`` strictly via ``StoreRegistry.write_cas``."""
    import yaml  # noqa: PLC0415

    errs: list[str] = []
    errs.extend(cns_config.validate_storage_config(cfg_data))
    errs.extend(cns_config.validate_pods_config(cfg_data))
    if errs:
        raise ValueError(f"Repository config failed validation: {'; '.join(errs)}")

    try:
        registry = cns_storage.StoreRegistry.for_repo(repo_root)
        store = registry.get_provider(cns_storage.DEFAULT_MOUNT)
    except cns_storage.StorageError:
        # When storage.mounts contains a split epic binding, read repo config directly
        # from the default git_plain store so diagnostic callers (e.g. doctor_pods)
        # do not crash or leak hidden-scope epic IDs in exception text.
        if __package__:
            from . import cns_storage_git as _csg
        else:  # pragma: no cover - direct framework/ import path
            import cns_storage_git as _csg  # type: ignore[no-redef]
        store = _csg.get_git_plain_store(repo_root)
    caps = store.capabilities()
    ref = cns_storage.ObjRef(backend=caps.backend_id, mount=cns_storage.DEFAULT_MOUNT, logical_key=cfg_rel)
    payload = yaml.safe_dump(dict(cfg_data), sort_keys=False, allow_unicode=True)
    exp_ver: Any = expected_version if expected_version else cns_storage.UNCONDITIONAL
    receipt = store.write_cas(
        ref,
        payload,
        expected_version=exp_ver,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    cns_storage.clear_lazy_storage_config_cache()
    return str(receipt.version_token) if hasattr(receipt, "version_token") else ""


def _parse_front_matter(text: str) -> dict[str, Any]:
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


def _normalize_path_pattern(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    lk = cns_path_trie.parse_lease_key(s)
    if not lk.segments:
        return ""
    return lk.normalized


def _paths_overlap(a: str, b: str) -> bool:
    pa = _normalize_path_pattern(a)
    pb = _normalize_path_pattern(b)
    if not pa or not pb:
        return False
    trie = cns_path_trie.PathRadixTrie()
    trie.insert(pa, owner="a")
    return trie.has_overlap(pb, exclude_owner="a")


def _stricter_scope_hint(a: str, b: str) -> str:
    sa = str(a or "").strip()
    sb = str(b or "").strip()
    if sa == sb:
        return sa or "local_private"
    if not sa or not sb:
        return "local_private"
    if sa == "local_private" or sb == "local_private":
        return "local_private"
    a_core = sa in _SCOPE_RANK
    b_core = sb in _SCOPE_RANK
    if a_core and b_core:
        return sa if _SCOPE_RANK[sa] >= _SCOPE_RANK[sb] else sb
    if a_core and not b_core:
        return sb
    if b_core and not a_core:
        return sa
    return "local_private"


def _repo_default_scope(root: Path) -> tuple[str, dict[str, Any], list[Any], Any]:
    """Return ``(default_scope, policy, configured_streams, privacy_mod)``."""
    priv_mod: Any = None
    try:
        if __package__:
            from . import cns_privacy as priv_mod
        else:  # pragma: no cover
            import cns_privacy as priv_mod  # type: ignore[no-redef]
        policy = priv_mod.load_privacy_policy(root)
        streams = priv_mod._load_all_configured_streams(root)
        posture = str(policy.get("repo_posture") or "").strip().lower()
        return ("public" if posture == "public" else "repo_private", policy, streams, priv_mod)
    except Exception:  # noqa: BLE001
        return ("repo_private", {}, [], None)


def _scope_from_meta(meta: Mapping[str, Any], *, default_scope: str = "repo_private") -> str:
    if bool(meta.get("local_private")) or bool(meta.get("private")) or bool(meta.get("is_private")):
        return "local_private"
    raw_orig = str(meta.get("scope_id") or meta.get("visibility") or "").strip()
    if not raw_orig or raw_orig.lower() in ("null", "none", "~"):
        return default_scope
    raw = raw_orig.lower()
    if raw in ("local_private", "private", "internal"):
        return "local_private"
    if raw in ("repo_private", "tracked"):
        return "repo_private"
    if raw == "public":
        return "public"
    if cns_storage.is_valid_scope_id(raw_orig):
        return raw_orig
    return "local_private"


def _configured_pods_map(cfg: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    pods_block = cfg.get("pods")
    if not isinstance(pods_block, Mapping):
        return {}
    raw_pods = pods_block.get("pods")
    out: dict[str, dict[str, Any]] = {}
    if isinstance(raw_pods, Mapping):
        for pid, spec in sorted(raw_pods.items()):
            clean = str(pid).strip()
            if clean:
                out[clean] = dict(spec) if isinstance(spec, Mapping) else {}
    elif isinstance(raw_pods, list):
        for item in raw_pods:
            if isinstance(item, str) and item.strip():
                out[item.strip()] = {}
            elif isinstance(item, Mapping):
                pid = str(item.get("id") or item.get("pod_id") or "").strip()
                if pid:
                    out[pid] = dict(item)
    return out


def _epic_mount_bindings(cfg: Mapping[str, Any]) -> tuple[dict[str, list[str]], list[str]]:
    """Return ``(epic_id -> [mount_ids], split_epic_ids)`` from ``storage.mounts``."""
    storage_cfg = cfg.get("storage")
    mounts = storage_cfg.get("mounts") if isinstance(storage_cfg, Mapping) else None
    bindings: dict[str, list[str]] = {}
    if isinstance(mounts, Mapping):
        for mid, mspec in sorted(mounts.items()):
            if not isinstance(mspec, Mapping):
                continue
            epics = mspec.get("epics")
            if not isinstance(epics, (list, tuple, set)):
                continue
            for ep in epics:
                clean = str(ep).strip()
                if clean:
                    bindings.setdefault(clean, []).append(str(mid))
    splits = sorted(ep for ep, mlist in bindings.items() if len(set(mlist)) > 1)
    return bindings, splits


def discover_epics_profile(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> list[dict[str, Any]]:
    """Profile all authoritative epics across ``default`` and bound ``storage.mounts``."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _admin_viewer()
    _cfg_rel, cfg, _ver = _read_repo_config_spi(root, viewer=eff_viewer)
    bindings, _splits = _epic_mount_bindings(cfg)
    registry = cns_storage.StoreRegistry.for_repo(root)

    epic_sources: dict[str, str] = {}
    specs_dir = root / "specs"
    if specs_dir.is_dir():
        for entry in sorted(specs_dir.iterdir()):
            if not entry.is_dir():
                continue
            meta_dir = cns_config.resolve_epic_meta_dir(entry)
            if (meta_dir / "EPIC.md").is_file() or (meta_dir / "work").is_dir():
                epic_sources[entry.name] = cns_storage.DEFAULT_MOUNT

    for ep_id, mlist in sorted(bindings.items()):
        if mlist:
            epic_sources[ep_id] = mlist[0]

    repo_default_scope, policy, configured_streams, priv_mod = _repo_default_scope(root)
    profiles: list[dict[str, Any]] = []
    for ep_id in sorted(epic_sources.keys()):
        mount_id = epic_sources[ep_id]
        if not registry.has_mount(mount_id):
            mount_id = cns_storage.DEFAULT_MOUNT
        m_reg = registry.get_mount(mount_id)
        if mount_id != cns_storage.DEFAULT_MOUNT and not eff_viewer.can_see(m_reg.default_scope):
            continue
        m_root = getattr(m_reg, "root_path", None)
        ep_disk_dir = (Path(m_root) / "specs" / ep_id) if m_root is not None else (root / "specs" / ep_id)
        ep_is_priv = False
        try:
            ep_is_priv = bool(cns_config._is_private_epic_root(ep_disk_dir, repo_root=root))
        except Exception:  # noqa: BLE001
            ep_is_priv = False
        if not ep_is_priv and priv_mod is not None:
            try:
                ep_is_priv = bool(
                    priv_mod.is_epic_in_private_stream(
                        root, ep_disk_dir, policy=policy, configured_streams=configured_streams
                    )
                )
            except Exception:  # noqa: BLE001
                ep_is_priv = False
        ep_default_scope = "local_private" if ep_is_priv else repo_default_scope
        store = m_reg.provider
        prefix = f"specs/{ep_id}"
        try:
            entries = store.list_refs(prefix, viewer=eff_viewer, recursive=True)
        except Exception:  # noqa: BLE001
            entries = []
        if not entries:
            continue

        card_count = 0
        open_card_count = 0
        active_claims = 0
        owns_paths: set[str] = set()
        upstream_epics: set[str] = set()
        intra_open_deps: dict[str, list[str]] = {}
        open_card_ids: set[str] = set()
        moved_targets_by_card: dict[str, str] = {}
        scope_hint = (
            _stricter_scope_hint(m_reg.default_scope, "local_private")
            if (mount_id != cns_storage.DEFAULT_MOUNT and ep_is_priv)
            else (m_reg.default_scope if mount_id != cns_storage.DEFAULT_MOUNT else ep_default_scope)
        )
        epic_visible = True
        ep_fallback_for_cards = scope_hint
        for entry in entries:
            key = entry.ref.logical_key
            if key.endswith("/EPIC.md"):
                try:
                    res = store.read(entry.ref, viewer=eff_viewer)
                    if isinstance(res, cns_storage.Readable):
                        fm = _parse_front_matter(res.as_text())
                        ep_fm_scope = _scope_from_meta(fm, default_scope=ep_default_scope)
                        scope_hint = _stricter_scope_hint(scope_hint, ep_fm_scope)
                        ep_fallback_for_cards = scope_hint
                        if not eff_viewer.can_see(ep_fm_scope):
                            epic_visible = False
                            break
                        raw_ep_deps = fm.get("depends_on")
                        if isinstance(raw_ep_deps, list):
                            for ed in raw_ep_deps:
                                m_ed = _EPIC_REF_PREFIX_RE.match(str(ed).strip())
                                if m_ed and m_ed.group(1) != ep_id:
                                    upstream_epics.add(m_ed.group(1))
                    else:
                        epic_visible = False
                        break
                except Exception:  # noqa: BLE001
                    epic_visible = False
                    break
                continue
            if "/work/" not in key or not key.endswith(".md"):
                continue
            try:
                res = store.read(entry.ref, viewer=eff_viewer)
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(res, cns_storage.Readable):
                continue
            fm = _parse_front_matter(res.as_text())
            card_scope = _scope_from_meta(fm, default_scope=ep_fallback_for_cards)
            if not eff_viewer.can_see(card_scope):
                continue
            card_count += 1
            cid = str(fm.get("id") or Path(key).stem).strip()
            scope_hint = _stricter_scope_hint(scope_hint, card_scope)
            st = str(fm.get("status") or "").strip().lower()
            if st not in _CLOSED_CARD_STATUSES:
                open_card_count += 1
                if cid:
                    open_card_ids.add(cid)
            elif st == "moved" and isinstance(fm.get("moved_to"), str):
                m_mv = _EPIC_REF_PREFIX_RE.match(fm["moved_to"].strip())
                if m_mv and m_mv.group(1) != ep_id and cid:
                    moved_targets_by_card[cid] = m_mv.group(1)
            if st == "in_progress" and str(fm.get("owner") or fm.get("agent") or "").strip():
                active_claims += 1
            raw_owns = fm.get("owns_paths")
            if isinstance(raw_owns, list):
                for p in raw_owns:
                    norm = _normalize_path_pattern(str(p))
                    if norm:
                        owns_paths.add(norm)
            elif isinstance(raw_owns, str) and raw_owns.strip():
                norm = _normalize_path_pattern(raw_owns)
                if norm:
                    owns_paths.add(norm)
            for sym_key in ("target_symbols", "symbols"):
                raw_syms = fm.get(sym_key)
                if isinstance(raw_syms, list):
                    for sym in raw_syms:
                        s_clean = str(sym).strip()
                        if s_clean:
                            tok = s_clean if s_clean.startswith("symbol:") else f"symbol:{s_clean}"
                            norm_sym = _normalize_path_pattern(tok)
                            if norm_sym:
                                owns_paths.add(norm_sym)

            # Extract inter-epic and intra-epic DAG edges (`depends_on` + `wake_on`).
            raw_deps = fm.get("depends_on")
            local_deps: list[str] = []
            if isinstance(raw_deps, list):
                for dep_item in raw_deps:
                    ds = str(dep_item).strip()
                    if not ds:
                        continue
                    m_dep = _EPIC_REF_PREFIX_RE.match(ds)
                    if m_dep:
                        dep_ep = m_dep.group(1)
                        if dep_ep != ep_id:
                            if st not in _CLOSED_CARD_STATUSES:
                                upstream_epics.add(dep_ep)
                        elif m_dep.group(2):
                            local_deps.append(m_dep.group(2))
                    else:
                        local_deps.append(ds)
            if cid and st not in _CLOSED_CARD_STATUSES:
                intra_open_deps[cid] = local_deps

            raw_wo = fm.get("wake_on")
            if isinstance(raw_wo, Mapping) and st not in _CLOSED_CARD_STATUSES:
                wo_ep = str(raw_wo.get("epic_complete") or "").strip()
                if wo_ep and wo_ep != ep_id:
                    upstream_epics.add(wo_ep)
                wo_cd = str(raw_wo.get("card_done") or "").strip()
                if "/" in wo_cd:
                    m_wcd = _EPIC_REF_PREFIX_RE.match(wo_cd)
                    if m_wcd and m_wcd.group(1) != ep_id:
                        upstream_epics.add(m_wcd.group(1))

        for _cid, ldeps in intra_open_deps.items():
            for ld in ldeps:
                if ld in moved_targets_by_card:
                    upstream_epics.add(moved_targets_by_card[ld])

        if not epic_visible or not eff_viewer.can_see(scope_hint):
            continue

        # Compute intra-epic critical chain depth across open cards (memoized, cycle-safe).
        depth_memo: dict[str, int] = {}
        visiting: set[str] = set()

        def _card_depth(c_node: str) -> int:
            if c_node in depth_memo:
                return depth_memo[c_node]
            if c_node in visiting:
                return 1
            visiting.add(c_node)
            best_d = 0
            for p_node in intra_open_deps.get(c_node, ()):
                if p_node in open_card_ids and p_node != c_node:
                    best_d = max(best_d, _card_depth(p_node))
            visiting.discard(c_node)
            depth_memo[c_node] = 1 + best_d
            return depth_memo[c_node]

        intra_critical_depth = max((_card_depth(c_node) for c_node in sorted(open_card_ids)), default=max(1, min(card_count, 1)))

        profiles.append(
            {
                "epic_id": ep_id,
                "prefix": prefix,
                "current_mount": mount_id,
                "card_count": card_count,
                "open_card_count": open_card_count,
                "intra_critical_depth": intra_critical_depth,
                "upstream_epics": sorted(upstream_epics),
                "active_claims": active_claims,
                "owns_paths": sorted(owns_paths),
                "scope_hint": scope_hint,
            }
        )
    return profiles


def _recommend_tier(
    target_agents: int,
    *,
    requested_pods: int | None,
    max_agents_per_pod: int,
    tier0_max_agents: int = TIER0_MAX_AGENTS_FALLBACK,
    tier1_max_agents: int = TIER1_MAX_AGENTS_FALLBACK,
) -> tuple[int, str, int]:
    """Return ``(recommended_tier, recommended_mode, recommended_pods)``."""
    if requested_pods is not None:
        pod_count = max(1, int(requested_pods))
        if target_agents <= tier0_max_agents and pod_count == 1:
            return (0, "git_plain", 1)
        if pod_count >= 2 or target_agents > tier1_max_agents:
            return (2, "federated_refs", max(2, pod_count) if target_agents > tier1_max_agents else pod_count)
        return (1, "git_indexed", 1)

    if target_agents <= tier0_max_agents:
        return (0, "git_plain", 1)
    if target_agents <= tier1_max_agents:
        return (1, "git_indexed", 1)
    pod_count = max(2, math.ceil(target_agents / max(1, max_agents_per_pod)))
    return (2, "federated_refs", pod_count)


def _overlap_score(paths_a: Sequence[str], paths_b: Sequence[str]) -> int:
    if not paths_a or not paths_b:
        return 0
    trie = cns_path_trie.PathRadixTrie()
    for pb in paths_b:
        norm_b = _normalize_path_pattern(pb)
        if norm_b:
            trie.insert(norm_b, owner="b")
    hits = 0
    for pa in paths_a:
        norm_a = _normalize_path_pattern(pa)
        if norm_a:
            hits += len(trie.overlaps(norm_a, exclude_owner="a"))
    return hits


def _compute_epic_dag_wavefronts(
    profiles: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, int], set[tuple[str, str]], set[tuple[str, str]]]:
    """Compute `(wavefront_by_epic, all_dag_edges, zero_slack_edges)` over inter-epic dependencies."""
    epic_ids = [str(p["epic_id"]) for p in profiles]
    id_set = set(epic_ids)
    weights: dict[str, int] = {
        str(p["epic_id"]): max(1, int(p.get("intra_critical_depth") or p.get("card_count") or 1))
        for p in profiles
    }
    preds: dict[str, set[str]] = {eid: set() for eid in epic_ids}
    succs: dict[str, set[str]] = {eid: set() for eid in epic_ids}
    all_edges: set[tuple[str, str]] = set()

    for p in profiles:
        v = str(p["epic_id"])
        for raw_u in p.get("upstream_epics") or ():
            u = str(raw_u).strip()
            if u in id_set and u != v:
                preds[v].add(u)
                succs[u].add(v)
                all_edges.add((u, v))

    in_deg = {eid: len(preds[eid]) for eid in epic_ids}
    q = deque(sorted(eid for eid, deg in in_deg.items() if deg == 0))
    topo: list[str] = []
    placed: set[str] = set()
    while len(placed) < len(epic_ids):
        if not q:
            # Break any hypothetical cycle deterministically by picking smallest remaining epic_id.
            fallback = min(eid for eid in epic_ids if eid not in placed)
            q.append(fallback)
        while q:
            u = q.popleft()
            if u in placed:
                continue
            placed.add(u)
            topo.append(u)
            for v in sorted(succs[u]):
                if v in placed:
                    continue
                in_deg[v] -= 1
                if in_deg[v] <= 0:
                    q.append(v)

    pos_in_topo = {eid: idx for idx, eid in enumerate(topo)}
    dag_edges = {(u, v) for (u, v) in all_edges if pos_in_topo[u] < pos_in_topo[v]}
    dag_preds: dict[str, list[str]] = {eid: [] for eid in epic_ids}
    dag_succs: dict[str, list[str]] = {eid: [] for eid in epic_ids}
    for u, v in sorted(dag_edges):
        dag_preds[v].append(u)
        dag_succs[u].append(v)

    wavefront: dict[str, int] = {}
    earliest_start: dict[str, int] = {}
    earliest_finish: dict[str, int] = {}
    for u in topo:
        if not dag_preds[u]:
            wavefront[u] = 0
            earliest_start[u] = 0
        else:
            wavefront[u] = 1 + max(wavefront[p] for p in dag_preds[u])
            earliest_start[u] = max(earliest_finish[p] for p in dag_preds[u])
        earliest_finish[u] = earliest_start[u] + weights[u]

    # Compute weakly connected DAG components so each component has its own critical horizon `comp_cmax`.
    comp_id: dict[str, int] = {}
    comp_cmax: dict[int, int] = {}
    cid_seq = 0
    for start in topo:
        if start in comp_id:
            continue
        cid_seq += 1
        bfs = deque([start])
        comp_nodes: list[str] = []
        comp_id[start] = cid_seq
        while bfs:
            cur = bfs.popleft()
            comp_nodes.append(cur)
            for nbr in (*dag_preds[cur], *dag_succs[cur]):
                if nbr not in comp_id:
                    comp_id[nbr] = cid_seq
                    bfs.append(nbr)
        comp_cmax[cid_seq] = max(earliest_finish[n] for n in comp_nodes)

    latest_start: dict[str, int] = {}
    latest_finish: dict[str, int] = {}
    for u in reversed(topo):
        if not dag_succs[u]:
            latest_finish[u] = comp_cmax[comp_id[u]]
        else:
            latest_finish[u] = min(latest_start[c] for c in dag_succs[u])
        latest_start[u] = latest_finish[u] - weights[u]

    zero_slack_edges: set[tuple[str, str]] = set()
    for u, v in dag_edges:
        handoff_slack = earliest_start[v] - earliest_finish[u]
        total_edge_slack = latest_start[v] - earliest_finish[u]
        if handoff_slack == 0 and total_edge_slack == 0:
            zero_slack_edges.add((u, v))

    return wavefront, dag_edges, zero_slack_edges


def _compute_recommended_splits(
    profiles: Sequence[Mapping[str, Any]],
    *,
    max_agents_per_pod: int,
    pod_ids: Sequence[str],
    card_ceiling: int = EPIC_SPLIT_CARD_CEILING_FALLBACK,
    pod_factor: float = EPIC_SPLIT_POD_FACTOR_FALLBACK,
) -> list[dict[str, Any]]:
    """Emit `recommended_splits` when a single epic exceeds `pod_factor * max_agents_per_pod` or `card_ceiling` cards."""
    eff_ceiling = max(2, int(card_ceiling))
    eff_factor = max(0.5, float(pod_factor))
    pod_threshold = eff_factor * float(max(1, max_agents_per_pod))
    eff_threshold = min(float(eff_ceiling), pod_threshold)
    shard_target = min(eff_ceiling, max(1, max_agents_per_pod))
    recommendations: list[dict[str, Any]] = []

    for prof in sorted(profiles, key=lambda p: (-int(p.get("card_count") or 0), str(p["epic_id"]))):
        eid = str(prof["epic_id"])
        cards_n = int(prof.get("card_count") or 0)
        over_pod = cards_n > pod_threshold
        over_500 = cards_n > eff_ceiling
        if not (over_pod or over_500):
            continue
        into_k = max(2, math.ceil(cards_n / float(max(1, shard_target))))
        reasons: list[str] = []
        if over_pod:
            reasons.append(f"exceeds_1.5x_max_agents_per_pod ({cards_n} > {int(pod_threshold)})")
        if over_500:
            reasons.append(f"exceeds_500_cards ({cards_n} > {eff_ceiling})")
        suggested_mounts = (
            [pod_ids[i % len(pod_ids)] for i in range(into_k)]
            if pod_ids
            else [str(prof.get("current_mount") or cns_storage.DEFAULT_MOUNT)] * into_k
        )
        mounts_flag = f" --target-mounts {' '.join(suggested_mounts)}" if pod_ids else ""
        recommendations.append(
            {
                "epic_id": eid,
                "card_count": cards_n,
                "recommended_into": into_k,
                "threshold_cards": int(math.floor(eff_threshold)),
                "reasons": reasons,
                "target_mounts": suggested_mounts,
                "cli_command": f"cns epic split {eid} --into {into_k}{mounts_flag} --dry-run",
            }
        )
    return recommendations


def _partition_epics_to_pods(
    profiles: Sequence[Mapping[str, Any]],
    pod_ids: Sequence[str],
    *,
    strategy: str = DEFAULT_STRATEGY,
    default_scope: str = "repo_private",
    wavefronts: Mapping[str, int] | None = None,
    dag_edges: set[tuple[str, str]] | None = None,
    zero_slack_edges: set[tuple[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Deterministically assign each epic to 1 pod using `PathRadixTrie` (`path:*` + `symbol:*`) & DAG wavefronts.

    Co-locates overlapping `owns_paths` and zero-slack sequential producer->consumer
    chains while anti-colocating independent same-wavefront parallel siblings across
    distinct pods.
    """
    eff_default_scope = str(default_scope or "repo_private")
    if eff_default_scope not in ("public", "repo_private", "local_private"):
        eff_default_scope = "repo_private"
    buckets: dict[str, dict[str, Any]] = {
        pid: {
            "pod_id": pid,
            "epics": [],
            "epics_set": set(),
            "card_count": 0,
            "scope_hint": "public",
            "owns_paths": set(),
            "trie": cns_path_trie.PathRadixTrie(),
            "wavefront_epics": {},
        }
        for pid in pod_ids
    }
    if not profiles or not pod_ids:
        out_empty = [
            {
                "pod_id": b["pod_id"],
                "epics": [],
                "card_count": 0,
                "scope_hint": eff_default_scope,
                "owns_paths_count": 0,
            }
            for b in buckets.values()
        ]
        return out_empty, 0

    idx_list = list(profiles)
    if wavefronts is None or dag_edges is None or zero_slack_edges is None:
        wf_map, eff_dag_edges, eff_zero_slack = _compute_epic_dag_wavefronts(idx_list)
    else:
        wf_map, eff_dag_edges, eff_zero_slack = dict(wavefronts), set(dag_edges), set(zero_slack_edges)

    # Build global PathRadixTrie (`path:*` + `symbol:*`) once in O(total_patterns * depth).
    global_trie = cns_path_trie.PathRadixTrie()
    for p in idx_list:
        eid = str(p["epic_id"])
        for pat in p.get("owns_paths") or ():
            if pat:
                global_trie.insert(str(pat), owner=eid)

    overlap_neighbors: dict[str, Counter[str]] = {}
    overlap_degree: dict[str, int] = {}
    for p in idx_list:
        eid = str(p["epic_id"])
        nbrs: Counter[str] = Counter()
        for pat in p.get("owns_paths") or ():
            if not pat:
                continue
            for hit in global_trie.overlaps(str(pat), exclude_owner=eid):
                if hit.entry.owner:
                    nbrs[hit.entry.owner] += 1
        overlap_neighbors[eid] = nbrs
        overlap_degree[eid] = sum(nbrs.values())

    zero_slack_neighbors: dict[str, set[str]] = {str(p["epic_id"]): set() for p in idx_list}
    related_dag_neighbors: dict[str, set[str]] = {str(p["epic_id"]): set() for p in idx_list}
    for u, v in eff_dag_edges:
        related_dag_neighbors.setdefault(u, set()).add(v)
        related_dag_neighbors.setdefault(v, set()).add(u)
    for u, v in eff_zero_slack:
        zero_slack_neighbors.setdefault(u, set()).add(v)
        zero_slack_neighbors.setdefault(v, set()).add(u)

    total_cards = sum(max(1, int(p.get("card_count") or 0)) for p in idx_list)
    target_per_pod = total_cards / max(1, len(pod_ids))

    # Place epics in wavefront order, prioritizing tight zero-slack chains & high trie overlap degree.
    ordered = sorted(
        idx_list,
        key=lambda p: (
            wf_map.get(str(p["epic_id"]), 0),
            -len(zero_slack_neighbors.get(str(p["epic_id"]), ())),
            -overlap_degree.get(str(p["epic_id"]), 0),
            -int(p.get("card_count") or 0),
            str(p["epic_id"]),
        ),
    )

    for idx, prof in enumerate(ordered):
        eid = str(prof["epic_id"])
        wf = wf_map.get(eid, 0)
        weight = max(1, int(prof.get("card_count") or 0))
        paths = [str(x) for x in (prof.get("owns_paths") or ()) if x]
        ep_scope = str(prof.get("scope_hint") or "repo_private")

        if strategy == "round_robin" or len(pod_ids) == 1:
            chosen = pod_ids[idx % len(pod_ids)]
        else:
            best_pid = pod_ids[0]
            best_score: tuple[float, int, str] | None = None
            ep_ov_nbrs = overlap_neighbors.get(eid, Counter())
            ep_zs_nbrs = zero_slack_neighbors.get(eid, set())
            ep_dag_nbrs = related_dag_neighbors.get(eid, set())

            for pid in pod_ids:
                b = buckets[pid]
                pod_trie: cns_path_trie.PathRadixTrie = b["trie"]
                same_pod_hits = sum(len(pod_trie.overlaps(pat, exclude_owner=eid)) for pat in paths)
                placed_on_pod: set[str] = b["epics_set"]
                zero_slack_coloc = sum(1 for nbr in ep_zs_nbrs if nbr in placed_on_pod)
                same_wf_on_pod: list[str] = b["wavefront_epics"].get(wf) or []
                independent_same_wf = sum(
                    1
                    for sib in same_wf_on_pod
                    if ep_ov_nbrs.get(sib, 0) == 0 and sib not in ep_dag_nbrs
                )
                projected_load = int(b["card_count"]) + weight
                load_penalty = projected_load / max(1.0, target_per_pod)

                if strategy == "owns_paths":
                    score_val = (
                        load_penalty
                        - (same_pod_hits * 10.0)
                        - (zero_slack_coloc * 3.0)
                        + (independent_same_wf * 0.75)
                    )
                elif strategy == "epic":
                    score_val = (
                        float(len(b["epics"]))
                        + (load_penalty * 0.25)
                        - (zero_slack_coloc * 1.5)
                        + (independent_same_wf * 0.5)
                    )
                else:  # "balanced" / "domain"
                    skew_ok = projected_load <= (2.25 * target_per_pod + 1.0)
                    skew_bonus = 2.5 if skew_ok else 0.25
                    chain_bonus = 3.5 if skew_ok else 0.5
                    anti_coloc_penalty = 1.75
                    score_val = (
                        load_penalty
                        - (same_pod_hits * skew_bonus)
                        - (zero_slack_coloc * chain_bonus)
                        + (independent_same_wf * anti_coloc_penalty)
                    )
                cand = (score_val, len(b["epics"]), pid)
                if best_score is None or cand < best_score:
                    best_score = cand
                    best_pid = pid
            chosen = best_pid

        target = buckets[chosen]
        target["epics"].append(eid)
        target["epics_set"].add(eid)
        target["card_count"] = int(target["card_count"]) + int(prof.get("card_count") or 0)
        target["owns_paths"].update(paths)
        for pat in paths:
            target["trie"].insert(pat, owner=eid)
        target["wavefront_epics"].setdefault(wf, []).append(eid)
        target["scope_hint"] = _stricter_scope_hint(str(target["scope_hint"]), ep_scope)

    # Compute residual cross-pod overlapping epic pairs in O(nonzero overlap pairs) from trie neighbors.
    epic_to_pod: dict[str, str] = {}
    for pid, b in buckets.items():
        for eid in b["epics"]:
            epic_to_pod[eid] = pid
    seen_cross_pairs: set[tuple[str, str]] = set()
    for eid, nbrs in overlap_neighbors.items():
        p_i = epic_to_pod.get(eid)
        for other_eid, hits_n in nbrs.items():
            if hits_n <= 0 or epic_to_pod.get(other_eid) == p_i:
                continue
            pair = (eid, other_eid) if eid < other_eid else (other_eid, eid)
            seen_cross_pairs.add(pair)
    cross_pairs = len(seen_cross_pairs)

    assignments: list[dict[str, Any]] = []
    for pid in pod_ids:
        b = buckets[pid]
        assignments.append(
            {
                "pod_id": pid,
                "epics": sorted(b["epics"]),
                "card_count": int(b["card_count"]),
                "scope_hint": str(b["scope_hint"]) if b["epics"] else eff_default_scope,
                "owns_paths_count": len(b["owns_paths"]),
                "wavefronts": sorted({wf_map.get(eid, 0) for eid in b["epics"]}),
            }
        )
    return assignments, cross_pairs


def _default_mirror_root(
    repo_root: Path,
    cfg: Mapping[str, Any],
    override: str | Path | None,
) -> tuple[Path, str]:
    if override is not None and str(override).strip():
        return _resolve_confined_repo_subdir(repo_root, override, label="mirror_root")
    pods_block = cfg.get("pods")
    if isinstance(pods_block, Mapping) and str(pods_block.get("mirror_root") or "").strip():
        return _resolve_confined_repo_subdir(repo_root, str(pods_block["mirror_root"]).strip(), label="pods.mirror_root")
    return _resolve_confined_repo_subdir(repo_root, DEFAULT_MIRROR_SUBDIR, label="mirror_root")


def _default_mounts_root(repo_root: Path) -> tuple[Path, str]:
    return _resolve_confined_repo_subdir(repo_root, DEFAULT_MOUNTS_SUBDIR, label="mounts_root")


def _validate_plan_params(
    target_agents: int,
    pods: int | None,
    max_agents_per_pod: int,
    strategy: str,
) -> tuple[bool, str]:
    if isinstance(target_agents, bool) or not isinstance(target_agents, int) or target_agents < 1:
        return False, f"target_agents must be a positive integer, got {target_agents!r}"
    if pods is not None and (isinstance(pods, bool) or not isinstance(pods, int) or pods < 1):
        return False, f"pods must be a positive integer, got {pods!r}"
    if isinstance(max_agents_per_pod, bool) or not isinstance(max_agents_per_pod, int) or max_agents_per_pod < 1:
        return False, f"max_agents_per_pod must be a positive integer, got {max_agents_per_pod!r}"
    clean_strat = str(strategy or DEFAULT_STRATEGY).strip().lower()
    if clean_strat not in cns_config.VALID_POD_STRATEGIES:
        return False, f"strategy must be one of {', '.join(cns_config.VALID_POD_STRATEGIES)}"
    return True, ""


def plan_pods(
    repo_root: Path | str,
    *,
    target_agents: int | None = None,
    pods: int | None = None,
    max_agents_per_pod: int | None = None,
    strategy: str = DEFAULT_STRATEGY,
    mirror_root: str | Path | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Compute a deterministic Tier 0/1/2 pod plan and balanced epic partition."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _admin_viewer()
    _cfg_rel, cfg, _ver = _read_repo_config_spi(root, viewer=eff_viewer)
    current_mode = _effective_storage_mode_for_pods(root, cfg)
    planner_cfg = load_pod_planner_config(root, cfg=cfg)
    pods_block = cfg.get("pods") if isinstance(cfg.get("pods"), Mapping) else {}
    configured_pods = sorted(_configured_pods_map(cfg).keys())

    eff_agents = (
        int(target_agents)
        if target_agents is not None
        else int(pods_block.get("target_agents") or 10)
    )
    eff_max_per_pod = (
        int(max_agents_per_pod)
        if max_agents_per_pod is not None
        else int(pods_block.get("max_agents_per_pod") or planner_cfg["max_agents_per_pod"])
    )
    eff_strategy = str(strategy or pods_block.get("strategy") or DEFAULT_STRATEGY).strip().lower()

    topo_ok, topo_err = _validate_plan_params(eff_agents, pods, eff_max_per_pod, eff_strategy)
    if not topo_ok:
        return {
            "ok": False,
            "decision": evaluate_pod_lifecycle_gate(True, False, True, True, True, True, True, True),
            "error": "deny_invalid_topology",
            "message": topo_err,
            "current_mode": current_mode,
            "configured_pods": configured_pods,
        }

    rec_tier, rec_mode, rec_pods = _recommend_tier(
        eff_agents,
        requested_pods=pods,
        max_agents_per_pod=eff_max_per_pod,
        tier0_max_agents=int(planner_cfg["tier0_max_agents"]),
        tier1_max_agents=int(planner_cfg["tier1_max_agents"]),
    )
    pod_ids = [f"pod-{i + 1}" for i in range(rec_pods)] if rec_tier >= 2 else []
    try:
        _eff_mirror_abs, eff_mirror_rel = _default_mirror_root(root, cfg, mirror_root)
    except ValueError as exc:
        return {
            "ok": False,
            "decision": evaluate_pod_lifecycle_gate(True, False, True, True, True, True, True, True),
            "error": "deny_invalid_topology",
            "message": str(exc),
            "current_mode": current_mode,
            "configured_pods": configured_pods,
        }

    topo = cns_multipod.plan_multipod_topology(
        eff_agents,
        pod_target_agents=eff_max_per_pod,
    )
    profiles = discover_epics_profile(root, viewer=eff_viewer)
    repo_default_scope = _repo_default_scope(root)[0]
    wf_map, dag_edges, zero_slack_edges = _compute_epic_dag_wavefronts(profiles)
    recommended_splits = _compute_recommended_splits(
        profiles,
        max_agents_per_pod=eff_max_per_pod,
        pod_ids=pod_ids,
    )
    assignments, cross_pairs = (
        _partition_epics_to_pods(
            profiles,
            pod_ids,
            strategy=eff_strategy,
            default_scope=repo_default_scope,
            wavefronts=wf_map,
            dag_edges=dag_edges,
            zero_slack_edges=zero_slack_edges,
        )
        if pod_ids
        else ([], 0)
    )

    total_epics = len(profiles)
    total_cards = sum(int(p.get("card_count") or 0) for p in profiles)
    wavefront_count = (max(wf_map.values()) + 1) if wf_map else 0
    if rec_tier == 0:
        summary = f"Tier 0 (git_plain): {eff_agents} agent(s) run comfortably on plain Markdown with zero overhead."
    elif rec_tier == 1:
        summary = f"Tier 1 (git_indexed): {eff_agents} agent(s) recommended on single-host 3-DB WAL index with {total_epics} epic(s)."
    else:
        summary = (
            f"Tier 2 (federated_refs): {eff_agents} agent(s) partitioned across {rec_pods} pod(s) "
            f"({total_epics} epic(s), {total_cards} card(s), {wavefront_count} DAG wavefront(s), "
            f"{cross_pairs} cross-pod overlap pair(s))."
        )
    if recommended_splits:
        summary += f" Recommended epic split(s): {len(recommended_splits)}."

    cli_commands = {
        "plan": f"cns pod plan --agents {eff_agents}" + (f" --pods {pods}" if pods else ""),
        "bootstrap": f"cns pod bootstrap --agents {eff_agents}" + (f" --pods {pods}" if pods else "") + " --apply",
        "doctor": "cns pod doctor",
        "drain": f"cns pod drain {pod_ids[-1]} --to-pod pod-1 --apply" if len(pod_ids) > 1 else "cns pod drain pod-1 --to-pod default --apply",
        "undo": "cns pod drain pod-1 --to-pod default --apply",
    }

    return {
        "ok": True,
        "decision": evaluate_pod_lifecycle_gate(True, True, True, True, True, True, True, True),
        "plan": {
            "target_agents": eff_agents,
            "recommended_tier": rec_tier,
            "recommended_mode": rec_mode,
            "recommended_pods": rec_pods,
            "max_agents_per_pod": eff_max_per_pod,
            "escalation_depth": int(topo.get("escalation_depth") or 0),
            "strategy": eff_strategy,
            "mirror_root": eff_mirror_rel,
            "cross_pod_overlap_pairs": cross_pairs,
            "wavefront_count": wavefront_count,
            "epic_wavefronts": wf_map,
            "zero_slack_chain_edges": [[u, v] for u, v in sorted(zero_slack_edges)],
            "recommended_splits": recommended_splits,
            "tiers": list(topo.get("tiers") or []),
            "assignments": assignments,
            "cli_commands": cli_commands,
            "summary": summary,
        },
        "current_mode": current_mode,
        "configured_pods": configured_pods,
    }


def _check_privacy_pin_or_deny(repo_root: Path) -> tuple[bool, str]:
    pin_check = cns_privacy.verify_repo_privacy_pin(repo_root)
    if pin_check.get("pinned") and not pin_check.get("valid"):
        return False, str(pin_check.get("message") or "Repository privacy pin mismatch (deny_policy_pin_tampered).")
    return True, ""


def _repo_has_git_head(repo_root: Path) -> bool:
    import subprocess  # noqa: PLC0415

    proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def bootstrap_pods(
    repo_root: Path | str,
    *,
    target_agents: int | None = None,
    pods: int | None = None,
    max_agents_per_pod: int = DEFAULT_MAX_AGENTS_PER_POD,
    strategy: str = DEFAULT_STRATEGY,
    mirror_root: str | Path | None = None,
    relocate_epics: bool = True,
    apply: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Plan and optionally provision pods, bare mirrors, config bindings, and epic relocations."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _admin_viewer()

    # 1. Fail-closed privacy pin verification BEFORE any action.
    pin_ok, pin_msg = _check_privacy_pin_or_deny(root)
    if not pin_ok:
        verdict = evaluate_pod_lifecycle_gate(False, True, True, True, True, True, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": "deny_policy_pin_tampered",
            "message": pin_msg,
            "pods_created": [],
            "relocated_epics": [],
        }

    plan_res = plan_pods(
        root,
        target_agents=target_agents,
        pods=pods,
        max_agents_per_pod=max_agents_per_pod,
        strategy=strategy,
        mirror_root=mirror_root,
        viewer=eff_viewer,
    )
    if not plan_res.get("ok"):
        return {
            **plan_res,
            "applied": False,
            "dry_run": not apply,
            "pods_created": [],
            "relocated_epics": [],
        }

    plan = dict(plan_res["plan"])
    assignments: list[dict[str, Any]] = list(plan.get("assignments") or [])

    # Enforce unique epic assignment across planned pods.
    seen_epics: set[str] = set()
    for a in assignments:
        for eid in a.get("epics") or []:
            if eid in seen_epics:
                verdict = evaluate_pod_lifecycle_gate(True, True, True, False, True, True, True, True)
                return {
                    "ok": False,
                    "applied": False,
                    "dry_run": not apply,
                    "decision": verdict,
                    "error": "deny_split_epic_assignment",
                    "message": f"Epic {eid!r} assigned to multiple pods in plan.",
                    "pods_created": [],
                    "relocated_epics": [],
                }
            seen_epics.add(eid)

    profiles = discover_epics_profile(root, viewer=eff_viewer)
    profile_map = {str(p["epic_id"]): p for p in profiles}
    would_relocate: list[dict[str, str]] = []
    if relocate_epics and int(plan["recommended_tier"]) >= 2:
        for a in assignments:
            pid = str(a["pod_id"])
            for eid in a.get("epics") or []:
                cur_mount = str((profile_map.get(eid) or {}).get("current_mount") or cns_storage.DEFAULT_MOUNT)
                if cur_mount != pid:
                    would_relocate.append({"epic_id": eid, "from_mount": cur_mount, "to_pod": pid})

    if not apply:
        return {
            "ok": True,
            "applied": False,
            "dry_run": True,
            "decision": evaluate_pod_lifecycle_gate(True, True, True, True, True, True, True, True),
            "plan": plan,
            "pods_planned": [str(a["pod_id"]) for a in assignments],
            "would_relocate": would_relocate,
            "pods_created": [],
            "relocated_epics": [],
        }

    # 2. Apply mode: pre-validate downgrades & active leases BEFORE any disk/config mutations.
    cfg_rel, cfg_data, cfg_ver = _read_repo_config_spi(root, viewer=eff_viewer)
    try:
        eff_mirror_root, eff_mirror_rel = _resolve_confined_repo_subdir(root, str(plan["mirror_root"]), label="mirror_root")
        mounts_root, mounts_rel = _default_mounts_root(root)
    except ValueError as exc:
        verdict = evaluate_pod_lifecycle_gate(True, False, True, True, True, True, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": False,
            "decision": verdict,
            "error": "deny_invalid_topology",
            "message": str(exc),
            "pods_created": [],
            "relocated_epics": [],
        }

    storage_cfg = dict(cfg_data.get("storage")) if isinstance(cfg_data.get("storage"), dict) else {}
    mounts_cfg = dict(storage_cfg.get("mounts")) if isinstance(storage_cfg.get("mounts"), dict) else {}
    existing_pods_cfg = _configured_pods_map(cfg_data)
    existing_bindings, _splits_now = _epic_mount_bindings(cfg_data)

    # Refuse downgrading to Tier < 2 via bootstrap_pods while non-default pod mounts still own epics.
    if int(plan["recommended_tier"]) < 2:
        bound_pod_mounts = sorted(
            {
                m
                for mlist in existing_bindings.values()
                for m in mlist
                if m != cns_storage.DEFAULT_MOUNT and (m in existing_pods_cfg or m.startswith("pod-"))
            }
        )
        if bound_pod_mounts:
            verdict = evaluate_pod_lifecycle_gate(True, False, True, True, True, True, True, True)
            return {
                "ok": False,
                "applied": False,
                "dry_run": False,
                "decision": verdict,
                "error": "deny_invalid_topology",
                "message": (
                    f"Cannot downgrade to Tier {plan['recommended_tier']} while pod mount(s) "
                    f"{', '.join(bound_pod_mounts)} still own epics. Run `cns pod drain <pod> --to-pod default --apply` first."
                ),
                "pods_created": [],
                "relocated_epics": [],
            }

    # Pre-check active leases BEFORE creating any mirrors or mutating cns_repo_config.yaml (zero partial state).
    if relocate_epics and would_relocate:
        busy_epics = [
            f"{item['epic_id']} (active_claims={int((profile_map.get(item['epic_id']) or {}).get('active_claims') or 0)})"
            for item in would_relocate
            if int((profile_map.get(item["epic_id"]) or {}).get("active_claims") or 0) > 0
        ]
        if busy_epics:
            verdict = evaluate_pod_lifecycle_gate(True, True, True, True, False, True, True, True)
            return {
                "ok": False,
                "applied": False,
                "dry_run": False,
                "decision": verdict,
                "error": "deny_active_lease",
                "message": (
                    f"Active claim(s) block pod bootstrap relocation on: {', '.join(busy_epics)}. "
                    "Release active claims before applying pod bootstrap."
                ),
                "pods_created": [],
                "relocated_epics": [],
            }

    target_mode = str(plan["recommended_mode"])
    pods_created: list[dict[str, Any]] = []
    relocated_epics: list[dict[str, Any]] = []
    failed_relocations: list[dict[str, Any]] = []
    pods_entries: dict[str, dict[str, Any]] = {}
    # Preserve any existing pod definitions that still hold bound epics so scale-down never strands them.
    for old_pid, old_spec in existing_pods_cfg.items():
        old_mspec = mounts_cfg.get(old_pid) if isinstance(mounts_cfg.get(old_pid), Mapping) else {}
        if old_mspec.get("epics"):
            pods_entries[old_pid] = dict(old_spec)
    has_git_head = _repo_has_git_head(root)

    repo_default_scope = _repo_default_scope(root)[0]
    if int(plan["recommended_tier"]) >= 2:
        for a in assignments:
            pid = _validate_pod_id(str(a["pod_id"]))
            mirror_rel_str = f"{eff_mirror_rel}/{pid}.git"
            mount_rel_str = f"{mounts_rel}/{pid}"
            mirror_path, mirror_rel_norm = _resolve_confined_repo_subdir(root, mirror_rel_str, label=f"mirror_path({pid})")
            mount_path, mount_rel_norm = _resolve_confined_repo_subdir(root, mount_rel_str, label=f"mount_path({pid})")
            mount_path.mkdir(parents=True, exist_ok=True)
            scope_hint = str(a.get("scope_hint") or repo_default_scope)
            if scope_hint not in ("public", "repo_private", "local_private"):
                scope_hint = repo_default_scope

            mirror_info: dict[str, Any] = {
                "ok": True,
                "mirror_path": mirror_rel_norm,
                "ref_format": "files",
                "upgrade_hint": "Repository has no Git commits yet; bare mirror initialization deferred until first commit.",
                "health": {"healthy": False, "exists": False, "ref_format": "files"},
            }
            if has_git_head:
                mirror_info = cns_multipod.init_pod_mirror(mirror_path, root, prefer_reftable=True)
                if not mirror_info.get("ok"):
                    verdict = evaluate_pod_lifecycle_gate(True, True, False, True, True, True, True, True)
                    return {
                        "ok": False,
                        "applied": False,
                        "dry_run": False,
                        "decision": verdict,
                        "error": "deny_mirror_unhealthy",
                        "message": f"Failed initializing bare mirror for {pid}: {mirror_info}",
                        "pods_created": pods_created,
                        "relocated_epics": [],
                    }

            existing_mount = dict(mounts_cfg.get(pid)) if isinstance(mounts_cfg.get(pid), dict) else {}
            existing_mount.update(
                {
                    "backend": "git_plain",
                    "path": mount_rel_norm,
                    "default_scope": scope_hint,
                    "epics": list(existing_mount.get("epics") or []),
                }
            )
            mounts_cfg[pid] = existing_mount

            pods_entries[pid] = {
                "id": pid,
                "mount_id": pid,
                "mirror_path": mirror_rel_norm,
                "mount_path": mount_rel_norm,
                "ref_format": str(mirror_info.get("ref_format") or "files"),
                "status": "active",
                "scope_hint": scope_hint,
            }
            pods_created.append(
                {
                    "pod_id": pid,
                    "mirror_path": mirror_rel_norm,
                    "mount_path": mount_rel_norm,
                    "ref_format": str(mirror_info.get("ref_format") or "files"),
                    "mirror_ok": bool(mirror_info.get("ok")),
                    "upgrade_hint": str(mirror_info.get("upgrade_hint") or ""),
                    "scope_hint": scope_hint,
                }
            )

    storage_cfg["mode"] = target_mode
    if mounts_cfg:
        storage_cfg["mounts"] = mounts_cfg
    updated_cfg = dict(cfg_data)
    updated_cfg["storage"] = storage_cfg
    updated_cfg["pods"] = {
        "enabled": int(plan["recommended_tier"]) >= 2,
        "strategy": str(plan["strategy"]),
        "target_agents": int(plan["target_agents"]),
        "max_agents_per_pod": int(plan["max_agents_per_pod"]),
        "mirror_root": eff_mirror_rel,
        "topology": "tiered_5" if int(plan["recommended_tier"]) >= 2 else "flat",
        "pods": pods_entries,
    }

    _write_repo_config_spi(root, cfg_rel, updated_cfg, expected_version=cfg_ver)

    # Pre-check relocations for active leases before mutating any epic (fail-closed).
    if relocate_epics and would_relocate:
        fresh_registry = cns_storage.StoreRegistry.for_repo(root)
        for item in would_relocate:
            dry_rel = cns_storage_relocate.relocate_mount(
                root,
                item["epic_id"],
                to_mount=item["to_pod"],
                from_mount=item["from_mount"],
                dry_run=True,
                registry=fresh_registry,
                viewer=eff_viewer,
            )
            if not dry_rel.ok:
                verdict = evaluate_pod_lifecycle_gate(
                    True,
                    True,
                    True,
                    True,
                    dry_rel.decision != "deny_active_lease",
                    dry_rel.decision != "deny_parity_mismatch",
                    True,
                    True,
                )
                return {
                    "ok": False,
                    "applied": True,
                    "dry_run": False,
                    "decision": dry_rel.decision if dry_rel.decision == "deny_active_lease" else verdict,
                    "error": dry_rel.decision,
                    "message": dry_rel.reason,
                    "pods_created": pods_created,
                    "relocated_epics": [],
                    "doctor": doctor_pods(root, viewer=eff_viewer),
                }

        for item in would_relocate:
            rel_res = cns_storage_relocate.relocate_mount(
                root,
                item["epic_id"],
                to_mount=item["to_pod"],
                from_mount=item["from_mount"],
                dry_run=False,
                archive_source=False,
                viewer=eff_viewer,
            )
            cns_storage.clear_lazy_storage_config_cache()
            if rel_res.ok:
                relocated_epics.append(
                    {
                        "epic_id": item["epic_id"],
                        "from_mount": item["from_mount"],
                        "to_pod": item["to_pod"],
                        "object_count": rel_res.object_count,
                        "verified_count": rel_res.verified_count,
                        "manifest_sha256": rel_res.target_manifest_sha256,
                    }
                )
            else:
                failed_relocations.append(
                    {
                        "epic_id": item["epic_id"],
                        "from_mount": item["from_mount"],
                        "to_pod": item["to_pod"],
                        "decision": rel_res.decision,
                        "reason": rel_res.reason,
                    }
                )

    # Register fleet heartbeats for provisioned pods.
    if int(plan["recommended_tier"]) >= 2:
        for idx, created in enumerate(pods_created):
            pid = created["pod_id"]
            hb_scope = str(
                created.get("scope_hint")
                or (pods_entries.get(pid) or {}).get("scope_hint")
                or repo_default_scope
            )
            if hb_scope not in ("public", "repo_private", "local_private"):
                hb_scope = repo_default_scope
            mh = cns_multipod.check_mirror_health(created["mirror_path"]) if has_git_head else None
            cns_multipod.register_pod_heartbeat(
                root,
                pod_id=pid,
                domain=pid,
                active_agents=0,
                max_agents_hint=int(plan["max_agents_per_pod"]),
                mirror_health=mh,
                status="healthy",
                scope_id=hb_scope,
            )

    doc_report = doctor_pods(root, viewer=eff_viewer)
    ok_final = len(failed_relocations) == 0
    return {
        "ok": ok_final,
        "applied": True,
        "dry_run": False,
        "decision": (
            evaluate_pod_lifecycle_gate(True, True, True, True, True, True, True, True)
            if ok_final
            else str(failed_relocations[0]["decision"])
        ),
        "plan": plan,
        "pods_created": pods_created,
        "relocated_epics": relocated_epics,
        "failed_relocations": failed_relocations,
        "doctor": doc_report,
    }


def _visible_split_epics_for_doctor(
    root: Path,
    cfg: Mapping[str, Any],
    bindings: Mapping[str, Sequence[str]],
    split_epics_all: Sequence[str],
    eff_viewer: cns_storage.ViewerContext,
) -> tuple[set[str], list[str]]:
    """Compute ``(visible_epic_ids, visible_split_epics)`` safely when config has split bindings."""
    storage_cfg = cfg.get("storage") if isinstance(cfg.get("storage"), Mapping) else {}
    raw_mounts = storage_cfg.get("mounts") if isinstance(storage_cfg.get("mounts"), Mapping) else {}
    split_set = set(split_epics_all)

    # Build a diagnostic copy of cfg without duplicate epic bindings so StoreRegistry opens cleanly.
    dedup_mounts: dict[str, Any] = {}
    for mid, mspec in raw_mounts.items():
        if isinstance(mspec, Mapping):
            copy_m = dict(mspec)
            copy_m["epics"] = [
                str(e).strip()
                for e in (mspec.get("epics") or [])
                if str(e).strip() and str(e).strip() not in split_set
            ]
            dedup_mounts[str(mid)] = copy_m
    dedup_cfg = dict(cfg)
    dedup_storage = dict(storage_cfg)
    dedup_storage["mounts"] = dedup_mounts
    dedup_cfg["storage"] = dedup_storage

    registry = cns_storage.StoreRegistry.for_repo(root, config=dedup_cfg)
    repo_default_scope = _repo_default_scope(root)[0]
    visible_epic_ids: set[str] = set()

    # Non-split epics visible to viewer on default or bound mounts.
    specs_dir = root / "specs"
    if specs_dir.is_dir():
        for entry in sorted(specs_dir.iterdir()):
            if not entry.is_dir() or entry.name in split_set:
                continue
            meta_dir = cns_config.resolve_epic_meta_dir(entry)
            if (meta_dir / "EPIC.md").is_file() or (meta_dir / "work").is_dir():
                default_store = registry.get_provider(cns_storage.DEFAULT_MOUNT)
                try:
                    entries = default_store.list_refs(f"specs/{entry.name}", viewer=eff_viewer, recursive=True)
                except Exception:  # noqa: BLE001
                    entries = []
                if entries:
                    visible_epic_ids.add(entry.name)
    for mid, mspec in dedup_mounts.items():
        if not registry.has_mount(mid):
            continue
        m_reg = registry.get_mount(mid)
        if mid != cns_storage.DEFAULT_MOUNT and not eff_viewer.can_see(m_reg.default_scope):
            continue
        for eid in mspec.get("epics") or []:
            try:
                entries = m_reg.provider.list_refs(f"specs/{eid}", viewer=eff_viewer, recursive=True)
            except Exception:  # noqa: BLE001
                entries = []
            if entries:
                visible_epic_ids.add(str(eid))

    # For split epics, inspect each bound mount strictly gated by ViewerContext.
    visible_splits: list[str] = []
    for eid in split_epics_all:
        seen_by_viewer = False
        for mid in bindings.get(eid, ()):
            if not registry.has_mount(mid):
                continue
            m_reg = registry.get_mount(mid)
            if mid != cns_storage.DEFAULT_MOUNT and not eff_viewer.can_see(m_reg.default_scope):
                continue
            try:
                entries = m_reg.provider.list_refs(f"specs/{eid}", viewer=eff_viewer, recursive=True)
            except Exception:  # noqa: BLE001
                entries = []
            if not entries:
                continue
            eff_scope = m_reg.default_scope if mid != cns_storage.DEFAULT_MOUNT else repo_default_scope
            for ent in entries:
                lkey = str(getattr(ent.ref, "logical_key", "") or "")
                parts = lkey.split("/")
                if len(parts) == 4 and parts[2] in ("_cns", "_eos") and parts[3] == "EPIC.md":
                    try:
                        res = m_reg.provider.read(ent.ref, viewer=eff_viewer)
                        if isinstance(res, cns_storage.Readable):
                            fm = _parse_front_matter(res.as_text())
                            ep_sc = str(fm.get("scope_id") or "").strip()
                            if ep_sc:
                                eff_scope = _stricter_scope_hint(eff_scope, ep_sc)
                    except Exception:  # noqa: BLE001
                        pass
                    break
            if eff_viewer.can_see(eff_scope):
                seen_by_viewer = True
                break
        if seen_by_viewer:
            visible_epic_ids.add(eid)
            visible_splits.append(eid)

    return visible_epic_ids, visible_splits


def doctor_pods(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Inspect health of configured pods, bare mirrors, mount bindings, and privacy pin."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _admin_viewer()
    _cfg_rel, cfg, _ver = _read_repo_config_spi(root, viewer=eff_viewer)
    mode = _effective_storage_mode_for_pods(root, cfg)
    pin_ok, pin_msg = _check_privacy_pin_or_deny(root)

    storage_mounts = (
        cfg.get("storage", {}).get("mounts", {})
        if isinstance(cfg.get("storage"), Mapping) and isinstance(cfg.get("storage", {}).get("mounts"), Mapping)
        else {}
    )
    cfg_pods = _configured_pods_map(cfg)
    _bindings, split_epics_all = _epic_mount_bindings(cfg)
    if split_epics_all:
        visible_epic_ids, split_epics = _visible_split_epics_for_doctor(
            root, cfg, _bindings, split_epics_all, eff_viewer
        )
    else:
        visible_profiles = discover_epics_profile(root, viewer=eff_viewer)
        visible_epic_ids = {str(p["epic_id"]) for p in visible_profiles}
        split_epics = []

    fleet_state_by_pod: dict[str, dict[str, Any]] = {}
    try:
        fleet = cns_multipod.list_fleet_pods(root, viewer=eff_viewer)
        for rec in fleet.get("pods") or []:
            if isinstance(rec, Mapping) and rec.get("pod_id"):
                fleet_state_by_pod[str(rec["pod_id"])] = dict(rec)
    except Exception:  # noqa: BLE001
        pass

    hidden_split_visible = False
    if split_epics_all and not split_epics and eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        all_bound_scopes_visible = True
        for eid in split_epics_all:
            for mid in _bindings.get(eid, ()):
                mspec = storage_mounts.get(mid) if isinstance(storage_mounts.get(mid), Mapping) else {}
                mscope = str(mspec.get("default_scope") or "").strip()
                if mscope and not eff_viewer.can_see(mscope):
                    all_bound_scopes_visible = False
                    break
            if not all_bound_scopes_visible:
                break
        hidden_split_visible = all_bound_scopes_visible

    warnings: list[str] = []
    if not pin_ok:
        warnings.append(f"Privacy pin check failed: {pin_msg}")
    if split_epics:
        warnings.append(f"Split epic binding(s) detected across multiple mounts: {', '.join(split_epics)}")
    elif hidden_split_visible:
        warnings.append("Split epic binding(s) detected across multiple mounts.")

    all_pod_ids = sorted(set(cfg_pods.keys()) | set(fleet_state_by_pod.keys()))
    pods_out: list[dict[str, Any]] = []
    overall_healthy = bool(pin_ok and not split_epics and not hidden_split_visible)

    for pid in all_pod_ids:
        spec = cfg_pods.get(pid) or {}
        mspec = storage_mounts.get(pid) if isinstance(storage_mounts.get(pid), Mapping) else {}
        epics_list = sorted(
            str(x).strip()
            for x in (mspec.get("epics") or [])
            if str(x).strip() and str(x).strip() in visible_epic_ids
        )
        mirror_path_str = str(spec.get("mirror_path") or "")
        mount_path_str = str(spec.get("mount_path") or mspec.get("path") or "")
        pod_warnings: list[str] = []
        ref_format = str(spec.get("ref_format") or "files")

        mirror_ok = True
        mirror_display = ""
        if mirror_path_str:
            try:
                mp, mirror_display = _resolve_confined_repo_subdir(root, mirror_path_str, label=f"mirror_path({pid})")
            except ValueError as exc:
                mirror_ok = False
                pod_warnings.append(f"Unconfined mirror path rejected: {exc}")
            else:
                if mp.is_dir():
                    mh = cns_multipod.check_mirror_health(mp)
                    ref_format = str(mh.get("ref_format") or ref_format)
                    mirror_ok = bool(mh.get("healthy"))
                    if mh.get("upgrade_hint"):
                        pod_warnings.append(str(mh["upgrade_hint"]))
                    if not mirror_ok:
                        pod_warnings.append(f"Mirror health check failed for {mirror_display}")
                else:
                    mirror_ok = False
                    pod_warnings.append(f"Mirror directory missing: {mirror_display}")

        mount_ok = True
        mount_display = ""
        if mount_path_str:
            try:
                mount_abs, mount_display = _resolve_confined_repo_subdir(root, mount_path_str, label=f"mount_path({pid})")
            except ValueError as exc:
                mount_ok = False
                pod_warnings.append(f"Unconfined mount path rejected: {exc}")
            else:
                if not mount_abs.is_dir():
                    mount_ok = False
                    pod_warnings.append(f"Mount directory missing: {mount_display}")

        f_rec = fleet_state_by_pod.get(pid) or {}
        eff_state = str(f_rec.get("effective_state") or spec.get("status") or "healthy").strip().lower()
        if eff_state in ("paused", "drained"):
            pod_state = "paused"
            pod_healthy = bool(mirror_ok and mount_ok)
        elif not mirror_ok or not mount_ok:
            pod_state = "degraded"
            pod_healthy = False
            overall_healthy = False
        elif eff_state in ("offline", "killed"):
            pod_state = eff_state
            pod_healthy = False
            overall_healthy = False
        else:
            pod_state = "healthy"
            pod_healthy = True

        pods_out.append(
            {
                "pod_id": pid,
                "state": pod_state,
                "healthy": pod_healthy,
                "ref_format": ref_format,
                "epic_count": len(epics_list),
                "epics": epics_list,
                "mirror_path": mirror_display,
                "mount_path": mount_display,
                "warnings": pod_warnings,
            }
        )

    if not pods_out:
        summary = f"Single-pod mode ({mode}): privacy pin {'valid' if pin_ok else 'TAMPERED'}, zero multi-pod mirrors configured."
    else:
        healthy_n = sum(1 for p in pods_out if p["healthy"])
        summary = (
            f"{healthy_n}/{len(pods_out)} pod(s) healthy in {mode} mode"
            + (f" ({len(warnings)} fleet warning(s))" if warnings else "")
            + "."
        )

    return {
        "ok": True,
        "healthy": overall_healthy,
        "mode": mode,
        "privacy_pin_valid": pin_ok,
        "pods": pods_out,
        "warnings": warnings,
        "summary": summary,
    }


def drain_pod(
    repo_root: Path | str,
    pod_id: str,
    *,
    to_pod: str = "default",
    apply: bool = False,
    archive_source: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Non-destructively drain all epics off ``pod_id`` to ``to_pod`` (or ``default`` to collapse/undo)."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _admin_viewer()

    pin_ok, pin_msg = _check_privacy_pin_or_deny(root)
    if not pin_ok:
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": evaluate_pod_lifecycle_gate(False, True, True, True, True, True, True, True),
            "error": "deny_policy_pin_tampered",
            "message": pin_msg,
        }

    try:
        src_pod = _validate_pod_id(pod_id)
        dst_pod = _validate_pod_id(to_pod)
    except ValueError as exc:
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": evaluate_pod_lifecycle_gate(True, False, True, True, True, True, True, True),
            "error": "deny_invalid_topology",
            "message": str(exc),
        }

    if src_pod == dst_pod or src_pod == cns_storage.DEFAULT_MOUNT:
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": evaluate_pod_lifecycle_gate(True, False, True, True, True, True, True, True),
            "error": "deny_invalid_topology",
            "message": f"Cannot drain {src_pod!r} into {dst_pod!r}.",
        }

    cfg_rel, cfg_data, _cfg_ver = _read_repo_config_spi(root, viewer=eff_viewer)
    storage_mounts = (
        cfg_data.get("storage", {}).get("mounts", {})
        if isinstance(cfg_data.get("storage"), Mapping) and isinstance(cfg_data.get("storage", {}).get("mounts"), Mapping)
        else {}
    )
    if src_pod not in storage_mounts:
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": evaluate_pod_lifecycle_gate(True, False, True, True, True, True, True, True),
            "error": "deny_invalid_topology",
            "message": f"Source pod mount {src_pod!r} is not configured.",
        }
    if dst_pod != cns_storage.DEFAULT_MOUNT and dst_pod not in storage_mounts:
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": evaluate_pod_lifecycle_gate(True, False, True, True, True, True, True, True),
            "error": "deny_invalid_topology",
            "message": f"Target pod mount {dst_pod!r} is not configured.",
        }

    epics_to_move = sorted(
        str(x).strip()
        for x in ((storage_mounts.get(src_pod) or {}).get("epics") or [])
        if str(x).strip()
    )

    # Pre-check every epic via dry-run so active leases abort fail-closed with zero partial moves.
    registry = cns_storage.StoreRegistry.for_repo(root)
    for eid in epics_to_move:
        check_res = cns_storage_relocate.relocate_mount(
            root,
            eid,
            to_mount=dst_pod,
            from_mount=src_pod,
            dry_run=True,
            archive_source=archive_source,
            registry=registry,
            viewer=eff_viewer,
        )
        if not check_res.ok:
            return {
                "ok": False,
                "applied": False,
                "dry_run": not apply,
                "decision": check_res.decision,
                "error": check_res.decision,
                "message": check_res.reason,
                "blocked_epic": eid,
                "active_leases": list(check_res.active_leases),
            }

    would_collapse = False
    if dst_pod == cns_storage.DEFAULT_MOUNT:
        remaining_bound = sum(
            len([x for x in (ms.get("epics") or []) if str(x).strip()])
            for mid, ms in storage_mounts.items()
            if mid != src_pod and isinstance(ms, Mapping)
        )
        would_collapse = remaining_bound == 0

    if not apply:
        return {
            "ok": True,
            "applied": False,
            "dry_run": True,
            "decision": evaluate_pod_lifecycle_gate(True, True, True, True, True, True, True, True),
            "source_pod": src_pod,
            "target_pod": dst_pod,
            "epics_to_move": epics_to_move,
            "would_pause_pod": True,
            "would_collapse_to_mode": "git_plain" if would_collapse else None,
        }

    # Execute non-destructive relocations with SHA-256 parity checks.
    moved: list[dict[str, Any]] = []
    for eid in epics_to_move:
        rel_res = cns_storage_relocate.relocate_mount(
            root,
            eid,
            to_mount=dst_pod,
            from_mount=src_pod,
            dry_run=False,
            archive_source=archive_source,
            viewer=eff_viewer,
        )
        cns_storage.clear_lazy_storage_config_cache()
        if not rel_res.ok:
            return {
                "ok": False,
                "applied": True,
                "dry_run": False,
                "decision": rel_res.decision,
                "error": rel_res.decision,
                "message": rel_res.reason,
                "moved_epics": moved,
                "failed_epic": eid,
            }
        moved.append(
            {
                "epic_id": eid,
                "from_pod": src_pod,
                "to_pod": dst_pod,
                "object_count": rel_res.object_count,
                "verified_count": rel_res.verified_count,
                "source_manifest_sha256": rel_res.source_manifest_sha256,
                "target_manifest_sha256": rel_res.target_manifest_sha256,
            }
        )

    # Pause source pod in fleet control (non-destructive; never deletes pod/mirror data).
    cns_multipod.control_fleet_pods(
        root,
        scope="pod",
        action="pause",
        actor="cns-pod-drain",
        target_id=src_pod,
        reason_code="pod_drained",
        reason=f"Drained {len(moved)} epic(s) to {dst_pod}",
        viewer=eff_viewer,
    )

    # Refresh config & optionally collapse cleanly back to Tier 0 (git_plain).
    cfg_rel, fresh_cfg, fresh_ver = _read_repo_config_spi(root, viewer=eff_viewer)
    pods_block = dict(fresh_cfg.get("pods")) if isinstance(fresh_cfg.get("pods"), dict) else {}
    pods_map = dict(pods_block.get("pods")) if isinstance(pods_block.get("pods"), dict) else {}
    if src_pod in pods_map and isinstance(pods_map[src_pod], Mapping):
        src_entry = dict(pods_map[src_pod])
        src_entry["status"] = "paused"
        pods_map[src_pod] = src_entry
        pods_block["pods"] = pods_map

    collapsed_to_mode: str | None = None
    fresh_storage = dict(fresh_cfg.get("storage")) if isinstance(fresh_cfg.get("storage"), dict) else {}
    fresh_mounts = fresh_storage.get("mounts") if isinstance(fresh_storage.get("mounts"), Mapping) else {}
    if dst_pod == cns_storage.DEFAULT_MOUNT:
        any_epics_left = any(
            bool([x for x in (ms.get("epics") or []) if str(x).strip()])
            for ms in fresh_mounts.values()
            if isinstance(ms, Mapping)
        )
        if not any_epics_left:
            fresh_storage["mode"] = "git_plain"
            pods_block["enabled"] = False
            pods_block["topology"] = "flat"
            collapsed_to_mode = "git_plain"

    fresh_cfg["storage"] = fresh_storage
    if pods_block:
        fresh_cfg["pods"] = pods_block
    _write_repo_config_spi(root, cfg_rel, fresh_cfg, expected_version=fresh_ver)

    return {
        "ok": True,
        "applied": True,
        "dry_run": False,
        "decision": evaluate_pod_lifecycle_gate(True, True, True, True, True, True, True, True),
        "source_pod": src_pod,
        "target_pod": dst_pod,
        "moved_epics": moved,
        "pod_paused": True,
        "collapsed_to_mode": collapsed_to_mode,
        "doctor": doctor_pods(root, viewer=eff_viewer),
    }


def rebalance_pods(
    repo_root: Path | str,
    *,
    target_agents: int | None = None,
    pods: int | None = None,
    max_agents_per_pod: int = DEFAULT_MAX_AGENTS_PER_POD,
    strategy: str = DEFAULT_STRATEGY,
    apply: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Recompute balanced epic placement and non-destructively migrate drifted epics."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _admin_viewer()

    pin_ok, pin_msg = _check_privacy_pin_or_deny(root)
    if not pin_ok:
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": evaluate_pod_lifecycle_gate(False, True, True, True, True, True, True, True),
            "error": "deny_policy_pin_tampered",
            "message": pin_msg,
        }

    plan_res = plan_pods(
        root,
        target_agents=target_agents,
        pods=pods,
        max_agents_per_pod=max_agents_per_pod,
        strategy=strategy,
        viewer=eff_viewer,
    )
    if not plan_res.get("ok"):
        return {**plan_res, "applied": False, "dry_run": not apply, "moves": []}

    plan = dict(plan_res["plan"])
    _cfg_rel, cfg_data, _ver = _read_repo_config_spi(root, viewer=eff_viewer)
    storage_mounts = (
        cfg_data.get("storage", {}).get("mounts", {})
        if isinstance(cfg_data.get("storage"), Mapping) and isinstance(cfg_data.get("storage", {}).get("mounts"), Mapping)
        else {}
    )
    profiles = discover_epics_profile(root, viewer=eff_viewer)
    profile_map = {str(p["epic_id"]): p for p in profiles}

    moves: list[dict[str, str]] = []
    for a in plan.get("assignments") or []:
        dst_pod = str(a["pod_id"])
        for eid in a.get("epics") or []:
            cur = str((profile_map.get(eid) or {}).get("current_mount") or cns_storage.DEFAULT_MOUNT)
            if cur != dst_pod:
                if dst_pod != cns_storage.DEFAULT_MOUNT and dst_pod not in storage_mounts:
                    continue
                moves.append({"epic_id": eid, "from_mount": cur, "to_pod": dst_pod})

    if not apply:
        return {
            "ok": True,
            "applied": False,
            "dry_run": True,
            "decision": evaluate_pod_lifecycle_gate(True, True, True, True, True, True, True, True),
            "plan": plan,
            "moves": moves,
        }

    registry = cns_storage.StoreRegistry.for_repo(root)
    for mv in moves:
        chk = cns_storage_relocate.relocate_mount(
            root,
            mv["epic_id"],
            to_mount=mv["to_pod"],
            from_mount=mv["from_mount"],
            dry_run=True,
            registry=registry,
            viewer=eff_viewer,
        )
        if not chk.ok:
            return {
                "ok": False,
                "applied": False,
                "dry_run": False,
                "decision": chk.decision,
                "error": chk.decision,
                "message": chk.reason,
                "blocked_epic": mv["epic_id"],
            }

    completed: list[dict[str, Any]] = []
    for mv in moves:
        res = cns_storage_relocate.relocate_mount(
            root,
            mv["epic_id"],
            to_mount=mv["to_pod"],
            from_mount=mv["from_mount"],
            dry_run=False,
            archive_source=False,
            viewer=eff_viewer,
        )
        cns_storage.clear_lazy_storage_config_cache()
        if not res.ok:
            return {
                "ok": False,
                "applied": True,
                "dry_run": False,
                "decision": res.decision,
                "error": res.decision,
                "message": res.reason,
                "moves_completed": completed,
            }
        completed.append(
            {
                "epic_id": mv["epic_id"],
                "from_mount": mv["from_mount"],
                "to_pod": mv["to_pod"],
                "verified_count": res.verified_count,
                "manifest_sha256": res.target_manifest_sha256,
            }
        )

    return {
        "ok": True,
        "applied": True,
        "dry_run": False,
        "decision": evaluate_pod_lifecycle_gate(True, True, True, True, True, True, True, True),
        "moves_completed": completed,
        "doctor": doctor_pods(root, viewer=eff_viewer),
    }


def register_cli_subparsers(
    sub: argparse._SubParsersAction[Any],
    common: argparse.ArgumentParser | None = None,
) -> argparse.ArgumentParser:
    """Register ``cns pod`` subcommand tree (wired lazily in ``epic.py``)."""
    parents = [common] if common is not None else []
    pod_p = sub.add_parser(
        "pod",
        parents=parents,
        help="Hyperscale pod topology planner, auto-provisioner, doctor, drain, and rebalance",
    )
    pod_sub = pod_p.add_subparsers(dest="pod_cmd", required=True)

    p_plan = pod_sub.add_parser("plan", parents=parents, help="plan tier and balanced epic-to-pod partition")
    p_plan.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p_plan.add_argument("--agents", type=int, default=None, help="target concurrent agent count")
    p_plan.add_argument("--pods", type=int, default=None, help="explicit pod count override")
    p_plan.add_argument("--max-agents-per-pod", type=int, default=DEFAULT_MAX_AGENTS_PER_POD, help="pod sizing target")
    p_plan.add_argument("--strategy", default=DEFAULT_STRATEGY, help="partition strategy (balanced, owns_paths, epic, round_robin)")
    p_plan.add_argument("--mirror-root", default=None, help="bare mirror root directory")
    p_plan.add_argument("--json", dest="as_json", action="store_true", default=False)

    p_boot = pod_sub.add_parser("bootstrap", parents=parents, help="provision pod mirrors, mounts, and epic bindings (dry-run by default)")
    p_boot.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p_boot.add_argument("--agents", type=int, default=None, help="target concurrent agent count")
    p_boot.add_argument("--pods", type=int, default=None, help="explicit pod count override")
    p_boot.add_argument("--max-agents-per-pod", type=int, default=DEFAULT_MAX_AGENTS_PER_POD)
    p_boot.add_argument("--strategy", default=DEFAULT_STRATEGY)
    p_boot.add_argument("--mirror-root", default=None)
    p_boot.add_argument("--no-relocate", action="store_true", default=False, help="skip relocating existing epics")
    mode_grp = p_boot.add_mutually_exclusive_group()
    mode_grp.add_argument("--dry-run", action="store_true", default=False, help="preview plan without mutating (default)")
    mode_grp.add_argument("--apply", action="store_true", default=False, help="apply mirror creation, config updates, and relocations")
    p_boot.add_argument("--json", dest="as_json", action="store_true", default=False)

    p_doc = pod_sub.add_parser("doctor", parents=parents, help="check pod mirror health, mount uniqueness, and privacy pin")
    p_doc.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p_doc.add_argument("--json", dest="as_json", action="store_true", default=False)

    p_drain = pod_sub.add_parser("drain", parents=parents, help="non-destructively drain epics off a pod (use --to-pod default to collapse/undo)")
    p_drain.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p_drain.add_argument("pod_id", help="source pod mount_id to drain")
    p_drain.add_argument("--to-pod", default="default", help="destination pod_id or 'default' to collapse back to git_plain")
    p_drain.add_argument("--archive-source", action="store_true", default=False)
    d_mode = p_drain.add_mutually_exclusive_group()
    d_mode.add_argument("--dry-run", action="store_true", default=False)
    d_mode.add_argument("--apply", action="store_true", default=False)
    p_drain.add_argument("--json", dest="as_json", action="store_true", default=False)

    p_reb = pod_sub.add_parser("rebalance", parents=parents, help="recompute balanced partition and relocate drifted epics")
    p_reb.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p_reb.add_argument("--agents", type=int, default=None)
    p_reb.add_argument("--pods", type=int, default=None)
    p_reb.add_argument("--max-agents-per-pod", type=int, default=DEFAULT_MAX_AGENTS_PER_POD)
    p_reb.add_argument("--strategy", default=DEFAULT_STRATEGY)
    r_mode = p_reb.add_mutually_exclusive_group()
    r_mode.add_argument("--dry-run", action="store_true", default=False)
    r_mode.add_argument("--apply", action="store_true", default=False)
    p_reb.add_argument("--json", dest="as_json", action="store_true", default=False)

    p_ckpt = pod_sub.add_parser(
        "checkpoint",
        parents=parents,
        help="stream PRIV-06-gated incremental pod checkpoint (or SIGTERM eviction flush) to shared carrier",
    )
    p_ckpt.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p_ckpt.add_argument("pod_id", help="pod_id to checkpoint")
    p_ckpt.add_argument("--carrier", dest="carrier_path", type=Path, default=None, help="shared bare Git carrier mirror path")
    p_ckpt.add_argument("--scope", dest="scope_id", default="public", help="PRIV-06 checkpoint scope (default: public)")
    p_ckpt.add_argument("--pod-epoch", dest="pod_epoch", type=int, default=None, help="explicit writer pod_epoch to validate")
    p_ckpt.add_argument("--evict", action="store_true", default=False, help="immediate SIGTERM preemption flush + signed SIGTERM_EVICTED beacon")
    p_ckpt.add_argument("--bundle-out", dest="bundle_out", type=Path, default=None, help="optional portable deterministic tar.gz+SHA256 backup path")
    p_ckpt.add_argument("--cipher", dest="bundle_cipher", default="none", help="optional cns_replica bundle cipher (none, stdlib-aead, age)")
    p_ckpt.add_argument("--public-remote", dest="is_public_remote", action="store_true", default=False, help="enforce public-remote PRIV-06 posture checks")
    p_ckpt.add_argument("--json", dest="as_json", action="store_true", default=False)

    p_rec = pod_sub.add_parser(
        "recover",
        parents=parents,
        help="4-phase zero-loss pod failover: fence pod_epoch, hydrate carrier checkpoint, reap orphan leases, rebind 1:1 & hot-resume",
    )
    p_rec.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p_rec.add_argument("pod_id", help="evicted, frozen, or disk-wiped pod_id to recover")
    p_rec.add_argument("--to-pod", required=True, help="healthy survivor/replacement pod_id (or 'default')")
    p_rec.add_argument("--carrier", dest="carrier_path", type=Path, default=None, help="shared bare Git carrier mirror path")
    p_rec.add_argument("--scope", dest="scope_id", default="public", help="PRIV-06 checkpoint scope (default: public)")
    p_rec.add_argument("--from-bundle", dest="from_bundle", type=Path, default=None, help="restore from portable --bundle-out archive")
    rec_mode = p_rec.add_mutually_exclusive_group()
    rec_mode.add_argument("--dry-run", action="store_true", default=False)
    rec_mode.add_argument("--apply", action="store_true", default=False)
    p_rec.add_argument("--json", dest="as_json", action="store_true", default=False)

    return pod_p


def _resolve_pod_carrier_path(
    root: Path,
    cfg: Mapping[str, Any],
    pod_id: str,
    carrier_override: Path | str | None = None,
) -> Path:
    if carrier_override is not None and str(carrier_override).strip():
        cand = Path(carrier_override).expanduser()
        return cand.resolve() if cand.is_absolute() else (root / cand).resolve()
    cfg_pods = _configured_pods_map(cfg)
    spec = cfg_pods.get(pod_id) or {}
    if str(spec.get("mirror_path") or "").strip():
        mp, _rel = _resolve_confined_repo_subdir(root, str(spec["mirror_path"]).strip(), label=f"mirror_path({pod_id})")
        return mp
    mirror_root_abs, _mrel = _default_mirror_root(root, cfg, None)
    return (mirror_root_abs / f"{pod_id}.git").resolve()


def _pod_trust_profile(cfg: Mapping[str, Any], pod_id: str) -> dict[str, Any]:
    """Return external participant trust & ``allowed_scopes`` quarantine profile for ``pod_id``."""
    cfg_pods = _configured_pods_map(cfg)
    spec = cfg_pods.get(pod_id) or {}
    trust_tier = str(spec.get("trust_tier") or "trusted").strip().lower()
    untrusted = bool(
        spec.get("untrusted_participant")
        or spec.get("external_participant")
        or trust_tier in ("external_participant", "untrusted_cloud_worker", "untrusted", "external")
    )
    raw_allowed = spec.get("allowed_scopes")
    if isinstance(raw_allowed, (list, tuple, set)):
        parsed_scopes = [
            cns_storage.normalize_scope_id(str(s))
            for s in raw_allowed
            if str(s).strip() and cns_storage.is_valid_scope_id(str(s).strip())
        ]
    else:
        parsed_scopes = [cns_storage.SCOPE_PUBLIC] if untrusted else [
            cns_storage.SCOPE_PUBLIC,
            cns_storage.SCOPE_REPO_PRIVATE,
            cns_storage.SCOPE_LOCAL_PRIVATE,
        ]
    if untrusted:
        # Untrusted external participant pods can NEVER hold local_private clearance (PRIV-06).
        parsed_scopes = [s for s in parsed_scopes if s != cns_storage.SCOPE_LOCAL_PRIVATE] or [
            cns_storage.SCOPE_PUBLIC
        ]
    return {
        "pod_id": pod_id,
        "untrusted": untrusted,
        "trust_tier": "external_participant" if untrusted else trust_tier,
        "allowed_scopes": sorted(set(parsed_scopes)),
        "fence_tag": UNTRUSTED_CLOUD_WORKER_TAG if untrusted else None,
        "promote_requires_deterministic_verify": untrusted,
    }


def _import_cns_topology() -> Any:
    try:
        if __package__:
            from . import cns_topology as _topo_mod
        else:  # pragma: no cover
            import cns_topology as _topo_mod  # type: ignore[import-not-found,no-redef]
        return _topo_mod
    except ImportError:  # pragma: no cover
        return None


def _max_scope_for_pod_profile(profile: Mapping[str, Any]) -> str:
    allowed = [str(s).strip().lower() for s in (profile.get("allowed_scopes") or ()) if str(s).strip()]
    if not allowed:
        return cns_storage.SCOPE_PUBLIC
    if cns_storage.SCOPE_LOCAL_PRIVATE in allowed and not profile.get("untrusted"):
        return cns_storage.SCOPE_LOCAL_PRIVATE
    if cns_storage.SCOPE_REPO_PRIVATE in allowed:
        return cns_storage.SCOPE_REPO_PRIVATE
    return cns_storage.SCOPE_PUBLIC


def check_pod_topology_scope_edge(
    cfg_data: Mapping[str, Any],
    *,
    src_scope: str | None,
    dst_pod: str,
    edge_channel: str | None = None,
    topology: Any = None,
) -> tuple[bool, str]:
    """Enforce PRIV-06 scope monotonicity on messages crossing a topology edge into ``dst_pod``.

    Untrusted / ``cloud_worker`` / external participant pods NEVER receive
    ``local_private`` messages through any topology edge.
    """
    topo_mod = _import_cns_topology()
    dst_trust = _pod_trust_profile(cfg_data, dst_pod)
    norm_src = cns_storage.normalize_scope_id(str(src_scope or cns_storage.SCOPE_LOCAL_PRIVATE))
    if dst_trust["untrusted"] and norm_src == cns_storage.SCOPE_LOCAL_PRIVATE:
        return (
            False,
            f"PRIV-06 forbids routing local_private data to untrusted/cloud_worker pod {dst_pod!r}.",
        )
    if dst_trust["untrusted"] and norm_src not in dst_trust["allowed_scopes"]:
        return (
            False,
            f"Untrusted pod {dst_pod!r} cannot receive scope {norm_src!r} "
            f"(allowed_scopes={dst_trust['allowed_scopes']}).",
        )
    dst_max_scope = _max_scope_for_pod_profile(dst_trust)
    if topo_mod is not None:
        if not topo_mod.check_scope_monotonic(norm_src, dst_max_scope):
            return (
                False,
                f"PRIV-06 forbids widening scope {norm_src!r} onto pod {dst_pod!r} (max_scope={dst_max_scope!r}).",
            )
        if edge_channel and topology is not None:
            ch_spec = topology.channels.get(str(edge_channel).strip())
            if ch_spec is not None and not topo_mod.check_scope_monotonic(norm_src, ch_spec.max_scope):
                return (
                    False,
                    f"PRIV-06 forbids routing scope {norm_src!r} across topology channel "
                    f"{edge_channel!r} (max_scope={ch_spec.max_scope!r}).",
                )
    else:
        lattice = cns_storage.ScopeLattice()
        if norm_src != dst_max_scope and not lattice.leq(norm_src, dst_max_scope):
            return (
                False,
                f"PRIV-06 forbids widening scope {norm_src!r} onto pod {dst_pod!r} (max_scope={dst_max_scope!r}).",
            )
    return True, "ok"


def _msg_has_private_epic_or_path(repo_root: Path | str, msg: Mapping[str, Any]) -> bool:
    """Return True when ``msg`` references a private storage path or private epic root."""
    root = Path(repo_root).expanduser().resolve()
    priv_prefixes = (
        "internal/private/",
        "internal/founder-private/",
        ".cns-local/",
        ".eos-local/",
    )

    def _is_priv_rel(raw_p: Any) -> bool:
        s = str(raw_p or "").strip().replace("\\", "/").lstrip("./").lower()
        if not s:
            return False
        if s.startswith((".cns-local/pods/", ".eos-local/pods/")):
            return False
        if any(s == pref.rstrip("/") or s.startswith(pref) for pref in priv_prefixes):
            return True
        try:
            cand = (root / str(raw_p).strip()).resolve()
            if cand.is_relative_to(root):
                if cns_config._is_private_epic_root(cand, repo_root=root):
                    return True
                if cand.parent != root and cns_config._is_private_epic_root(cand.parent, repo_root=root):
                    return True
        except OSError:
            return True
        return False

    raw_paths = msg.get("paths")
    if isinstance(raw_paths, (list, tuple)):
        for p in raw_paths:
            if _is_priv_rel(p):
                return True
    raw_epic = str(msg.get("epic") or "").strip()
    if raw_epic:
        if _is_priv_rel(raw_epic):
            return True
        ep_name = Path(raw_epic.replace("\\", "/")).name
        for base in (root / "internal" / "private", root / "internal" / "founder-private", root / ".cns-local", root / "specs"):
            cand_ep = base / ep_name
            if cand_ep.is_dir() and cns_config._is_private_epic_root(cand_ep, repo_root=root):
                return True
    return False


def filter_messages_for_pod(
    repo_root: Path | str,
    cfg_data: Mapping[str, Any],
    dst_pod: str,
    messages: Sequence[Mapping[str, Any]],
    *,
    edge_channel: str | None = None,
    topology: Any = None,
) -> list[dict[str, Any]]:
    """Filter board/topology messages so ``dst_pod`` only receives scope-monotonic entries."""
    eff_topo = topology
    if eff_topo is None:
        topo_mod = _import_cns_topology()
        if topo_mod is not None:
            try:
                eff_topo = topo_mod.load_topology(repo_root, cfg_data=cfg_data)
            except Exception:  # noqa: BLE001
                eff_topo = None
    dst_trust = _pod_trust_profile(cfg_data, dst_pod)
    has_local_private_clearance = (
        not bool(dst_trust.get("untrusted"))
        and cns_storage.SCOPE_LOCAL_PRIVATE in (dst_trust.get("allowed_scopes") or ())
    )
    candidates: list[dict[str, Any]] = [dict(m) for m in messages]
    if not has_local_private_clearance and candidates:
        try:
            if __package__:
                from . import streams as _streams_mod
            else:
                import streams as _streams_mod  # type: ignore[import-not-found,no-redef]
            pod_viewer = cns_storage.ViewerContext.public_only(viewer_id=dst_pod)
            candidates = _streams_mod.filter_board_records_for_private(
                repo_root,
                candidates,
                viewer=pod_viewer,
            )
        except Exception:  # noqa: BLE001
            # Fail closed on private-stream resolution errors for uncleared pods.
            candidates = [m for m in candidates if not _msg_has_private_epic_or_path(repo_root, m)]
        candidates = [m for m in candidates if not _msg_has_private_epic_or_path(repo_root, m)]

    kept: list[dict[str, Any]] = []
    for msg in candidates:
        raw_scope = msg.get("scope_id")
        if raw_scope is None or not str(raw_scope).strip():
            msg_scope = cns_storage.SCOPE_LOCAL_PRIVATE if bool(msg.get("private")) else cns_storage.SCOPE_PUBLIC
        else:
            msg_scope = str(raw_scope).strip()
        ch = edge_channel if edge_channel is not None else (str(msg.get("channel") or "").strip() or None)
        ok, _err = check_pod_topology_scope_edge(
            cfg_data,
            src_scope=msg_scope,
            dst_pod=dst_pod,
            edge_channel=ch,
            topology=eff_topo,
        )
        if ok:
            kept.append(dict(msg))
    return kept


def _fence_untrusted_cloud_worker(text: str, *, pod_id: str, pod_epoch: int) -> str:
    clean = str(text or "")
    clean = _UNTRUSTED_CLOSE_TAG_RE.sub("<\\/untrusted_cloud_worker>", clean)
    clean = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", clean).strip()
    return (
        f'<untrusted_cloud_worker pod_id="{pod_id}" pod_epoch="{pod_epoch}">'
        f"{clean}"
        f"</untrusted_cloud_worker>"
    )


def pod_checkpoint(
    repo_root: Path | str,
    pod_id: str,
    *,
    carrier_path: Path | str | None = None,
    scope_id: str = "public",
    pod_epoch: int | None = None,
    evict: bool = False,
    live_worktrees: Sequence[Path | str] | None = None,
    active_goals: Sequence[str] | None = None,
    epic_ids: Sequence[str] | None = None,
    inflight_steps: Sequence[Mapping[str, Any]] | None = None,
    bundle_out: Path | str | None = None,
    bundle_cipher: str = "none",
    bundle_passphrase: str | bytes | None = None,
    signing_secret: str | bytes | None = None,
    is_public_remote: bool = False,
    now_ts: float | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Stream an incremental PRIV-06-gated checkpoint (or immediate ``SIGTERM`` eviction flush) for ``pod_id``."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _admin_viewer()
    pin_ok, pin_msg = _check_privacy_pin_or_deny(root)
    if not pin_ok:
        return {
            "ok": False,
            "decision": "deny_policy_pin_tampered",
            "error": "deny_policy_pin_tampered",
            "message": pin_msg,
        }

    safe_pod = _validate_pod_id(pod_id)
    _cfg_rel, cfg_data, _cfg_ver = _read_repo_config_spi(root, viewer=eff_viewer)
    carrier = _resolve_pod_carrier_path(root, cfg_data, safe_pod, carrier_path)
    if not cns_multipod._is_git_dir_or_repo(carrier) and _repo_has_git_head(root):
        cns_multipod.init_pod_mirror(carrier, root, prefer_reftable=True)

    if evict:
        return cns_multipod.flush_pod_checkpoint_on_eviction(
            root,
            pod_id=safe_pod,
            carrier_path=carrier,
            scope_id=scope_id,
            pod_epoch=pod_epoch,
            live_worktrees=live_worktrees,
            active_goals=active_goals,
            epic_ids=epic_ids,
            inflight_steps=inflight_steps,
            bundle_out=bundle_out,
            bundle_cipher=bundle_cipher,
            bundle_passphrase=bundle_passphrase,
            signing_secret=signing_secret,
            is_public_remote=is_public_remote,
            now_ts=now_ts,
        )
    return cns_multipod.push_pod_checkpoint(
        root,
        pod_id=safe_pod,
        carrier_path=carrier,
        scope_id=scope_id,
        pod_epoch=pod_epoch,
        live_worktrees=live_worktrees,
        active_goals=active_goals,
        epic_ids=epic_ids,
        inflight_steps=inflight_steps,
        bundle_out=bundle_out,
        bundle_cipher=bundle_cipher,
        bundle_passphrase=bundle_passphrase,
        is_public_remote=is_public_remote,
    )


def _check_target_pod_healthy(
    root: Path,
    cfg_data: Mapping[str, Any],
    dst_pod: str,
    fleet_by_pod: Mapping[str, Mapping[str, Any]],
) -> tuple[bool, str]:
    if dst_pod == cns_storage.DEFAULT_MOUNT:
        return True, ""
    storage_mounts = (
        cfg_data.get("storage", {}).get("mounts", {})
        if isinstance(cfg_data.get("storage"), Mapping)
        and isinstance(cfg_data.get("storage", {}).get("mounts"), Mapping)
        else {}
    )
    cfg_pods = _configured_pods_map(cfg_data)
    if dst_pod not in storage_mounts and dst_pod not in cfg_pods:
        return False, f"Target pod {dst_pod!r} is not configured in storage.mounts or pods.pods."

    f_rec = fleet_by_pod.get(dst_pod) or {}
    f_status = str(f_rec.get("liveness_state") or f_rec.get("status") or "healthy").strip().lower()
    if f_status in ("dead_fenced", "offline", "killed", "evicting", "suspect"):
        return False, f"Target pod {dst_pod!r} is not healthy (status={f_status!r})."

    spec = cfg_pods.get(dst_pod) or {}
    mspec = storage_mounts.get(dst_pod) if isinstance(storage_mounts.get(dst_pod), Mapping) else {}
    mirror_str = str(spec.get("mirror_path") or "").strip()
    if mirror_str:
        try:
            mp, _ = _resolve_confined_repo_subdir(root, mirror_str, label=f"mirror_path({dst_pod})")
        except ValueError as exc:
            return False, str(exc)
        if not mp.is_dir() or not bool(cns_multipod.check_mirror_health(mp).get("healthy")):
            return False, f"Target pod {dst_pod!r} bare mirror is missing or unhealthy."

    mount_str = str(spec.get("mount_path") or mspec.get("path") or "").strip()
    if mount_str:
        try:
            m_abs, _ = _resolve_confined_repo_subdir(root, mount_str, label=f"mount_path({dst_pod})")
        except ValueError as exc:
            return False, str(exc)
        if not m_abs.is_dir():
            return False, f"Target pod {dst_pod!r} mount directory is missing."
    return True, ""


def pod_recover(
    repo_root: Path | str,
    pod_id: str,
    *,
    to_pod: str,
    carrier_path: Path | str | None = None,
    scope_id: str = "public",
    from_bundle: Path | str | None = None,
    bundle_passphrase: str | bytes | None = None,
    expected_bundle_sha256: str | None = None,
    signing_secret: str | bytes | None = None,
    now_ts: float | None = None,
    apply: bool = False,
    destructive_cleanup: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Execute 4-phase zero-loss pod failover gated by 512-state ``evaluate_pod_checkpoint_failover_gate`` (#112).

    Phases (when ``apply=True``):
      0. Atomically bump monotonic ``pod_epoch (E -> E + 1)`` via CAS on the shared carrier.
      1. Hydrate verified carrier checkpoint artifacts, ``depth 2..12`` ``cortex_subtasks``,
         Shared Cortex deltas, and ``refs/cns/live/*`` step commits even after total local disk wipe.
      2. Reap ``epoch_E``-bound orphan TTL/mutex leases on the carrier.
      3. Atomically rebind orphaned epics ``1:1`` onto ``to_pod`` (preserving #107 single-mount uniqueness).
      4. Emit hot-step resume descriptors (``step-k`` OIDs), log half-finished steps to Negative Memory,
         and keep untrusted external participant pods quarantined under ``<untrusted_cloud_worker>`` + ``allowed_scopes``.
    """
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _admin_viewer()
    eff_now = float(now_ts) if now_ts is not None else time.time()

    # Invariant 1: Human privacy pin valid
    pin_ok, pin_msg = _check_privacy_pin_or_deny(root)
    if not pin_ok:
        verdict = evaluate_pod_checkpoint_failover_gate(False, True, True, True, True, True, True, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": verdict,
            "message": pin_msg,
        }

    # Invariant 9: Zero autonomous deletions
    if destructive_cleanup:
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, True, True, True, True, False)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": verdict,
            "message": "Autonomous destructive cleanup of dead pod directories or mirrors is forbidden.",
        }

    try:
        src_pod = _validate_pod_id(pod_id)
        dst_pod = _validate_pod_id(to_pod)
    except ValueError as exc:
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, True, False, True, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": verdict,
            "message": str(exc),
        }

    if src_pod == dst_pod or src_pod == cns_storage.DEFAULT_MOUNT:
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, True, False, True, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": verdict,
            "message": f"Cannot fail over {src_pod!r} onto {dst_pod!r}.",
        }

    cfg_rel, cfg_data, _cfg_ver = _read_repo_config_spi(root, viewer=eff_viewer)
    carrier = _resolve_pod_carrier_path(root, cfg_data, src_pod, carrier_path)

    fleet_by_pod: dict[str, dict[str, Any]] = {}
    try:
        fleet_doc = cns_multipod.list_fleet_pods(root, viewer=_admin_viewer())
        for p_item in fleet_doc.get("pods") or ():
            if isinstance(p_item, Mapping) and p_item.get("pod_id"):
                fleet_by_pod[str(p_item["pod_id"])] = dict(p_item)
    except Exception:  # noqa: BLE001
        pass

    # Invariant 2: TTL + skew_grace elapsed OR signed SIGTERM_EVICTED beacon OR already dead_fenced
    failover_cfg = cns_multipod.load_pod_failover_config(root, cfg=cfg_data, pod_id=src_pod)
    beacon = (
        cns_multipod.read_pod_eviction_beacon(
            src_pod,
            carrier_path=carrier,
            repo_root=root,
            signing_secret=signing_secret,
        )
        if cns_multipod._is_git_dir_or_repo(carrier)
        else None
    )
    beacon_verified = bool(beacon and beacon.get("verified"))
    epoch_state = cns_multipod.inspect_pod_epoch_state(
        src_pod,
        carrier_path=carrier,
        repo_root=root,
    )
    src_fleet_rec = dict(fleet_by_pod.get(src_pod) or {})
    if epoch_state.get("liveness_state") == "dead_fenced":
        src_fleet_rec["liveness_state"] = "dead_fenced"
    liveness = cns_multipod.evaluate_pod_liveness(
        src_fleet_rec if src_fleet_rec else {"last_heartbeat_epoch": 0.0},
        now_ts=eff_now,
        failover_cfg=failover_cfg,
        eviction_beacon_verified=beacon_verified,
    )
    ttl_or_evicted_ok = bool(liveness["ttl_and_skew_grace_elapsed_or_evicted"])
    if not ttl_or_evicted_ok:
        verdict = evaluate_pod_checkpoint_failover_gate(True, False, True, True, True, True, True, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": verdict,
            "liveness": liveness,
            "message": (
                f"Pod {src_pod!r} is still live within TTL + {failover_cfg['skew_grace_seconds']}s skew grace "
                f"(elapsed={liveness['elapsed_s']}s < {liveness['fence_deadline_s']}s, state={liveness['liveness_state']!r})."
            ),
        }

    # Invariant 4: Carrier checkpoint verified (SHA-256 manifest, subtasks, Cortex deltas, artifacts & step OIDs)
    ckpt_res = cns_multipod.read_and_verify_pod_checkpoint(
        pod_id=src_pod,
        carrier_path=carrier,
        scope_id=scope_id,
        from_bundle=from_bundle,
        bundle_passphrase=bundle_passphrase,
        expected_bundle_sha256=expected_bundle_sha256,
    )
    if not ckpt_res.get("verified"):
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, False, True, True, True, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": verdict,
            "message": str(ckpt_res.get("error") or "Carrier checkpoint missing or SHA-256 verification failed."),
        }

    manifest = dict(ckpt_res["manifest"])
    ckpt_scope = cns_storage.normalize_scope_id(str(manifest.get("scope_id") or scope_id))

    # Invariant 6: Target survivor/replacement pod healthy
    target_ok, target_err = _check_target_pod_healthy(root, cfg_data, dst_pod, fleet_by_pod)
    if not target_ok:
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, True, False, True, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": verdict,
            "message": target_err,
        }

    # Invariant 5: PRIV-06 scope & `<untrusted_cloud_worker>` allowed_scopes clearance
    src_trust = _pod_trust_profile(cfg_data, src_pod)
    dst_trust = _pod_trust_profile(cfg_data, dst_pod)
    storage_mounts = (
        cfg_data.get("storage", {}).get("mounts", {})
        if isinstance(cfg_data.get("storage"), Mapping)
        and isinstance(cfg_data.get("storage", {}).get("mounts"), Mapping)
        else {}
    )
    repo_default_scope = _repo_default_scope(root)[0]
    dst_mspec = storage_mounts.get(dst_pod) if isinstance(storage_mounts.get(dst_pod), Mapping) else {}
    dst_mount_scope = cns_storage.normalize_scope_id(
        str(dst_mspec.get("default_scope") or repo_default_scope)
    )
    lattice = cns_storage.ScopeLattice()

    scope_ok = bool(eff_viewer.can_see(ckpt_scope))
    scope_err = ""
    if not scope_ok:
        scope_err = f"Viewer {eff_viewer.viewer_id!r} lacks clearance for checkpoint scope {ckpt_scope!r}."
    else:
        edge_ok, edge_err = check_pod_topology_scope_edge(cfg_data, src_scope=ckpt_scope, dst_pod=dst_pod)
        if not edge_ok:
            scope_ok = False
            scope_err = edge_err
    if scope_ok and ckpt_scope != dst_mount_scope and not lattice.leq(ckpt_scope, dst_mount_scope):
        # Never widen a stricter checkpoint scope (e.g. local_private / repo_private) onto a more public mount!
        scope_ok = False
        scope_err = (
            f"PRIV-06 forbids widening checkpoint scope {ckpt_scope!r} onto target mount {dst_pod!r} "
            f"with default_scope={dst_mount_scope!r}."
        )
    if scope_ok:
        for art in ckpt_res.get("artifacts") or ():
            art_sc = cns_storage.normalize_scope_id(str(art.get("scope_id") or ckpt_scope))
            if not eff_viewer.can_see(art_sc) or (
                dst_trust["untrusted"] and art_sc not in dst_trust["allowed_scopes"]
            ) or (art_sc != dst_mount_scope and not lattice.leq(art_sc, dst_mount_scope)):
                scope_ok = False
                scope_err = f"PRIV-06 scope mismatch on artifact {art.get('logical_key')!r} ({art_sc!r})."
                break

    if not scope_ok:
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, False, True, True, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": verdict,
            "message": scope_err,
        }

    # Invariant 7: Single-mount rebind uniqueness (#107 parity)
    bindings, existing_splits = _epic_mount_bindings(cfg_data)
    src_mspec = storage_mounts.get(src_pod) if isinstance(storage_mounts.get(src_pod), Mapping) else {}
    bound_epics = [str(e).strip() for e in (src_mspec.get("epics") or ()) if str(e).strip()]
    ckpt_epics = sorted({str(a["epic_id"]) for a in (ckpt_res.get("artifacts") or ()) if a.get("epic_id")})
    epics_to_recover = sorted(set(bound_epics) | set(ckpt_epics))

    other_mount_conflict = [
        eid
        for eid in epics_to_recover
        for mid in bindings.get(eid, ())
        if mid not in (src_pod, dst_pod)
    ]
    if existing_splits or other_mount_conflict:
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, True, True, False, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": not apply,
            "decision": verdict,
            "error": verdict,
            "message": (
                f"Single-mount uniqueness violation (#107): split/conflicting epic bindings "
                f"{sorted(set(existing_splits) | set(other_mount_conflict))}."
            ),
        }

    if not apply:
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, True, True, True, True, True)
        return {
            "ok": True,
            "applied": False,
            "dry_run": True,
            "decision": verdict,
            "source_pod": src_pod,
            "target_pod": dst_pod,
            "epics_to_recover": epics_to_recover,
            "checkpoint_seq": int(manifest.get("checkpoint_seq") or 0),
            "manifest_sha256": str(manifest.get("manifest_sha256") or ""),
            "live_steps_count": len(ckpt_res.get("live_steps") or []),
            "subtasks_count": len(ckpt_res.get("subtasks") or []),
            "liveness": liveness,
        }

    # -----------------------------------------------------------------------
    # Step 0 — Atomic Monotonic `pod_epoch` CAS Fencing (`E -> E + 1`)
    # -----------------------------------------------------------------------
    if epoch_state.get("liveness_state") == "dead_fenced" and int(epoch_state.get("fenced_epoch") or 0) >= 1:
        fenced_epoch = int(epoch_state["fenced_epoch"])
        new_pod_epoch = int(epoch_state["pod_epoch"])
        fence_receipt: dict[str, Any] = {
            "ok": True,
            "pod_id": src_pod,
            "fenced_epoch": fenced_epoch,
            "new_pod_epoch": new_pod_epoch,
            "already_fenced": True,
        }
    else:
        fence_reason = "sigterm_evicted_beacon" if beacon_verified else "ttl_and_skew_grace_elapsed"
        fence_receipt = cns_multipod.fence_pod_epoch(
            root,
            pod_id=src_pod,
            carrier_path=carrier,
            reason=fence_reason,
            actor="cns-pod-recover",
            eviction_beacon=beacon if beacon_verified else None,
            liveness_state="dead_fenced",
        )
        if not fence_receipt.get("ok"):
            verdict = evaluate_pod_checkpoint_failover_gate(True, True, False, True, True, True, True, True, True)
            return {
                "ok": False,
                "applied": False,
                "dry_run": False,
                "decision": verdict,
                "error": verdict,
                "message": str(fence_receipt.get("reason") or "Failed atomic pod_epoch CAS fencing."),
            }
        fenced_epoch = int(fence_receipt["fenced_epoch"])
        new_pod_epoch = int(fence_receipt["new_pod_epoch"])

    # -----------------------------------------------------------------------
    # Phase 1 — Hydrate Carrier Checkpoint + `cortex_subtasks` + Cortex Deltas
    #           (Works even after 100% local mount & SQLite disk wipe!)
    # -----------------------------------------------------------------------
    registry = cns_storage.StoreRegistry.for_repo(root)
    dst_store = registry.get_provider(dst_pod)
    dst_caps = dst_store.capabilities()
    hydrated_artifacts: list[dict[str, Any]] = []

    for art in ckpt_res.get("artifacts") or ():
        lkey = str(art["logical_key"])
        raw_b = bytes(art["raw_bytes"])
        art_sc = cns_storage.normalize_scope_id(str(art.get("scope_id") or ckpt_scope))
        target_ref = cns_storage.ObjRef(
            backend=dst_caps.backend_id,
            mount=dst_pod,
            logical_key=lkey,
        )
        dst_store.write_cas(
            target_ref,
            raw_b,
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=art_sc,
        )
        read_back = dst_store.read(target_ref, viewer=eff_viewer)
        if not isinstance(read_back, cns_storage.Readable) or (
            hashlib.sha256(read_back.as_bytes()).hexdigest() != str(art["sha256"])
        ):
            verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, False, True, True, True, True, True)
            return {
                "ok": False,
                "applied": False,
                "dry_run": False,
                "decision": verdict,
                "error": verdict,
                "message": f"Post-hydration SHA-256 parity mismatch on {lkey!r}.",
            }
        hydrated_artifacts.append(
            {
                "epic_id": art.get("epic_id"),
                "logical_key": lkey,
                "sha256": art["sha256"],
                "size_bytes": len(raw_b),
            }
        )

    subtask_hydration = cns_multipod.hydrate_cortex_subtasks_from_checkpoint(
        root,
        ckpt_res.get("subtasks") or [],
        allowed_scope=ckpt_scope,
        cfg=cfg_data,
    )

    existing_fact_ids = {
        str(f.get("fact_id") or "")
        for f in (cns_cortex.list_cortex_facts(root, viewer=eff_viewer, limit=1000).get("facts") or ())
        if isinstance(f, Mapping)
    }
    hydrated_facts_count = 0
    for frec in ckpt_res.get("cortex_facts") or ():
        if not isinstance(frec, Mapping):
            continue
        fid = str(frec.get("fact_id") or "")
        if fid and fid in existing_fact_ids:
            continue
        ftype = str(frec.get("fact_type") or "").strip().upper()
        tkey = str(frec.get("target_key") or "").strip()
        if ftype not in cns_cortex.VALID_FACT_TYPES or not tkey:
            continue
        f_sc = cns_storage.normalize_scope_id(str(frec.get("scope_id") or ckpt_scope))
        rcpt_sha = str(frec.get("verify_receipt_sha") or "").strip()
        if rcpt_sha and cns_multipod._is_git_dir_or_repo(carrier):
            sha_hex = cns_cortex._normalize_sha256_hex(rcpt_sha)
            if sha_hex:
                r_ref = f"refs/cns/cortex-receipts/{cns_multipod._scope_hash_16(f_sc)}/{sha_hex}"
                show_r = cns_multipod._run_git_bytes(carrier, ["show", r_ref])
                if show_r.returncode == 0 and show_r.stdout:
                    cns_cortex.cache_verified_cortex_receipt_bytes(root, show_r.stdout, sha_hex, scope_id=f_sc)
        try:
            cns_cortex.publish_fact(
                root,
                fact_type=ftype,
                target_key=tkey,
                payload=dict(frec.get("payload") or {}) if isinstance(frec.get("payload"), Mapping) else {},
                scope_id=f_sc,
                approach_hash=str(frec.get("approach_hash") or ""),
                verify_receipt_sha=rcpt_sha,
                author=str(frec.get("author") or f"recovered:{src_pod}"),
                viewer=eff_viewer,
                post_board_message=False,
            )
            hydrated_facts_count += 1
        except Exception:  # noqa: BLE001
            pass

    # Fetch zero-checkout live step commits/trees into root & target pod mirror so step-k OIDs are local.
    live_steps = list(ckpt_res.get("live_steps") or [])
    if live_steps and cns_multipod._is_git_dir_or_repo(carrier):
        refspecs = [f"+{ls['live_ref']}:{ls['live_ref']}" for ls in live_steps if ls.get("live_ref")]
        if refspecs:
            if carrier != root and cns_multipod._is_git_dir_or_repo(root):
                cns_multipod._run_git_bytes(root, ["fetch", str(carrier), *refspecs])
            cfg_pods_map = _configured_pods_map(cfg_data)
            dst_mirror_rel = str((cfg_pods_map.get(dst_pod) or {}).get("mirror_path") or "").strip()
            if dst_mirror_rel:
                try:
                    dst_mp, _ = _resolve_confined_repo_subdir(root, dst_mirror_rel, label=f"mirror_path({dst_pod})")
                    if dst_mp != carrier and cns_multipod._is_git_dir_or_repo(dst_mp):
                        cns_multipod._run_git_bytes(dst_mp, ["fetch", str(carrier), *refspecs])
                except ValueError:
                    pass

    # -----------------------------------------------------------------------
    # Phase 2 — Reap `epoch_E`-Bound Orphan Leases (Git Refs + Cortex + Tier-1 SQLite + Board)
    #           & Rewind Unverified Hydrated `in_progress` Cards to `todo` (`hot_resume`)
    # -----------------------------------------------------------------------
    reaped_leases_total = 0
    reaped_lease_refs: list[str] = []
    reaped_semantic_leases = 0
    reaped_sqlite_leases = 0
    reaped_board_reservations = 0
    rewound_cards: list[dict[str, Any]] = []
    try:
        if cns_multipod._is_git_dir_or_repo(carrier):
            reap_c = cns_remote_lease_provider.reap_fenced_pod_leases(
                carrier,
                src_pod,
                fenced_epoch=fenced_epoch,
                repo_root=root,
            )
            reaped_leases_total += int(reap_c["reaped_count"])
            reaped_lease_refs.extend(reap_c["reaped_refs"])
        if carrier != root and cns_multipod._is_git_dir_or_repo(root):
            reap_r = cns_remote_lease_provider.reap_fenced_pod_leases(
                root,
                src_pod,
                fenced_epoch=fenced_epoch,
                repo_root=root,
            )
            for rf in reap_r["reaped_refs"]:
                if rf not in reaped_lease_refs:
                    reaped_lease_refs.append(rf)
            reaped_leases_total = len(reaped_lease_refs)

        # (2b) Reap Cortex `semantic_leases.json` bound to `src_pod` or `epics_to_recover`
        board_dir_rec = cns_config.resolve_repo_state_dir(root, ".cns-board", for_write=False)
        sem_leases_path = board_dir_rec / "cortex" / "semantic_leases.json"
        if sem_leases_path.is_file() and not sem_leases_path.is_symlink():
            with cns_board._flock_path(cns_cortex._cortex_lock_path(root)):
                raw_sem = cns_board._spi_read_text(root, sem_leases_path)
                if raw_sem:
                    try:
                        sem_doc = json.loads(raw_sem)
                    except ValueError:
                        sem_doc = None
                    if isinstance(sem_doc, dict) and isinstance(sem_doc.get("leases"), dict):
                        sem_map = dict(sem_doc["leases"])
                        sem_mutated = False
                        for lkey_s, lrec_s in list(sem_map.items()):
                            if not isinstance(lrec_s, Mapping) or str(lrec_s.get("status") or "") != "active":
                                continue
                            rec_pid = str(lrec_s.get("pod_id") or lrec_s.get("mount_id") or "").strip()
                            rec_ep = int(lrec_s.get("pod_epoch") or 1)
                            rec_holder = str(lrec_s.get("holder") or lrec_s.get("agent") or "").strip()
                            rec_cuid = str(lrec_s.get("card_uid") or lrec_s.get("epic_id") or "").strip()
                            matches_pod = (rec_pid == src_pod and rec_ep <= fenced_epoch) or rec_holder.startswith(f"{src_pod}:")
                            matches_epic = any(
                                rec_cuid == eid or rec_cuid.startswith(f"{eid}/") for eid in epics_to_recover
                            )
                            if matches_pod or matches_epic:
                                upd_s = dict(lrec_s)
                                upd_s["status"] = "expired"
                                upd_s["reaped_by"] = f"pod-recover:{dst_pod}"
                                upd_s["reaped_pod_epoch"] = fenced_epoch
                                upd_s["reaped_at"] = _utc_now_iso()
                                sem_map[lkey_s] = upd_s
                                sem_mutated = True
                                reaped_semantic_leases += 1
                                reaped_lease_refs.append(f"semantic_lease:{lkey_s}")
                        if sem_mutated:
                            sem_doc["leases"] = sem_map
                            sem_doc["updated_at"] = _utc_now_iso()
                            cns_board._spi_write_json(
                                root,
                                sem_leases_path,
                                sem_doc,
                                scope_id=cns_storage.SCOPE_REPO_PRIVATE,
                                indent=2,
                            )

        # (2c) Reap Tier-1 SQLite `leases.sqlite` path-trie & TTL leases (only when Tier-1 DB is active/present)
        if __package__:
            from . import cns_scale as _cs_rec
        else:  # pragma: no cover
            import cns_scale as _cs_rec  # type: ignore[no-redef]
        local_dir_rec = cns_config.resolve_repo_state_dir(root, ".cns-local", for_write=False)
        tier1_leases_db = local_dir_rec / "tier1" / "leases.sqlite"
        tier1_active = _cs_rec.is_tier1_indexed(root, cfg=cfg_data) or tier1_leases_db.is_file()
        if tier1_active:
            t1_store = _cs_rec._open_tier1_store(root, cfg=cfg_data)
            try:
                for pt_row in t1_store.list_path_trie_leases(status="active"):
                    pt_cuid = str(pt_row.get("card_uid") or "")
                    pt_holder = str(pt_row.get("holder") or "")
                    if pt_holder.startswith(f"{src_pod}:") or any(
                        pt_cuid == eid or pt_cuid.startswith(f"{eid}/") for eid in epics_to_recover
                    ):
                        t1_store.remove_path_trie_lease(card_uid=pt_cuid)
                        reaped_sqlite_leases += 1
                        reaped_lease_refs.append(f"sqlite_path_trie:{pt_cuid}")
                leases_db_shard = getattr(t1_store, "_leases_db", None)
                if leases_db_shard is not None and hasattr(leases_db_shard, "run_write"):
                    now_s_int = int(eff_now)

                    def _expire_sql_ttl(conn: Any) -> list[str]:
                        rows = conn.execute(
                            "SELECT resource_id, holder FROM cns_leases WHERE status = 'active'"
                        ).fetchall()
                        expired_ids: list[str] = []
                        for r in rows:
                            rid = str(r["resource_id"] or "")
                            hld = str(r["holder"] or "")
                            if (
                                hld.startswith(f"{src_pod}:")
                                or f"/{src_pod}/" in rid
                                or any(f"{eid}/" in rid or rid.endswith(f"/{eid}") for eid in epics_to_recover)
                            ):
                                conn.execute(
                                    "UPDATE cns_leases SET status = 'expired', expires_at_epoch = ? WHERE resource_id = ?",
                                    (now_s_int, rid),
                                )
                                expired_ids.append(rid)
                        return expired_ids

                    for exp_rid in leases_db_shard.run_write(_expire_sql_ttl):
                        reaped_sqlite_leases += 1
                        reaped_lease_refs.append(f"sqlite_ttl:{exp_rid}")
            finally:
                _cs_rec._release_tier1_store(t1_store)

        # (2d) Reap board path/card/epic reservations in `.cns-board/reservations.json`
        res_file = board_dir_rec / "reservations.json"
        if res_file.is_file() and not res_file.is_symlink():
            with cns_board._flock_path(board_dir_rec / ".lock"):
                raw_res = cns_board._spi_read_text(root, res_file)
                if raw_res:
                    try:
                        res_doc = json.loads(raw_res)
                    except ValueError:
                        res_doc = None
                    if isinstance(res_doc, dict):
                        res_items = dict(res_doc.get("reservations")) if isinstance(res_doc.get("reservations"), dict) else dict(res_doc)
                        wrapped = isinstance(res_doc.get("reservations"), dict)
                        removed_res_keys: list[str] = []
                        for r_id, r_rec in list(res_items.items()):
                            if not isinstance(r_rec, Mapping):
                                continue
                            r_owner = str(r_rec.get("agent") or r_rec.get("owner") or r_rec.get("holder") or "")
                            r_pod = str(r_rec.get("pod_id") or "")
                            r_epic = str(r_rec.get("epic") or r_rec.get("epic_id") or "")
                            r_card = str(r_rec.get("card") or r_rec.get("card_id") or "")
                            if (
                                r_pod == src_pod
                                or r_owner.startswith(f"{src_pod}:")
                                or r_epic in epics_to_recover
                                or any(r_card.startswith(f"{eid}/") for eid in epics_to_recover)
                            ):
                                del res_items[r_id]
                                removed_res_keys.append(str(r_id))
                        if removed_res_keys:
                            reaped_board_reservations += len(removed_res_keys)
                            for rk in removed_res_keys:
                                reaped_lease_refs.append(f"board_reservation:{rk}")
                            if wrapped:
                                res_doc["reservations"] = res_items
                                out_res_doc = res_doc
                            else:
                                out_res_doc = res_items
                            cns_board._spi_write_json(
                                root,
                                res_file,
                                out_res_doc,
                                scope_id=cns_storage.SCOPE_REPO_PRIVATE,
                                indent=2,
                            )

        reaped_leases_total = len(reaped_lease_refs)

        # (2e) Rewind unverified hydrated `in_progress` cards on `dst_store` to `todo` with `hot_resume` metadata
        import yaml as _yaml_rec  # noqa: PLC0415

        latest_step_for_card: dict[str, dict[str, Any]] = {}
        for ls_item in live_steps:
            c_k = str(ls_item.get("card_id") or ls_item.get("goal_id") or "").strip()
            if not c_k:
                continue
            prev_s = latest_step_for_card.get(c_k)
            if prev_s is None or int(ls_item.get("step_index") or 0) >= int(prev_s.get("step_index") or 0):
                latest_step_for_card[c_k] = ls_item

        ckpt_oid_str = str(ckpt_res.get("checkpoint_oid") or "")
        today_ymd = datetime.fromtimestamp(eff_now, tz=timezone.utc).strftime("%Y-%m-%d")
        now_iso_rec = (
            datetime.fromtimestamp(eff_now, tz=timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )

        for eid in sorted(set(epics_to_recover)):
            try:
                ep_entries = dst_store.list_refs(f"specs/{eid}", viewer=eff_viewer, recursive=True)
            except Exception:  # noqa: BLE001
                ep_entries = []
            for ent_c in sorted(ep_entries, key=lambda e: e.ref.logical_key):
                lkey_c = ent_c.ref.logical_key
                parts_c = lkey_c.split("/")
                if not (
                    len(parts_c) == 5
                    and parts_c[0] == "specs"
                    and parts_c[2] in ("_cns", "_eos")
                    and parts_c[3] == "work"
                    and parts_c[4].endswith(".md")
                ):
                    continue
                rd_c = dst_store.read(ent_c.ref, viewer=eff_viewer)
                if not isinstance(rd_c, cns_storage.Readable):
                    continue
                txt_card = rd_c.as_text()
                if not txt_card.startswith("---"):
                    continue
                end_idx = txt_card.find("\n---", 3)
                if end_idx == -1:
                    continue
                fm_c = _parse_front_matter(txt_card)
                if not fm_c:
                    continue
                body_after = txt_card[end_idx + 4 :]
                st_val = str(fm_c.get("status") or "").strip().lower()
                if st_val != "in_progress":
                    continue
                cid_val = str(fm_c.get("id") or Path(lkey_c).stem).strip()
                dead_agent = str(fm_c.get("agent") or fm_c.get("owner") or src_pod).strip()
                new_claim_ep = int(fm_c.get("claim_epoch") or 0) + 1
                step_info = latest_step_for_card.get(cid_val)
                step_oid = str(step_info.get("commit_oid") or "") if step_info else ""
                step_idx = int(step_info.get("step_index") or 0) if step_info else 0

                fm_c["status"] = "todo"
                fm_c["claim_epoch"] = new_claim_ep
                fm_c["rewound_at_epoch"] = int(eff_now)
                fm_c["reclaim_liveness"] = f"pod_recover:{src_pod}@epoch_{fenced_epoch}"
                fm_c["updated"] = today_ymd
                for clr_f in (
                    "owner",
                    "agent",
                    "started",
                    "claimed_at",
                    "claimed_session_id",
                    "owner_pid",
                    "worktree",
                    "branch",
                ):
                    if clr_f in fm_c:
                        fm_c[clr_f] = None

                resume_bits = [f"checkpoint_oid={ckpt_oid_str or 'bundle'}"]
                if step_oid:
                    resume_bits.append(f"hot_resume_step={step_idx} ({step_oid[:12]})")
                hist_note = (
                    f"- {now_iso_rec} — status in_progress -> todo via `cns pod recover` "
                    f"(reclaimed from {dead_agent} on {src_pod}@epoch_{fenced_epoch} -> {dst_pod}, "
                    f"claim_epoch={new_claim_ep}, {', '.join(resume_bits)})."
                )
                if "\n## History" in body_after:
                    rem_pos = body_after.find("\n## Remaining")
                    if rem_pos != -1:
                        body_rew = body_after[:rem_pos].rstrip() + f"\n{hist_note}\n\n" + body_after[rem_pos + 1 :]
                    else:
                        body_rew = body_after.rstrip() + f"\n{hist_note}\n"
                else:
                    body_rew = body_after.rstrip() + f"\n\n## History\n\n{hist_note}\n"

                rendered_card = (
                    "---\n"
                    + _yaml_rec.safe_dump(fm_c, sort_keys=False, allow_unicode=True).strip()
                    + "\n---\n"
                    + (body_rew if body_rew.startswith("\n") else "\n" + body_rew)
                )
                card_sc = cns_storage.normalize_scope_id(str(rd_c.scope_id or ckpt_scope))
                dst_store.write_cas(
                    ent_c.ref,
                    rendered_card,
                    expected_version=cns_storage.UNCONDITIONAL,
                    scope_id=card_sc,
                )
                if tier1_active:
                    t1_st_upd = _cs_rec._open_tier1_store(root, cfg=cfg_data)
                    try:
                        t1_st_upd.remove_path_trie_lease(card_uid=f"{eid}/{cid_val}")
                        t1_st_upd.upsert_card_index(
                            epic_id=eid,
                            card_id=cid_val,
                            card_uid=f"{eid}/{cid_val}",
                            scope_id=card_sc,
                            status="todo",
                            owner=None,
                            claim_epoch=new_claim_ep,
                            priority=str(fm_c.get("priority") or ""),
                            stage=str(fm_c.get("stage") or ""),
                            owns_paths=[str(p) for p in (fm_c.get("owns_paths") or ()) if str(p).strip()],
                            depends_on=[str(d) for d in (fm_c.get("depends_on") or ()) if str(d).strip()],
                            meta=fm_c,
                        )
                    finally:
                        _cs_rec._release_tier1_store(t1_st_upd)
                rewound_cards.append(
                    {
                        "epic_id": eid,
                        "card_id": cid_val,
                        "logical_key": lkey_c,
                        "previous_agent": dead_agent,
                        "claim_epoch": new_claim_ep,
                        "hot_resume_checkpoint_oid": ckpt_oid_str,
                        "hot_resume_step_commit_oid": step_oid,
                        "hot_resume_step_index": step_idx,
                    }
                )
    except Exception as exc:  # noqa: BLE001
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, True, True, True, False, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": False,
            "decision": verdict,
            "error": verdict,
            "message": f"Failed reaping epoch-{fenced_epoch} orphan leases for {src_pod!r}: {exc}",
        }

    # -----------------------------------------------------------------------
    # Phase 3 — Atomic `1:1` Orphaned Epic Rebind onto Survivor / Replacement Pod
    # -----------------------------------------------------------------------
    cfg_rel, fresh_cfg, fresh_ver = _read_repo_config_spi(root, viewer=eff_viewer)
    fresh_storage = dict(fresh_cfg.get("storage")) if isinstance(fresh_cfg.get("storage"), dict) else {}
    fresh_mounts = dict(fresh_storage.get("mounts")) if isinstance(fresh_storage.get("mounts"), dict) else {}

    if src_pod in fresh_mounts and isinstance(fresh_mounts[src_pod], Mapping):
        src_m_copy = dict(fresh_mounts[src_pod])
        src_m_copy["epics"] = [
            str(e).strip()
            for e in (src_m_copy.get("epics") or ())
            if str(e).strip() and str(e).strip() not in epics_to_recover
        ]
        fresh_mounts[src_pod] = src_m_copy

    if dst_pod != cns_storage.DEFAULT_MOUNT and dst_pod in fresh_mounts and isinstance(fresh_mounts[dst_pod], Mapping):
        dst_m_copy = dict(fresh_mounts[dst_pod])
        cur_dst_epics = [str(e).strip() for e in (dst_m_copy.get("epics") or ()) if str(e).strip()]
        dst_m_copy["epics"] = sorted(set(cur_dst_epics) | set(epics_to_recover))
        fresh_mounts[dst_pod] = dst_m_copy

    fresh_storage["mounts"] = fresh_mounts
    fresh_pods_blk = dict(fresh_cfg.get("pods")) if isinstance(fresh_cfg.get("pods"), dict) else {}
    fresh_pods_map = dict(fresh_pods_blk.get("pods")) if isinstance(fresh_pods_blk.get("pods"), dict) else {}
    if src_pod in fresh_pods_map and isinstance(fresh_pods_map[src_pod], Mapping):
        src_p_copy = dict(fresh_pods_map[src_pod])
        src_p_copy["status"] = "recovered"
        fresh_pods_map[src_pod] = src_p_copy
        fresh_pods_blk["pods"] = fresh_pods_map

    fresh_cfg["storage"] = fresh_storage
    if fresh_pods_blk:
        fresh_cfg["pods"] = fresh_pods_blk

    _post_bindings, post_splits = _epic_mount_bindings(fresh_cfg)
    if post_splits:
        verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, True, True, False, True, True)
        return {
            "ok": False,
            "applied": False,
            "dry_run": False,
            "decision": verdict,
            "error": verdict,
            "message": f"Rebind produced split epic assignment: {post_splits}",
        }

    _write_repo_config_spi(root, cfg_rel, fresh_cfg, expected_version=fresh_ver)

    cns_multipod.control_fleet_pods(
        root,
        scope="pod",
        action="pause",
        actor="cns-pod-recover",
        target_id=src_pod,
        reason_code="pod_recovered_failover",
        reason=f"Fenced epoch {fenced_epoch} and failed over {len(epics_to_recover)} epic(s) to {dst_pod}",
        viewer=eff_viewer,
    )
    cns_multipod.mark_pod_epoch_recovered(
        root,
        pod_id=src_pod,
        recovered_to_pod=dst_pod,
        fenced_epoch=fenced_epoch,
        carrier_path=carrier,
    )

    # -----------------------------------------------------------------------
    # Phase 4 — Hot-Step Resume Descriptors (`step-k` OIDs), Negative Memory
    #           for Half-Finished Steps, & `<untrusted_cloud_worker>` Quarantine
    # -----------------------------------------------------------------------
    is_quarantined = bool(src_trust["untrusted"] or dst_trust["untrusted"])
    eff_allowed_scopes = (
        dst_trust["allowed_scopes"]
        if dst_trust["untrusted"]
        else (src_trust["allowed_scopes"] if src_trust["untrusted"] else [ckpt_scope])
    )

    subtasks_by_goal: dict[str, list[dict[str, Any]]] = {}
    for st_row in ckpt_res.get("subtasks") or ():
        if isinstance(st_row, Mapping):
            subtasks_by_goal.setdefault(str(st_row.get("goal_id") or ""), []).append(dict(st_row))

    negative_memory_logged: list[dict[str, Any]] = []
    inflight_candidates: list[dict[str, Any]] = [
        dict(x) for x in (manifest.get("inflight_steps") or ()) if isinstance(x, Mapping)
    ]
    for ls in live_steps:
        if isinstance(ls.get("inflight_step"), Mapping):
            inf_copy = dict(ls["inflight_step"])
            inf_copy.setdefault("card_id", ls.get("card_id") or "")
            inf_copy.setdefault("epic_id", ls.get("epic_id") or "")
            inf_copy.setdefault("goal_id", ls.get("goal_id") or "")
            inflight_candidates.append(inf_copy)
    for gid, st_items in sorted(subtasks_by_goal.items()):
        for st_item in st_items:
            if str(st_item.get("status") or "").lower() == "in_progress" and not str(
                st_item.get("verify_receipt_sha") or ""
            ).strip():
                inflight_candidates.append(
                    {
                        "goal_id": gid,
                        "subtask_id": st_item.get("subtask_id"),
                        "step_index": st_item.get("wave", 0),
                        "summary": f"Half-finished unverified subtask {st_item.get('subtask_id')} interrupted on {src_pod}@epoch_{fenced_epoch}",
                    }
                )

    for inf in inflight_candidates:
        raw_summary = str(
            inf.get("summary")
            or f"Half-finished step {inf.get('step_index')} interrupted during pod {src_pod}@epoch_{fenced_epoch} preemption/crash"
        )[:240]
        safe_note = (
            _fence_untrusted_cloud_worker(raw_summary, pod_id=src_pod, pod_epoch=fenced_epoch)
            if is_quarantined
            else raw_summary
        )
        t_key = str(
            inf.get("target_key")
            or (f"subgoal:{inf['subtask_id']}" if inf.get("subtask_id") else "")
            or (f"card:{inf['card_id']}" if inf.get("card_id") else "")
            or (f"goal:{inf['goal_id']}" if inf.get("goal_id") else "")
            or f"pod:{src_pod}:interrupted"
        )
        nm_entry = {
            "target_key": t_key,
            "step_index": inf.get("step_index"),
            "fenced_pod_id": src_pod,
            "fenced_epoch": fenced_epoch,
            "summary": safe_note,
            "quarantined": is_quarantined,
        }
        try:
            pub_nm = cns_cortex.publish_fact(
                root,
                fact_type="DEAD_END",
                target_key=t_key,
                payload={
                    "reason": "pod_failover_interrupted_half_step",
                    "summary": safe_note,
                    "fenced_pod_id": src_pod,
                    "fenced_epoch": fenced_epoch,
                    "step_index": inf.get("step_index"),
                },
                scope_id=ckpt_scope,
                author=f"pod-recover:{dst_pod}",
                viewer=eff_viewer,
                post_board_message=False,
            )
            nm_entry["fact_id"] = (pub_nm.get("fact") or {}).get("fact_id")
        except Exception:  # noqa: BLE001
            pass
        negative_memory_logged.append(nm_entry)

    # Group live steps by (epic_id, card_id/goal_id, live_ref) selecting latest verified step-k OID
    latest_step_by_key: dict[str, dict[str, Any]] = {}
    for ls in live_steps:
        k_id = str(ls.get("card_id") or ls.get("goal_id") or ls.get("live_ref") or "default")
        prev_ls = latest_step_by_key.get(k_id)
        if prev_ls is None or int(ls.get("step_index") or 0) >= int(prev_ls.get("step_index") or 0):
            latest_step_by_key[k_id] = ls

    hot_resume_descriptors: list[dict[str, Any]] = []
    seen_goals: set[str] = set()
    for k_id, ls in sorted(latest_step_by_key.items()):
        gid = str(ls.get("goal_id") or ls.get("card_id") or k_id)
        seen_goals.add(gid)
        g_subtasks = subtasks_by_goal.get(gid, [])
        completed_st = sorted(
            str(s["subtask_id"]) for s in g_subtasks if str(s.get("status") or "").lower() == "verified"
        )
        pending_st = sorted(
            str(s["subtask_id"]) for s in g_subtasks if str(s.get("status") or "").lower() != "verified"
        )
        raw_ctx = f"Resume from verified step-{ls['step_index']} ({ls['commit_oid'][:12]})"
        hot_resume_descriptors.append(
            {
                "key": k_id,
                "epic_id": str(ls.get("epic_id") or (epics_to_recover[0] if epics_to_recover else "")),
                "card_id": str(ls.get("card_id") or ""),
                "goal_id": gid,
                "source_pod": src_pod,
                "fenced_epoch": fenced_epoch,
                "target_pod": dst_pod,
                "new_pod_epoch": new_pod_epoch,
                "resume_step_index": int(ls["step_index"]),
                "resume_commit_oid": str(ls["commit_oid"]),
                "resume_tree_oid": str(ls["tree_oid"]),
                "live_ref": str(ls["live_ref"]),
                "completed_subtask_ids": completed_st,
                "pending_subtask_ids": pending_st,
                "quarantined": is_quarantined,
                "fence_tag": UNTRUSTED_CLOUD_WORKER_TAG if is_quarantined else None,
                "allowed_scopes": eff_allowed_scopes,
                "promote_requires_deterministic_verify": is_quarantined,
                "resume_context": (
                    _fence_untrusted_cloud_worker(raw_ctx, pod_id=src_pod, pod_epoch=fenced_epoch)
                    if is_quarantined
                    else raw_ctx
                ),
            }
        )

    for gid, g_subtasks in sorted(subtasks_by_goal.items()):
        if gid in seen_goals:
            continue
        completed_st = sorted(
            str(s["subtask_id"]) for s in g_subtasks if str(s.get("status") or "").lower() == "verified"
        )
        pending_st = sorted(
            str(s["subtask_id"]) for s in g_subtasks if str(s.get("status") or "").lower() != "verified"
        )
        raw_ctx = f"Resume goal {gid} ({len(completed_st)} verified / {len(pending_st)} pending subtasks)"
        hot_resume_descriptors.append(
            {
                "key": gid,
                "epic_id": epics_to_recover[0] if epics_to_recover else "",
                "card_id": gid,
                "goal_id": gid,
                "source_pod": src_pod,
                "fenced_epoch": fenced_epoch,
                "target_pod": dst_pod,
                "new_pod_epoch": new_pod_epoch,
                "resume_step_index": len(completed_st),
                "resume_commit_oid": "",
                "resume_tree_oid": "",
                "live_ref": "",
                "completed_subtask_ids": completed_st,
                "pending_subtask_ids": pending_st,
                "quarantined": is_quarantined,
                "fence_tag": UNTRUSTED_CLOUD_WORKER_TAG if is_quarantined else None,
                "allowed_scopes": eff_allowed_scopes,
                "promote_requires_deterministic_verify": is_quarantined,
                "resume_context": (
                    _fence_untrusted_cloud_worker(raw_ctx, pod_id=src_pod, pod_epoch=fenced_epoch)
                    if is_quarantined
                    else raw_ctx
                ),
            }
        )

    final_verdict = evaluate_pod_checkpoint_failover_gate(True, True, True, True, True, True, True, True, True)
    return {
        "ok": True,
        "applied": True,
        "dry_run": False,
        "decision": final_verdict,
        "source_pod": src_pod,
        "target_pod": dst_pod,
        "fenced_epoch": fenced_epoch,
        "new_pod_epoch": new_pod_epoch,
        "fence": fence_receipt,
        "phases": {
            "phase1_hydrate": {
                "checkpoint_seq": int(manifest.get("checkpoint_seq") or 0),
                "manifest_sha256": str(manifest.get("manifest_sha256") or ""),
                "hydrated_artifacts_count": len(hydrated_artifacts),
                "hydrated_subtasks_count": int(subtask_hydration["hydrated_count"]),
                "hydrated_cortex_facts_count": hydrated_facts_count,
                "hydrated_live_steps_count": len(live_steps),
            },
            "phase2_reap_orphan_leases": {
                "fenced_epoch": fenced_epoch,
                "reaped_count": reaped_leases_total,
                "reaped_refs": reaped_lease_refs,
                "reaped_semantic_leases_count": reaped_semantic_leases,
                "reaped_sqlite_leases_count": reaped_sqlite_leases,
                "reaped_board_reservations_count": reaped_board_reservations,
                "rewound_cards_count": len(rewound_cards),
            },
            "phase3_rebind_epics": {
                "rebound_epics": epics_to_recover,
                "from_pod": src_pod,
                "to_pod": dst_pod,
                "single_mount_unique": True,
            },
            "phase4_hot_resume": {
                "descriptors_count": len(hot_resume_descriptors),
                "negative_memory_count": len(negative_memory_logged),
                "quarantined": is_quarantined,
                "allowed_scopes": eff_allowed_scopes,
            },
        },
        "rebound_epics": epics_to_recover,
        "reaped_leases_count": reaped_leases_total,
        "rewound_cards": rewound_cards,
        "hot_resume_descriptors": hot_resume_descriptors,
        "negative_memory_logged": negative_memory_logged,
    }


def is_pod_subcommand_mutating(args: argparse.Namespace) -> bool:
    """Classify mutating ``cns pod`` subcommands (helper for ``epic.py:_is_cli_command_mutating``)."""
    pcmd = str(getattr(args, "pod_cmd", "") or "")
    if pcmd in {"plan", "doctor"}:
        return False
    if pcmd == "checkpoint":
        return True
    if pcmd in {"bootstrap", "drain", "rebalance", "recover"}:
        return bool(getattr(args, "apply", False)) and not bool(getattr(args, "dry_run", False))
    return False


def cmd_pod_checkpoint(args: argparse.Namespace, *, repo_root: Path | None = None) -> dict[str, Any]:
    """CLI handler helper for ``cns pod checkpoint``."""
    eff_root = Path(getattr(args, "repo", None) or repo_root or Path.cwd())
    return pod_checkpoint(
        eff_root,
        str(getattr(args, "pod_id")),
        carrier_path=getattr(args, "carrier_path", None),
        scope_id=str(getattr(args, "scope_id", "public")),
        pod_epoch=getattr(args, "pod_epoch", None),
        evict=bool(getattr(args, "evict", False)),
        bundle_out=getattr(args, "bundle_out", None),
        bundle_cipher=str(getattr(args, "bundle_cipher", "none")),
        is_public_remote=bool(getattr(args, "is_public_remote", False)),
    )


def cmd_pod_recover(args: argparse.Namespace, *, repo_root: Path | None = None) -> dict[str, Any]:
    """CLI handler helper for ``cns pod recover``."""
    eff_root = Path(getattr(args, "repo", None) or repo_root or Path.cwd())
    return pod_recover(
        eff_root,
        str(getattr(args, "pod_id")),
        to_pod=str(getattr(args, "to_pod")),
        carrier_path=getattr(args, "carrier_path", None),
        scope_id=str(getattr(args, "scope_id", "public")),
        from_bundle=getattr(args, "from_bundle", None),
        apply=bool(getattr(args, "apply", False)),
    )


def cmd_pod(args: argparse.Namespace, *, repo_root: Path | None = None) -> int:
    """CLI dispatcher for ``cns pod <subcommand>``."""
    eff_root = Path(getattr(args, "repo", None) or repo_root or Path.cwd())
    subcmd = str(getattr(args, "pod_cmd", "") or "")
    as_json = bool(getattr(args, "as_json", False))

    if subcmd == "plan":
        res = plan_pods(
            eff_root,
            target_agents=getattr(args, "agents", None),
            pods=getattr(args, "pods", None),
            max_agents_per_pod=int(getattr(args, "max_agents_per_pod", DEFAULT_MAX_AGENTS_PER_POD)),
            strategy=str(getattr(args, "strategy", DEFAULT_STRATEGY)),
            mirror_root=getattr(args, "mirror_root", None),
        )
    elif subcmd == "bootstrap":
        res = bootstrap_pods(
            eff_root,
            target_agents=getattr(args, "agents", None),
            pods=getattr(args, "pods", None),
            max_agents_per_pod=int(getattr(args, "max_agents_per_pod", DEFAULT_MAX_AGENTS_PER_POD)),
            strategy=str(getattr(args, "strategy", DEFAULT_STRATEGY)),
            mirror_root=getattr(args, "mirror_root", None),
            relocate_epics=not bool(getattr(args, "no_relocate", False)),
            apply=bool(getattr(args, "apply", False)),
        )
    elif subcmd == "doctor":
        res = doctor_pods(eff_root)
    elif subcmd == "drain":
        res = drain_pod(
            eff_root,
            str(getattr(args, "pod_id")),
            to_pod=str(getattr(args, "to_pod", "default")),
            apply=bool(getattr(args, "apply", False)),
            archive_source=bool(getattr(args, "archive_source", False)),
        )
    elif subcmd == "rebalance":
        res = rebalance_pods(
            eff_root,
            target_agents=getattr(args, "agents", None),
            pods=getattr(args, "pods", None),
            max_agents_per_pod=int(getattr(args, "max_agents_per_pod", DEFAULT_MAX_AGENTS_PER_POD)),
            strategy=str(getattr(args, "strategy", DEFAULT_STRATEGY)),
            apply=bool(getattr(args, "apply", False)),
        )
    elif subcmd == "checkpoint":
        try:
            res = cmd_pod_checkpoint(args, repo_root=eff_root)
        except (StalePodEpochError, PodCheckpointPrivacyError) as exc:
            res = {
                "ok": False,
                "decision": getattr(exc, "code", getattr(exc, "decision", "deny_checkpoint")),
                "error": type(exc).__name__,
                "message": str(exc),
            }
    elif subcmd == "recover":
        res = cmd_pod_recover(args, repo_root=eff_root)
    else:
        return 2

    if as_json:
        print(json.dumps(res, indent=2, sort_keys=True))
    else:
        status = "OK" if res.get("ok") else "DENIED"
        if subcmd == "plan" and res.get("ok"):
            pl = res["plan"]
            print(f"[{status}] {pl['summary']}")
            for a in pl.get("assignments") or []:
                eps = ", ".join(a.get("epics") or []) or "(none)"
                print(f"  - {a['pod_id']}: {len(a.get('epics') or [])} epic(s), {a['card_count']} card(s) [{eps}]")
        elif subcmd == "doctor":
            print(f"[{'HEALTHY' if res.get('healthy') else 'UNHEALTHY'}] {res.get('summary')}")
            for p in res.get("pods") or []:
                print(f"  - {p['pod_id']}: state={p['state']} ref={p['ref_format']} epics={p['epic_count']}")
                for w in p.get("warnings") or []:
                    print(f"    warn: {w}")
            for w in res.get("warnings") or []:
                print(f"  warn: {w}")
        else:
            print(f"[{status}] cns pod {subcmd} decision={res.get('decision')} applied={res.get('applied')}")
            if res.get("message"):
                print(f"  {res['message']}")
    return 0 if res.get("ok") else 1


__all__ = [
    "DEFAULT_MAX_AGENTS_PER_POD",
    "DEFAULT_MAX_AGENTS_PER_POD_FALLBACK",
    "DEFAULT_MIRROR_SUBDIR",
    "DEFAULT_MOUNTS_SUBDIR",
    "DEFAULT_POD_PLANNER_CONFIG_FALLBACK",
    "DEFAULT_STRATEGY",
    "EPIC_SPLIT_CARD_CEILING",
    "EPIC_SPLIT_CARD_CEILING_FALLBACK",
    "EPIC_SPLIT_POD_FACTOR",
    "EPIC_SPLIT_POD_FACTOR_FALLBACK",
    "POD_CHECKPOINT_FAILOVER_GATE_DECISIONS",
    "POD_LIFECYCLE_GATE_DECISIONS",
    "POD_WRITE_FENCE_DECISIONS",
    "PodCheckpointPrivacyError",
    "StalePodEpochError",
    "TIER0_MAX_AGENTS",
    "TIER0_MAX_AGENTS_FALLBACK",
    "TIER1_MAX_AGENTS",
    "TIER1_MAX_AGENTS_FALLBACK",
    "UNTRUSTED_CLOUD_WORKER_TAG",
    "bootstrap_pods",
    "cmd_pod",
    "cmd_pod_checkpoint",
    "cmd_pod_recover",
    "current_pod_epoch",
    "discover_epics_profile",
    "doctor_pods",
    "drain_pod",
    "evaluate_pod_checkpoint_failover_gate",
    "evaluate_pod_epoch_write_fence",
    "evaluate_pod_lifecycle_gate",
    "fence_pod_epoch",
    "flush_pod_checkpoint_on_eviction",
    "install_pod_eviction_handler",
    "is_pod_subcommand_mutating",
    "load_pod_planner_config",
    "plan_pods",
    "pod_checkpoint",
    "pod_recover",
    "rebalance_pods",
    "register_cli_subparsers",
    "uninstall_pod_eviction_handler",
]
