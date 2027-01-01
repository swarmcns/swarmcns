"""Neutral Multi-Repo Self-Organization & Pre-Action Routing Core (SwarmCNS v2.19.0).

Pure Python 3.9+ standard library plus sibling ``framework`` modules:
  - Zero network imports (no ``socket``, ``urllib``, ``http``, ``ssl``).
  - Zero subprocess calls, zero ``eval``/``exec``, zero file deletions.
  - Zero raw repo/global file I/O bypasses: structured reads and writes go
    through ``cns_storage`` (``ArtifactStoreProvider`` with atomic ``0o600``
    writes), and OS ``fcntl.flock`` locking delegates to
    ``_atomic.acquire_pidlock`` / ``_atomic.is_pidlock_held``.
  - 100% vendor-neutral Core with zero private or commercial product names and
    zero hardcoded user home paths.

4-Mode Neutral Self-Organization Protocol:
  - Mode 0 (``solo``): <= 1 registered repo and no fleet coordinator (zero overhead).
  - Mode 1 (``cooperative_peer``): >= 2 repos registered in ``0o600``
    ``~/.cns/portfolio.yaml`` with no registered coordinator: auto-discovery,
    read-only ``PRIV-06``-safe peer presence, shared-runtime ``flock``, and
    posture-safe metadata-only peer board handoffs.
  - Mode 2 (``fleet_coordinator``): pluggable coordinator slot in ``0o600``
    ``~/.cns/fleet_owners.json`` supporting multiple live coordinators with
    strictly disjoint repo scopes.
  - Mode 3 (``conflict_duplicate_coordinator``): fail-closed
    ``ERR_DUPLICATE_COORDINATOR_CONFLICT`` whenever two live (non-expired,
    live-PID) coordinators claim overlapping repo scopes.

Pre-Action Collision & Scope-Extension Routing:
  - Pure finite gate ``evaluate_pre_action_route_verdict()`` returning one of:
    ``EXECUTE_HERE``, ``PROPOSE_BUNDLE_TO_ACTIVE``, ``CHAIN_SENTINEL_BEHIND``,
    or ``ROUTE_CROSS_REPO``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import yaml
except ModuleNotFoundError:  # pragma: no cover - minimal stdlib fallback
    try:
        import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    except ImportError:
        from . import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    sys.modules.setdefault("yaml", yaml)

try:
    from _atomic import acquire_pidlock, is_pidlock_held
    import cns_ambient
    import cns_board
    import cns_config
    import cns_cross_repo
    import cns_privacy
    import cns_secret_patterns
    import cns_storage
    import cns_storage_git  # noqa: F401 - registers default git_plain factory
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import acquire_pidlock, is_pidlock_held  # type: ignore[no-redef]
    from . import (  # type: ignore[no-redef]
        cns_ambient,
        cns_board,
        cns_config,
        cns_cross_repo,
        cns_privacy,
        cns_secret_patterns,
        cns_storage,
        cns_storage_git,  # noqa: F401
    )


PORTFOLIO_FILENAME = "portfolio.yaml"
PORTFOLIO_LOCK_FILENAME = ".portfolio.lock"
FLEET_OWNERS_FILENAME = "fleet_owners.json"
FLEET_OWNERS_LOCK_FILENAME = ".fleet_owners.lock"
SHARED_RUNTIME_LOCK_FILENAME = "shared_runtime.lock"
LATEST_INSTALLED_VERSION_FILENAME = "latest_installed_version.json"
CONTROLLER_HUB_FILENAME = "controller_hub.json"
DEFAULT_ACTIVE_PORTFOLIO_DAYS = 14.0

_PORTFOLIO_SCAN_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".lake",
        "lake-packages",
        ".elan",
        "build",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        "target",
        "dist",
        ".next",
        ".nuxt",
        ".turbo",
        ".cache",
        ".cns-worktrees",
        ".eos-worktrees",
        "library",
        "applications",
        "pictures",
        "music",
        "movies",
        "downloads",
    }
)
_DISPOSABLE_TEMP_PREFIXES: tuple[str, ...] = (
    "/tmp",
    "/private/tmp",
    "/var/folders",
    "/private/var/folders",
    "/usr/tmp",
    "/var/tmp",
)

DEFAULT_COORDINATOR_TTL_SECONDS = 3600
DEFAULT_REGISTRY_LOCK_TIMEOUT_SECONDS = 5.0
DEFAULT_RUNTIME_LOCK_TIMEOUT_SECONDS = 0.0
DEFAULT_LOCK_POLL_SECONDS = 0.02
MAX_HANDOFF_SUMMARY_CHARS = 500
MAX_DETECTED_DEPS = 32

ERR_DUPLICATE_COORDINATOR_CONFLICT = "ERR_DUPLICATE_COORDINATOR_CONFLICT"
ERR_SHARED_RUNTIME_BUSY = "ERR_SHARED_RUNTIME_BUSY"
ERR_PRIV06_HANDOFF_BLOCKED = "ERR_PRIV06_HANDOFF_BLOCKED"
ERR_TARGET_REPO_NOT_FOUND = "ERR_TARGET_REPO_NOT_FOUND"

SELFORG_MODES: tuple[str, ...] = (
    "solo",
    "cooperative_peer",
    "fleet_coordinator",
    "conflict_duplicate_coordinator",
)

SELFORG_GATE_ACTIONS: tuple[str, ...] = (
    "mode_0_solo",
    "mode_1_cooperative_peer",
    "mode_2_fleet_coordinator",
    "deny_duplicate_coordinator_conflict",
    "deny_sibling_runtime_busy",
    "allow_force_override",
)

PRE_ACTION_ROUTE_VERDICTS: tuple[str, ...] = (
    "EXECUTE_HERE",
    "PROPOSE_BUNDLE_TO_ACTIVE",
    "CHAIN_SENTINEL_BEHIND",
    "ROUTE_CROSS_REPO",
)

_POSTURE_RANK: dict[str, int] = {
    "public": 0,
    "private_may_publish": 1,
    "private_team": 2,
    "local_only": 3,
}

_LATE_STAGE_TOKENS: tuple[str, ...] = (
    "late",
    "verify",
    "verifier",
    "verifying",
    "qa",
    "release",
    "gate",
    "ship",
    "closing",
    "final",
    "s2",
    "s3",
    "s4",
)

_TRUTHY_ENV_VALUES: frozenset[str] = frozenset({"1", "true", "yes", "on"})
_PRIVATE_PATH_MARKER_RE = re.compile(
    r"(?:\.cns-local|\.eos-local|\.private-provenance|internal/private|/Users/|/home/|[A-Za-z]:\\Users\\)",
    re.IGNORECASE,
)
_WILDCARD_SCOPE = "*"


class SharedRuntimeLockError(RuntimeError):
    """Raised when the shared global runtime lock cannot be acquired safely."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = ERR_SHARED_RUNTIME_BUSY,
        lock_path: Path | None = None,
        busy_repos: list[dict[str, Any]] | None = None,
        remediation: str = "",
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.lock_path = lock_path
        self.busy_repos = list(busy_repos or [])
        self.remediation = remediation


# ---------------------------------------------------------------------------
# Pure finite deterministic decision gates (Lean 4 export-ready)
# ---------------------------------------------------------------------------


def evaluate_selforg_coordinator_gate(
    repo_count_gt_one: bool,
    has_registered_coordinator: bool,
    has_overlapping_live_coordinator: bool,
    sibling_runtime_busy: bool,
    force_override: bool = False,
) -> tuple[bool, str, str]:
    """Pure deterministic 4-mode self-organization and runtime-lock gate.

    Returns ``(allowed, mode_or_action, reason_code)``.
    Total over all ``2^5 = 32`` boolean inputs for direct Lean 4 export.
    """
    if bool(has_overlapping_live_coordinator):
        return (
            False,
            "deny_duplicate_coordinator_conflict",
            ERR_DUPLICATE_COORDINATOR_CONFLICT,
        )

    if bool(sibling_runtime_busy):
        if bool(force_override):
            return (True, "allow_force_override", "sibling_busy_force_override")
        return (False, "deny_sibling_runtime_busy", ERR_SHARED_RUNTIME_BUSY)

    if bool(has_registered_coordinator):
        return (True, "mode_2_fleet_coordinator", "disjoint_coordinator_registered")

    if bool(repo_count_gt_one):
        return (True, "mode_1_cooperative_peer", "multi_repo_cooperative_peer")

    return (True, "mode_0_solo", "single_repo_solo")


def evaluate_pre_action_route_verdict(
    target_is_current_repo: bool,
    sibling_swarm_active: bool,
    active_stage_is_late_or_verifying: bool,
    has_fleet_coordinator: bool,
) -> tuple[str, bool, str]:
    """Pure deterministic pre-action collision and scope-extension routing gate.

    Returns ``(verdict, touch_files_allowed, reason_code)``.
    Total over all ``2^4 = 16`` boolean inputs for direct Lean 4 export.
    """
    if not bool(target_is_current_repo):
        reason = (
            "route_via_fleet_coordinator"
            if bool(has_fleet_coordinator)
            else "route_cross_repo_peer_check"
        )
        return ("ROUTE_CROSS_REPO", False, reason)

    if bool(sibling_swarm_active):
        if bool(active_stage_is_late_or_verifying):
            reason = (
                "active_late_stage_chain_notify_coordinator"
                if bool(has_fleet_coordinator)
                else "active_late_stage_chain_sentinel"
            )
            return ("CHAIN_SENTINEL_BEHIND", False, reason)
        reason = (
            "active_early_stage_propose_with_coordinator"
            if bool(has_fleet_coordinator)
            else "active_early_stage_propose_bundle"
        )
        return ("PROPOSE_BUNDLE_TO_ACTIVE", False, reason)

    reason = (
        "repo_idle_execute_notify_coordinator"
        if bool(has_fleet_coordinator)
        else "repo_idle_execute_local"
    )
    return ("EXECUTE_HERE", True, reason)


# ---------------------------------------------------------------------------
# Internal helpers (symlink safety, SPI storage, locking, posture/slug)
# ---------------------------------------------------------------------------


