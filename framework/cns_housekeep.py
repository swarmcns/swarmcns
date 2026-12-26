"""Opt-In $0 Self-Housekeeping Engine for SwarmCNS (v2.2.1).

Pure Python 3.10+ stdlib + PyYAML + sibling SwarmCNS modules ONLY:
  - Zero network imports, zero third-party dependencies, zero ``shell=True``.
  - Zero ``framework/ -> modules/`` imports and zero nested cross-locks.
  - Strictly non-destructive: NEVER deletes files, cards, epics, or branches.
  - Strictly enforces PRIV-06 private stream/card exclusion when ``exclude_private=True``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import stat
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

def _storage_spi() -> Any:
    """Lazy-load pure-stdlib ``cns_storage`` (+ default ``git_plain`` factory)."""
    try:
        import cns_storage as _cs
        import cns_storage_git as _csg  # noqa: F401
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs  # type: ignore[no-redef]
        from . import cns_storage_git as _csg  # type: ignore[no-redef,F401]
    return _cs


def _leases_spi() -> Any:
    """Lazy-load pure-stdlib ``cns_storage_leases``."""
    try:
        import cns_storage_leases as _csl
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_leases as _csl  # type: ignore[no-redef]
    return _csl


def _resolve_store_and_ref(
    path_or_ref: Path | Any,
    *,
    root: Path,
    store: Any = None,
    for_write: bool = False,
) -> tuple[Any, Any]:
    cs = _storage_spi()
    if isinstance(path_or_ref, cs.ObjRef):
        if store is not None:
            return store, path_or_ref
        reg = cs.StoreRegistry.for_repo(root)
        return reg.provider_for(path_or_ref), path_or_ref
    p = Path(path_or_ref)
    if store is not None:
        caps = store.capabilities()
        mount_id = str(getattr(store, "mount_id", None) or cs.DEFAULT_MOUNT)
        backend_id = caps.backend_id
        store_root = getattr(store, "mount_root", None) or getattr(store, "repo_root", None) or root
        if p.is_absolute():
            try:
                rel_posix = p.resolve().relative_to(Path(store_root).expanduser().resolve()).as_posix()
            except ValueError:
                rel_posix = p.as_posix().lstrip("/")
        else:
            rel_posix = p.as_posix().lstrip("/")
        return store, cs.ObjRef(backend=backend_id, mount=mount_id, logical_key=rel_posix)
    reg = cs.StoreRegistry.for_repo(root)
    ref = reg.to_ref(p, repo_root=root, for_write=for_write)
    return reg.get_provider(ref.mount), ref

try:
    import cns_board
    import cns_config
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import (
        cns_board,
        cns_config,
        cns_privacy,
    )


def _import_sibling(name: str) -> Any:
    if name == "cns_doctor":
        try:
            import cns_doctor as _mod  # type: ignore[import-not-found]
            return _mod
        except ImportError:  # pragma: no cover
            from . import cns_doctor as _mod  # type: ignore[no-redef]
            return _mod
    if name == "cns_gc":
        try:
            import cns_gc as _mod  # type: ignore[import-not-found]
            return _mod
        except ImportError:  # pragma: no cover
            from . import cns_gc as _mod  # type: ignore[no-redef]
            return _mod
    if name == "cns_intake":
        try:
            import cns_intake as _mod  # type: ignore[import-not-found]
            return _mod
        except ImportError:  # pragma: no cover
            from . import cns_intake as _mod  # type: ignore[no-redef]
            return _mod
    if name == "cns_recall":
        try:
            import cns_recall as _mod  # type: ignore[import-not-found]
            return _mod
        except ImportError:  # pragma: no cover
            from . import cns_recall as _mod  # type: ignore[no-redef]
            return _mod
    if name == "streams":
        try:
            import streams as _mod  # type: ignore[import-not-found]
            return _mod
        except ImportError:  # pragma: no cover
            from . import streams as _mod  # type: ignore[no-redef]
            return _mod
    if name == "cns_privacy":
        try:
            import cns_privacy as _mod  # type: ignore[import-not-found]
            return _mod
        except ImportError:  # pragma: no cover
            from . import cns_privacy as _mod  # type: ignore[no-redef]
            return _mod
    if name == "cns_storage":
        try:
            import cns_storage as _mod  # type: ignore[import-not-found]
            return _mod
        except ImportError:  # pragma: no cover
            from . import cns_storage as _mod  # type: ignore[no-redef]
            return _mod
    if name == "epic":
        try:
            import epic as _mod  # type: ignore[import-not-found]
            return _mod
        except ImportError:  # pragma: no cover
            from . import epic as _mod  # type: ignore[no-redef]
            return _mod
    raise ImportError(f"Unsupported sibling module: {name!r}")


HOUSEKEEP_ACTION_TIERS: tuple[str, ...] = (
    "tier1_auto_do",
    "tier2_auto_card",
    "tier3_escalate",
)

HOUSEKEEP_MODES: tuple[str, ...] = (
    "report",
    "auto_do",
    "auto_do_and_card",
)

HOUSEKEEP_TRIGGERS: tuple[str, ...] = (
    "manual",
    "post_checkpoint",
    "post_gc",
    "post_wave",
    "periodic",
)

HOUSEKEEP_AUTO_TRIGGERS: frozenset[str] = frozenset({
    "post_checkpoint",
    "post_gc",
    "post_wave",
    "periodic",
})

HOUSEKEEP_GATE_VERDICTS: tuple[str, ...] = (
    "deny_destructive",
    "deny_kill_switch",
    "deny_board_paused",
    "skip_cooldown",
    "escalate_owner",
    "report_only",
    "execute_auto_do",
    "skip_duplicate",
    "file_deduped_card",
)

MAX_RECENT_RUNS = 50
_CLOSED_CARD_STATUSES: frozenset[str] = frozenset({"done", "moved", "dropped"})
_HK_FINGERPRINT_RE = re.compile(r"\bhk:[a-z0-9_]+:[A-Za-z0-9._:/-]+\b")


class HousekeepError(RuntimeError):
    """Base error for SwarmCNS self-housekeeping operations."""


class HousekeepSecurityError(PermissionError, HousekeepError):
    """Raised when symlink or path-containment safety checks fail."""


# ---------------------------------------------------------------------------
# 1. Pure Finite Decision Gate (576 States — Lean 4 Verified)
# ---------------------------------------------------------------------------


def evaluate_housekeep_action_gate(
    tier: str,
    mode: str,
    apply: bool,
    kill_switch_active: bool,
    board_paused: bool,
    cooldown_active: bool,
    duplicate_open_card: bool,
    is_destructive: bool,
) -> str:
    """Evaluate the 576-state self-housekeeping action gate.

    Finite domain (3 x 3 x 2 x 2 x 2 x 2 x 2 x 2 = 576 states):
      - ``tier`` in ``{"tier1_auto_do", "tier2_auto_card", "tier3_escalate"}``
      - ``mode`` in ``{"report", "auto_do", "auto_do_and_card"}``
      - ``apply``, ``kill_switch_active``, ``board_paused``, ``cooldown_active``,
        ``duplicate_open_card``, ``is_destructive`` in ``{False, True}``
    """
    if tier not in HOUSEKEEP_ACTION_TIERS:
        raise ValueError(f"Unknown housekeeping tier {tier!r}")
    if mode not in HOUSEKEEP_MODES:
        raise ValueError(f"Unknown housekeeping mode {mode!r}")

    if bool(is_destructive):
        return "deny_destructive"
    if bool(kill_switch_active) and bool(apply):
        return "deny_kill_switch"
    if bool(board_paused) and bool(apply):
        return "deny_board_paused"
    if bool(cooldown_active):
        return "skip_cooldown"
    if tier == "tier3_escalate":
        return "escalate_owner"
    if not bool(apply) or mode == "report":
        return "report_only"
    if tier == "tier1_auto_do":
        return "execute_auto_do"
    # tier == "tier2_auto_card"
    if mode != "auto_do_and_card":
        return "report_only"
    if bool(duplicate_open_card):
        return "skip_duplicate"
    return "file_deduped_card"


# ---------------------------------------------------------------------------
# 2. Path Containment, Symlink-Safe State & Dedicated Lock
# ---------------------------------------------------------------------------


def _resolve_repo_root(repo_root: Path | str, *, store: Any = None) -> Path:
    raw = Path(repo_root).expanduser()
    if raw.is_symlink():
        raise HousekeepSecurityError(f"Refusing symlinked repo_root: {raw}")
    root = raw.resolve()
    eff_store = store if store is not None else _storage_spi().StoreRegistry.for_repo(root).get_provider()
    if not eff_store.capabilities().supports_git_history:
        return root
    try:
        return Path(cns_board.resolve_primary_repo_root(root)).resolve()
    except Exception:
        return root


def _local_state_dir(root: Path) -> Path:
    local_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")
    if local_dir.is_symlink():
        raise HousekeepSecurityError(f"Refusing symlinked local state directory: {local_dir}")
    try:
        rel = local_dir.relative_to(root)
    except ValueError as exc:
        raise HousekeepSecurityError(f"Local state directory escapes repo_root: {local_dir}") from exc
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise HousekeepSecurityError(f"Refusing symlinked path component: {cur}")
    if local_dir.exists() and not local_dir.resolve().is_relative_to(root):
        raise HousekeepSecurityError(f"Local state directory resolves outside repo_root: {local_dir}")
    return local_dir


def housekeep_lock_path(repo_root: Path | str) -> Path:
    root = _resolve_repo_root(repo_root)
    return _local_state_dir(root) / "housekeep.lock"


def housekeep_state_path(repo_root: Path | str) -> Path:
    root = _resolve_repo_root(repo_root)
    return _local_state_dir(root) / "housekeep_state.json"


@contextlib.contextmanager
def housekeep_lock(
    repo_root: Path | str,
    *,
    lease_provider: Any = None,
    mount_id: str | None = None,
    _store: Any = None,
) -> Iterator[Path]:
    """Acquire exclusive housekeeping mutex via ``LeaseProvider`` (never nested with other locks)."""
    cs = _storage_spi()
    root = _resolve_repo_root(repo_root, store=_store)
    is_non_posix_lp = (
        lease_provider is not None
        and not bool(getattr(lease_provider.capabilities(), "lock_kind", "os_lockfile") == "os_lockfile")
    )
    local_dir = _local_state_dir(root)
    lock_path = local_dir / "housekeep.lock"
    if not is_non_posix_lp:
        local_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(local_dir, 0o700)
            except OSError:
                pass
        if lock_path.is_symlink():
            raise HousekeepSecurityError(f"Refusing symlinked housekeep.lock: {lock_path}")
        resolved_dir = local_dir.resolve()
        if lock_path.exists():
            if not lock_path.resolve().is_relative_to(resolved_dir):
                raise HousekeepSecurityError(f"housekeep.lock escapes local state directory: {lock_path}")

    eff_mount = mount_id or str(getattr(lease_provider, "mount_id", None) or cs.DEFAULT_MOUNT)
    if lease_provider is not None:
        eff_lp = lease_provider
    else:
        csl = _leases_spi()
        eff_lp = csl.GitPlainLeaseProvider(root, mount_id=eff_mount)
    with eff_lp.acquire_mutex(eff_mount, "guard", key="housekeep", shared=False):
        yield lock_path


def _default_housekeep_state() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "last_run_epoch": None,
        "last_periodic_epoch": None,
        "last_trigger": None,
        "last_repo_sig": None,
        "last_summary": {},
        "recent_runs": [],
    }


def _assert_safe_state_file(root: Path, state_path: Path) -> None:
    if state_path.is_symlink():
        raise HousekeepSecurityError(f"Refusing symlinked housekeep_state.json: {state_path}")
    if state_path.exists():
        if not state_path.is_file():
            raise HousekeepSecurityError(f"Refusing non-regular housekeep_state.json: {state_path}")
        if not state_path.resolve().is_relative_to(root):
            raise HousekeepSecurityError(f"housekeep_state.json resolves outside repo_root: {state_path}")


def _read_housekeep_state_unlocked(
    root: Path,
    *,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any]:
    cs = _storage_spi()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    is_non_posix = not eff_store.capabilities().posix_path_backed
    state = _default_housekeep_state()
    if is_non_posix:
        mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
        ref = cs.ObjRef(
            backend=eff_store.capabilities().backend_id,
            mount=mount_id,
            logical_key=".cns-local/housekeep_state.json",
        )
        try:
            res = eff_store.read(ref, viewer=eff_viewer)
        except cs.ArtifactNotFoundError:
            return state
        readable = cs.unwrap_readable(res)
        try:
            raw = json.loads(readable.as_text())
        except json.JSONDecodeError as exc:
            state["corrupt_state_error"] = str(exc)
            return state
    else:
        local_dir = _local_state_dir(root)
        state_path = local_dir / "housekeep_state.json"
        _assert_safe_state_file(root, state_path)
        if not state_path.exists():
            return state
        eff_store, ref = _resolve_store_and_ref(state_path, root=root, store=store, for_write=False)
        try:
            res = eff_store.read(ref, viewer=eff_viewer)
        except cs.ArtifactNotFoundError:
            return state
        except (OSError, cs.StorageError) as exc:
            if isinstance(exc, (cs.ArtifactLockedError, cs.ArtifactRedactedError)):
                raise
            state["corrupt_state_error"] = str(exc)
            return state
        readable = cs.unwrap_readable(res)
        try:
            raw = json.loads(readable.as_text())
        except json.JSONDecodeError as exc:
            state["corrupt_state_error"] = str(exc)
            return state
    if not isinstance(raw, dict):
        state["corrupt_state_error"] = f"Expected JSON object, got {type(raw).__name__}"
        return state
    for key in ("last_run_epoch", "last_periodic_epoch"):
        val = raw.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            state[key] = float(val)
    if isinstance(raw.get("last_trigger"), str):
        state["last_trigger"] = raw["last_trigger"]
    if isinstance(raw.get("last_repo_sig"), str):
        state["last_repo_sig"] = raw["last_repo_sig"]
    if isinstance(raw.get("last_summary"), dict):
        state["last_summary"] = dict(raw["last_summary"])
    if isinstance(raw.get("recent_runs"), list):
        state["recent_runs"] = [dict(r) for r in raw["recent_runs"] if isinstance(r, dict)][-MAX_RECENT_RUNS:]
    return state


def _write_housekeep_state_unlocked(
    root: Path,
    state: Mapping[str, Any],
    *,
    store: Any = None,
) -> Path:
    cs = _storage_spi()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    is_non_posix = not eff_store.capabilities().posix_path_backed
    payload = {
        "schema_version": 1,
        "last_run_epoch": state.get("last_run_epoch"),
        "last_periodic_epoch": state.get("last_periodic_epoch"),
        "last_trigger": state.get("last_trigger"),
        "last_repo_sig": state.get("last_repo_sig"),
        "last_summary": dict(state.get("last_summary") or {}),
        "recent_runs": list(state.get("recent_runs") or [])[-MAX_RECENT_RUNS:],
    }
    serialized = json.dumps(payload, indent=2, sort_keys=False) + "\n"
    if is_non_posix:
        mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
        ref = cs.ObjRef(
            backend=eff_store.capabilities().backend_id,
            mount=mount_id,
            logical_key=".cns-local/housekeep_state.json",
        )
        eff_store.write_cas(
            ref,
            serialized,
            expected_version=cs.UNCONDITIONAL,
            scope_id=cs.SCOPE_LOCAL_PRIVATE,
            mode=0o600,
        )
        return root / ".cns-local" / "housekeep_state.json"

    local_dir = _local_state_dir(root)
    local_dir.mkdir(parents=True, exist_ok=True)
    state_path = local_dir / "housekeep_state.json"
    _assert_safe_state_file(root, state_path)
    eff_store, ref = _resolve_store_and_ref(state_path, root=root, store=store, for_write=True)
    eff_store.write_cas(
        ref,
        serialized,
        expected_version=cs.UNCONDITIONAL,
        scope_id=cs.SCOPE_LOCAL_PRIVATE,
        mode=0o600,
    )
    return state_path


# ---------------------------------------------------------------------------
# 3. Privacy & Slug Helpers (PRIV-06)
# ---------------------------------------------------------------------------


_SCOPE_CONFLICT = "__cns_scope_conflict__"


def _viewer_can_see_scope(viewer: Any, scope_id: str | None) -> bool:
    """Return False for ``None`` or ``_SCOPE_CONFLICT``; never expose boundary conflicts."""
    if not scope_id or scope_id == _SCOPE_CONFLICT:
        return False
    return bool(viewer.can_see(scope_id))


def _narrow_scope_id(base_scope: str, other_scope: str, cs: Any) -> str:
    """Return the stricter of two canonical scope IDs for intra-doc frontmatter.

    Comparable core tiers tighten monotonically, ``public``/``repo_private``
    tighten up to an isolated scope, and conflicting isolated scopes or invalid
    values within a single document clamp fail-closed to ``local_private``.
    """
    if base_scope == _SCOPE_CONFLICT or other_scope == _SCOPE_CONFLICT:
        return _SCOPE_CONFLICT
    if not cs.is_valid_scope_id(base_scope) or not cs.is_valid_scope_id(other_scope):
        return cs.SCOPE_LOCAL_PRIVATE
    a = str(base_scope)
    b = str(other_scope)
    if a == b:
        return a
    if a == cs.SCOPE_LOCAL_PRIVATE or b == cs.SCOPE_LOCAL_PRIVATE:
        return cs.SCOPE_LOCAL_PRIVATE
    if a in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
        return b
    if b in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
        return a
    return cs.SCOPE_LOCAL_PRIVATE


def _stream_visibility_scope(raw_sv: Any, stream_entry: dict[str, Any], cns_privacy: Any, cs: Any) -> str:
    """Resolve a stream's visibility to a canonical scope ID without collapsing isolated scopes."""
    if cns_privacy._is_isolated_visibility(raw_sv):
        return cs.normalize_scope_id(str(raw_sv).strip().lower())
    try:
        norm_sv = cns_privacy.normalize_visibility_fail_closed(
            raw_sv,
            context=f"stream {str(stream_entry.get('id') or '<unnamed>')!r} visibility",
        )
    except Exception:
        return cs.SCOPE_LOCAL_PRIVATE
    if norm_sv == "local_private":
        return cs.SCOPE_LOCAL_PRIVATE
    if norm_sv == "repo_private":
        return cs.SCOPE_REPO_PRIVATE
    if norm_sv in ("public", ""):
        return cs.SCOPE_PUBLIC
    return str(norm_sv).strip().lower()


