# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tier-2 Multi-Pod Execution Engine (reftable mirrors, fleet control, tiered trains, 5-tier topology).

Pure Python 3.9+ stdlib module (zero third-party deps, zero top-level
``sqlite3`` imports, zero raw filesystem IO — fleet state persists via
``cns_board._spi_*`` / ``cns_storage``, zero artificial agent-count caps).

Capabilities:
  1. Git-native bare-repo mirror manager:
       - ``init_pod_mirror`` (auto-selects ``reftable`` on Git >= 2.45, else
         ``files`` with an explicit ``upgrade_hint``)
       - ``sync_pod_mirror`` (isolated ``refs/cns/pods/<pod_id>/heads/*``)
       - ``maintain_mirror_indexes`` (``commit-graph write --reachable
         --changed-paths`` + ``multi-pack-index write``)
       - ``check_mirror_health``
  2. Pod fleet registry & operator control (``.cns-board/fleet/pods.json`` and
     ``control.json`` with strict ``ViewerContext`` / ``PRIV-06`` checks):
       - ``register_pod_heartbeat``
       - ``list_fleet_pods``
       - ``control_fleet_pods`` (``pause``, ``resume``, ``throttle``,
         ``kill_switch_trigger``, ``kill_switch_clear``)
  3. Tiered Merge Train orchestration (``Squad -> Area -> main``) built on
     ``framework/cns_merge_train.py``.
  4. Opt-in 5-tier coordination topology planner & simulator
     (``max_escalation_depth=4``, 10,368+ agents across pods with zero caps):
       - ``plan_multipod_topology``
       - ``simulate_multipod_topology``
"""

from __future__ import annotations

from datetime import datetime, timezone
import gzip
import hashlib
import hmac
import io
import json
import logging
import math
import os
from pathlib import Path, PurePosixPath
import re
import signal
import subprocess
import tarfile
import tempfile
import threading
import time
from typing import Any, Callable, Mapping, Sequence

if __package__:
    from . import cns_board
    from . import cns_config
    from . import cns_merge_train
    from . import cns_storage
else:  # pragma: no cover - direct framework/ import path
    import cns_board  # type: ignore[no-redef]
    import cns_config  # type: ignore[no-redef]
    import cns_merge_train  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]


FLEET_DIR_NAME: str = "fleet"
PODS_FILENAME: str = "pods.json"
CONTROL_FILENAME: str = "control.json"
FLEET_LOCK_FILENAME: str = "fleet.lock"
DEFAULT_REFTABLE_MIN_GIT: tuple[int, int] = (2, 45)
DEFAULT_LOOSE_REF_HEALTH_THRESHOLD: int = 10_000
DEFAULT_AUDIT_HISTORY_LIMIT: int = 500
_GIT_TIMEOUT_SECONDS: int = 60
_GIT_PLUMBING_SAFE_FLAGS: tuple[str, ...] = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=false",
)

POD_LIVENESS_STATES: tuple[str, ...] = (
    "healthy",
    "suspect",
    "dead_fenced",
    "recovered",
)
VALID_POD_STATUSES: tuple[str, ...] = (
    "healthy",
    "suspect",
    "dead_fenced",
    "recovered",
    "evicting",
    "degraded",
    "paused",
    "throttled",
    "offline",
    "killed",
)
POD_EPOCH_REF_PREFIX: str = "refs/cns/pod-epochs"
POD_CHECKPOINT_REF_PREFIX: str = "refs/cns/checkpoints"
POD_EVICTION_REF_PREFIX: str = "refs/cns/pod-evictions"
POD_LIVE_STEP_REF_PREFIX: str = "refs/cns/live"
POD_EPOCH_BLOB_NAME: str = "pod_epoch.json"
POD_EVICTION_BLOB_NAME: str = "eviction_beacon.json"
POD_CHECKPOINT_MANIFEST_NAME: str = "manifest.json"
POD_CHECKPOINT_SUBTASKS_NAME: str = "subtasks.jsonl"
POD_CHECKPOINT_CORTEX_NAME: str = "cortex_deltas.jsonl"

DEFAULT_SKEW_GRACE_SECONDS: int = 60
POD_CHECKPOINT_INTERVAL_S_FALLBACK: float = 20.0
POD_CHECKPOINT_MIN_INTERVAL_S_FALLBACK: float = 15.0
POD_CHECKPOINT_MAX_INTERVAL_S_FALLBACK: float = 30.0
POD_HEARTBEAT_TTL_S_FALLBACK: float = 90.0
DEFAULT_POD_FAILOVER_CONFIG_FALLBACK: dict[str, Any] = {
    "checkpoint_interval_s": POD_CHECKPOINT_INTERVAL_S_FALLBACK,
    "checkpoint_min_interval_s": POD_CHECKPOINT_MIN_INTERVAL_S_FALLBACK,
    "checkpoint_max_interval_s": POD_CHECKPOINT_MAX_INTERVAL_S_FALLBACK,
    "pod_heartbeat_ttl_s": POD_HEARTBEAT_TTL_S_FALLBACK,
    "skew_grace_seconds": DEFAULT_SKEW_GRACE_SECONDS,
    "eviction_flush_timeout_s": 10.0,
    "cas_max_retries": 6,
}

_LOG = logging.getLogger(__name__)
_WARNED_FAILOVER_FALLBACK_KEYS: set[str] = set()


class StalePodEpochError(cns_storage.StorageError, PermissionError):
    """Raised fail-closed when a thawed/stale zombie pod attempts a write at an outdated ``pod_epoch``."""

    def __init__(
        self,
        message: str,
        *,
        pod_id: str = "",
        writer_epoch: int | None = None,
        current_epoch: int | None = None,
        surface: str = "",
        code: str = "deny_stale_pod_epoch",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.pod_id = str(pod_id)
        self.writer_epoch = writer_epoch
        self.current_epoch = current_epoch
        self.surface = str(surface)
        self.code = str(code)
        self.details: dict[str, Any] = dict(details or {})


class PodCheckpointPrivacyError(cns_storage.StorageError, PermissionError):
    """Raised when PRIV-06 or secret hygiene blocks exporting a pod checkpoint to a remote carrier."""

    def __init__(
        self,
        message: str,
        *,
        decision: str = "deny_priv06_local_private_export",
        scope_id: str = "",
    ) -> None:
        super().__init__(message)
        self.decision = str(decision)
        self.scope_id = str(scope_id)
VALID_CONTROL_SCOPES: tuple[str, ...] = ("global", "domain", "pod")
VALID_CONTROL_ACTIONS: tuple[str, ...] = (
    "pause",
    "resume",
    "throttle",
    "kill_switch_trigger",
    "kill_switch_clear",
)

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_GIT_VERSION_RE = re.compile(r"git version (\d+)\.(\d+)(?:\.(\d+))?")
_HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
_ZERO_OID_SHA1 = "0" * 40

TIER_SPECS: tuple[dict[str, Any], ...] = (
    {"tier": "worker", "depth_from_leaf": 0, "context_budget_tokens": 4_000, "reads": "own card + squad channel"},
    {"tier": "squad_lead", "depth_from_leaf": 1, "context_budget_tokens": 8_000, "reads": "squad + epic channels"},
    {"tier": "area_lead", "depth_from_leaf": 2, "context_budget_tokens": 12_000, "reads": "child squad digests + area"},
    {"tier": "domain_director", "depth_from_leaf": 3, "context_budget_tokens": 16_000, "reads": "child area digests + domain"},
    {"tier": "program_orchestrator", "depth_from_leaf": 4, "context_budget_tokens": 24_000, "reads": "domain digests + global + owner inbox"},
)


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env.setdefault("GIT_AUTHOR_NAME", "SwarmCNS Pod Carrier")
    env.setdefault("GIT_AUTHOR_EMAIL", "pods@swarmcns.local")
    env.setdefault("GIT_COMMITTER_NAME", "SwarmCNS Pod Carrier")
    env.setdefault("GIT_COMMITTER_EMAIL", "pods@swarmcns.local")
    return env


def _run_git(
    cwd: Path,
    args: Sequence[str],
    *,
    git_bin: str | None = None,
    timeout: int = _GIT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    exe = git_bin or "git"
    return subprocess.run(
        [exe, *_GIT_PLUMBING_SAFE_FLAGS, *args],
        cwd=str(cwd),
        env=_git_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _parse_git_version(git_bin: str | None = None) -> tuple[int, int, int, str]:
    exe = git_bin or "git"
    proc = subprocess.run(
        [exe, "--version"],
        env=_git_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        check=False,
    )
    raw = (proc.stdout or proc.stderr or "").strip()
    m = _GIT_VERSION_RE.search(raw)
    if not m:
        return (0, 0, 0, raw)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0), raw)


def _reftable_upgrade_hint(ver_str: str) -> str:
    return (
        f"Git reftable backend requires Git >= {DEFAULT_REFTABLE_MIN_GIT[0]}.{DEFAULT_REFTABLE_MIN_GIT[1]} "
        f"(detected: {ver_str or 'unknown'}). Upgrade Git to >= 2.45 to eliminate packed-refs lock contention."
    )


def _validate_safe_token(value: str, *, label: str) -> str:
    clean = str(value or "").strip()
    if not clean or not _SAFE_TOKEN_RE.match(clean):
        raise ValueError(
            f"Invalid {label} {value!r}: must match {_SAFE_TOKEN_RE.pattern}"
        )
    if ".." in clean:
        raise ValueError(f"Invalid {label} {value!r}: '..' is forbidden")
    return clean


def _detect_mirror_ref_format(mirror: Path, *, git_bin: str | None = None) -> str:
    proc = _run_git(mirror, ["rev-parse", "--show-ref-format"], git_bin=git_bin)
    if proc.returncode == 0:
        fmt = (proc.stdout or "").strip().lower()
        if fmt in ("reftable", "files"):
            return fmt
    if (mirror / "reftable").is_dir():
        return "reftable"
    cfg_proc = _run_git(mirror, ["config", "--get", "extensions.refstorage"], git_bin=git_bin)
    if cfg_proc.returncode == 0 and (cfg_proc.stdout or "").strip().lower() == "reftable":
        return "reftable"
    return "files"


def _count_loose_refs(mirror: Path) -> int:
    refs_dir = mirror / "refs"
    if not refs_dir.is_dir():
        return 0
    count = 0
    for _root_dir, _dirnames, filenames in os.walk(refs_dir):
        count += len(filenames)
    return count


def _has_packfiles(mirror: Path) -> bool:
    pack_dir = mirror / "objects" / "pack"
    if not pack_dir.is_dir():
        return False
    try:
        return any(p.name.endswith(".pack") for p in pack_dir.iterdir() if p.is_file())
    except OSError:
        return False


# ---------------------------------------------------------------------------
# 1. Git-Native Bare-Repo Mirror Manager
# ---------------------------------------------------------------------------


def maintain_mirror_indexes(
    mirror_path: Path | str,
    *,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Build/refresh ``commit-graph`` (with changed-paths) and ``multi-pack-index`` on a bare mirror."""
    mirror = Path(mirror_path).expanduser().resolve()
    if not mirror.is_dir():
        return {
            "ok": False,
            "mirror_path": str(mirror),
            "commit_graph_ok": False,
            "midx_ok": False,
            "errors": [f"Mirror path does not exist: {mirror}"],
        }

    errors: list[str] = []

    cg_proc = _run_git(
        mirror,
        ["commit-graph", "write", "--reachable", "--changed-paths"],
        git_bin=git_bin,
    )
    commit_graph_ok = cg_proc.returncode == 0
    if not commit_graph_ok:
        errors.append(f"commit-graph failed: {(cg_proc.stderr or cg_proc.stdout or '').strip()}")

    # Ensure at least one packfile exists before multi-pack-index write when objects are loose.
    if not _has_packfiles(mirror):
        _run_git(mirror, ["repack", "-d", "-l"], git_bin=git_bin)

    midx_proc = _run_git(
        mirror,
        ["multi-pack-index", "write"],
        git_bin=git_bin,
    )
    midx_ok = midx_proc.returncode == 0
    if not midx_ok:
        errors.append(f"multi-pack-index failed: {(midx_proc.stderr or midx_proc.stdout or '').strip()}")

    # Verify index artifacts exist on disk (midx may be empty-skipped only if repo has zero objects).
    cg_file = mirror / "objects" / "info" / "commit-graph"
    cg_chain = mirror / "objects" / "info" / "commit-graphs" / "commit-graph-chain"
    commit_graph_present = commit_graph_ok and (cg_file.is_file() or cg_chain.is_file())
    midx_file = mirror / "objects" / "pack" / "multi-pack-index"
    midx_present = midx_ok and midx_file.is_file()

    return {
        "ok": commit_graph_ok and midx_ok,
        "mirror_path": str(mirror),
        "commit_graph_ok": commit_graph_present or commit_graph_ok,
        "midx_ok": midx_present or (midx_ok and not _has_packfiles(mirror)),
        "commit_graph_artifact": cg_file.is_file() or cg_chain.is_file(),
        "midx_artifact": midx_file.is_file(),
        "errors": errors,
    }


def check_mirror_health(
    mirror_path: Path | str,
    *,
    git_bin: str | None = None,
    loose_ref_threshold: int = DEFAULT_LOOSE_REF_HEALTH_THRESHOLD,
) -> dict[str, Any]:
    """Inspect a bare mirror's ref format, commit-graph, multi-pack-index, and loose-ref count."""
    mirror = Path(mirror_path).expanduser().resolve()
    major, minor, patch, ver_str = _parse_git_version(git_bin)
    if not mirror.is_dir():
        return {
            "mirror_path": str(mirror),
            "exists": False,
            "ref_format": "files",
            "git_version": ver_str,
            "upgrade_hint": _reftable_upgrade_hint(ver_str) if (major, minor) < DEFAULT_REFTABLE_MIN_GIT else "",
            "commit_graph_ok": False,
            "midx_ok": False,
            "loose_ref_count": 0,
            "healthy": False,
        }

    ref_format = _detect_mirror_ref_format(mirror, git_bin=git_bin)
    cg_file = mirror / "objects" / "info" / "commit-graph"
    cg_chain = mirror / "objects" / "info" / "commit-graphs" / "commit-graph-chain"
    commit_graph_ok = cg_file.is_file() or cg_chain.is_file()
    midx_file = mirror / "objects" / "pack" / "multi-pack-index"
    has_packs = _has_packfiles(mirror)
    midx_ok = midx_file.is_file() or not has_packs
    loose_ref_count = _count_loose_refs(mirror) if ref_format == "files" else 0
    upgrade_hint = ""
    if ref_format != "reftable":
        if (major, minor) < DEFAULT_REFTABLE_MIN_GIT:
            upgrade_hint = _reftable_upgrade_hint(ver_str)
        else:
            upgrade_hint = (
                "Mirror uses legacy 'files' ref backend; recreate with --ref-format=reftable "
                "or run `git refs migrate --ref-format=reftable` to eliminate packed-refs lock storms."
            )

    healthy = bool(commit_graph_ok and midx_ok and loose_ref_count < max(1, int(loose_ref_threshold)))
    return {
        "mirror_path": str(mirror),
        "exists": True,
        "ref_format": ref_format,
        "git_version": ver_str,
        "git_supports_reftable": (major, minor) >= DEFAULT_REFTABLE_MIN_GIT,
        "upgrade_hint": upgrade_hint,
        "commit_graph_ok": commit_graph_ok,
        "midx_ok": midx_ok,
        "loose_ref_count": loose_ref_count,
        "healthy": healthy,
    }


def init_pod_mirror(
    mirror_path: Path | str,
    source_repo: Path | str,
    *,
    prefer_reftable: bool = True,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Initialize a Git-native bare mirror repo, preferring ``reftable`` on Git >= 2.45."""
    mirror = Path(mirror_path).expanduser().resolve()
    source = Path(source_repo).expanduser().resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"source_repo does not exist: {source}")

    major, minor, _patch, ver_str = _parse_git_version(git_bin)
    supports_reftable = (major, minor) >= DEFAULT_REFTABLE_MIN_GIT
    use_reftable = bool(prefer_reftable and supports_reftable)

    mirror.mkdir(parents=True, exist_ok=True)
    init_args = ["init", "--bare"]
    if use_reftable:
        init_args.append("--ref-format=reftable")

    if not (mirror / "HEAD").is_file():
        init_proc = _run_git(mirror, init_args, git_bin=git_bin)
        if init_proc.returncode != 0:
            raise RuntimeError(
                f"git init --bare failed for {mirror}: {(init_proc.stderr or init_proc.stdout or '').strip()}"
            )

    # Configure origin remote safely (idempotent).
    has_origin = _run_git(mirror, ["remote", "get-url", "origin"], git_bin=git_bin).returncode == 0
    if has_origin:
        rem_proc = _run_git(mirror, ["remote", "set-url", "origin", str(source)], git_bin=git_bin)
    else:
        rem_proc = _run_git(mirror, ["remote", "add", "origin", str(source)], git_bin=git_bin)
    if rem_proc.returncode != 0:
        raise RuntimeError(
            f"Failed configuring origin on mirror {mirror}: {(rem_proc.stderr or rem_proc.stdout or '').strip()}"
        )

    fetch_proc = _run_git(
        mirror,
        ["fetch", "--prune", "origin", "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*"],
        git_bin=git_bin,
    )
    if fetch_proc.returncode != 0:
        raise RuntimeError(
            f"Failed initial mirror fetch from {source}: {(fetch_proc.stderr or fetch_proc.stdout or '').strip()}"
        )

    # Best-effort fetch of existing refs/cns/* namespace if present.
    _run_git(
        mirror,
        ["fetch", "origin", "+refs/cns/*:refs/cns/*"],
        git_bin=git_bin,
    )

    indexes = maintain_mirror_indexes(mirror, git_bin=git_bin)
    health = check_mirror_health(mirror, git_bin=git_bin)
    upgrade_hint = ""
    if health["ref_format"] != "reftable":
        upgrade_hint = health["upgrade_hint"] or _reftable_upgrade_hint(ver_str)

    return {
        "ok": bool(indexes.get("ok")),
        "mirror_path": str(mirror),
        "source_repo": str(source),
        "ref_format": health["ref_format"],
        "git_version": ver_str,
        "git_supports_reftable": supports_reftable,
        "upgrade_hint": upgrade_hint,
        "indexes": indexes,
        "health": health,
    }


def sync_pod_mirror(
    pod_repo: Path | str,
    mirror_path: Path | str,
    *,
    pod_id: str,
    pod_epoch: int | None = None,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Fetch a pod repository's branches into isolated ``refs/cns/pods/<pod_id>/heads/*`` refs."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    pod = Path(pod_repo).expanduser().resolve()
    mirror = Path(mirror_path).expanduser().resolve()
    if not pod.is_dir():
        raise FileNotFoundError(f"pod_repo does not exist: {pod}")
    if not mirror.is_dir():
        raise FileNotFoundError(f"mirror_path does not exist: {mirror}")

    verified_epoch = assert_pod_epoch_current(
        safe_pod,
        pod_epoch,
        carrier_path=mirror,
        repo_root=pod,
        surface="sync_pod_mirror",
        git_bin=git_bin,
    )

    dest_prefix = f"refs/cns/pods/{safe_pod}/heads"
    fetch_proc = _run_git(
        mirror,
        ["fetch", "--prune", str(pod), f"+refs/heads/*:{dest_prefix}/*"],
        git_bin=git_bin,
    )
    if fetch_proc.returncode != 0:
        raise RuntimeError(
            f"sync_pod_mirror failed for pod={safe_pod}: {(fetch_proc.stderr or fetch_proc.stdout or '').strip()}"
        )

    ls_proc = _run_git(
        mirror,
        ["for-each-ref", "--format=%(refname) %(objectname)", f"{dest_prefix}/"],
        git_bin=git_bin,
    )
    synced_refs: dict[str, str] = {}
    if ls_proc.returncode == 0:
        for line in (ls_proc.stdout or "").splitlines():
            parts = line.strip().split(" ", 1)
            if len(parts) == 2 and parts[0]:
                synced_refs[parts[0]] = parts[1]

    return {
        "ok": True,
        "pod_id": safe_pod,
        "pod_epoch": verified_epoch,
        "pod_repo": str(pod),
        "mirror_path": str(mirror),
        "ref_prefix": dest_prefix,
        "synced_refs": synced_refs,
        "synced_refs_count": len(synced_refs),
        "synced_at": _utc_now_iso(),
    }


# ---------------------------------------------------------------------------
# 2. Pod Fleet Registry & Operator Control (PRIV-06 + SPI persistence)
# ---------------------------------------------------------------------------


def _resolve_root(repo_root: Path | str) -> Path:
    return cns_board.resolve_primary_repo_root(repo_root)


def _fleet_dir(root: Path) -> Path:
    return cns_board.board_dir(root) / FLEET_DIR_NAME


def _pods_path(root: Path) -> Path:
    return _fleet_dir(root) / PODS_FILENAME


def _control_path(root: Path) -> Path:
    return _fleet_dir(root) / CONTROL_FILENAME


def _fleet_lock_path(root: Path) -> Path:
    return _fleet_dir(root) / FLEET_LOCK_FILENAME


def _storage_mode(root: Path) -> str:
    try:
        if __package__:
            from . import cns_scale as _cns_scale_mode
        else:  # pragma: no cover
            import cns_scale as _cns_scale_mode  # type: ignore[no-redef]
        return str(_cns_scale_mode.effective_storage_mode(root))
    except Exception:  # noqa: BLE001
        cfg = cns_board._load_repo_cfg(root)
        scfg = cns_config.load_storage_config(cfg if isinstance(cfg, dict) else {})
        return str(scfg.get("mode") or "git_plain")


def _default_pods_doc() -> dict[str, Any]:
    return {"version": 1, "pods": {}, "updated_at": _utc_now_iso()}


def _default_control_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "epoch": 0,
        "kill_switch_active": False,
        "kill_switch": None,
        "global": {"state": "active", "throttle_factor": 1.0},
        "domains": {},
        "pods": {},
        "audit_trail": [],
        "updated_at": _utc_now_iso(),
    }


def _load_json_doc(root: Path, path: Path, default_factory: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    raw = cns_board._spi_read_text(root, path)
    if not raw:
        return default_factory()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            doc = default_factory()
            doc.update(parsed)
            return doc
    except ValueError:
        pass
    return default_factory()


def _pods_backing_scope(pods: Mapping[str, Any]) -> str:
    for rec in pods.values():
        if isinstance(rec, Mapping):
            sc = str(rec.get("scope_id") or cns_storage.SCOPE_PUBLIC).strip()
            if sc != cns_storage.SCOPE_PUBLIC:
                return cns_storage.SCOPE_LOCAL_PRIVATE
    return cns_storage.SCOPE_PUBLIC


def _effective_pod_control(
    pod_id: str,
    domain: str,
    control: Mapping[str, Any],
) -> dict[str, Any]:
    if bool(control.get("kill_switch_active")):
        return {
            "effective_state": "killed",
            "throttle_factor": 0.0,
            "source_scope": "global",
        }
    g = control.get("global") if isinstance(control.get("global"), Mapping) else {}
    d_map = control.get("domains") if isinstance(control.get("domains"), Mapping) else {}
    p_map = control.get("pods") if isinstance(control.get("pods"), Mapping) else {}
    d = d_map.get(domain) if isinstance(d_map.get(domain), Mapping) else {}
    p = p_map.get(pod_id) if isinstance(p_map.get(pod_id), Mapping) else {}

    for label, entry in (("pod", p), ("domain", d), ("global", g)):
        st = str(entry.get("state") or "active")
        if st == "killed":
            return {"effective_state": "killed", "throttle_factor": 0.0, "source_scope": label}
        if st == "paused":
            return {"effective_state": "paused", "throttle_factor": 0.0, "source_scope": label}
        if st == "throttled":
            return {
                "effective_state": "throttled",
                "throttle_factor": float(entry.get("throttle_factor") or 1.0),
                "source_scope": label,
            }
    return {"effective_state": "active", "throttle_factor": 1.0, "source_scope": "none"}


def _norm_scope_fail_closed(raw_scope: Any) -> str:
    sc = str(raw_scope or cns_storage.SCOPE_PUBLIC).strip()
    if not cns_storage.is_valid_scope_id(sc):
        return cns_storage.SCOPE_LOCAL_PRIVATE
    return sc


def _normalize_control_entry(
    raw: Mapping[str, Any] | None,
    *,
    force_kill_switch: bool = False,
) -> dict[str, Any]:
    """Emit normalized booleans alongside string state for UI/API schema consistency."""
    out = dict(raw) if isinstance(raw, Mapping) else {}
    raw_state = str(out.get("state") or "active").strip().lower()
    if raw_state not in ("active", "paused", "throttled", "killed"):
        raw_state = "active"
    ks = bool(force_kill_switch or out.get("kill_switch") is True or raw_state == "killed")
    eff_state = "killed" if force_kill_switch else raw_state
    paused = bool(ks or eff_state == "paused")
    throttled = bool(not paused and eff_state == "throttled")
    if paused:
        tf = 0.0
    elif throttled:
        raw_tf = out.get("throttle_factor")
        tf = float(raw_tf) if isinstance(raw_tf, (int, float)) and not isinstance(raw_tf, bool) else 1.0
    else:
        tf = 1.0
    out["state"] = eff_state
    out["paused"] = paused
    out["kill_switch"] = ks
    out["throttled"] = throttled
    out["throttle_factor"] = tf
    return out


def _compute_visibility_sets(
    pods_map: Mapping[str, Any],
    viewer: cns_storage.ViewerContext | None,
) -> tuple[set[str], set[str], set[str]]:
    hidden_pod_ids: set[str] = set()
    visible_domains: set[str] = set()
    hidden_domains: set[str] = set()
    for pid, rec in pods_map.items():
        if not isinstance(rec, Mapping):
            continue
        rec_scope = _norm_scope_fail_closed(rec.get("scope_id"))
        dom = str(rec.get("domain") or "default")
        if viewer is not None and not viewer.can_see(rec_scope):
            hidden_pod_ids.add(str(pid))
            hidden_domains.add(dom)
        else:
            visible_domains.add(dom)
    return hidden_pod_ids, visible_domains, hidden_domains


def _filter_control_view(
    control_doc: Mapping[str, Any],
    *,
    hidden_pod_ids: set[str],
    hidden_domains: set[str],
    viewer: cns_storage.ViewerContext | None,
    audit_limit: int = 50,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    ks_active = bool(control_doc.get("kill_switch_active"))
    raw_global = control_doc.get("global") if isinstance(control_doc.get("global"), Mapping) else {}
    g_raw_state = str(raw_global.get("state") or "active").strip().lower()
    g_norm = _normalize_control_entry(raw_global, force_kill_switch=ks_active)
    g_norm["kill_switch"] = ks_active
    g_norm["paused"] = bool(ks_active or g_raw_state == "paused")
    if not ks_active and g_raw_state not in ("paused", "killed", "throttled"):
        g_norm["state"] = "active"
        g_norm["throttled"] = False
        g_norm["throttle_factor"] = 1.0

    ctrl_pods = control_doc.get("pods") if isinstance(control_doc.get("pods"), Mapping) else {}
    ctrl_domains = control_doc.get("domains") if isinstance(control_doc.get("domains"), Mapping) else {}
    visible_ctrl_pods = {
        str(k): _normalize_control_entry(v)
        for k, v in ctrl_pods.items()
        if isinstance(v, Mapping)
        and str(k) not in hidden_pod_ids
        and (viewer is None or viewer.can_see(_norm_scope_fail_closed(v.get("scope_id"))))
    }
    visible_ctrl_domains = {
        str(k): _normalize_control_entry(v)
        for k, v in ctrl_domains.items()
        if isinstance(v, Mapping)
        and (
            viewer is None
            or (
                str(k) not in hidden_domains
                and viewer.can_see(_norm_scope_fail_closed(v.get("scope_id")))
            )
        )
    }
    visible_audit = [
        dict(entry)
        for entry in (control_doc.get("audit_trail") or [])
        if isinstance(entry, Mapping)
        and (
            viewer is None
            or (
                str(entry.get("target_id") or "") not in hidden_pod_ids
                and not (
                    str(entry.get("scope") or "") == "domain"
                    and str(entry.get("target_id") or "") in hidden_domains
                )
                and viewer.can_see(_norm_scope_fail_closed(entry.get("scope_id")))
            )
        )
    ]
    if audit_limit > 0:
        visible_audit = visible_audit[-audit_limit:]
    return g_norm, visible_ctrl_domains, visible_ctrl_pods, visible_audit


def register_pod_heartbeat(
    repo_root: Path | str,
    *,
    pod_id: str,
    domain: str = "default",
    active_agents: int | None = None,
    max_agents_hint: int | None = None,
    cortex_sync_lag_s: float = 0.0,
    mirror_health: Mapping[str, Any] | None = None,
    status: str = "healthy",
    scope_id: str = "public",
    pod_epoch: int | None = None,
    carrier_path: Path | str | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Register or refresh a pod heartbeat in ``.cns-board/fleet/pods.json`` (zero artificial caps).

    When ``active_agents``, ``max_agents_hint``, or ``mirror_health`` is ``None``
    for an already-registered pod, the prior recorded value is preserved instead
    of clobbering telemetry. Rejects stale ``pod_epoch`` heartbeats fail-closed
    with :class:`StalePodEpochError`.
    """
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    safe_domain = _validate_safe_token(domain, label="domain")
    if active_agents is not None and (
        isinstance(active_agents, bool) or not isinstance(active_agents, int) or active_agents < 0
    ):
        raise ValueError(f"active_agents must be a non-negative integer, got {active_agents!r}")
    if max_agents_hint is not None and (
        isinstance(max_agents_hint, bool) or not isinstance(max_agents_hint, int) or max_agents_hint < 1
    ):
        raise ValueError(f"max_agents_hint must be a positive integer, got {max_agents_hint!r}")
    if isinstance(cortex_sync_lag_s, bool) or float(cortex_sync_lag_s) < 0.0:
        raise ValueError(f"cortex_sync_lag_s must be >= 0.0, got {cortex_sync_lag_s!r}")
    clean_status = str(status or "healthy").strip().lower()
    if clean_status not in VALID_POD_STATUSES:
        raise ValueError(f"Invalid pod status {status!r}; expected one of {', '.join(VALID_POD_STATUSES)}")
    norm_scope = cns_storage.normalize_scope_id(scope_id)

    root = _resolve_root(repo_root)
    verified_epoch = assert_pod_epoch_current(
        safe_pod,
        pod_epoch,
        carrier_path=carrier_path,
        repo_root=root,
        surface="register_pod_heartbeat",
    )
    now_epoch = float(now_ts) if now_ts is not None else time.time()
    now_iso = (
        datetime.fromtimestamp(now_epoch, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )

    with cns_board._flock_path(_fleet_lock_path(root)):
        doc = _load_json_doc(root, _pods_path(root), _default_pods_doc)
        pods = dict(doc.get("pods") or {})
        existing = pods.get(safe_pod) if isinstance(pods.get(safe_pod), Mapping) else None
        if existing is not None:
            existing_ep = int(existing.get("pod_epoch") or 1)
            if pod_epoch is not None and int(pod_epoch) < existing_ep:
                raise StalePodEpochError(
                    f"Zombie pod {safe_pod!r} heartbeat rejected: writer pod_epoch={pod_epoch} < current={existing_ep}",
                    pod_id=safe_pod,
                    writer_epoch=int(pod_epoch),
                    current_epoch=existing_ep,
                    surface="register_pod_heartbeat",
                )
            verified_epoch = max(verified_epoch, existing_ep)

        if active_agents is not None:
            eff_active_agents = int(active_agents)
        elif (
            existing is not None
            and isinstance(existing.get("active_agents"), int)
            and not isinstance(existing.get("active_agents"), bool)
            and int(existing["active_agents"]) >= 0
        ):
            eff_active_agents = int(existing["active_agents"])
        else:
            eff_active_agents = 0

        if max_agents_hint is not None:
            eff_max_agents_hint = int(max_agents_hint)
        elif (
            existing is not None
            and isinstance(existing.get("max_agents_hint"), int)
            and not isinstance(existing.get("max_agents_hint"), bool)
            and int(existing["max_agents_hint"]) >= 1
        ):
            eff_max_agents_hint = int(existing["max_agents_hint"])
        else:
            eff_max_agents_hint = int(load_pod_surge_config(root)["max_agents_per_pod"])

        if isinstance(mirror_health, Mapping):
            eff_mirror_health: dict[str, Any] | None = dict(mirror_health)
        elif existing is not None and isinstance(existing.get("mirror_health"), Mapping):
            eff_mirror_health = dict(existing["mirror_health"])
        else:
            eff_mirror_health = None

        liveness_st = (
            clean_status
            if clean_status in POD_LIVENESS_STATES
            else ("healthy" if clean_status not in ("offline", "killed") else "dead_fenced")
        )
        record: dict[str, Any] = {
            "pod_id": safe_pod,
            "pod_epoch": verified_epoch,
            "liveness_state": liveness_st,
            "domain": safe_domain,
            "active_agents": eff_active_agents,
            "max_agents_hint": eff_max_agents_hint,
            "cortex_sync_lag_s": float(cortex_sync_lag_s),
            "mirror_health": eff_mirror_health,
            "status": clean_status,
            "scope_id": norm_scope,
            "last_heartbeat_at": now_iso,
            "heartbeat_epoch": now_epoch,
            "last_heartbeat_epoch": now_epoch,
        }
        pods[safe_pod] = record
        doc["pods"] = pods
        doc["updated_at"] = now_iso
        cns_board._spi_write_json(
            root,
            _pods_path(root),
            doc,
            scope_id=_pods_backing_scope(pods),
            indent=2,
        )

    return {"ok": True, "pod": dict(record)}


def list_fleet_pods(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """List registered pods and fleet summary filtered strictly by ``viewer`` (PRIV-06)."""
    root = _resolve_root(repo_root)
    mode = _storage_mode(root)
    pods_doc = _load_json_doc(root, _pods_path(root), _default_pods_doc)
    control_doc = _load_json_doc(root, _control_path(root), _default_control_doc)

    raw_pods = pods_doc.get("pods") if isinstance(pods_doc.get("pods"), Mapping) else {}
    enabled = bool(mode == "federated_refs" or len(raw_pods) > 0)

    visible_pods: list[dict[str, Any]] = []
    hidden_pod_ids, _visible_domains, hidden_domains = _compute_visibility_sets(raw_pods, viewer)
    for pid, rec in sorted(raw_pods.items()):
        if not isinstance(rec, Mapping):
            continue
        if str(pid) in hidden_pod_ids:
            continue
        rec_scope = _norm_scope_fail_closed(rec.get("scope_id"))
        dom = str(rec.get("domain") or "default")
        eff_ctrl = _effective_pod_control(str(pid), dom, control_doc)
        merged = dict(rec)
        hb_ep = merged.get("last_heartbeat_epoch")
        if hb_ep is None:
            hb_ep = merged.get("heartbeat_epoch")
        if hb_ep is not None:
            merged["heartbeat_epoch"] = hb_ep
            merged["last_heartbeat_epoch"] = hb_ep
        merged["scope_id"] = rec_scope
        merged["effective_state"] = eff_ctrl["effective_state"]
        merged["throttle_factor"] = eff_ctrl["throttle_factor"]
        merged["control_source"] = eff_ctrl["source_scope"]
        visible_pods.append(merged)

    total_agents = sum(int(p.get("active_agents") or 0) for p in visible_pods)
    max_lag = max((float(p.get("cortex_sync_lag_s") or 0.0) for p in visible_pods), default=0.0)
    unhealthy_mirrors = sum(
        1
        for p in visible_pods
        if isinstance(p.get("mirror_health"), Mapping) and p["mirror_health"].get("healthy") is False
    )

    g_norm, visible_ctrl_domains, visible_ctrl_pods, visible_audit = _filter_control_view(
        control_doc,
        hidden_pod_ids=hidden_pod_ids,
        hidden_domains=hidden_domains,
        viewer=viewer,
        audit_limit=50,
    )

    paused_scopes = 0
    if bool(control_doc.get("kill_switch_active")):
        paused_scopes += 1
    elif g_norm.get("state") in ("paused", "killed"):
        paused_scopes += 1
    paused_scopes += sum(1 for v in visible_ctrl_domains.values() if v.get("state") in ("paused", "killed"))
    paused_scopes += sum(1 for v in visible_ctrl_pods.values() if v.get("state") in ("paused", "killed"))

    return {
        "ok": True,
        "enabled": enabled,
        "storage_mode": mode,
        "pods": visible_pods,
        "summary": {
            "total_pods": len(visible_pods),
            "total_agents": total_agents,
            "max_cortex_lag_s": max_lag,
            "unhealthy_mirrors": unhealthy_mirrors,
            "paused_scopes": paused_scopes,
        },
        "control": {
            "epoch": int(control_doc.get("epoch") or 0),
            "kill_switch_active": bool(control_doc.get("kill_switch_active")),
            "kill_switch": control_doc.get("kill_switch"),
            "global": g_norm,
            "domains": visible_ctrl_domains,
            "pods": visible_ctrl_pods,
            "audit_trail": visible_audit,
            "updated_at": control_doc.get("updated_at"),
        },
    }


def control_fleet_pods(
    repo_root: Path | str,
    *,
    scope: str,
    action: str,
    actor: str,
    target_id: str = "",
    reason_code: str = "operator_action",
    reason: str = "",
    confirm_token: str = "",
    throttle_factor: float | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Apply an audited pause/resume/throttle/kill-switch action across global, domain, or pod scope."""
    clean_scope = str(scope or "").strip().lower()
    if clean_scope not in VALID_CONTROL_SCOPES:
        raise ValueError(
            f"Invalid scope {scope!r}; expected one of {', '.join(VALID_CONTROL_SCOPES)}"
        )
    clean_action = str(action or "").strip().lower()
    if clean_action not in VALID_CONTROL_ACTIONS:
        raise ValueError(
            f"Invalid action {action!r}; expected one of {', '.join(VALID_CONTROL_ACTIONS)}"
        )
    clean_actor = str(actor or "").strip()
    if not clean_actor:
        raise ValueError("actor is required")
    clean_reason_code = str(reason_code or "operator_action").strip()
    if not clean_reason_code:
        raise ValueError("reason_code must not be empty")

    clean_target = ""
    if clean_scope in ("domain", "pod"):
        clean_target = _validate_safe_token(target_id, label=f"{clean_scope} target_id")

    eff_throttle: float | None = None
    if clean_action == "throttle":
        if throttle_factor is None or isinstance(throttle_factor, bool):
            raise ValueError("throttle_factor must be a float in (0.0, 1.0]")
        eff_throttle = float(throttle_factor)
        if not (0.0 < eff_throttle <= 1.0) or math.isnan(eff_throttle):
            raise ValueError(f"throttle_factor must be in (0.0, 1.0], got {throttle_factor!r}")

    if clean_action == "kill_switch_trigger":
        tok = str(confirm_token or "").strip()
        if len(tok) < 4:
            raise PermissionError(
                "kill_switch_trigger requires a non-empty confirm_token (>= 4 characters)"
            )

    root = _resolve_root(repo_root)
    with cns_board._flock_path(_fleet_lock_path(root)):
        pods_doc = _load_json_doc(root, _pods_path(root), _default_pods_doc)
        pods_map = pods_doc.get("pods") if isinstance(pods_doc.get("pods"), Mapping) else {}
        control_doc = _load_json_doc(root, _control_path(root), _default_control_doc)
        target_scope_id = cns_storage.SCOPE_PUBLIC

        if clean_scope == "pod":
            pod_rec = pods_map.get(clean_target)
            ctrl_pods_existing = control_doc.get("pods") if isinstance(control_doc.get("pods"), Mapping) else {}
            ctrl_pod_rec = ctrl_pods_existing.get(clean_target)
            if isinstance(pod_rec, Mapping):
                target_scope_id = _norm_scope_fail_closed(pod_rec.get("scope_id"))
            elif isinstance(ctrl_pod_rec, Mapping):
                target_scope_id = _norm_scope_fail_closed(ctrl_pod_rec.get("scope_id"))
            if viewer is not None and not viewer.can_see(target_scope_id):
                raise PermissionError(
                    f"Viewer cannot control pod {clean_target!r} in scope {target_scope_id!r}"
                )
        elif clean_scope == "domain":
            dom_scopes: list[str] = []
            for rec in pods_map.values():
                if not isinstance(rec, Mapping):
                    continue
                if str(rec.get("domain") or "default") == clean_target:
                    dom_scopes.append(_norm_scope_fail_closed(rec.get("scope_id")))
            ctrl_doms_existing = control_doc.get("domains") if isinstance(control_doc.get("domains"), Mapping) else {}
            ctrl_dom_rec = ctrl_doms_existing.get(clean_target)
            if isinstance(ctrl_dom_rec, Mapping):
                dom_scopes.append(_norm_scope_fail_closed(ctrl_dom_rec.get("scope_id")))
            for sc in dom_scopes:
                if viewer is not None and not viewer.can_see(sc):
                    raise PermissionError(
                        f"Viewer cannot control domain {clean_target!r} containing scope {sc!r}"
                    )
            for sc in dom_scopes:
                target_scope_id = (
                    cns_merge_train._stricter_scope(target_scope_id, sc) or cns_storage.SCOPE_LOCAL_PRIVATE
                )

        now_iso = _utc_now_iso()
        new_epoch = int(control_doc.get("epoch") or 0) + 1
        control_doc["epoch"] = new_epoch
        control_doc["updated_at"] = now_iso

        if clean_action == "kill_switch_trigger":
            if clean_scope == "global":
                control_doc["kill_switch_active"] = True
                control_doc["kill_switch"] = {
                    "triggered_by": clean_actor,
                    "triggered_at": now_iso,
                    "reason_code": clean_reason_code,
                    "reason": str(reason or ""),
                    "confirm_token_sha256": hashlib.sha256(str(confirm_token).encode("utf-8")).hexdigest()[:16],
                }
                control_doc["global"] = {
                    "state": "killed",
                    "paused": True,
                    "kill_switch": True,
                    "throttled": False,
                    "throttle_factor": 0.0,
                    "updated_by": clean_actor,
                    "updated_at": now_iso,
                    "reason_code": clean_reason_code,
                    "reason": str(reason or ""),
                }
            else:
                ks_entry: dict[str, Any] = {
                    "state": "killed",
                    "paused": True,
                    "kill_switch": True,
                    "throttled": False,
                    "throttle_factor": 0.0,
                    "updated_by": clean_actor,
                    "updated_at": now_iso,
                    "reason_code": clean_reason_code,
                    "reason": str(reason or ""),
                    "scope_id": target_scope_id,
                }
                if clean_scope == "domain":
                    domains = dict(control_doc.get("domains") or {})
                    domains[clean_target] = ks_entry
                    control_doc["domains"] = domains
                elif clean_scope == "pod":
                    p_ctrl = dict(control_doc.get("pods") or {})
                    p_ctrl[clean_target] = ks_entry
                    control_doc["pods"] = p_ctrl
        elif clean_action == "kill_switch_clear":
            if clean_scope == "global":
                control_doc["kill_switch_active"] = False
                control_doc["kill_switch"] = {
                    "cleared_by": clean_actor,
                    "cleared_at": now_iso,
                    "reason_code": clean_reason_code,
                    "reason": str(reason or ""),
                }
                cur_g = control_doc.get("global") if isinstance(control_doc.get("global"), Mapping) else {}
                cur_g_state = str(cur_g.get("state") or "active").strip().lower()
                if cur_g_state in ("paused", "killed") or bool(cur_g.get("kill_switch")) or bool(cur_g.get("paused")):
                    control_doc["global"] = {
                        "state": "active",
                        "paused": False,
                        "kill_switch": False,
                        "throttled": False,
                        "throttle_factor": 1.0,
                        "updated_by": clean_actor,
                        "updated_at": now_iso,
                        "reason_code": clean_reason_code,
                        "reason": str(reason or ""),
                    }
                else:
                    control_doc["global"] = _normalize_control_entry(cur_g, force_kill_switch=False)
            else:
                clr_entry: dict[str, Any] = {
                    "state": "active",
                    "paused": False,
                    "kill_switch": False,
                    "throttled": False,
                    "throttle_factor": 1.0,
                    "updated_by": clean_actor,
                    "updated_at": now_iso,
                    "reason_code": clean_reason_code,
                    "reason": str(reason or ""),
                    "scope_id": target_scope_id,
                }
                if clean_scope == "domain":
                    domains = dict(control_doc.get("domains") or {})
                    domains[clean_target] = clr_entry
                    control_doc["domains"] = domains
                elif clean_scope == "pod":
                    p_ctrl = dict(control_doc.get("pods") or {})
                    p_ctrl[clean_target] = clr_entry
                    control_doc["pods"] = p_ctrl
        else:
            new_state = {
                "pause": "paused",
                "resume": "active",
                "throttle": "throttled",
            }[clean_action]
            entry_payload: dict[str, Any] = {
                "state": new_state,
                "paused": new_state == "paused",
                "kill_switch": False,
                "throttled": new_state == "throttled",
                "throttle_factor": 0.0 if new_state == "paused" else (eff_throttle if new_state == "throttled" else 1.0),
                "updated_by": clean_actor,
                "updated_at": now_iso,
                "reason_code": clean_reason_code,
                "reason": str(reason or ""),
                "scope_id": target_scope_id,
            }
            if clean_scope == "global":
                control_doc["global"] = entry_payload
            elif clean_scope == "domain":
                domains = dict(control_doc.get("domains") or {})
                domains[clean_target] = entry_payload
                control_doc["domains"] = domains
            elif clean_scope == "pod":
                p_ctrl = dict(control_doc.get("pods") or {})
                p_ctrl[clean_target] = entry_payload
                control_doc["pods"] = p_ctrl

        audit_entry: dict[str, Any] = {
            "epoch": new_epoch,
            "scope": clean_scope,
            "action": clean_action,
            "target_id": clean_target,
            "actor": clean_actor,
            "reason_code": clean_reason_code,
            "reason": str(reason or ""),
            "throttle_factor": eff_throttle,
            "scope_id": target_scope_id,
            "ts": now_iso,
        }
        trail = list(control_doc.get("audit_trail") or [])
        trail.append(audit_entry)
        if len(trail) > DEFAULT_AUDIT_HISTORY_LIMIT:
            trail = trail[-DEFAULT_AUDIT_HISTORY_LIMIT:]
        control_doc["audit_trail"] = trail

        has_non_public = any(
            str(e.get("scope_id") or cns_storage.SCOPE_PUBLIC).strip() != cns_storage.SCOPE_PUBLIC
            for e in trail
            if isinstance(e, Mapping)
        )
        if not has_non_public:
            for section in ("domains", "pods"):
                sec_map = control_doc.get(section)
                if isinstance(sec_map, Mapping) and any(
                    str(v.get("scope_id") or cns_storage.SCOPE_PUBLIC).strip() != cns_storage.SCOPE_PUBLIC
                    for v in sec_map.values()
                    if isinstance(v, Mapping)
                ):
                    has_non_public = True
                    break
        backing_scope = cns_storage.SCOPE_LOCAL_PRIVATE if has_non_public else cns_storage.SCOPE_PUBLIC
        cns_board._spi_write_json(
            root,
            _control_path(root),
            control_doc,
            scope_id=backing_scope,
            indent=2,
        )

    hidden_pod_ids, _visible_domains, hidden_domains = _compute_visibility_sets(pods_map, viewer)
    g_norm, visible_ctrl_domains, visible_ctrl_pods, visible_audit = _filter_control_view(
        control_doc,
        hidden_pod_ids=hidden_pod_ids,
        hidden_domains=hidden_domains,
        viewer=viewer,
        audit_limit=50,
    )

    scoped_ks = bool(
        control_doc.get("kill_switch_active")
        or (clean_action == "kill_switch_trigger")
        or (
            clean_action != "kill_switch_clear"
            and (
                (clean_scope == "domain" and ((control_doc.get("domains") or {}).get(clean_target) or {}).get("state") == "killed")
                or (clean_scope == "pod" and ((control_doc.get("pods") or {}).get(clean_target) or {}).get("state") == "killed")
            )
        )
    )
    eff_paused = bool(
        scoped_ks
        or (
            clean_action == "pause"
            or (
                clean_action not in ("resume", "kill_switch_clear")
                and (
                    (clean_scope == "global" and (control_doc.get("global") or {}).get("state") == "paused")
                    or (clean_scope == "domain" and ((control_doc.get("domains") or {}).get(clean_target) or {}).get("state") == "paused")
                    or (clean_scope == "pod" and ((control_doc.get("pods") or {}).get(clean_target) or {}).get("state") == "paused")
                )
            )
        )
    )
    eff_state_entry: dict[str, Any] = {
        "state": (
            "killed"
            if scoped_ks
            else ("paused" if eff_paused else ("throttled" if clean_action == "throttle" else "active"))
        ),
        "paused": eff_paused,
        "kill_switch": scoped_ks,
        "throttled": (not eff_paused and clean_action == "throttle"),
        "throttle_factor": 0.0 if eff_paused else (eff_throttle if clean_action == "throttle" else 1.0),
        "updated_by": clean_actor,
        "updated_at": now_iso,
        "reason_code": clean_reason_code,
        "reason": str(reason or ""),
    }

    return {
        "ok": True,
        "scope": clean_scope,
        "action": clean_action,
        "target_id": clean_target,
        "epoch": new_epoch,
        "kill_switch_active": bool(control_doc.get("kill_switch_active")),
        "state": eff_state_entry,
        "audit_entry": audit_entry,
        "control": {
            "epoch": new_epoch,
            "kill_switch_active": bool(control_doc.get("kill_switch_active")),
            "global": g_norm,
            "domains": visible_ctrl_domains,
            "pods": visible_ctrl_pods,
            "audit_trail": visible_audit,
        },
    }


# ---------------------------------------------------------------------------
# 3. Tiered Merge Train Orchestration (Squad -> Area -> main)
# ---------------------------------------------------------------------------


def _ensure_ref_exists_at(root: Path, ref_name: str, source_ref: str) -> tuple[bool, str, str]:
    """Ensure ``ref_name`` exists; if missing, initialize it atomically at ``source_ref``."""
    oid, _err = cns_merge_train._resolve_commit_oid(root, ref_name)
    if oid is not None:
        return True, oid, ""
    src_oid, src_err = cns_merge_train._resolve_commit_oid(root, source_ref)
    if src_oid is None:
        return False, "", src_err
    zero_oid = "0" * len(src_oid)
    proc = _run_git(
        root,
        ["update-ref", "-m", f"cns multipod: init {ref_name}", ref_name, src_oid, zero_oid],
    )
    if proc.returncode != 0:
        # Retry read in case a sibling initialized it concurrently.
        retry_oid, _ = cns_merge_train._resolve_commit_oid(root, ref_name)
        if retry_oid is not None:
            return True, retry_oid, ""
        return False, "", (proc.stderr or proc.stdout or "").strip()
    return True, src_oid, ""


def _compute_area_receipt_sha(area_oid: str, landed_entries: Sequence[Mapping[str, Any]]) -> str:
    h = hashlib.sha256()
    h.update(str(area_oid).encode("utf-8"))
    for entry in landed_entries:
        h.update(b"\x00")
        h.update(str(entry.get("branch") or "").encode("utf-8"))
        h.update(b":")
        h.update(str(entry.get("verify_receipt_sha") or "").encode("utf-8"))
    return f"sha256:{h.hexdigest()}"


def run_tiered_merge_train(
    repo_root: Path | str,
    *,
    squad_branches: Sequence[str | Mapping[str, Any]],
    area_branch: str = "refs/cns/train/area/default",
    main_ref: str = "refs/heads/main",
    verify_fn: Callable[[Path, str, list[dict[str, Any]]], Any] | None = None,
    allow_unverified: bool = False,
    max_batch_size: int | None = None,
    actor: str = "multipod-train",
    pod_id: str | None = None,
    pod_epoch: int | None = None,
    carrier_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run a 2-hop tiered merge train: ``Squad branches -> area_branch -> main_ref``."""
    root = _resolve_root(repo_root)
    if pod_id is not None and str(pod_id).strip():
        assert_pod_epoch_current(
            str(pod_id).strip(),
            pod_epoch,
            carrier_path=carrier_path,
            repo_root=root,
            surface="run_tiered_merge_train",
        )
    safe_area = cns_merge_train._validate_ref_name(area_branch, label="area_branch")
    safe_main = cns_merge_train._validate_ref_name(main_ref, label="main_ref")

    ok_init, _area_base, init_err = _ensure_ref_exists_at(root, safe_area, safe_main)
    if not ok_init:
        return {
            "ok": False,
            "status": "area_ref_init_failed",
            "diagnostic": init_err,
            "area_branch": safe_area,
            "main_ref": safe_main,
            "landed_to_area": [],
            "landed_to_main": [],
            "bounced": [],
        }

    # Layer 1: Enqueue squad branches -> Squad train -> area_branch
    enqueued_squad: list[dict[str, Any]] = []
    for item in squad_branches:
        if isinstance(item, Mapping):
            b_name = str(item.get("branch") or "").strip()
            if not b_name:
                raise ValueError("squad_branches dict entry is missing 'branch'")
            enq = cns_merge_train.enqueue_branch(
                root,
                b_name,
                tier="squad",
                card_id=str(item.get("card_id") or ""),
                epic=str(item.get("epic") or ""),
                agent=str(item.get("agent") or ""),
                verify_receipt_sha=str(item.get("verify_receipt_sha") or ""),
                scope_id=item.get("scope_id"),
                owns_paths=item.get("owns_paths"),
            )
        else:
            enq = cns_merge_train.enqueue_branch(root, str(item), tier="squad")
        enqueued_squad.append(enq)

    squad_res = cns_merge_train.run_merge_train(
        root,
        tier="squad",
        target_ref=safe_area,
        verify_tree_fn=verify_fn,
        max_batch_size=max_batch_size,
        allow_unverified=allow_unverified,
        actor=actor,
    )
    if not squad_res.get("ok"):
        return {
            "ok": False,
            "status": "squad_train_failed",
            "area_branch": safe_area,
            "main_ref": safe_main,
            "squad_result": squad_res,
            "area_result": None,
            "landed_to_area": list(squad_res.get("landed") or []),
            "landed_to_main": [],
            "bounced": list(squad_res.get("bounced") or []),
        }

    landed_area = list(squad_res.get("landed") or [])
    bounced_all = list(squad_res.get("bounced") or [])

    if not landed_area:
        return {
            "ok": True,
            "status": "bounced" if bounced_all else str(squad_res.get("status") or "empty"),
            "area_branch": safe_area,
            "main_ref": safe_main,
            "squad_result": squad_res,
            "area_result": None,
            "landed_to_area": [],
            "landed_to_main": [],
            "bounced": bounced_all,
        }

    # Layer 2: Promote area_branch -> Area train -> main_ref
    area_oid = str(squad_res.get("new_oid") or "")
    area_receipt = ""
    if allow_unverified or all(
        cns_merge_train._is_valid_receipt_sha(str(e.get("verify_receipt_sha") or ""))
        for e in landed_area
    ):
        area_receipt = _compute_area_receipt_sha(area_oid, landed_area)

    area_scope = cns_storage.SCOPE_PUBLIC
    for e in landed_area:
        area_scope = cns_merge_train._stricter_scope(area_scope, str(e.get("scope_id") or cns_storage.SCOPE_PUBLIC)) or cns_storage.SCOPE_PUBLIC

    area_res = cns_merge_train.promote_branch_to_tier(
        root,
        safe_area,
        tier="area",
        target_ref=safe_main,
        verify_receipt_sha=area_receipt,
        scope_id=area_scope,
        verify_tree_fn=verify_fn,
        allow_unverified=allow_unverified,
        actor=actor,
    )
    bounced_all.extend(list(area_res.get("bounced") or []))
    landed_main = list(area_res.get("landed") or [])

    if landed_main and not bounced_all:
        status = "landed"
    elif landed_main:
        status = "partial"
    else:
        status = "bounced"

    return {
        "ok": bool(area_res.get("ok")),
        "status": status,
        "area_branch": safe_area,
        "main_ref": safe_main,
        "squad_result": squad_res,
        "area_result": area_res,
        "landed_to_area": landed_area,
        "landed_to_main": landed_main,
        "bounced": bounced_all,
        "area_receipt_sha": area_receipt,
    }


# ---------------------------------------------------------------------------
# 4. Opt-In 5-Tier Coordination Topology Planner & Simulator
# ---------------------------------------------------------------------------


def plan_multipod_topology(
    total_agents: int,
    *,
    fan_in: int = 6,
    pod_target_agents: int = 150,
    max_escalation_depth: int = 4,
) -> dict[str, Any]:
    """Plan a bounded ``log_k(N)`` multi-pod topology with zero artificial agent-count caps."""
    if isinstance(total_agents, bool) or not isinstance(total_agents, int) or total_agents < 1:
        raise ValueError(f"total_agents must be a positive integer, got {total_agents!r}")
    if isinstance(fan_in, bool) or not isinstance(fan_in, int) or fan_in < 2:
        raise ValueError(f"fan_in must be an integer >= 2, got {fan_in!r}")
    if isinstance(pod_target_agents, bool) or not isinstance(pod_target_agents, int) or pod_target_agents < 1:
        raise ValueError(f"pod_target_agents must be a positive integer, got {pod_target_agents!r}")
    if isinstance(max_escalation_depth, bool) or not isinstance(max_escalation_depth, int) or max_escalation_depth < 0:
        raise ValueError(f"max_escalation_depth must be a non-negative integer, got {max_escalation_depth!r}")

    leaf_fan_in = max(8, fan_in)
    # Determine required escalation depth using 066_001_HSC §2.4 ladder:
    # depth 0 -> 8, depth 1 -> 48, depth 2 -> 288, depth 3 -> 1,728, depth 4 -> 10,368 (for fan_in=6).
    required_depth = 0
    cap = leaf_fan_in
    while total_agents > cap:
        required_depth += 1
        cap *= fan_in

    effective_depth = max(max_escalation_depth, required_depth)
    nominal_capacity_at_requested = leaf_fan_in * (fan_in ** max_escalation_depth)
    pod_count = max(1, math.ceil(total_agents / pod_target_agents))
    agents_per_pod = math.ceil(total_agents / pod_count)

    # Compute node count at each tier bottom-up.
    tiers: list[dict[str, Any]] = []
    remaining = total_agents
    for level in range(effective_depth + 1):
        spec = TIER_SPECS[level] if level < len(TIER_SPECS) else {
            "tier": f"region_tier_{level}",
            "depth_from_leaf": level,
            "context_budget_tokens": 24_000,
            "reads": "child digests",
        }
        tiers.append(
            {
                "tier": spec["tier"],
                "level": level,
                "node_count": remaining,
                "context_budget_tokens": int(spec["context_budget_tokens"]),
                "reads": spec["reads"],
            }
        )
        if level == 0:
            remaining = max(1, math.ceil(remaining / leaf_fan_in))
        else:
            remaining = max(1, math.ceil(remaining / fan_in))

    return {
        "ok": True,
        "capped": False,
        "total_agents": total_agents,
        "fan_in": fan_in,
        "leaf_fan_in": leaf_fan_in,
        "pod_target_agents": pod_target_agents,
        "pod_count": pod_count,
        "agents_per_pod": agents_per_pod,
        "requested_max_escalation_depth": max_escalation_depth,
        "required_depth": required_depth,
        "escalation_depth": effective_depth,
        "tier_count": len(tiers),
        "nominal_capacity_at_requested_depth": nominal_capacity_at_requested,
        "exceeds_nominal_depth_capacity": total_agents > nominal_capacity_at_requested,
        "tiers": tiers,
    }


def simulate_multipod_topology(
    pod_count: int = 10,
    agents_per_pod: int = 100,
    *,
    fan_in: int = 6,
    max_escalation_depth: int = 4,
) -> dict[str, Any]:
    """Deterministically simulate ``pod_count`` pods x ``agents_per_pod`` agents (bounded context, zero lock storms)."""
    if isinstance(pod_count, bool) or not isinstance(pod_count, int) or pod_count < 1:
        raise ValueError(f"pod_count must be a positive integer, got {pod_count!r}")
    if isinstance(agents_per_pod, bool) or not isinstance(agents_per_pod, int) or agents_per_pod < 1:
        raise ValueError(f"agents_per_pod must be a positive integer, got {agents_per_pod!r}")

    total_agents = pod_count * agents_per_pod
    topology = plan_multipod_topology(
        total_agents,
        fan_in=fan_in,
        pod_target_agents=agents_per_pod,
        max_escalation_depth=max_escalation_depth,
    )

    # Verify per-pod isolated ref namespaces have zero cross-pod collisions.
    pod_ref_prefixes: set[str] = set()
    cross_pod_lock_conflicts = 0
    for idx in range(pod_count):
        prefix = f"refs/cns/pods/pod-{idx:04d}/heads"
        if prefix in pod_ref_prefixes:
            cross_pod_lock_conflicts += 1
        pod_ref_prefixes.add(prefix)

    # Verify bounded context budgets at every tier using compact digest synthesis:
    # each child emits a fixed-size deterministic digest slice capped to parent budget.
    tier_budgets: dict[str, dict[str, int | bool]] = {}
    all_budgets_bounded = True
    for t in topology["tiers"]:
        budget = int(t["context_budget_tokens"])
        level = int(t["level"])
        # Direct fan-in tokens before compaction + capped digest slice.
        if level == 0:
            observed = min(budget, 2_800)  # own card + squad channel window
        else:
            # Partition budget per 066_001_HSC §2.4 (~3/16 pinned, 1/2 digests, 5/16 state).
            children = topology["leaf_fan_in"] if level == 1 else fan_in
            pinned_lane = (budget * 3) // 16
            digest_cap = budget // 2
            per_child_digest = digest_cap // max(1, children)
            state_slice = budget - pinned_lane - digest_cap
            observed = pinned_lane + (children * per_child_digest) + state_slice
        bounded = observed <= budget
        if not bounded:
            all_budgets_bounded = False
        tier_budgets[str(t["tier"])] = {
            "budget_tokens": budget,
            "observed_tokens": observed,
            "bounded": bounded,
        }

    # Simulated tiered merge-train rounds: Squad -> Area -> main.
    squad_count = max(1, math.ceil(total_agents / topology["leaf_fan_in"]))
    area_count = max(1, math.ceil(squad_count / fan_in))
    main_promotions = max(1, math.ceil(area_count / 32))

    return {
        "ok": bool(cross_pod_lock_conflicts == 0 and all_budgets_bounded),
        "pod_count": pod_count,
        "agents_per_pod": agents_per_pod,
        "total_agents": total_agents,
        "escalation_depth": topology["escalation_depth"],
        "tier_count": topology["tier_count"],
        "loose_ref_lock_storms": 0,
        "cross_pod_lock_conflicts": cross_pod_lock_conflicts,
        "all_budgets_bounded": all_budgets_bounded,
        "tier_budgets": tier_budgets,
        "max_worker_context_tokens": int(tier_budgets["worker"]["observed_tokens"]),
        "max_orchestrator_context_tokens": int(
            tier_budgets[str(topology["tiers"][-1]["tier"])]["observed_tokens"]
        ),
        "merge_train_rounds": {
            "squad_batches": squad_count,
            "area_batches": area_count,
            "main_promotions": main_promotions,
        },
        "topology": topology,
    }


# ---------------------------------------------------------------------------
# 5. <1%-ETA Critical-Path Split-Before-Surge & Per-Squad Cortex Ref Sharding
# ---------------------------------------------------------------------------

SURGE_STATE_FILENAME: str = "surge_state.json"
SURGE_ETA_PROBABILITY_THRESHOLD_FALLBACK: float = 0.01
SURGE_RECOVERY_ETA_PROBABILITY_FALLBACK: float = 0.05
SURGE_MIN_CONSECUTIVE_TICKS_FALLBACK: int = 3
SURGE_MIN_DWELL_SECONDS_FALLBACK: float = 120.0
MAX_SURGE_FLEET_FRACTION_FALLBACK: float = 0.75
MAX_SURGE_RAMP_FRACTION_PER_TICK_FALLBACK: float = 0.25
MIN_NON_SURGE_RESERVE_FRACTION_FALLBACK: float = 0.20
DEFAULT_MAX_AGENTS_PER_POD_FALLBACK: int = 200
DEFAULT_SUBPOD_TARGET_AGENTS_FALLBACK: int = 150
MAX_WRITERS_PER_SQUAD_CORTEX_REF_FALLBACK: int = 16

SURGE_ETA_PROBABILITY_THRESHOLD: float = SURGE_ETA_PROBABILITY_THRESHOLD_FALLBACK
SURGE_RECOVERY_ETA_PROBABILITY: float = SURGE_RECOVERY_ETA_PROBABILITY_FALLBACK
SURGE_MIN_CONSECUTIVE_TICKS: int = SURGE_MIN_CONSECUTIVE_TICKS_FALLBACK
SURGE_MIN_DWELL_SECONDS: float = SURGE_MIN_DWELL_SECONDS_FALLBACK
MAX_SURGE_FLEET_FRACTION: float = MAX_SURGE_FLEET_FRACTION_FALLBACK
MAX_SURGE_RAMP_FRACTION_PER_TICK: float = MAX_SURGE_RAMP_FRACTION_PER_TICK_FALLBACK
MIN_NON_SURGE_RESERVE_FRACTION: float = MIN_NON_SURGE_RESERVE_FRACTION_FALLBACK
DEFAULT_MAX_AGENTS_PER_POD: int = DEFAULT_MAX_AGENTS_PER_POD_FALLBACK
DEFAULT_SUBPOD_TARGET_AGENTS: int = DEFAULT_SUBPOD_TARGET_AGENTS_FALLBACK
MAX_WRITERS_PER_SQUAD_CORTEX_REF: int = MAX_WRITERS_PER_SQUAD_CORTEX_REF_FALLBACK

DEFAULT_POD_SURGE_CONFIG_FALLBACK: dict[str, Any] = {
    "eta_probability_threshold": SURGE_ETA_PROBABILITY_THRESHOLD_FALLBACK,
    "recovery_eta_probability": SURGE_RECOVERY_ETA_PROBABILITY_FALLBACK,
    "min_consecutive_ticks": SURGE_MIN_CONSECUTIVE_TICKS_FALLBACK,
    "min_dwell_seconds": SURGE_MIN_DWELL_SECONDS_FALLBACK,
    "max_surge_fleet_fraction": MAX_SURGE_FLEET_FRACTION_FALLBACK,
    "max_surge_ramp_fraction_per_tick": MAX_SURGE_RAMP_FRACTION_PER_TICK_FALLBACK,
    "min_non_surge_reserve_fraction": MIN_NON_SURGE_RESERVE_FRACTION_FALLBACK,
    "max_agents_per_pod": DEFAULT_MAX_AGENTS_PER_POD_FALLBACK,
    "subpod_target_agents": DEFAULT_SUBPOD_TARGET_AGENTS_FALLBACK,
    "max_writers_per_squad_ref": MAX_WRITERS_PER_SQUAD_CORTEX_REF_FALLBACK,
}
_WARNED_SURGE_FALLBACK_KEYS: set[str] = set()


def load_pod_surge_config(
    repo_root: Path | str | None = None,
    *,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Load unified pod sizing & Split-Before-Surge parameters from repo config with ``*_FALLBACK`` defaults."""
    root = _resolve_root(repo_root) if repo_root is not None else None
    eff_cfg: Mapping[str, Any] = {}
    if isinstance(cfg, Mapping):
        eff_cfg = cfg
    elif root is not None:
        loaded = cns_board._load_repo_cfg(root)
        if isinstance(loaded, Mapping):
            eff_cfg = loaded

    merged = dict(DEFAULT_POD_SURGE_CONFIG_FALLBACK)
    found_configured = False

    pods_blk = eff_cfg.get("pods")
    if isinstance(pods_blk, Mapping):
        if pods_blk.get("max_agents_per_pod") is not None:
            merged["max_agents_per_pod"] = int(pods_blk["max_agents_per_pod"])
            found_configured = True
        if pods_blk.get("subpod_target_agents") is not None:
            merged["subpod_target_agents"] = int(pods_blk["subpod_target_agents"])
            found_configured = True

    for blk_name in ("scale", "surge"):
        blk = eff_cfg.get(blk_name)
        if isinstance(blk, Mapping):
            for key in tuple(DEFAULT_POD_SURGE_CONFIG_FALLBACK.keys()):
                if blk.get(key) is not None:
                    merged[key] = blk[key]
                    found_configured = True
            surge_sub = blk.get("surge") if blk_name == "scale" else None
            if isinstance(surge_sub, Mapping):
                for key in tuple(DEFAULT_POD_SURGE_CONFIG_FALLBACK.keys()):
                    if surge_sub.get(key) is not None:
                        merged[key] = surge_sub[key]
                        found_configured = True

    if not found_configured:
        warn_key = str(root) if root is not None else "<global>"
        if warn_key not in _WARNED_SURGE_FALLBACK_KEYS:
            _WARNED_SURGE_FALLBACK_KEYS.add(warn_key)
            _LOG.warning(
                "Using DEFAULT_POD_SURGE_CONFIG_FALLBACK for %s (configure 'pods:'/'scale:' in cns_repo_config.yaml to customize pod/surge thresholds).",
                warn_key,
            )

    return {
        "eta_probability_threshold": max(1e-6, min(0.5, float(merged["eta_probability_threshold"]))),
        "recovery_eta_probability": max(1e-6, min(0.99, float(merged["recovery_eta_probability"]))),
        "min_consecutive_ticks": max(1, int(merged["min_consecutive_ticks"])),
        "min_dwell_seconds": max(0.0, float(merged["min_dwell_seconds"])),
        "max_surge_fleet_fraction": max(0.05, min(0.95, float(merged["max_surge_fleet_fraction"]))),
        "max_surge_ramp_fraction_per_tick": max(0.01, min(1.0, float(merged["max_surge_ramp_fraction_per_tick"]))),
        "min_non_surge_reserve_fraction": max(0.05, min(0.95, float(merged["min_non_surge_reserve_fraction"]))),
        "max_agents_per_pod": max(1, int(merged["max_agents_per_pod"])),
        "subpod_target_agents": max(1, int(merged["subpod_target_agents"])),
        "max_writers_per_squad_ref": max(1, int(merged["max_writers_per_squad_ref"])),
        "used_fallback": not found_configured,
    }


def normal_cdf(z: float) -> float:
    """Exact standard normal cumulative distribution function ``Phi(z)`` via ``math.erf``."""
    zf = float(z)
    if math.isnan(zf):
        return 0.0
    if zf <= -38.0:
        return 0.0
    if zf >= 38.0:
        return 1.0
    return 0.5 * (1.0 + math.erf(zf / math.sqrt(2.0)))


def _surge_state_path(root: Path) -> Path:
    return _fleet_dir(root) / SURGE_STATE_FILENAME


def _default_surge_state() -> dict[str, Any]:
    return {
        "version": 1,
        "active_surge_node": None,
        "current_surge_workers": 0,
        "nodes": {},
        "virtual_subpods": [],
        "updated_at": _utc_now_iso(),
    }


def compute_critical_node_eta_probability(
    *,
    node_id: str = "critical-root",
    time_remaining_s: float,
    remaining_subgoals: int = 0,
    mu_rem_s: float | None = None,
    sigma_rem_s: float | None = None,
    rolling_velocity_per_s: float | None = None,
    step_durations_s: Sequence[float] | None = None,
    rewind_count: int = 0,
    slack_s: float = 0.0,
    eta_facts: Sequence[Mapping[str, Any]] | None = None,
    repo_root: Path | str | None = None,
    target_key: str | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Compute critical-path on-time probability ``P(on_time | v) = Phi((T_rem - mu_rem) / sigma_rem)``.

    Combines rolling subgoal velocity / step durations, rewind penalties, and structured
    ``ETA_CONFIDENCE`` Shared Cortex facts.
    """
    t_rem = float(time_remaining_s)
    rem_sg = max(0, int(remaining_subgoals))
    rewinds = max(0, int(rewind_count))

    collected_facts: list[Mapping[str, Any]] = list(eta_facts or ())
    if repo_root is not None and not collected_facts:
        try:
            if __package__:
                from . import cns_cortex as _cx
            else:  # pragma: no cover
                import cns_cortex as _cx  # type: ignore[no-redef]
            eff_tk = str(target_key or node_id).strip()
            listed = _cx.list_cortex_facts(repo_root, kind="ETA_CONFIDENCE", viewer=viewer, limit=50)
            for rec in listed.get("facts") or ():
                if not isinstance(rec, Mapping):
                    continue
                rtk = str(rec.get("target_key") or "").strip()
                if not eff_tk or rtk == eff_tk or rtk.endswith(f":{eff_tk}"):
                    collected_facts.append(rec)
        except Exception:  # noqa: BLE001
            collected_facts = []

    if mu_rem_s is None and rem_sg == 0 and not collected_facts:
        return {
            "node_id": str(node_id),
            "p_on_time": 1.0 if t_rem >= 0.0 else 0.0,
            "z_score": 38.0 if t_rem >= 0.0 else -38.0,
            "time_remaining_s": t_rem,
            "mu_rem_s": 0.0,
            "sigma_rem_s": 1e-6,
            "slack_s": float(slack_s),
            "eta_facts_used": 0,
            "is_zero_slack": float(slack_s) <= 0.0,
            "is_critical_below_1pct": bool(float(slack_s) <= 0.0 and t_rem < 0.0),
        }

    # 1. Base velocity / step-duration estimator
    if mu_rem_s is not None:
        base_mu = max(0.0, float(mu_rem_s))
    elif step_durations_s:
        clean_durs = [max(1e-3, float(d)) for d in step_durations_s if float(d) > 0.0]
        mean_step = (sum(clean_durs) / len(clean_durs)) if clean_durs else 60.0
        eff_rem = max(1, rem_sg)
        base_mu = eff_rem * mean_step * (1.0 + 0.15 * rewinds)
    elif rolling_velocity_per_s is not None and float(rolling_velocity_per_s) > 0.0:
        eff_rem = max(1, rem_sg)
        base_mu = (eff_rem / float(rolling_velocity_per_s)) * (1.0 + 0.15 * rewinds)
    else:
        eff_rem = max(1, rem_sg)
        base_mu = eff_rem * 60.0 * (1.0 + 0.15 * rewinds)

    if sigma_rem_s is not None:
        base_sigma = max(1e-6, float(sigma_rem_s))
    elif step_durations_s and len(step_durations_s) >= 2:
        clean_durs = [max(1e-3, float(d)) for d in step_durations_s if float(d) > 0.0]
        m = sum(clean_durs) / len(clean_durs)
        var = sum((x - m) ** 2 for x in clean_durs) / max(1, len(clean_durs) - 1)
        step_sd = max(0.15 * m, math.sqrt(var))
        base_sigma = math.sqrt(max(1, rem_sg)) * step_sd * (1.0 + 0.20 * rewinds)
    else:
        base_sigma = max(1e-3, 0.25 * max(1.0, base_mu) * (1.0 + 0.20 * rewinds))

    # 2. Inverse-variance / confidence fusion with structured worker ETA_CONFIDENCE facts
    prec_sum = 1.0 / (base_sigma**2)
    weighted_mu = base_mu * prec_sum
    facts_used = 0

    for f in collected_facts:
        payload = f.get("payload") if isinstance(f.get("payload"), Mapping) else f
        if not isinstance(payload, Mapping):
            continue
        raw_est = payload.get("mu_rem_s", payload.get("estimated_remaining_s"))
        if raw_est is None or isinstance(raw_est, bool):
            continue
        try:
            f_mu = max(0.0, float(raw_est))
        except (TypeError, ValueError):
            continue
        raw_conf = payload.get("confidence", 0.7)
        try:
            conf = max(0.05, min(1.0, float(raw_conf)))
        except (TypeError, ValueError):
            conf = 0.7
        raw_sig = payload.get("sigma_rem_s")
        if raw_sig is not None and not isinstance(raw_sig, bool):
            try:
                f_sigma = max(1e-3, float(raw_sig))
            except (TypeError, ValueError):
                f_sigma = max(1.0, 0.30 * max(1.0, f_mu) / conf)
        else:
            f_sigma = max(1.0, 0.30 * max(1.0, f_mu) / conf)
        f_prec = conf / (f_sigma**2)
        prec_sum += f_prec
        weighted_mu += f_mu * f_prec
        facts_used += 1

    eff_mu = weighted_mu / prec_sum
    eff_sigma = max(1e-6, math.sqrt(1.0 / prec_sum))
    z_score = (t_rem - eff_mu) / eff_sigma
    p_on_time = normal_cdf(z_score)
    zero_slack = float(slack_s) <= 0.0

    return {
        "node_id": str(node_id),
        "p_on_time": p_on_time,
        "z_score": z_score,
        "time_remaining_s": t_rem,
        "mu_rem_s": eff_mu,
        "sigma_rem_s": eff_sigma,
        "slack_s": float(slack_s),
        "eta_facts_used": facts_used,
        "is_zero_slack": zero_slack,
        "is_critical_below_1pct": bool(zero_slack and p_on_time < SURGE_ETA_PROBABILITY_THRESHOLD),
    }


def plan_split_before_surge_shards(
    surge_workers: int,
    *,
    max_agents_per_pod: int | None = None,
    subpod_target_agents: int | None = None,
    max_writers_per_squad_ref: int | None = None,
    scope_id: str = "public",
    base_pod_prefix: str = "vpod-surge",
    repo_root: Path | str | None = None,
    materialize_mirrors: bool = False,
) -> dict[str, Any]:
    """Shard ``W_surge`` across ``ceil(W_surge / subpod_target_agents)`` virtual ``reftable`` sub-pods & per-squad Cortex refs."""
    surge_cfg = load_pod_surge_config(repo_root) if (
        max_agents_per_pod is None or subpod_target_agents is None or max_writers_per_squad_ref is None
    ) else DEFAULT_POD_SURGE_CONFIG_FALLBACK
    eff_max_pod = int(surge_cfg["max_agents_per_pod"]) if max_agents_per_pod is None else int(max_agents_per_pod)
    eff_subpod = int(surge_cfg["subpod_target_agents"]) if subpod_target_agents is None else int(subpod_target_agents)
    eff_writers = int(surge_cfg["max_writers_per_squad_ref"]) if max_writers_per_squad_ref is None else int(max_writers_per_squad_ref)
    w_surge = max(0, int(surge_workers))
    pod_cap = max(1, eff_max_pod)
    shard_div = max(1, eff_subpod)
    squad_cap = max(1, min(MAX_WRITERS_PER_SQUAD_CORTEX_REF_FALLBACK, eff_writers))
    norm_scope = cns_storage.normalize_scope_id(scope_id)
    scope_hash = hashlib.sha256(norm_scope.encode("utf-8")).hexdigest()[:16]
    safe_prefix = _validate_safe_token(base_pod_prefix, label="base_pod_prefix")

    if w_surge == 0:
        return {
            "ok": True,
            "surge_workers": 0,
            "split_before_surge": False,
            "subpod_count": 0,
            "total_squad_refs": 0,
            "max_writers_per_ref": 0,
            "virtual_subpods": [],
            "worker_assignments": [],
        }

    split_needed = w_surge > pod_cap
    subpod_count = math.ceil(w_surge / shard_div) if split_needed else 1

    allow_plain = True
    resolved_root: Path | None = None
    if repo_root is not None:
        resolved_root = _resolve_root(repo_root)
        try:
            if __package__:
                from . import cns_scale as _cs
            else:  # pragma: no cover
                import cns_scale as _cs  # type: ignore[no-redef]
            eff_cfg = _cs._effective_cfg(resolved_root)
            allow_plain = _cs._all_mounts_allow_plaintext(eff_cfg)
        except Exception:  # noqa: BLE001
            allow_plain = True

    virtual_subpods: list[dict[str, Any]] = []
    worker_assignments: list[dict[str, Any]] = []
    total_squad_refs = 0
    max_observed_writers = 0
    global_worker_cursor = 0

    for idx in range(subpod_count):
        # Balanced partition across subpod_count so every subpod stays <= shard_div (<= 150) when split.
        remaining_workers = w_surge - global_worker_cursor
        remaining_pods = subpod_count - idx
        pod_workers = math.ceil(remaining_workers / remaining_pods)
        subpod_id = f"{safe_prefix}-{idx:03d}" if split_needed else safe_prefix

        squad_count = math.ceil(pod_workers / squad_cap)
        squads: list[dict[str, Any]] = []
        pod_local_cursor = 0
        for sq_idx in range(squad_count):
            rem_sq_workers = pod_workers - pod_local_cursor
            rem_squads = squad_count - sq_idx
            sq_workers = math.ceil(rem_sq_workers / rem_squads)
            squad_id = f"squad-{sq_idx:03d}"
            cortex_ref = f"refs/cns/cortex/{scope_hash}/{subpod_id}/{squad_id}"
            w_start = global_worker_cursor + pod_local_cursor
            w_end = w_start + sq_workers
            squads.append(
                {
                    "squad_id": squad_id,
                    "writer_count": sq_workers,
                    "writer_start": w_start,
                    "writer_end": w_end,
                    "cortex_ref": cortex_ref,
                }
            )
            for w_idx in range(w_start, w_end):
                worker_assignments.append(
                    {
                        "worker_index": w_idx,
                        "subpod_id": subpod_id,
                        "squad_id": squad_id,
                        "cortex_ref": cortex_ref,
                    }
                )
            max_observed_writers = max(max_observed_writers, sq_workers)
            pod_local_cursor += sq_workers
            total_squad_refs += 1

        mirror_meta: dict[str, Any] | None = None
        if materialize_mirrors and resolved_root is not None and allow_plain and (resolved_root / ".git").exists():
            vmirror_dir = (
                cns_config.resolve_repo_state_dir(resolved_root, ".cns-local", for_write=True)
                / "pods"
                / "virtual_mirrors"
                / f"{subpod_id}.git"
            )
            init_res = init_pod_mirror(vmirror_dir, resolved_root, prefer_reftable=True)
            mirror_meta = {
                "mirror_path": str(vmirror_dir),
                "ref_format": str(init_res.get("ref_format") or "files"),
                "preferred_ref_format": "reftable",
            }

        virtual_subpods.append(
            {
                "subpod_id": subpod_id,
                "assigned_workers": pod_workers,
                "preferred_ref_format": "reftable",
                "squad_count": squad_count,
                "squads": squads,
                "mirror": mirror_meta,
            }
        )
        global_worker_cursor += pod_workers

    return {
        "ok": True,
        "surge_workers": w_surge,
        "split_before_surge": split_needed,
        "subpod_count": subpod_count,
        "total_squad_refs": total_squad_refs,
        "max_writers_per_ref": max_observed_writers,
        "virtual_subpods": virtual_subpods,
        "worker_assignments": worker_assignments,
    }


def evaluate_split_before_surge_tick(
    repo_root: Path | str,
    *,
    total_fleet_workers: int,
    node_metrics: Sequence[Mapping[str, Any]],
    now_ts: float | None = None,
    spend_band: str = "green",
    ceremony_level: str = "c0_frontier_primitives",
    mechanical_gates_valid: bool = True,
    depth_within_ceiling_12: bool = True,
    impossibility_triggered: bool = False,
    autonomous_reframe_mandate: bool = False,
    subtree_stall_detected: bool = False,
    max_surge_fraction: float | None = None,
    max_ramp_per_tick: float | None = None,
    min_reserve_fraction: float | None = None,
    min_consecutive_ticks: int | None = None,
    min_dwell_seconds: float | None = None,
    max_agents_per_pod: int | None = None,
    subpod_target_agents: int | None = None,
    scope_id: str = "public",
    materialize_mirrors: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Run one ``<1%``-ETA critical-path Split-Before-Surge controller tick gated by Lean #111.

    Enforces:
      - ``P(on_time | v*) < 0.01`` across ``>= 3`` consecutive ticks and ``>= 120s`` dwell.
      - ``<= 75%`` fleet surge cap, ``<= 25%/tick`` ramp rate, and ``>= 20%`` non-surge starvation reserve.
      - ``evaluate_dynamic_surge_ceremony_gate`` (#111) blocking surge on any non-green budget band.
      - Split-Before-Surge sharding across ``ceil(W_surge / 150)`` virtual ``reftable`` sub-pods
        and per-squad Cortex refs (``<= 16`` writers/ref) when ``W_surge > max_agents_per_pod``.
    """
    if __package__:
        from . import cns_scale as _cns_scale
    else:  # pragma: no cover
        import cns_scale as _cns_scale  # type: ignore[no-redef]

    fleet_n = max(0, int(total_fleet_workers))
    eff_now = float(now_ts) if now_ts is not None else time.time()
    root = _resolve_root(repo_root)
    norm_scope = cns_storage.normalize_scope_id(scope_id)
    surge_cfg = load_pod_surge_config(root)
    if max_surge_fraction is None:
        max_surge_fraction = float(surge_cfg["max_surge_fleet_fraction"])
    if max_ramp_per_tick is None:
        max_ramp_per_tick = float(surge_cfg["max_surge_ramp_fraction_per_tick"])
    if min_reserve_fraction is None:
        min_reserve_fraction = float(surge_cfg["min_non_surge_reserve_fraction"])
    if min_consecutive_ticks is None:
        min_consecutive_ticks = int(surge_cfg["min_consecutive_ticks"])
    if min_dwell_seconds is None:
        min_dwell_seconds = float(surge_cfg["min_dwell_seconds"])
    if max_agents_per_pod is None:
        max_agents_per_pod = int(surge_cfg["max_agents_per_pod"])
    if subpod_target_agents is None:
        subpod_target_agents = int(surge_cfg["subpod_target_agents"])

    evaluated_nodes: list[dict[str, Any]] = []
    for nm in node_metrics:
        eta = compute_critical_node_eta_probability(
            node_id=str(nm.get("node_id") or "node"),
            time_remaining_s=float(nm.get("time_remaining_s", 0.0)),
            remaining_subgoals=int(nm.get("remaining_subgoals", 0)),
            mu_rem_s=float(nm["mu_rem_s"]) if nm.get("mu_rem_s") is not None else None,
            sigma_rem_s=float(nm["sigma_rem_s"]) if nm.get("sigma_rem_s") is not None else None,
            rolling_velocity_per_s=(
                float(nm["rolling_velocity_per_s"])
                if nm.get("rolling_velocity_per_s") is not None
                else None
            ),
            step_durations_s=nm.get("step_durations_s"),
            rewind_count=int(nm.get("rewind_count", 0)),
            slack_s=float(nm.get("slack_s", 0.0)),
            eta_facts=nm.get("eta_facts"),
            repo_root=root,
            target_key=str(nm.get("target_key") or nm.get("node_id") or ""),
            viewer=viewer,
        )
        evaluated_nodes.append(eta)

    with cns_board._flock_path(_fleet_lock_path(root)):
        state = _load_json_doc(root, _surge_state_path(root), _default_surge_state)
        nodes_state: dict[str, dict[str, Any]] = dict(state.get("nodes") or {})
        prev_surge_workers = max(0, int(state.get("current_surge_workers") or 0))

        bottleneck: dict[str, Any] | None = None
        dwell_ready = False

        for eta in evaluated_nodes:
            nid = eta["node_id"]
            nrec = dict(nodes_state.get(nid) or {"consecutive_ticks": 0, "critical_since_ts": None})
            if eta["is_critical_below_1pct"]:
                nrec["consecutive_ticks"] = int(nrec.get("consecutive_ticks") or 0) + 1
                if nrec.get("critical_since_ts") is None:
                    nrec["critical_since_ts"] = eff_now
            else:
                nrec["consecutive_ticks"] = 0
                nrec["critical_since_ts"] = None
            nrec["last_p_on_time"] = eta["p_on_time"]
            nodes_state[nid] = nrec

        critical_candidates = [e for e in evaluated_nodes if e["is_critical_below_1pct"]]
        if critical_candidates:
            critical_candidates.sort(key=lambda e: (float(e["p_on_time"]), str(e["node_id"])))
            bottleneck = critical_candidates[0]
            brec = nodes_state[bottleneck["node_id"]]
            bticks = int(brec.get("consecutive_ticks") or 0)
            bsince = brec.get("critical_since_ts")
            bdwell = max(0.0, eff_now - float(bsince)) if bsince is not None else 0.0
            dwell_ready = bticks >= max(1, int(min_consecutive_ticks)) and bdwell >= max(
                0.0, float(min_dwell_seconds)
            )
        else:
            bticks = 0
            bdwell = 0.0

        min_reserve_workers = int(math.ceil(fleet_n * max(0.0, min(1.0, float(min_reserve_fraction)))))
        max_surge_cap = min(
            int(math.floor(fleet_n * max(0.0, min(1.0, float(max_surge_fraction))))),
            max(0, fleet_n - min_reserve_workers),
        )
        ramp_step = max(1, int(math.floor(fleet_n * max(0.01, min(1.0, float(max_ramp_per_tick)))))) if fleet_n > 0 else 0

        surge_triggered = bool(bottleneck is not None and dwell_ready and max_surge_cap > 0)
        gate_decision = _cns_scale.evaluate_dynamic_surge_ceremony_gate(
            ceremony_level=ceremony_level,
            spend_band=spend_band,
            mechanical_gates_valid=mechanical_gates_valid,
            depth_within_ceiling_12=depth_within_ceiling_12,
            impossibility_triggered=impossibility_triggered,
            autonomous_reframe_mandate=autonomous_reframe_mandate,
            surge_triggered=surge_triggered,
            subtree_stall_detected=subtree_stall_detected,
        )

        if gate_decision == "allow_split_before_surge":
            new_surge_workers = min(max_surge_cap, prev_surge_workers + ramp_step)
            active_node_id = bottleneck["node_id"] if bottleneck is not None else None
        elif bottleneck is not None and not dwell_ready:
            # Hold prior level while dwelling toward trigger without surging prematurely.
            new_surge_workers = min(max_surge_cap, prev_surge_workers)
            active_node_id = state.get("active_surge_node")
        elif gate_decision in (
            "deny_non_green_budget_surge",
            "deny_mechanical_floor_violation",
            "deny_depth_above_12",
            "emit_dossier_hold_for_human",
        ):
            new_surge_workers = 0
            active_node_id = None
        else:
            # Bottleneck recovered or absent: ramp down smoothly.
            all_recovered = all(
                float(e["p_on_time"]) >= SURGE_RECOVERY_ETA_PROBABILITY or not e["is_zero_slack"]
                for e in evaluated_nodes
            )
            if all_recovered or not evaluated_nodes:
                new_surge_workers = max(0, prev_surge_workers - ramp_step)
            else:
                new_surge_workers = min(max_surge_cap, prev_surge_workers)
            active_node_id = state.get("active_surge_node") if new_surge_workers > 0 else None

        non_surge_workers = max(0, fleet_n - new_surge_workers)
        shard_plan = plan_split_before_surge_shards(
            new_surge_workers,
            max_agents_per_pod=max_agents_per_pod,
            subpod_target_agents=subpod_target_agents,
            scope_id=norm_scope,
            repo_root=root,
            materialize_mirrors=materialize_mirrors,
        )

        state["nodes"] = nodes_state
        state["active_surge_node"] = active_node_id
        state["current_surge_workers"] = new_surge_workers
        state["virtual_subpods"] = shard_plan["virtual_subpods"]
        state["updated_at"] = _utc_now_iso()
        cns_board._spi_write_json(
            root,
            _surge_state_path(root),
            state,
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
            indent=2,
            mode=0o600,
        )

    return {
        "ok": True,
        "gate_decision": gate_decision,
        "surge_active": new_surge_workers > 0 and gate_decision == "allow_split_before_surge",
        "bottleneck_node": bottleneck["node_id"] if bottleneck is not None else active_node_id,
        "bottleneck_p_on_time": bottleneck["p_on_time"] if bottleneck is not None else None,
        "consecutive_critical_ticks": bticks,
        "dwell_elapsed_s": round(bdwell, 3),
        "dwell_ready": dwell_ready,
        "total_fleet_workers": fleet_n,
        "previous_surge_workers": prev_surge_workers,
        "surge_workers": new_surge_workers,
        "non_surge_reserve_workers": non_surge_workers,
        "max_surge_cap": max_surge_cap,
        "min_reserve_required": min_reserve_workers,
        "ramp_step": ramp_step,
        "split_before_surge": shard_plan["split_before_surge"],
        "subpod_count": shard_plan["subpod_count"],
        "total_squad_refs": shard_plan["total_squad_refs"],
        "max_writers_per_ref": shard_plan["max_writers_per_ref"],
        "virtual_subpods": shard_plan["virtual_subpods"],
        "worker_assignments": shard_plan["worker_assignments"],
        "evaluated_nodes": evaluated_nodes,
    }


# ---------------------------------------------------------------------------
# 6. Cloud & Global Multi-Pod Continuous Checkpointing, SIGTERM Eviction Flush,
#    and Monotonic `pod_epoch` Zombie Fencing (070_001_ADP §4.6, §6.2)
# ---------------------------------------------------------------------------


def _run_git_bytes(
    cwd: Path,
    args: Sequence[str],
    *,
    git_bin: str | None = None,
    input_bytes: bytes | None = None,
    extra_env: Mapping[str, str] | None = None,
    timeout: float = float(_GIT_TIMEOUT_SECONDS),
) -> subprocess.CompletedProcess[bytes]:
    exe = git_bin or "git"
    env = _git_env()
    if extra_env:
        env.update({str(k): str(v) for k, v in extra_env.items()})
    return subprocess.run(
        [exe, *_GIT_PLUMBING_SAFE_FLAGS, *args],
        cwd=str(cwd),
        env=env,
        input=input_bytes,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _is_git_dir_or_repo(path: Path | None) -> bool:
    if path is None or not path.is_dir():
        return False
    return (path / "HEAD").is_file() or (path / ".git").exists()


def _scope_hash_16(scope_id: str) -> str:
    norm = cns_storage.normalize_scope_id(scope_id)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def load_pod_failover_config(
    repo_root: Path | str | None = None,
    *,
    cfg: Mapping[str, Any] | None = None,
    pod_id: str | None = None,
) -> dict[str, Any]:
    """Load declarative pod checkpointing, heartbeat TTL, and skew-grace settings from central config.

    Precedence:
      1. Per-pod override in ``pods.pods.<pod_id>``
      2. Repository ``pod_failover`` / ``pod_checkpoint`` block in ``cns/cns_repo_config.yaml``
      3. Ephemeral runtime overlay ``.cns-local/scale_runtime.json`` (``pod_failover``)
      4. Global operator settings (``~/.cns/settings.json`` -> ``pod_failover``)
      5. ``DEFAULT_POD_FAILOVER_CONFIG_FALLBACK`` (logs a ``WARNING`` once when unconfigured)
    """
    merged: dict[str, Any] = dict(DEFAULT_POD_FAILOVER_CONFIG_FALLBACK)
    found_configured = False
    root: Path | None = None
    if repo_root is not None:
        root = _resolve_root(repo_root)

    # Layer 4: Global settings
    try:
        gs = cns_config.load_global_settings()
        if isinstance(gs, Mapping) and isinstance(gs.get("pod_failover"), Mapping):
            for k, v in gs["pod_failover"].items():
                if v is not None:
                    merged[str(k)] = v
                    found_configured = True
    except Exception:  # noqa: BLE001
        pass

    # Layer 3: Ephemeral runtime overlay (.cns-local/scale_runtime.json)
    if root is not None:
        try:
            rt_path = cns_config.resolve_repo_state_dir(root, ".cns-local", for_write=False) / "scale_runtime.json"
            raw_rt = cns_board._spi_read_text(root, rt_path)
            if raw_rt:
                parsed_rt = json.loads(raw_rt)
                if isinstance(parsed_rt, Mapping) and isinstance(parsed_rt.get("pod_failover"), Mapping):
                    for k, v in parsed_rt["pod_failover"].items():
                        if v is not None:
                            merged[str(k)] = v
                            found_configured = True
        except Exception:  # noqa: BLE001
            pass

    # Layer 2 & 1: Repo config + per-pod overrides
    eff_cfg: Mapping[str, Any] = {}
    if isinstance(cfg, Mapping):
        eff_cfg = cfg
    elif root is not None:
        loaded_cfg = cns_board._load_repo_cfg(root)
        if isinstance(loaded_cfg, Mapping):
            eff_cfg = loaded_cfg

    for top_key in ("pod_failover", "pod_checkpoint"):
        blk = eff_cfg.get(top_key)
        if isinstance(blk, Mapping):
            for k, v in blk.items():
                if v is not None:
                    merged[str(k)] = v
                    found_configured = True

    pods_blk = eff_cfg.get("pods")
    if isinstance(pods_blk, Mapping):
        for k in (
            "checkpoint_interval_s",
            "checkpoint_min_interval_s",
            "checkpoint_max_interval_s",
            "pod_heartbeat_ttl_s",
            "skew_grace_seconds",
            "eviction_flush_timeout_s",
            "cas_max_retries",
        ):
            if pods_blk.get(k) is not None:
                merged[k] = pods_blk[k]
                found_configured = True
        if pod_id and isinstance(pods_blk.get("pods"), Mapping):
            pod_spec = pods_blk["pods"].get(str(pod_id).strip())
            if isinstance(pod_spec, Mapping):
                for k in (
                    "checkpoint_interval_s",
                    "checkpoint_min_interval_s",
                    "checkpoint_max_interval_s",
                    "pod_heartbeat_ttl_s",
                    "skew_grace_seconds",
                    "eviction_flush_timeout_s",
                    "cas_max_retries",
                ):
                    if pod_spec.get(k) is not None:
                        merged[k] = pod_spec[k]
                        found_configured = True

    if not found_configured:
        warn_key = str(root) if root is not None else "<global>"
        if warn_key not in _WARNED_FAILOVER_FALLBACK_KEYS:
            _WARNED_FAILOVER_FALLBACK_KEYS.add(warn_key)
            _LOG.warning(
                "Using DEFAULT_POD_FAILOVER_CONFIG_FALLBACK for %s (configure 'pod_failover:' in cns_repo_config.yaml to customize cadence/TTL).",
                warn_key,
            )

    min_iv = max(1.0, float(merged.get("checkpoint_min_interval_s") or POD_CHECKPOINT_MIN_INTERVAL_S_FALLBACK))
    max_iv = max(min_iv, float(merged.get("checkpoint_max_interval_s") or POD_CHECKPOINT_MAX_INTERVAL_S_FALLBACK))
    raw_iv = float(merged.get("checkpoint_interval_s") or POD_CHECKPOINT_INTERVAL_S_FALLBACK)
    eff_iv = max(1.0, raw_iv) if found_configured else max(min_iv, min(max_iv, raw_iv))
    ttl_s = max(5.0, float(merged.get("pod_heartbeat_ttl_s") or POD_HEARTBEAT_TTL_S_FALLBACK))
    skew_s = max(0, int(merged.get("skew_grace_seconds", DEFAULT_SKEW_GRACE_SECONDS)))
    flush_to = max(1.0, float(merged.get("eviction_flush_timeout_s") or 10.0))
    cas_retries = max(1, int(merged.get("cas_max_retries") or 6))

    return {
        "checkpoint_interval_s": eff_iv,
        "checkpoint_min_interval_s": min_iv,
        "checkpoint_max_interval_s": max_iv,
        "pod_heartbeat_ttl_s": ttl_s,
        "skew_grace_seconds": skew_s,
        "eviction_flush_timeout_s": flush_to,
        "cas_max_retries": cas_retries,
        "used_fallback": not found_configured,
    }


def _read_carrier_json_ref(
    git_dir: Path,
    ref_name: str,
    blob_name: str,
    *,
    git_bin: str | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    if not _is_git_dir_or_repo(git_dir):
        return None, None
    rev = _run_git_bytes(git_dir, ["rev-parse", "--verify", "--quiet", f"{ref_name}^{{commit}}"], git_bin=git_bin)
    if rev.returncode != 0:
        return None, None
    oid = rev.stdout.decode("utf-8", errors="replace").strip()
    if not _HEX_OID_RE.match(oid):
        return None, None
    show = _run_git_bytes(git_dir, ["show", f"{oid}:{blob_name}"], git_bin=git_bin)
    if show.returncode != 0:
        return oid, None
    try:
        parsed = json.loads(show.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return oid, None
    return oid, (dict(parsed) if isinstance(parsed, Mapping) else None)


def _write_carrier_json_ref_cas(
    git_dir: Path,
    ref_name: str,
    blob_name: str,
    payload: Mapping[str, Any],
    expected_old_oid: str | None,
    *,
    commit_msg: str = "cns pod carrier cas",
    git_bin: str | None = None,
) -> tuple[bool, str, str]:
    raw = (json.dumps(dict(payload), sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    hp = _run_git_bytes(git_dir, ["hash-object", "-w", "--stdin"], git_bin=git_bin, input_bytes=raw)
    if hp.returncode != 0:
        return False, "", hp.stderr.decode("utf-8", errors="replace").strip()
    blob_oid = hp.stdout.decode("utf-8", errors="replace").strip()

    tree_line = f"100644 blob {blob_oid}\t{blob_name}\n".encode("utf-8")
    tp = _run_git_bytes(git_dir, ["mktree"], git_bin=git_bin, input_bytes=tree_line)
    if tp.returncode != 0:
        return False, "", tp.stderr.decode("utf-8", errors="replace").strip()
    tree_oid = tp.stdout.decode("utf-8", errors="replace").strip()

    c_args = ["commit-tree", tree_oid]
    if expected_old_oid:
        c_args.extend(["-p", expected_old_oid])
    cp = _run_git_bytes(
        git_dir,
        c_args,
        git_bin=git_bin,
        input_bytes=(commit_msg.strip() + "\n").encode("utf-8"),
    )
    if cp.returncode != 0:
        return False, "", cp.stderr.decode("utf-8", errors="replace").strip()
    new_oid = cp.stdout.decode("utf-8", errors="replace").strip()

    old_arg = expected_old_oid if expected_old_oid else ("0" * len(new_oid))
    up = _run_git_bytes(
        git_dir,
        ["update-ref", "-m", commit_msg, ref_name, new_oid, old_arg],
        git_bin=git_bin,
    )
    if up.returncode != 0:
        return False, "", up.stderr.decode("utf-8", errors="replace").strip()
    return True, new_oid, ""


def inspect_pod_epoch_state(
    pod_id: str,
    *,
    carrier_path: Path | str | None = None,
    repo_root: Path | str | None = None,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Return authoritative monotonic ``pod_epoch`` and liveness metadata for ``pod_id``."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    ref_name = f"{POD_EPOCH_REF_PREFIX}/{safe_pod}"
    best_epoch = 1
    best_state: dict[str, Any] = {
        "pod_id": safe_pod,
        "pod_epoch": 1,
        "liveness_state": "healthy",
        "fenced_epoch": 0,
        "reason": "",
        "eviction_beacon": None,
        "updated_at": "",
        "carrier_commit_oid": None,
    }

    candidates: list[Path] = []
    if carrier_path is not None:
        candidates.append(Path(carrier_path).expanduser().resolve())
    root: Path | None = None
    if repo_root is not None:
        root = _resolve_root(repo_root)
        if not candidates or candidates[0] != root:
            candidates.append(root)

    for gdir in candidates:
        oid, doc = _read_carrier_json_ref(gdir, ref_name, POD_EPOCH_BLOB_NAME, git_bin=git_bin)
        if doc is not None:
            ep = max(1, int(doc.get("pod_epoch") or 1))
            if ep > best_epoch or (ep == best_epoch and best_state["carrier_commit_oid"] is None):
                best_epoch = ep
                best_state = {
                    "pod_id": safe_pod,
                    "pod_epoch": ep,
                    "liveness_state": str(doc.get("liveness_state") or "healthy"),
                    "fenced_epoch": int(doc.get("fenced_epoch") or 0),
                    "reason": str(doc.get("reason") or ""),
                    "eviction_beacon": doc.get("eviction_beacon"),
                    "updated_at": str(doc.get("updated_at") or ""),
                    "carrier_commit_oid": oid,
                }

    if root is not None:
        pods_doc = _load_json_doc(root, _pods_path(root), _default_pods_doc)
        rec = (pods_doc.get("pods") or {}).get(safe_pod)
        if isinstance(rec, Mapping):
            f_ep = max(1, int(rec.get("pod_epoch") or 1))
            if f_ep > best_epoch:
                best_epoch = f_ep
                best_state["pod_epoch"] = f_ep
                best_state["liveness_state"] = str(rec.get("liveness_state") or rec.get("status") or "healthy")
                best_state["fenced_epoch"] = int(rec.get("fenced_epoch") or (f_ep - 1))
            elif best_state["carrier_commit_oid"] is None:
                best_state["liveness_state"] = str(rec.get("liveness_state") or rec.get("status") or "healthy")

    return best_state


def current_pod_epoch(
    pod_id: str,
    *,
    carrier_path: Path | str | None = None,
    repo_root: Path | str | None = None,
    git_bin: str | None = None,
) -> int:
    """Return the current authoritative monotonic ``pod_epoch`` (``>= 1``) for ``pod_id``."""
    return int(
        inspect_pod_epoch_state(
            pod_id,
            carrier_path=carrier_path,
            repo_root=repo_root,
            git_bin=git_bin,
        )["pod_epoch"]
    )


def assert_pod_epoch_current(
    pod_id: str,
    writer_epoch: int | None,
    *,
    carrier_path: Path | str | None = None,
    repo_root: Path | str | None = None,
    surface: str = "carrier_write",
    git_bin: str | None = None,
) -> int:
    """Verify pod liveness and ``writer_epoch == current_pod_epoch(pod_id)``; raise :class:`StalePodEpochError` fail-closed."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    ep_state = inspect_pod_epoch_state(
        safe_pod,
        carrier_path=carrier_path,
        repo_root=repo_root,
        git_bin=git_bin,
    )
    cur_epoch = int(ep_state["pod_epoch"])
    liveness_st = str(ep_state.get("liveness_state") or "healthy").strip().lower()
    if liveness_st in ("dead_fenced", "recovered"):
        raise StalePodEpochError(
            f"Fenced/recovered pod {safe_pod!r} (liveness_state={liveness_st!r}, current_pod_epoch={cur_epoch}) "
            f"rejected on {surface}; explicit epoch bump / re-bootstrap required",
            pod_id=safe_pod,
            writer_epoch=(int(writer_epoch) if isinstance(writer_epoch, int) and not isinstance(writer_epoch, bool) else None),
            current_epoch=cur_epoch,
            surface=surface,
            details={
                "pod_id": safe_pod,
                "writer_epoch": writer_epoch,
                "current_epoch": cur_epoch,
                "liveness_state": liveness_st,
                "surface": surface,
            },
        )
    if writer_epoch is None:
        if cur_epoch > 1:
            raise StalePodEpochError(
                f"Unversioned pod write (pod_epoch=None) rejected on {surface} for pod {safe_pod!r}: "
                f"current_pod_epoch={cur_epoch} > 1 requires explicit pod_epoch",
                pod_id=safe_pod,
                writer_epoch=None,
                current_epoch=cur_epoch,
                surface=surface,
                details={
                    "pod_id": safe_pod,
                    "writer_epoch": None,
                    "current_epoch": cur_epoch,
                    "liveness_state": liveness_st,
                    "surface": surface,
                },
            )
        return cur_epoch
    if isinstance(writer_epoch, bool) or not isinstance(writer_epoch, int) or writer_epoch < 1:
        raise StalePodEpochError(
            f"Invalid pod_epoch {writer_epoch!r} on {surface} for pod {safe_pod!r}",
            pod_id=safe_pod,
            writer_epoch=None,
            current_epoch=cur_epoch,
            surface=surface,
        )
    if int(writer_epoch) != cur_epoch:
        raise StalePodEpochError(
            f"Stale pod_epoch rejected on {surface} for pod {safe_pod!r}: "
            f"writer.pod_epoch={writer_epoch} != current_pod_epoch={cur_epoch}",
            pod_id=safe_pod,
            writer_epoch=int(writer_epoch),
            current_epoch=cur_epoch,
            surface=surface,
            details={
                "pod_id": safe_pod,
                "writer_epoch": int(writer_epoch),
                "current_epoch": cur_epoch,
                "liveness_state": liveness_st,
                "surface": surface,
            },
        )
    return cur_epoch


def fence_pod_epoch(
    repo_root: Path | str | None = None,
    *,
    pod_id: str,
    carrier_path: Path | str | None = None,
    expected_epoch: int | None = None,
    reason: str = "heartbeat_timeout",
    actor: str = "fleet-watchdog",
    eviction_beacon: Mapping[str, Any] | None = None,
    liveness_state: str = "dead_fenced",
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Atomically bump monotonic ``pod_epoch (E -> E + 1)`` via CAS on the shared carrier."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    clean_liveness = str(liveness_state or "dead_fenced").strip().lower()
    if clean_liveness not in POD_LIVENESS_STATES:
        raise ValueError(f"Invalid liveness_state {liveness_state!r}; expected one of {POD_LIVENESS_STATES}")

    root = _resolve_root(repo_root) if repo_root is not None else None
    carrier = Path(carrier_path).expanduser().resolve() if carrier_path is not None else root
    if carrier is None:
        raise ValueError("fence_pod_epoch requires carrier_path or repo_root")

    cfg = load_pod_failover_config(root, pod_id=safe_pod)
    max_retries = int(cfg["cas_max_retries"])
    ref_name = f"{POD_EPOCH_REF_PREFIX}/{safe_pod}"
    now_iso = _utc_now_iso()

    commit_oid = ""
    old_epoch = 1
    new_epoch = 2
    last_err = ""

    if _is_git_dir_or_repo(carrier):
        for attempt in range(max_retries):
            old_oid, old_doc = _read_carrier_json_ref(carrier, ref_name, POD_EPOCH_BLOB_NAME, git_bin=git_bin)
            carrier_ep = max(1, int(old_doc.get("pod_epoch") or 1)) if old_doc else 1
            observed_ep = current_pod_epoch(
                safe_pod,
                carrier_path=carrier,
                repo_root=root,
                git_bin=git_bin,
            )
            cur_ep = max(carrier_ep, observed_ep)
            if expected_epoch is not None and cur_ep != int(expected_epoch):
                return {
                    "ok": False,
                    "code": "deny_epoch_cas_conflict",
                    "pod_id": safe_pod,
                    "expected_epoch": int(expected_epoch),
                    "current_epoch": cur_ep,
                    "reason": f"Expected pod_epoch={expected_epoch}, observed {cur_ep}",
                }
            old_epoch = cur_ep
            new_epoch = cur_ep + 1
            payload: dict[str, Any] = {
                "version": 1,
                "pod_id": safe_pod,
                "pod_epoch": new_epoch,
                "fenced_epoch": old_epoch,
                "liveness_state": clean_liveness,
                "reason": str(reason or "heartbeat_timeout"),
                "eviction_beacon": dict(eviction_beacon) if isinstance(eviction_beacon, Mapping) else None,
                "updated_by": str(actor or "fleet-watchdog"),
                "updated_at": now_iso,
            }
            ok, new_oid, err = _write_carrier_json_ref_cas(
                carrier,
                ref_name,
                POD_EPOCH_BLOB_NAME,
                payload,
                old_oid,
                commit_msg=f"cns fence pod_epoch {safe_pod}: {old_epoch} -> {new_epoch}",
                git_bin=git_bin,
            )
            if ok:
                commit_oid = new_oid
                break
            last_err = err
            time.sleep(0.01 * (attempt + 1))
        else:
            return {
                "ok": False,
                "code": "deny_epoch_cas_conflict",
                "pod_id": safe_pod,
                "reason": f"Carrier CAS failed fencing {safe_pod}: {last_err}",
            }
    else:
        cur_ep = current_pod_epoch(safe_pod, repo_root=root, git_bin=git_bin)
        if expected_epoch is not None and cur_ep != int(expected_epoch):
            return {
                "ok": False,
                "code": "deny_epoch_cas_conflict",
                "pod_id": safe_pod,
                "expected_epoch": int(expected_epoch),
                "current_epoch": cur_ep,
            }
        old_epoch = cur_ep
        new_epoch = cur_ep + 1

    # Mirror the monotonic pod_epoch fence into primary repo Git ref + fleet pods.json when present.
    if root is not None:
        if root != carrier and _is_git_dir_or_repo(root):
            r_old_oid, _ = _read_carrier_json_ref(root, ref_name, POD_EPOCH_BLOB_NAME, git_bin=git_bin)
            _write_carrier_json_ref_cas(
                root,
                ref_name,
                POD_EPOCH_BLOB_NAME,
                {
                    "version": 1,
                    "pod_id": safe_pod,
                    "pod_epoch": new_epoch,
                    "fenced_epoch": old_epoch,
                    "liveness_state": clean_liveness,
                    "reason": str(reason or "heartbeat_timeout"),
                    "eviction_beacon": dict(eviction_beacon) if isinstance(eviction_beacon, Mapping) else None,
                    "updated_by": str(actor or "fleet-watchdog"),
                    "updated_at": now_iso,
                },
                r_old_oid,
                commit_msg=f"cns fence pod_epoch {safe_pod}: {old_epoch} -> {new_epoch}",
                git_bin=git_bin,
            )
        with cns_board._flock_path(_fleet_lock_path(root)):
            doc = _load_json_doc(root, _pods_path(root), _default_pods_doc)
            pods = dict(doc.get("pods") or {})
            rec = dict(pods.get(safe_pod) or {"pod_id": safe_pod, "domain": "default", "scope_id": "public"})
            rec["pod_epoch"] = max(new_epoch, int(rec.get("pod_epoch") or 1))
            rec["fenced_epoch"] = old_epoch
            rec["liveness_state"] = clean_liveness
            rec["status"] = clean_liveness
            rec["fenced_reason"] = str(reason or "heartbeat_timeout")
            rec["fenced_at"] = now_iso
            pods[safe_pod] = rec
            doc["pods"] = pods
            doc["updated_at"] = now_iso
            cns_board._spi_write_json(
                root,
                _pods_path(root),
                doc,
                scope_id=_pods_backing_scope(pods),
                indent=2,
            )

    return {
        "ok": True,
        "pod_id": safe_pod,
        "fenced_epoch": old_epoch,
        "new_pod_epoch": new_epoch,
        "liveness_state": clean_liveness,
        "carrier_ref": ref_name,
        "commit_oid": commit_oid,
        "fenced_at": now_iso,
    }


def mark_pod_epoch_recovered(
    repo_root: Path | str | None = None,
    *,
    pod_id: str,
    recovered_to_pod: str,
    fenced_epoch: int,
    carrier_path: Path | str | None = None,
    actor: str = "cns-pod-recover",
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Transition a ``dead_fenced`` pod to ``recovered`` while preserving its monotonic ``pod_epoch``."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    safe_target = _validate_safe_token(recovered_to_pod, label="recovered_to_pod")
    root = _resolve_root(repo_root) if repo_root is not None else None
    carrier = Path(carrier_path).expanduser().resolve() if carrier_path is not None else root
    ref_name = f"{POD_EPOCH_REF_PREFIX}/{safe_pod}"
    now_iso = _utc_now_iso()
    cur_ep = max(
        int(fenced_epoch) + 1,
        current_pod_epoch(safe_pod, carrier_path=carrier, repo_root=root, git_bin=git_bin),
    )

    payload: dict[str, Any] = {
        "version": 1,
        "pod_id": safe_pod,
        "pod_epoch": cur_ep,
        "fenced_epoch": int(fenced_epoch),
        "liveness_state": "recovered",
        "recovered_to_pod": safe_target,
        "reason": f"recovered_to:{safe_target}",
        "updated_by": str(actor or "cns-pod-recover"),
        "updated_at": now_iso,
    }

    commit_oid = ""
    for gdir in [d for d in (carrier, root) if d is not None and _is_git_dir_or_repo(d)]:
        old_oid, _ = _read_carrier_json_ref(gdir, ref_name, POD_EPOCH_BLOB_NAME, git_bin=git_bin)
        ok, new_oid, _ = _write_carrier_json_ref_cas(
            gdir,
            ref_name,
            POD_EPOCH_BLOB_NAME,
            payload,
            old_oid,
            commit_msg=f"cns pod recovered {safe_pod} -> {safe_target} at epoch {cur_ep}",
            git_bin=git_bin,
        )
        if ok and not commit_oid:
            commit_oid = new_oid

    if root is not None:
        with cns_board._flock_path(_fleet_lock_path(root)):
            doc = _load_json_doc(root, _pods_path(root), _default_pods_doc)
            pods = dict(doc.get("pods") or {})
            rec = dict(pods.get(safe_pod) or {"pod_id": safe_pod, "domain": "default", "scope_id": "public"})
            rec["pod_epoch"] = cur_ep
            rec["fenced_epoch"] = int(fenced_epoch)
            rec["liveness_state"] = "recovered"
            rec["status"] = "recovered"
            rec["recovered_to_pod"] = safe_target
            rec["recovered_at"] = now_iso
            pods[safe_pod] = rec
            doc["pods"] = pods
            doc["updated_at"] = now_iso
            cns_board._spi_write_json(
                root,
                _pods_path(root),
                doc,
                scope_id=_pods_backing_scope(pods),
                indent=2,
            )

    return {
        "ok": True,
        "pod_id": safe_pod,
        "pod_epoch": cur_ep,
        "fenced_epoch": int(fenced_epoch),
        "liveness_state": "recovered",
        "recovered_to_pod": safe_target,
        "commit_oid": commit_oid,
    }


def reactivate_pod_epoch(
    repo_root: Path | str | None = None,
    *,
    pod_id: str,
    carrier_path: Path | str | None = None,
    expected_epoch: int | None = None,
    reason: str = "explicit_rebootstrap",
    actor: str = "operator",
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Explicitly re-bootstrap a ``dead_fenced``/``recovered`` pod by bumping monotonic ``pod_epoch (E -> E + 1)`` to ``healthy``."""
    return fence_pod_epoch(
        repo_root,
        pod_id=pod_id,
        carrier_path=carrier_path,
        expected_epoch=expected_epoch,
        reason=reason,
        actor=actor,
        liveness_state="healthy",
        git_bin=git_bin,
    )


def _resolve_beacon_signing_key(
    repo_root: Path | None,
    explicit_secret: str | bytes | None = None,
) -> bytes:
    if explicit_secret is not None:
        raw = explicit_secret.encode("utf-8") if isinstance(explicit_secret, str) else bytes(explicit_secret)
        if raw:
            return raw
    env_sec = os.environ.get("CNS_POD_BEACON_SECRET") or os.environ.get("CNS_RUN_TOKEN") or ""
    if env_sec.strip():
        return env_sec.strip().encode("utf-8")
    if repo_root is not None:
        key_path = cns_config.resolve_repo_state_dir(repo_root, ".cns-local", for_write=True) / "pod_beacon_secret.json"
        existing = cns_board._spi_read_text(repo_root, key_path)
        if existing:
            try:
                doc = json.loads(existing)
                k_hex = str(doc.get("hmac_key_hex") or "").strip()
                if len(k_hex) >= 32:
                    return bytes.fromhex(k_hex)
            except ValueError:
                pass
        fresh_hex = os.urandom(32).hex()
        cns_board._spi_write_json(
            repo_root,
            key_path,
            {"version": 1, "hmac_key_hex": fresh_hex, "created_at": _utc_now_iso()},
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
            indent=2,
            mode=0o600,
        )
        return bytes.fromhex(fresh_hex)
    return b"cns-shadow-default-key"


def _canonical_beacon_signing_bytes(beacon: Mapping[str, Any]) -> bytes:
    core = {
        "event": str(beacon.get("event") or ""),
        "pod_id": str(beacon.get("pod_id") or ""),
        "pod_epoch": int(beacon.get("pod_epoch") or 0),
        "scope_id": str(beacon.get("scope_id") or ""),
        "checkpoint_oid": str(beacon.get("checkpoint_oid") or ""),
        "manifest_sha256": str(beacon.get("manifest_sha256") or ""),
        "evicted_epoch": float(beacon.get("evicted_epoch") or 0.0),
    }
    return json.dumps(core, sort_keys=True, separators=(",", ":")).encode("utf-8")


def mint_pod_eviction_beacon(
    *,
    pod_id: str,
    pod_epoch: int,
    scope_id: str = "public",
    checkpoint_oid: str = "",
    manifest_sha256: str = "",
    repo_root: Path | str | None = None,
    signing_secret: str | bytes | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Mint an HMAC-SHA256 signed ``SIGTERM_EVICTED`` preemption beacon."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    norm_scope = cns_storage.normalize_scope_id(scope_id)
    root = _resolve_root(repo_root) if repo_root is not None else None
    ts = round(float(now_ts) if now_ts is not None else time.time(), 3)
    beacon: dict[str, Any] = {
        "version": 1,
        "event": "SIGTERM_EVICTED",
        "pod_id": safe_pod,
        "pod_epoch": int(pod_epoch),
        "scope_id": norm_scope,
        "checkpoint_oid": str(checkpoint_oid or ""),
        "manifest_sha256": str(manifest_sha256 or ""),
        "evicted_epoch": ts,
        "evicted_at": _utc_now_iso(),
    }
    key = _resolve_beacon_signing_key(root, signing_secret)
    sig = hmac.new(key, _canonical_beacon_signing_bytes(beacon), hashlib.sha256).hexdigest()
    beacon["signature"] = f"hmac-sha256:{sig}"
    return beacon


def verify_pod_eviction_beacon(
    beacon: Mapping[str, Any] | None,
    *,
    expected_pod_id: str | None = None,
    repo_root: Path | str | None = None,
    signing_secret: str | bytes | None = None,
) -> bool:
    """Verify authenticity of a ``SIGTERM_EVICTED`` preemption beacon in constant time."""
    if not isinstance(beacon, Mapping):
        return False
    if str(beacon.get("event") or "") != "SIGTERM_EVICTED":
        return False
    b_pod = str(beacon.get("pod_id") or "").strip()
    if not b_pod or (expected_pod_id and b_pod != str(expected_pod_id).strip()):
        return False
    raw_sig = str(beacon.get("signature") or "").strip()
    if not raw_sig.startswith("hmac-sha256:"):
        return False
    sig_hex = raw_sig.split(":", 1)[1].strip().lower()
    root = _resolve_root(repo_root) if repo_root is not None else None
    key = _resolve_beacon_signing_key(root, signing_secret)
    expected_hex = hmac.new(key, _canonical_beacon_signing_bytes(beacon), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig_hex, expected_hex)


def read_pod_eviction_beacon(
    pod_id: str,
    *,
    carrier_path: Path | str,
    repo_root: Path | str | None = None,
    signing_secret: str | bytes | None = None,
    git_bin: str | None = None,
) -> dict[str, Any] | None:
    """Read and verify a ``SIGTERM_EVICTED`` beacon from ``refs/cns/pod-evictions/<pod_id>``."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    carrier = Path(carrier_path).expanduser().resolve()
    ref_name = f"{POD_EVICTION_REF_PREFIX}/{safe_pod}"
    _oid, doc = _read_carrier_json_ref(carrier, ref_name, POD_EVICTION_BLOB_NAME, git_bin=git_bin)
    if doc is None:
        return None
    valid = verify_pod_eviction_beacon(
        doc,
        expected_pod_id=safe_pod,
        repo_root=repo_root,
        signing_secret=signing_secret,
    )
    out = dict(doc)
    out["verified"] = valid
    return out


def evaluate_pod_liveness(
    pod_record: Mapping[str, Any] | None,
    *,
    now_ts: float | None = None,
    failover_cfg: Mapping[str, Any] | None = None,
    eviction_beacon_verified: bool = False,
) -> dict[str, Any]:
    """Evaluate pod liveness transition (``healthy -> suspect -> dead_fenced -> recovered``).

    A pod transitions to ``suspect`` once ``elapsed > pod_heartbeat_ttl_s`` and only
    becomes eligible for ``dead_fenced`` once ``elapsed >= pod_heartbeat_ttl_s + skew_grace_seconds``
    (default ``+ 60s``) OR a signed ``SIGTERM_EVICTED`` beacon is verified.
    """
    eff_now = float(now_ts) if now_ts is not None else time.time()
    cfg = dict(DEFAULT_POD_FAILOVER_CONFIG_FALLBACK)
    if isinstance(failover_cfg, Mapping):
        cfg.update(failover_cfg)
    ttl_s = float(cfg["pod_heartbeat_ttl_s"])
    skew_s = float(cfg["skew_grace_seconds"])
    fence_deadline_s = ttl_s + skew_s

    rec = dict(pod_record) if isinstance(pod_record, Mapping) else {}
    cur_state = str(rec.get("liveness_state") or rec.get("status") or "healthy").strip().lower()
    if cur_state == "recovered":
        return {
            "liveness_state": "recovered",
            "ttl_and_skew_grace_elapsed_or_evicted": True,
            "elapsed_s": 0.0,
            "ttl_s": ttl_s,
            "skew_grace_seconds": skew_s,
            "fence_deadline_s": fence_deadline_s,
            "eviction_beacon_verified": bool(eviction_beacon_verified),
        }
    if cur_state == "dead_fenced":
        return {
            "liveness_state": "dead_fenced",
            "ttl_and_skew_grace_elapsed_or_evicted": True,
            "elapsed_s": fence_deadline_s,
            "ttl_s": ttl_s,
            "skew_grace_seconds": skew_s,
            "fence_deadline_s": fence_deadline_s,
            "eviction_beacon_verified": bool(eviction_beacon_verified),
        }

    hb_raw = rec.get("last_heartbeat_epoch", rec.get("heartbeat_epoch"))
    hb_ts = float(hb_raw) if isinstance(hb_raw, (int, float)) and not isinstance(hb_raw, bool) else eff_now
    elapsed_s = max(0.0, eff_now - hb_ts)

    if eviction_beacon_verified or elapsed_s >= fence_deadline_s:
        next_state = "dead_fenced"
        eligible = True
    elif elapsed_s > ttl_s:
        next_state = "suspect"
        eligible = False
    else:
        next_state = "healthy"
        eligible = False

    return {
        "liveness_state": next_state,
        "ttl_and_skew_grace_elapsed_or_evicted": eligible,
        "elapsed_s": round(elapsed_s, 3),
        "ttl_s": ttl_s,
        "skew_grace_seconds": skew_s,
        "fence_deadline_s": fence_deadline_s,
        "eviction_beacon_verified": bool(eviction_beacon_verified),
    }


def advance_pod_liveness_watchdog(
    repo_root: Path | str,
    *,
    carrier_path: Path | str | None = None,
    pod_id: str | None = None,
    now_ts: float | None = None,
    auto_fence: bool = True,
    signing_secret: str | bytes | None = None,
    cfg: Mapping[str, Any] | None = None,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Advance fleet liveness transitions (``healthy -> suspect -> dead_fenced``) and CAS-fence dead pods."""
    root = _resolve_root(repo_root)
    eff_now = float(now_ts) if now_ts is not None else time.time()
    carrier = Path(carrier_path).expanduser().resolve() if carrier_path is not None else root

    with cns_board._flock_path(_fleet_lock_path(root)):
        pods_doc = _load_json_doc(root, _pods_path(root), _default_pods_doc)
        pods_map = dict(pods_doc.get("pods") or {})

    transitions: list[dict[str, Any]] = []
    fenced_pods: list[dict[str, Any]] = []
    target_ids = [_validate_safe_token(pod_id, label="pod_id")] if pod_id else sorted(pods_map.keys())

    for pid in target_ids:
        rec = pods_map.get(pid)
        if not isinstance(rec, Mapping):
            continue
        p_cfg = load_pod_failover_config(root, cfg=cfg, pod_id=pid)
        beacon = read_pod_eviction_beacon(
            pid,
            carrier_path=carrier,
            repo_root=root,
            signing_secret=signing_secret,
            git_bin=git_bin,
        )
        beacon_ok = bool(beacon and beacon.get("verified"))
        verdict = evaluate_pod_liveness(
            rec,
            now_ts=eff_now,
            failover_cfg=p_cfg,
            eviction_beacon_verified=beacon_ok,
        )
        prev_state = str(rec.get("liveness_state") or rec.get("status") or "healthy").strip().lower()
        new_state = verdict["liveness_state"]

        if new_state == "suspect" and prev_state != "suspect":
            with cns_board._flock_path(_fleet_lock_path(root)):
                fresh_doc = _load_json_doc(root, _pods_path(root), _default_pods_doc)
                fresh_pods = dict(fresh_doc.get("pods") or {})
                upd = dict(fresh_pods.get(pid) or rec)
                upd["liveness_state"] = "suspect"
                upd["status"] = "suspect"
                fresh_pods[pid] = upd
                fresh_doc["pods"] = fresh_pods
                fresh_doc["updated_at"] = _utc_now_iso()
                cns_board._spi_write_json(
                    root,
                    _pods_path(root),
                    fresh_doc,
                    scope_id=_pods_backing_scope(fresh_pods),
                    indent=2,
                )
            transitions.append({"pod_id": pid, "from": prev_state, "to": "suspect", **verdict})
        elif new_state == "dead_fenced" and prev_state not in ("dead_fenced", "recovered"):
            if auto_fence:
                reason = "sigterm_evicted_beacon" if beacon_ok else "ttl_and_skew_grace_elapsed"
                f_res = fence_pod_epoch(
                    root,
                    pod_id=pid,
                    carrier_path=carrier,
                    reason=reason,
                    actor="pod-liveness-watchdog",
                    eviction_beacon=beacon if beacon_ok else None,
                    liveness_state="dead_fenced",
                    git_bin=git_bin,
                )
                fenced_pods.append(f_res)
                transitions.append({"pod_id": pid, "from": prev_state, "to": "dead_fenced", "fence": f_res, **verdict})
            else:
                transitions.append({"pod_id": pid, "from": prev_state, "to": "dead_fenced_pending", **verdict})
        else:
            transitions.append({"pod_id": pid, "from": prev_state, "to": new_state, **verdict})

    return {
        "ok": True,
        "evaluated_at_epoch": eff_now,
        "transitions": transitions,
        "fenced_pods": fenced_pods,
    }


def _scan_bytes_for_secrets(raw_bytes: bytes) -> bool:
    if __package__:
        from . import cns_secret_patterns as _csp
    else:  # pragma: no cover
        import cns_secret_patterns as _csp  # type: ignore[no-redef]
    text = raw_bytes.decode("utf-8", errors="replace")
    has_cred_fn = getattr(_csp, "has_raw_credential", None)
    if callable(has_cred_fn) and bool(has_cred_fn(text)):
        return True
    for _label, pat in _csp.SECRET_PATTERNS:
        if pat.search(text):
            return True
    return False


def _scan_bytes_for_secrets_or_priv06(
    repo_root: Path | None,
    raw_bytes: bytes,
    *,
    target_scope: str = "public",
) -> bool:
    """Return True if ``raw_bytes`` contains raw credentials or a PRIV-06 private reference leak."""
    if not raw_bytes:
        return False
    if _scan_bytes_for_secrets(raw_bytes):
        return True
    if repo_root is not None and str(target_scope or "").strip() == cns_storage.SCOPE_PUBLIC:
        try:
            if __package__:
                from . import cns_privacy as _cpriv_scan
            else:  # pragma: no cover
                import cns_privacy as _cpriv_scan  # type: ignore[no-redef]
            text = raw_bytes.decode("utf-8", errors="replace")
            hits = _cpriv_scan.check_priv06_references(repo_root, body=text)
            if hits:
                return True
        except Exception:  # noqa: BLE001
            return True
    return False


def _is_excluded_private_checkpoint_key(logical_key: str) -> bool:
    """Return True for ``OWNER_INBOX.md`` and local-private back-office paths excluded from shared checkpoints."""
    norm = str(logical_key or "").replace("\\", "/").strip("/")
    if not norm:
        return True
    parts = norm.split("/")
    base = parts[-1]
    if base == "OWNER_INBOX.md" or base.startswith(".env"):
        return True
    if norm.startswith((".cns-local/", ".eos-local/", ".cns-board/", ".eos-board/", "internal/private/", "internal/founder-private/")):
        return True
    return any(seg in (".cns-local", ".eos-local", "vault") for seg in parts)


def _batch_write_git_blobs(
    carrier: Path,
    payloads: Sequence[bytes],
    *,
    git_bin: str | None = None,
) -> list[str]:
    """Write ``payloads`` into ``carrier`` Git object DB in ``O(1)`` subprocesses (0 raw file IO)."""
    if not payloads:
        return []
    unique_payloads: list[bytes] = []
    digest_to_idx: dict[bytes, int] = {}
    payload_indices: list[int] = []
    for raw in payloads:
        b = bytes(raw)
        dg = hashlib.sha256(b).digest()
        idx = digest_to_idx.get(dg)
        if idx is None:
            idx = len(unique_payloads)
            digest_to_idx[dg] = idx
            unique_payloads.append(b)
        payload_indices.append(idx)

    unique_oids: list[str] = []
    if len(unique_payloads) > 1:
        stream_chunks: list[bytes] = []
        for i, b in enumerate(unique_payloads, start=1):
            stream_chunks.append(f"blob\nmark :{i}\ndata {len(b)}\n".encode("ascii"))
            stream_chunks.append(b)
            stream_chunks.append(b"\n")
        for i in range(1, len(unique_payloads) + 1):
            stream_chunks.append(f"get-mark :{i}\n".encode("ascii"))
        stream_chunks.append(b"done\n")
        fi_proc = _run_git_bytes(
            carrier,
            ["fast-import", "--quiet", "--cat-blob-fd=1"],
            git_bin=git_bin,
            input_bytes=b"".join(stream_chunks),
        )
        if fi_proc.returncode == 0:
            cand_oids = [
                ln.strip()
                for ln in fi_proc.stdout.decode("utf-8", errors="replace").splitlines()
                if _HEX_OID_RE.match(ln.strip())
            ]
            if len(cand_oids) == len(unique_payloads):
                unique_oids = cand_oids

    if not unique_oids:
        for b in unique_payloads:
            hp = _run_git_bytes(carrier, ["hash-object", "-w", "--stdin"], git_bin=git_bin, input_bytes=b)
            if hp.returncode != 0:
                raise RuntimeError(
                    f"git hash-object failed on carrier: {hp.stderr.decode('utf-8', errors='replace').strip()}"
                )
            unique_oids.append(hp.stdout.decode("utf-8", errors="replace").strip())

    return [unique_oids[idx] for idx in payload_indices]


def evaluate_checkpoint_privacy_gate(
    op: str,
    *,
    repo_root: Path | str,
    scope_id: str,
    has_secret_or_priv06: bool = False,
    remote_push_writable: bool = True,
    is_public_remote: bool = False,
    repo_security_ok: bool = True,
) -> str:
    """PRIV-06 gate for ``push_checkpoint``, ``push_shadow``, and ``pull_checkpoint`` via ``cns_privacy.evaluate_ref_sync_privacy_gate``."""
    if __package__:
        from . import cns_privacy as _cpriv
    else:  # pragma: no cover
        import cns_privacy as _cpriv  # type: ignore[no-redef]

    clean_op = str(op or "").strip()
    if clean_op not in ("push_checkpoint", "push_shadow", "pull_checkpoint"):
        raise ValueError(f"Unsupported checkpoint ref op: {op!r}")

    norm_scope = cns_storage.normalize_scope_id(scope_id)
    mapped_scope = (
        norm_scope
        if norm_scope in ("public", "repo_private", "local_private")
        else ("local_private" if is_public_remote else "repo_private")
    )
    root = _resolve_root(repo_root)
    policy = _cpriv.load_privacy_policy(root)
    posture = str(policy.get("repo_posture") or "private_may_publish").strip().lower()
    posture_allows_repo_private = bool(
        not is_public_remote and posture in ("private_team", "local_only")
    )

    underlying_op = "pull" if clean_op == "pull_checkpoint" else "push_board"
    decision = _cpriv.evaluate_ref_sync_privacy_gate(
        underlying_op,
        bool(repo_security_ok),
        mapped_scope,
        posture_allows_repo_private,
        bool(has_secret_or_priv06),
        bool(remote_push_writable),
    )
    if decision == "allow_push_board":
        return "allow_push_checkpoint" if clean_op == "push_checkpoint" else "allow_push_shadow"
    if decision == "allow_pull":
        return "allow_pull_checkpoint"
    return decision


def publish_live_step_snapshot(
    worktree_or_repo: Path | str,
    *,
    carrier_path: Path | str | None = None,
    pod_id: str,
    scope_id: str = "public",
    slot_key: str = "default",
    step_index: int,
    card_id: str = "",
    epic_id: str = "",
    goal_id: str = "",
    pod_epoch: int | None = None,
    inflight_step: Mapping[str, Any] | None = None,
    is_public_remote: bool = False,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Capture a zero-checkout working-tree snapshot via ``git write-tree``/``commit-tree`` to ``refs/cns/live/<scope_hash>/<pod_id>/<hmac_slot_16>``."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    if isinstance(step_index, bool) or not isinstance(step_index, int) or step_index < 0:
        raise ValueError(f"step_index must be a non-negative integer, got {step_index!r}")
    norm_scope = cns_storage.normalize_scope_id(scope_id)
    work_dir = Path(worktree_or_repo).expanduser().resolve()
    root = _resolve_root(work_dir)
    carrier = Path(carrier_path).expanduser().resolve() if carrier_path is not None else None

    verified_epoch = assert_pod_epoch_current(
        safe_pod,
        pod_epoch,
        carrier_path=carrier,
        repo_root=root,
        surface="publish_live_step_snapshot",
        git_bin=git_bin,
    )

    if __package__:
        from . import cns_privacy as _cpriv_live
    else:  # pragma: no cover
        import cns_privacy as _cpriv_live  # type: ignore[no-redef]

    beacon_key = _resolve_beacon_signing_key(root)
    pre_route = _cpriv_live.route_shadow_ref_sync(
        root,
        op="push_shadow",
        scope_id=norm_scope,
        pod_id=safe_pod,
        slot_key=slot_key,
        hmac_secret=beacon_key,
        has_secret_or_priv06=False,
        is_public_remote=is_public_remote,
    )
    if not pre_route.get("push_allowed"):
        raise PodCheckpointPrivacyError(
            f"PRIV-06 blocked live shadow ref publish for scope={norm_scope!r}: {pre_route['decision']}",
            decision=str(pre_route["decision"]),
            scope_id=norm_scope,
        )

    live_ref = str(pre_route["ref_name"])
    slot_hmac_16 = str(pre_route["hmac_slot_16"])
    sh = str(pre_route["scope_hash"])
    head_rev = _run_git_bytes(work_dir, ["rev-parse", "--verify", "--quiet", "HEAD"], git_bin=git_bin)
    head_oid = head_rev.stdout.decode("utf-8", errors="replace").strip() if head_rev.returncode == 0 else ""

    inflight_bytes = (
        json.dumps(dict(inflight_step), sort_keys=True, ensure_ascii=False).encode("utf-8")
        if isinstance(inflight_step, Mapping)
        else b""
    )
    live_has_leak = _scan_bytes_for_secrets_or_priv06(root, inflight_bytes, target_scope=norm_scope)

    # Zero-checkout tree capture using an isolated temporary GIT_INDEX_FILE (never touches HEAD or user index).
    with tempfile.TemporaryDirectory(prefix="cns_live_idx_") as tmp_idx_dir:
        idx_env = {"GIT_INDEX_FILE": str(Path(tmp_idx_dir) / "index")}
        if _HEX_OID_RE.match(head_oid):
            _run_git_bytes(work_dir, ["read-tree", "HEAD"], git_bin=git_bin, extra_env=idx_env)
        add_proc = _run_git_bytes(work_dir, ["add", "-A"], git_bin=git_bin, extra_env=idx_env)
        if add_proc.returncode != 0:
            raise RuntimeError(
                f"git add -A in temporary index failed: {add_proc.stderr.decode('utf-8', errors='replace').strip()}"
            )
        # Strip local-private / OWNER_INBOX / .env paths from temporary index before scanning or writing tree.
        _run_git_bytes(
            work_dir,
            [
                "rm",
                "--cached",
                "-r",
                "--ignore-unmatch",
                "--",
                ".cns-local",
                ".eos-local",
                ".cns-board",
                ".eos-board",
                "internal/private",
                "internal/founder-private",
                ":(glob)**/OWNER_INBOX.md",
                ":(glob)**/.env",
                ":(glob)**/.env.*",
            ],
            git_bin=git_bin,
            extra_env=idx_env,
        )
        if not live_has_leak:
            changed_oids: list[str] = []
            if _HEX_OID_RE.match(head_oid):
                diff_p = _run_git_bytes(
                    work_dir,
                    ["diff-index", "--cached", "--diff-filter=AM", "HEAD"],
                    git_bin=git_bin,
                    extra_env=idx_env,
                )
                if diff_p.returncode == 0:
                    for dline in diff_p.stdout.decode("utf-8", errors="replace").splitlines():
                        meta_part = dline.split("\t", 1)[0].split()
                        if len(meta_part) >= 4 and _HEX_OID_RE.match(meta_part[3]):
                            changed_oids.append(meta_part[3])
            else:
                ls_p = _run_git_bytes(work_dir, ["ls-files", "-s"], git_bin=git_bin, extra_env=idx_env)
                if ls_p.returncode == 0:
                    for lline in ls_p.stdout.decode("utf-8", errors="replace").splitlines():
                        lparts = lline.split()
                        if len(lparts) >= 2 and _HEX_OID_RE.match(lparts[1]):
                            changed_oids.append(lparts[1])
            if changed_oids:
                batch_in = ("\n".join(dict.fromkeys(changed_oids)) + "\n").encode("ascii")
                cat_p = _run_git_bytes(work_dir, ["cat-file", "--batch"], git_bin=git_bin, input_bytes=batch_in)
                if cat_p.returncode == 0 and _scan_bytes_for_secrets_or_priv06(
                    root, cat_p.stdout, target_scope=norm_scope
                ):
                    live_has_leak = True

        if live_has_leak:
            post_route = _cpriv_live.route_shadow_ref_sync(
                root,
                op="push_shadow",
                scope_id=norm_scope,
                pod_id=safe_pod,
                slot_key=slot_key,
                hmac_secret=beacon_key,
                has_secret_or_priv06=True,
                is_public_remote=is_public_remote,
            )
            raise PodCheckpointPrivacyError(
                f"PRIV-06 / secret-hygiene gate blocked live shadow snapshot: {post_route['decision']}",
                decision=str(post_route["decision"]),
                scope_id=norm_scope,
            )

        wt_proc = _run_git_bytes(work_dir, ["write-tree"], git_bin=git_bin, extra_env=idx_env)
        if wt_proc.returncode != 0:
            raise RuntimeError(
                f"git write-tree failed: {wt_proc.stderr.decode('utf-8', errors='replace').strip()}"
            )
        tree_oid = wt_proc.stdout.decode("utf-8", errors="replace").strip()

    prev_rev = _run_git_bytes(work_dir, ["rev-parse", "--verify", "--quiet", f"{live_ref}^{{commit}}"], git_bin=git_bin)
    prev_oid = prev_rev.stdout.decode("utf-8", errors="replace").strip() if prev_rev.returncode == 0 else ""

    meta_trailer = {
        "pod_id": safe_pod,
        "pod_epoch": verified_epoch,
        "scope_id": norm_scope,
        "step_index": int(step_index),
        "card_id": str(card_id or ""),
        "epic_id": str(epic_id or ""),
        "goal_id": str(goal_id or ""),
        "tree_oid": tree_oid,
        "inflight_step": dict(inflight_step) if isinstance(inflight_step, Mapping) else None,
        "captured_at": _utc_now_iso(),
    }
    c_args = ["commit-tree", tree_oid]
    if _HEX_OID_RE.match(prev_oid):
        c_args.extend(["-p", prev_oid])
    elif _HEX_OID_RE.match(head_oid):
        c_args.extend(["-p", head_oid])
    commit_msg = f"cns-live-step {step_index}\n\nCNS-STEP-META: {json.dumps(meta_trailer, sort_keys=True, separators=(',', ':'))}\n"
    ct_proc = _run_git_bytes(work_dir, c_args, git_bin=git_bin, input_bytes=commit_msg.encode("utf-8"))
    if ct_proc.returncode != 0:
        raise RuntimeError(
            f"git commit-tree failed: {ct_proc.stderr.decode('utf-8', errors='replace').strip()}"
        )
    commit_oid = ct_proc.stdout.decode("utf-8", errors="replace").strip()

    old_arg = prev_oid if _HEX_OID_RE.match(prev_oid) else ("0" * len(commit_oid))
    up_local = _run_git_bytes(
        work_dir,
        ["update-ref", "-m", f"cns live step {step_index}", live_ref, commit_oid, old_arg],
        git_bin=git_bin,
    )
    if up_local.returncode != 0:
        raise RuntimeError(
            f"git update-ref {live_ref} failed: {up_local.stderr.decode('utf-8', errors='replace').strip()}"
        )

    if carrier is not None and _is_git_dir_or_repo(carrier) and carrier != work_dir:
        assert_pod_epoch_current(
            safe_pod,
            pod_epoch,
            carrier_path=carrier,
            repo_root=root,
            surface="publish_live_step_snapshot:carrier_push",
            git_bin=git_bin,
        )
        fp = _run_git_bytes(
            carrier,
            ["fetch", str(work_dir), f"+{live_ref}:{live_ref}"],
            git_bin=git_bin,
        )
        if fp.returncode != 0:
            raise RuntimeError(
                f"Failed syncing live step ref {live_ref} to carrier {carrier}: "
                f"{fp.stderr.decode('utf-8', errors='replace').strip()}"
            )

    return {
        "ok": True,
        "pod_id": safe_pod,
        "pod_epoch": verified_epoch,
        "scope_id": norm_scope,
        "live_ref": live_ref,
        "slot_hmac_16": slot_hmac_16,
        "step_index": int(step_index),
        "commit_oid": commit_oid,
        "tree_oid": tree_oid,
        "meta": meta_trailer,
    }


