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
from datetime import datetime, timezone
import os
import json
import math
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

if __package__:
    from . import cns_config
    from . import cns_multipod
    from . import cns_privacy
    from . import cns_storage
    from . import cns_storage_relocate
else:  # pragma: no cover - direct framework/ import path
    import cns_config  # type: ignore[no-redef]
    import cns_multipod  # type: ignore[no-redef]
    import cns_privacy  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]
    import cns_storage_relocate  # type: ignore[no-redef]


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

TIER0_MAX_AGENTS: int = 20
TIER1_MAX_AGENTS: int = 1000
DEFAULT_MAX_AGENTS_PER_POD: int = 200
DEFAULT_STRATEGY: str = "balanced"
DEFAULT_MIRROR_SUBDIR: str = ".cns-local/pod-mirrors"
DEFAULT_MOUNTS_SUBDIR: str = ".cns-local/pods"
_SAFE_POD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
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
    s = str(raw or "").replace("\\", "/").strip().lstrip("./")
    while s.endswith("/*") or s.endswith("/**"):
        s = s.rsplit("/", 1)[0]
    return s.rstrip("/")


def _paths_overlap(a: str, b: str) -> bool:
    pa = _normalize_path_pattern(a)
    pb = _normalize_path_pattern(b)
    if not pa or not pb:
        return False
    return pa == pb or pa.startswith(pb + "/") or pb.startswith(pa + "/")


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
        active_claims = 0
        owns_paths: set[str] = set()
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
            scope_hint = _stricter_scope_hint(scope_hint, card_scope)
            st = str(fm.get("status") or "").strip().lower()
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

        if not epic_visible or not eff_viewer.can_see(scope_hint):
            continue

        profiles.append(
            {
                "epic_id": ep_id,
                "prefix": prefix,
                "current_mount": mount_id,
                "card_count": card_count,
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
) -> tuple[int, str, int]:
    """Return ``(recommended_tier, recommended_mode, recommended_pods)``."""
    if requested_pods is not None:
        pod_count = max(1, int(requested_pods))
        if target_agents <= TIER0_MAX_AGENTS and pod_count == 1:
            return (0, "git_plain", 1)
        if pod_count >= 2 or target_agents > TIER1_MAX_AGENTS:
            return (2, "federated_refs", max(2, pod_count) if target_agents > TIER1_MAX_AGENTS else pod_count)
        return (1, "git_indexed", 1)

    if target_agents <= TIER0_MAX_AGENTS:
        return (0, "git_plain", 1)
    if target_agents <= TIER1_MAX_AGENTS:
        return (1, "git_indexed", 1)
    pod_count = max(2, math.ceil(target_agents / max(1, max_agents_per_pod)))
    return (2, "federated_refs", pod_count)


def _overlap_score(paths_a: Sequence[str], paths_b: Sequence[str]) -> int:
    hits = 0
    for pa in paths_a:
        for pb in paths_b:
            if _paths_overlap(pa, pb):
                hits += 1
    return hits


def _partition_epics_to_pods(
    profiles: Sequence[Mapping[str, Any]],
    pod_ids: Sequence[str],
    *,
    strategy: str = DEFAULT_STRATEGY,
    default_scope: str = "repo_private",
) -> tuple[list[dict[str, Any]], int]:
    """Deterministically assign each epic to exactly one pod minimizing cross-pod ``owns_paths`` overlap."""
    eff_default_scope = str(default_scope or "repo_private")
    if eff_default_scope not in ("public", "repo_private", "local_private"):
        eff_default_scope = "repo_private"
    buckets: dict[str, dict[str, Any]] = {
        pid: {
            "pod_id": pid,
            "epics": [],
            "card_count": 0,
            "scope_hint": "public",
            "owns_paths": set(),
            "owns_paths_count": 0,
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

    total_cards = sum(max(1, int(p.get("card_count") or 0)) for p in profiles)
    target_per_pod = total_cards / max(1, len(pod_ids))

    # Build overlap degree so tightly coupled epics are placed first.
    idx_list = list(profiles)
    overlap_degree: dict[str, int] = {}
    for p in idx_list:
        eid = str(p["epic_id"])
        deg = 0
        for q in idx_list:
            if str(q["epic_id"]) == eid:
                continue
            deg += _overlap_score(p.get("owns_paths") or (), q.get("owns_paths") or ())
        overlap_degree[eid] = deg

    ordered = sorted(
        idx_list,
        key=lambda p: (
            -overlap_degree.get(str(p["epic_id"]), 0),
            -int(p.get("card_count") or 0),
            str(p["epic_id"]),
        ),
    )

    for idx, prof in enumerate(ordered):
        eid = str(prof["epic_id"])
        weight = max(1, int(prof.get("card_count") or 0))
        paths = list(prof.get("owns_paths") or ())
        ep_scope = str(prof.get("scope_hint") or "repo_private")

        if strategy == "round_robin" or len(pod_ids) == 1:
            chosen = pod_ids[idx % len(pod_ids)]
        else:
            best_pid = pod_ids[0]
            best_score: tuple[float, int, str] | None = None
            for pid in pod_ids:
                b = buckets[pid]
                same_pod_hits = _overlap_score(paths, sorted(b["owns_paths"]))
                projected_load = int(b["card_count"]) + weight
                load_penalty = projected_load / max(1.0, target_per_pod)
                # Heavily reward colocating overlapping owns_paths while keeping load balanced.
                if strategy == "owns_paths":
                    score_val = load_penalty - (same_pod_hits * 10.0)
                elif strategy == "epic":
                    score_val = float(len(b["epics"])) + (load_penalty * 0.25)
                else:  # "balanced" / "domain"
                    # Balance card load smoothly while keeping overlapping epics together
                    # unless a pod would become heavily skewed (> 2x average).
                    skew_bonus = 2.0 if projected_load <= (2.0 * target_per_pod + 1.0) else 0.25
                    score_val = load_penalty - (same_pod_hits * skew_bonus)
                cand = (score_val, len(b["epics"]), pid)
                if best_score is None or cand < best_score:
                    best_score = cand
                    best_pid = pid
            chosen = best_pid

        target = buckets[chosen]
        target["epics"].append(eid)
        target["card_count"] = int(target["card_count"]) + int(prof.get("card_count") or 0)
        target["owns_paths"].update(paths)
        target["scope_hint"] = _stricter_scope_hint(str(target["scope_hint"]), ep_scope)

    # Compute residual cross-pod overlapping epic pairs.
    epic_to_pod: dict[str, str] = {}
    for pid, b in buckets.items():
        for eid in b["epics"]:
            epic_to_pod[eid] = pid
    cross_pairs = 0
    for i in range(len(idx_list)):
        for j in range(i + 1, len(idx_list)):
            ei = str(idx_list[i]["epic_id"])
            ej = str(idx_list[j]["epic_id"])
            if epic_to_pod.get(ei) == epic_to_pod.get(ej):
                continue
            if _overlap_score(idx_list[i].get("owns_paths") or (), idx_list[j].get("owns_paths") or ()) > 0:
                cross_pairs += 1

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
    max_agents_per_pod: int = DEFAULT_MAX_AGENTS_PER_POD,
    strategy: str = DEFAULT_STRATEGY,
    mirror_root: str | Path | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Compute a deterministic Tier 0/1/2 pod plan and balanced epic partition."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = viewer or _admin_viewer()
    _cfg_rel, cfg, _ver = _read_repo_config_spi(root, viewer=eff_viewer)
    scfg = cns_config.load_storage_config(cfg)
    current_mode = str(scfg.get("mode") or "git_plain")
    pods_block = cfg.get("pods") if isinstance(cfg.get("pods"), Mapping) else {}
    configured_pods = sorted(_configured_pods_map(cfg).keys())

    eff_agents = (
        int(target_agents)
        if target_agents is not None
        else int(pods_block.get("target_agents") or 10)
    )
    eff_max_per_pod = int(max_agents_per_pod or pods_block.get("max_agents_per_pod") or DEFAULT_MAX_AGENTS_PER_POD)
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
    assignments, cross_pairs = (
        _partition_epics_to_pods(profiles, pod_ids, strategy=eff_strategy, default_scope=repo_default_scope)
        if pod_ids
        else ([], 0)
    )

    total_epics = len(profiles)
    total_cards = sum(int(p.get("card_count") or 0) for p in profiles)
    if rec_tier == 0:
        summary = f"Tier 0 (git_plain): {eff_agents} agent(s) run comfortably on plain Markdown with zero overhead."
    elif rec_tier == 1:
        summary = f"Tier 1 (git_indexed): {eff_agents} agent(s) recommended on single-host 3-DB WAL index with {total_epics} epic(s)."
    else:
        summary = (
            f"Tier 2 (federated_refs): {eff_agents} agent(s) partitioned across {rec_pods} pod(s) "
            f"({total_epics} epic(s), {total_cards} card(s), {cross_pairs} cross-pod overlap pair(s))."
        )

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
    scfg = cns_config.load_storage_config(cfg)
    mode = str(scfg.get("mode") or "git_plain")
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

    return pod_p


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
    "DEFAULT_MIRROR_SUBDIR",
    "DEFAULT_MOUNTS_SUBDIR",
    "DEFAULT_STRATEGY",
    "POD_LIFECYCLE_GATE_DECISIONS",
    "TIER0_MAX_AGENTS",
    "TIER1_MAX_AGENTS",
    "bootstrap_pods",
    "cmd_pod",
    "discover_epics_profile",
    "doctor_pods",
    "drain_pod",
    "evaluate_pod_lifecycle_gate",
    "plan_pods",
    "rebalance_pods",
    "register_cli_subparsers",
]