def _narrow_boundary_scope_id(base_scope: str, other_scope: str, cs: Any) -> str:
    """Combine scopes across boundary layers (repo/mount/sidecar/stream/epic/card).

    Returns ``_SCOPE_CONFLICT`` when two scopes are invalid or incomparable (e.g.
    ``mount:vault`` vs ``mount:other`` or ``mount:vault`` vs ``local_private``) so
    no viewer sees incomparable boundary conflicts.
    """
    if base_scope == _SCOPE_CONFLICT or other_scope == _SCOPE_CONFLICT:
        return _SCOPE_CONFLICT
    if not cs.is_valid_scope_id(base_scope) or not cs.is_valid_scope_id(other_scope):
        return _SCOPE_CONFLICT
    a = str(base_scope)
    b = str(other_scope)
    if a == b:
        return a
    if a == cs.SCOPE_PUBLIC:
        return b
    if b == cs.SCOPE_PUBLIC:
        return a
    if a == cs.SCOPE_REPO_PRIVATE:
        return b
    if b == cs.SCOPE_REPO_PRIVATE:
        return a
    lattice = getattr(cs, "DEFAULT_SCOPE_LATTICE", None)
    if lattice is not None:
        if lattice.leq(a, b):
            return b
        if lattice.leq(b, a):
            return a
    return _SCOPE_CONFLICT


def _load_scope_and_storage_context(
    root: Path,
) -> tuple[dict[str, str], bool, str, Any, str | None]:
    """Load sidecar scope map, ``storage.default_scope``, and mount registry fail-closed.

    Returns ``(scope_map, ok, error_msg, registry, default_repo_scope)``.
    Any symlink, non-regular file, corrupt JSON/YAML, invalid scope ID, or
    ``StorageError`` sets ``ok=False`` with a descriptive ``error_msg``.
    """
    cs = _storage_spi()
    try:
        import cns_storage_git as _cs_git  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from . import cns_storage_git as _cs_git  # type: ignore[no-redef]

    repo_res = Path(root).expanduser().resolve()
    max_bytes = int(getattr(cs, "DEFAULT_MAX_ARTIFACT_BYTES", 8 * 1024 * 1024))
    merged: dict[str, str] = {}

    for dname in (".eos-local", ".cns-local"):
        d_cand = repo_res / dname
        try:
            dst = os.lstat(d_cand)
        except FileNotFoundError:
            continue
        except OSError as exc:
            return {}, False, f"Cannot stat {dname}: {exc}", None, None
        if stat.S_ISLNK(dst.st_mode) or not stat.S_ISDIR(dst.st_mode):
            return {}, False, f"{dname} must be a non-symlink directory", None, None
        sc_cand = d_cand / "storage_scopes_default.json"
        try:
            st = os.lstat(sc_cand)
        except FileNotFoundError:
            continue
        except OSError as exc:
            return {}, False, f"Cannot stat {dname}/storage_scopes_default.json: {exc}", None, None
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return (
                {},
                False,
                f"{dname}/storage_scopes_default.json must be a regular non-symlink file",
                None,
                None,
            )
        try:
            raw_bytes, _st_r = _cs_git._read_regular_nofollow(
                sc_cand,
                max_bytes=max_bytes,
                ref_uri=f"cns://git_plain/{cs.DEFAULT_MOUNT}/{dname}/storage_scopes_default.json",
            )
            decoded = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            return {}, False, f"Corrupt {dname}/storage_scopes_default.json: {exc}", None, None
        if not isinstance(decoded, dict):
            return {}, False, f"{dname}/storage_scopes_default.json must be a JSON object", None, None
        if (
            "scopes" in decoded
            and isinstance(decoded.get("scopes"), dict)
            and set(decoded.keys()) <= {"version", "scopes"}
        ):
            raw_map = dict(decoded["scopes"])
        else:
            raw_map = decoded
        for k, v in raw_map.items():
            if not isinstance(k, str) or not k.strip() or "\x00" in k:
                return (
                    {},
                    False,
                    f"Invalid entry in {dname}/storage_scopes_default.json",
                    None,
                    None,
                )
            if not isinstance(v, str) or not v.strip():
                return (
                    {},
                    False,
                    f"Invalid entry in {dname}/storage_scopes_default.json",
                    None,
                    None,
                )
            clean_k = k.replace("\\", "/").strip("/")
            clean_v = v.strip().lower()
            if (
                not clean_k
                or any(seg in ("", ".", "..") for seg in clean_k.split("/"))
                or not cs.is_valid_scope_id(clean_v)
            ):
                return (
                    {},
                    False,
                    f"Invalid entry in {dname}/storage_scopes_default.json",
                    None,
                    None,
                )
            norm_v = cs.normalize_scope_id(clean_v)
            prev = merged.get(clean_k)
            merged[clean_k] = (
                _narrow_boundary_scope_id(prev, norm_v, cs) if prev is not None else norm_v
            )

    cfg_candidates = (
        "cns/cns_repo_config.yaml",
        "eos/cns_repo_config.yaml",
        "eos/eos_repo_config.yaml",
        "framework/cns_repo_config.yaml",
        "framework/eos_repo_config.yaml",
        "cns_repo_config.yaml",
    )
    parsed_cfg: dict[str, Any] | None = None
    default_repo_scope: str | None = None
    default_backend_name = ""
    has_storage_section = False
    for rel in cfg_candidates:
        cand = repo_res / rel
        if cand.is_symlink():
            return {}, False, f"Storage config {rel} must not be a symlink", None, None
        try:
            if not cand.is_file():
                continue
            raw_bytes, _st_cfg = _cs_git._read_regular_nofollow(
                cand,
                max_bytes=max_bytes,
                ref_uri=f"cns://git_plain/{cs.DEFAULT_MOUNT}/{rel}",
            )
            raw_text = raw_bytes.decode("utf-8")
        except Exception as exc:
            return {}, False, f"Unreadable repo config {rel}: {exc}", None, None
        if re.search(r"^(?:storage|extensions)\s*:", raw_text, re.MULTILINE):
            has_storage_section = True
            try:
                loaded = cns_config.yaml_safe_load(raw_text)
            except Exception as exc:
                return {}, False, f"Corrupt storage YAML in {rel}: {exc}", None, None
            if not isinstance(loaded, dict):
                return {}, False, f"Repo config {rel} must be a YAML mapping", None, None
            st_cfg = loaded.get("storage")
            if st_cfg is not None and not isinstance(st_cfg, dict):
                return {}, False, f"storage section in {rel} must be a mapping", None, None
            if isinstance(st_cfg, dict):
                default_backend_name = str(
                    st_cfg.get("default_backend") or st_cfg.get("backend") or ""
                ).strip()
                raw_def_sc = st_cfg.get("default_scope")
                if raw_def_sc is not None:
                    if not isinstance(raw_def_sc, str):
                        return {}, False, f"storage.default_scope in {rel} must be a string", None, None
                    clean_def_sc = raw_def_sc.strip()
                    if clean_def_sc:
                        if not cs.is_valid_scope_id(clean_def_sc):
                            return (
                                {},
                                False,
                                f"Invalid storage.default_scope {clean_def_sc!r} in {rel}",
                                None,
                                None,
                            )
                        if clean_def_sc != cs.SCOPE_PUBLIC:
                            default_repo_scope = clean_def_sc
                m_cfg = st_cfg.get("mounts")
                if m_cfg is not None:
                    if not isinstance(m_cfg, (dict, list)):
                        return {}, False, f"storage.mounts in {rel} must be a dict or list", None, None
                    if isinstance(m_cfg, dict) and not all(isinstance(v, dict) for v in m_cfg.values()):
                        return {}, False, f"storage.mounts entries in {rel} must be mappings", None, None
                    if isinstance(m_cfg, list) and not all(isinstance(v, dict) for v in m_cfg):
                        return {}, False, f"storage.mounts entries in {rel} must be mappings", None, None
            parsed_cfg = loaded
        break

    live_reg: Any = None
    try:
        default_prov_override: Any = None
        if default_repo_scope and (
            not default_backend_name or default_backend_name == cs.DEFAULT_BACKEND
        ):
            default_prov_override = _cs_git.GitPlainStore(
                repo_res,
                mount_id=cs.DEFAULT_MOUNT,
                default_scope=default_repo_scope,
            )
        live_reg = cs.StoreRegistry.for_repo(
            repo_res,
            default_provider=default_prov_override,
            config=parsed_cfg,
        )
    except Exception as exc:
        if has_storage_section:
            return {}, False, f"Invalid storage configuration: {exc}", None, default_repo_scope
        return merged, False, f"Storage registry error: {exc}", None, default_repo_scope

    return merged, True, "", live_reg, default_repo_scope


def _load_local_scope_map(root: Path) -> dict[str, str]:
    """Load the ``git_plain`` scope sidecar map once per housekeeping scan."""
    scope_map, ok, _err, _reg, _def_sc = _load_scope_and_storage_context(root)
    return scope_map if ok else {}


def _mount_default_scope_for_path(
    registry: Any,
    target_path: Path,
    default_repo_scope: str | None,
    cs: Any,
) -> str | None:
    """Return effective repo/POSIX-mount ``default_scope`` covering ``target_path`` (or ``_SCOPE_CONFLICT``)."""
    matched_scopes: list[str] = []
    if default_repo_scope and default_repo_scope != cs.SCOPE_PUBLIC:
        matched_scopes.append(default_repo_scope)
    if registry is not None:
        try:
            target_res = target_path.expanduser().resolve()
            mount_ids = list(registry.list_mounts())
        except Exception:
            return _SCOPE_CONFLICT
        candidates: list[tuple[int, str, str]] = []
        default_mount_scope: str | None = None
        for mid in mount_ids:
            try:
                m_reg = registry.get_mount(mid)
                caps = m_reg.provider.capabilities()
            except Exception:
                continue
            if not getattr(caps, "posix_path_backed", False) or m_reg.root_path is None:
                continue
            try:
                m_root_res = m_reg.root_path.expanduser().resolve()
            except OSError:
                continue
            matched = False
            for anchor in (m_reg.root_path.expanduser(), m_root_res):
                try:
                    target_res.relative_to(anchor)
                    matched = True
                    break
                except ValueError:
                    continue
            if not matched:
                continue
            if mid == cs.DEFAULT_MOUNT:
                prov_sc = getattr(m_reg.provider, "_default_scope", None) or getattr(
                    m_reg.provider, "default_scope", None
                )
                if prov_sc:
                    default_mount_scope = str(prov_sc).strip()
                elif getattr(caps, "backend_id", None) != cs.DEFAULT_BACKEND:
                    default_mount_scope = str(m_reg.default_scope).strip()
                else:
                    default_mount_scope = cs.SCOPE_PUBLIC
                continue
            m_sc = str(m_reg.default_scope).strip()
            candidates.append((-len(m_root_res.parts), mid, m_sc))
        if default_mount_scope and default_mount_scope != cs.SCOPE_PUBLIC:
            matched_scopes.append(default_mount_scope)
        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]))
            top_depth = candidates[0][0]
            for depth, _mid, m_sc in candidates:
                if depth == top_depth:
                    matched_scopes.append(m_sc)
                else:
                    break
    if not matched_scopes:
        return None
    eff = matched_scopes[0]
    if not cs.is_valid_scope_id(eff):
        return _SCOPE_CONFLICT
    for sc in matched_scopes[1:]:
        eff = _narrow_boundary_scope_id(eff, sc, cs)
    return eff