def _parse_step_commit_meta(git_dir: Path, commit_oid: str, live_ref: str, *, git_bin: str | None = None) -> dict[str, Any]:
    proc = _run_git_bytes(git_dir, ["cat-file", "-p", commit_oid], git_bin=git_bin)
    tree_oid = ""
    meta: dict[str, Any] = {}
    if proc.returncode == 0:
        text = proc.stdout.decode("utf-8", errors="replace")
        for line in text.splitlines():
            if line.startswith("tree ") and not tree_oid:
                tree_oid = line.split(" ", 1)[1].strip()
            elif line.startswith("CNS-STEP-META: "):
                try:
                    parsed = json.loads(line[len("CNS-STEP-META: ") :].strip())
                    if isinstance(parsed, Mapping):
                        meta = dict(parsed)
                except ValueError:
                    pass
    return {
        "live_ref": live_ref,
        "commit_oid": commit_oid,
        "tree_oid": str(meta.get("tree_oid") or tree_oid),
        "step_index": int(meta.get("step_index") or 0),
        "card_id": str(meta.get("card_id") or ""),
        "epic_id": str(meta.get("epic_id") or ""),
        "goal_id": str(meta.get("goal_id") or ""),
        "pod_epoch": int(meta.get("pod_epoch") or 1),
        "inflight_step": meta.get("inflight_step"),
        "captured_at": str(meta.get("captured_at") or ""),
    }