def _utc_iso(ts: float | None = None) -> str:
    ref = time.time() if ts is None else float(ts)
    return (
        datetime.fromtimestamp(ref, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _is_truthy_env(name: str) -> bool:
    return str(os.environ.get(name, "")).strip().lower() in _TRUTHY_ENV_VALUES


def _posture_rank(posture: str | None) -> int:
    key = str(posture or "").strip().lower()
    return _POSTURE_RANK.get(key, _POSTURE_RANK["local_only"])


def _sanitize_slug_token(raw: str) -> str:
    lowered = str(raw or "").strip().lower()
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", lowered)
    cleaned = re.sub(r"\.{2,}", ".", cleaned).strip(".-_")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"repo-{cleaned}" if cleaned else "repo"
    cleaned = cleaned[:64].rstrip(".")
    if not cleaned:
        return "repo"
    if not cns_cross_repo.REPO_SLUG_RE.fullmatch(cleaned) or ".." in cleaned:
        digest = hashlib.sha256(lowered.encode("utf-8", errors="ignore")).hexdigest()[:12]
        return f"repo-{digest}"
    return cleaned


def _normalize_scope_token(raw: str) -> str | None:
    tok = str(raw or "").strip()
    if tok == _WILDCARD_SCOPE:
        return _WILDCARD_SCOPE
    tok_l = tok.lower()
    if cns_cross_repo.REPO_SLUG_RE.fullmatch(tok_l) and ".." not in tok_l and not tok_l.endswith("."):
        return tok_l
    return None


def _scopes_overlap(scopes_a: Sequence[str], scopes_b: Sequence[str]) -> list[str]:
    set_a = {str(s).strip().lower() for s in scopes_a if str(s).strip()}
    set_b = {str(s).strip().lower() for s in scopes_b if str(s).strip()}
    if not set_a or not set_b:
        return []
    if _WILDCARD_SCOPE in set_a and _WILDCARD_SCOPE in set_b:
        return [_WILDCARD_SCOPE]
    if _WILDCARD_SCOPE in set_a:
        return sorted(set_b)
    if _WILDCARD_SCOPE in set_b:
        return sorted(set_a)
    return sorted(set_a & set_b)


def _canonical_repo_path(repo_root: Path | str) -> Path:
    try:
        return cns_board.resolve_primary_repo_root(repo_root).resolve()
    except Exception:  # noqa: BLE001
        return Path(repo_root).expanduser().resolve()


def resolve_selforg_home(
    global_home: Path | str | None = None,
    *,
    for_write: bool = False,
) -> Path:
    """Resolve and validate the user's global SwarmCNS directory (``~/.cns``)."""
    if global_home is not None:
        raw = Path(global_home).expanduser()
        sym_err = cns_cross_repo._validate_symlink_free(raw)
        if sym_err and not sym_err.startswith("Unable to inspect path "):
            raise ValueError(f"Unsafe global_home {raw}: {sym_err}")
        if raw.is_symlink():
            raise ValueError(f"Refusing symlinked global_home: {raw}")
        resolved = raw.resolve()
    else:
        resolved = cns_config.global_home_dir(for_write=for_write)
        if resolved.is_symlink():
            raise ValueError(f"Refusing symlinked global_home: {resolved}")
    if for_write:
        resolved.mkdir(parents=True, exist_ok=True, mode=0o700)
        if resolved.is_symlink():
            raise ValueError(f"Refusing symlinked global_home: {resolved}")
    return resolved


def _check_global_file_safety(path: Path) -> str | None:
    """Return an error message if ``path`` is a symlink, non-regular file, or unsafe permissions."""
    if path.is_symlink():
        return f"Refusing symlinked file: {path}"
    sym_err = cns_cross_repo._validate_symlink_free(path)
    if sym_err and not sym_err.startswith("Unable to inspect path "):
        return f"{path}: {sym_err}"
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"Cannot inspect {path}: {exc}"
    if stat.S_ISLNK(st.st_mode):
        return f"Refusing symlinked file: {path}"
    if not stat.S_ISREG(st.st_mode):
        return f"Expected regular file: {path}"
    if os.name != "nt":
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            return f"File {path} owned by unexpected uid {st.st_uid}"
        if stat.S_IMODE(st.st_mode) & 0o022:
            return f"File {path} is group/world-writable (0o{stat.S_IMODE(st.st_mode):03o})"
    return None


def _global_store_and_ref(home: Path, filename: str) -> tuple[Any, Any]:
    reg = cns_storage.StoreRegistry.for_repo(home)
    provider = reg.get_provider()
    ref = cns_storage.ObjRef(
        backend=provider.capabilities().backend_id,
        mount=str(getattr(provider, "mount_id", None) or cns_storage.DEFAULT_MOUNT),
        logical_key=filename,
    )
    return provider, ref


def _read_global_text(home: Path, filename: str) -> tuple[str | None, str | None]:
    """Read a global file via ``ArtifactStoreProvider``. Returns ``(text, error)``."""
    target = home / filename
    safety_err = _check_global_file_safety(target)
    if safety_err:
        return None, safety_err
    if not target.exists():
        return None, None
    try:
        provider, ref = _global_store_and_ref(home, filename)
        res = provider.read(ref, viewer=cns_storage.ViewerContext.local_cli())
        return cns_storage.unwrap_readable(res).as_text(), None
    except cns_storage.ArtifactNotFoundError:
        return None, None
    except Exception as exc:  # noqa: BLE001
        return None, f"Failed to read {target}: {exc}"


def _write_global_text_0600(home: Path, filename: str, content: str) -> Path:
    """Atomically write a ``0o600`` global file via ``ArtifactStoreProvider.write_cas()``."""
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = home / filename
    safety_err = _check_global_file_safety(target)
    if safety_err:
        raise ValueError(safety_err)
    provider, ref = _global_store_and_ref(home, filename)
    provider.write_cas(
        ref,
        content,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        mode=0o600,
    )
    if os.name != "nt":
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    return target


def _acquire_file_lock_with_timeout(
    lock_path: Path,
    *,
    timeout_seconds: float,
    payload: bytes = b"",
) -> Any:
    """Acquire ``_atomic.acquire_pidlock`` with optional bounded retry."""
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    while True:
        cm = acquire_pidlock(lock_path, content=payload, mode=0o600)
        try:
            fd = cm.__enter__()
            return cm, fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(DEFAULT_LOCK_POLL_SECONDS)


def _detect_repo_posture(root: Path) -> str:
    try:
        info = cns_privacy.resolve_repo_posture(root)
        posture = str(info.get("posture") or "").strip().lower()
        if posture in _POSTURE_RANK:
            return posture
    except Exception:  # noqa: BLE001
        pass
    return "private_may_publish"


def is_disposable_temp_repo_path(path: Path | str) -> bool:
    """Return ``True`` if ``path`` points into a disposable temp/test/scratch directory."""
    raw = str(path or "").strip()
    if not raw:
        return True
    candidates: list[str] = [raw]
    try:
        p = Path(raw).expanduser()
        candidates.append(str(p))
        try:
            candidates.append(str(p.resolve()))
        except OSError:
            pass
    except Exception:  # noqa: BLE001
        pass

    sys_tmp_roots: list[str] = []
    try:
        tdir = tempfile.gettempdir()
        if tdir:
            sys_tmp_roots.append(tdir.rstrip("/"))
            try:
                sys_tmp_roots.append(str(Path(tdir).resolve()).rstrip("/"))
            except OSError:
                pass
    except Exception:  # noqa: BLE001
        pass

    prefixes = (*_DISPOSABLE_TEMP_PREFIXES, *(t for t in sys_tmp_roots if t))
    for cand in candidates:
        norm = cand.replace("\\", "/")
        norm_low = norm.lower()
        for pref in prefixes:
            pl = pref.lower().rstrip("/")
            if not pl:
                continue
            if norm_low == pl or norm_low.startswith(pl + "/"):
                return True
        parts = [seg.lower() for seg in norm.split("/") if seg]
        for seg in parts:
            if seg.startswith("pytest-of-") or seg in ("scratch", ".pytest_cache", ".cns-worktrees", ".eos-worktrees"):
                return True
    return False


def _is_portfolio_discoverable(root: Path) -> bool:
    """Honor ``portfolio.discoverable: false`` opt-out in repository config."""
    try:
        cfg = cns_config.load_repo_config(repo_root=root)
    except Exception:  # noqa: BLE001
        return True
    if not isinstance(cfg, Mapping):
        return True
    pf = cfg.get("portfolio")
    if isinstance(pf, Mapping) and pf.get("discoverable") is False:
        return False
    return True


def _parse_iso_to_epoch(raw: Any) -> float:
    s = str(raw or "").strip()
    if not s:
        return 0.0
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return float(dt.timestamp())
    except ValueError:
        return 0.0


def _classify_repo_activity_group(
    root: Path,
    *,
    last_seen: str = "",
    now_ts: float | None = None,
    active_days: float = DEFAULT_ACTIVE_PORTFOLIO_DAYS,
) -> str:
    """Classify a repo into ``'active'`` or ``'dormant'`` using bounded local mtime probes."""
    now = time.time() if now_ts is None else float(now_ts)
    cutoff = now - max(1.0, float(active_days)) * 86400.0
    if _parse_iso_to_epoch(last_seen) >= cutoff:
        return "active"
    board_names = (".cns-board", ".eos-board")
    for bname in board_names:
        bdir = root / bname
        if not bdir.is_dir():
            continue
        for fname in ("presence.json", "ambient.json", "messages.jsonl"):
            fp = bdir / fname
            try:
                st = os.lstat(str(fp))
                if stat.S_ISREG(st.st_mode) and st.st_size > 2 and float(st.st_mtime) >= cutoff:
                    return "active"
            except OSError:
                continue
    specs_dir = root / "specs"
    if specs_dir.is_dir():
        try:
            with os.scandir(str(specs_dir)) as it:
                count = 0
                for entry in it:
                    count += 1
                    if count > 64:
                        break
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if not entry.name.startswith("EPIC_"):
                        continue
                    for meta_name in ("_cns", "_eos"):
                        st_path = os.path.join(entry.path, meta_name, "STATE.md")
                        try:
                            st = os.lstat(st_path)
                            if stat.S_ISREG(st.st_mode) and float(st.st_mtime) >= cutoff:
                                return "active"
                        except OSError:
                            continue
        except OSError:
            pass
    return "dormant"


def _parse_semver_tuple(raw: Any) -> tuple[int, ...] | None:
    s = str(raw or "").strip().lstrip("vV")
    if not s:
        return None
    head = s.split("-", 1)[0].split("+", 1)[0]
    parts = head.split(".")
    nums: list[int] = []
    for p in parts:
        if not p.isdigit():
            return None
        nums.append(int(p))
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:4])


def read_latest_installed_version(
    global_home: Path | str | None = None,
    *,
    current_version: str | None = None,
) -> dict[str, Any]:
    """Passively read ``~/.cns/latest_installed_version.json`` with zero network I/O."""
    cur_v = str(current_version or "").strip()
    base: dict[str, Any] = {
        "available": False,
        "latest_version": "",
        "current_version": cur_v,
        "upgrade_available": False,
        "installed_at": "",
        "source": "passive_local_file",
    }
    try:
        home = resolve_selforg_home(global_home, for_write=False)
    except ValueError:
        return base
    raw_text, err = _read_global_text(home, LATEST_INSTALLED_VERSION_FILENAME)
    if err or not raw_text:
        return base
    try:
        doc = json.loads(raw_text)
    except ValueError:
        return base
    if not isinstance(doc, Mapping):
        return base
    latest = str(doc.get("version") or doc.get("latest_version") or "").strip()
    if not latest:
        return base
    installed_at = str(doc.get("installed_at") or doc.get("updated_at") or "").strip()
    upgrade_avail = False
    cur_t = _parse_semver_tuple(cur_v)
    lat_t = _parse_semver_tuple(latest)
    if cur_t is not None and lat_t is not None:
        upgrade_avail = lat_t > cur_t
    return {
        "available": True,
        "latest_version": latest,
        "current_version": cur_v,
        "upgrade_available": upgrade_avail,
        "installed_at": installed_at,
        "source": "passive_local_file",
    }


def read_controller_hub_pointer(
    global_home: Path | str | None = None,
) -> dict[str, Any]:
    """Passively read neutral ``~/.cns/controller_hub.json`` with zero network I/O."""
    base: dict[str, Any] = {
        "available": False,
        "url": "",
        "name": "",
        "status": "",
        "updated_at": "",
        "source": "passive_local_file",
    }
    try:
        home = resolve_selforg_home(global_home, for_write=False)
    except ValueError:
        return base
    raw_text, err = _read_global_text(home, CONTROLLER_HUB_FILENAME)
    if err or not raw_text:
        return base
    try:
        doc = json.loads(raw_text)
    except ValueError:
        return base
    if not isinstance(doc, Mapping):
        return base
    raw_url = str(doc.get("url") or doc.get("endpoint") or "").strip()
    if raw_url and not raw_url.startswith(("http://", "https://")):
        raw_url = ""
    raw_name = cns_secret_patterns.redact_secrets(str(doc.get("name") or doc.get("label") or "").strip())[:80]
    raw_status = str(doc.get("status") or "configured").strip().lower()[:32]
    updated_at = str(doc.get("updated_at") or "").strip()[:48]
    if not raw_url and not raw_name:
        return base
    return {
        "available": True,
        "url": raw_url,
        "name": raw_name,
        "status": raw_status,
        "updated_at": updated_at,
        "source": "passive_local_file",
    }


def _detect_runtime_kind(root: Path) -> str:
    if os.environ.get("CNS_TRUSTED_RUNTIME") == "1":
        return "trusted_global"
    if (root / "framework" / "epic.py").is_file():
        return "in_repo_source"
    return "local_install"