def _sidecar_scope_for_epic_rel(
    ep_rel: str,
    scope_map: Mapping[str, str],
    cs: Any,
    *,
    ep_meta_dir_name: str | None = None,
) -> str | None:
    """Return boundary-narrowed sidecar scope matching an epic dir, ``EPIC.md``, or ancestors."""
    if not scope_map:
        return None
    clean_rel = str(ep_rel or "").replace("\\", "/").strip("/")
    cands: list[str] = []
    if not clean_rel or clean_rel == ".":
        cands.extend(["_cns/EPIC.md", "_eos/EPIC.md", "EPIC.md"])
        if ep_meta_dir_name:
            cands.append(f"{ep_meta_dir_name}/EPIC.md")
    else:
        cands.extend(
            [
                f"{clean_rel}/_cns/EPIC.md",
                f"{clean_rel}/_eos/EPIC.md",
                f"{clean_rel}/EPIC.md",
                clean_rel,
            ]
        )
        if ep_meta_dir_name:
            cands.append(f"{clean_rel}/{ep_meta_dir_name}/EPIC.md")
        parts = clean_rel.split("/")
        for idx in range(len(parts) - 1, 0, -1):
            anc_rel = "/".join(parts[:idx])
            if anc_rel:
                cands.extend(
                    [
                        f"{anc_rel}/_cns/EPIC.md",
                        f"{anc_rel}/_eos/EPIC.md",
                        f"{anc_rel}/EPIC.md",
                        anc_rel,
                    ]
                )
    eff: str | None = None
    seen: set[str] = set()
    for key in cands:
        norm_k = key.replace("\\", "/").strip("/")
        if not norm_k or norm_k in seen:
            continue
        seen.add(norm_k)
        sc = scope_map.get(norm_k)
        if sc:
            eff = sc if eff is None else _narrow_boundary_scope_id(eff, sc, cs)
    return eff


def _sidecar_scope_for_rel(
    rel_path: str,
    scope_map: Mapping[str, str],
    cs: Any,
) -> str | None:
    """Return boundary-narrowed sidecar scope matching a file path or any enclosing ancestor."""
    if not scope_map or not rel_path:
        return None
    clean_rel = str(rel_path).replace("\\", "/").strip("/")
    if not clean_rel:
        return None
    eff: str | None = scope_map.get(clean_rel)
    parts = clean_rel.split("/")
    for idx in range(len(parts) - 1, 0, -1):
        anc_rel = "/".join(parts[:idx])
        if not anc_rel:
            continue
        ep_meta = parts[idx] if parts[idx] in ("_cns", "_eos") else None
        anc_sc = _sidecar_scope_for_epic_rel(
            anc_rel, scope_map, cs, ep_meta_dir_name=ep_meta
        )
        if anc_sc:
            eff = anc_sc if eff is None else _narrow_boundary_scope_id(eff, anc_sc, cs)
    for marker in ("_cns", "_eos"):
        if marker in parts:
            if parts.index(marker) == 0:
                root_sc = _sidecar_scope_for_epic_rel("", scope_map, cs, ep_meta_dir_name=marker)
                if root_sc:
                    eff = root_sc if eff is None else _narrow_boundary_scope_id(eff, root_sc, cs)
            break
    return eff


def _scope_from_frontmatter(meta: Any, cs: Any) -> str:
    """Derive canonical ScopeId from EPIC.md or card frontmatter without widening."""
    if not isinstance(meta, Mapping):
        return cs.SCOPE_PUBLIC
    try:
        import cns_storage_git as _cs_git  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from . import cns_storage_git as _cs_git  # type: ignore[no-redef]

    raw_vis_val = meta.get("visibility")
    raw_vis = "private" if raw_vis_val is True else str(raw_vis_val or "").strip().lower()
    priv_raw = meta.get("private")
    is_priv_raw = meta.get("is_private")
    local_priv_raw = meta.get("local_private")
    explicit_priv = (
        priv_raw is True
        or (isinstance(priv_raw, str) and priv_raw.strip().lower() in ("true", "yes", "1"))
        or is_priv_raw is True
        or (isinstance(is_priv_raw, str) and is_priv_raw.strip().lower() in ("true", "yes", "1"))
        or local_priv_raw is True
        or (isinstance(local_priv_raw, str) and local_priv_raw.strip().lower() in ("true", "yes", "1"))
        or raw_vis in ("private", "local_private", "internal", "founder_private")
    )
    scope = cs.SCOPE_PUBLIC
    raw_sc = str(meta.get("scope_id") or "").strip()
    if raw_sc:
        norm_sc = _SCOPE_CONFLICT if raw_sc == _SCOPE_CONFLICT else raw_sc.lower()
        scope = _cs_git._clamp_boundary_scope(scope, norm_sc)
    if raw_vis in ("repo_private", "tracked"):
        scope = _cs_git._clamp_boundary_scope(scope, cs.SCOPE_REPO_PRIVATE)
    elif raw_vis in ("private", "local_private", "internal", "founder_private"):
        scope = _cs_git._clamp_boundary_scope(scope, cs.SCOPE_LOCAL_PRIVATE)
    elif raw_vis and raw_vis != "public":
        if raw_vis == _SCOPE_CONFLICT:
            scope = _SCOPE_CONFLICT
        elif cs.is_valid_scope_id(raw_vis):
            scope = _cs_git._clamp_boundary_scope(scope, raw_vis)
        else:
            scope = _cs_git._clamp_boundary_scope(scope, cs.SCOPE_LOCAL_PRIVATE)
    if explicit_priv:
        scope = _cs_git._clamp_boundary_scope(scope, cs.SCOPE_LOCAL_PRIVATE)
    return scope


def _read_epic_frontmatter(ep_dir: Path) -> dict[str, Any]:
    """Read ``EPIC.md`` frontmatter without following symlinks; returns ``{}`` if absent or unreadable."""
    for meta_name in ("_cns", "_eos"):
        cand_dir = ep_dir / meta_name
        if cand_dir.is_symlink():
            return {}
        cand = cand_dir / "EPIC.md"
        if cand.is_symlink():
            return {}
        if cand.is_file():
            fm, _ = cns_privacy._split_card_front_matter(cand)
            return fm if isinstance(fm, dict) else {}
    return {}


def _epic_aliases(ep_dir: Path, ep_fm: Mapping[str, Any] | None = None) -> list[str]:
    """Return canonical epic lookup aliases (folder name, display name, and frontmatter IDs)."""
    aliases: list[str] = []

    def _add(val: Any) -> None:
        s = str(val or "").strip()
        if s and s not in aliases:
            aliases.append(s)

    _add(ep_dir.name)
    try:
        _add(cns_config.epic_display_name(ep_dir))
    except Exception:
        pass
    if isinstance(ep_fm, Mapping):
        _add(ep_fm.get("id"))
        _add(ep_fm.get("epic_id"))
    return aliases


def _resolve_epic_scope_id(
    root: Path,
    ep_dir: Path,
    *,
    policy: dict[str, Any] | None = None,
    configured_streams: list[dict[str, Any]] | None = None,
    scope_map: dict[str, str] | None = None,
    registry: Any = None,
    default_repo_scope: str | None = None,
    _load_context: bool = True,
) -> str:
    """Resolve canonical ScopeId for an epic across repo/mount floors, stream, EPIC.md, policy, and sidecars."""
    cs = _storage_spi()
    eff_scope_map = scope_map
    eff_registry = registry
    eff_default_repo_scope = default_repo_scope
    if _load_context and (
        eff_scope_map is None or (eff_registry is None and eff_default_repo_scope is None)
    ):
        loaded_map, ok, _err, loaded_reg, loaded_def_sc = _load_scope_and_storage_context(root)
        if not ok:
            return _SCOPE_CONFLICT
        if eff_scope_map is None:
            eff_scope_map = loaded_map
        if eff_registry is None:
            eff_registry = loaded_reg
        if eff_default_repo_scope is None:
            eff_default_repo_scope = loaded_def_sc

    ep_scope = cs.SCOPE_PUBLIC
    mount_floor = _mount_default_scope_for_path(eff_registry, ep_dir, eff_default_repo_scope, cs)
    if mount_floor:
        ep_scope = _narrow_boundary_scope_id(ep_scope, mount_floor, cs)

    try:
        rr_res = root.resolve()
        ep_res = ep_dir.resolve()
        for local_name in (".cns-local", ".eos-local"):
            res_local = (rr_res / local_name).resolve()
            if ep_res == res_local or ep_res.is_relative_to(res_local):
                ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
                break
        ep_rel = ep_res.relative_to(rr_res).as_posix()
    except (OSError, ValueError):
        ep_rel = ""
        ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)

    try:
        streams_list = (
            configured_streams
            if configured_streams is not None
            else cns_privacy._load_all_configured_streams(root)
        )
        owning = cns_privacy._resolve_stream_for_epic(ep_dir.resolve(), root.resolve(), streams_list)
    except Exception:
        ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
        owning = None
    if owning is not None:
        if (
            cns_privacy._has_explicit_local_private_flag(owning)
            or str(owning.get("kind") or "").strip().lower() == "triage_inbox"
        ):
            ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
        raw_st_sc = str(owning.get("scope_id") or "").strip()
        if raw_st_sc:
            st_sc_norm = _SCOPE_CONFLICT if raw_st_sc == _SCOPE_CONFLICT else raw_st_sc.lower()
            ep_scope = _narrow_boundary_scope_id(ep_scope, st_sc_norm, cs)
        raw_sv = owning.get("_normalized_visibility") or owning.get("visibility")
        if raw_sv is not None:
            norm_sv = _stream_visibility_scope(raw_sv, owning, cns_privacy, cs)
            if norm_sv != cs.SCOPE_PUBLIC:
                ep_scope = _narrow_boundary_scope_id(ep_scope, norm_sv, cs)

    try:
        if cns_privacy.is_epic_in_private_stream(root, ep_dir, policy=policy, configured_streams=configured_streams):
            ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
    except Exception:
        ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)

    ep_md: Path | None = None
    ep_meta_name: str | None = None
    ep_fm: dict[str, Any] | None = None
    for meta_name in ("_cns", "_eos"):
        cand_dir = ep_dir / meta_name
        if cand_dir.is_symlink():
            ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
            break
        cand = cand_dir / "EPIC.md"
        if cand.is_symlink():
            ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
            break
        if cand.is_file():
            ep_md = cand
            ep_meta_name = meta_name
            break
    if ep_md is not None:
        try:
            ep_fm, _ = cns_privacy._split_card_front_matter(ep_md)
        except Exception:
            ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
        else:
            ep_scope = _narrow_boundary_scope_id(ep_scope, _scope_from_frontmatter(ep_fm, cs), cs)

    if eff_scope_map:
        sc_ep = _sidecar_scope_for_epic_rel(
            ep_rel, eff_scope_map, cs, ep_meta_dir_name=ep_meta_name
        )
        if sc_ep:
            ep_scope = _narrow_boundary_scope_id(ep_scope, sc_ep, cs)
        if ep_md is not None:
            try:
                rel_md = ep_md.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                rel_md = ""
            if rel_md:
                sc_md = _sidecar_scope_for_rel(rel_md, eff_scope_map, cs)
                if sc_md:
                    ep_scope = _narrow_boundary_scope_id(ep_scope, sc_md, cs)

    if ep_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE) and ep_fm:
        try:
            if cns_privacy.card_has_local_private_policy(
                ep_fm,
                root,
                epic_root=ep_dir,
                policy=policy,
            ):
                ep_scope = cs.SCOPE_LOCAL_PRIVATE
        except Exception:
            ep_scope = cs.SCOPE_LOCAL_PRIVATE

    try:
        if cns_privacy.is_epic_meta_private(ep_dir):
            ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
    except Exception:
        ep_scope = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
    return ep_scope