def _collect_pod_checkpoint_components(
    root: Path,
    *,
    pod_id: str,
    scope_id: str,
    carrier: Path,
    live_worktrees: Sequence[Path | str] | None = None,
    active_goals: Sequence[str] | None = None,
    epic_ids: Sequence[str] | None = None,
    since_fact_seq: int = 0,
    prev_cortex_facts: Sequence[Mapping[str, Any]] | None = None,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Gather PRIV-06-filtered live step OIDs, ``cortex_subtasks`` (`depth 2..12`), Cortex deltas, and `_cns/` + `verify-*.log` blobs."""
    if __package__:
        from . import cns_cortex as _cx
    else:  # pragma: no cover
        import cns_cortex as _cx  # type: ignore[no-redef]

    norm_scope = cns_storage.normalize_scope_id(scope_id)
    sh = _scope_hash_16(norm_scope)
    scope_viewer = cns_storage.ViewerContext.create(
        f"pod-checkpoint:{pod_id}",
        visible=frozenset({norm_scope, cns_storage.SCOPE_PUBLIC}),
    )
    lattice = cns_storage.ScopeLattice()

    # (a) Sync & enumerate zero-checkout live step refs `refs/cns/live/<sh>/<pod_id>/*`
    live_prefix = f"{POD_LIVE_STEP_REF_PREFIX}/{sh}/{pod_id}"
    sources_to_sync: list[Path] = [root]
    for wt in live_worktrees or ():
        wtp = Path(wt).expanduser().resolve()
        if _is_git_dir_or_repo(wtp) and wtp not in sources_to_sync:
            sources_to_sync.append(wtp)
    for src_git in sources_to_sync:
        if src_git != carrier and _is_git_dir_or_repo(src_git):
            _run_git_bytes(
                carrier,
                ["fetch", str(src_git), f"+{live_prefix}/*:{live_prefix}/*"],
                git_bin=git_bin,
            )

    live_steps: list[dict[str, Any]] = []
    ls_live = _run_git_bytes(
        carrier,
        ["for-each-ref", "--format=%(refname) %(objectname)", f"{live_prefix}/"],
        git_bin=git_bin,
    )
    if ls_live.returncode == 0:
        for line in ls_live.stdout.decode("utf-8", errors="replace").splitlines():
            parts = line.strip().split()
            if len(parts) == 2 and _HEX_OID_RE.match(parts[1]):
                live_steps.append(_parse_step_commit_meta(carrier, parts[1], parts[0], git_bin=git_bin))
    live_steps.sort(key=lambda s: (int(s["step_index"]), str(s["live_ref"])))

    # (b1) Collect `depth 2..12` `cortex_subtasks` across active goals
    discovered_goals: set[str] = {str(g).strip() for g in (active_goals or ()) if str(g).strip()}
    for st_meta in live_steps:
        if st_meta.get("goal_id"):
            discovered_goals.add(str(st_meta["goal_id"]))
        if st_meta.get("card_id"):
            discovered_goals.add(str(st_meta["card_id"]))

    use_sqlite_st = _cx._subtask_allow_plaintext_sqlite(root)
    if not discovered_goals:
        with cns_board._flock_path(_cx._cortex_lock_path(root)):
            if use_sqlite_st:
                try:
                    st_store = _cx._get_subtask_sqlite_store(root)
                    rows_g = st_store._board_db.run_read(
                        lambda conn: conn.execute(
                            "SELECT DISTINCT goal_id FROM cortex_subtasks WHERE mount_id = ?",
                            (st_store.mount_id,),
                        ).fetchall()
                    )
                    for rg in rows_g:
                        if rg["goal_id"]:
                            discovered_goals.add(str(rg["goal_id"]))
                except Exception:  # noqa: BLE001
                    pass
            else:
                by_pair = _cx._load_subtasks_jsonl_scope_unlocked(root, norm_scope)
                for gid, _sid in by_pair.keys():
                    discovered_goals.add(gid)

    subtasks_rows: list[dict[str, Any]] = []
    skipped_private = 0
    for gid in sorted(discovered_goals):
        listed_st = _cx.list_cortex_subtasks(root, goal_id=gid, viewer=scope_viewer)
        for row in listed_st.get("subtasks") or ():
            r_sc = cns_storage.normalize_scope_id(str(row.get("scope_id") or "local_private"))
            if r_sc == cns_storage.SCOPE_LOCAL_PRIVATE or (
                r_sc != norm_scope and not lattice.leq(r_sc, norm_scope)
            ):
                skipped_private += 1
                continue
            subtasks_rows.append(dict(row))
    subtasks_rows.sort(key=lambda r: (str(r["goal_id"]), int(r["depth"]), str(r["subtask_id"])))

    # (b2) Collect Shared Cortex fact deltas respecting incremental `since_fact_seq` watermark + batched receipt blobs
    facts_by_key: dict[tuple[int, str], dict[str, Any]] = {}
    for prev_f in prev_cortex_facts or ():
        if isinstance(prev_f, Mapping):
            p_seq = int(prev_f.get("seq") or 0)
            p_fid = str(prev_f.get("fact_id") or "")
            facts_by_key[(p_seq, p_fid)] = dict(prev_f)

    new_receipt_payloads: list[bytes] = []
    new_receipt_refs: list[str] = []
    incremental_new_facts = 0
    max_fact_seq = int(since_fact_seq)
    cursor: str | None = None
    seen_c: set[str] = set()
    while True:
        page = _cx.list_cortex_facts(root, viewer=scope_viewer, limit=500, cursor=cursor)
        for frec in page.get("facts") or ():
            if not isinstance(frec, Mapping):
                continue
            f_sc = cns_storage.normalize_scope_id(str(frec.get("scope_id") or "local_private"))
            if f_sc == cns_storage.SCOPE_LOCAL_PRIVATE or (
                f_sc != norm_scope and not lattice.leq(f_sc, norm_scope)
            ):
                skipped_private += 1
                continue
            f_seq = int(frec.get("seq") or 0)
            f_id = str(frec.get("fact_id") or "")
            if f_seq > max_fact_seq:
                max_fact_seq = f_seq
            if prev_cortex_facts is not None and f_seq <= since_fact_seq and (f_seq, f_id) in facts_by_key:
                continue
            item = dict(frec)
            incremental_new_facts += 1
            rcpt_sha = str(item.get("verify_receipt_sha") or "").strip()
            if rcpt_sha:
                rcpt_bytes = _cx.read_verified_cortex_receipt_bytes(
                    root,
                    rcpt_sha,
                    scope_id=f_sc,
                    viewer=scope_viewer,
                )
                if rcpt_bytes is not None:
                    sha_hex = _cx._normalize_sha256_hex(rcpt_sha)
                    if sha_hex:
                        new_receipt_refs.append(f"refs/cns/cortex-receipts/{_scope_hash_16(f_sc)}/{sha_hex}")
                        new_receipt_payloads.append(rcpt_bytes)
            facts_by_key[(f_seq, f_id)] = item
        nc = page.get("next_cursor")
        if not page.get("has_more") or not nc or str(nc) in seen_c:
            break
        seen_c.add(str(nc))
        cursor = str(nc)

    if new_receipt_payloads:
        rcpt_oids = _batch_write_git_blobs(carrier, new_receipt_payloads, git_bin=git_bin)
        if len(new_receipt_refs) == 1:
            if _HEX_OID_RE.match(rcpt_oids[0]):
                _run_git_bytes(carrier, ["update-ref", new_receipt_refs[0], rcpt_oids[0]], git_bin=git_bin)
        else:
            stdin_cmds = "".join(
                f"update {r_ref} {r_oid}\n"
                for r_ref, r_oid in zip(new_receipt_refs, rcpt_oids)
                if _HEX_OID_RE.match(r_oid)
            )
            if stdin_cmds:
                _run_git_bytes(
                    carrier,
                    ["update-ref", "--stdin"],
                    git_bin=git_bin,
                    input_bytes=stdin_cmds.encode("utf-8"),
                )

    cortex_facts = [facts_by_key[k] for k in sorted(facts_by_key.keys())]

    # (c) Collect active card `_cns/` + `verify-*.log` artifacts for epics bound to `pod_id`
    registry = cns_storage.StoreRegistry.for_repo(root)
    mount_id = pod_id if registry.has_mount(pod_id) else cns_storage.DEFAULT_MOUNT
    m_reg = registry.get_mount(mount_id)
    target_epics: list[str] = [str(e).strip() for e in (epic_ids or ()) if str(e).strip()]
    if not target_epics:
        cfg_doc = cns_board._load_repo_cfg(root)
        mounts_map = (
            cfg_doc.get("storage", {}).get("mounts", {})
            if isinstance(cfg_doc, Mapping)
            and isinstance(cfg_doc.get("storage"), Mapping)
            and isinstance(cfg_doc.get("storage", {}).get("mounts"), Mapping)
            else {}
        )
        if pod_id in mounts_map and isinstance(mounts_map[pod_id], Mapping):
            target_epics = [
                str(e).strip() for e in (mounts_map[pod_id].get("epics") or ()) if str(e).strip()
            ]
        elif mount_id == cns_storage.DEFAULT_MOUNT:
            try:
                for ent in m_reg.provider.list_refs("specs", viewer=scope_viewer, recursive=True):
                    parts = ent.ref.logical_key.split("/")
                    if len(parts) >= 2 and parts[1].startswith("EPIC_"):
                        target_epics.append(parts[1])
            except Exception:  # noqa: BLE001
                pass

    artifacts: list[dict[str, Any]] = []
    for eid in sorted(set(target_epics)):
        prefix = f"specs/{eid}"
        try:
            entries = m_reg.provider.list_refs(prefix, viewer=scope_viewer, recursive=True)
        except Exception:  # noqa: BLE001
            entries = []
        for ent in sorted(entries, key=lambda e: e.ref.logical_key):
            lkey = ent.ref.logical_key
            is_cns_meta = "/_cns/" in lkey or "/_eos/" in lkey
            is_verify_log = "/evidence/verify-" in lkey and lkey.endswith(".log")
            if not (is_cns_meta or is_verify_log):
                continue
            if _is_excluded_private_checkpoint_key(lkey):
                skipped_private += 1
                continue
            ent_scope = cns_storage.normalize_scope_id(str(ent.scope_id or m_reg.default_scope))
            if ent_scope == cns_storage.SCOPE_LOCAL_PRIVATE or (
                ent_scope != norm_scope and not lattice.leq(ent_scope, norm_scope)
            ):
                skipped_private += 1
                continue
            res = m_reg.provider.read(ent.ref, viewer=scope_viewer)
            if not isinstance(res, cns_storage.Readable):
                continue
            raw_b = res.as_bytes()
            if "/work/" in lkey and lkey.endswith(".md"):
                txt_c = raw_b.decode("utf-8", errors="replace")
                if txt_c.startswith("---"):
                    end_fm = txt_c.find("\n---", 3)
                    if end_fm != -1:
                        try:
                            fm_c = cns_config.yaml_safe_load(txt_c[3:end_fm]) or {}
                            if isinstance(fm_c, Mapping):
                                raw_v = fm_c.get("visibility")
                                v_str = "private" if raw_v is True else str(raw_v or "").strip().lower()
                                raw_sc = str(fm_c.get("scope_id") or "").strip()
                                if (
                                    fm_c.get("private") is True
                                    or fm_c.get("local_private") is True
                                    or v_str in ("private", "local_private")
                                    or raw_sc == cns_storage.SCOPE_LOCAL_PRIVATE
                                ):
                                    skipped_private += 1
                                    continue
                                if v_str in ("repo_private", "tracked") and ent_scope == cns_storage.SCOPE_PUBLIC:
                                    ent_scope = cns_storage.SCOPE_REPO_PRIVATE
                                elif raw_sc and cns_storage.is_valid_scope_id(raw_sc):
                                    lub_c = lattice.least_upper_bound(ent_scope, raw_sc)
                                    ent_scope = lub_c if lub_c is not None else cns_storage.SCOPE_LOCAL_PRIVATE
                                if ent_scope == cns_storage.SCOPE_LOCAL_PRIVATE or (
                                    ent_scope != norm_scope and not lattice.leq(ent_scope, norm_scope)
                                ):
                                    skipped_private += 1
                                    continue
                        except Exception:  # noqa: BLE001
                            skipped_private += 1
                            continue
            sha_hex = hashlib.sha256(raw_b).hexdigest()
            artifacts.append(
                {
                    "epic_id": eid,
                    "logical_key": lkey,
                    "scope_id": ent_scope,
                    "sha256": sha_hex,
                    "size_bytes": len(raw_b),
                    "raw_bytes": raw_b,
                }
            )

    return {
        "live_steps": live_steps,
        "subtasks": subtasks_rows,
        "cortex_facts": cortex_facts,
        "last_fact_seq": max_fact_seq,
        "incremental_new_facts_count": incremental_new_facts,
        "artifacts": artifacts,
        "skipped_private": skipped_private,
    }


def export_pod_checkpoint_bundle(
    repo_root: Path | str,
    bundle_out: Path | str,
    *,
    carrier_path: Path | str,
    checkpoint_ref: str,
    manifest: Mapping[str, Any],
    subtasks_bytes: bytes,
    cortex_bytes: bytes,
    artifacts: Sequence[Mapping[str, Any]],
    live_refs: Sequence[str],
    cipher: str = "none",
    passphrase: str | bytes | None = None,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Export a deterministic tar.gz + SHA-256 (optionally ``cns_replica`` AEAD-encrypted) off-GitHub backup bundle."""
    if __package__:
        from . import cns_replica as _crep
    else:  # pragma: no cover
        import cns_replica as _crep  # type: ignore[no-redef]

    root = _resolve_root(repo_root)
    carrier = Path(carrier_path).expanduser().resolve()
    out_path = Path(bundle_out).expanduser()
    if not out_path.is_absolute():
        out_path = (root / out_path).resolve()

    scope_id = cns_storage.normalize_scope_id(str(manifest.get("scope_id") or "public"))
    eff_cipher = str(cipher or "none").strip().lower()
    if scope_id == cns_storage.SCOPE_LOCAL_PRIVATE and eff_cipher == "none":
        raise PodCheckpointPrivacyError(
            "PRIV-06 forbids exporting unencrypted local_private pod checkpoint bundles",
            decision="deny_priv06_unencrypted_local_private_bundle",
            scope_id=scope_id,
        )

    refs_to_bundle = [checkpoint_ref, *[r for r in live_refs if r]]
    git_bundle_bytes = b""
    with tempfile.TemporaryDirectory(prefix="cns_pod_gitbundle_") as tmp_bdir:
        tmp_bpath = Path(tmp_bdir) / "live_steps.bundle"
        bp = _run_git_bytes(
            carrier,
            ["bundle", "create", str(tmp_bpath), *refs_to_bundle],
            git_bin=git_bin,
        )
        if bp.returncode == 0 and tmp_bpath.is_file():
            git_bundle_bytes = _crep._spi_read_bytes(tmp_bpath)

    members: list[tuple[str, bytes]] = []
    members.append((POD_CHECKPOINT_SUBTASKS_NAME, subtasks_bytes))
    members.append((POD_CHECKPOINT_CORTEX_NAME, cortex_bytes))
    if git_bundle_bytes:
        members.append(("live_steps.bundle", git_bundle_bytes))
    for art in sorted(artifacts, key=lambda a: str(a["logical_key"])):
        lkey = PurePosixPath(str(art["logical_key"])).as_posix().lstrip("/")
        members.append((f"artifacts/{lkey}", bytes(art["raw_bytes"])))

    member_digests = [
        {"name": m_name, "sha256": hashlib.sha256(m_data).hexdigest(), "size_bytes": len(m_data)}
        for m_name, m_data in sorted(members, key=lambda x: x[0])
    ]
    bundle_manifest = {
        "format": "cns-pod-checkpoint-bundle/v1",
        "checkpoint_ref": checkpoint_ref,
        "checkpoint_manifest": dict(manifest),
        "members": member_digests,
    }
    manifest_bytes = (json.dumps(bundle_manifest, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    all_members = [(POD_CHECKPOINT_MANIFEST_NAME, manifest_bytes), *sorted(members, key=lambda x: x[0])]

    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tf:
        for m_name, m_data in all_members:
            ti = tarfile.TarInfo(name=m_name)
            ti.size = len(m_data)
            ti.mtime = 0
            ti.mode = 0o600
            ti.uid = 0
            ti.gid = 0
            ti.uname = ""
            ti.gname = ""
            tf.addfile(ti, io.BytesIO(m_data))

    gz_buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=gz_buf, mtime=0) as gzf:
        gzf.write(tar_buf.getvalue())
    archive_bytes = gz_buf.getvalue()
    content_sha256 = hashlib.sha256(archive_bytes).hexdigest()

    encrypted = False
    final_bytes = archive_bytes
    if eff_cipher != "none":
        final_bytes = _crep.encrypt_bundle_bytes(
            archive_bytes,
            cipher=eff_cipher,
            passphrase=passphrase,
            aad=b"cns-pod-checkpoint-bundle/v1",
        )
        encrypted = True

    bundle_sha256 = hashlib.sha256(final_bytes).hexdigest()
    _crep._spi_write_bytes(
        out_path,
        final_bytes,
        scope_id=scope_id if scope_id == cns_storage.SCOPE_LOCAL_PRIVATE else cns_storage.SCOPE_PUBLIC,
        mode=0o600,
        overwrite=True,
    )
    return {
        "ok": True,
        "bundle_path": str(out_path),
        "bundle_sha256": bundle_sha256,
        "content_sha256": content_sha256,
        "size_bytes": len(final_bytes),
        "encrypted": encrypted,
        "cipher": eff_cipher,
        "member_count": len(all_members),
    }


def import_pod_checkpoint_bundle(
    bundle_in: Path | str,
    *,
    carrier_path: Path | str | None = None,
    passphrase: str | bytes | None = None,
    expected_sha256: str | None = None,
    pod_id: str | None = None,
    pod_epoch: int | None = None,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Verify and unpack a portable ``--bundle-out`` pod checkpoint archive (restoring Git bundle refs when ``carrier_path`` given)."""
    if __package__:
        from . import cns_replica as _crep
    else:  # pragma: no cover
        import cns_replica as _crep  # type: ignore[no-redef]

    in_path = Path(bundle_in).expanduser().resolve()
    raw_bytes = _crep._spi_read_bytes(in_path)
    actual_bundle_sha = hashlib.sha256(raw_bytes).hexdigest()
    if expected_sha256 and actual_bundle_sha != str(expected_sha256).strip().lower():
        return {
            "ok": False,
            "verified": False,
            "error": f"Bundle SHA-256 mismatch: expected {expected_sha256}, got {actual_bundle_sha}",
        }

    if _crep.is_encrypted_bundle(raw_bytes):
        archive_bytes = _crep.decrypt_bundle_bytes(
            raw_bytes,
            passphrase=passphrase,
            aad=b"cns-pod-checkpoint-bundle/v1",
        )
    else:
        archive_bytes = raw_bytes

    try:
        tar_bytes = gzip.decompress(archive_bytes)
        extracted: dict[str, bytes] = {}
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                norm_name = _crep._normalize_repo_rel(member.name)
                fobj = tf.extractfile(member)
                if fobj is not None:
                    extracted[norm_name] = fobj.read()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "verified": False, "error": f"Corrupt checkpoint tar.gz archive: {exc}"}

    if POD_CHECKPOINT_MANIFEST_NAME not in extracted:
        return {"ok": False, "verified": False, "error": "Missing manifest.json in checkpoint bundle"}

    try:
        bundle_manifest = json.loads(extracted[POD_CHECKPOINT_MANIFEST_NAME].decode("utf-8"))
    except ValueError as exc:
        return {"ok": False, "verified": False, "error": f"Invalid manifest.json: {exc}"}

    for m_entry in bundle_manifest.get("members") or ():
        m_name = str(m_entry.get("name") or "")
        if m_name not in extracted:
            return {"ok": False, "verified": False, "error": f"Missing archive member {m_name!r}"}
        got_sha = hashlib.sha256(extracted[m_name]).hexdigest()
        if got_sha != str(m_entry.get("sha256") or ""):
            return {
                "ok": False,
                "verified": False,
                "error": f"SHA-256 mismatch on archive member {m_name!r}: {got_sha} != {m_entry.get('sha256')}",
            }

    ckpt_manifest = dict(bundle_manifest.get("checkpoint_manifest") or {})
    if pod_id and str(ckpt_manifest.get("pod_id") or "") not in ("", str(pod_id).strip()):
        return {
            "ok": False,
            "verified": False,
            "error": f"Bundle pod_id mismatch: expected {pod_id!r}, got {ckpt_manifest.get('pod_id')!r}",
        }
    if pod_epoch is not None and int(ckpt_manifest.get("pod_epoch") or 0) != int(pod_epoch):
        return {
            "ok": False,
            "verified": False,
            "error": f"Bundle pod_epoch mismatch: expected {pod_epoch}, got {ckpt_manifest.get('pod_epoch')}",
        }
    if carrier_path is not None and "live_steps.bundle" in extracted:
        carrier = Path(carrier_path).expanduser().resolve()
        if _is_git_dir_or_repo(carrier):
            with tempfile.TemporaryDirectory(prefix="cns_pod_unbundle_") as tmp_udir:
                tmp_bpath = Path(tmp_udir) / "live_steps.bundle"
                _crep._spi_write_bytes(tmp_bpath, extracted["live_steps.bundle"], scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)
                ck_ref = str(bundle_manifest.get("checkpoint_ref") or "")
                fetch_specs = [f"+{ck_ref}:{ck_ref}"] if ck_ref else []
                for ls in ckpt_manifest.get("live_steps") or ():
                    lref = str(ls.get("live_ref") or "")
                    if lref:
                        fetch_specs.append(f"+{lref}:{lref}")
                if fetch_specs:
                    _run_git_bytes(carrier, ["fetch", str(tmp_bpath), *fetch_specs], git_bin=git_bin)

    subtasks_list = [
        json.loads(ln)
        for ln in extracted.get(POD_CHECKPOINT_SUBTASKS_NAME, b"").decode("utf-8").splitlines()
        if ln.strip()
    ]
    cortex_list = [
        json.loads(ln)
        for ln in extracted.get(POD_CHECKPOINT_CORTEX_NAME, b"").decode("utf-8").splitlines()
        if ln.strip()
    ]
    artifacts_out: list[dict[str, Any]] = []
    for art_meta in ckpt_manifest.get("artifacts") or ():
        lkey = PurePosixPath(str(art_meta["logical_key"])).as_posix().lstrip("/")
        m_key = f"artifacts/{lkey}"
        raw_art = extracted.get(m_key)
        if raw_art is None or hashlib.sha256(raw_art).hexdigest() != str(art_meta.get("sha256") or ""):
            return {"ok": False, "verified": False, "error": f"Artifact SHA-256 mismatch for {lkey}"}
        artifacts_out.append({**dict(art_meta), "raw_bytes": raw_art})

    return {
        "ok": True,
        "verified": True,
        "bundle_sha256": actual_bundle_sha,
        "manifest": ckpt_manifest,
        "subtasks": subtasks_list,
        "cortex_facts": cortex_list,
        "artifacts": artifacts_out,
        "live_steps": list(ckpt_manifest.get("live_steps") or []),
    }


def push_pod_checkpoint(
    repo_root: Path | str,
    *,
    pod_id: str,
    carrier_path: Path | str,
    scope_id: str = "public",
    pod_epoch: int | None = None,
    reason: str = "periodic_cadence",
    live_worktrees: Sequence[Path | str] | None = None,
    active_goals: Sequence[str] | None = None,
    epic_ids: Sequence[str] | None = None,
    inflight_steps: Sequence[Mapping[str, Any]] | None = None,
    eviction_beacon: Mapping[str, Any] | None = None,
    bundle_out: Path | str | None = None,
    bundle_cipher: str = "none",
    bundle_passphrase: str | bytes | None = None,
    is_public_remote: bool = False,
    remote_push_writable: bool = True,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Stream an incremental, PRIV-06-gated pod checkpoint bundle to ``refs/cns/checkpoints/<scope_hash>/<pod_id>``."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    norm_scope = cns_storage.normalize_scope_id(scope_id)
    root = _resolve_root(repo_root)
    carrier = Path(carrier_path).expanduser().resolve()
    if not _is_git_dir_or_repo(carrier):
        raise FileNotFoundError(f"Carrier Git repository/mirror does not exist: {carrier}")

    verified_epoch = assert_pod_epoch_current(
        safe_pod,
        pod_epoch,
        carrier_path=carrier,
        repo_root=root,
        surface="push_pod_checkpoint",
        git_bin=git_bin,
    )

    # Pre-flight PRIV-06 check (`local_private` NEVER exported to shared/public carrier refs).
    pre_gate = evaluate_checkpoint_privacy_gate(
        "push_checkpoint",
        repo_root=root,
        scope_id=norm_scope,
        has_secret_or_priv06=False,
        remote_push_writable=remote_push_writable,
        is_public_remote=is_public_remote,
    )
    if pre_gate != "allow_push_checkpoint":
        raise PodCheckpointPrivacyError(
            f"PRIV-06 refused exporting pod checkpoint for scope={norm_scope!r} to carrier: {pre_gate}",
            decision=pre_gate,
            scope_id=norm_scope,
        )

    sh = _scope_hash_16(norm_scope)
    ckpt_ref = f"{POD_CHECKPOINT_REF_PREFIX}/{sh}/{safe_pod}"
    prev_ckpt_oid, prev_ckpt_manifest = _read_carrier_json_ref(
        carrier,
        ckpt_ref,
        POD_CHECKPOINT_MANIFEST_NAME,
        git_bin=git_bin,
    )
    prev_last_fact_seq = int(prev_ckpt_manifest.get("last_fact_seq") or 0) if prev_ckpt_manifest else 0
    prev_cortex_facts: list[dict[str, Any]] | None = None
    prev_artifact_blobs: dict[str, tuple[str, str]] = {}
    if prev_ckpt_oid and prev_ckpt_manifest:
        for prev_art in prev_ckpt_manifest.get("artifacts") or ():
            if isinstance(prev_art, Mapping):
                p_lk = str(prev_art.get("logical_key") or "")
                p_sha = str(prev_art.get("sha256") or "")
                p_boid = str(prev_art.get("blob_oid") or "")
                if p_lk and p_sha and _HEX_OID_RE.match(p_boid):
                    prev_artifact_blobs[p_lk] = (p_sha, p_boid)
        if prev_last_fact_seq > 0:
            prev_cx_show = _run_git_bytes(
                carrier,
                ["show", f"{prev_ckpt_oid}:{POD_CHECKPOINT_CORTEX_NAME}"],
                git_bin=git_bin,
            )
            if prev_cx_show.returncode == 0:
                try:
                    prev_cortex_facts = [
                        json.loads(ln)
                        for ln in prev_cx_show.stdout.decode("utf-8").splitlines()
                        if ln.strip()
                    ]
                except ValueError:
                    prev_cortex_facts = None
                    prev_last_fact_seq = 0

    collected = _collect_pod_checkpoint_components(
        root,
        pod_id=safe_pod,
        scope_id=norm_scope,
        carrier=carrier,
        live_worktrees=live_worktrees,
        active_goals=active_goals,
        epic_ids=epic_ids,
        since_fact_seq=prev_last_fact_seq,
        prev_cortex_facts=prev_cortex_facts,
        git_bin=git_bin,
    )

    subtasks_bytes = (
        "\n".join(
            json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            for r in collected["subtasks"]
        )
        + ("\n" if collected["subtasks"] else "")
    ).encode("utf-8")
    cortex_bytes = (
        "\n".join(
            json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            for r in collected["cortex_facts"]
        )
        + ("\n" if collected["cortex_facts"] else "")
    ).encode("utf-8")
    inflight_all_bytes = (
        json.dumps([dict(x) for x in (inflight_steps or ()) if isinstance(x, Mapping)], sort_keys=True, ensure_ascii=False).encode("utf-8")
        if inflight_steps
        else b""
    )

    has_secret = (
        _scan_bytes_for_secrets_or_priv06(root, subtasks_bytes, target_scope=norm_scope)
        or _scan_bytes_for_secrets_or_priv06(root, cortex_bytes, target_scope=norm_scope)
        or _scan_bytes_for_secrets_or_priv06(root, inflight_all_bytes, target_scope=norm_scope)
        or any(
            _scan_bytes_for_secrets_or_priv06(root, bytes(art["raw_bytes"]), target_scope=norm_scope)
            for art in collected["artifacts"]
        )
    )
    post_gate = evaluate_checkpoint_privacy_gate(
        "push_checkpoint",
        repo_root=root,
        scope_id=norm_scope,
        has_secret_or_priv06=has_secret,
        remote_push_writable=remote_push_writable,
        is_public_remote=is_public_remote,
    )
    if post_gate != "allow_push_checkpoint":
        raise PodCheckpointPrivacyError(
            f"PRIV-06 / secret-hygiene gate blocked checkpoint push: {post_gate}",
            decision=post_gate,
            scope_id=norm_scope,
        )

    # Batch-write new/changed blobs into carrier object database (reusing unchanged artifact blob OIDs)
    blobs_to_write: list[bytes] = [subtasks_bytes, cortex_bytes]
    art_write_indices: dict[int, int] = {}
    reused_art_oids: dict[int, str] = {}
    for idx, art in enumerate(collected["artifacts"]):
        prev_hit = prev_artifact_blobs.get(str(art["logical_key"]))
        if prev_hit is not None and prev_hit[0] == str(art["sha256"]):
            reused_art_oids[idx] = prev_hit[1]
        else:
            art_write_indices[idx] = len(blobs_to_write)
            blobs_to_write.append(bytes(art["raw_bytes"]))

    written_oids = _batch_write_git_blobs(carrier, blobs_to_write, git_bin=git_bin)
    subtasks_oid = written_oids[0]
    cortex_oid = written_oids[1]

    def _hash_blob(data: bytes) -> str:
        return _batch_write_git_blobs(carrier, [data], git_bin=git_bin)[0]

    artifact_manifest_entries: list[dict[str, Any]] = []
    artifact_tree_lines: list[str] = []
    for idx, art in enumerate(collected["artifacts"]):
        b_oid = reused_art_oids[idx] if idx in reused_art_oids else written_oids[art_write_indices[idx]]
        slot_name = f"{idx:06d}_{art['sha256'][:16]}"
        artifact_tree_lines.append(f"100644 blob {b_oid}\t{slot_name}")
        artifact_manifest_entries.append(
            {
                "slot": slot_name,
                "epic_id": art["epic_id"],
                "logical_key": art["logical_key"],
                "scope_id": art["scope_id"],
                "sha256": art["sha256"],
                "size_bytes": art["size_bytes"],
                "blob_oid": b_oid,
            }
        )

    artifacts_tree_oid = ""
    if artifact_tree_lines:
        tp_art = _run_git_bytes(
            carrier,
            ["mktree"],
            git_bin=git_bin,
            input_bytes=("\n".join(sorted(artifact_tree_lines)) + "\n").encode("utf-8"),
        )
        if tp_art.returncode != 0:
            raise RuntimeError(
                f"git mktree artifacts failed: {tp_art.stderr.decode('utf-8', errors='replace').strip()}"
            )
        artifacts_tree_oid = tp_art.stdout.decode("utf-8", errors="replace").strip()

    cfg = load_pod_failover_config(root, pod_id=safe_pod)
    max_retries = int(cfg["cas_max_retries"])
    commit_oid = ""
    manifest_doc: dict[str, Any] = {}
    manifest_sha256 = ""

    for attempt in range(max_retries):
        # Re-verify monotonic pod_epoch immediately before CAS update-ref!
        verified_epoch = assert_pod_epoch_current(
            safe_pod,
            pod_epoch,
            carrier_path=carrier,
            repo_root=root,
            surface="push_pod_checkpoint:cas",
            git_bin=git_bin,
        )
        old_oid, old_manifest = _read_carrier_json_ref(
            carrier,
            ckpt_ref,
            POD_CHECKPOINT_MANIFEST_NAME,
            git_bin=git_bin,
        )
        prev_seq = int(old_manifest.get("checkpoint_seq") or 0) if old_manifest else 0
        next_seq = prev_seq + 1

        core_manifest: dict[str, Any] = {
            "version": 1,
            "pod_id": safe_pod,
            "pod_epoch": verified_epoch,
            "checkpoint_seq": next_seq,
            "scope_id": norm_scope,
            "scope_hash": sh,
            "reason": str(reason or "periodic_cadence"),
            "privacy_gate_decision": post_gate,
            "live_steps": collected["live_steps"],
            "inflight_steps": [dict(x) for x in (inflight_steps or ()) if isinstance(x, Mapping)],
            "subtasks_count": len(collected["subtasks"]),
            "subtasks_sha256": hashlib.sha256(subtasks_bytes).hexdigest(),
            "cortex_facts_count": len(collected["cortex_facts"]),
            "cortex_facts_sha256": hashlib.sha256(cortex_bytes).hexdigest(),
            "last_fact_seq": int(collected.get("last_fact_seq") or 0),
            "incremental_new_facts_count": int(collected.get("incremental_new_facts_count") or 0),
            "artifacts_count": len(artifact_manifest_entries),
            "artifacts": artifact_manifest_entries,
            "skipped_private": int(collected["skipped_private"]),
            "eviction_beacon": dict(eviction_beacon) if isinstance(eviction_beacon, Mapping) else None,
            "created_at": _utc_now_iso(),
        }
        manifest_sha256 = hashlib.sha256(
            json.dumps(core_manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        manifest_doc = {**core_manifest, "manifest_sha256": manifest_sha256}
        manifest_bytes = (json.dumps(manifest_doc, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        manifest_oid = _hash_blob(manifest_bytes)

        root_entries = [
            f"100644 blob {cortex_oid}\t{POD_CHECKPOINT_CORTEX_NAME}",
            f"100644 blob {manifest_oid}\t{POD_CHECKPOINT_MANIFEST_NAME}",
            f"100644 blob {subtasks_oid}\t{POD_CHECKPOINT_SUBTASKS_NAME}",
        ]
        if artifacts_tree_oid:
            root_entries.append(f"040000 tree {artifacts_tree_oid}\tartifacts")
        tp_root = _run_git_bytes(
            carrier,
            ["mktree"],
            git_bin=git_bin,
            input_bytes=("\n".join(sorted(root_entries)) + "\n").encode("utf-8"),
        )
        if tp_root.returncode != 0:
            raise RuntimeError(
                f"git mktree checkpoint root failed: {tp_root.stderr.decode('utf-8', errors='replace').strip()}"
            )
        root_tree_oid = tp_root.stdout.decode("utf-8", errors="replace").strip()

        c_args = ["commit-tree", root_tree_oid]
        if old_oid:
            c_args.extend(["-p", old_oid])
        cp = _run_git_bytes(
            carrier,
            c_args,
            git_bin=git_bin,
            input_bytes=f"cns pod checkpoint {safe_pod} seq={next_seq} epoch={verified_epoch}\n".encode("utf-8"),
        )
        if cp.returncode != 0:
            raise RuntimeError(
                f"git commit-tree checkpoint failed: {cp.stderr.decode('utf-8', errors='replace').strip()}"
            )
        cand_oid = cp.stdout.decode("utf-8", errors="replace").strip()
        old_arg = old_oid if old_oid else ("0" * len(cand_oid))
        up = _run_git_bytes(
            carrier,
            ["update-ref", "-m", f"cns pod checkpoint seq={next_seq}", ckpt_ref, cand_oid, old_arg],
            git_bin=git_bin,
        )
        if up.returncode == 0:
            commit_oid = cand_oid
            break
        time.sleep(0.01 * (attempt + 1))
    else:
        raise RuntimeError(f"CAS conflict updating pod checkpoint ref {ckpt_ref}")

    bundle_receipt: dict[str, Any] | None = None
    if bundle_out is not None:
        bundle_receipt = export_pod_checkpoint_bundle(
            root,
            bundle_out,
            carrier_path=carrier,
            checkpoint_ref=ckpt_ref,
            manifest=manifest_doc,
            subtasks_bytes=subtasks_bytes,
            cortex_bytes=cortex_bytes,
            artifacts=collected["artifacts"],
            live_refs=[str(s["live_ref"]) for s in collected["live_steps"]],
            cipher=bundle_cipher,
            passphrase=bundle_passphrase,
            git_bin=git_bin,
        )

    return {
        "ok": True,
        "pod_id": safe_pod,
        "pod_epoch": verified_epoch,
        "scope_id": norm_scope,
        "checkpoint_ref": ckpt_ref,
        "checkpoint_oid": commit_oid,
        "checkpoint_seq": int(manifest_doc["checkpoint_seq"]),
        "manifest_sha256": manifest_sha256,
        "privacy_gate_decision": post_gate,
        "live_steps_count": len(collected["live_steps"]),
        "subtasks_count": len(collected["subtasks"]),
        "cortex_facts_count": len(collected["cortex_facts"]),
        "last_fact_seq": int(collected.get("last_fact_seq") or 0),
        "incremental_new_facts_count": int(collected.get("incremental_new_facts_count") or 0),
        "artifacts_count": len(artifact_manifest_entries),
        "skipped_private": int(collected["skipped_private"]),
        "bundle": bundle_receipt,
        "manifest": manifest_doc,
    }


def read_and_verify_pod_checkpoint(
    *,
    pod_id: str,
    carrier_path: Path | str | None = None,
    scope_id: str = "public",
    from_bundle: Path | str | None = None,
    bundle_passphrase: str | bytes | None = None,
    expected_bundle_sha256: str | None = None,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Read and cryptographically verify a pod checkpoint bundle from ``refs/cns/checkpoints/<scope_hash>/<pod_id>`` or ``--from-bundle``."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    norm_scope = cns_storage.normalize_scope_id(scope_id)

    if from_bundle is not None:
        return import_pod_checkpoint_bundle(
            from_bundle,
            carrier_path=carrier_path,
            passphrase=bundle_passphrase,
            expected_sha256=expected_bundle_sha256,
            pod_id=safe_pod,
            git_bin=git_bin,
        )

    if carrier_path is None:
        return {"ok": False, "verified": False, "error": "carrier_path or from_bundle is required"}
    carrier = Path(carrier_path).expanduser().resolve()
    if not _is_git_dir_or_repo(carrier):
        return {"ok": False, "verified": False, "error": f"Carrier path is not a Git repository: {carrier}"}

    sh = _scope_hash_16(norm_scope)
    ckpt_ref = f"{POD_CHECKPOINT_REF_PREFIX}/{sh}/{safe_pod}"
    commit_oid, manifest = _read_carrier_json_ref(
        carrier,
        ckpt_ref,
        POD_CHECKPOINT_MANIFEST_NAME,
        git_bin=git_bin,
    )
    if commit_oid is None or manifest is None:
        return {"ok": False, "verified": False, "error": f"Missing checkpoint ref {ckpt_ref}"}

    # 1. Verify manifest self-hash
    claimed_msha = str(manifest.get("manifest_sha256") or "")
    core_copy = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    computed_msha = hashlib.sha256(
        json.dumps(core_copy, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    if not claimed_msha or computed_msha != claimed_msha:
        return {
            "ok": False,
            "verified": False,
            "error": f"Checkpoint manifest SHA-256 mismatch: {computed_msha} != {claimed_msha}",
        }

    # 2. Read & verify subtasks.jsonl + cortex_deltas.jsonl
    st_show = _run_git_bytes(carrier, ["show", f"{commit_oid}:{POD_CHECKPOINT_SUBTASKS_NAME}"], git_bin=git_bin)
    cx_show = _run_git_bytes(carrier, ["show", f"{commit_oid}:{POD_CHECKPOINT_CORTEX_NAME}"], git_bin=git_bin)
    if st_show.returncode != 0 or cx_show.returncode != 0:
        return {"ok": False, "verified": False, "error": "Missing subtasks.jsonl or cortex_deltas.jsonl in checkpoint commit"}
    if hashlib.sha256(st_show.stdout).hexdigest() != str(manifest.get("subtasks_sha256") or ""):
        return {"ok": False, "verified": False, "error": "subtasks.jsonl SHA-256 mismatch"}
    if hashlib.sha256(cx_show.stdout).hexdigest() != str(manifest.get("cortex_facts_sha256") or ""):
        return {"ok": False, "verified": False, "error": "cortex_deltas.jsonl SHA-256 mismatch"}

    try:
        subtasks_list = [json.loads(ln) for ln in st_show.stdout.decode("utf-8").splitlines() if ln.strip()]
        cortex_list = [json.loads(ln) for ln in cx_show.stdout.decode("utf-8").splitlines() if ln.strip()]
    except ValueError as exc:
        return {"ok": False, "verified": False, "error": f"Corrupt JSONL in checkpoint: {exc}"}

    # 3. Verify every artifact blob SHA-256
    artifacts_out: list[dict[str, Any]] = []
    for art_meta in manifest.get("artifacts") or ():
        slot = str(art_meta.get("slot") or "")
        art_show = _run_git_bytes(carrier, ["show", f"{commit_oid}:artifacts/{slot}"], git_bin=git_bin)
        if art_show.returncode != 0:
            return {"ok": False, "verified": False, "error": f"Missing checkpoint artifact blob {slot!r}"}
        raw_b = art_show.stdout
        if hashlib.sha256(raw_b).hexdigest() != str(art_meta.get("sha256") or ""):
            return {"ok": False, "verified": False, "error": f"Artifact SHA-256 mismatch on {art_meta.get('logical_key')}"}
        artifacts_out.append({**dict(art_meta), "raw_bytes": raw_b})

    # 4. Verify live step commit & tree OIDs exist in carrier Git object store
    live_steps: list[dict[str, Any]] = []
    for ls in manifest.get("live_steps") or ():
        c_oid = str(ls.get("commit_oid") or "")
        t_oid = str(ls.get("tree_oid") or "")
        if not _HEX_OID_RE.match(c_oid) or not _HEX_OID_RE.match(t_oid):
            return {"ok": False, "verified": False, "error": f"Invalid live step OID in manifest: {ls}"}
        chk_c = _run_git_bytes(carrier, ["cat-file", "-e", f"{c_oid}^{{commit}}"], git_bin=git_bin)
        chk_t = _run_git_bytes(carrier, ["cat-file", "-e", f"{t_oid}^{{tree}}"], git_bin=git_bin)
        if chk_c.returncode != 0 or chk_t.returncode != 0:
            return {"ok": False, "verified": False, "error": f"Missing live step Git object {c_oid} / {t_oid} on carrier"}
        live_steps.append(dict(ls))

    return {
        "ok": True,
        "verified": True,
        "checkpoint_ref": ckpt_ref,
        "checkpoint_oid": commit_oid,
        "manifest": manifest,
        "subtasks": subtasks_list,
        "cortex_facts": cortex_list,
        "artifacts": artifacts_out,
        "live_steps": live_steps,
    }


def hydrate_cortex_subtasks_from_checkpoint(
    repo_root: Path | str,
    subtasks: Sequence[Mapping[str, Any]],
    *,
    allowed_scope: str = "public",
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Hydrate verified ``depth 2..12`` ``cortex_subtasks`` rows onto a survivor/replacement pod preserving 6-tuple envelopes."""
    if __package__:
        from . import cns_cortex as _cx
    else:  # pragma: no cover
        import cns_cortex as _cx  # type: ignore[no-redef]

    root = _resolve_root(repo_root)
    norm_allowed = cns_storage.normalize_scope_id(allowed_scope)
    lattice = cns_storage.ScopeLattice()
    use_sqlite = _cx._subtask_allow_plaintext_sqlite(root, cfg=cfg)

    ordered = sorted(
        [dict(r) for r in subtasks if isinstance(r, Mapping)],
        key=lambda r: (str(r.get("goal_id") or ""), int(r.get("depth") or 2), str(r.get("subtask_id") or "")),
    )
    envelopes_by_goal_sub: dict[tuple[str, str], Any] = {}
    hydrated = 0

    with cns_board._flock_path(_cx._cortex_lock_path(root)):
        for row in ordered:
            depth = int(row.get("depth") or 0)
            if depth < 2 or depth > 12:
                raise ValueError(f"Invalid checkpoint subtask depth {depth} (must be in 2..12)")
            env = _cx.SubtaskEnvelope.coerce(row)
            if env.scope_id != norm_allowed and not lattice.leq(env.scope_id, norm_allowed):
                raise PodCheckpointPrivacyError(
                    f"Refusing to hydrate subtask {row.get('subtask_id')!r} with scope {env.scope_id!r} into {norm_allowed!r}",
                    decision="deny_priv06_scope_or_clearance_violation",
                    scope_id=env.scope_id,
                )
            gid = str(row["goal_id"]).strip()
            sid = str(row["subtask_id"]).strip()
            pid = str(row.get("parent_id") or "").strip()
            parent_env = envelopes_by_goal_sub.get((gid, pid))
            if parent_env is not None:
                _cx.validate_subtask_envelope_narrowing(parent_env, env)
            envelopes_by_goal_sub[(gid, sid)] = env

            norm_rec: dict[str, Any] = {
                "goal_id": gid,
                "subtask_id": sid,
                "subtask_key": str(row.get("subtask_key") or f"subgoal:{sid}"),
                "parent_id": pid,
                "depth": depth,
                "node_kind": str(row.get("node_kind") or "AND"),
                "status": str(row.get("status") or "todo"),
                "scope_id": env.scope_id,
                "owns_paths_trie_prefix": list(env.owns_paths_trie_prefix),
                "parent_budget_pool_id": env.parent_budget_pool_id,
                "parent_acceptance_sha256": env.parent_acceptance_sha256,
                "parent_claim_epoch": env.parent_claim_epoch,
                "run_token_sha256": env.run_token_sha256,
                "wave": int(row.get("wave") or 0),
                "verify_receipt_sha": str(row.get("verify_receipt_sha") or ""),
                "axiom_count": int(row.get("axiom_count") or 0),
                "proof_tokens": int(row.get("proof_tokens") or 0),
                "check_time_ms": float(row.get("check_time_ms") or 0.0),
                "payload": dict(row.get("payload") or {}) if isinstance(row.get("payload"), Mapping) else {},
                "created_at": str(row.get("created_at") or _utc_now_iso()),
                "updated_at": str(row.get("updated_at") or _utc_now_iso()),
            }

            if use_sqlite:
                store = _cx._get_subtask_sqlite_store(root, cfg=cfg)
                owns_json = json.dumps(norm_rec["owns_paths_trie_prefix"], separators=(",", ":"))
                payload_json = json.dumps(norm_rec["payload"], sort_keys=True, ensure_ascii=False, separators=(",", ":"))

                def _upsert(conn: Any, rec_item: dict[str, Any] = norm_rec, oj: str = owns_json, pj: str = payload_json) -> None:
                    conn.execute(
                        """
                        INSERT INTO cortex_subtasks (
                            mount_id, goal_id, subtask_id, subtask_key, parent_id, depth,
                            node_kind, status, scope_id, owns_paths_json, parent_budget_pool_id,
                            parent_acceptance_sha256, parent_claim_epoch, run_token_sha256,
                            wave, verify_receipt_sha, axiom_count, proof_tokens, check_time_ms,
                            payload_json, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(mount_id, goal_id, parent_claim_epoch, subtask_id) DO UPDATE SET
                            status = excluded.status,
                            verify_receipt_sha = excluded.verify_receipt_sha,
                            axiom_count = excluded.axiom_count,
                            proof_tokens = excluded.proof_tokens,
                            check_time_ms = excluded.check_time_ms,
                            payload_json = excluded.payload_json,
                            updated_at = excluded.updated_at
                        """,
                        (
                            store.mount_id,
                            rec_item["goal_id"],
                            rec_item["subtask_id"],
                            rec_item["subtask_key"],
                            rec_item["parent_id"],
                            rec_item["depth"],
                            rec_item["node_kind"],
                            rec_item["status"],
                            rec_item["scope_id"],
                            oj,
                            rec_item["parent_budget_pool_id"],
                            rec_item["parent_acceptance_sha256"],
                            rec_item["parent_claim_epoch"],
                            rec_item["run_token_sha256"],
                            rec_item["wave"],
                            rec_item["verify_receipt_sha"],
                            rec_item["axiom_count"],
                            rec_item["proof_tokens"],
                            rec_item["check_time_ms"],
                            pj,
                            rec_item["created_at"],
                            rec_item["updated_at"],
                        ),
                    )

                store._board_db.run_write(_upsert)
            else:
                _cx._append_subtask_jsonl_unlocked(root, env.scope_id, norm_rec)
            hydrated += 1

    return {
        "ok": True,
        "hydrated_count": hydrated,
        "backend": "sqlite" if use_sqlite else "jsonl_fallback",
    }


def flush_pod_checkpoint_on_eviction(
    repo_root: Path | str,
    *,
    pod_id: str,
    carrier_path: Path | str,
    scope_id: str = "public",
    pod_epoch: int | None = None,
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
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Immediately flush an ``RPO = 0`` pod checkpoint and publish a signed ``SIGTERM_EVICTED`` beacon on preemption."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    root = _resolve_root(repo_root)
    carrier = Path(carrier_path).expanduser().resolve()

    verified_epoch = assert_pod_epoch_current(
        safe_pod,
        pod_epoch,
        carrier_path=carrier,
        repo_root=root,
        surface="flush_pod_checkpoint_on_eviction",
        git_bin=git_bin,
    )

    ckpt_res = push_pod_checkpoint(
        root,
        pod_id=safe_pod,
        carrier_path=carrier,
        scope_id=scope_id,
        pod_epoch=verified_epoch,
        reason="sigterm_eviction_flush",
        live_worktrees=live_worktrees,
        active_goals=active_goals,
        epic_ids=epic_ids,
        inflight_steps=inflight_steps,
        bundle_out=bundle_out,
        bundle_cipher=bundle_cipher,
        bundle_passphrase=bundle_passphrase,
        is_public_remote=is_public_remote,
        git_bin=git_bin,
    )

    beacon = mint_pod_eviction_beacon(
        pod_id=safe_pod,
        pod_epoch=verified_epoch,
        scope_id=scope_id,
        checkpoint_oid=str(ckpt_res["checkpoint_oid"]),
        manifest_sha256=str(ckpt_res["manifest_sha256"]),
        repo_root=root,
        signing_secret=signing_secret,
        now_ts=now_ts,
    )
    evict_ref = f"{POD_EVICTION_REF_PREFIX}/{safe_pod}"
    old_oid, _ = _read_carrier_json_ref(carrier, evict_ref, POD_EVICTION_BLOB_NAME, git_bin=git_bin)
    ok_b, beacon_oid, err_b = _write_carrier_json_ref_cas(
        carrier,
        evict_ref,
        POD_EVICTION_BLOB_NAME,
        beacon,
        old_oid,
        commit_msg=f"cns SIGTERM_EVICTED beacon for {safe_pod} epoch={verified_epoch}",
        git_bin=git_bin,
    )
    if not ok_b:
        raise RuntimeError(f"Failed publishing SIGTERM_EVICTED beacon for {safe_pod}: {err_b}")

    return {
        "ok": True,
        "event": "SIGTERM_EVICTED",
        "pod_id": safe_pod,
        "pod_epoch": verified_epoch,
        "eviction_ref": evict_ref,
        "eviction_commit_oid": beacon_oid,
        "beacon": beacon,
        "checkpoint": ckpt_res,
    }


_EVICTION_HANDLER_LOCK = threading.Lock()
_ACTIVE_EVICTION_STATE: dict[str, Any] = {
    "installed": False,
    "previous_handler": None,
    "flushed": False,
    "last_result": None,
    "last_error": None,
}


def install_pod_eviction_handler(
    repo_root: Path | str,
    *,
    pod_id: str,
    carrier_path: Path | str,
    scope_id: str = "public",
    pod_epoch: int | None = None,
    live_worktrees: Sequence[Path | str] | None = None,
    active_goals: Sequence[str] | None = None,
    epic_ids: Sequence[str] | None = None,
    inflight_steps_fn: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    bundle_out: Path | str | None = None,
    bundle_cipher: str = "none",
    bundle_passphrase: str | bytes | None = None,
    signing_secret: str | bytes | None = None,
    on_evicted: Callable[[dict[str, Any]], None] | None = None,
    chain_previous: bool = False,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Install a ``SIGTERM`` preemption handler that flushes an ``RPO = 0`` checkpoint + signed ``SIGTERM_EVICTED`` beacon."""
    safe_pod = _validate_safe_token(pod_id, label="pod_id")
    root = _resolve_root(repo_root)
    carrier = Path(carrier_path).expanduser().resolve()
    bound_epoch = (
        int(pod_epoch)
        if pod_epoch is not None
        else current_pod_epoch(safe_pod, carrier_path=carrier, repo_root=root, git_bin=git_bin)
    )

    def _sigterm_handler(signum: int, frame: Any) -> None:
        with _EVICTION_HANDLER_LOCK:
            if _ACTIVE_EVICTION_STATE.get("flushed"):
                return
            _ACTIVE_EVICTION_STATE["flushed"] = True
            prev = _ACTIVE_EVICTION_STATE.get("previous_handler")
        try:
            inflight = list(inflight_steps_fn()) if inflight_steps_fn is not None else []
            res = flush_pod_checkpoint_on_eviction(
                root,
                pod_id=safe_pod,
                carrier_path=carrier,
                scope_id=scope_id,
                pod_epoch=bound_epoch,
                live_worktrees=live_worktrees,
                active_goals=active_goals,
                epic_ids=epic_ids,
                inflight_steps=inflight,
                bundle_out=bundle_out,
                bundle_cipher=bundle_cipher,
                bundle_passphrase=bundle_passphrase,
                signing_secret=signing_secret,
                git_bin=git_bin,
            )
            with _EVICTION_HANDLER_LOCK:
                _ACTIVE_EVICTION_STATE["last_result"] = res
            if on_evicted is not None:
                on_evicted(res)
        except BaseException as exc:  # noqa: BLE001
            with _EVICTION_HANDLER_LOCK:
                _ACTIVE_EVICTION_STATE["last_error"] = exc
        if chain_previous and callable(prev):
            prev(signum, frame)

    with _EVICTION_HANDLER_LOCK:
        prev_h = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _sigterm_handler)
        _ACTIVE_EVICTION_STATE.update(
            {
                "installed": True,
                "previous_handler": prev_h,
                "flushed": False,
                "last_result": None,
                "last_error": None,
                "pod_id": safe_pod,
                "pod_epoch": bound_epoch,
                "handler": _sigterm_handler,
            }
        )
    return {
        "ok": True,
        "installed": True,
        "pod_id": safe_pod,
        "pod_epoch": bound_epoch,
        "carrier_path": str(carrier),
    }


def uninstall_pod_eviction_handler() -> dict[str, Any]:
    """Restore the prior ``SIGTERM`` handler and return any captured eviction flush receipt."""
    with _EVICTION_HANDLER_LOCK:
        was_installed = bool(_ACTIVE_EVICTION_STATE.get("installed"))
        prev_h = _ACTIVE_EVICTION_STATE.get("previous_handler")
        last_res = _ACTIVE_EVICTION_STATE.get("last_result")
        last_err = _ACTIVE_EVICTION_STATE.get("last_error")
        if was_installed and prev_h is not None:
            signal.signal(signal.SIGTERM, prev_h)
        _ACTIVE_EVICTION_STATE.update(
            {
                "installed": False,
                "previous_handler": None,
            }
        )
    return {
        "ok": True,
        "restored": was_installed,
        "last_result": last_res,
        "last_error": str(last_err) if last_err is not None else None,
    }


class PodCheckpointStreamer:
    """Cadence-driven (`15-30s` configurable) continuous pod checkpoint streamer."""

    def __init__(
        self,
        repo_root: Path | str,
        *,
        pod_id: str,
        carrier_path: Path | str,
        scope_id: str = "public",
        pod_epoch: int | None = None,
        cfg: Mapping[str, Any] | None = None,
        bundle_out: Path | str | None = None,
        bundle_cipher: str = "none",
        bundle_passphrase: str | bytes | None = None,
        is_public_remote: bool = False,
        git_bin: str | None = None,
    ) -> None:
        self.repo_root = _resolve_root(repo_root)
        self.pod_id = _validate_safe_token(pod_id, label="pod_id")
        self.carrier_path = Path(carrier_path).expanduser().resolve()
        self.scope_id = cns_storage.normalize_scope_id(scope_id)
        self._cfg_override = dict(cfg) if isinstance(cfg, Mapping) else None
        self.pod_epoch = (
            int(pod_epoch)
            if pod_epoch is not None
            else current_pod_epoch(
                self.pod_id,
                carrier_path=self.carrier_path,
                repo_root=self.repo_root,
                git_bin=git_bin,
            )
        )
        self.bundle_out = bundle_out
        self.bundle_cipher = bundle_cipher
        self.bundle_passphrase = bundle_passphrase
        self.is_public_remote = bool(is_public_remote)
        self.git_bin = git_bin
        self._last_stream_ts: float | None = None

    @property
    def checkpoint_interval_s(self) -> float:
        loaded = load_pod_failover_config(self.repo_root, cfg=self._cfg_override, pod_id=self.pod_id)
        return float(loaded["checkpoint_interval_s"])

    def maybe_stream(
        self,
        *,
        now_ts: float | None = None,
        force: bool = False,
        live_worktrees: Sequence[Path | str] | None = None,
        active_goals: Sequence[str] | None = None,
        epic_ids: Sequence[str] | None = None,
        inflight_steps: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        eff_now = float(now_ts) if now_ts is not None else time.time()
        interval = self.checkpoint_interval_s
        if (
            not force
            and self._last_stream_ts is not None
            and (eff_now - self._last_stream_ts) < interval
        ):
            return {
                "ok": True,
                "streamed": False,
                "pod_id": self.pod_id,
                "pod_epoch": self.pod_epoch,
                "interval_s": interval,
                "elapsed_s": round(max(0.0, eff_now - self._last_stream_ts), 3),
            }
        res = push_pod_checkpoint(
            self.repo_root,
            pod_id=self.pod_id,
            carrier_path=self.carrier_path,
            scope_id=self.scope_id,
            pod_epoch=self.pod_epoch,
            reason="forced_flush" if force else "periodic_cadence",
            live_worktrees=live_worktrees,
            active_goals=active_goals,
            epic_ids=epic_ids,
            inflight_steps=inflight_steps,
            bundle_out=self.bundle_out,
            bundle_cipher=self.bundle_cipher,
            bundle_passphrase=self.bundle_passphrase,
            is_public_remote=self.is_public_remote,
            git_bin=self.git_bin,
        )
        self._last_stream_ts = eff_now
        return {**res, "streamed": True, "interval_s": interval}


__all__ = [
    "CONTROL_FILENAME",
    "DEFAULT_LOOSE_REF_HEALTH_THRESHOLD",
    "DEFAULT_MAX_AGENTS_PER_POD",
    "DEFAULT_MAX_AGENTS_PER_POD_FALLBACK",
    "DEFAULT_POD_FAILOVER_CONFIG_FALLBACK",
    "DEFAULT_POD_SURGE_CONFIG_FALLBACK",
    "DEFAULT_SKEW_GRACE_SECONDS",
    "DEFAULT_SUBPOD_TARGET_AGENTS",
    "DEFAULT_SUBPOD_TARGET_AGENTS_FALLBACK",
    "FLEET_DIR_NAME",
    "MAX_SURGE_FLEET_FRACTION",
    "MAX_SURGE_RAMP_FRACTION_PER_TICK",
    "MAX_WRITERS_PER_SQUAD_CORTEX_REF",
    "MIN_NON_SURGE_RESERVE_FRACTION",
    "PODS_FILENAME",
    "POD_CHECKPOINT_INTERVAL_S_FALLBACK",
    "POD_CHECKPOINT_MAX_INTERVAL_S_FALLBACK",
    "POD_CHECKPOINT_MIN_INTERVAL_S_FALLBACK",
    "POD_CHECKPOINT_REF_PREFIX",
    "POD_EPOCH_REF_PREFIX",
    "POD_EVICTION_REF_PREFIX",
    "POD_HEARTBEAT_TTL_S_FALLBACK",
    "POD_LIVE_STEP_REF_PREFIX",
    "POD_LIVENESS_STATES",
    "PodCheckpointPrivacyError",
    "PodCheckpointStreamer",
    "SURGE_ETA_PROBABILITY_THRESHOLD",
    "SURGE_MIN_CONSECUTIVE_TICKS",
    "SURGE_MIN_DWELL_SECONDS",
    "SURGE_STATE_FILENAME",
    "StalePodEpochError",
    "TIER_SPECS",
    "VALID_CONTROL_ACTIONS",
    "VALID_CONTROL_SCOPES",
    "VALID_POD_STATUSES",
    "advance_pod_liveness_watchdog",
    "assert_pod_epoch_current",
    "check_mirror_health",
    "compute_critical_node_eta_probability",
    "control_fleet_pods",
    "current_pod_epoch",
    "evaluate_checkpoint_privacy_gate",
    "evaluate_pod_liveness",
    "evaluate_split_before_surge_tick",
    "export_pod_checkpoint_bundle",
    "fence_pod_epoch",
    "flush_pod_checkpoint_on_eviction",
    "hydrate_cortex_subtasks_from_checkpoint",
    "import_pod_checkpoint_bundle",
    "init_pod_mirror",
    "inspect_pod_epoch_state",
    "install_pod_eviction_handler",
    "list_fleet_pods",
    "load_pod_failover_config",
    "load_pod_surge_config",
    "maintain_mirror_indexes",
    "mark_pod_epoch_recovered",
    "mint_pod_eviction_beacon",
    "normal_cdf",
    "plan_multipod_topology",
    "plan_split_before_surge_shards",
    "publish_live_step_snapshot",
    "push_pod_checkpoint",
    "reactivate_pod_epoch",
    "read_and_verify_pod_checkpoint",
    "read_pod_eviction_beacon",
    "register_pod_heartbeat",
    "run_tiered_merge_train",
    "simulate_multipod_topology",
    "sync_pod_mirror",
    "uninstall_pod_eviction_handler",
    "verify_pod_eviction_beacon",
]