def _detect_repo_deps(root: Path) -> list[str]:
    """Read declared cross-repo dependency slugs from repo config without leaking paths."""
    try:
        cfg = cns_config.load_repo_config(repo_root=root)
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(cfg, Mapping):
        return []
    raw_deps: list[Any] = []
    cross_cfg = cfg.get("cross_repo")
    if isinstance(cross_cfg, Mapping):
        for key in ("depends_on", "depends_on_repos", "peers", "upstream_repos"):
            val = cross_cfg.get(key)
            if isinstance(val, (list, tuple)):
                raw_deps.extend(val)
    deps_cfg = cfg.get("depends_on_repo")
    if isinstance(deps_cfg, (list, tuple)):
        raw_deps.extend(deps_cfg)

    out: list[str] = []
    seen: set[str] = set()
    for item in raw_deps:
        cand: str | None = None
        if isinstance(item, str):
            head = item.strip().split(":", 1)[0].strip()
            cand = _normalize_scope_token(head)
        elif isinstance(item, Mapping):
            raw_slug = item.get("slug") or item.get("repo") or item.get("id")
            if isinstance(raw_slug, str):
                cand = _normalize_scope_token(raw_slug)
        if cand and cand != _WILDCARD_SCOPE and cand not in seen:
            seen.add(cand)
            out.append(cand)
            if len(out) >= MAX_DETECTED_DEPS:
                break
    return sorted(out)


def _normalize_portfolio_entry(raw_item: Any, slug_hint: str | None = None) -> dict[str, Any] | None:
    raw_path: str | None = None
    explicit_slug = slug_hint
    posture = "private_may_publish"
    runtime_kind = "local_install"
    detected_deps: list[str] = []
    last_seen = ""
    group = ""
    ide_client = ""
    chat_title = ""
    session_id = ""
    workstream = ""
    sessions_list: list[dict[str, str]] = []

    if isinstance(raw_item, str):
        raw_path = raw_item.strip()
    elif isinstance(raw_item, Mapping):
        for key in ("abs_path", "path", "repo_root", "root"):
            val = raw_item.get(key)
            if isinstance(val, str) and val.strip():
                raw_path = val.strip()
                break
        for key in ("slug", "name", "id"):
            val = raw_item.get(key)
            if isinstance(val, str) and val.strip():
                explicit_slug = val.strip()
                break
        raw_posture = str(raw_item.get("posture") or "").strip().lower()
        if raw_posture in _POSTURE_RANK:
            posture = raw_posture
        raw_rk = str(raw_item.get("runtime_kind") or "").strip()
        if raw_rk:
            runtime_kind = raw_rk
        raw_deps = raw_item.get("detected_deps")
        if isinstance(raw_deps, list):
            detected_deps = [
                str(d).strip().lower()
                for d in raw_deps
                if isinstance(d, str) and _normalize_scope_token(d) not in (None, _WILDCARD_SCOPE)
            ][:MAX_DETECTED_DEPS]
        last_seen = str(raw_item.get("last_seen") or "").strip()
        raw_group = str(raw_item.get("group") or "").strip().lower()
        if raw_group in ("active", "dormant"):
            group = raw_group
        ide_client = cns_secret_patterns.redact_secrets(str(raw_item.get("ide_client") or "").strip())[:48]
        chat_title = cns_secret_patterns.redact_secrets(str(raw_item.get("chat_title") or "").strip())[:160]
        session_id = str(raw_item.get("session_id") or "").strip()[:120]
        workstream = cns_secret_patterns.redact_secrets(str(raw_item.get("workstream") or "").strip())[:120]
        raw_sessions = raw_item.get("sessions")
        if isinstance(raw_sessions, list):
            for s in raw_sessions[:20]:
                if isinstance(s, Mapping) and str(s.get("session_id") or "").strip():
                    sessions_list.append(
                        {
                            "session_id": str(s.get("session_id") or "").strip()[:120],
                            "ide_client": cns_secret_patterns.redact_secrets(str(s.get("ide_client") or "").strip())[:48],
                            "chat_title": cns_secret_patterns.redact_secrets(str(s.get("chat_title") or "").strip())[:160],
                            "workstream": cns_secret_patterns.redact_secrets(str(s.get("workstream") or "").strip())[:120],
                            "last_seen": str(s.get("last_seen") or "").strip()[:48],
                        }
                    )

    if not raw_path:
        return None
    canon = Path(raw_path).expanduser()
    try:
        canon_str = str(canon.resolve())
    except OSError:
        canon_str = str(canon)
    slug = _sanitize_slug_token(explicit_slug or canon.name or "repo")
    entry: dict[str, Any] = {
        "slug": slug,
        "path": canon_str,
        "abs_path": canon_str,
        "posture": posture,
        "runtime_kind": runtime_kind,
        "detected_deps": detected_deps,
        "last_seen": last_seen,
    }
    if group:
        entry["group"] = group
    if ide_client:
        entry["ide_client"] = ide_client
    if chat_title:
        entry["chat_title"] = chat_title
    if session_id:
        entry["session_id"] = session_id
    if workstream:
        entry["workstream"] = workstream
    if sessions_list:
        entry["sessions"] = sessions_list
    return entry


def _parse_portfolio_doc(raw_text: str | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not raw_text or not raw_text.strip():
        return {"schema_version": 1}, []
    loaded = yaml.safe_load(raw_text)
    if loaded is None:
        return {"schema_version": 1}, []

    meta: dict[str, Any] = {"schema_version": 1}
    entries: list[dict[str, Any]] = []

    if isinstance(loaded, list):
        for item in loaded:
            norm = _normalize_portfolio_entry(item)
            if norm is not None:
                entries.append(norm)
        return meta, entries

    if isinstance(loaded, Mapping):
        for k, v in loaded.items():
            if k not in ("repos", "portfolio"):
                meta[str(k)] = v
        repos_val = loaded.get("repos")
        if isinstance(repos_val, list):
            for item in repos_val:
                norm = _normalize_portfolio_entry(item)
                if norm is not None:
                    entries.append(norm)
        elif isinstance(repos_val, Mapping):
            for k, v in repos_val.items():
                norm = _normalize_portfolio_entry(v, slug_hint=str(k))
                if norm is not None:
                    entries.append(norm)
        elif isinstance(loaded.get("portfolio"), list):
            for item in loaded["portfolio"]:
                norm = _normalize_portfolio_entry(item)
                if norm is not None:
                    entries.append(norm)
        elif isinstance(loaded.get("portfolio"), Mapping):
            for k, v in loaded["portfolio"].items():
                norm = _normalize_portfolio_entry(v, slug_hint=str(k))
                if norm is not None:
                    entries.append(norm)
    return meta, entries


def _is_coordinator_live(entry: Mapping[str, Any], *, now_ts: float) -> bool:
    try:
        expires_at = float(entry.get("expires_at_ts") or 0.0)
    except (TypeError, ValueError):
        return False
    if expires_at <= now_ts:
        return False
    pid = entry.get("pid")
    return bool(cns_board._is_pid_alive(pid))


def _find_live_coordinator_conflicts(
    live_entries: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    n = len(live_entries)
    for i in range(n):
        a = live_entries[i]
        for j in range(i + 1, n):
            b = live_entries[j]
            id_a = str(a.get("coordinator_id") or "")
            id_b = str(b.get("coordinator_id") or "")
            if id_a == id_b:
                continue
            overlap = _scopes_overlap(
                list(a.get("scopes") or []),
                list(b.get("scopes") or []),
            )
            if overlap:
                conflicts.append(
                    {
                        "coordinator_a": id_a,
                        "coordinator_b": id_b,
                        "overlapping_scopes": overlap,
                        "reason_code": ERR_DUPLICATE_COORDINATOR_CONFLICT,
                    }
                )
    return conflicts


def _resolve_mode_summary(
    *,
    repo_count: int,
    live_coordinators: Sequence[Mapping[str, Any]],
    conflicts: Sequence[Mapping[str, Any]],
) -> tuple[int, str]:
    allowed, action, _reason = evaluate_selforg_coordinator_gate(
        repo_count_gt_one=repo_count > 1,
        has_registered_coordinator=bool(live_coordinators),
        has_overlapping_live_coordinator=bool(conflicts),
        sibling_runtime_busy=False,
        force_override=False,
    )
    if not allowed and action == "deny_duplicate_coordinator_conflict":
        return 3, "conflict_duplicate_coordinator"
    if action == "mode_2_fleet_coordinator":
        return 2, "fleet_coordinator"
    if action == "mode_1_cooperative_peer":
        return 1, "cooperative_peer"
    return 0, "solo"


# ---------------------------------------------------------------------------
# Portfolio registry API (Mode 0 / Mode 1)
# ---------------------------------------------------------------------------


def load_portfolio_entries(
    *,
    global_home: Path | str | None = None,
) -> dict[str, Any]:
    """Read and normalize registered repositories from ``~/.cns/portfolio.yaml``."""
    try:
        home = resolve_selforg_home(global_home, for_write=False)
    except ValueError as exc:
        return {"ok": False, "path": "", "entries": [], "error": str(exc)}
    raw_text, err = _read_global_text(home, PORTFOLIO_FILENAME)
    if err:
        return {"ok": False, "path": str(home / PORTFOLIO_FILENAME), "entries": [], "error": err}
    try:
        _meta, entries = _parse_portfolio_doc(raw_text)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "path": str(home / PORTFOLIO_FILENAME),
            "entries": [],
            "error": f"Failed to parse {PORTFOLIO_FILENAME}: {exc}",
        }
    return {
        "ok": True,
        "path": str(home / PORTFOLIO_FILENAME),
        "entries": entries,
        "count": len(entries),
        "error": None,
    }


def _unique_slug(base_slug: str, existing_slugs: set[str], canon_path: str) -> str:
    if base_slug not in existing_slugs:
        return base_slug
    for idx in range(2, 100):
        cand = _sanitize_slug_token(f"{base_slug}-{idx}")
        if cand not in existing_slugs:
            return cand
    tail = hashlib.sha256(canon_path.encode("utf-8", errors="ignore")).hexdigest()[:8]
    return _sanitize_slug_token(f"{base_slug}-{tail}")


def auto_register_repo(
    repo_root: Path | str,
    *,
    slug: str | None = None,
    global_home: Path | str | None = None,
    now_ts: float | None = None,
    lock_timeout_seconds: float = DEFAULT_REGISTRY_LOCK_TIMEOUT_SECONDS,
    ide_client: str | None = None,
    chat_title: str | None = None,
    session_id: str | None = None,
    workstream: str | None = None,
    allow_temp: bool | None = None,
    active_days: float = DEFAULT_ACTIVE_PORTFOLIO_DAYS,
    preserve_activity_group: bool = False,
) -> dict[str, Any]:
    """Upsert repository metadata into ``0o600`` ``~/.cns/portfolio.yaml``.

    Honors ``CNS_NO_PORTFOLIO_REGISTER=1`` env var, ``portfolio.discoverable: false``
    repo config opt-out, and excludes disposable temp/scratch paths. Never leaks
    private file contents; stores only canonical path + posture + runtime + deps +
    optional redacted session metadata.
    """
    if _is_truthy_env("CNS_NO_PORTFOLIO_REGISTER"):
        return {
            "ok": True,
            "skipped": True,
            "reason": "CNS_NO_PORTFOLIO_REGISTER",
            "entry": None,
        }

    root = _canonical_repo_path(repo_root)
    if not _is_portfolio_discoverable(root):
        return {
            "ok": True,
            "skipped": True,
            "reason": "portfolio_discoverable_false",
            "entry": None,
        }

    canon_str = str(root)
    now = time.time() if now_ts is None else float(now_ts)
    home = resolve_selforg_home(global_home, for_write=True)
    # Always reject disposable temp repos when writing to a real (non-temp) home or when allow_temp=False.
    eff_reject_temp = (allow_temp is False) or (allow_temp is None and not is_disposable_temp_repo_path(home))
    if eff_reject_temp and is_disposable_temp_repo_path(root):
        return {
            "ok": True,
            "skipped": True,
            "reason": "disposable_temp_path",
            "entry": None,
        }

    lock_path = home / PORTFOLIO_LOCK_FILENAME

    posture = _detect_repo_posture(root)
    runtime_kind = _detect_runtime_kind(root)
    detected_deps = _detect_repo_deps(root)
    last_seen = _utc_iso(now)

    clean_ide = cns_secret_patterns.redact_secrets(str(ide_client or "").strip())[:48]
    clean_chat = cns_secret_patterns.redact_secrets(str(chat_title or "").strip())[:160]
    clean_sid = str(session_id or "").strip()[:120]
    clean_ws = cns_secret_patterns.redact_secrets(str(workstream or "").strip())[:120]

    lock_payload = json.dumps({"pid": os.getpid(), "op": "auto_register_repo", "at": last_seen}).encode("utf-8")
    cm, _fd = _acquire_file_lock_with_timeout(
        lock_path,
        timeout_seconds=lock_timeout_seconds,
        payload=lock_payload,
    )
    try:
        raw_text, read_err = _read_global_text(home, PORTFOLIO_FILENAME)
        if read_err:
            return {"ok": False, "skipped": False, "error": read_err, "entry": None}
        try:
            meta, entries = _parse_portfolio_doc(raw_text)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "skipped": False,
                "error": f"Corrupt {PORTFOLIO_FILENAME}: {exc}",
                "entry": None,
            }

        existing_idx: int | None = None
        for idx, item in enumerate(entries):
            if str(item.get("abs_path") or "") == canon_str:
                existing_idx = idx
                break

        used_slugs = {
            str(item.get("slug") or "")
            for idx, item in enumerate(entries)
            if idx != existing_idx
        }
        prev = entries[existing_idx] if existing_idx is not None else {}
        existing_last_seen = str(prev.get("last_seen") or "")
        prev_group = str(prev.get("group") or "").strip().lower()
        if preserve_activity_group and prev_group in ("active", "dormant"):
            group = prev_group
        else:
            group = _classify_repo_activity_group(
                root,
                last_seen=existing_last_seen,
                now_ts=now,
                active_days=active_days,
            )
        if slug is not None and str(slug).strip():
            desired_slug = _sanitize_slug_token(str(slug))
            eff_slug = _unique_slug(desired_slug, used_slugs, canon_str)
        elif existing_idx is not None:
            eff_slug = str(prev.get("slug") or _sanitize_slug_token(root.name))
            if eff_slug in used_slugs:
                eff_slug = _unique_slug(eff_slug, used_slugs, canon_str)
        else:
            eff_slug = _unique_slug(_sanitize_slug_token(root.name), used_slugs, canon_str)

        record: dict[str, Any] = {
            "slug": eff_slug,
            "path": canon_str,
            "abs_path": canon_str,
            "posture": posture,
            "runtime_kind": runtime_kind,
            "detected_deps": detected_deps,
            "last_seen": last_seen,
            "group": group,
        }
        eff_ide = clean_ide or str(prev.get("ide_client") or "").strip()
        eff_chat = clean_chat or str(prev.get("chat_title") or "").strip()
        eff_sid = clean_sid or str(prev.get("session_id") or "").strip()
        eff_ws = clean_ws or str(prev.get("workstream") or "").strip()
        if eff_ide:
            record["ide_client"] = eff_ide
        if eff_chat:
            record["chat_title"] = eff_chat
        if eff_sid:
            record["session_id"] = eff_sid
        if eff_ws:
            record["workstream"] = eff_ws

        merged_sessions: list[dict[str, str]] = [
            dict(s) for s in (prev.get("sessions") or []) if isinstance(s, Mapping) and s.get("session_id")
        ]
        if clean_sid:
            merged_sessions = [s for s in merged_sessions if str(s.get("session_id")) != clean_sid]
            merged_sessions.insert(
                0,
                {
                    "session_id": clean_sid,
                    "ide_client": clean_ide,
                    "chat_title": clean_chat,
                    "workstream": clean_ws,
                    "last_seen": last_seen,
                },
            )
            merged_sessions = merged_sessions[:12]
        if merged_sessions:
            record["sessions"] = merged_sessions

        if existing_idx is not None:
            entries[existing_idx] = record
        else:
            entries.append(record)
        entries.sort(key=lambda e: str(e.get("slug") or ""))

        doc = dict(meta)
        doc["schema_version"] = 1
        doc["updated_at"] = last_seen
        doc["repos"] = entries
        serialized = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
        dest = _write_global_text_0600(home, PORTFOLIO_FILENAME, serialized)
    finally:
        cm.__exit__(None, None, None)

    coord_stat = fleet_coordinator_status(global_home=home, now_ts=now)
    mode_num, mode_name = _resolve_mode_summary(
        repo_count=len(entries),
        live_coordinators=coord_stat.get("active_coordinators") or [],
        conflicts=coord_stat.get("conflicts") or [],
    )
    return {
        "ok": True,
        "skipped": False,
        "path": str(dest),
        "entry": record,
        "repo_count": len(entries),
        "mode": mode_num,
        "mode_name": mode_name,
    }


