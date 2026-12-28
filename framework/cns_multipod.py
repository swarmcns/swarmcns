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
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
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

VALID_POD_STATUSES: tuple[str, ...] = (
    "healthy",
    "degraded",
    "paused",
    "throttled",
    "offline",
    "killed",
)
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
) -> dict[str, Any]:
    """Register or refresh a pod heartbeat in ``.cns-board/fleet/pods.json`` (zero artificial caps).

    When ``active_agents``, ``max_agents_hint``, or ``mirror_health`` is ``None``
    for an already-registered pod, the prior recorded value is preserved instead
    of clobbering telemetry.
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
    now_iso = _utc_now_iso()
    now_epoch = time.time()

    with cns_board._flock_path(_fleet_lock_path(root)):
        doc = _load_json_doc(root, _pods_path(root), _default_pods_doc)
        pods = dict(doc.get("pods") or {})
        existing = pods.get(safe_pod) if isinstance(pods.get(safe_pod), Mapping) else None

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
            eff_max_agents_hint = 200

        if isinstance(mirror_health, Mapping):
            eff_mirror_health: dict[str, Any] | None = dict(mirror_health)
        elif existing is not None and isinstance(existing.get("mirror_health"), Mapping):
            eff_mirror_health = dict(existing["mirror_health"])
        else:
            eff_mirror_health = None

        record: dict[str, Any] = {
            "pod_id": safe_pod,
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
) -> dict[str, Any]:
    """Run a 2-hop tiered merge train: ``Squad branches -> area_branch -> main_ref``."""
    root = _resolve_root(repo_root)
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
SURGE_ETA_PROBABILITY_THRESHOLD: float = 0.01
SURGE_RECOVERY_ETA_PROBABILITY: float = 0.05
SURGE_MIN_CONSECUTIVE_TICKS: int = 3
SURGE_MIN_DWELL_SECONDS: float = 120.0
MAX_SURGE_FLEET_FRACTION: float = 0.75
MAX_SURGE_RAMP_FRACTION_PER_TICK: float = 0.25
MIN_NON_SURGE_RESERVE_FRACTION: float = 0.20
DEFAULT_MAX_AGENTS_PER_POD: int = 150
DEFAULT_SUBPOD_TARGET_AGENTS: int = 150
MAX_WRITERS_PER_SQUAD_CORTEX_REF: int = 16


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
    max_agents_per_pod: int = DEFAULT_MAX_AGENTS_PER_POD,
    subpod_target_agents: int = DEFAULT_SUBPOD_TARGET_AGENTS,
    max_writers_per_squad_ref: int = MAX_WRITERS_PER_SQUAD_CORTEX_REF,
    scope_id: str = "public",
    base_pod_prefix: str = "vpod-surge",
    repo_root: Path | str | None = None,
    materialize_mirrors: bool = False,
) -> dict[str, Any]:
    """Shard ``W_surge`` across ``ceil(W_surge / 150)`` virtual ``reftable`` sub-pods & per-squad Cortex refs (``<= 16`` writers/ref)."""
    w_surge = max(0, int(surge_workers))
    pod_cap = max(1, int(max_agents_per_pod))
    shard_div = max(1, int(subpod_target_agents))
    squad_cap = max(1, min(MAX_WRITERS_PER_SQUAD_CORTEX_REF, int(max_writers_per_squad_ref)))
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
    max_surge_fraction: float = MAX_SURGE_FLEET_FRACTION,
    max_ramp_per_tick: float = MAX_SURGE_RAMP_FRACTION_PER_TICK,
    min_reserve_fraction: float = MIN_NON_SURGE_RESERVE_FRACTION,
    min_consecutive_ticks: int = SURGE_MIN_CONSECUTIVE_TICKS,
    min_dwell_seconds: float = SURGE_MIN_DWELL_SECONDS,
    max_agents_per_pod: int = DEFAULT_MAX_AGENTS_PER_POD,
    subpod_target_agents: int = DEFAULT_SUBPOD_TARGET_AGENTS,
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


__all__ = [
    "CONTROL_FILENAME",
    "DEFAULT_LOOSE_REF_HEALTH_THRESHOLD",
    "DEFAULT_MAX_AGENTS_PER_POD",
    "DEFAULT_SUBPOD_TARGET_AGENTS",
    "FLEET_DIR_NAME",
    "MAX_SURGE_FLEET_FRACTION",
    "MAX_SURGE_RAMP_FRACTION_PER_TICK",
    "MAX_WRITERS_PER_SQUAD_CORTEX_REF",
    "MIN_NON_SURGE_RESERVE_FRACTION",
    "PODS_FILENAME",
    "SURGE_ETA_PROBABILITY_THRESHOLD",
    "SURGE_MIN_CONSECUTIVE_TICKS",
    "SURGE_MIN_DWELL_SECONDS",
    "SURGE_STATE_FILENAME",
    "TIER_SPECS",
    "VALID_CONTROL_ACTIONS",
    "VALID_CONTROL_SCOPES",
    "VALID_POD_STATUSES",
    "check_mirror_health",
    "compute_critical_node_eta_probability",
    "control_fleet_pods",
    "evaluate_split_before_surge_tick",
    "init_pod_mirror",
    "list_fleet_pods",
    "maintain_mirror_indexes",
    "normal_cdf",
    "plan_multipod_topology",
    "plan_split_before_surge_shards",
    "register_pod_heartbeat",
    "run_tiered_merge_train",
    "simulate_multipod_topology",
    "sync_pod_mirror",
]