def _collect_scope_visibility_index(root: Path, eff_viewer: Any) -> dict[str, Any]:
    """Collect out-of-scope epics, streams, and cards (including sidecar & mount floors) for ``eff_viewer``."""
    cs = _storage_spi()
    cns_gc = _import_sibling("cns_gc")
    epic_mod = _import_sibling("epic")
    oos_ids: set[str] = set()
    oos_rels: list[str] = []
    oos_card_uids: set[str] = set()
    oos_cards_by_epic: dict[str, set[str]] = {}
    epic_scopes: dict[str, str] = {}
    card_scopes: dict[str, str] = {}
    scope_map, scope_ok, scope_err, registry, default_repo_scope = _load_scope_and_storage_context(root)
    rr_res = root.resolve()

    def _add_rel(rel_p: str) -> None:
        norm = str(rel_p or "").replace("\\", "/").strip("/")
        if norm and norm not in oos_rels:
            oos_rels.append(norm)

    if not scope_ok:
        try:
            for ep_dir in cns_gc._discover_epic_dirs(root, include_private=True):
                try:
                    ep_fm = _read_epic_frontmatter(ep_dir)
                except Exception:
                    ep_fm = {}
                ep_aliases = _epic_aliases(ep_dir, ep_fm)
                try:
                    ep_rel = ep_dir.resolve().relative_to(rr_res).as_posix()
                except ValueError:
                    ep_rel = ""
                for alias in ep_aliases:
                    epic_scopes[alias] = _SCOPE_CONFLICT
                if ep_rel:
                    epic_scopes[ep_rel] = _SCOPE_CONFLICT
                    _add_rel(ep_rel)
                oos_ids.update(ep_aliases)
        except Exception:
            pass
        return {
            "scope_config_ok": False,
            "scope_config_error": scope_err,
            "epic_scopes": epic_scopes,
            "card_scopes": card_scopes,
            "out_of_scope_ids": oos_ids,
            "out_of_scope_rels": oos_rels,
            "out_of_scope_card_uids": oos_card_uids,
            "out_of_scope_cards_by_epic": oos_cards_by_epic,
        }

    try:
        policy = cns_privacy.load_privacy_policy(root)
        configured_streams = cns_privacy._load_all_configured_streams(root)
        for st in configured_streams:
            if not isinstance(st, dict):
                continue
            st_scope = cs.SCOPE_PUBLIC
            if (
                cns_privacy._has_explicit_local_private_flag(st)
                or str(st.get("kind") or "").strip().lower() == "triage_inbox"
            ):
                st_scope = cs.SCOPE_LOCAL_PRIVATE
            raw_sc = str(st.get("scope_id") or "").strip()
            if raw_sc:
                st_sc_norm = _SCOPE_CONFLICT if raw_sc == _SCOPE_CONFLICT else raw_sc.lower()
                st_scope = _narrow_boundary_scope_id(st_scope, st_sc_norm, cs)
            raw_sv = st.get("_normalized_visibility") or st.get("visibility")
            if raw_sv is not None:
                norm_sv = _stream_visibility_scope(raw_sv, st, cns_privacy, cs)
                if norm_sv != cs.SCOPE_PUBLIC:
                    st_scope = _narrow_boundary_scope_id(st_scope, norm_sv, cs)
            if not _viewer_can_see_scope(eff_viewer, st_scope):
                sid = str(st.get("id") or "").strip()
                if sid:
                    oos_ids.add(sid)
                for rel_p in cns_privacy._stream_paths(st, root):
                    _add_rel(rel_p)

        for ep_dir in cns_gc._discover_epic_dirs(root, include_private=True):
            try:
                ep_fm = _read_epic_frontmatter(ep_dir)
            except Exception:
                ep_fm = {}
            ep_aliases = _epic_aliases(ep_dir, ep_fm)
            try:
                ep_rel = ep_dir.resolve().relative_to(rr_res).as_posix()
            except ValueError:
                ep_rel = ""
            ep_scope = _resolve_epic_scope_id(
                root,
                ep_dir,
                policy=policy,
                configured_streams=configured_streams,
                scope_map=scope_map,
                registry=registry,
                default_repo_scope=default_repo_scope,
                _load_context=False,
            )
            for alias in ep_aliases:
                epic_scopes[alias] = (
                    _narrow_boundary_scope_id(epic_scopes[alias], ep_scope, cs)
                    if alias in epic_scopes
                    else ep_scope
                )
            if ep_rel:
                epic_scopes[ep_rel] = (
                    _narrow_boundary_scope_id(epic_scopes[ep_rel], ep_scope, cs)
                    if ep_rel in epic_scopes
                    else ep_scope
                )
            if not _viewer_can_see_scope(eff_viewer, ep_scope):
                oos_ids.update(ep_aliases)
                if ep_rel:
                    _add_rel(ep_rel)

            work_dir = None
            for m in ("_cns", "_eos"):
                cand = ep_dir / m / "work"
                if cand.is_dir() and not cand.is_symlink():
                    work_dir = cand
                    break
            if work_dir is None:
                continue
            for cf in sorted(work_dir.glob("*.md")):
                if cf.is_symlink():
                    cid = cf.stem
                    try:
                        cf_rel = cf.relative_to(root).as_posix()
                    except ValueError:
                        cf_rel = ""
                    sym_sc = _narrow_boundary_scope_id(ep_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
                    for alias in ep_aliases:
                        uid = f"{alias}/{cid}"
                        card_scopes[uid] = (
                            _narrow_boundary_scope_id(card_scopes[uid], sym_sc, cs)
                            if uid in card_scopes
                            else sym_sc
                        )
                        if not _viewer_can_see_scope(eff_viewer, card_scopes[uid]):
                            oos_card_uids.add(uid)
                            oos_cards_by_epic.setdefault(alias, set()).add(cid)
                    if not _viewer_can_see_scope(eff_viewer, sym_sc) and cf_rel:
                        _add_rel(cf_rel)
                    continue
                if not cf.is_file():
                    continue
                cid = cf.stem
                try:
                    cf_rel = cf.resolve().relative_to(rr_res).as_posix()
                except ValueError:
                    cf_rel = ""
                c_scope = ep_scope
                cf_mount_floor = _mount_default_scope_for_path(
                    registry, cf, default_repo_scope, cs
                )
                if cf_mount_floor:
                    c_scope = _narrow_boundary_scope_id(c_scope, cf_mount_floor, cs)
                if cf_rel and scope_map:
                    sc_cf = _sidecar_scope_for_rel(cf_rel, scope_map, cs)
                    if sc_cf:
                        c_scope = _narrow_boundary_scope_id(c_scope, sc_cf, cs)
                raw_meta: dict[str, Any] | None = None
                try:
                    parsed_fm, _ = cns_privacy._split_card_front_matter(cf)
                    raw_meta = parsed_fm if isinstance(parsed_fm, dict) else {}
                except Exception:
                    raw_meta = None
                try:
                    parsed = epic_mod.parse_card(cf)
                    parsed_err = getattr(parsed, "error", None)
                    parsed_scope = getattr(parsed, "scope_id", None)
                    if not parsed_err:
                        cid = str(getattr(parsed, "id", "") or cf.stem).strip() or cf.stem
                        meta = getattr(parsed, "meta", None) or raw_meta or {}
                        tags = parsed.lst("tags") if hasattr(parsed, "lst") else None
                    elif isinstance(raw_meta, dict) and raw_meta:
                        cid = str(raw_meta.get("id") or getattr(parsed, "id", "") or cf.stem).strip() or cf.stem
                        meta = raw_meta
                        tags = None
                    else:
                        cid = str(getattr(parsed, "id", "") or cf.stem).strip() or cf.stem
                        meta = {}
                        tags = None
                        c_scope = _narrow_boundary_scope_id(c_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
                    doc_scope = _scope_from_frontmatter(meta, cs) if meta else cs.SCOPE_PUBLIC
                    if not parsed_err and meta and doc_scope == cs.SCOPE_LOCAL_PRIVATE:
                        c_scope = _narrow_boundary_scope_id(c_scope, doc_scope, cs)
                    else:
                        if isinstance(parsed_scope, str) and parsed_scope.strip():
                            ps_raw = parsed_scope.strip()
                            ps_norm = _SCOPE_CONFLICT if ps_raw == _SCOPE_CONFLICT else ps_raw.lower()
                            c_scope = _narrow_boundary_scope_id(c_scope, ps_norm, cs)
                        if meta:
                            c_scope = _narrow_boundary_scope_id(c_scope, doc_scope, cs)
                    if meta:
                        stream_id = str(meta.get("stream") or "").strip() or None
                        if c_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE) and cns_privacy.card_has_local_private_policy(
                            meta,
                            root,
                            epic_root=ep_dir,
                            stream_id=stream_id,
                            tags=tags,
                            policy=policy,
                        ):
                            c_scope = cs.SCOPE_LOCAL_PRIVATE
                    if parsed_err and c_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                        # Locked or unreadable cards without an explicit isolated scope fail closed.
                        c_scope = cs.SCOPE_LOCAL_PRIVATE
                except Exception:
                    c_scope = _narrow_boundary_scope_id(c_scope, cs.SCOPE_LOCAL_PRIVATE, cs)
                for alias in ep_aliases:
                    uid = f"{alias}/{cid}"
                    card_scopes[uid] = (
                        _narrow_boundary_scope_id(card_scopes[uid], c_scope, cs)
                        if uid in card_scopes
                        else c_scope
                    )
                    if not _viewer_can_see_scope(eff_viewer, card_scopes[uid]):
                        oos_card_uids.add(uid)
                        oos_cards_by_epic.setdefault(alias, set()).add(cid)
                if not _viewer_can_see_scope(eff_viewer, c_scope) and cf_rel:
                    _add_rel(cf_rel)
    except Exception as exc:
        return {
            "scope_config_ok": False,
            "scope_config_error": f"Scope visibility scan failed: {exc}",
            "epic_scopes": epic_scopes,
            "card_scopes": card_scopes,
            "out_of_scope_ids": oos_ids,
            "out_of_scope_rels": oos_rels,
            "out_of_scope_card_uids": oos_card_uids,
            "out_of_scope_cards_by_epic": oos_cards_by_epic,
        }

    return {
        "scope_config_ok": True,
        "scope_config_error": "",
        "epic_scopes": epic_scopes,
        "card_scopes": card_scopes,
        "out_of_scope_ids": oos_ids,
        "out_of_scope_rels": oos_rels,
        "out_of_scope_card_uids": oos_card_uids,
        "out_of_scope_cards_by_epic": oos_cards_by_epic,
    }


def _collect_private_scope(root: Path) -> tuple[set[str], list[str]]:
    cs = _storage_spi()
    cns_gc = _import_sibling("cns_gc")
    priv_ids: set[str] = set()
    priv_rels: list[str] = []
    scope_map, scope_ok, _err, registry, default_repo_scope = _load_scope_and_storage_context(root)
    rr_res = root.resolve()
    try:
        policy = cns_privacy.load_privacy_policy(root)
        configured_streams = cns_privacy._load_all_configured_streams(root)
        for st in configured_streams:
            if not isinstance(st, dict):
                continue
            is_priv = (
                cns_privacy._has_explicit_local_private_flag(st)
                or str(st.get("kind") or "").strip().lower() == "triage_inbox"
            )
            if not is_priv:
                raw_sv = st.get("_normalized_visibility") or st.get("visibility")
                if raw_sv is not None:
                    norm_sv = _stream_visibility_scope(raw_sv, st, cns_privacy, cs)
                    if norm_sv == cs.SCOPE_LOCAL_PRIVATE:
                        is_priv = True
            if not is_priv:
                continue
            sid = str(st.get("id") or "").strip()
            if sid:
                priv_ids.add(sid)
            for rel_p in cns_privacy._stream_paths(st, root):
                norm = rel_p.replace("\\", "/").strip("/")
                if norm:
                    priv_rels.append(norm)
        for ep_dir in cns_gc._discover_epic_dirs(root, include_private=True):
            try:
                ep_fm = _read_epic_frontmatter(ep_dir)
            except Exception:
                ep_fm = {}
            if not scope_ok:
                is_ep_priv = True
            else:
                ep_scope = _resolve_epic_scope_id(
                    root,
                    ep_dir,
                    policy=policy,
                    configured_streams=configured_streams,
                    scope_map=scope_map,
                    registry=registry,
                    default_repo_scope=default_repo_scope,
                    _load_context=False,
                )
                is_ep_priv = ep_scope in (cs.SCOPE_LOCAL_PRIVATE, _SCOPE_CONFLICT)
            if is_ep_priv:
                priv_ids.update(_epic_aliases(ep_dir, ep_fm))
                try:
                    priv_rels.append(ep_dir.resolve().relative_to(rr_res).as_posix())
                except ValueError:
                    pass
    except Exception:
        pass
    return priv_ids, priv_rels


def _collect_private_card_scope(root: Path) -> tuple[set[str], dict[str, set[str]]]:
    """Return ``(private_card_uids, private_card_ids_by_epic)`` for card-level privacy filtering (PRIV-06)."""
    cs = _storage_spi()
    cns_gc = _import_sibling("cns_gc")
    cns_privacy = _import_sibling("cns_privacy")
    epic_mod = _import_sibling("epic")
    priv_uids: set[str] = set()
    priv_by_epic: dict[str, set[str]] = {}
    scope_map, scope_ok, _err, registry, default_repo_scope = _load_scope_and_storage_context(root)
    rr_res = root.resolve()
    try:
        policy = cns_privacy.load_privacy_policy(root)
        configured_streams = cns_privacy._load_all_configured_streams(root)
        for ep_dir in cns_gc._discover_epic_dirs(root, include_private=True):
            try:
                ep_fm = _read_epic_frontmatter(ep_dir)
            except Exception:
                ep_fm = {}
            ep_aliases = _epic_aliases(ep_dir, ep_fm)
            ep_scope = (
                _SCOPE_CONFLICT
                if not scope_ok
                else _resolve_epic_scope_id(
                    root,
                    ep_dir,
                    policy=policy,
                    configured_streams=configured_streams,
                    scope_map=scope_map,
                    registry=registry,
                    default_repo_scope=default_repo_scope,
                    _load_context=False,
                )
            )
            meta_dir = None
            for m in ("_cns", "_eos"):
                cand = ep_dir / m / "work"
                if cand.is_dir() and not cand.is_symlink():
                    meta_dir = cand
                    break
            if meta_dir is None:
                continue
            for cf in sorted(meta_dir.glob("*.md")):
                if cf.is_symlink() or not scope_ok:
                    cid = cf.stem
                    for alias in ep_aliases:
                        priv_uids.add(f"{alias}/{cid}")
                        priv_by_epic.setdefault(alias, set()).add(cid)
                    continue
                if not cf.is_file():
                    continue
                try:
                    try:
                        cf_rel = cf.resolve().relative_to(rr_res).as_posix()
                    except ValueError:
                        cf_rel = ""
                    c_scope = ep_scope
                    cf_mount_floor = _mount_default_scope_for_path(
                        registry, cf, default_repo_scope, cs
                    )
                    if cf_mount_floor:
                        c_scope = _narrow_boundary_scope_id(c_scope, cf_mount_floor, cs)
                    if cf_rel and scope_map:
                        sc_cf = _sidecar_scope_for_rel(cf_rel, scope_map, cs)
                        if sc_cf:
                            c_scope = _narrow_boundary_scope_id(c_scope, sc_cf, cs)
                    raw_meta: dict[str, Any] | None = None
                    try:
                        parsed_fm, _ = cns_privacy._split_card_front_matter(cf)
                        raw_meta = parsed_fm if isinstance(parsed_fm, dict) else {}
                    except Exception:
                        raw_meta = None
                    parsed = epic_mod.parse_card(cf)
                    parsed_err = getattr(parsed, "error", None)
                    parsed_scope = getattr(parsed, "scope_id", None)
                    if not parsed_err:
                        cid = str(getattr(parsed, "id", "") or cf.stem).strip() or cf.stem
                        meta = getattr(parsed, "meta", None) or raw_meta or {}
                        tags = parsed.lst("tags") if hasattr(parsed, "lst") else None
                    elif isinstance(raw_meta, dict) and raw_meta:
                        cid = str(raw_meta.get("id") or getattr(parsed, "id", "") or cf.stem).strip() or cf.stem
                        meta = raw_meta
                        tags = None
                    else:
                        cid = str(getattr(parsed, "id", "") or cf.stem).strip() or cf.stem
                        meta = {}
                        tags = None
                    doc_scope = _scope_from_frontmatter(meta, cs) if meta else cs.SCOPE_PUBLIC
                    if not parsed_err and meta and doc_scope == cs.SCOPE_LOCAL_PRIVATE:
                        c_scope = _narrow_boundary_scope_id(c_scope, doc_scope, cs)
                    else:
                        if isinstance(parsed_scope, str) and parsed_scope.strip():
                            ps_raw = parsed_scope.strip()
                            ps_norm = _SCOPE_CONFLICT if ps_raw == _SCOPE_CONFLICT else ps_raw.lower()
                            c_scope = _narrow_boundary_scope_id(c_scope, ps_norm, cs)
                        if meta:
                            c_scope = _narrow_boundary_scope_id(c_scope, doc_scope, cs)
                    stream_id = str(meta.get("stream") or "").strip() or None if meta else None
                    is_priv = bool(
                        c_scope in (cs.SCOPE_LOCAL_PRIVATE, _SCOPE_CONFLICT)
                        or (not meta and parsed_err)
                        or (
                            c_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE)
                            and (
                                bool(parsed_err)
                                or (
                                    meta
                                    and cns_privacy.card_has_local_private_policy(
                                        meta,
                                        root,
                                        epic_root=ep_dir,
                                        stream_id=stream_id,
                                        tags=tags,
                                        policy=policy,
                                    )
                                )
                            )
                        )
                    )
                    if is_priv and cid:
                        for alias in ep_aliases:
                            priv_uids.add(f"{alias}/{cid}")
                            priv_by_epic.setdefault(alias, set()).add(cid)
                except Exception:
                    cid = cf.stem
                    for alias in ep_aliases:
                        priv_uids.add(f"{alias}/{cid}")
                        priv_by_epic.setdefault(alias, set()).add(cid)
    except Exception:
        pass
    return priv_uids, priv_by_epic