def _is_cns_or_legacy_repo_dir(directory: Path) -> bool:
    """Return ``True`` if ``directory`` looks like a SwarmCNS or legacy-EOS repository."""
    markers = (
        ("cns", "cns_repo_config.yaml"),
        ("eos", "eos_repo_config.yaml"),
        (".cns-local", "cns_repo_config.yaml"),
        (".eos-local", "eos_repo_config.yaml"),
        ("cns", "epic.py"),
        ("eos", "epic.py"),
        ("specs", "CNS_HOME.md"),
        ("specs", "EOS_HOME.md"),
    )
    for parts in markers:
        try:
            if directory.joinpath(*parts).is_file():
                return True
        except OSError:
            continue
    for dname in (".cns-board", ".eos-board"):
        try:
            if (directory / dname).is_dir():
                return True
        except OSError:
            continue
    return False


def scan_portfolio_repos(
    roots: Sequence[Path | str] | Path | str,
    *,
    max_depth: int = 3,
    active_days: float = DEFAULT_ACTIVE_PORTFOLIO_DAYS,
    now_ts: float | None = None,
    register: bool = False,
    global_home: Path | str | None = None,
    allow_temp: bool | None = None,
) -> dict[str, Any]:
    """Shallow pruned scan discovering SwarmCNS / legacy-EOS repos grouped active vs dormant.

    Skips heavy/build directories (``.git``, ``.lake``, ``node_modules``, ``.venv``, etc.),
    excludes disposable temp/scratch paths (unless ``allow_temp=True``), and honors
    ``portfolio.discoverable: false``. Does not descend past discovered repo boundaries.
    """
    eff_depth = max(0, min(int(max_depth), 6))
    now = time.time() if now_ts is None else float(now_ts)
    if isinstance(roots, (Path, str)):
        raw_roots = [roots]
    else:
        raw_roots = list(roots)

    home_for_check: Path | None = None
    if register:
        try:
            home_for_check = resolve_selforg_home(global_home, for_write=False)
        except ValueError:
            home_for_check = None
    reject_temp = (allow_temp is False) or (
        allow_temp is None and (home_for_check is None or not is_disposable_temp_repo_path(home_for_check))
    )

    seen_roots: set[str] = set()
    discovered: list[dict[str, Any]] = []
    roots_scanned: list[str] = []
    skipped_opt_out = 0
    skipped_temp = 0

    def _walk(cur: Path, depth: int) -> None:
        nonlocal skipped_opt_out, skipped_temp
        try:
            canon = str(cur.resolve())
        except OSError:
            return
        if canon in seen_roots:
            return
        seen_roots.add(canon)
        if _is_cns_or_legacy_repo_dir(cur):
            if reject_temp and is_disposable_temp_repo_path(cur):
                skipped_temp += 1
                return
            if not _is_portfolio_discoverable(cur):
                skipped_opt_out += 1
                return
            group = _classify_repo_activity_group(cur, now_ts=now, active_days=active_days)
            rec: dict[str, Any] = {
                "slug": _sanitize_slug_token(cur.name),
                "path": canon,
                "abs_path": canon,
                "posture": _detect_repo_posture(cur),
                "runtime_kind": _detect_runtime_kind(cur),
                "group": group,
                "legacy_eos": bool((cur / "eos" / "eos_repo_config.yaml").is_file() or (cur / "eos" / "epic.py").is_file() or (cur / "specs" / "EOS_HOME.md").is_file()),
            }
            if register:
                reg = auto_register_repo(
                    cur,
                    global_home=global_home,
                    now_ts=now,
                    allow_temp=allow_temp,
                    active_days=active_days,
                )
                if reg.get("ok") and not reg.get("skipped") and isinstance(reg.get("entry"), dict):
                    rec["slug"] = str(reg["entry"].get("slug") or rec["slug"])
            discovered.append(rec)
            return
        if depth >= eff_depth:
            return
        try:
            with os.scandir(str(cur)) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            return
        for ent in entries:
            name_low = ent.name.lower()
            if name_low in _PORTFOLIO_SCAN_SKIP_DIRS or ent.name.startswith("."):
                continue
            try:
                if not ent.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            _walk(Path(ent.path), depth + 1)

    for r in raw_roots:
        rp = Path(r).expanduser()
        if not rp.is_dir():
            continue
        try:
            roots_scanned.append(str(rp.resolve()))
        except OSError:
            continue
        _walk(rp, 0)

    active = [d for d in discovered if d["group"] == "active"]
    dormant = [d for d in discovered if d["group"] != "active"]
    return {
        "ok": True,
        "roots_scanned": roots_scanned,
        "max_depth": eff_depth,
        "count": len(discovered),
        "repos": discovered,
        "active": active,
        "dormant": dormant,
        "skipped_opt_out": skipped_opt_out,
        "skipped_temp": skipped_temp,
    }


