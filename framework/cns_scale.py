"""Tier-1 Scale Controller (``git_indexed`` 3-DB WAL Index + O_APPEND Card Events).

Zero-overhead invariant:
  - Importing this module does **NOT** import ``sqlite3``.
  - ``is_tier1_indexed()`` and ``should_emit_tier1_hint()`` are pure config/stat
    checks safe to call on Tier-0 ``git_plain`` repos.
  - ``cns_storage_sqlite`` is imported lazily ONLY when ``storage.mode: git_indexed``
    is active or an operator explicitly invokes ``enable_tier1`` / ``rebuild_index`` /
    ``scale_status``.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Mapping, Sequence

try:
    import cns_config  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]


TIER1_DIR_NAME = "tier1"
TIER1_MOUNT_ID = "tier1_index"
SCALE_RUNTIME_FILENAME = "scale_runtime.json"
DEFAULT_HINT_WORKTREES = 20
DEFAULT_HINT_CARDS = 250
DEFAULT_HINT_LOCK_WAIT_MS = 500.0
DEFAULT_CARD_EVENT_MAX_LINE_BYTES = 4096

# Zero-Config Ephemeral Runtime Auto-Scaling Thresholds (070_001_ADP §2)
TIER0_TO_1_AGENTS_THRESHOLD = 12
TIER0_TO_1_AGENTS_CONSECUTIVE_TICKS = 2
TIER0_TO_1_WORKTREES_THRESHOLD = 16
TIER0_TO_1_CARDS_THRESHOLD = 250
TIER0_TO_1_P95_LOCK_MS_THRESHOLD = 250.0

TIER1_TO_2_AGENTS_THRESHOLD = 120
TIER1_TO_2_SQLITE_BUSY_PCT_THRESHOLD = 8.0
TIER1_TO_2_CAS_RETRIES_PER_MIN_THRESHOLD = 15.0
TIER1_TO_2_TRAIN_DEPTH_THRESHOLD = 64

DEMOTE_HYSTERESIS_FACTOR = 0.4
DEMOTE_DWELL_SECONDS = 900.0

TIER_TO_STORAGE_MODE: dict[int, str] = {
    0: "git_plain",
    1: "git_indexed",
    2: "federated_refs",
}
STORAGE_MODE_TO_TIER: dict[str, int] = {
    "git_plain": 0,
    "git_indexed": 1,
    "federated_refs": 2,
}

# DynamicSurgeCeremonyGateMatrix.lean (#111): 3 x 3 x 2^6 = 576 states -> 8 outcomes
CEREMONY_LEVELS: tuple[str, ...] = (
    "c0_frontier_primitives",
    "c1_guided_dag",
    "c2_structured_scaffold",
)
SURGE_SPEND_BANDS: tuple[str, ...] = (
    "green",
    "amber",
    "red",
)
DYNAMIC_SURGE_CEREMONY_GATE_DECISIONS: tuple[str, ...] = (
    "deny_mechanical_floor_violation",
    "deny_depth_above_12",
    "emit_dossier_hold_for_human",
    "allow_autonomous_reframe",
    "deny_non_green_budget_surge",
    "allow_split_before_surge",
    "allow_ceremony_upshift",
    "allow_steady_dispatch",
)

_CEREMONY_ALIASES: dict[str, str] = {
    "c0": "c0_frontier_primitives",
    "c0_frontier_primitives": "c0_frontier_primitives",
    "frontier_primitives": "c0_frontier_primitives",
    "c1": "c1_guided_dag",
    "c1_guided_dag": "c1_guided_dag",
    "guided_dag": "c1_guided_dag",
    "c2": "c2_structured_scaffold",
    "c2_structured_scaffold": "c2_structured_scaffold",
    "structured_scaffold": "c2_structured_scaffold",
}

_SPEND_BAND_ALIASES: dict[str, str] = {
    "green": "green",
    "amber": "amber",
    "orange": "amber",
    "red": "red",
    "unknown": "red",
}

_HINT_EMITTED_KEYS: set[str] = set()


def normalize_ceremony_level(ceremony_level: str) -> str:
    """Normalize a ceremony level identifier to one of ``CEREMONY_LEVELS``."""
    raw = str(ceremony_level or "").strip().lower()
    norm = _CEREMONY_ALIASES.get(raw)
    if norm is None:
        raise ValueError(
            f"Invalid ceremony_level {ceremony_level!r}; expected one of {', '.join(CEREMONY_LEVELS)}"
        )
    return norm


def normalize_surge_spend_band(spend_band: str) -> str:
    """Normalize a spend band identifier to one of ``SURGE_SPEND_BANDS``."""
    raw = str(spend_band or "").strip().lower()
    norm = _SPEND_BAND_ALIASES.get(raw)
    if norm is None:
        raise ValueError(
            f"Invalid spend_band {spend_band!r}; expected one of {', '.join(SURGE_SPEND_BANDS)}"
        )
    return norm


def evaluate_dynamic_surge_ceremony_gate(
    ceremony_level: str,
    spend_band: str,
    mechanical_gates_valid: bool,
    depth_within_ceiling_12: bool,
    impossibility_triggered: bool,
    autonomous_reframe_mandate: bool,
    surge_triggered: bool,
    subtree_stall_detected: bool,
) -> str:
    """Pure 576-state (3 x 3 x 2^6 -> 8 outcomes) finite gate mirroring ``DynamicSurgeCeremonyGateMatrix.lean`` (#111).

    Invariants proved across all 576 states:
      1. ``asymmetric_ceremony_never_lowers_mechanical_gates``: ceremony levels modulate
         prompt/decomposition upshifts only and never flip any denied state into an allowed state.
      2. ``depth_above_12_blocked``: ``depth_within_ceiling_12=False`` is always denied.
      3. ``hold_for_human_emits_dossier_without_auto_reframe``: ``impossibility_triggered=True``
         under ``autonomous_reframe_mandate=False`` (``hold_for_human`` / ``draft_only``) emits
         the Impossibility & Goal-Reframing Dossier and holds without autonomous reframing.
      4. ``non_green_budget_blocks_surge``: ``spend_band != 'green'`` blocks fleet surge
         reallocation and autonomous sibling reframing unconditionally.
    """
    norm_ceremony = normalize_ceremony_level(ceremony_level)
    norm_band = normalize_surge_spend_band(spend_band)

    if not bool(mechanical_gates_valid):
        return "deny_mechanical_floor_violation"
    if not bool(depth_within_ceiling_12):
        return "deny_depth_above_12"
    if bool(impossibility_triggered):
        if bool(autonomous_reframe_mandate) and norm_band == "green":
            return "allow_autonomous_reframe"
        return "emit_dossier_hold_for_human"
    if bool(surge_triggered):
        if norm_band == "green":
            return "allow_split_before_surge"
        return "deny_non_green_budget_surge"
    if norm_band == "red":
        return "deny_non_green_budget_surge"
    if bool(subtree_stall_detected) and norm_ceremony != "c2_structured_scaffold":
        return "allow_ceremony_upshift"
    return "allow_steady_dispatch"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def card_event_bucket(card_id: str) -> str:
    """Return deterministic 2-hex-char shard bucket for a card ID."""
    digest = hashlib.sha256(str(card_id or "").encode("utf-8")).hexdigest()
    return digest[:2]


def card_event_log_relpath(epic_meta_rel: str, card_id: str) -> str:
    """Return canonical sharded event log relative path for ``card_id``."""
    base = str(epic_meta_rel or "_cns").strip("/")
    safe_id = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(card_id or "card"))
    return f"{base}/events/cards/{card_event_bucket(safe_id)}/{safe_id}.jsonl"


def _tier1_db_dir(repo_root: Path) -> Path:
    local_dir = cns_config.resolve_repo_state_dir(repo_root, ".cns-local", for_write=True)
    return local_dir / TIER1_DIR_NAME


def _effective_cfg(repo_root: Path, cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(cfg, Mapping):
        return dict(cfg)
    cfg_path = cns_config.resolve_repo_config_file(repo_root)
    if cfg_path is not None:
        try:
            loaded = cns_config.load_repo_config(path=cfg_path)
            if isinstance(loaded, dict):
                return loaded
        except Exception:  # noqa: BLE001
            pass
    return {}


def _scale_runtime_path(repo_root: Path, *, for_write: bool = False) -> Path:
    local_dir = cns_config.resolve_repo_state_dir(repo_root, ".cns-local", for_write=for_write)
    return local_dir / SCALE_RUNTIME_FILENAME


def _is_storage_mode_pinned(cfg: Mapping[str, Any] | None) -> bool:
    """Return True only when ``storage.mode`` is explicitly pinned in repository config."""
    if not isinstance(cfg, Mapping):
        return False
    raw_storage = cfg.get("storage")
    if not isinstance(raw_storage, Mapping):
        return False
    if raw_storage.get("auto_scale") is True or raw_storage.get("pinned") is False:
        return False
    if raw_storage.get("pinned") is True or raw_storage.get("auto_scale") is False:
        return True
    raw_mode = raw_storage.get("mode")
    if isinstance(raw_mode, str) and raw_mode.strip() in STORAGE_MODE_TO_TIER:
        return True
    return False


def _read_runtime_overlay_fast(repo_root: Path) -> dict[str, Any] | None:
    """Fast stat-guarded read of ``.cns-local/scale_runtime.json`` (0 bytes read when absent)."""
    rpath = _scale_runtime_path(repo_root, for_write=False)
    if not rpath.is_file() or rpath.is_symlink():
        return None
    raw = _spi_read_text(repo_root, rpath)
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return dict(parsed) if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def effective_storage_mode(repo_root: Path | str, *, cfg: Mapping[str, Any] | None = None) -> str:
    """Resolve effective storage mode honoring unpinned ``.cns-local/scale_runtime.json`` overlay."""
    root = Path(repo_root).expanduser().resolve()
    eff = _effective_cfg(root, cfg)
    scfg = cns_config.load_storage_config(eff)
    cfg_mode = str(scfg.get("mode", "git_plain"))
    if _is_storage_mode_pinned(eff):
        return cfg_mode
    overlay = _read_runtime_overlay_fast(root)
    if overlay is not None:
        ov_mode = str(overlay.get("mode") or "").strip()
        if ov_mode in STORAGE_MODE_TO_TIER:
            return ov_mode
        raw_tier = overlay.get("tier")
        if isinstance(raw_tier, int) and not isinstance(raw_tier, bool) and raw_tier in TIER_TO_STORAGE_MODE:
            return TIER_TO_STORAGE_MODE[raw_tier]
    return cfg_mode


def effective_scale_tier(repo_root: Path | str, *, cfg: Mapping[str, Any] | None = None) -> int:
    """Return effective integer scale tier (``0``, ``1``, or ``2``) without importing ``sqlite3``."""
    mode = effective_storage_mode(repo_root, cfg=cfg)
    return STORAGE_MODE_TO_TIER.get(mode, 0)


def is_tier1_indexed(repo_root: Path | str, *, cfg: Mapping[str, Any] | None = None) -> bool:
    """Return True iff effective storage mode is ``git_indexed`` or ``federated_refs`` (zero ``sqlite3`` import)."""
    return effective_storage_mode(repo_root, cfg=cfg) in ("git_indexed", "federated_refs")


def should_emit_tier1_hint(
    repo_root: Path | str,
    *,
    active_worktrees: int = 0,
    card_count: int = 0,
    lock_wait_ms: float = 0.0,
    cfg: Mapping[str, Any] | None = None,
    once_per_process: bool = True,
) -> str | None:
    """Return a single non-blocking Tier-1 hint when scale thresholds are exceeded."""
    root = Path(repo_root).expanduser().resolve()
    eff = _effective_cfg(root, cfg)
    scfg = cns_config.load_storage_config(eff)
    if effective_storage_mode(root, cfg=eff) != "git_plain":
        return None
    wt_thr = int(scfg.get("hint_worktrees_threshold", DEFAULT_HINT_WORKTREES))
    card_thr = int(scfg.get("hint_cards_threshold", DEFAULT_HINT_CARDS))
    wait_thr = float(scfg.get("hint_lock_wait_ms", DEFAULT_HINT_LOCK_WAIT_MS))

    reasons: list[str] = []
    if active_worktrees > wt_thr:
        reasons.append(f"{active_worktrees} active worktrees (>{wt_thr})")
    if card_count > card_thr:
        reasons.append(f"{card_count} cards (>{card_thr})")
    if lock_wait_ms > wait_thr:
        reasons.append(f"{lock_wait_ms:.0f}ms lock wait (>{wait_thr:.0f}ms)")
    if not reasons:
        return None

    dedup_key = f"{root}"
    if once_per_process:
        if dedup_key in _HINT_EMITTED_KEYS:
            return None
        _HINT_EMITTED_KEYS.add(dedup_key)

    return (
        f"HINT: Detected {', '.join(reasons)}. Consider opting into Tier-1 indexed storage "
        "via `cns scale enable --tier git_indexed` (zero overhead to revert via "
        "`cns scale export-plain`)."
    )


def _loaded_ext_module_if_active(cfg: Mapping[str, Any]) -> Any | None:
    """Return ``cns_extensions`` ONLY when configured or already loaded with active projection sinks.

    Guarantees ZERO ``cns_extensions`` / ``importlib.metadata`` / ``sqlite3`` overhead on Tier-0 repos.
    """
    ext_cfg = cfg.get("extensions") if isinstance(cfg, Mapping) else None
    storage_cfg = cfg.get("storage") if isinstance(cfg, Mapping) else None
    cfg_requests_sinks = bool(
        (isinstance(storage_cfg, Mapping) and storage_cfg.get("projection_sinks"))
        or (isinstance(ext_cfg, Mapping) and ext_cfg.get("enabled") is True and ext_cfg.get("projection_sinks"))
    )
    loaded = sys.modules.get("cns_extensions") or sys.modules.get(f"{__package__}.cns_extensions" if __package__ else "")
    if loaded is None and not cfg_requests_sinks:
        return None
    if loaded is None:
        if __package__:
            from . import cns_extensions as loaded
        else:  # pragma: no cover - direct framework/ import path
            import cns_extensions as loaded  # type: ignore[no-redef]
    try:
        if not loaded.has_projection_sinks():
            return None
    except Exception:  # noqa: BLE001
        return None
    return loaded


def _projection_policy_from_cfg(cfg: Mapping[str, Any], *, mount_id: str | None = None) -> tuple[bool, Sequence[str] | None]:
    """Resolve ``(allow_plaintext_disk_index, manifest_metadata_allowlist)`` fail-closed."""
    storage_cfg = cfg.get("storage") if isinstance(cfg, Mapping) else None
    if not isinstance(storage_cfg, Mapping):
        return (True, None)
    allow_plain = bool(storage_cfg.get("allow_plaintext_disk_index", True))
    raw_allowlist = storage_cfg.get("projection_metadata_allowlist")
    if mount_id and isinstance(storage_cfg.get("mounts"), Mapping):
        mspec = storage_cfg["mounts"].get(mount_id)
        if isinstance(mspec, Mapping):
            if "allow_plaintext_disk_index" in mspec:
                allow_plain = allow_plain and bool(mspec.get("allow_plaintext_disk_index"))
            if mspec.get("projection_metadata_allowlist") is not None:
                raw_allowlist = mspec.get("projection_metadata_allowlist")
    return (allow_plain, raw_allowlist)


def dispatch_projection_sync(
    repo_root: Path | str,
    op: str,
    *,
    scope_id: str,
    entity_id: str = "",
    record: Mapping[str, Any] | None = None,
    records: Sequence[Mapping[str, Any]] | None = None,
    source_ref: Any = None,
    mount_id: str | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Dispatch an incremental or rebuild read-only projection notification ONLY when configured."""
    root = Path(repo_root).expanduser().resolve()
    eff = _effective_cfg(root, cfg)
    ext_mod = _loaded_ext_module_if_active(eff)
    if ext_mod is None:
        return None
    allow_plain, meta_allowlist = _projection_policy_from_cfg(eff, mount_id=mount_id)
    event: dict[str, Any] = {
        "op": op,
        "scope_id": scope_id,
        "entity_id": entity_id,
        "record": dict(record or {}),
        "records": [dict(r) for r in (records or ())],
        "source_ref": source_ref,
    }
    return ext_mod.dispatch_projection_event(
        event,
        repo_root=root,
        source_allow_plaintext_disk_index=allow_plain,
        manifest_metadata_allowlist=meta_allowlist,
    )


def _effective_non_content_allowlist(
    raw_allowlist: Sequence[str] | None,
) -> tuple[str, ...]:
    """Return validated non-content metadata allowlist (fail-closed)."""
    if __package__:
        from . import cns_storage as _cns_storage
    else:  # pragma: no cover - direct framework/ import path
        import cns_storage as _cns_storage  # type: ignore[no-redef]
    if raw_allowlist is not None:
        return _cns_storage.validate_projection_metadata_allowlist(raw_allowlist)
    return tuple(sorted(_cns_storage.DEFAULT_ALLOWED_NON_CONTENT_METADATA_FIELDS))


def _filter_non_content_metadata(
    record: Mapping[str, Any] | None,
    allowlist: Sequence[str] | None,
) -> dict[str, Any]:
    """Strip ``record`` strictly to validated non-content allowlisted metadata fields."""
    if __package__:
        from . import cns_storage as _cns_storage
    else:  # pragma: no cover - direct framework/ import path
        import cns_storage as _cns_storage  # type: ignore[no-redef]
    eff_allow = _effective_non_content_allowlist(allowlist)
    return _cns_storage.filter_projection_record_metadata(dict(record or {}), eff_allow)


_IN_MEMORY_TIER1_POOL: dict[tuple[str, str], Any] = {}
_IN_MEMORY_TIER1_LOCK = threading.Lock()
_IN_MEMORY_TIER1_POOL_MAX = 32


def clear_in_memory_tier1_pool(repo_root: Path | str | None = None) -> None:
    """Close and evict pooled ``:memory:`` Tier-1 stores (for ``allow_plaintext_disk_index=False`` repos)."""
    target_real = os.path.realpath(os.path.expanduser(os.fspath(repo_root))) if repo_root is not None else None
    to_close: list[Any] = []
    with _IN_MEMORY_TIER1_LOCK:
        for key in list(_IN_MEMORY_TIER1_POOL.keys()):
            if target_real is None or key[0] == target_real:
                to_close.append(_IN_MEMORY_TIER1_POOL.pop(key))
    for st in to_close:
        try:
            st.close()
        except Exception:  # noqa: BLE001
            pass


def _release_tier1_store(store: Any) -> None:
    """Release a Tier-1 store handle without destroying pooled ``:memory:`` indices."""
    if not bool(getattr(store, "_pooled_in_memory", False)):
        store.close()


def _open_tier1_store(
    repo_root: Path,
    *,
    cfg: Mapping[str, Any] | None = None,
    mount_id: str | None = None,
) -> Any:
    """Lazily open the Tier-1 3-DB WAL ``SqliteLocalStore`` under ``.cns-local/tier1/`` (or pooled ``:memory:``)."""
    if __package__:
        from . import cns_storage_sqlite
    else:  # pragma: no cover - direct framework/ import path
        import cns_storage_sqlite  # type: ignore[no-redef]

    eff = _effective_cfg(repo_root, cfg)
    scfg = cns_config.load_storage_config(eff)
    eff_mid = mount_id or TIER1_MOUNT_ID
    allow_plain, _meta_allowlist = _projection_policy_from_cfg(eff, mount_id=eff_mid)
    in_memory = not allow_plain
    if in_memory:
        pool_key = (os.path.realpath(os.path.expanduser(os.fspath(repo_root))), str(eff_mid))
        with _IN_MEMORY_TIER1_LOCK:
            existing = _IN_MEMORY_TIER1_POOL.get(pool_key)
            if existing is not None:
                return existing
            if len(_IN_MEMORY_TIER1_POOL) >= _IN_MEMORY_TIER1_POOL_MAX:
                oldest_key, oldest_st = next(iter(_IN_MEMORY_TIER1_POOL.items()))
                del _IN_MEMORY_TIER1_POOL[oldest_key]
                try:
                    oldest_st.close()
                except Exception:  # noqa: BLE001
                    pass
            mem_store = cns_storage_sqlite.SqliteLocalStore(
                mount_id=TIER1_MOUNT_ID,
                repo_root=repo_root,
                db_dir=None,
                default_scope="repo_private",
                allow_plaintext_disk_index=False,
                in_memory=True,
                max_retry_attempts=int(scfg.get("sqlite_max_retry_attempts", 4)),
                retry_min_s=float(scfg.get("sqlite_retry_min_ms", 25)) / 1000.0,
                retry_max_s=float(scfg.get("sqlite_retry_max_ms", 150)) / 1000.0,
                busy_timeout_ms=int(scfg.get("sqlite_busy_timeout_ms", 5000)),
                fsync_mode=str(scfg.get("fsync_mode", "strict")),
            )
            setattr(mem_store, "_pooled_in_memory", True)
            _IN_MEMORY_TIER1_POOL[pool_key] = mem_store
            return mem_store

    db_dir = _tier1_db_dir(repo_root)
    return cns_storage_sqlite.SqliteLocalStore(
        mount_id=TIER1_MOUNT_ID,
        repo_root=repo_root,
        db_dir=db_dir,
        default_scope="repo_private",
        allow_plaintext_disk_index=allow_plain,
        in_memory=False,
        max_retry_attempts=int(scfg.get("sqlite_max_retry_attempts", 4)),
        retry_min_s=float(scfg.get("sqlite_retry_min_ms", 25)) / 1000.0,
        retry_max_s=float(scfg.get("sqlite_retry_max_ms", 150)) / 1000.0,
        busy_timeout_ms=int(scfg.get("sqlite_busy_timeout_ms", 5000)),
        fsync_mode=str(scfg.get("fsync_mode", "strict")),
    )


def append_card_event_o_append(
    epic_root: Path | str,
    card_id: str,
    event: Mapping[str, Any],
    *,
    fsync_mode: str = "strict",
) -> Path:
    """Append a compact (<= 4 KiB) single-line JSONL event using POSIX ``O_APPEND``."""
    ep_root = Path(epic_root).expanduser().resolve()
    meta_dir = cns_config.resolve_epic_meta_dir(ep_root)
    rel = card_event_log_relpath(meta_dir.name, card_id)
    target = ep_root / rel

    payload_obj = dict(event)
    payload_obj.setdefault("card_id", str(card_id))
    payload_obj.setdefault("ts", _utc_now_iso())
    line = (json.dumps(payload_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    if len(line) > DEFAULT_CARD_EVENT_MAX_LINE_BYTES:
        raise ValueError(
            f"Card event line exceeds {DEFAULT_CARD_EVENT_MAX_LINE_BYTES} bytes ({len(line)} bytes) for {card_id}"
        )

    if __package__:
        from . import cns_storage_git
    else:  # pragma: no cover - direct framework/ import path
        import cns_storage_git  # type: ignore[no-redef]

    cns_storage_git.fast_o_append_line(target, line, fsync_mode=fsync_mode)
    return target


def _spi_read_text(repo_root: Path, path: Path) -> str | None:
    """Read a repo-confined UTF-8 text artifact through ``GitPlainStore`` (zero raw file IO)."""
    if __package__:
        from . import cns_storage, cns_storage_git
    else:  # pragma: no cover - direct framework/ import path
        import cns_storage  # type: ignore[no-redef]
        import cns_storage_git  # type: ignore[no-redef]

    try:
        rel = path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return None
    store = cns_storage_git.get_git_plain_store(repo_root)
    ref = cns_storage.ObjRef(cns_storage.DEFAULT_BACKEND, cns_storage.DEFAULT_MOUNT, rel)
    viewer = cns_storage.ViewerContext(
        viewer_id="cns_scale",
        visible=frozenset(
            {
                cns_storage.SCOPE_PUBLIC,
                cns_storage.SCOPE_REPO_PRIVATE,
                cns_storage.SCOPE_LOCAL_PRIVATE,
            }
        ),
    )
    try:
        res = store.read(ref, viewer=viewer)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(res, cns_storage.Readable):
        raw = res.content
        return raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    return None


def _spi_write_text(
    repo_root: Path,
    path: Path,
    text: str,
    *,
    scope_id: str | None = None,
    mode: int | None = None,
) -> None:
    """Write a repo-confined UTF-8 text artifact through ``GitPlainStore.write_cas()``."""
    if __package__:
        from . import cns_storage, cns_storage_git
    else:  # pragma: no cover - direct framework/ import path
        import cns_storage  # type: ignore[no-redef]
        import cns_storage_git  # type: ignore[no-redef]

    rel = path.resolve().relative_to(repo_root.resolve()).as_posix()
    store = cns_storage_git.get_git_plain_store(repo_root)
    ref = cns_storage.ObjRef(cns_storage.DEFAULT_BACKEND, cns_storage.DEFAULT_MOUNT, rel)
    write_kwargs: dict[str, Any] = {
        "expected_version": cns_storage.UNCONDITIONAL,
        "scope_id": scope_id or cns_storage.SCOPE_REPO_PRIVATE,
    }
    if mode is not None:
        write_kwargs["mode"] = int(mode)
    store.write_cas(ref, text, **write_kwargs)


def _update_repo_config_storage(
    repo_root: Path,
    *,
    mode: str,
    fsync_mode: str | None = None,
) -> Path:
    """Safely update ``storage.mode`` (and optional ``storage.fsync_mode``) in repo config YAML."""
    import yaml

    cfg_path = cns_config.resolve_repo_config_file(repo_root)
    if cfg_path is None:
        cfg_path = repo_root / "cns" / "cns_repo_config.yaml"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {}
    else:
        raw_text = _spi_read_text(repo_root, cfg_path) or ""
        loaded = cns_config.yaml_safe_load(raw_text) if raw_text.strip() else {}
        data = dict(loaded) if isinstance(loaded, dict) else {}

    storage = dict(data.get("storage")) if isinstance(data.get("storage"), dict) else {}
    storage["mode"] = mode
    if fsync_mode is not None:
        storage["fsync_mode"] = fsync_mode
    data["storage"] = storage

    # Validate before persisting
    errs = cns_config.validate_storage_config(data)
    if errs:
        raise ValueError(f"Invalid storage config update: {'; '.join(errs)}")

    _spi_write_text(
        repo_root,
        cfg_path,
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
    )
    return cfg_path


def _is_tombstoned_epic_dir(ep_dir: Path) -> bool:
    """Return True if ``ep_dir`` carries a ``relocated_to.json`` tombstone or opaque relocated marker."""
    meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
    if (meta_dir / "relocated_to.json").is_file():
        return True
    reloc = meta_dir / ".relocating_to.json"
    if reloc.is_file() and not reloc.is_symlink():
        try:
            txt = _spi_read_text(ep_dir, reloc)
            if txt:
                raw = json.loads(txt)
                if isinstance(raw, dict) and raw.get("state") in ("relocated", "relocated_opaque"):
                    return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _repo_default_scope_policy(repo_root: Path) -> tuple[str, dict[str, Any], list[Any], Any]:
    """Return ``(default_scope, policy, configured_streams, privacy_mod)``."""
    try:
        if __package__:
            from . import cns_privacy as priv_mod
        else:  # pragma: no cover
            import cns_privacy as priv_mod  # type: ignore[no-redef]
        policy = priv_mod.load_privacy_policy(repo_root)
        streams = priv_mod._load_all_configured_streams(repo_root)
        posture = str(policy.get("repo_posture") or "").strip().lower()
        return ("public" if posture == "public" else "repo_private", policy, streams, priv_mod)
    except Exception:  # noqa: BLE001
        return ("repo_private", {}, [], None)


def _discover_epic_dirs(repo_root: Path, *, epics: Sequence[str] | None = None) -> list[Path]:
    """Discover non-tombstoned epic directories containing ``_cns/EPIC.md`` or ``_eos/EPIC.md``."""
    filter_set = {str(e).strip() for e in (epics or []) if str(e).strip()}
    specs_root = repo_root / "specs"
    candidates: list[Path] = []
    if specs_root.is_dir():
        for entry in sorted(specs_root.iterdir()):
            if not entry.is_dir():
                continue
            if filter_set and entry.name not in filter_set:
                continue
            if _is_tombstoned_epic_dir(entry):
                continue
            meta_dir = cns_config.resolve_epic_meta_dir(entry)
            if (meta_dir / "EPIC.md").is_file():
                candidates.append(entry)
    return candidates


def _parse_front_matter_minimal(text: str) -> dict[str, Any]:
    """Parse YAML front matter from a canonical card Markdown file."""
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


def _is_valid_scope_token(scope: str) -> bool:
    if not scope:
        return False
    try:
        if __package__:
            from . import cns_storage
        else:  # pragma: no cover - direct framework/ import path
            import cns_storage  # type: ignore[no-redef]
        return bool(cns_storage.is_valid_scope_id(scope))
    except Exception:  # noqa: BLE001
        if scope in ("public", "repo_private", "local_private"):
            return True
        return any(scope.startswith(p) and len(scope) > len(p) for p in ("mount:", "tenant:", "stream:"))


def _stricter_scope_pair(scope_a: str, scope_b: str) -> str:
    if scope_a == scope_b:
        return scope_a
    if scope_a == "local_private" or scope_b == "local_private":
        return "local_private"
    rank = {"public": 0, "repo_private": 1, "local_private": 2}
    a_core = scope_a in rank
    b_core = scope_b in rank
    if a_core and b_core:
        return scope_a if rank[scope_a] >= rank[scope_b] else scope_b
    if a_core and not b_core:
        return scope_b
    if b_core and not a_core:
        return scope_a
    return "local_private"


def _infer_card_scope(
    meta: Mapping[str, Any],
    *,
    epic_meta: Mapping[str, Any] | None = None,
    epic_is_private: bool = False,
    default_scope: str = "repo_private",
    mount_default_scope: str | None = None,
) -> str:
    """Resolve card ``scope_id`` honoring ``scope_id``, ``visibility``, privacy flags, and epic floor.

    Preserves custom isolated scopes (``tenant:*``, ``mount:*``, ``stream:*``) verbatim
    without clamping them down to ``repo_private``, and fails closed to ``local_private``
    on unknown/invalid values.
    """
    def _from_mapping(m: Mapping[str, Any]) -> str | None:
        raw_scope = str(m.get("scope_id") or "").strip()
        if raw_scope and raw_scope.lower() not in ("null", "none", "~"):
            if _is_valid_scope_token(raw_scope):
                return raw_scope
            return "local_private"
        if bool(m.get("local_private")) or bool(m.get("private")) or bool(m.get("is_private")):
            return "local_private"
        raw_vis = m.get("visibility")
        if raw_vis is True:
            return "local_private"
        if isinstance(raw_vis, str) and raw_vis.strip():
            vis = raw_vis.strip().lower()
            if vis in ("private", "local_private", "internal"):
                return "local_private"
            if vis in ("repo_private", "tracked"):
                return "repo_private"
            if vis == "public":
                return "public"
            if _is_valid_scope_token(vis):
                return vis
            return "local_private"
        return None

    card_scope = _from_mapping(meta)
    ep_scope = _from_mapping(epic_meta) if isinstance(epic_meta, Mapping) else None
    if epic_is_private:
        ep_floor = "local_private"
    elif ep_scope is not None:
        ep_floor = ep_scope
    else:
        ep_floor = default_scope
    if mount_default_scope and _is_valid_scope_token(mount_default_scope):
        ep_floor = _stricter_scope_pair(ep_floor, mount_default_scope)

    if card_scope is None:
        return ep_floor
    return _stricter_scope_pair(card_scope, ep_floor)


def _parse_iso_epoch(raw: Any) -> int:
    text = str(raw or "").strip()
    if not text:
        return 0
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return 0


def _count_active_worktrees(repo_root: Path) -> int:
    """Count active linked worktrees via ``.git/worktrees``, ``worktree_lineage.json``, and ``.cns-worktrees`` (O(W), 0 subprocesses)."""
    root_real = os.path.realpath(os.path.expanduser(os.fspath(repo_root)))
    active_paths: set[str] = set()
    seen_git_wt_names: set[str] = set()
    extra_git_wt_entries: set[str] = set()

    def _record_dir(cand: Path) -> None:
        try:
            if not cand.is_dir():
                return
            creal = os.path.realpath(os.fspath(cand))
        except OSError:
            return
        if creal != root_real:
            active_paths.add(creal)
            seen_git_wt_names.add(cand.name)
            seen_git_wt_names.add(Path(creal).name)

    # 1. In-repo .cns-worktrees/* directories
    wt_root = repo_root / ".cns-worktrees"
    if wt_root.is_dir():
        try:
            for p in wt_root.iterdir():
                _record_dir(p)
        except OSError:
            pass

    # 2. Sibling/managed worktrees recorded in .cns-local/worktree_lineage.json (or .eos-local/)
    local_dir = cns_config.resolve_repo_state_dir(repo_root, ".cns-local", for_write=False)
    lineage_file = local_dir / "worktree_lineage.json"
    if lineage_file.is_file() and not lineage_file.is_symlink():
        raw_lin = _spi_read_text(repo_root, lineage_file)
        if raw_lin:
            try:
                lin_doc = json.loads(raw_lin)
                wt_map = lin_doc.get("worktrees") if isinstance(lin_doc, Mapping) else None
                if isinstance(wt_map, Mapping):
                    for raw_key, rec in wt_map.items():
                        p_str = ""
                        if isinstance(rec, Mapping) and rec.get("path"):
                            p_str = str(rec["path"]).strip()
                        elif isinstance(raw_key, str):
                            p_str = raw_key.strip()
                        if p_str:
                            _record_dir(Path(p_str))
            except (ValueError, TypeError):
                pass

    # 3. Linked Git worktrees registered under <git_common_dir>/worktrees/*
    dot_git = repo_root / ".git"
    git_common_dir: Path | None = None
    if dot_git.is_dir() and not dot_git.is_symlink():
        git_common_dir = dot_git
    elif dot_git.is_file() and not dot_git.is_symlink():
        raw_git_ptr = _spi_read_text(repo_root, dot_git) or ""
        for ln in raw_git_ptr.splitlines():
            if ln.lower().startswith("gitdir:"):
                raw_gd = ln.split(":", 1)[1].strip()
                gd_path = Path(raw_gd) if Path(raw_gd).is_absolute() else (repo_root / raw_gd)
                try:
                    gd_res = gd_path.resolve()
                except OSError:
                    gd_res = None
                if gd_res is not None:
                    if gd_res.parent.name == "worktrees":
                        git_common_dir = gd_res.parent.parent
                    else:
                        git_common_dir = gd_res
                break

    if git_common_dir is not None:
        git_wt_dir = git_common_dir / "worktrees"
        if git_wt_dir.is_dir() and not git_wt_dir.is_symlink():
            try:
                for entry in git_wt_dir.iterdir():
                    if not entry.is_dir() or entry.is_symlink():
                        continue
                    if not (entry / "gitdir").is_file():
                        continue
                    if entry.name in seen_git_wt_names:
                        continue
                    matched_disk = False
                    for sib_cand in (repo_root.parent / entry.name, wt_root / entry.name):
                        if sib_cand.is_dir():
                            _record_dir(sib_cand)
                            matched_disk = True
                            break
                    if not matched_disk:
                        extra_git_wt_entries.add(entry.name)
            except OSError:
                pass

    return len(active_paths) + len(extra_git_wt_entries)


def rebuild_index(
    repo_root: Path | str,
    *,
    epics: Sequence[str] | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Rebuild the 3-DB WAL Tier-1 index deterministically from Git files + board logs."""
    root = Path(repo_root).expanduser().resolve()
    eff = _effective_cfg(root, cfg)
    ext_mod = _loaded_ext_module_if_active(eff)
    proj_records_by_scope: dict[str, list[dict[str, Any]]] | None = {} if ext_mod is not None else None
    proj_restricted_mount_by_scope: dict[str, str] = {}
    store = _open_tier1_store(root, cfg=eff)
    cards_indexed = 0
    edges_indexed = 0
    events_indexed = 0
    leases_indexed = 0
    presence_indexed = 0
    epics_seen: list[str] = []
    store_is_in_memory = bool(getattr(store, "in_memory", False))

    if __package__:
        from . import cns_storage as _cns_storage
    else:  # pragma: no cover - direct framework/ import path
        import cns_storage as _cns_storage  # type: ignore[no-redef]

    repo_default_scope, policy, configured_streams, priv_mod = _repo_default_scope_policy(root)
    filter_set = {str(e).strip() for e in (epics or []) if str(e).strip()}
    registry = _cns_storage.StoreRegistry.for_repo(root)

    try:
        epic_sources: dict[str, str] = {}
        # 1. Default mount non-tombstoned epics
        for ep_dir in _discover_epic_dirs(root, epics=epics):
            ep_id = ep_dir.name
            bound_mid = registry.mount_for_epic(ep_id)
            if bound_mid and bound_mid != _cns_storage.DEFAULT_MOUNT and registry.has_mount(bound_mid):
                continue
            epic_sources[ep_id] = _cns_storage.DEFAULT_MOUNT

        # 2. Bound / relocated epics across non-default storage.mounts
        for mid in registry.list_mounts():
            if mid == _cns_storage.DEFAULT_MOUNT:
                continue
            mreg = registry.get_mount(mid)
            m_viewer = _cns_storage.ViewerContext.create(
                viewer_id="cns_scale",
                visible=frozenset(_cns_storage.CORE_SCOPE_TIERS) | {mreg.default_scope},
            )
            for bound_ep in getattr(mreg, "epics", ()) or ():
                ep_name = str(bound_ep).strip()
                if not ep_name or (filter_set and ep_name not in filter_set):
                    continue
                epic_sources[ep_name] = mid
            try:
                mount_entries = mreg.provider.list_refs("specs", viewer=m_viewer, recursive=True)
            except Exception:  # noqa: BLE001
                mount_entries = []
            for entry in mount_entries:
                lkey = str(getattr(entry.ref, "logical_key", "") or "")
                parts = lkey.split("/")
                if (
                    len(parts) >= 4
                    and parts[0] == "specs"
                    and parts[2] in ("_cns", "_eos")
                    and parts[3] == "EPIC.md"
                ):
                    ep_name = parts[1].strip()
                    if not ep_name or (filter_set and ep_name not in filter_set):
                        continue
                    # Skip tombstoned copy on non-authoritative mount
                    m_root = getattr(mreg, "root_path", None)
                    if m_root is not None and _is_tombstoned_epic_dir(Path(m_root) / "specs" / ep_name):
                        continue
                    if ep_name not in epic_sources or epic_sources[ep_name] == _cns_storage.DEFAULT_MOUNT:
                        epic_sources[ep_name] = mid

        if not epics:
            store.clear_card_index()
        for ep_id in sorted(epic_sources.keys()):
            mount_id = epic_sources[ep_id]
            mreg = registry.get_mount(mount_id)
            m_viewer = _cns_storage.ViewerContext.create(
                viewer_id="cns_scale",
                visible=frozenset(_cns_storage.CORE_SCOPE_TIERS) | {mreg.default_scope},
            )
            m_root = getattr(mreg, "root_path", None)
            ep_disk_dir = (Path(m_root) / "specs" / ep_id) if m_root is not None else (root / "specs" / ep_id)
            try:
                ep_entries = mreg.provider.list_refs(f"specs/{ep_id}", viewer=m_viewer, recursive=True)
            except Exception:  # noqa: BLE001
                ep_entries = []
            if not ep_entries:
                continue

            epics_seen.append(ep_id)
            ep_fm: dict[str, Any] = {}
            work_entries: list[tuple[str, Any]] = []
            event_entries: list[tuple[str, Any]] = []
            has_relocated_tombstone = False
            for entry in ep_entries:
                lkey = str(getattr(entry.ref, "logical_key", "") or "")
                parts = lkey.split("/")
                if len(parts) == 4 and parts[2] in ("_cns", "_eos") and parts[3] == "relocated_to.json":
                    has_relocated_tombstone = True
                    break
                if len(parts) == 4 and parts[2] in ("_cns", "_eos") and parts[3] == "EPIC.md":
                    try:
                        res = mreg.provider.read(entry.ref, viewer=m_viewer)
                        if isinstance(res, _cns_storage.Readable):
                            ep_fm = _parse_front_matter_minimal(res.as_text())
                    except Exception:  # noqa: BLE001
                        pass
                elif (
                    len(parts) == 5
                    and parts[2] in ("_cns", "_eos")
                    and parts[3] == "work"
                    and parts[4].endswith(".md")
                ):
                    work_entries.append((parts[4], entry.ref))
                elif (
                    len(parts) >= 6
                    and parts[2] in ("_cns", "_eos")
                    and parts[3] == "events"
                    and parts[4] == "cards"
                    and lkey.endswith(".jsonl")
                ):
                    event_entries.append((parts[-1], entry.ref))

            if has_relocated_tombstone:
                epics_seen.pop()
                continue

            ep_is_priv = bool(cns_config._is_private_epic_root(ep_disk_dir, repo_root=root))
            if not ep_is_priv and priv_mod is not None:
                try:
                    ep_is_priv = bool(
                        priv_mod.is_epic_in_private_stream(
                            root, ep_disk_dir, policy=policy, configured_streams=configured_streams
                        )
                    )
                except Exception:  # noqa: BLE001
                    ep_is_priv = False
            mount_def_scope = (
                str(mreg.default_scope) if mount_id != _cns_storage.DEFAULT_MOUNT else None
            )
            mount_allow_plain, mount_meta_allowlist = _projection_policy_from_cfg(eff, mount_id=mount_id)
            try:
                mreg_caps = mreg.provider.capabilities()
            except Exception:  # noqa: BLE001
                mreg_caps = None
            if mreg_caps is not None and not bool(getattr(mreg_caps, "allow_plaintext_disk_index", True)):
                mount_allow_plain = False
            card_scope_map: dict[str, str] = {}
            if epics:
                store.clear_card_index(epic_id=ep_id)
            for fname, ref in sorted(work_entries, key=lambda pair: pair[0]):
                try:
                    res = mreg.provider.read(ref, viewer=m_viewer)
                except Exception:  # noqa: BLE001
                    continue
                if not isinstance(res, _cns_storage.Readable):
                    continue
                text = res.as_text()
                fm = _parse_front_matter_minimal(text)
                card_stem = fname[:-3] if fname.endswith(".md") else fname
                card_id = str(fm.get("id") or card_stem).strip()
                card_uid = f"{ep_id}/{card_id}"
                scope_id = _infer_card_scope(
                    fm,
                    epic_meta=ep_fm,
                    epic_is_private=ep_is_priv,
                    default_scope=repo_default_scope,
                    mount_default_scope=mount_def_scope,
                )
                card_scope_map[card_id] = scope_id
                status = str(fm.get("status") or "todo").strip().lower()
                owner = str(fm.get("owner") or "").strip() or None
                claim_epoch = fm.get("claim_epoch")
                epoch_int = int(claim_epoch) if isinstance(claim_epoch, int) and not isinstance(claim_epoch, bool) else 0
                owns_raw = fm.get("owns_paths")
                owns = [str(p).strip() for p in owns_raw if str(p).strip()] if isinstance(owns_raw, list) else []
                deps_raw = fm.get("depends_on")
                deps = [str(d).strip() for d in deps_raw if str(d).strip()] if isinstance(deps_raw, list) else []

                if mount_allow_plain:
                    owns_to_store: list[str] = owns
                    meta_to_store: dict[str, Any] = fm
                else:
                    owns_to_store = []
                    meta_to_store = _filter_non_content_metadata(fm, mount_meta_allowlist)

                store.upsert_card_index(
                    epic_id=ep_id,
                    card_id=card_id,
                    card_uid=card_uid,
                    scope_id=scope_id,
                    status=status,
                    owner=owner,
                    claim_epoch=epoch_int,
                    priority=str(fm.get("priority") or ""),
                    stage=str(fm.get("stage") or ""),
                    owns_paths=owns_to_store,
                    depends_on=deps,
                    meta=meta_to_store,
                )
                cards_indexed += 1
                if proj_records_by_scope is not None:
                    proj_rec: dict[str, Any] = {
                        "epic_id": ep_id,
                        "card_id": card_id,
                        "card_uid": card_uid,
                        "scope_id": scope_id,
                        "status": status,
                        "owner": owner,
                        "claim_epoch": epoch_int,
                        "priority": str(fm.get("priority") or ""),
                        "stage": str(fm.get("stage") or ""),
                        "depends_on": deps,
                    }
                    if mount_allow_plain:
                        proj_rec["title"] = str(fm.get("title") or "")
                    else:
                        proj_restricted_mount_by_scope.setdefault(scope_id, mount_id)
                    proj_records_by_scope.setdefault(scope_id, []).append(proj_rec)

                if deps:
                    store.replace_card_edges(
                        epic_id=ep_id,
                        from_card_id=card_id,
                        edges=[(d, "depends_on") for d in deps],
                    )
                    edges_indexed += len(deps)

                if mount_allow_plain and status == "in_progress" and owner and owns:
                    for pat in owns:
                        store.upsert_path_trie_lease(
                            pattern=pat,
                            scope_id=scope_id,
                            holder=owner,
                            card_uid=card_uid,
                            claim_epoch=epoch_int,
                            lease_mode="exclusive",
                            status="active",
                        )
                        leases_indexed += 1

            # Replay sharded card event logs
            ev_fallback = (
                "local_private"
                if ep_is_priv
                else (
                    _stricter_scope_pair(repo_default_scope, mount_def_scope)
                    if mount_def_scope
                    else repo_default_scope
                )
            )
            for ev_fname, ev_ref in sorted(event_entries, key=lambda pair: pair[0]):
                try:
                    res = mreg.provider.read(ev_ref, viewer=m_viewer)
                except Exception:  # noqa: BLE001
                    continue
                if not isinstance(res, _cns_storage.Readable):
                    continue
                raw_text = res.as_text()
                ev_stem = ev_fname[:-6] if ev_fname.endswith(".jsonl") else ev_fname
                for raw_line in raw_text.splitlines():
                    s = raw_line.strip()
                    if not s:
                        continue
                    try:
                        ev = json.loads(s)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(ev, dict):
                        continue
                    cid = str(ev.get("card_id") or ev_stem)
                    raw_ev_scope = str(ev.get("scope_id") or "").strip()
                    if raw_ev_scope:
                        ev_scope = raw_ev_scope if _is_valid_scope_token(raw_ev_scope) else "local_private"
                    else:
                        ev_scope = card_scope_map.get(cid, ev_fallback)
                    ev_payload_to_store = (
                        ev if mount_allow_plain else _filter_non_content_metadata(ev, mount_meta_allowlist)
                    )
                    store.append_card_event_index(
                        epic_id=ep_id,
                        card_id=cid,
                        scope_id=ev_scope,
                        event_type=str(ev.get("event") or ev.get("event_type") or "transition"),
                        payload=ev_payload_to_store,
                        created_at=str(ev.get("ts") or _utc_now_iso()),
                    )
                    events_indexed += 1

        # Rehydrate presence.json into board.sqlite when present
        board_dir = cns_config.resolve_repo_state_dir(root, ".cns-board", for_write=False)
        pres_file = board_dir / "presence.json"
        if pres_file.is_file() and not pres_file.is_symlink():
            try:
                raw_pres = _spi_read_text(root, pres_file)
                pres_data = json.loads(raw_pres) if raw_pres is not None else {}
                agents = pres_data.get("agents") if isinstance(pres_data, dict) else pres_data
                if isinstance(agents, dict):
                    for agent_id, rec in agents.items():
                        if isinstance(rec, dict):
                            store.upsert_presence(
                                agent_uid=str(agent_id),
                                scope_id="repo_private",
                                status=str(rec.get("status") or "active"),
                                payload=rec,
                                last_seen_epoch=_parse_iso_epoch(rec.get("last_seen") or rec.get("ts")),
                            )
                            presence_indexed += 1
                elif isinstance(agents, list):
                    for rec in agents:
                        if isinstance(rec, dict) and rec.get("agent"):
                            store.upsert_presence(
                                agent_uid=str(rec["agent"]),
                                scope_id="repo_private",
                                status=str(rec.get("status") or "active"),
                                payload=rec,
                                last_seen_epoch=_parse_iso_epoch(rec.get("last_seen") or rec.get("ts")),
                            )
                            presence_indexed += 1
            except (OSError, json.JSONDecodeError):
                pass
    finally:
        _release_tier1_store(store)

    proj_results: list[dict[str, Any]] = []
    if ext_mod is not None and proj_records_by_scope is not None:
        for sc_id, sc_records in sorted(proj_records_by_scope.items()):
            res = dispatch_projection_sync(
                root,
                "rebuild",
                scope_id=sc_id,
                records=sc_records,
                mount_id=proj_restricted_mount_by_scope.get(sc_id),
                cfg=eff,
            )
            if res is not None:
                proj_results.append(res)

    out: dict[str, Any] = {
        "ok": True,
        "db_dir": ":memory:" if store_is_in_memory else str(_tier1_db_dir(root)),
        "in_memory": store_is_in_memory,
        "epics": epics_seen,
        "cards_indexed": cards_indexed,
        "edges_indexed": edges_indexed,
        "events_indexed": events_indexed,
        "leases_indexed": leases_indexed,
        "presence_indexed": presence_indexed,
    }
    if proj_results:
        out["projections"] = proj_results
    return out


def enable_tier1(
    repo_root: Path | str,
    *,
    tier: str = "git_indexed",
    fsync_mode: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Opt into Tier-1 ``git_indexed`` storage and build the 3-DB WAL index."""
    clean_tier = str(tier or "git_indexed").strip()
    if clean_tier != "git_indexed":
        raise ValueError(f"Unsupported storage tier {tier!r}; expected 'git_indexed'")
    if fsync_mode is not None and fsync_mode not in cns_config.VALID_FSYNC_MODES:
        raise ValueError(
            f"Invalid fsync_mode {fsync_mode!r}; expected one of {cns_config.VALID_FSYNC_MODES}"
        )

    root = Path(repo_root).expanduser().resolve()
    cfg_path = _update_repo_config_storage(root, mode="git_indexed", fsync_mode=fsync_mode)
    rebuild_res = rebuild_index(root)
    return {
        "ok": True,
        "mode": "git_indexed",
        "fsync_mode": fsync_mode or cns_config.load_storage_config(_effective_cfg(root)).get("fsync_mode", "strict"),
        "config_path": str(cfg_path),
        "rebuild": rebuild_res,
    }


def export_plain(
    repo_root: Path | str,
    *,
    revert_mode: bool = False,
    epics: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Materialize canonical ``LEDGER.md``, ``DAG.md``, and ``STATE.md`` across epics."""
    if __package__:
        from . import epic as _epic_mod
    else:  # pragma: no cover - direct framework/ import path
        import epic as _epic_mod  # type: ignore[no-redef]

    root = Path(repo_root).expanduser().resolve()
    epic_dirs = _discover_epic_dirs(root, epics=epics)
    rendered: dict[str, list[str]] = {}
    for ep_dir in epic_dirs:
        ep = _epic_mod.load_epic(ep_dir)
        with _epic_mod.epic_lock(ep):
            rendered[ep.name] = _epic_mod.render_epic(ep, force=True)

    reverted_cfg: str | None = None
    if revert_mode:
        clear_in_memory_tier1_pool(root)
        reverted_cfg = str(_update_repo_config_storage(root, mode="git_plain"))
        if _scale_runtime_path(root, for_write=False).is_file():
            rt_state = load_scale_runtime_state(root)
            rt_state["tier"] = 0
            rt_state["mode"] = "git_plain"
            rt_state["tier0_agents_high_ticks"] = 0
            rt_state["below_demote_since_ts"] = None
            rt_state["virtual_pods"] = {}
            save_scale_runtime_state(root, rt_state)

    return {
        "ok": True,
        "rendered_epics": sorted(rendered.keys()),
        "rendered_lines": rendered,
        "reverted_to_git_plain": bool(revert_mode),
        "config_path": reverted_cfg,
    }


def index_card_transition(
    repo_root: Path | str,
    epic_root: Path | str,
    *,
    epic_id: str,
    card_id: str,
    scope_id: str,
    status: str,
    owner: str | None = None,
    claim_epoch: int = 0,
    priority: str = "",
    stage: str = "",
    owns_paths: Sequence[str] = (),
    depends_on: Sequence[str] = (),
    meta: Mapping[str, Any] | None = None,
    event_type: str = "transition",
    event_payload: Mapping[str, Any] | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Append sharded ``O_APPEND`` card event and update Tier-1 3-DB index when active."""
    root = Path(repo_root).expanduser().resolve()
    eff = _effective_cfg(root, cfg)
    scfg = cns_config.load_storage_config(eff)
    if effective_storage_mode(root, cfg=eff) not in ("git_indexed", "federated_refs"):
        return None

    ev_body = dict(event_payload or {})
    ev_body.setdefault("event", event_type)
    ev_body.setdefault("epic_id", epic_id)
    ev_body.setdefault("card_id", card_id)
    ev_body.setdefault("scope_id", scope_id)
    ev_body.setdefault("status", status)
    ev_body.setdefault("owner", owner)
    ev_body.setdefault("claim_epoch", int(claim_epoch))
    ev_path = append_card_event_o_append(
        epic_root,
        card_id,
        ev_body,
        fsync_mode=str(scfg.get("fsync_mode", "strict")),
    )

    target_mount_id: str | None = None
    try:
        if __package__:
            from . import cns_storage as _cs
        else:  # pragma: no cover - direct framework/ import path
            import cns_storage as _cs  # type: ignore[no-redef]
        target_mount_id = _cs.StoreRegistry.for_repo(root).mount_for_epic(epic_id)
    except Exception:  # noqa: BLE001
        target_mount_id = None

    allow_plain, meta_allowlist = _projection_policy_from_cfg(eff, mount_id=target_mount_id)
    if allow_plain:
        owns_to_store: Sequence[str] = list(owns_paths)
        meta_to_store: Mapping[str, Any] = meta or {}
        ev_to_store: Mapping[str, Any] = ev_body
    else:
        owns_to_store = ()
        meta_to_store = _filter_non_content_metadata(meta, meta_allowlist)
        ev_to_store = _filter_non_content_metadata(ev_body, meta_allowlist)

    store = _open_tier1_store(root, cfg=eff, mount_id=target_mount_id)
    try:
        card_uid = f"{epic_id}/{card_id}"
        store.upsert_card_index(
            epic_id=epic_id,
            card_id=card_id,
            card_uid=card_uid,
            scope_id=scope_id,
            status=status,
            owner=owner,
            claim_epoch=int(claim_epoch),
            priority=priority,
            stage=stage,
            owns_paths=owns_to_store,
            depends_on=list(depends_on),
            meta=meta_to_store,
        )
        store.append_card_event_index(
            epic_id=epic_id,
            card_id=card_id,
            scope_id=scope_id,
            event_type=event_type,
            payload=ev_to_store,
            created_at=str(ev_body.get("ts") or _utc_now_iso()),
        )
        if allow_plain and status == "in_progress" and owner and owns_paths:
            for pat in owns_paths:
                store.upsert_path_trie_lease(
                    pattern=str(pat),
                    scope_id=scope_id,
                    holder=str(owner),
                    card_uid=card_uid,
                    claim_epoch=int(claim_epoch),
                    lease_mode="exclusive",
                    status="active",
                )
        elif status != "in_progress":
            store.remove_path_trie_lease(card_uid=card_uid)
    finally:
        _release_tier1_store(store)

    proj_rec: dict[str, Any] = {
        "epic_id": epic_id,
        "card_id": card_id,
        "card_uid": f"{epic_id}/{card_id}",
        "scope_id": scope_id,
        "status": status,
        "owner": owner,
        "claim_epoch": int(claim_epoch),
        "priority": priority,
        "stage": stage,
        "depends_on": list(depends_on),
        "event_type": event_type,
    }
    if allow_plain:
        proj_rec["title"] = str((meta or {}).get("title") or "")

    proj_res = dispatch_projection_sync(
        root,
        "upsert",
        scope_id=scope_id,
        entity_id=f"{epic_id}/{card_id}",
        record=proj_rec,
        mount_id=target_mount_id,
        cfg=eff,
    )
    out: dict[str, Any] = {"event_path": str(ev_path), "indexed": True}
    if proj_res is not None:
        out["projection"] = proj_res
    return out


def scale_status(repo_root: Path | str, *, cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Report active storage mode, fsync mode, DB file sizes, counts, and Tier-1 hint."""
    root = Path(repo_root).expanduser().resolve()
    eff = _effective_cfg(root, cfg)
    scfg = cns_config.load_storage_config(eff)
    configured_mode = str(scfg.get("mode", "git_plain"))
    mode = effective_storage_mode(root, cfg=eff)
    tier = STORAGE_MODE_TO_TIER.get(mode, 0)
    overlay = _read_runtime_overlay_fast(root)
    allow_plain, _meta_allowlist = _projection_policy_from_cfg(eff, mount_id=TIER1_MOUNT_ID)
    db_dir = _tier1_db_dir(root) if allow_plain else None
    db_sizes: dict[str, int] = {}
    if db_dir is not None:
        for name in ("state.sqlite", "leases.sqlite", "board.sqlite"):
            p = db_dir / name
            if p.is_file():
                try:
                    db_sizes[name] = p.stat().st_size
                except OSError:
                    pass

    epic_dirs = _discover_epic_dirs(root)
    total_cards = 0
    for ep_dir in epic_dirs:
        work_dir = cns_config.resolve_epic_meta_dir(ep_dir) / "work"
        if work_dir.is_dir():
            total_cards += sum(1 for _ in work_dir.glob("*.md"))

    active_wt = _count_active_worktrees(root)
    hint = should_emit_tier1_hint(
        root,
        active_worktrees=active_wt,
        card_count=total_cards,
        cfg=eff,
        once_per_process=False,
    )

    counts: dict[str, int] = {}
    if mode in ("git_indexed", "federated_refs"):
        try:
            store = _open_tier1_store(root, cfg=eff)
            try:
                counts = store.tier1_counts()
            finally:
                _release_tier1_store(store)
        except Exception:  # noqa: BLE001
            counts = {}

    return {
        "repo_root": str(root),
        "storage_mode": mode,
        "configured_storage_mode": configured_mode,
        "runtime_tier": tier,
        "runtime_overlay_active": bool(overlay is not None and not _is_storage_mode_pinned(eff)),
        "fsync_mode": str(scfg.get("fsync_mode", "strict")),
        "tier1_db_dir": ":memory:" if db_dir is None else str(db_dir),
        "db_sizes_bytes": db_sizes,
        "active_worktrees": active_wt,
        "total_cards": total_cards,
        "epic_count": len(epic_dirs),
        "indexed_counts": counts,
        "hint": hint,
    }


def _default_scale_runtime_state(*, allow_plain: bool = True) -> dict[str, Any]:
    return {
        "version": 1,
        "tier": 0,
        "mode": "git_plain",
        "tier0_agents_high_ticks": 0,
        "below_demote_since_ts": None,
        "allow_plaintext_disk_index": bool(allow_plain),
        "in_memory_index": not bool(allow_plain),
        "virtual_pods": {},
        "history": [],
        "updated_at": _utc_now_iso(),
    }


def load_scale_runtime_state(
    repo_root: Path | str,
    *,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Load gitignored ``.cns-local/scale_runtime.json`` overlay state (or clean Tier-0 default)."""
    root = Path(repo_root).expanduser().resolve()
    eff = _effective_cfg(root, cfg)
    allow_plain, _ = _projection_policy_from_cfg(eff, mount_id=TIER1_MOUNT_ID)
    state = _default_scale_runtime_state(allow_plain=allow_plain)
    loaded = _read_runtime_overlay_fast(root)
    if loaded is not None:
        state.update(loaded)
    tier_val = state.get("tier")
    if not isinstance(tier_val, int) or isinstance(tier_val, bool) or tier_val not in TIER_TO_STORAGE_MODE:
        mode_val = str(state.get("mode") or "git_plain").strip()
        state["tier"] = STORAGE_MODE_TO_TIER.get(mode_val, 0)
    state["mode"] = TIER_TO_STORAGE_MODE[int(state["tier"])]
    if not isinstance(state.get("virtual_pods"), dict):
        state["virtual_pods"] = {}
    if not isinstance(state.get("history"), list):
        state["history"] = []
    return state


def save_scale_runtime_state(
    repo_root: Path | str,
    state: Mapping[str, Any],
) -> Path:
    """Persist ``.cns-local/scale_runtime.json`` with strict ``0o600`` mode and zero tracked-file mutations."""
    if __package__:
        from . import cns_storage as _cns_storage
    else:  # pragma: no cover - direct framework/ import path
        import cns_storage as _cns_storage  # type: ignore[no-redef]

    root = Path(repo_root).expanduser().resolve()
    rpath = _scale_runtime_path(root, for_write=True)
    doc = dict(state)
    tier_int = int(doc.get("tier") or 0)
    if tier_int not in TIER_TO_STORAGE_MODE:
        raise ValueError(f"Invalid runtime scale tier {tier_int!r}; expected 0, 1, or 2")
    doc["version"] = 1
    doc["tier"] = tier_int
    doc["mode"] = TIER_TO_STORAGE_MODE[tier_int]
    hist = list(doc.get("history") or [])
    if len(hist) > 50:
        doc["history"] = hist[-50:]
    doc["updated_at"] = _utc_now_iso()
    payload_text = json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    _spi_write_text(
        root,
        rpath,
        payload_text,
        scope_id=_cns_storage.SCOPE_LOCAL_PRIVATE,
        mode=0o600,
    )
    return rpath


def _all_mounts_allow_plaintext(cfg: Mapping[str, Any]) -> bool:
    allow_top, _ = _projection_policy_from_cfg(cfg, mount_id=TIER1_MOUNT_ID)
    if not allow_top:
        return False
    storage_cfg = cfg.get("storage") if isinstance(cfg, Mapping) else None
    mounts_cfg = storage_cfg.get("mounts") if isinstance(storage_cfg, Mapping) else None
    if isinstance(mounts_cfg, Mapping):
        for mspec in mounts_cfg.values():
            if isinstance(mspec, Mapping) and mspec.get("allow_plaintext_disk_index") is False:
                return False
    return True


def _count_on_disk_active_leases(
    root: Path,
    *,
    runtime_state: Mapping[str, Any],
    non_default_pods_only: bool = False,
) -> int:
    """Inspect active card claims, semantic leases, and runtime virtual pods when caller omits lease counts."""
    now_ep = int(time.time())
    count = 0

    # 1. Runtime virtual pod active leases
    vpods = runtime_state.get("virtual_pods")
    if isinstance(vpods, Mapping):
        for pid, pinfo in vpods.items():
            if not isinstance(pinfo, Mapping):
                continue
            if non_default_pods_only and str(pid) == "default":
                continue
            p_leases = pinfo.get("active_leases", 0)
            if isinstance(p_leases, int) and not isinstance(p_leases, bool) and p_leases > 0:
                count += p_leases

    # 2. Cortex semantic leases (.cns-board/cortex/semantic_leases.json)
    board_dir = cns_config.resolve_repo_state_dir(root, ".cns-board", for_write=False)
    sem_path = board_dir / "cortex" / "semantic_leases.json"
    if sem_path.is_file() and not sem_path.is_symlink():
        raw = _spi_read_text(root, sem_path)
        if raw:
            try:
                doc = json.loads(raw)
                leases = doc.get("leases") if isinstance(doc, Mapping) else None
                if isinstance(leases, Mapping):
                    for rec in leases.values():
                        if not isinstance(rec, Mapping) or str(rec.get("status") or "") != "active":
                            continue
                        exp = int(rec.get("expires_at_epoch") or 0)
                        if exp > 0 and exp <= now_ep:
                            continue
                        pod_tag = str(rec.get("pod_id") or "default")
                        if non_default_pods_only and pod_tag == "default":
                            continue
                        count += 1
            except (ValueError, TypeError):
                pass

    if non_default_pods_only:
        return count

    # 3. Active in_progress card claims across discovered epics
    for ep_dir in _discover_epic_dirs(root):
        work_dir = cns_config.resolve_epic_meta_dir(ep_dir) / "work"
        if not work_dir.is_dir():
            continue
        for cpath in sorted(work_dir.glob("*.md")):
            if cpath.is_symlink():
                continue
            txt = _spi_read_text(root, cpath)
            if not txt:
                continue
            fm = _parse_front_matter_minimal(txt)
            st = str(fm.get("status") or "").strip().lower()
            has_holder = bool(str(fm.get("agent") or fm.get("owner") or "").strip())
            if st == "in_progress" and has_holder:
                count += 1
    return count


def _resolve_scale_thresholds(cfg: Mapping[str, Any]) -> dict[str, float]:
    raw_scale = cfg.get("scale") if isinstance(cfg, Mapping) and isinstance(cfg.get("scale"), Mapping) else {}
    return {
        "t01_agents": float(raw_scale.get("tier0_to_1_agents", TIER0_TO_1_AGENTS_THRESHOLD)),
        "t01_agents_ticks": float(
            raw_scale.get("tier0_to_1_agents_consecutive_ticks", TIER0_TO_1_AGENTS_CONSECUTIVE_TICKS)
        ),
        "t01_worktrees": float(raw_scale.get("tier0_to_1_worktrees", TIER0_TO_1_WORKTREES_THRESHOLD)),
        "t01_cards": float(raw_scale.get("tier0_to_1_cards", TIER0_TO_1_CARDS_THRESHOLD)),
        "t01_p95_lock_ms": float(raw_scale.get("tier0_to_1_p95_lock_ms", TIER0_TO_1_P95_LOCK_MS_THRESHOLD)),
        "t12_agents": float(raw_scale.get("tier1_to_2_agents", TIER1_TO_2_AGENTS_THRESHOLD)),
        "t12_sqlite_busy_pct": float(
            raw_scale.get("tier1_to_2_sqlite_busy_pct", TIER1_TO_2_SQLITE_BUSY_PCT_THRESHOLD)
        ),
        "t12_cas_retries_per_min": float(
            raw_scale.get("tier1_to_2_cas_retries_per_min", TIER1_TO_2_CAS_RETRIES_PER_MIN_THRESHOLD)
        ),
        "t12_train_depth": float(raw_scale.get("tier1_to_2_train_depth", TIER1_TO_2_TRAIN_DEPTH_THRESHOLD)),
        "demote_factor": float(raw_scale.get("demote_hysteresis_factor", DEMOTE_HYSTERESIS_FACTOR)),
        "demote_dwell_s": float(raw_scale.get("demote_dwell_seconds", DEMOTE_DWELL_SECONDS)),
    }


def _bootstrap_ephemeral_tier2_mirror(
    root: Path,
    *,
    allow_plain: bool,
) -> dict[str, Any]:
    """Initialize an ephemeral ``.cns-local/pods/mirrors/default.git`` bare mirror when permitted."""
    if not allow_plain:
        return {
            "pod_id": "default",
            "ephemeral": True,
            "in_memory_only": True,
            "mirror_path": None,
            "active_leases": 0,
        }
    mirror_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", for_write=True) / "pods" / "mirrors" / "default.git"
    has_git = (root / ".git").exists()
    if not has_git:
        return {
            "pod_id": "default",
            "ephemeral": True,
            "in_memory_only": False,
            "mirror_path": str(mirror_dir),
            "active_leases": 0,
        }
    try:
        if __package__:
            from . import cns_multipod as _mp
        else:  # pragma: no cover
            import cns_multipod as _mp  # type: ignore[no-redef]
        m_info = _mp.init_pod_mirror(mirror_dir, root, prefer_reftable=True)
        return {
            "pod_id": "default",
            "ephemeral": True,
            "in_memory_only": False,
            "mirror_path": str(mirror_dir),
            "ref_format": str(m_info.get("ref_format") or "files"),
            "active_leases": 0,
        }
    except Exception:  # noqa: BLE001
        return {
            "pod_id": "default",
            "ephemeral": True,
            "in_memory_only": False,
            "mirror_path": str(mirror_dir),
            "active_leases": 0,
        }


def auto_scale_tick(
    repo_root: Path | str,
    *,
    agents: int = 0,
    worktrees: int | None = None,
    cards: int | None = None,
    p95_lock_ms: float = 0.0,
    sqlite_busy_pct: float = 0.0,
    cas_retries_per_min: float = 0.0,
    train_depth: int = 0,
    active_leases: int | None = None,
    non_default_pod_leases: int | None = None,
    now_ts: float | None = None,
    cfg: Mapping[str, Any] | None = None,
    persist_config: bool = False,
) -> dict[str, Any]:
    """Evaluate one Zero-Config Tier ``0 <-> 1 <-> 2`` auto-scaling tick via ``.cns-local/scale_runtime.json``.

    Guarantees:
      - Zero mutations to tracked ``cns/cns_repo_config.yaml`` unless ``persist_config=True``.
      - Forwards ``allow_plaintext_disk_index`` on every promotion (binding ``:memory:`` with
        zero ``.sqlite`` files on disk when ``allow_plaintext_disk_index: false``).
      - Enforces ``< 0.4x`` threshold hysteresis across ``>= 15m`` (``900s``) + ``0`` active
        leases before demoting ``Tier 2 -> 1`` (draining non-default pods) or ``Tier 1 -> 0``
        (materializing plain Markdown views).
    """
    root = Path(repo_root).expanduser().resolve()
    eff = _effective_cfg(root, cfg)
    eff_now = float(now_ts) if now_ts is not None else time.time()

    if _is_storage_mode_pinned(eff) and not persist_config:
        pinned_mode = str(cns_config.load_storage_config(eff).get("mode", "git_plain"))
        pinned_tier = STORAGE_MODE_TO_TIER.get(pinned_mode, 0)
        return {
            "ok": True,
            "pinned": True,
            "transition": "none",
            "previous_tier": pinned_tier,
            "tier": pinned_tier,
            "mode": pinned_mode,
            "reasons": ["storage_mode_pinned_in_config"],
            "runtime_path": None,
        }

    allow_plain, _meta_allowlist = _projection_policy_from_cfg(eff, mount_id=TIER1_MOUNT_ID)
    all_mounts_plain = _all_mounts_allow_plaintext(eff)
    thr = _resolve_scale_thresholds(eff)

    eff_worktrees = int(worktrees) if worktrees is not None else _count_active_worktrees(root)
    if cards is not None:
        eff_cards = int(cards)
    else:
        eff_cards = 0
        for ep_dir in _discover_epic_dirs(root):
            wdir = cns_config.resolve_epic_meta_dir(ep_dir) / "work"
            if wdir.is_dir():
                eff_cards += sum(1 for _ in wdir.glob("*.md"))

    state = load_scale_runtime_state(root, cfg=eff)
    prev_tier = int(state.get("tier") or 0)
    cur_tier = prev_tier
    transition = "none"
    reasons: list[str] = []
    side_effects: dict[str, Any] = {}

    state["allow_plaintext_disk_index"] = bool(allow_plain and all_mounts_plain)
    state["in_memory_index"] = not bool(allow_plain)

    # Track consecutive ticks where agents > 12 for Tier 0 -> 1 promotion.
    if int(agents) > int(thr["t01_agents"]):
        high_ticks = int(state.get("tier0_agents_high_ticks") or 0) + 1
    else:
        high_ticks = 0
    state["tier0_agents_high_ticks"] = high_ticks

    def _t01_promote_reasons() -> list[str]:
        r: list[str] = []
        if high_ticks >= int(thr["t01_agents_ticks"]):
            r.append(f"agents={int(agents)}>{int(thr['t01_agents'])}_for_{high_ticks}_ticks")
        if eff_worktrees > int(thr["t01_worktrees"]):
            r.append(f"worktrees={eff_worktrees}>{int(thr['t01_worktrees'])}")
        if eff_cards > int(thr["t01_cards"]):
            r.append(f"cards={eff_cards}>{int(thr['t01_cards'])}")
        if float(p95_lock_ms) > float(thr["t01_p95_lock_ms"]):
            r.append(f"p95_lock_ms={float(p95_lock_ms):.1f}>{thr['t01_p95_lock_ms']:.1f}")
        return r

    def _t12_promote_reasons() -> list[str]:
        r: list[str] = []
        if int(agents) > int(thr["t12_agents"]):
            r.append(f"agents={int(agents)}>{int(thr['t12_agents'])}")
        if float(sqlite_busy_pct) > float(thr["t12_sqlite_busy_pct"]):
            r.append(f"sqlite_busy_pct={float(sqlite_busy_pct):.2f}>{thr['t12_sqlite_busy_pct']:.2f}")
        if float(cas_retries_per_min) > float(thr["t12_cas_retries_per_min"]):
            r.append(f"cas_retries_per_min={float(cas_retries_per_min):.2f}>{thr['t12_cas_retries_per_min']:.2f}")
        if int(train_depth) > int(thr["t12_train_depth"]):
            r.append(f"train_depth={int(train_depth)}>{int(thr['t12_train_depth'])}")
        return r

    factor = float(thr["demote_factor"])
    dwell_req = float(thr["demote_dwell_s"])

    if prev_tier == 0:
        p01 = _t01_promote_reasons()
        if p01:
            cur_tier = 1
            transition = "promote_0_to_1"
            reasons = p01
            state["below_demote_since_ts"] = None
            rebuild_res = rebuild_index(root, cfg=eff)
            side_effects["rebuild_index"] = {
                "in_memory": bool(rebuild_res.get("in_memory")),
                "cards_indexed": int(rebuild_res.get("cards_indexed") or 0),
                "db_dir": rebuild_res.get("db_dir"),
            }
    elif prev_tier == 1:
        p12 = _t12_promote_reasons()
        if p12:
            cur_tier = 2
            transition = "promote_1_to_2"
            reasons = p12
            state["below_demote_since_ts"] = None
            vpods = dict(state.get("virtual_pods") or {})
            vpods["default"] = _bootstrap_ephemeral_tier2_mirror(
                root,
                allow_plain=bool(allow_plain and all_mounts_plain),
            )
            state["virtual_pods"] = vpods
            side_effects["pod_mirror"] = dict(vpods["default"])
        else:
            below_t10 = (
                float(agents) < (factor * thr["t01_agents"])
                and float(eff_worktrees) < (factor * thr["t01_worktrees"])
                and float(eff_cards) < (factor * thr["t01_cards"])
                and float(p95_lock_ms) < (factor * thr["t01_p95_lock_ms"])
            )
            if below_t10:
                since = state.get("below_demote_since_ts")
                if since is None:
                    since = eff_now
                    state["below_demote_since_ts"] = since
                dwell_elapsed = max(0.0, eff_now - float(since))
                eff_leases = (
                    int(active_leases)
                    if active_leases is not None
                    else _count_on_disk_active_leases(root, runtime_state=state, non_default_pods_only=False)
                )
                if dwell_elapsed >= dwell_req and eff_leases == 0:
                    cur_tier = 0
                    transition = "demote_1_to_0"
                    reasons = [f"below_0.4x_for_{dwell_elapsed:.0f}s_and_0_active_leases"]
                    state["below_demote_since_ts"] = None
                    state["tier0_agents_high_ticks"] = 0
                    clear_in_memory_tier1_pool(root)
                    exp_res = export_plain(root, revert_mode=False)
                    side_effects["export_plain"] = {
                        "rendered_epics": list(exp_res.get("rendered_epics") or []),
                    }
                else:
                    reasons = [
                        f"demote_hold(dwell={dwell_elapsed:.0f}/{dwell_req:.0f}s,active_leases={eff_leases})"
                    ]
            else:
                state["below_demote_since_ts"] = None
    elif prev_tier == 2:
        below_t21 = (
            float(agents) < (factor * thr["t12_agents"])
            and float(sqlite_busy_pct) < (factor * thr["t12_sqlite_busy_pct"])
            and float(cas_retries_per_min) < (factor * thr["t12_cas_retries_per_min"])
            and float(train_depth) < (factor * thr["t12_train_depth"])
        )
        if below_t21:
            since = state.get("below_demote_since_ts")
            if since is None:
                since = eff_now
                state["below_demote_since_ts"] = since
            dwell_elapsed = max(0.0, eff_now - float(since))
            if non_default_pod_leases is not None:
                eff_nd_leases = int(non_default_pod_leases)
            elif active_leases is not None:
                eff_nd_leases = int(active_leases)
            else:
                eff_nd_leases = _count_on_disk_active_leases(
                    root,
                    runtime_state=state,
                    non_default_pods_only=True,
                )
            if dwell_elapsed >= dwell_req and eff_nd_leases == 0:
                cur_tier = 1
                transition = "demote_2_to_1"
                reasons = [f"below_0.4x_for_{dwell_elapsed:.0f}s_and_0_non_default_pod_leases"]
                state["below_demote_since_ts"] = None
                vpods = dict(state.get("virtual_pods") or {})
                drained_pods = sorted(pid for pid in vpods if pid != "default")
                kept_vpods = {"default": vpods["default"]} if "default" in vpods else {}
                state["virtual_pods"] = kept_vpods
                side_effects["drained_virtual_pods"] = drained_pods
            else:
                reasons = [
                    f"demote_hold(dwell={dwell_elapsed:.0f}/{dwell_req:.0f}s,non_default_pod_leases={eff_nd_leases})"
                ]
        else:
            state["below_demote_since_ts"] = None

    state["tier"] = cur_tier
    state["mode"] = TIER_TO_STORAGE_MODE[cur_tier]
    if transition != "none":
        hist = list(state.get("history") or [])
        hist.append(
            {
                "ts": _utc_now_iso(),
                "epoch_s": round(eff_now, 3),
                "transition": transition,
                "from_tier": prev_tier,
                "to_tier": cur_tier,
                "mode": state["mode"],
                "reasons": list(reasons),
                "allow_plaintext_disk_index": state["allow_plaintext_disk_index"],
            }
        )
        state["history"] = hist[-50:]

    rpath = save_scale_runtime_state(root, state)
    persisted_cfg_path: str | None = None
    if persist_config and transition != "none":
        persisted_cfg_path = str(_update_repo_config_storage(root, mode=state["mode"]))

    return {
        "ok": True,
        "pinned": False,
        "transition": transition,
        "previous_tier": prev_tier,
        "tier": cur_tier,
        "mode": state["mode"],
        "reasons": reasons,
        "allow_plaintext_disk_index": bool(state["allow_plaintext_disk_index"]),
        "in_memory_index": bool(state["in_memory_index"]),
        "below_demote_since_ts": state.get("below_demote_since_ts"),
        "tier0_agents_high_ticks": int(state.get("tier0_agents_high_ticks") or 0),
        "runtime_path": str(rpath),
        "persisted_config_path": persisted_cfg_path,
        "side_effects": side_effects,
    }


evaluate_runtime_auto_scale_tick = auto_scale_tick