def _is_private_ref(
    raw: Any,
    priv_ids: set[str],
    priv_rels: list[str],
    *,
    check_local_dirs: bool = True,
) -> bool:
    if not raw:
        return False
    txt = str(raw).replace("\\", "/").strip()
    if not txt:
        return False
    if check_local_dirs:
        low = txt.lower()
        if ".cns-local/" in low or ".eos-local/" in low or "internal/private/" in low or "internal/founder-private/" in low:
            return True
    for pid in priv_ids:
        if txt == pid or txt.startswith(f"{pid}/") or f"/{pid}/" in txt or txt.endswith(f"/{pid}"):
            return True
    for pre in priv_rels:
        if txt == pre or txt.startswith(f"{pre}/") or pre in txt:
            return True
    return False


def _scrub_host_text(text: str, root: Path) -> str:
    out = str(text or "")
    root_s = str(root)
    if root_s and root_s in out:
        out = out.replace(root_s, "<repo>")
    home_s = str(Path.home())
    if home_s and home_s != "/" and home_s in out:
        out = out.replace(home_s, "<home>")
    return out


def _safe_slug(raw: str, *, fallback: str = "item") -> str:
    clean = re.sub(r"[^a-z0-9._-]+", "-", str(raw or "").strip().lower()).strip("-._")
    return clean[:64] if clean else fallback


# ---------------------------------------------------------------------------
# 4. Tier 1 Detectors & Index Warmth Probe
# ---------------------------------------------------------------------------


def _probe_indexes_need_warm(root: Path, stat_sig: str) -> dict[str, Any]:
    cns_recall = _import_sibling("cns_recall")
    recall_db = cns_recall.recall_index_path(root)
    if recall_db.is_symlink():
        return {"needed": False, "recall_stale": False, "card_stale": False, "error": "symlinked_recall_index"}
    if not recall_db.is_file():
        return {"needed": True, "recall_stale": True, "card_stale": True, "reason": "recall_index_missing"}

    import sqlite3

    recall_stale = True
    card_stale = True
    conn: Any = None
    try:
        conn = sqlite3.connect(f"file:{recall_db}?mode=ro", uri=True)
        try:
            meta_rows = {
                str(r[0]): str(r[1])
                for r in conn.execute(
                    "SELECT key, value FROM recall_meta WHERE key IN ('schema_version', 'corpus_stat_sig', 'contextual_chunk_headers_v')"
                ).fetchall()
            }
            if (
                meta_rows.get("schema_version") == str(cns_recall.SCHEMA_VERSION)
                and meta_rows.get("corpus_stat_sig") == stat_sig
                and meta_rows.get("contextual_chunk_headers_v") == cns_recall.CONTEXTUAL_CHUNK_HEADER_VERSION
            ):
                recall_stale = False
        except sqlite3.DatabaseError:
            recall_stale = True

        try:
            c_rows = {
                str(r[0]): str(r[1])
                for r in conn.execute("SELECT key, value FROM card_index_meta").fetchall()
            }
            if c_rows.get("cfg_sig"):
                # Verify card count matches stat_sig freshness via recall freshness
                card_stale = recall_stale
        except sqlite3.DatabaseError:
            card_stale = True
    except sqlite3.DatabaseError:
        recall_stale = True
        card_stale = True
    finally:
        if conn is not None:
            conn.close()

    return {
        "needed": bool(recall_stale or card_stale),
        "recall_stale": recall_stale,
        "card_stale": card_stale,
        "reason": "stale_index" if (recall_stale or card_stale) else "fresh",
    }


# ---------------------------------------------------------------------------
# 5. Tier 2 Deduplication & Filing
# ---------------------------------------------------------------------------


def _extract_fingerprints_from_text(text: str) -> set[str]:
    return set(_HK_FINGERPRINT_RE.findall(str(text or "")))


def _collect_open_housekeep_fingerprints(
    root: Path,
    *,
    exclude_private: bool,
    viewer: Any = None,
    scopes: Any = None,
    store: Any = None,
) -> set[str]:
    cs = _storage_spi()
    cns_gc = _import_sibling("cns_gc")
    cns_intake = _import_sibling("cns_intake")
    cns_recall = _import_sibling("cns_recall")
    seen: set[str] = set()
    eff_viewer = cns_recall.resolve_viewer_context(
        viewer=viewer,
        exclude_private=True if exclude_private else None,
        requested_scopes=scopes,
        default_exclude_private=bool(exclude_private),
    )

    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    if not eff_store.capabilities().posix_path_backed:
        for entry in eff_store.list_refs("", viewer=eff_viewer, recursive=True):
            lkey = entry.ref.logical_key
            if not lkey.endswith(".md"):
                continue
            parts = lkey.split("/")
            if not (len(parts) >= 3 and parts[-2] == "work" and parts[-3] in ("_cns", "_eos")):
                continue
            res = eff_store.read(entry.ref, viewer=eff_viewer)
            if not isinstance(res, cs.Readable):
                continue
            text = res.as_text()
            parsed = cns_gc._split_yaml_frontmatter(text)
            if parsed is not None:
                meta, _, _ = parsed
                status = str(meta.get("status") or "").strip().lower()
                if status in _CLOSED_CARD_STATUSES:
                    continue
                for k in ("housekeep_fingerprint", "source_ref"):
                    val = str(meta.get(k) or "").strip()
                    if val.startswith("hk:"):
                        seen.add(val)
                for tag in meta.get("tags") or ():
                    tval = str(tag).strip()
                    if tval.startswith("hk:"):
                        seen.add(tval)
            seen.update(_extract_fingerprints_from_text(text))
        return seen

    # 1. Indexed open cards via cns_recall
    try:
        idx_res = cns_recall.search_cards_index(
            root,
            status="open",
            exclude_private=exclude_private,
            viewer=eff_viewer,
            limit=500,
            refresh=True,
        )
        for match in idx_res.get("matches") or ():
            for tag in match.get("tags") or ():
                if str(tag).startswith("hk:"):
                    seen.add(str(tag).strip())
            seen.update(_extract_fingerprints_from_text(str(match.get("title") or "")))
            c_path_raw = str(match.get("path") or "").strip()
            if c_path_raw:
                cp = Path(c_path_raw)
                if not cp.is_absolute():
                    cp = root / cp
                if cp.is_file() and not cp.is_symlink():
                    try:
                        eff_s, cref = _resolve_store_and_ref(cp, root=root, store=store, for_write=False)
                        cres = eff_s.read(cref, viewer=eff_viewer)
                        if not isinstance(cres, cs.Readable):
                            if store is not None and not exclude_private:
                                cs.unwrap_readable(cres)
                        else:
                            raw_bytes = cres.as_bytes()
                            seen.update(_extract_fingerprints_from_text(raw_bytes.decode("utf-8", errors="replace")))
                    except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
                        if store is not None and not exclude_private:
                            raise
                    except (OSError, cs.StorageError):
                        pass
    except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
        if store is not None and not exclude_private:
            raise
    except Exception:
        pass

    # 2. Live scan of open epic cards (including private streams if not excluded, plus triage_inbox always for dedup)
    candidate_dirs: list[Path] = []
    try:
        candidate_dirs.extend(cns_gc._discover_epic_dirs(root, include_private=not exclude_private))
    except Exception:
        pass
    try:
        inbox_dir = cns_intake.resolve_triage_inbox_epic_dir(root)
        if inbox_dir not in candidate_dirs:
            candidate_dirs.append(inbox_dir)
    except Exception:
        pass
    for extra_inbox in (root / "_cns" / "triage_inbox", root / "_eos" / "triage_inbox"):
        if extra_inbox.is_dir() and not extra_inbox.is_symlink() and extra_inbox not in candidate_dirs:
            candidate_dirs.append(extra_inbox)

    # Internal dedup scan of triage_inbox / open cards extracts only hk:* fingerprints (never card text/titles).
    # Pass caller's viewer straight through whenever an explicit store is supplied so Locked/Redacted fails closed.
    dedup_viewer = eff_viewer if store is not None else cs.ViewerContext.local_cli()
    for ep_dir in candidate_dirs:
        if ep_dir.is_symlink() or not ep_dir.is_dir():
            continue
        meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
        work_dir = meta_dir / "work"
        scan_dirs = [work_dir] if work_dir.is_dir() and not work_dir.is_symlink() else [ep_dir]
        for sdir in scan_dirs:
            for cf in sorted(sdir.glob("*.md")):
                if cf.is_symlink() or not cf.is_file():
                    continue
                try:
                    eff_s, cref = _resolve_store_and_ref(cf, root=root, store=store, for_write=False)
                    cres = eff_s.read(cref, viewer=dedup_viewer)
                    if not isinstance(cres, cs.Readable):
                        if store is not None and not exclude_private:
                            cs.unwrap_readable(cres)
                        continue
                    text = cres.as_bytes().decode("utf-8", errors="replace")
                except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
                    if store is not None and not exclude_private:
                        raise
                    continue
                except (OSError, cs.StorageError):
                    continue
                parsed = cns_gc._split_yaml_frontmatter(text)
                if parsed is not None:
                    meta, _, _ = parsed
                    status = str(meta.get("status") or "").strip().lower()
                    if status in _CLOSED_CARD_STATUSES:
                        continue
                    for k in ("housekeep_fingerprint", "source_ref"):
                        val = str(meta.get(k) or "").strip()
                        if val.startswith("hk:"):
                            seen.add(val)
                    for tag in meta.get("tags") or ():
                        tval = str(tag).strip()
                        if tval.startswith("hk:"):
                            seen.add(tval)
                seen.update(_extract_fingerprints_from_text(text))
    return seen


# ---------------------------------------------------------------------------
# 6. Main Housekeeping Runner, Trigger & Status
# ---------------------------------------------------------------------------


def _build_summary_counts(
    *,
    status: str,
    mode: str,
    trigger: str,
    tier1_candidates: int,
    tier2_candidates: int,
    tier3_escalations: int,
    applied_count: int,
    cards_filed_count: int,
    skipped_duplicates_count: int,
) -> dict[str, Any]:
    return {
        "status": status,
        "mode": mode,
        "trigger": trigger,
        "tier1_candidates": int(tier1_candidates),
        "tier2_candidates": int(tier2_candidates),
        "tier3_escalations": int(tier3_escalations),
        "applied_count": int(applied_count),
        "cards_filed_count": int(cards_filed_count),
        "skipped_duplicates_count": int(skipped_duplicates_count),
    }