def forget_portfolio_repo(
    slug_or_path: str,
    *,
    global_home: Path | str | None = None,
    lock_timeout_seconds: float = DEFAULT_REGISTRY_LOCK_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Remove a repository registration from ``~/.cns/portfolio.yaml`` without deleting repo files."""
    target_raw = str(slug_or_path or "").strip()
    if not target_raw:
        return {"ok": False, "removed": False, "error": "slug is required"}

    home = resolve_selforg_home(global_home, for_write=True)
    lock_path = home / PORTFOLIO_LOCK_FILENAME
    target_slug = _sanitize_slug_token(target_raw)
    target_path_str: str | None = None
    if os.sep in target_raw or target_raw.startswith("~") or target_raw.startswith("."):
        try:
            target_path_str = str(Path(target_raw).expanduser().resolve())
        except OSError:
            target_path_str = None

    cm, _fd = _acquire_file_lock_with_timeout(
        lock_path,
        timeout_seconds=lock_timeout_seconds,
        payload=json.dumps({"pid": os.getpid(), "op": "forget_portfolio_repo"}).encode("utf-8"),
    )
    try:
        raw_text, read_err = _read_global_text(home, PORTFOLIO_FILENAME)
        if read_err:
            return {"ok": False, "removed": False, "error": read_err}
        if not raw_text:
            return {
                "ok": True,
                "removed": False,
                "slug": target_raw,
                "remaining_count": 0,
            }
        try:
            meta, entries = _parse_portfolio_doc(raw_text)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "removed": False, "error": f"Corrupt {PORTFOLIO_FILENAME}: {exc}"}

        kept: list[dict[str, Any]] = []
        removed_entries: list[dict[str, Any]] = []
        for item in entries:
            item_slug = str(item.get("slug") or "")
            item_path = str(item.get("abs_path") or "")
            if item_slug == target_raw or item_slug == target_slug or (
                target_path_str is not None and item_path == target_path_str
            ):
                removed_entries.append(item)
            else:
                kept.append(item)

        if removed_entries:
            doc = dict(meta)
            doc["schema_version"] = 1
            doc["updated_at"] = _utc_iso()
            doc["repos"] = kept
            serialized = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
            _write_global_text_0600(home, PORTFOLIO_FILENAME, serialized)
    finally:
        cm.__exit__(None, None, None)

    return {
        "ok": True,
        "removed": bool(removed_entries),
        "removed_slugs": [str(r.get("slug") or "") for r in removed_entries],
        "slug": target_raw,
        "remaining_count": len(kept),
    }


# ---------------------------------------------------------------------------
# Read-only PRIV-06-safe cooperative peer presence & busy checks
# ---------------------------------------------------------------------------


_MAINTENANCE_HOLD_NOTE_RE = re.compile(
    r"^\s*\[\s*CONTROL\s*->\s*BOTS\s*:\s*HOLD\s*\]",
    re.IGNORECASE,
)


def _is_busy_presence_row(rec: Mapping[str, Any]) -> bool:
    """Return True iff an active presence row represents genuinely busy work.

    Idle board-only sessions and maintenance ``HOLD`` control posts that carry
    no claimed ``card`` and no ``owns_paths`` do not count as busy runtime work.
    """
    if str(rec.get("status") or "").strip().lower() != "active":
        return False
    has_card = bool(str(rec.get("card") or "").strip())
    raw_paths = rec.get("owns_paths")
    has_paths = isinstance(raw_paths, (list, tuple, set)) and any(str(p).strip() for p in raw_paths)
    if not has_card and not has_paths:
        return False
    note = str(rec.get("note") or "").strip()
    if note and _MAINTENANCE_HOLD_NOTE_RE.search(note) and not has_paths:
        return False
    return True


def _inspect_single_repo_presence_readonly(
    entry: Mapping[str, Any],
    *,
    caller_posture_rank: int,
    now_ts: float,
) -> dict[str, Any]:
    slug = str(entry.get("slug") or "")
    peer_posture = str(entry.get("posture") or "private_may_publish").lower()
    peer_rank = _posture_rank(peer_posture)
    runtime_kind = str(entry.get("runtime_kind") or "local_install")
    raw_path = str(entry.get("abs_path") or entry.get("path") or "")
    root = Path(raw_path) if raw_path else None
    posture_redacted = peer_rank > caller_posture_rank

    if root is None or not root.exists() or not root.is_dir():
        return {
            "slug": slug,
            "posture": peer_posture,
            "runtime_kind": runtime_kind,
            "exists": False,
            "status": "missing",
            "active_agent_count": 0,
            "running_peer_count": 0,
            "editing_peer_count": 0,
            "idle_peer_count": 0,
            "active_epic_count": 0,
            "open_conflict_count": 0,
            "runtime_busy": False,
            "posture_redacted": posture_redacted,
            "last_seen": str(entry.get("last_seen") or ""),
        }

    sym_err = cns_cross_repo._validate_symlink_free(root)
    if sym_err and not sym_err.startswith("Unable to inspect path "):
        return {
            "slug": slug,
            "posture": peer_posture,
            "runtime_kind": runtime_kind,
            "exists": False,
            "status": "missing",
            "active_agent_count": 0,
            "running_peer_count": 0,
            "editing_peer_count": 0,
            "idle_peer_count": 0,
            "active_epic_count": 0,
            "open_conflict_count": 0,
            "runtime_busy": False,
            "posture_redacted": True,
            "last_seen": str(entry.get("last_seen") or ""),
        }

    peer_posture = _detect_repo_posture(root)
    peer_rank = _posture_rank(peer_posture)
    posture_redacted = peer_rank > caller_posture_rank

    amb_status: dict[str, Any] = {}
    pres_list: list[dict[str, Any]] = []
    try:
        amb_status = cns_ambient.get_ambient_status(
            root,
            exclude_private=True,
            now_ts=now_ts,
        )
    except Exception:  # noqa: BLE001
        amb_status = {}
    try:
        pres_list = cns_board.list_presence(
            root,
            include_inactive=False,
            exclude_private=True,
        )
    except Exception:  # noqa: BLE001
        pres_list = []

    running_n = int(amb_status.get("running_peer_count") or 0)
    editing_n = int(amb_status.get("editing_peer_count") or 0)
    idle_n = int(amb_status.get("idle_peer_count") or 0)
    open_conflicts = len(amb_status.get("open_conflicts") or [])

    active_agents: set[str] = set()
    active_epics: set[str] = set()
    for p in pres_list:
        if not isinstance(p, Mapping):
            continue
        if str(p.get("status") or "").strip().lower() != "active":
            continue
        agent = str(p.get("agent") or p.get("session_id") or "").strip()
        if agent:
            active_agents.add(agent)
        epic_tok = str(p.get("epic") or "").strip()
        if epic_tok and not posture_redacted:
            active_epics.add(epic_tok)
        elif epic_tok:
            active_epics.add("redacted")
    for s in amb_status.get("sessions") or []:
        if not isinstance(s, Mapping):
            continue
        agent = str(s.get("agent") or s.get("session_id") or "").strip()
        if agent:
            active_agents.add(agent)

    # Count only genuinely busy work: active editing leases, sessions with claimed
    # cards, or active presence rows holding a card or owns_paths. Idle board-only
    # presence rows and maintenance HOLD control posts must not trigger
    # ERR_SHARED_RUNTIME_BUSY.
    busy_pres_rows = [
        p
        for p in pres_list
        if isinstance(p, Mapping) and _is_busy_presence_row(p)
    ]
    amb_sessions = [s for s in (amb_status.get("sessions") or []) if isinstance(s, Mapping)]
    if amb_sessions:
        amb_running_n = sum(
            1
            for s in amb_sessions
            if str(s.get("activity") or "").strip().lower() == "running"
            and (
                bool(s.get("has_active_lease"))
                or any(str(c).strip() for c in (s.get("active_cards") or ()))
            )
        )
        running_n = max(amb_running_n, len(busy_pres_rows))
        amb_idle_n = sum(
            1
            for s in amb_sessions
            if str(s.get("activity") or "").strip().lower() == "idle"
            or (
                str(s.get("activity") or "").strip().lower() == "running"
                and not bool(s.get("has_active_lease"))
                and not any(str(c).strip() for c in (s.get("active_cards") or ()))
            )
        )
        idle_n = max(idle_n, amb_idle_n)
    else:
        running_n = len(busy_pres_rows)
        idle_only_pres = sum(
            1
            for p in pres_list
            if isinstance(p, Mapping)
            and str(p.get("status") or "").strip().lower() in ("active", "paused")
            and not _is_busy_presence_row(p)
        )
        idle_n = max(idle_n, idle_only_pres)

    busy = (running_n > 0) or (editing_n > 0)
    if running_n > 0:
        status = "running"
    elif editing_n > 0:
        status = "editing"
    elif open_conflicts > 0:
        status = "conflict"
    else:
        status = "idle"

    return {
        "slug": slug,
        "posture": peer_posture,
        "runtime_kind": runtime_kind,
        "exists": True,
        "status": status,
        "active_agent_count": len(active_agents),
        "running_peer_count": running_n,
        "editing_peer_count": editing_n,
        "idle_peer_count": idle_n,
        "active_epic_count": len(active_epics),
        "open_conflict_count": open_conflicts,
        "runtime_busy": busy,
        "posture_redacted": posture_redacted,
        "last_seen": str(entry.get("last_seen") or ""),
    }


def collect_portfolio_presence(
    *,
    global_home: Path | str | None = None,
    current_repo: Path | str | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Read-only ``PRIV-06``-safe peer presence summary across registered portfolio repos.

    Never writes to any repository and never leaks private paths or contents
    across posture boundaries.
    """
    now = time.time() if now_ts is None else float(now_ts)
    pf = load_portfolio_entries(global_home=global_home)
    entries = list(pf.get("entries") or [])
    caller_posture = _detect_repo_posture(_canonical_repo_path(current_repo)) if current_repo is not None else "public"
    caller_rank = _posture_rank(caller_posture)

    coord_stat = fleet_coordinator_status(global_home=global_home, now_ts=now)
    mode_num, mode_name = _resolve_mode_summary(
        repo_count=len(entries),
        live_coordinators=coord_stat.get("active_coordinators") or [],
        conflicts=coord_stat.get("conflicts") or [],
    )

    repos_out = [
        _inspect_single_repo_presence_readonly(
            item,
            caller_posture_rank=caller_rank,
            now_ts=now,
        )
        for item in entries
    ]
    busy_count = sum(1 for r in repos_out if r.get("runtime_busy"))
    return {
        "ok": bool(pf.get("ok")),
        "mode": mode_num,
        "mode_name": mode_name,
        "repo_count": len(repos_out),
        "busy_repo_count": busy_count,
        "caller_posture": caller_posture,
        "repos": repos_out,
        "coordinator_status": coord_stat,
        "error": pf.get("error"),
        "observed_at": _utc_iso(now),
    }


def check_sibling_runtime_busy(
    *,
    global_home: Path | str | None = None,
    exclude_repo: Path | str | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Check whether any registered sibling repo has live ``running`` or ``editing`` sessions."""
    now = time.time() if now_ts is None else float(now_ts)
    pf = load_portfolio_entries(global_home=global_home)
    entries = list(pf.get("entries") or [])
    excluded_canon = str(_canonical_repo_path(exclude_repo)) if exclude_repo is not None else None

    busy_repos: list[dict[str, Any]] = []
    missing_slugs: list[str] = []
    checked_count = 0

    for item in entries:
        item_path = str(item.get("abs_path") or item.get("path") or "")
        if excluded_canon and item_path:
            try:
                if str(Path(item_path).expanduser().resolve()) == excluded_canon:
                    continue
            except OSError:
                pass
        checked_count += 1
        snap = _inspect_single_repo_presence_readonly(
            item,
            caller_posture_rank=0,  # metadata-only: never leak sibling paths
            now_ts=now,
        )
        if not snap.get("exists"):
            missing_slugs.append(str(snap.get("slug") or ""))
            continue
        if snap.get("runtime_busy"):
            busy_repos.append(
                {
                    "slug": snap["slug"],
                    "status": snap["status"],
                    "active_agent_count": snap["active_agent_count"],
                    "running_peer_count": snap["running_peer_count"],
                    "editing_peer_count": snap["editing_peer_count"],
                }
            )

    return {
        "ok": bool(pf.get("ok")),
        "busy": bool(busy_repos),
        "busy_repos": busy_repos,
        "missing_slugs": missing_slugs,
        "checked_count": checked_count,
        "error": pf.get("error"),
    }


# ---------------------------------------------------------------------------
# OS fcntl.flock SharedRuntimeLock (~/.cns/shared_runtime.lock)
# ---------------------------------------------------------------------------


class SharedRuntimeLock:
    """Exclusive OS ``fcntl.flock`` guard around shared global runtime upgrades."""

    def __init__(
        self,
        *,
        global_home: Path | str | None = None,
        timeout_seconds: float = DEFAULT_RUNTIME_LOCK_TIMEOUT_SECONDS,
        holder: str = "cns",
        check_busy: bool = False,
        exclude_repo: Path | str | None = None,
        force: bool = False,
    ) -> None:
        self.home = resolve_selforg_home(global_home, for_write=True)
        self.lock_path = self.home / SHARED_RUNTIME_LOCK_FILENAME
        self.timeout_seconds = max(0.0, float(timeout_seconds))
        self.holder = str(holder or "cns").strip() or "cns"
        self.check_busy = bool(check_busy)
        self.exclude_repo = exclude_repo
        self.force = bool(force)
        self._cm: Any = None
        self._fd: int | None = None
        self.busy_check: dict[str, Any] | None = None

    def is_locked(self) -> bool:
        """Return True iff another process currently holds ``shared_runtime.lock``."""
        return bool(is_pidlock_held(self.lock_path))

    def acquire(self) -> "SharedRuntimeLock":
        if self._cm is not None:
            return self
        if self.lock_path.is_symlink():
            raise SharedRuntimeLockError(
                f"Refusing symlinked shared runtime lock: {self.lock_path}",
                reason_code="ERR_UNSAFE_LOCK_PATH",
                lock_path=self.lock_path,
            )
        payload = json.dumps(
            {
                "pid": os.getpid(),
                "holder": self.holder,
                "acquired_at": _utc_iso(),
            }
        ).encode("utf-8")
        try:
            cm, fd = _acquire_file_lock_with_timeout(
                self.lock_path,
                timeout_seconds=self.timeout_seconds,
                payload=payload,
            )
        except BlockingIOError as exc:
            raise SharedRuntimeLockError(
                f"Shared runtime lock is already held: {self.lock_path}",
                reason_code=ERR_SHARED_RUNTIME_BUSY,
                lock_path=self.lock_path,
                remediation="Wait for the active runtime upgrade to finish and retry.",
            ) from exc

        self._cm = cm
        self._fd = fd

        if self.check_busy:
            busy_info = check_sibling_runtime_busy(
                global_home=self.home,
                exclude_repo=self.exclude_repo,
            )
            self.busy_check = busy_info
            if not busy_info.get("ok"):
                self.release()
                raise SharedRuntimeLockError(
                    f"Cannot verify sibling repo activity before upgrading shared runtime: {busy_info.get('error') or 'portfolio unreadable'}",
                    reason_code="ERR_PORTFOLIO_UNREADABLE",
                    lock_path=self.lock_path,
                    busy_repos=list(busy_info.get("busy_repos") or []),
                    remediation=(
                        "Fix or inspect ~/.cns/portfolio.yaml before upgrading the shared runtime."
                    ),
                )
            coord_stat = fleet_coordinator_status(global_home=self.home)
            has_coord_conflict = bool(coord_stat.get("conflicts")) or not bool(coord_stat.get("ok", True))
            has_registered_coord = (not has_coord_conflict) and bool(coord_stat.get("active_coordinators"))
            allowed, _action, reason = evaluate_selforg_coordinator_gate(
                repo_count_gt_one=busy_info.get("checked_count", 0) > 1,
                has_registered_coordinator=has_registered_coord,
                has_overlapping_live_coordinator=has_coord_conflict,
                sibling_runtime_busy=bool(busy_info.get("busy")),
                force_override=self.force,
            )
            if not allowed:
                self.release()
                if has_coord_conflict:
                    raise SharedRuntimeLockError(
                        "Cannot upgrade shared SwarmCNS runtime while overlapping live coordinators conflict.",
                        reason_code=reason,
                        lock_path=self.lock_path,
                        busy_repos=list(busy_info.get("busy_repos") or []),
                        remediation=(
                            "Resolve conflicting entries in ~/.cns/fleet_owners.json via "
                            "`cns portfolio coordinator status` before upgrading."
                        ),
                    )
                slugs = ", ".join(str(r.get("slug") or "?") for r in busy_info.get("busy_repos") or [])
                raise SharedRuntimeLockError(
                    f"Cannot upgrade shared SwarmCNS runtime while sibling repo(s) are busy: {slugs}",
                    reason_code=reason,
                    lock_path=self.lock_path,
                    busy_repos=list(busy_info.get("busy_repos") or []),
                    remediation=(
                        "Wait for active sessions in sibling repos to finish, inspect via "
                        "`cns portfolio presence`, or re-run with `--force` only if you are "
                        "sure no live worker depends on the shared runtime."
                    ),
                )
        return self

    def release(self) -> None:
        if self._cm is None:
            return
        cm = self._cm
        self._cm = None
        self._fd = None
        cm.__exit__(None, None, None)

    def __enter__(self) -> "SharedRuntimeLock":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


# ---------------------------------------------------------------------------
# Posture-safe peer board handoffs (metadata-only, zero sibling file edits)
# ---------------------------------------------------------------------------


def _summary_contains_secret_or_private_path(summary: str, *, check_pii: bool = False) -> str | None:
    if _PRIVATE_PATH_MARKER_RE.search(summary):
        return "summary contains private or local-home path marker"
    try:
        if cns_secret_patterns.scan_secrets(summary):
            return "summary matched secret pattern"
    except Exception:  # noqa: BLE001
        pass
    if check_pii:
        try:
            if cns_secret_patterns.scan_pii(summary):
                return "summary matched PII pattern"
        except Exception:  # noqa: BLE001
            pass
    return None


def peer_board_handoff(
    source_repo: Path | str,
    target_slug: str,
    *,
    from_agent: str,
    summary: str,
    kind: str = "handoff",
    epic: str | None = None,
    global_home: Path | str | None = None,
) -> dict[str, Any]:
    """Post a posture-safe metadata-only handoff to a peer repository's board.

    Never modifies sibling source files and fails closed on ``PRIV-06`` leaks
    when handing off from a stricter posture to a more public repository.
    """
    src_root = _canonical_repo_path(source_repo)
    clean_slug = _sanitize_slug_token(target_slug)
    clean_summary = str(summary or "").strip()
    if not clean_summary:
        return {"ok": False, "reason_code": "ERR_EMPTY_SUMMARY", "error": "summary must be non-empty"}
    if len(clean_summary) > MAX_HANDOFF_SUMMARY_CHARS:
        clean_summary = clean_summary[: MAX_HANDOFF_SUMMARY_CHARS - 3].rstrip() + "..."

    pf = load_portfolio_entries(global_home=global_home)
    if not pf.get("ok"):
        return {"ok": False, "reason_code": "ERR_PORTFOLIO_UNREADABLE", "error": pf.get("error")}

    target_entry: dict[str, Any] | None = None
    for item in pf.get("entries") or []:
        if str(item.get("slug") or "") == clean_slug or str(item.get("slug") or "") == target_slug:
            target_entry = item
            break
    if target_entry is None:
        return {
            "ok": False,
            "reason_code": ERR_TARGET_REPO_NOT_FOUND,
            "error": f"Unknown portfolio repo slug: {target_slug}",
        }

    dst_root_raw = Path(str(target_entry.get("abs_path") or target_entry.get("path") or ""))
    if not str(dst_root_raw) or not dst_root_raw.exists() or not dst_root_raw.is_dir():
        return {
            "ok": False,
            "reason_code": ERR_TARGET_REPO_NOT_FOUND,
            "error": f"Target repo directory missing for slug {clean_slug}",
        }
    dst_sym_err = cns_cross_repo._validate_symlink_free(dst_root_raw)
    if dst_sym_err and not dst_sym_err.startswith("Unable to inspect path "):
        return {
            "ok": False,
            "reason_code": ERR_PRIV06_HANDOFF_BLOCKED,
            "error": f"Unsafe target repo path for slug {clean_slug}: {dst_sym_err}",
        }
    dst_root = dst_root_raw.resolve()

    src_posture = _detect_repo_posture(src_root)
    dst_posture = _detect_repo_posture(dst_root)
    cross_to_more_public = _posture_rank(src_posture) > _posture_rank(dst_posture)

    leak_reason = _summary_contains_secret_or_private_path(clean_summary, check_pii=cross_to_more_public)
    if leak_reason and (cross_to_more_public or "secret" in leak_reason):
        return {
            "ok": False,
            "reason_code": ERR_PRIV06_HANDOFF_BLOCKED,
            "error": f"PRIV-06 blocked handoff ({src_posture} -> {dst_posture}): {leak_reason}",
            "source_posture": src_posture,
            "target_posture": dst_posture,
        }

    src_slug = _sanitize_slug_token(src_root.name)
    header = f"[peer-handoff from:{src_slug} posture:{src_posture}]"
    eff_message = f"{header} {clean_summary}"
    eff_epic = None if cross_to_more_public else epic

    try:
        posted = cns_board.post_message(
            dst_root,
            from_agent=from_agent,
            message=eff_message,
            to="@all",
            kind=kind,
            epic=eff_epic,
            allow_offline=True,
            update_presence=False,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "reason_code": "ERR_BOARD_POST_FAILED",
            "error": str(exc),
        }

    return {
        "ok": True,
        "target_slug": clean_slug,
        "source_posture": src_posture,
        "target_posture": dst_posture,
        "posture_clamped": cross_to_more_public,
        "message_id": posted.get("id") if isinstance(posted, Mapping) else None,
        "kind": kind,
    }


# ---------------------------------------------------------------------------
# Pluggable Fleet Coordinator registry (Mode 2 / Mode 3)
# ---------------------------------------------------------------------------


def _parse_fleet_owners_doc(raw_text: str | None) -> list[dict[str, Any]]:
    if not raw_text or not raw_text.strip():
        return []
    loaded = json.loads(raw_text)
    if not isinstance(loaded, Mapping):
        return []
    raw_items = loaded.get("coordinators")
    if isinstance(raw_items, list):
        return [dict(x) for x in raw_items if isinstance(x, Mapping)]
    if isinstance(raw_items, Mapping):
        out: list[dict[str, Any]] = []
        for cid, val in raw_items.items():
            if isinstance(val, Mapping):
                row = dict(val)
                row.setdefault("coordinator_id", str(cid))
                out.append(row)
        return out
    return []


def fleet_coordinator_status(
    *,
    repo_slug: str | None = None,
    global_home: Path | str | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Read-only inspection of ``~/.cns/fleet_owners.json`` (Mode 0/1/2/3 detection)."""
    now = time.time() if now_ts is None else float(now_ts)
    try:
        home = resolve_selforg_home(global_home, for_write=False)
    except ValueError as exc:
        return {
            "ok": False,
            "mode": 3,
            "mode_name": "conflict_duplicate_coordinator",
            "active_coordinators": [],
            "stale_coordinators": [],
            "conflicts": [],
            "matching_coordinator": None,
            "error": str(exc),
        }

    raw_text, read_err = _read_global_text(home, FLEET_OWNERS_FILENAME)
    if read_err:
        return {
            "ok": False,
            "mode": 3,
            "mode_name": "conflict_duplicate_coordinator",
            "active_coordinators": [],
            "stale_coordinators": [],
            "conflicts": [],
            "matching_coordinator": None,
            "error": read_err,
        }

    try:
        entries = _parse_fleet_owners_doc(raw_text)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "mode": 3,
            "mode_name": "conflict_duplicate_coordinator",
            "active_coordinators": [],
            "stale_coordinators": [],
            "conflicts": [],
            "matching_coordinator": None,
            "error": f"Corrupt {FLEET_OWNERS_FILENAME}: {exc}",
        }

    active: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    for item in entries:
        if _is_coordinator_live(item, now_ts=now):
            active.append(dict(item))
        else:
            stale.append(dict(item))

    conflicts = _find_live_coordinator_conflicts(active)
    pf_count = int(load_portfolio_entries(global_home=home).get("count") or 0)
    mode_num, mode_name = _resolve_mode_summary(
        repo_count=pf_count,
        live_coordinators=active,
        conflicts=conflicts,
    )

    matching: dict[str, Any] | None = None
    if repo_slug and not conflicts:
        norm_target = _sanitize_slug_token(repo_slug)
        for item in active:
            if _scopes_overlap(list(item.get("scopes") or []), [norm_target]):
                matching = dict(item)
                break

    return {
        "ok": not bool(conflicts),
        "reason_code": ERR_DUPLICATE_COORDINATOR_CONFLICT if conflicts else "ok",
        "path": str(home / FLEET_OWNERS_FILENAME),
        "mode": mode_num,
        "mode_name": mode_name,
        "active_coordinators": active,
        "stale_coordinators": stale,
        "conflicts": conflicts,
        "matching_coordinator": matching,
        "error": None,
    }


def register_fleet_coordinator(
    coordinator_id: str,
    *,
    board_dir: Path | str,
    scopes: Sequence[str],
    pid: int | None = None,
    ttl_seconds: int = DEFAULT_COORDINATOR_TTL_SECONDS,
    global_home: Path | str | None = None,
    now_ts: float | None = None,
    lock_timeout_seconds: float = DEFAULT_REGISTRY_LOCK_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Register a pluggable fleet coordinator claiming disjoint repo scopes.

    Fail-closed: returns ``ERR_DUPLICATE_COORDINATOR_CONFLICT`` without modifying
    ``fleet_owners.json`` if any other live coordinator overlaps ``scopes``.
    """
    clean_id = _sanitize_slug_token(coordinator_id)
    raw_scopes = [str(s).strip() for s in (scopes or ()) if str(s).strip()]
    if not raw_scopes:
        return {"ok": False, "reason_code": "ERR_EMPTY_SCOPES", "error": "At least one repo scope is required"}

    norm_scopes: list[str] = []
    seen_s: set[str] = set()
    for raw_s in raw_scopes:
        tok = _normalize_scope_token(raw_s)
        if tok is None:
            return {
                "ok": False,
                "reason_code": "ERR_INVALID_SCOPE",
                "error": f"Invalid repo scope token: {raw_s!r}",
            }
        if tok not in seen_s:
            seen_s.add(tok)
            norm_scopes.append(tok)
    norm_scopes.sort()

    ttl = int(ttl_seconds)
    if ttl <= 0:
        return {"ok": False, "reason_code": "ERR_INVALID_TTL", "error": "ttl_seconds must be > 0"}

    eff_pid = os.getpid() if pid is None else int(pid)
    if eff_pid <= 0:
        return {"ok": False, "reason_code": "ERR_INVALID_PID", "error": "pid must be > 0"}

    now = time.time() if now_ts is None else float(now_ts)
    home = resolve_selforg_home(global_home, for_write=True)
    lock_path = home / FLEET_OWNERS_LOCK_FILENAME
    board_dir_str = str(Path(board_dir).expanduser().resolve())

    record: dict[str, Any] = {
        "coordinator_id": clean_id,
        "board_dir": board_dir_str,
        "scopes": norm_scopes,
        "pid": eff_pid,
        "started_at": _utc_iso(now),
        "started_ts": now,
        "ttl_seconds": ttl,
        "expires_at_ts": now + ttl,
    }

    cm, _fd = _acquire_file_lock_with_timeout(
        lock_path,
        timeout_seconds=lock_timeout_seconds,
        payload=json.dumps({"pid": os.getpid(), "op": "register_fleet_coordinator"}).encode("utf-8"),
    )
    try:
        raw_text, read_err = _read_global_text(home, FLEET_OWNERS_FILENAME)
        if read_err:
            return {"ok": False, "reason_code": "ERR_REGISTRY_UNSAFE", "error": read_err}
        try:
            existing = _parse_fleet_owners_doc(raw_text)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "reason_code": "ERR_REGISTRY_CORRUPT",
                "error": f"Corrupt {FLEET_OWNERS_FILENAME}: {exc}",
            }

        live_others = [
            item
            for item in existing
            if _is_coordinator_live(item, now_ts=now)
            and str(item.get("coordinator_id") or "") != clean_id
        ]
        conflicts: list[dict[str, Any]] = []
        for other in live_others:
            overlap = _scopes_overlap(norm_scopes, list(other.get("scopes") or []))
            if overlap:
                conflicts.append(
                    {
                        "coordinator_a": clean_id,
                        "coordinator_b": str(other.get("coordinator_id") or ""),
                        "overlapping_scopes": overlap,
                        "reason_code": ERR_DUPLICATE_COORDINATOR_CONFLICT,
                    }
                )

        if conflicts:
            return {
                "ok": False,
                "mode": 3,
                "mode_name": "conflict_duplicate_coordinator",
                "reason_code": ERR_DUPLICATE_COORDINATOR_CONFLICT,
                "conflicts": conflicts,
                "overlapping_scopes": sorted(
                    {s for c in conflicts for s in c.get("overlapping_scopes") or []}
                ),
                "error": (
                    f"{ERR_DUPLICATE_COORDINATOR_CONFLICT}: coordinator {clean_id!r} "
                    f"overlaps live coordinator(s)"
                ),
            }

        kept = list(live_others)
        kept.append(record)
        kept.sort(key=lambda x: str(x.get("coordinator_id") or ""))
        payload = {
            "schema_version": 1,
            "updated_at": _utc_iso(now),
            "coordinators": kept,
        }
        dest = _write_global_text_0600(
            home,
            FLEET_OWNERS_FILENAME,
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        )
    finally:
        cm.__exit__(None, None, None)

    return {
        "ok": True,
        "mode": 2,
        "mode_name": "fleet_coordinator",
        "reason_code": "disjoint_coordinator_registered",
        "path": str(dest),
        "coordinator": record,
        "active_count": len(kept),
    }


def unregister_fleet_coordinator(
    coordinator_id: str,
    *,
    global_home: Path | str | None = None,
    lock_timeout_seconds: float = DEFAULT_REGISTRY_LOCK_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Remove a coordinator registration from ``~/.cns/fleet_owners.json``."""
    clean_id = _sanitize_slug_token(coordinator_id)
    home = resolve_selforg_home(global_home, for_write=True)
    lock_path = home / FLEET_OWNERS_LOCK_FILENAME

    cm, _fd = _acquire_file_lock_with_timeout(
        lock_path,
        timeout_seconds=lock_timeout_seconds,
        payload=json.dumps({"pid": os.getpid(), "op": "unregister_fleet_coordinator"}).encode("utf-8"),
    )
    try:
        raw_text, read_err = _read_global_text(home, FLEET_OWNERS_FILENAME)
        if read_err:
            return {"ok": False, "removed": False, "error": read_err}
        if not raw_text:
            return {"ok": True, "removed": False, "coordinator_id": clean_id, "remaining_count": 0}
        try:
            existing = _parse_fleet_owners_doc(raw_text)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "removed": False, "error": f"Corrupt {FLEET_OWNERS_FILENAME}: {exc}"}

        kept = [
            item
            for item in existing
            if str(item.get("coordinator_id") or "") not in (clean_id, str(coordinator_id).strip())
        ]
        removed = len(kept) < len(existing)
        if removed:
            payload = {
                "schema_version": 1,
                "updated_at": _utc_iso(),
                "coordinators": kept,
            }
            _write_global_text_0600(
                home,
                FLEET_OWNERS_FILENAME,
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            )
    finally:
        cm.__exit__(None, None, None)

    return {
        "ok": True,
        "removed": removed,
        "coordinator_id": clean_id,
        "remaining_count": len(kept),
    }


# ---------------------------------------------------------------------------
# Pre-action collision & scope-extension routing
# ---------------------------------------------------------------------------


def _is_late_or_verifying_stage(
    stage_hint: str | None,
    presence_rows: Sequence[Mapping[str, Any]],
    ambient_sessions: Sequence[Mapping[str, Any]],
) -> bool:
    if stage_hint:
        hint_l = str(stage_hint).strip().lower()
        if hint_l in ("late", "verify", "verifying", "qa", "release", "gate", "ship", "s2", "s3", "s4"):
            return True
        if hint_l in ("early", "build", "implementing", "draft", "s0", "s1"):
            return False

    for row in presence_rows:
        if not isinstance(row, Mapping):
            continue
        if str(row.get("status") or "").strip().lower() != "active":
            continue
        blob = " ".join(
            str(row.get(k) or "")
            for k in ("role", "agent", "card", "note", "intent")
        ).lower()
        if any(tok in blob for tok in _LATE_STAGE_TOKENS):
            return True

    for sess in ambient_sessions:
        if not isinstance(sess, Mapping):
            continue
        blob = " ".join(
            str(sess.get(k) or "")
            for k in ("agent", "intent", "branch")
        ).lower()
        if any(tok in blob for tok in _LATE_STAGE_TOKENS):
            return True

    return False


def route_pre_action(
    current_repo: Path | str,
    *,
    target_repo: str | Path | None = None,
    target_slug: str | None = None,
    stage_hint: str | None = None,
    session_id: str | None = None,
    global_home: Path | str | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Compute the deterministic pre-action routing verdict for a request."""
    now = time.time() if now_ts is None else float(now_ts)
    cur_root = _canonical_repo_path(current_repo)
    cur_slug = _sanitize_slug_token(cur_root.name)

    pf = load_portfolio_entries(global_home=global_home)
    pf_entries = list(pf.get("entries") or [])
    by_slug = {str(e.get("slug") or ""): e for e in pf_entries}
    for e in pf_entries:
        if str(e.get("abs_path") or "") == str(cur_root):
            cur_slug = str(e.get("slug") or cur_slug)
            break

    eff_target_slug = cur_slug
    target_path: Path | None = cur_root
    target_is_current = True

    target_symlink_rejected = False
    if target_repo is not None and str(target_repo).strip():
        cand = Path(target_repo).expanduser()
        cand_sym_err = cns_cross_repo._validate_symlink_free(cand)
        if cand_sym_err and not cand_sym_err.startswith("Unable to inspect path "):
            target_symlink_rejected = True
            cand_resolved = None
        elif cand.is_absolute():
            cand_resolved = cand.resolve()
        elif (cur_root / cand).exists():
            rel_sym_err = cns_cross_repo._validate_symlink_free(cur_root / cand)
            if rel_sym_err and not rel_sym_err.startswith("Unable to inspect path "):
                target_symlink_rejected = True
                cand_resolved = None
            else:
                cand_resolved = (cur_root / cand).resolve()
        elif cand.exists():
            cand_resolved = cand.resolve()
        else:
            cand_resolved = None
        if cand_resolved is not None and cand_resolved == cur_root:
            target_is_current = True
            eff_target_slug = cur_slug
            target_path = cur_root
        else:
            target_is_current = False
            target_path = cand_resolved
            if cand_resolved is not None:
                eff_target_slug = _sanitize_slug_token(cand_resolved.name)
                for e in pf_entries:
                    if str(e.get("abs_path") or "") == str(cand_resolved):
                        eff_target_slug = str(e.get("slug") or eff_target_slug)
                        break
    elif target_slug is not None and str(target_slug).strip():
        norm_t = _sanitize_slug_token(str(target_slug))
        eff_target_slug = norm_t
        if norm_t == cur_slug:
            target_is_current = True
            target_path = cur_root
        elif norm_t in by_slug:
            mapped = Path(str(by_slug[norm_t].get("abs_path") or ""))
            mapped_sym_err = cns_cross_repo._validate_symlink_free(mapped) if str(mapped) else None
            if mapped_sym_err and not mapped_sym_err.startswith("Unable to inspect path "):
                target_symlink_rejected = True
                target_path = None
                target_is_current = False
            else:
                target_path = mapped
                target_is_current = mapped.resolve() == cur_root if mapped.exists() else False
        else:
            target_is_current = False
            target_path = None

    coord_stat = fleet_coordinator_status(
        repo_slug=eff_target_slug,
        global_home=global_home,
        now_ts=now,
    )
    coord_conflict = bool(coord_stat.get("conflicts"))
    has_coord = (not coord_conflict) and (coord_stat.get("matching_coordinator") is not None)

    amb_status: dict[str, Any] = {}
    pres_rows: list[dict[str, Any]] = []
    if target_is_current:
        try:
            amb_status = cns_ambient.get_ambient_status(
                cur_root,
                session_id=session_id,
                exclude_private=True,
                now_ts=now,
            )
        except Exception:  # noqa: BLE001
            amb_status = {}
        try:
            pres_rows = [
                r
                for r in cns_board.list_presence(cur_root, include_inactive=False, exclude_private=True)
                if isinstance(r, dict)
                and str(r.get("status") or "").strip().lower() == "active"
                and (not session_id or str(r.get("session_id") or "") != session_id)
            ]
        except Exception:  # noqa: BLE001
            pres_rows = []

    peers = list(amb_status.get("peers") or [])
    active_peers = [
        p for p in peers if str(p.get("activity") or "").lower() in ("running", "editing")
    ]
    sibling_swarm_active = bool(active_peers or pres_rows)
    late_stage = (
        _is_late_or_verifying_stage(stage_hint, pres_rows, active_peers)
        if sibling_swarm_active
        else False
    )

    verdict, touch_files_allowed, reason_code = evaluate_pre_action_route_verdict(
        target_is_current_repo=target_is_current,
        sibling_swarm_active=sibling_swarm_active,
        active_stage_is_late_or_verifying=late_stage,
        has_fleet_coordinator=has_coord,
    )

    peer_ambient_summary: dict[str, Any] | None = None
    if (
        not target_is_current
        and not target_symlink_rejected
        and target_path is not None
        and target_path.is_dir()
    ):
        t_sym_err = cns_cross_repo._validate_symlink_free(target_path)
        if t_sym_err and not t_sym_err.startswith("Unable to inspect path "):
            target_symlink_rejected = True
        else:
            try:
                peer_ambient_summary = cns_ambient.inspect_peer_ambient_readonly(
                    target_path,
                    exclude_private=True,
                    now_ts=now,
                )
                if isinstance(peer_ambient_summary, dict):
                    caller_posture = _detect_repo_posture(cur_root)
                    target_posture = _detect_repo_posture(target_path)
                    if _posture_rank(target_posture) > _posture_rank(caller_posture):
                        peer_ambient_summary["active_agents"] = []
                        peer_ambient_summary["active_stages"] = []
                        peer_ambient_summary["posture_redacted"] = True
            except Exception:  # noqa: BLE001
                peer_ambient_summary = None

    actions_map: dict[str, list[str]] = {
        "EXECUTE_HERE": [
            "proceed_local",
            "emit_scope_extended_board_note",
            *(["notify_fleet_coordinator"] if has_coord else []),
            "refresh_session_title",
        ],
        "PROPOSE_BUNDLE_TO_ACTIVE": [
            "touch_zero_files",
            "file_intake_card",
            "post_bundle_proposal_to_active_swarm",
        ],
        "CHAIN_SENTINEL_BEHIND": [
            "touch_zero_files",
            "file_intake_card",
            "arm_board_watch_sentinel",
            *(["notify_fleet_coordinator"] if has_coord else []),
        ],
        "ROUTE_CROSS_REPO": [
            "touch_zero_files",
            *(["route_to_fleet_coordinator"] if has_coord else ["advise_via_peer_ambient_readonly"]),
        ],
    }

    rec_actions = list(actions_map[verdict])
    if coord_conflict:
        touch_files_allowed = False
        has_coord = False
        reason_code = ERR_DUPLICATE_COORDINATOR_CONFLICT
        rec_actions = [
            a for a in rec_actions
            if a not in ("proceed_local", "notify_fleet_coordinator")
        ]
    elif target_symlink_rejected:
        touch_files_allowed = False
        reason_code = "ERR_UNSAFE_TARGET_PATH"

    return {
        "ok": (not coord_conflict) and (not target_symlink_rejected),
        "verdict": verdict,
        "touch_files_allowed": touch_files_allowed,
        "reason_code": reason_code,
        "current_slug": cur_slug,
        "target_slug": eff_target_slug,
        "target_is_current_repo": target_is_current,
        "sibling_swarm_active": sibling_swarm_active,
        "active_stage_is_late_or_verifying": late_stage,
        "has_fleet_coordinator": has_coord,
        "coordinator_conflict": coord_conflict,
        "coordinator_conflict_code": ERR_DUPLICATE_COORDINATOR_CONFLICT if coord_conflict else None,
        "recommended_actions": rec_actions,
        "peer_ambient_summary": peer_ambient_summary,
    }


# ---------------------------------------------------------------------------
# CLI handler functions (for thin wiring in framework/epic.py)
# ---------------------------------------------------------------------------


def _emit_json_or_text(payload: dict[str, Any], *, as_json: bool, text: str) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        print(text)


def cmd_portfolio_presence(args: argparse.Namespace) -> int:
    """CLI handler for ``cns portfolio presence``."""
    repo = getattr(args, "repo", None)
    global_home = getattr(args, "global_home", None)
    as_json = bool(getattr(args, "json", False) or getattr(args, "as_json", False))
    snap = collect_portfolio_presence(global_home=global_home, current_repo=repo)
    lines = [
        f"Portfolio Self-Org Mode {snap['mode']} ({snap['mode_name']}): "
        f"{snap['repo_count']} repo(s), {snap['busy_repo_count']} busy"
    ]
    for r in snap.get("repos") or []:
        lines.append(
            f"  - {r['slug']} [{r['status']}] posture={r['posture']} "
            f"agents={r['active_agent_count']} running={r['running_peer_count']} "
            f"editing={r['editing_peer_count']} epics={r['active_epic_count']}"
        )
    _emit_json_or_text(snap, as_json=as_json, text="\n".join(lines))
    return 0 if snap.get("ok") else 1


def cmd_portfolio_forget(args: argparse.Namespace) -> int:
    """CLI handler for ``cns portfolio forget <slug>``."""
    slug = getattr(args, "slug", "") or getattr(args, "target", "")
    global_home = getattr(args, "global_home", None)
    as_json = bool(getattr(args, "json", False) or getattr(args, "as_json", False))
    res = forget_portfolio_repo(slug, global_home=global_home)
    if res.get("removed"):
        msg = f"Removed {', '.join(res.get('removed_slugs') or [slug])} from portfolio.yaml ({res['remaining_count']} remaining)."
    elif res.get("ok"):
        msg = f"No portfolio entry matched {slug!r} ({res['remaining_count']} remaining)."
    else:
        msg = f"Error: {res.get('error')}"
    _emit_json_or_text(res, as_json=as_json, text=msg)
    return 0 if res.get("ok") else 1


def cmd_portfolio_coordinator(args: argparse.Namespace) -> int:
    """CLI handler for ``cns portfolio coordinator register|unregister|status``."""
    action = str(getattr(args, "coordinator_action", None) or getattr(args, "action", "status")).strip().lower()
    global_home = getattr(args, "global_home", None)
    as_json = bool(getattr(args, "json", False) or getattr(args, "as_json", False))

    if action == "register":
        cid = str(getattr(args, "id", None) or getattr(args, "coordinator_id", "")).strip()
        board_dir = getattr(args, "board_dir", None) or ".cns-board"
        raw_scopes = getattr(args, "scopes", None) or []
        if isinstance(raw_scopes, str):
            scopes = [s.strip() for s in raw_scopes.split(",") if s.strip()]
        else:
            scopes = [s.strip() for item in raw_scopes for s in str(item).split(",") if s.strip()]
        ttl = int(getattr(args, "ttl", None) or getattr(args, "ttl_seconds", DEFAULT_COORDINATOR_TTL_SECONDS))
        pid_val = getattr(args, "pid", None)
        res = register_fleet_coordinator(
            cid,
            board_dir=board_dir,
            scopes=scopes,
            pid=pid_val,
            ttl_seconds=ttl,
            global_home=global_home,
        )
        msg = (
            f"Registered coordinator {cid!r} for scopes {', '.join(res['coordinator']['scopes'])}."
            if res.get("ok")
            else f"Refused ({res.get('reason_code')}): {res.get('error')}"
        )
        _emit_json_or_text(res, as_json=as_json, text=msg)
        return 0 if res.get("ok") else 1

    if action == "unregister":
        cid = str(getattr(args, "id", None) or getattr(args, "coordinator_id", "")).strip()
        res = unregister_fleet_coordinator(cid, global_home=global_home)
        msg = (
            f"Unregistered coordinator {cid!r} ({res['remaining_count']} remaining)."
            if res.get("removed")
            else f"Coordinator {cid!r} was not registered."
        )
        _emit_json_or_text(res, as_json=as_json, text=msg)
        return 0 if res.get("ok") else 1

    repo_slug = getattr(args, "repo_slug", None) or getattr(args, "slug", None)
    res = fleet_coordinator_status(repo_slug=repo_slug, global_home=global_home)
    lines = [
        f"Fleet Coordinator Mode {res['mode']} ({res['mode_name']}): "
        f"{len(res.get('active_coordinators') or [])} live, "
        f"{len(res.get('stale_coordinators') or [])} stale, "
        f"{len(res.get('conflicts') or [])} conflict(s)"
    ]
    for c in res.get("active_coordinators") or []:
        lines.append(
            f"  - {c.get('coordinator_id')} pid={c.get('pid')} scopes={','.join(c.get('scopes') or [])}"
        )
    for cf in res.get("conflicts") or []:
        lines.append(
            f"  ! {cf['reason_code']}: {cf['coordinator_a']} <-> {cf['coordinator_b']} "
            f"on {','.join(cf['overlapping_scopes'])}"
        )
    _emit_json_or_text(res, as_json=as_json, text="\n".join(lines))
    return 0 if res.get("ok") else 1


def cmd_ambient_route_check(args: argparse.Namespace) -> int:
    """CLI handler for ``cns ambient route-check``."""
    repo = getattr(args, "repo", None) or "."
    target_repo = getattr(args, "target_repo", None)
    target_slug = getattr(args, "target_slug", None)
    stage_hint = getattr(args, "stage", None)
    session_id = getattr(args, "session_id", None)
    global_home = getattr(args, "global_home", None)
    as_json = bool(getattr(args, "json", False) or getattr(args, "as_json", False))
    res = route_pre_action(
        repo,
        target_repo=target_repo,
        target_slug=target_slug,
        stage_hint=stage_hint,
        session_id=session_id,
        global_home=global_home,
    )
    touch_str = "touch_allowed" if res["touch_files_allowed"] else "touch_zero_files"
    text = (
        f"{res['verdict']} ({touch_str}, {res['reason_code']}) "
        f"current={res['current_slug']} target={res['target_slug']}"
    )
    if res.get("coordinator_conflict"):
        text += f" [WARNING: {ERR_DUPLICATE_COORDINATOR_CONFLICT}]"
    _emit_json_or_text(res, as_json=as_json, text=text)
    return 0 if res.get("ok") else 1


__all__ = [
    "CONTROLLER_HUB_FILENAME",
    "DEFAULT_ACTIVE_PORTFOLIO_DAYS",
    "DEFAULT_COORDINATOR_TTL_SECONDS",
    "DEFAULT_LOCK_POLL_SECONDS",
    "DEFAULT_REGISTRY_LOCK_TIMEOUT_SECONDS",
    "DEFAULT_RUNTIME_LOCK_TIMEOUT_SECONDS",
    "ERR_DUPLICATE_COORDINATOR_CONFLICT",
    "ERR_PRIV06_HANDOFF_BLOCKED",
    "ERR_SHARED_RUNTIME_BUSY",
    "ERR_TARGET_REPO_NOT_FOUND",
    "FLEET_OWNERS_FILENAME",
    "LATEST_INSTALLED_VERSION_FILENAME",
    "PORTFOLIO_FILENAME",
    "PRE_ACTION_ROUTE_VERDICTS",
    "SELFORG_GATE_ACTIONS",
    "SELFORG_MODES",
    "SHARED_RUNTIME_LOCK_FILENAME",
    "SharedRuntimeLock",
    "SharedRuntimeLockError",
    "auto_register_repo",
    "check_sibling_runtime_busy",
    "cmd_ambient_route_check",
    "cmd_portfolio_coordinator",
    "cmd_portfolio_forget",
    "cmd_portfolio_presence",
    "collect_portfolio_presence",
    "evaluate_pre_action_route_verdict",
    "evaluate_selforg_coordinator_gate",
    "fleet_coordinator_status",
    "forget_portfolio_repo",
    "is_disposable_temp_repo_path",
    "load_portfolio_entries",
    "peer_board_handoff",
    "read_controller_hub_pointer",
    "read_latest_installed_version",
    "register_fleet_coordinator",
    "resolve_selforg_home",
    "route_pre_action",
    "scan_portfolio_repos",
    "unregister_fleet_coordinator",
]