def run_housekeep(
    repo_root: Path | str,
    *,
    apply: bool = False,
    mode: str | None = None,
    trigger: str = "manual",
    respect_cooldown: bool = False,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
    now_epoch: float | None = None,
    _hk_cfg: dict[str, Any] | None = None,
    store: Any = None,
    lease_provider: Any = None,
) -> dict[str, Any]:
    """Run SwarmCNS self-housekeeping (defaults to safe non-mutating report mode)."""
    root = _resolve_repo_root(repo_root, store=store)
    cns_storage = _import_sibling("cns_storage")
    caller_store = store
    store = store if store is not None else cns_storage.StoreRegistry.for_repo(root).get_provider()
    is_non_posix = not store.capabilities().posix_path_backed
    if viewer is None:
        eff_viewer = cns_storage.ViewerContext.from_exclude_private(bool(exclude_private))
    else:
        eff_viewer = viewer
        if exclude_private is True:
            eff_viewer = eff_viewer.restrict(frozenset({cns_storage.SCOPE_PUBLIC}))
    if scopes is not None:
        if isinstance(scopes, str):
            stripped_sc = scopes.strip()
            if stripped_sc:
                eff_viewer = eff_viewer.intersect_scopes(
                    tuple(dict.fromkeys(cns_storage.validate_scope_id(t.strip()) for t in stripped_sc.split(",") if t.strip()))
                )
        else:
            parsed_sc = [
                cns_storage.validate_scope_id(t.strip())
                for item in scopes
                for t in str(item).split(",")
                if t.strip()
            ]
            eff_viewer = eff_viewer.intersect_scopes(tuple(dict.fromkeys(parsed_sc)))
    exclude_private = bool(eff_viewer.is_static_export or not eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE))
    clean_trigger = str(trigger or "manual").strip().lower()
    if clean_trigger not in HOUSEKEEP_TRIGGERS:
        raise ValueError(f"Unknown housekeeping trigger {trigger!r}; expected one of {', '.join(HOUSEKEEP_TRIGGERS)}")

    hk_cfg = _hk_cfg if _hk_cfg is not None else cns_config.load_housekeeping_config(root)
    eff_mode = hk_cfg["mode"]
    if mode is not None:
        cand_mode = str(mode).strip().lower()
        if cand_mode not in HOUSEKEEP_MODES:
            raise ValueError(f"Unknown housekeeping mode {mode!r}; expected one of {', '.join(HOUSEKEEP_MODES)}")
        # Never allow caller mode override to exceed master_policy ceiling
        master_mode = cns_config.load_housekeeping_config(
            cfg={"housekeeping": {"enabled": True, "mode": "auto_do_and_card"}}
        )["mode"]
        rank = {"report": 0, "auto_do": 1, "auto_do_and_card": 2}
        eff_mode = cand_mode if rank[cand_mode] <= rank[master_mode] else master_mode

    now_ts = float(now_epoch) if now_epoch is not None else time.time()
    is_auto = clean_trigger in HOUSEKEEP_AUTO_TRIGGERS
    eff_respect_cooldown = bool(respect_cooldown) or is_auto

    # Step 1: Fast cooldown / periodic interval pre-check (read-only unlocked read — never creates .cns-local/housekeep.lock!)
    # Internal runner metadata (.cns-local/housekeep_state.json) holds only timestamps/counts (zero private card content).
    # Pass caller's viewer straight through whenever an explicit store is supplied so Locked/Redacted fails closed.
    state_viewer = eff_viewer if caller_store is not None else cns_storage.ViewerContext.local_cli()
    state = _read_housekeep_state_unlocked(root, store=store, viewer=state_viewer)

    last_run_epoch = state.get("last_run_epoch")
    last_periodic_epoch = state.get("last_periodic_epoch")
    last_repo_sig = state.get("last_repo_sig")

    if eff_respect_cooldown and isinstance(last_run_epoch, (int, float)):
        elapsed = now_ts - float(last_run_epoch)
        if 0.0 <= elapsed < float(hk_cfg["cooldown_seconds"]):
            rem = max(0, int(round(float(hk_cfg["cooldown_seconds"]) - elapsed)))
            return {
                "ok": True,
                "status": "skipped_cooldown",
                "skipped": True,
                "skipped_reason": "cooldown_active",
                "cooldown_remaining_seconds": rem,
                "trigger": clean_trigger,
                "mode": eff_mode,
                "apply": bool(apply),
                "enabled": bool(hk_cfg["enabled"]),
                "exclude_private": bool(exclude_private),
                "visible_scopes": sorted(eff_viewer.visible),
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                "tier1_actions": [],
                "tier2_cards": [],
                "tier3_escalations": [],
                "cards_filed": [],
                "skipped_duplicates": [],
                "deleted_files": [],
                "summary": _build_summary_counts(
                    status="skipped_cooldown",
                    mode=eff_mode,
                    trigger=clean_trigger,
                    tier1_candidates=0,
                    tier2_candidates=0,
                    tier3_escalations=0,
                    applied_count=0,
                    cards_filed_count=0,
                    skipped_duplicates_count=0,
                ),
            }

    if clean_trigger == "periodic" and isinstance(last_periodic_epoch, (int, float)):
        interval_s = float(hk_cfg["periodic_interval_hours"]) * 3600.0
        elapsed_p = now_ts - float(last_periodic_epoch)
        if 0.0 <= elapsed_p < interval_s:
            rem_p = max(0, int(round(interval_s - elapsed_p)))
            return {
                "ok": True,
                "status": "skipped_interval",
                "skipped": True,
                "skipped_reason": "periodic_interval",
                "interval_remaining_seconds": rem_p,
                "trigger": clean_trigger,
                "mode": eff_mode,
                "apply": bool(apply),
                "enabled": bool(hk_cfg["enabled"]),
                "exclude_private": bool(exclude_private),
                "visible_scopes": sorted(eff_viewer.visible),
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                "tier1_actions": [],
                "tier2_cards": [],
                "tier3_escalations": [],
                "cards_filed": [],
                "skipped_duplicates": [],
                "deleted_files": [],
                "summary": _build_summary_counts(
                    status="skipped_interval",
                    mode=eff_mode,
                    trigger=clean_trigger,
                    tier1_candidates=0,
                    tier2_candidates=0,
                    tier3_escalations=0,
                    applied_count=0,
                    cards_filed_count=0,
                    skipped_duplicates_count=0,
                ),
            }

    # Step 2: Fast corpus stat-only signature check (strictly outside housekeep_lock!)
    cns_recall = _import_sibling("cns_recall")
    cns_gc = _import_sibling("cns_gc")
    cns_doctor = _import_sibling("cns_doctor")
    cns_intake = _import_sibling("cns_intake")
    streams_mod = _import_sibling("streams")
    repo_sig = "non_posix_mount" if is_non_posix else cns_recall._compute_corpus_stat_signature(root)
    if is_auto and isinstance(last_repo_sig, str) and last_repo_sig == repo_sig:
        return {
            "ok": True,
            "status": "skipped_unchanged",
            "skipped": True,
            "skipped_reason": "repo_sig_unchanged",
            "repo_sig": repo_sig,
            "trigger": clean_trigger,
            "mode": eff_mode,
            "apply": bool(apply),
            "enabled": bool(hk_cfg["enabled"]),
            "exclude_private": bool(exclude_private),
            "visible_scopes": sorted(eff_viewer.visible),
            "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            "tier1_actions": [],
            "tier2_cards": [],
            "tier3_escalations": [],
            "cards_filed": [],
            "skipped_duplicates": [],
            "deleted_files": [],
            "summary": _build_summary_counts(
                status="skipped_unchanged",
                mode=eff_mode,
                trigger=clean_trigger,
                tier1_candidates=0,
                tier2_candidates=0,
                tier3_escalations=0,
                applied_count=0,
                cards_filed_count=0,
                skipped_duplicates_count=0,
            ),
        }

    # Step 3: Live safety breakers (kill-switch & board pause) outside housekeep_lock
    if is_non_posix:
        mount_id_brk = str(getattr(store, "mount_id", None) or cns_storage.DEFAULT_MOUNT)
        backend_id_brk = store.capabilities().backend_id
        brk_viewer = cns_storage.ViewerContext.local_cli()
        ks_state: dict[str, Any] = {}
        ctrl_state: dict[str, Any] = {}
        for lkey, tgt in ((".cns-board/kill_switch.json", "ks"), (".cns-board/control.json", "ctrl")):
            bref = cns_storage.ObjRef(backend=backend_id_brk, mount=mount_id_brk, logical_key=lkey)
            try:
                bres = store.read(bref, viewer=brk_viewer)
                parsed_b = json.loads(cns_storage.unwrap_readable(bres).as_text())
                if isinstance(parsed_b, dict):
                    if tgt == "ks":
                        ks_state = parsed_b
                    else:
                        ctrl_state = parsed_b
            except cns_storage.ArtifactNotFoundError:
                pass
            except json.JSONDecodeError:
                # Fail closed if breaker state exists but is corrupt
                if tgt == "ks":
                    ks_state = {"active": True}
                else:
                    ctrl_state = {"paused": True}
    else:
        ks_state = cns_board.get_kill_switch_state(root)
        ctrl_state = cns_board.get_control_state(root)
    kill_switch_active = bool(ks_state.get("active", False))
    board_paused = bool(ctrl_state.get("paused", False))

    vis_idx = _collect_scope_visibility_index(root, eff_viewer) if not is_non_posix else {
        "scope_config_ok": True,
        "scope_config_error": "",
        "epic_scopes": {},
        "card_scopes": {},
        "out_of_scope_ids": set(),
        "out_of_scope_rels": [],
        "out_of_scope_card_uids": set(),
        "out_of_scope_cards_by_epic": {},
    }
    if not vis_idx.get("scope_config_ok", True):
        scope_err = str(
            vis_idx.get("scope_config_error")
            or "Corrupt or unreadable storage/scope configuration"
        )
        return {
            "ok": False,
            "status": "scope_config_error",
            "skipped": True,
            "skipped_reason": "scope_config_error",
            "error": scope_err,
            "errors": [scope_err],
            "trigger": clean_trigger,
            "mode": eff_mode,
            "apply": bool(apply),
            "enabled": bool(hk_cfg["enabled"]),
            "exclude_private": bool(exclude_private),
            "visible_scopes": sorted(eff_viewer.visible),
            "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            "tier1_actions": [],
            "tier2_cards": [],
            "tier3_escalations": [],
            "cards_filed": [],
            "skipped_duplicates": [],
            "deleted_files": [],
            "summary": _build_summary_counts(
                status="scope_config_error",
                mode=eff_mode,
                trigger=clean_trigger,
                tier1_candidates=0,
                tier2_candidates=0,
                tier3_escalations=0,
                applied_count=0,
                cards_filed_count=0,
                skipped_duplicates_count=0,
            ),
        }
    priv_ids, priv_rels = _collect_private_scope(root) if exclude_private else (set(), [])
    oos_ids: set[str] = set(priv_ids) | set(vis_idx["out_of_scope_ids"])
    oos_rels: list[str] = list(dict.fromkeys([*priv_rels, *vis_idx["out_of_scope_rels"]]))
    oos_epic_scopes: dict[str, str] = vis_idx["epic_scopes"]
    oos_card_scopes: dict[str, str] = vis_idx["card_scopes"]
    oos_card_uids: set[str] = set(vis_idx["out_of_scope_card_uids"])
    oos_cards_by_epic: dict[str, set[str]] = {
        k: set(v) for k, v in vis_idx["out_of_scope_cards_by_epic"].items()
    }
    has_scope_filter = bool(
        exclude_private or oos_ids or oos_rels or oos_card_uids or oos_cards_by_epic
    )

    tier1_actions: list[dict[str, Any]] = []
    tier2_candidates: list[dict[str, Any]] = []
    tier3_escalations: list[dict[str, Any]] = []
    cards_filed: list[dict[str, Any]] = []
    skipped_duplicates: list[dict[str, Any]] = []
    errors: list[str] = []
    applied_count = 0

    t1_cfg = hk_cfg["tier1_auto_do"]
    t2_cfg = hk_cfg["tier2_auto_card"]

    # -----------------------------------------------------------------------
    # Tier 1: Deterministic Auto-Do (close_shipped, prune_stale_board, warm_indexes)
    # -----------------------------------------------------------------------
    if bool(t1_cfg.get("close_shipped")) and clean_trigger != "post_gc":
        drift_scan = cns_gc.scan_shipped_drift(
            root,
            include_private=not exclude_private,
            store=store,
            viewer=eff_viewer,
        )
        drift_items = list(drift_scan.get("items") or [])
        if has_scope_filter and drift_items:
            drift_items = [
                it
                for it in drift_items
                if not (
                    _is_private_ref(it.get("epic_id"), oos_ids, oos_rels, check_local_dirs=exclude_private)
                    or (
                        it.get("epic_id")
                        and it.get("epic_id") in oos_epic_scopes
                        and not _viewer_can_see_scope(eff_viewer, oos_epic_scopes[str(it.get("epic_id"))])
                    )
                    or (
                        it.get("epic_id")
                        and it.get("card_id")
                        and (
                            f"{it.get('epic_id')}/{it.get('card_id')}" in oos_card_uids
                            or str(it.get("card_id")) in oos_cards_by_epic.get(str(it.get("epic_id")), ())
                        )
                    )
                )
            ]
        if drift_items:
            verdict = evaluate_housekeep_action_gate(
                "tier1_auto_do",
                eff_mode,
                bool(apply),
                kill_switch_active,
                board_paused,
                False,
                False,
                False,
            )
            act_rec: dict[str, Any] = {
                "kind": "close_shipped",
                "tier": "tier1_auto_do",
                "verdict": verdict,
                "count": len(drift_items),
                "applied": False,
                "items": [
                    {
                        "kind": it.get("kind"),
                        "epic_id": it.get("epic_id"),
                        "card_id": it.get("card_id"),
                        "target_status": it.get("target_status"),
                    }
                    for it in drift_items[:20]
                ],
            }
            if verdict == "execute_auto_do":
                gc_res = cns_gc.run_shipped_gc(
                    root,
                    apply=True,
                    include_private=not exclude_private,
                    store=store,
                    lease_provider=lease_provider,
                    viewer=eff_viewer,
                )
                act_rec["applied"] = True
                act_rec["applied_count"] = int(gc_res.get("applied_count") or len(gc_res.get("applied") or []))
                act_rec["checkpointed_epics"] = list(gc_res.get("checkpointed_epics") or [])
                applied_count += max(1, act_rec["applied_count"])
            tier1_actions.append(act_rec)

        # Also sweep completed origin="auto" sentinels even when all epics are already closed (drift_items == [])
        try:
            import cns_sentinel as _hk_sentinel  # type: ignore[import-not-found]
        except ImportError:
            try:
                from . import cns_sentinel as _hk_sentinel  # type: ignore[no-redef]
            except ImportError:
                _hk_sentinel = None  # type: ignore[assignment]
        if not is_non_posix and _hk_sentinel is not None and hasattr(_hk_sentinel, "sweep_completed_auto_sentinels"):
            sn_preview = _hk_sentinel.sweep_completed_auto_sentinels(root, dry_run=True, viewer=eff_viewer)
            sn_candidates = list(sn_preview.get("cleared") or [])
            if sn_candidates:
                sn_verdict = evaluate_housekeep_action_gate(
                    "tier1_auto_do",
                    eff_mode,
                    bool(apply),
                    kill_switch_active,
                    board_paused,
                    False,
                    False,
                    False,
                )
                sn_act: dict[str, Any] = {
                    "kind": "sweep_completed_sentinels",
                    "tier": "tier1_auto_do",
                    "verdict": sn_verdict,
                    "count": len(sn_candidates),
                    "applied": False,
                    "items": sn_candidates[:20],
                }
                if sn_verdict == "execute_auto_do":
                    sn_res = _hk_sentinel.sweep_completed_auto_sentinels(root, dry_run=False, viewer=eff_viewer)
                    sn_act["applied"] = True
                    sn_act["applied_count"] = int(sn_res.get("cleared_count") or 0)
                    applied_count += sn_act["applied_count"]
                tier1_actions.append(sn_act)

    if bool(t1_cfg.get("prune_stale_board")):
        all_res = cns_board.list_reservations(root, include_expired=True)
        expired_res = [r for r in all_res if not r.get("is_active", False)]
        if has_scope_filter:
            expired_res = [
                r
                for r in expired_res
                if not (
                    _is_private_ref(r.get("epic"), oos_ids, oos_rels, check_local_dirs=exclude_private)
                    or _is_private_ref(r.get("resource"), oos_ids, oos_rels, check_local_dirs=exclude_private)
                    or _is_private_ref(r.get("key"), oos_ids, oos_rels, check_local_dirs=exclude_private)
                )
            ]
        if expired_res:
            verdict = evaluate_housekeep_action_gate(
                "tier1_auto_do",
                eff_mode,
                bool(apply),
                kill_switch_active,
                board_paused,
                False,
                False,
                False,
            )
            act_rec = {
                "kind": "prune_stale_board",
                "tier": "tier1_auto_do",
                "verdict": verdict,
                "count": len(expired_res),
                "applied": False,
                "keys": [str(r.get("key") or "") for r in expired_res[:20]],
            }
            if verdict == "execute_auto_do":
                allowed_res_keys = (
                    {str(r.get("key") or "") for r in expired_res if str(r.get("key") or "")}
                    if has_scope_filter
                    else None
                )
                pruned = cns_board.prune_expired_reservations(root, allowed_keys=allowed_res_keys)
                act_rec["applied"] = True
                act_rec["pruned_count"] = len(pruned)
                applied_count += 1
            tier1_actions.append(act_rec)

    if bool(t1_cfg.get("warm_indexes")) and not is_non_posix:
        idx_probe = _probe_indexes_need_warm(root, repo_sig)
        if idx_probe.get("needed"):
            verdict = evaluate_housekeep_action_gate(
                "tier1_auto_do",
                eff_mode,
                bool(apply),
                kill_switch_active,
                board_paused,
                False,
                False,
                False,
            )
            act_rec = {
                "kind": "warm_indexes",
                "tier": "tier1_auto_do",
                "verdict": verdict,
                "count": 1,
                "applied": False,
                "reason": idx_probe.get("reason", "stale_index"),
            }
            if verdict == "execute_auto_do":
                r_stats = cns_recall.build_or_refresh_recall_index(root)
                c_stats = cns_recall.refresh_card_index(root)
                act_rec["applied"] = True
                if exclude_private:
                    act_rec["public_docs"] = int(r_stats.get("public_docs") or 0)
                else:
                    act_rec["total_docs"] = int(r_stats.get("total_docs") or 0)
                    act_rec["indexed_cards"] = int(c_stats.get("indexed_cards") or 0)
                applied_count += 1
            tier1_actions.append(act_rec)

    # -----------------------------------------------------------------------
    # Tier 2 & Tier 3 Detectors (Reuse cns_doctor + streams.scan_repo_stale_evidence)
    # -----------------------------------------------------------------------
    if is_non_posix:
        doc_findings = []
        priv_card_uids, priv_cards_by_epic = set(), {}
    else:
        try:
            doc_report = cns_doctor.run_doctor(
                root,
                include_global=True,
                check_epics=True,
                fix=False,
            )
            doc_findings = list(doc_report.get("findings") or [])
        except cns_storage.StorageError as exc:
            scope_err = f"doctor storage error: {exc}"
            return {
                "ok": False,
                "status": "scope_config_error",
                "skipped": True,
                "skipped_reason": "scope_config_error",
                "error": scope_err,
                "errors": [*errors, scope_err],
                "trigger": clean_trigger,
                "mode": eff_mode,
                "apply": bool(apply),
                "enabled": bool(hk_cfg["enabled"]),
                "exclude_private": bool(exclude_private),
                "visible_scopes": sorted(eff_viewer.visible),
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                "tier1_actions": tier1_actions,
                "tier2_cards": [],
                "tier3_escalations": [],
                "cards_filed": [],
                "skipped_duplicates": [],
                "deleted_files": [],
                "summary": _build_summary_counts(
                    status="scope_config_error",
                    mode=eff_mode,
                    trigger=clean_trigger,
                    tier1_candidates=len(tier1_actions),
                    tier2_candidates=0,
                    tier3_escalations=0,
                    applied_count=applied_count,
                    cards_filed_count=0,
                    skipped_duplicates_count=0,
                ),
            }
        priv_card_uids, priv_cards_by_epic = _collect_private_card_scope(root) if exclude_private else (set(), {})
        for _u in priv_card_uids:
            oos_card_uids.add(_u)
        for _ep_k, _cids in priv_cards_by_epic.items():
            oos_cards_by_epic.setdefault(_ep_k, set()).update(_cids)
        has_scope_filter = bool(
            exclude_private or oos_ids or oos_rels or oos_card_uids or oos_cards_by_epic
        )

    # Tier 2: DOC-06 forgotten_cards
    if bool(t2_cfg.get("forgotten_cards")):
        for df in doc_findings:
            if df.get("code") != "DOC-06":
                continue
            by_epic: dict[str, list[dict[str, Any]]] = {}
            for card_hit in (df.get("details") or {}).get("cards") or []:
                if not isinstance(card_hit, dict):
                    continue
                ep_name = str(card_hit.get("epic") or "").strip()
                ep_rel = str(card_hit.get("epic_rel") or "").strip()
                cid = str(card_hit.get("id") or "").strip()
                uid = f"{ep_name}/{cid}" if (ep_name and cid) else ""
                ep_sc = oos_epic_scopes.get(ep_name) or oos_epic_scopes.get(ep_rel)
                card_sc = oos_card_scopes.get(uid) if uid else None
                if (
                    (ep_sc is not None and not _viewer_can_see_scope(eff_viewer, ep_sc))
                    or (card_sc is not None and not _viewer_can_see_scope(eff_viewer, card_sc))
                    or (
                        has_scope_filter
                        and (
                            _is_private_ref(ep_name, oos_ids, oos_rels, check_local_dirs=exclude_private)
                            or _is_private_ref(ep_rel, oos_ids, oos_rels, check_local_dirs=exclude_private)
                            or (ep_name and cid and cid in oos_cards_by_epic.get(ep_name, ()))
                            or (uid and uid in oos_card_uids)
                        )
                    )
                ):
                    continue
                if ep_name:
                    by_epic.setdefault(ep_name, []).append(card_hit)
            for ep_name, ep_cards in sorted(by_epic.items()):
                fp = f"hk:forgotten_cards:{ep_name}"
                sample = ", ".join(str(c.get("id") or "?") for c in ep_cards[:8])
                tier2_candidates.append(
                    {
                        "kind": "forgotten_cards",
                        "code": "DOC-06",
                        "epic_id": ep_name,
                        "housekeep_fingerprint": fp,
                        "title": f"[Housekeep] Forgotten open cards in {ep_name} ({len(ep_cards)})",
                        "summary": f"{len(ep_cards)} forgotten open card(s) in {ep_name}: {sample}",
                        "tags": ["housekeep", "forgotten_cards", fp],
                    }
                )

    # Tier 2: DOC-05 invalid_epics
    if bool(t2_cfg.get("invalid_epics")):
        for df in doc_findings:
            if df.get("code") != "DOC-05" or str(df.get("severity") or "").lower() == "info":
                continue
            for fail_ep in (df.get("details") or {}).get("failing") or []:
                if not isinstance(fail_ep, dict):
                    continue
                ep_name = str(fail_ep.get("epic") or "").strip()
                if not ep_name:
                    continue
                ep_sc = oos_epic_scopes.get(ep_name)
                if (ep_sc is not None and not _viewer_can_see_scope(eff_viewer, ep_sc)) or (
                    has_scope_filter
                    and _is_private_ref(ep_name, oos_ids, oos_rels, check_local_dirs=exclude_private)
                ):
                    continue
                fp = f"hk:invalid_epic:{ep_name}"
                err_cnt = int(fail_ep.get("error_count") or len(fail_ep.get("errors") or []) or 1)
                raw_errs = [str(x) for x in (fail_ep.get("sample") or fail_ep.get("errors") or [])]
                if has_scope_filter:
                    ep_oos_cids = oos_cards_by_epic.get(ep_name, set())
                    safe_errs: list[str] = []
                    for err_txt in raw_errs:
                        if _is_private_ref(err_txt, oos_ids, oos_rels, check_local_dirs=exclude_private):
                            continue
                        if any(
                            re.search(rf"(?<![A-Za-z0-9_-]){re.escape(pcid)}(?![A-Za-z0-9_-])", err_txt)
                            for pcid in ep_oos_cids
                        ):
                            continue
                        safe_errs.append(_scrub_host_text(err_txt, root) if exclude_private else err_txt)
                    sample_err = "; ".join(safe_errs[:3])
                else:
                    sample_err = "; ".join(raw_errs[:3])
                tier2_candidates.append(
                    {
                        "kind": "invalid_epics",
                        "code": "DOC-05",
                        "epic_id": ep_name,
                        "housekeep_fingerprint": fp,
                        "title": f"[Housekeep] Invalid epic validation errors in {ep_name}",
                        "summary": f"Epic {ep_name} failed strict validation ({err_cnt} error(s)): {sample_err}",
                        "tags": ["housekeep", "invalid_epics", fp],
                    }
                )

    # Tier 2: DOC-08 dirty_worktrees
    if bool(t2_cfg.get("dirty_worktrees")):
        for df in doc_findings:
            if df.get("code") != "DOC-08":
                continue
            cat = str(df.get("category") or "unmerged_worktrees")
            for wt in (df.get("details") or {}).get("worktrees") or []:
                if not isinstance(wt, dict):
                    continue
                wt_branch = str(wt.get("branch") or "")
                wt_bound = str(wt.get("bound_card") or "")
                wt_path = str(wt.get("path") or "")
                dirty_cns = list(wt.get("dirty_eos_files") or wt.get("dirty_cns_files") or [])
                if has_scope_filter and (
                    _is_private_ref(wt_branch, oos_ids, oos_rels, check_local_dirs=exclude_private)
                    or _is_private_ref(wt_bound, oos_ids, oos_rels, check_local_dirs=exclude_private)
                    or _is_private_ref(wt_path, oos_ids, oos_rels, check_local_dirs=exclude_private)
                    or any(_is_private_ref(p, oos_ids, oos_rels, check_local_dirs=exclude_private) for p in dirty_cns)
                    or (wt_bound and wt_bound in oos_card_uids)
                    or any(
                        wt_bound and (wt_bound == pcid or wt_bound.endswith(f"/{pcid}"))
                        for pcids in oos_cards_by_epic.values()
                        for pcid in pcids
                    )
                    or any(
                        any(f"/{pcid}.md" in str(p).replace("\\", "/") or str(p).endswith(f"{pcid}.md") for pcid in pcids)
                        for pcids in oos_cards_by_epic.values()
                        for p in dirty_cns
                    )
                ):
                    continue
                raw_label = wt_bound or (wt_branch if wt_branch and wt_branch != "(detached)" else Path(wt_path).name or cat)
                slug = _safe_slug(f"{cat}-{raw_label}", fallback="worktree")
                fp = f"hk:dirty_worktree:{slug}"
                tier2_candidates.append(
                    {
                        "kind": "dirty_worktrees",
                        "code": "DOC-08",
                        "category": cat,
                        "branch": wt_branch,
                        "housekeep_fingerprint": fp,
                        "title": f"[Housekeep] Worktree hygiene ({cat}): {raw_label}",
                        "summary": (
                            f"Linked worktree {raw_label} ({cat}): "
                            f"ahead={int(wt.get('ahead_commits') or 0)}, dirty={int(wt.get('dirty_files') or 0)}"
                        ),
                        "tags": ["housekeep", "dirty_worktrees", fp],
                    }
                )

    # Tier 2: stale_receipts
    if bool(t2_cfg.get("stale_receipts")) and not is_non_posix:
        try:
            stale_items = streams_mod.scan_repo_stale_evidence(
                root,
                config_path=cns_config.resolve_repo_config_file(root),
                exclude_private=bool(exclude_private),
                require_git_head_fresh=True,
            )
        except Exception as exc:
            stale_items = []
            errors.append(f"stale_receipts scan error: {exc}")

        stale_by_epic: dict[str, list[dict[str, Any]]] = {}
        for item in stale_items:
            if not isinstance(item, dict):
                continue
            uid = str(item.get("uid") or "")
            ep_name = str(item.get("epic") or (uid.split("/", 1)[0] if "/" in uid else "")).strip() or "repo"
            ep_sc = oos_epic_scopes.get(ep_name)
            card_sc = oos_card_scopes.get(uid) if uid else None
            if (
                (ep_sc is not None and not _viewer_can_see_scope(eff_viewer, ep_sc))
                or (card_sc is not None and not _viewer_can_see_scope(eff_viewer, card_sc))
                or (
                    has_scope_filter
                    and (
                        (exclude_private and cns_privacy._is_truthy_private_flag(item.get("private")))
                        or _is_private_ref(ep_name, oos_ids, oos_rels, check_local_dirs=exclude_private)
                        or _is_private_ref(uid, oos_ids, oos_rels, check_local_dirs=exclude_private)
                        or uid in oos_card_uids
                    )
                )
            ):
                continue
            stale_by_epic.setdefault(ep_name, []).append(item)

        for ep_name, ep_items in sorted(stale_by_epic.items()):
            fp = f"hk:stale_receipts:{ep_name}"
            sample_uids = ", ".join(str(it.get("uid") or it.get("card_id") or "?") for it in ep_items[:8])
            tier2_candidates.append(
                {
                    "kind": "stale_receipts",
                    "code": "STALE-RECEIPT",
                    "epic_id": ep_name,
                    "housekeep_fingerprint": fp,
                    "title": f"[Housekeep] Stale evidence or receipts in {ep_name} ({len(ep_items)})",
                    "summary": f"{len(ep_items)} stale evidence/verification receipt item(s) in {ep_name}: {sample_uids}",
                    "tags": ["housekeep", "stale_receipts", fp],
                }
            )

    # Deduplicate and evaluate Tier 2 gate
    open_fps = _collect_open_housekeep_fingerprints(
        root,
        exclude_private=bool(exclude_private),
        viewer=eff_viewer,
        store=caller_store,
    )
    max_cards = int(hk_cfg["max_auto_cards_per_run"])
    tier2_evaluated: list[dict[str, Any]] = []
    for cand in tier2_candidates:
        fp = str(cand["housekeep_fingerprint"])
        is_dup = fp in open_fps
        verdict = evaluate_housekeep_action_gate(
            "tier2_auto_card",
            eff_mode,
            bool(apply),
            kill_switch_active,
            board_paused,
            False,
            is_dup,
            False,
        )
        entry = {
            **cand,
            "tier": "tier2_auto_card",
            "duplicate_open_card": is_dup,
            "verdict": verdict,
            "filed": False,
        }
        if verdict == "skip_duplicate":
            skipped_duplicates.append({"housekeep_fingerprint": fp, "title": cand["title"]})
        elif verdict == "file_deduped_card":
            if len(cards_filed) >= max_cards:
                entry["verdict"] = "deferred_cap"
                entry["capped_by_max_auto_cards"] = True
            else:
                try:
                    drop = cns_intake.add_intake_item(
                        root,
                        title=cand["title"],
                        body=f"{cand['summary']}\n\nhousekeep_fingerprint: {fp}",
                        source_channel="cli",
                        sender="cns-housekeep",
                        source_ref=fp,
                        tags=list(cand.get("tags") or ["housekeep", fp]),
                        fast_filed=True,
                        housekeep_fingerprint=fp,
                        enforce_rate_limit=False,
                        notify_board=False,
                        caller_identity="cns-housekeep",
                        now_ts=now_ts,
                    )
                    open_fps.add(fp)
                    entry["filed"] = True
                    entry["card_id"] = drop["card_id"]
                    cards_filed.append(
                        {
                            "card_id": drop["card_id"],
                            "housekeep_fingerprint": fp,
                            "title": cand["title"],
                            "fast_filed": True,
                        }
                    )
                    applied_count += 1
                except Exception as exc:
                    entry["filed"] = False
                    entry["file_error"] = _scrub_host_text(str(exc), root) if exclude_private else str(exc)
                    errors.append(f"Failed filing {fp}: {entry['file_error']}")
        tier2_evaluated.append(entry)

    # -----------------------------------------------------------------------
    # Tier 3: Owner-Only Escalations (NEVER auto-mutated, NEVER auto-carded)
    # -----------------------------------------------------------------------
    tier3_codes = {"DOC-02", "DOC-03", "DOC-11", "DOC-15", "DOC-17", "DOC-19"}
    for df in doc_findings:
        code = str(df.get("code") or "")
        cat = str(df.get("category") or "")
        sev = str(df.get("severity") or "warning")
        if code in ("DOC-05", "DOC-06", "DOC-08", "DOC-21"):
            continue
        is_t3 = (
            code in tier3_codes
            or code.startswith("RL-")
            or sev == "error"
        )
        if not is_t3:
            continue
        raw_path = str(df.get("path") or "")
        raw_sum = str(df.get("summary") or "")
        raw_rec = str(df.get("recommendation") or "")
        if has_scope_filter and (
            _is_private_ref(raw_path, oos_ids, oos_rels, check_local_dirs=exclude_private)
            or _is_private_ref(raw_sum, oos_ids, oos_rels, check_local_dirs=exclude_private)
            or _is_private_ref(raw_rec, oos_ids, oos_rels, check_local_dirs=exclude_private)
            or any(
                f"/{pcid}.md" in txt.replace("\\", "/")
                or re.search(rf"(?<![A-Za-z0-9_-]){re.escape(pcid)}(?![A-Za-z0-9_-])", txt)
                for txt in (raw_path, raw_sum, raw_rec)
                for pcids in oos_cards_by_epic.values()
                for pcid in pcids
            )
        ):
            continue
        verdict = evaluate_housekeep_action_gate(
            "tier3_escalate",
            eff_mode,
            bool(apply),
            kill_switch_active,
            board_paused,
            False,
            False,
            False,
        )
        esc_path = _scrub_host_text(raw_path, root) if exclude_private else raw_path
        esc_sum = _scrub_host_text(raw_sum, root) if exclude_private else raw_sum
        esc_rec = _scrub_host_text(str(df.get("recommendation") or ""), root) if exclude_private else str(df.get("recommendation") or "")
        tier3_escalations.append(
            {
                "tier": "tier3_escalate",
                "code": code,
                "category": cat,
                "severity": sev,
                "path": esc_path,
                "summary": esc_sum,
                "recommendation": esc_rec,
                "verdict": verdict,
                "mutated": False,
            }
        )

    final_status = "ok"
    if errors:
        final_status = "completed_with_errors"
    elif bool(apply) and (kill_switch_active or board_paused) and (tier1_actions or tier2_evaluated):
        final_status = "blocked_by_breaker"

    summary = _build_summary_counts(
        status=final_status,
        mode=eff_mode,
        trigger=clean_trigger,
        tier1_candidates=len(tier1_actions),
        tier2_candidates=len(tier2_evaluated),
        tier3_escalations=len(tier3_escalations),
        applied_count=applied_count,
        cards_filed_count=len(cards_filed),
        skipped_duplicates_count=len(skipped_duplicates),
    )

    # Persist state only when mutating or on an executed automatic trigger
    if bool(apply) or is_auto:
        final_repo_sig = (
            "non_posix_mount"
            if is_non_posix
            else (cns_recall._compute_corpus_stat_signature(root) if applied_count > 0 else repo_sig)
        )
        run_rec = {
            "timestamp": datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "epoch": now_ts,
            **summary,
        }
        with housekeep_lock(root, lease_provider=lease_provider, _store=store):
            cur_state = _read_housekeep_state_unlocked(root, store=store, viewer=state_viewer)
            cur_state["last_run_epoch"] = now_ts
            cur_state["last_trigger"] = clean_trigger
            if (
                final_status not in ("blocked_by_breaker", "completed_with_errors")
                and not (eff_mode == "report" and (tier1_actions or tier2_evaluated))
            ):
                if clean_trigger == "periodic":
                    cur_state["last_periodic_epoch"] = now_ts
                cur_state["last_repo_sig"] = final_repo_sig
            cur_state["last_summary"] = dict(summary)
            recent = list(cur_state.get("recent_runs") or [])
            recent.append(run_rec)
            cur_state["recent_runs"] = recent[-MAX_RECENT_RUNS:]
            _write_housekeep_state_unlocked(root, cur_state, store=store)

    return {
        "ok": len(errors) == 0,
        "status": final_status,
        "skipped": False,
        "repo_root": "<repo>" if exclude_private else str(root),
        "trigger": clean_trigger,
        "mode": eff_mode,
        "apply": bool(apply),
        "enabled": bool(hk_cfg["enabled"]),
        "exclude_private": bool(exclude_private),
        "visible_scopes": sorted(eff_viewer.visible),
        "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
        "kill_switch_active": kill_switch_active,
        "board_paused": board_paused,
        "repo_sig": repo_sig,
        "tier1_actions": tier1_actions,
        "tier2_cards": tier2_evaluated,
        "tier3_escalations": tier3_escalations,
        "cards_filed": cards_filed,
        "skipped_duplicates": skipped_duplicates,
        "deleted_files": [],
        "errors": errors,
        "summary": summary,
    }


def maybe_run_trigger(
    repo_root: Path | str,
    *,
    trigger: str,
    apply: bool = True,
    exclude_private: bool = False,
    now_epoch: float | None = None,
) -> dict[str, Any]:
    """Fast-path opt-in trigger entry point (<1ms no-op when ``housekeeping.enabled`` is false)."""
    root = _resolve_repo_root(repo_root)
    hk_cfg = cns_config.load_housekeeping_config(root)
    if not hk_cfg["enabled"]:
        return {
            "ok": True,
            "status": "disabled",
            "enabled": False,
            "trigger": str(trigger),
            "skipped": True,
            "deleted_files": [],
        }
    clean_trigger = str(trigger or "").strip().lower()
    if not hk_cfg["triggers"].get(clean_trigger, False):
        return {
            "ok": True,
            "status": "trigger_disabled",
            "enabled": True,
            "trigger": clean_trigger,
            "skipped": True,
            "deleted_files": [],
        }
    return run_housekeep(
        root,
        apply=bool(apply),
        trigger=clean_trigger,
        respect_cooldown=True,
        exclude_private=bool(exclude_private),
        now_epoch=now_epoch,
        _hk_cfg=hk_cfg,
    )


def get_housekeep_status(
    repo_root: Path | str,
    *,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any]:
    """Return housekeeping configuration, cooldown state, and recent run summary (read-only, zero disk writes)."""
    root = _resolve_repo_root(repo_root, store=store)
    hk_cfg = cns_config.load_housekeeping_config(root)
    state = _read_housekeep_state_unlocked(root, store=store, viewer=viewer)
    last_run = state.get("last_run_epoch")
    cooldown_rem = 0
    if isinstance(last_run, (int, float)):
        elapsed = time.time() - float(last_run)
        if 0.0 <= elapsed < float(hk_cfg["cooldown_seconds"]):
            cooldown_rem = max(0, int(round(float(hk_cfg["cooldown_seconds"]) - elapsed)))
    return {
        "ok": True,
        "enabled": bool(hk_cfg["enabled"]),
        "config": hk_cfg,
        "state_path": str(housekeep_state_path(root)),
        "last_run_epoch": last_run,
        "last_periodic_epoch": state.get("last_periodic_epoch"),
        "last_trigger": state.get("last_trigger"),
        "last_repo_sig": state.get("last_repo_sig"),
        "cooldown_remaining_seconds": cooldown_rem,
        "last_summary": dict(state.get("last_summary") or {}),
        "recent_runs": list(state.get("recent_runs") or []),
    }


def format_housekeep_report(report: Mapping[str, Any]) -> str:
    """Format a concise human- and agent-readable summary for ``cns housekeep``."""
    if "config" in report and "tier1_actions" not in report:
        cfg = report.get("config") or {}
        lines = [
            f"SwarmCNS Housekeep Status (enabled={report.get('enabled')}, mode={cfg.get('mode')})",
            f"Cooldown remaining: {report.get('cooldown_remaining_seconds', 0)}s (floor={cfg.get('cooldown_seconds')}s)",
            f"Last trigger: {report.get('last_trigger') or 'never'}",
            f"Recent runs recorded: {len(report.get('recent_runs') or [])}",
        ]
        return "\n".join(lines)

    if report.get("skipped"):
        return (
            f"SwarmCNS Housekeep skipped ({report.get('status')}): "
            f"trigger={report.get('trigger')}, reason={report.get('skipped_reason')}"
        )

    s = report.get("summary") or {}
    lines = [
        f"SwarmCNS Housekeep ({report.get('mode')}, apply={report.get('apply')}, trigger={report.get('trigger')})",
        (
            f"Summary: tier1={s.get('tier1_candidates', 0)}, tier2={s.get('tier2_candidates', 0)}, "
            f"tier3={s.get('tier3_escalations', 0)}, applied={s.get('applied_count', 0)}, "
            f"cards_filed={s.get('cards_filed_count', 0)}, skipped_dups={s.get('skipped_duplicates_count', 0)}, "
            "deleted=0"
        ),
    ]
    for a in report.get("tier1_actions") or []:
        lines.append(f"  [TIER1:{a.get('verdict')}] {a.get('kind')} (count={a.get('count', 0)}, applied={a.get('applied')})")
    for c in report.get("tier2_cards") or []:
        lines.append(f"  [TIER2:{c.get('verdict')}] {c.get('housekeep_fingerprint')}: {c.get('title')}")
    for e in report.get("tier3_escalations") or []:
        lines.append(f"  [TIER3:{e.get('verdict')}] {e.get('code')} ({e.get('category')}): {e.get('summary')}")
    return "\n".join(lines)


def register_housekeep_subparser(subparsers: Any) -> Any:
    """Register the ``housekeep`` subcommand on an argparse subparsers object."""
    hk_p = subparsers.add_parser(
        "housekeep",
        help="opt-in $0 self-housekeeping (Tier 1 auto-do, Tier 2 deduped auto-card, Tier 3 escalate; zero deletions)",
    )
    hk_p.add_argument(
        "housekeep_action",
        nargs="?",
        choices=("run", "status"),
        default="run",
        help="run housekeeping (default) or inspect status",
    )
    hk_p.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    hk_p.add_argument("--dry-run", dest="dry_run", action="store_true", help="preview findings without mutating (default)")
    hk_p.add_argument("--apply", action="store_true", help="apply Tier 1 / Tier 2 actions permitted by config mode and gate")
    hk_p.add_argument("--mode", choices=HOUSEKEEP_MODES, default=None, help="override configured housekeeping mode")
    hk_p.add_argument("--trigger", choices=HOUSEKEEP_TRIGGERS, default="manual", help="trigger label (default: manual)")
    hk_p.add_argument("--respect-cooldown", dest="respect_cooldown", action="store_true", help="enforce cooldown on manual runs")
    hk_p.add_argument("--exclude-private", dest="exclude_private", action="store_true", help="exclude private streams/cards (PRIV-06)")
    hk_p.add_argument("--status", action="store_true", help="show housekeeping status and recent run summary")
    hk_p.add_argument("--strict", action="store_true", help="exit 1 if Tier 2/3 findings or errors remain")
    hk_p.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    return hk_p


def cmd_housekeep(args: Any, *, epic_mod: Any | None = None) -> int:
    """CLI handler for ``cns housekeep [status] [--dry-run | --apply] [--json] [--strict]``."""
    raw_repo = getattr(args, "repo", None)
    if raw_repo is not None:
        repo_root = Path(raw_repo).expanduser().resolve()
    elif epic_mod is not None and hasattr(epic_mod, "_resolve_cli_repo_root"):
        repo_root = epic_mod._resolve_cli_repo_root(None)
    else:
        repo_root = Path.cwd().resolve()

    if bool(getattr(args, "status", False)) or getattr(args, "housekeep_action", "run") == "status":
        st = get_housekeep_status(repo_root)
        if bool(getattr(args, "as_json", False)):
            print(json.dumps(st, indent=2))
        else:
            print(format_housekeep_report(st))
        return 0

    apply = bool(getattr(args, "apply", False)) and not bool(getattr(args, "dry_run", False))
    report = run_housekeep(
        repo_root,
        apply=apply,
        mode=getattr(args, "mode", None),
        trigger=str(getattr(args, "trigger", "manual") or "manual"),
        respect_cooldown=bool(getattr(args, "respect_cooldown", False)),
        exclude_private=bool(getattr(args, "exclude_private", False)),
    )
    if bool(getattr(args, "as_json", False)):
        print(json.dumps(report, indent=2))
    else:
        print(format_housekeep_report(report))

    if bool(getattr(args, "strict", False)):
        s = report.get("summary") or {}
        if not report.get("ok") or int(s.get("tier2_candidates") or 0) > 0 or int(s.get("tier3_escalations") or 0) > 0:
            return 1
    return 0 if report.get("ok", True) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    register_housekeep_subparser(sub)
    args = ap.parse_args(["housekeep", *(argv or [])] if not (argv and argv[0] == "housekeep") else argv)
    return cmd_housekeep(args)


__all__ = [
    "HOUSEKEEP_ACTION_TIERS",
    "HOUSEKEEP_AUTO_TRIGGERS",
    "HOUSEKEEP_GATE_VERDICTS",
    "HOUSEKEEP_MODES",
    "HOUSEKEEP_TRIGGERS",
    "HousekeepError",
    "HousekeepSecurityError",
    "cmd_housekeep",
    "evaluate_housekeep_action_gate",
    "format_housekeep_report",
    "get_housekeep_status",
    "housekeep_lock",
    "housekeep_lock_path",
    "housekeep_state_path",
    "main",
    "maybe_run_trigger",
    "register_housekeep_subparser",
    "run_housekeep",
]
