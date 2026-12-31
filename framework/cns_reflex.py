"""Zero-Token Local Reactive Reflex Tree & Watch-and-Act Engine for EOS (v1.9.0).

Pure Python 3.9+ stdlib + PyYAML (via ``cns_config``) + sibling EOS modules
(zero LLM SDKs, zero network imports, zero ``shell=True``, zero ``eval``/``exec``,
zero ``framework/`` -> ``modules/`` imports, zero nested ``epic_lock`` /
``board_lock`` / ``mandate_lock`` / ``decision_ledger_lock``).

Extends ``v1.7.0``/``v1.8.0`` mechanical ``wake_on:`` triggers and inbox
quarantine with:
  - Partitioned ``card_hops`` namespace keyed canonically as
    ``card:<epic_id>/<card_id>`` (immune to bounded event-ring FIFO eviction).
  - Global rolling 60-second wakes-per-minute token bucket
    (``DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE = 5``, downward-only via
    ``cns_mandates.load_effective_governance()`` / ``master_policy.yaml``).
  - Watch-and-Act trigger kinds (``cron_tick`` via
    ``cns_triggers.evaluate_card_schedules()``, ``github_issue_opened``,
    ``github_discussion_opened``, ``email_intake_drop``, ``decision_pending``,
    ``decision_resolved``) wired to governance & pending ``DEC-*`` blocking.
"""

from __future__ import annotations

import contextlib
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import Any, Iterable, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

try:
    import cns_board
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_board

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config

try:
    import cns_intake
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_intake

try:
    import cns_mandates
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_mandates

try:
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_privacy

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security

try:
    import cns_triggers
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_triggers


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


def _is_posix_store(store: Any | None, repo_root: Path | str | None = None) -> bool:
    if store is None:
        if repo_root is None:
            return True
        store = _storage_spi().StoreRegistry.for_repo(Path(repo_root).expanduser().resolve()).get_provider()
    return bool(store.capabilities().posix_path_backed)


def _resolve_store_and_ref(
    path_or_ref: Path | str | Any,
    *,
    repo_root: Path,
    store: Any = None,
    for_write: bool = False,
) -> tuple[Any, Any]:
    cs = _storage_spi()
    if isinstance(path_or_ref, cs.ObjRef):
        if store is not None:
            return store, path_or_ref
        reg = cs.StoreRegistry.for_repo(repo_root)
        return reg.provider_for(path_or_ref), path_or_ref
    p = Path(path_or_ref)
    if store is not None:
        caps = store.capabilities()
        mount_id = str(getattr(store, "mount_id", None) or cs.DEFAULT_MOUNT)
        backend_id = caps.backend_id
        store_root = getattr(store, "mount_root", None) or getattr(store, "repo_root", None) or repo_root
        if p.is_absolute():
            try:
                rel_posix = p.resolve().relative_to(Path(store_root).expanduser().resolve()).as_posix()
            except ValueError:
                rel_posix = p.as_posix().lstrip("/")
        else:
            rel_posix = p.as_posix().lstrip("/")
        return store, cs.ObjRef(backend=backend_id, mount=mount_id, logical_key=rel_posix)
    reg = cs.StoreRegistry.for_repo(repo_root)
    ref = reg.to_ref(p, repo_root=repo_root, for_write=for_write)
    return reg.get_provider(ref.mount), ref


def _spi_read_text(
    path_or_ref: Path | str | Any,
    *,
    repo_root: Path,
    store: Any = None,
    viewer: Any = None,
) -> str:
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    provider, ref = _resolve_store_and_ref(
        path_or_ref, repo_root=repo_root, store=store, for_write=False
    )
    return cs.unwrap_readable(provider.read(ref, viewer=eff_viewer)).as_text()


def _spi_read_posix_text(
    path: Path,
    *,
    repo_root: Path,
    store: Any = None,
    viewer: Any = None,
) -> str:
    """Read a verified POSIX file; enforce non-POSIX/configured mount default scopes."""
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    root_res = Path(repo_root).expanduser().resolve()
    resolved_p = Path(path).resolve()

    def _rel_key_for_lock(target_res: Path) -> str:
        return (
            target_res.relative_to(root_res).as_posix()
            if target_res.is_relative_to(root_res)
            else target_res.name
        )

    def _raise_locked_scope(ref: Any, req_scope: str, default_reason: str) -> None:
        raise cs.ArtifactLockedError(
            f"Locked artifact {ref.to_uri() if hasattr(ref, 'to_uri') else ref} (scope={req_scope})",
            ref=ref,
            scope_id=req_scope,
            reason="scope_conflict" if req_scope == "__cns_scope_conflict__" else default_reason,
        )

    floor_scope: str | None = None
    if resolved_p.is_relative_to(root_res):
        mnt_ok, mnt_roots = _load_mount_scope_roots(root_res)
        if not mnt_ok:
            floor_scope = cs.SCOPE_LOCAL_PRIVATE
            if not eff_viewer.can_see(floor_scope):
                _raise_locked_scope(
                    cs.ObjRef(backend=cs.DEFAULT_BACKEND, mount=cs.DEFAULT_MOUNT, logical_key=_rel_key_for_lock(resolved_p)),
                    floor_scope,
                    "invalid_mount_config",
                )
        else:
            for _mr, _m_scope in mnt_roots:
                if _mount_root_applies(root_res, resolved_p, _mr):
                    floor_scope = (
                        _narrow_scope_monotonic(floor_scope, _m_scope)
                        if floor_scope is not None
                        else _narrow_scope_monotonic(cs.SCOPE_PUBLIC, _m_scope)
                    )
            if floor_scope is not None and not eff_viewer.can_see(floor_scope):
                _raise_locked_scope(
                    cs.ObjRef(backend=cs.DEFAULT_BACKEND, mount=cs.DEFAULT_MOUNT, logical_key=_rel_key_for_lock(resolved_p)),
                    floor_scope,
                    "mount_default_scope",
                )

    def _fold_non_posix_default_scope(target_store: Any, ref_for_err: Any) -> None:
        nonlocal floor_scope
        raw_ds = getattr(target_store, "default_scope", None)
        if raw_ds is None:
            raw_ds = getattr(target_store, "_default_scope", None)
        if raw_ds is None:
            # Explicit or resolved non-POSIX store without default_scope fails closed.
            norm_ds = cs.SCOPE_LOCAL_PRIVATE
        elif not isinstance(raw_ds, str):
            try:
                import cns_storage_git as _csg_np
            except ImportError:  # pragma: no cover - package-relative fallback
                from . import cns_storage_git as _csg_np  # type: ignore[no-redef]
            norm_ds = _csg_np._SCOPE_CONFLICT
        else:
            st_ds = raw_ds.strip()
            norm_ds = (
                cs.SCOPE_LOCAL_PRIVATE
                if not st_ds
                else _narrow_scope_monotonic(cs.SCOPE_PUBLIC, st_ds)
            )
        floor_scope = (
            _narrow_scope_monotonic(floor_scope, norm_ds)
            if floor_scope is not None
            else norm_ds
        )
        if not eff_viewer.can_see(floor_scope):
            _raise_locked_scope(ref_for_err, floor_scope, "mount_default_scope")

    if store is not None:
        if bool(store.capabilities().posix_path_backed):
            return _spi_read_text(path, repo_root=root_res, store=store, viewer=eff_viewer)
        _fold_non_posix_default_scope(
            store,
            cs.ObjRef(backend=cs.DEFAULT_BACKEND, mount=cs.DEFAULT_MOUNT, logical_key=_rel_key_for_lock(resolved_p)),
        )
    else:
        reg = cs.StoreRegistry.for_repo(root_res)
        cand = resolved_p if (resolved_p.is_relative_to(root_res) and not Path(path).is_symlink()) else path
        if resolved_p.is_relative_to(root_res) or bool(reg.get_provider().capabilities().posix_path_backed):
            ref = reg.to_ref(cand, repo_root=root_res, for_write=False)
            eff_store = reg.get_provider(ref.mount)
            if bool(eff_store.capabilities().posix_path_backed):
                if floor_scope is None or ref.mount != cs.DEFAULT_MOUNT:
                    return _spi_read_text(ref, repo_root=root_res, store=eff_store, viewer=eff_viewer)
            else:
                _fold_non_posix_default_scope(eff_store, ref)
    try:
        import cns_storage_git as _csg
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_git as _csg  # type: ignore[no-redef]
    if resolved_p.is_relative_to(root_res):
        rel_posix = resolved_p.relative_to(root_res).as_posix()
        if root_res.name in (".cns", ".eos", ".cns-local", ".eos-local"):
            base_def = cs.SCOPE_LOCAL_PRIVATE
        else:
            base_def = cs.SCOPE_PUBLIC
        if floor_scope is not None and not _csg._is_local_private_rel(rel_posix):
            eff_def = _narrow_scope_monotonic(base_def, floor_scope)
        else:
            eff_def = base_def
        if eff_def == _csg._SCOPE_CONFLICT:
            _raise_locked_scope(
                cs.ObjRef(backend=cs.DEFAULT_BACKEND, mount=cs.DEFAULT_MOUNT, logical_key=rel_posix),
                eff_def,
                "scope_conflict",
            )
        posix_store = _csg.GitPlainStore(root_res, default_scope=eff_def)
        return _spi_read_text(resolved_p, repo_root=root_res, store=posix_store, viewer=eff_viewer)
    posix_store = _csg.GitPlainStore(resolved_p.parent, default_scope=cs.SCOPE_LOCAL_PRIVATE)
    return _spi_read_text(resolved_p, repo_root=resolved_p.parent, store=posix_store, viewer=eff_viewer)


def _spi_write_json(
    path_or_ref: Path | str | Any,
    payload: Any,
    *,
    repo_root: Path,
    store: Any = None,
    scope_id: str | None = None,
    mode: int | None = 0o600,
) -> Any:
    cs = _storage_spi()
    provider, ref = _resolve_store_and_ref(
        path_or_ref, repo_root=repo_root, store=store, for_write=True
    )
    eff_scope = scope_id if scope_id is not None else cs.SCOPE_LOCAL_PRIVATE
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    return provider.write_cas(
        ref,
        serialized,
        expected_version=cs.UNCONDITIONAL,
        scope_id=eff_scope,
        mode=mode,
    )


REFLEX_SCHEMA_VERSION = 2

DEFAULT_MAX_REFLEX_HOPS = 3
MIN_REFLEX_HOPS = 1
MAX_REFLEX_HOPS_LIMIT = 20

DEFAULT_COOLDOWN_SECONDS = 60
MIN_COOLDOWN_SECONDS = 0
MAX_COOLDOWN_SECONDS_LIMIT = 86400

DEFAULT_SLOT_CAP = 4
MIN_SLOT_CAP = 1
MAX_SLOT_CAP_LIMIT = 64

DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE = 5
MIN_MAX_REFLEX_WAKES_PER_MINUTE = 1
MAX_WAKE_TIMESTAMPS = 256

DEFAULT_STALE_CLAIM_SECONDS = 1800
MAX_DEDUP_HISTORY = 256
MAX_HOP_ENTRIES = 512
MAX_COOLDOWN_ENTRIES = 512
MAX_PRIVATE_KEYS = 1024
MAX_LOCAL_RULES = 128

WATCH_ACT_TRIGGER_KINDS: tuple[str, ...] = (
    "cron_tick",
    "github_issue_opened",
    "github_discussion_opened",
    "email_intake_drop",
    "decision_pending",
    "decision_resolved",
)

REFLEX_STATE_REL_PATH = ".eos-local/reflex_state.json"
REFLEX_LOCK_REL_PATH = ".eos-local/reflex_state.lock"
LOCAL_REFLEX_CONFIG_REL_PATH = ".eos-local/reflex.yaml"
KILL_SWITCH_REL_PATH = ".eos-local/kill_switch.json"

REFLEX_DISPATCH_GATE_DECISIONS: tuple[str, ...] = (
    "allow_reflex_wake",
    "deny_kill_switch",
    "deny_board_paused",
    "deny_budget_band",
    "deny_untrusted_peer",
    "deny_hop_limit",
    "deny_cooldown",
    "deny_slot_cap",
    "deny_no_trigger",
)

REFLEX_WAKE_CLASSIFICATIONS: tuple[str, ...] = (
    "addressed",
    "failed",
    "approval",
    "local_noop",
)

LLM_WAKE_CLASSIFICATIONS: frozenset[str] = frozenset({
    "addressed",
    "failed",
    "approval",
})

ALLOWING_BUDGET_BANDS: frozenset[str] = frozenset({"green", "amber"})
ALL_BUDGET_BANDS: frozenset[str] = frozenset({"green", "amber", "orange", "red"})

TRUSTED_TIERS: frozenset[str] = frozenset({
    "trusted_owner",
    "local_self",
    "verified_peer",
    "owner",
    "trusted",
})

IMMUTABLE_NOOP_EVENT_TYPES: frozenset[str] = frozenset({
    "budget_orange",
    "budget_red",
    "external_event_wake",
})

ALLOWLISTED_INTEL_STREAMS: frozenset[str] = frozenset({
    "competitors",
    "watchlist",
})

FORBIDDEN_RULE_KEYS: frozenset[str] = frozenset({
    "command",
    "cmd",
    "shell",
    "exec",
    "eval",
    "script",
    "code",
    "python",
    "argv",
    "subprocess",
})

_SAFE_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z")
_MENTION_RE = re.compile(r"@([A-Za-z0-9][A-Za-z0-9_.-]{0,63})")

_INPROC_STATE_LOCKS_GUARD = threading.Lock()
_INPROC_STATE_LOCKS: dict[str, threading.Lock] = {}


class ReflexError(RuntimeError):
    """Base error for EOS local reflex operations."""


class ReflexStateError(ReflexError):
    """Raised when ``.eos-local/reflex_state.json`` is unsafe, symlinked, or corrupt."""


DEFAULT_REFLEX_RULES: tuple[dict[str, Any], ...] = (
    {
        "id": "card_ready_unclaimed",
        "event_type": "card_ready_unclaimed",
        "classification": "addressed",
        "action": "wake_worker",
        "wake_target": "llm",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 100,
        "description": "Ready unclaimed card with satisfied dependencies.",
    },
    {
        "id": "board_addressed_message",
        "event_type": "board_addressed_message",
        "classification": "addressed",
        "action": "wake_addressed_agent",
        "wake_target": "llm",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 110,
        "description": "Direct @mention or actionable board message awaiting response.",
    },
    {
        "id": "verify_failed",
        "event_type": "verify_failed",
        "classification": "failed",
        "action": "wake_fixer_rewind",
        "wake_target": "llm",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 150,
        "description": "Verification failure routed to fixer or rewind workflow.",
    },
    {
        "id": "ci_failed",
        "event_type": "ci_failed",
        "classification": "failed",
        "action": "wake_fixer_rewind",
        "wake_target": "llm",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 150,
        "description": "CI failure routed to fixer or rewind workflow.",
    },
    {
        "id": "owner_decision_required",
        "event_type": "owner_decision_required",
        "classification": "approval",
        "action": "route_owner_inbox",
        "wake_target": "owner_inbox",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 200,
        "description": "Owner decision required; route to Owner Inbox without auto-executing.",
    },
    {
        "id": "human_only_capability",
        "event_type": "human_only_capability",
        "classification": "approval",
        "action": "route_owner_inbox",
        "wake_target": "owner_inbox",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 200,
        "description": "Human-only capability requested; route to Owner Inbox without auto-executing.",
    },
    {
        "id": "wake_on_ready",
        "event_type": "wake_on_ready",
        "classification": "approval",
        "action": "route_owner_inbox",
        "wake_target": "owner_inbox",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 180,
        "description": "Deferred wake_on: trigger condition met; surface for human confirmation.",
    },
    {
        "id": "external_event_wake",
        "event_type": "external_event_wake",
        "classification": "local_noop",
        "action": "deterministic_external_event_wake",
        "wake_target": "none",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 185,
        "description": "Deterministic $0 wake_on.external_event match (zero LLM reflex wake budget).",
    },
    {
        "id": "budget_orange",
        "event_type": "budget_orange",
        "classification": "local_noop",
        "action": "deterministic_downshift_freeze",
        "wake_target": "none",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 300,
        "description": "Orange budget band: deterministic $0 downshift and launch freeze (zero LLM wake).",
    },
    {
        "id": "budget_red",
        "event_type": "budget_red",
        "classification": "local_noop",
        "action": "deterministic_hard_halt",
        "wake_target": "none",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 310,
        "description": "Red budget band: deterministic $0 hard halt (zero LLM wake).",
    },
    {
        "id": "stale_claim_timeout",
        "event_type": "stale_claim_timeout",
        "classification": "local_noop",
        "action": "deterministic_stale_warning",
        "wake_target": "none",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 90,
        "description": "Stale claim timeout: deterministic $0 reclaim/warning event (zero LLM wake).",
    },
    {
        "id": "board_noise",
        "event_type": "board_noise",
        "classification": "local_noop",
        "action": "suppress_noise",
        "wake_target": "none",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 10,
        "description": "Unaddressed board chatter or heartbeat suppressed at $0.",
    },
    {
        "id": "inbox_new_drop",
        "event_type": "inbox_new_drop",
        "classification": "local_noop",
        "action": "suggest_inbox_triage",
        "wake_target": "none",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 120,
        "description": "$0 suggest-only triage & dedup hint for quarantined INB-* drops (never auto-dispatches).",
    },
    {
        "id": "cron_tick",
        "event_type": "cron_tick",
        "classification": "addressed",
        "action": "wake_scheduled_card",
        "wake_target": "llm",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 130,
        "description": "Coalescing UTC schedule due tick for an eligible non-quarantined card.",
    },
    {
        "id": "github_issue_opened",
        "event_type": "github_issue_opened",
        "classification": "approval",
        "action": "triage_github_issue",
        "wake_target": "owner_inbox",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 170,
        "description": "New GitHub issue opened; surface to Owner Inbox without autonomous live reply.",
    },
    {
        "id": "github_discussion_opened",
        "event_type": "github_discussion_opened",
        "classification": "approval",
        "action": "triage_github_discussion",
        "wake_target": "owner_inbox",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 165,
        "description": "New GitHub discussion opened; surface to Owner Inbox without autonomous live reply.",
    },
    {
        "id": "email_intake_drop",
        "event_type": "email_intake_drop",
        "classification": "local_noop",
        "action": "suggest_inbox_triage",
        "wake_target": "none",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 120,
        "description": "$0 suggest-only triage for quarantined email intake drops (never auto-dispatches coding workers).",
    },
    {
        "id": "decision_pending",
        "event_type": "decision_pending",
        "classification": "approval",
        "action": "route_owner_inbox",
        "wake_target": "owner_inbox",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 210,
        "description": "Pending DEC-* decision awaiting human adjudication; route to Owner Inbox.",
    },
    {
        "id": "decision_resolved",
        "event_type": "decision_resolved",
        "classification": "addressed",
        "action": "wake_unblocked_card",
        "wake_target": "llm",
        "auto_execute": False,
        "enabled": True,
        "cooldown_scope": "target",
        "priority": 140,
        "description": "Resolved DEC-* decision unblocked card; verify no other pending DEC-* remains before waking.",
    },
)


def evaluate_reflex_dispatch_gate(
    board_paused: bool,
    kill_switch_active: bool,
    budget_band_allows: bool,
    cooldown_elapsed: bool,
    within_hop_limit: bool,
    trust_tier_trusted: bool,
    within_slot_cap: bool,
    trigger_matched: bool,
) -> tuple[bool, str]:
    """Pure finite decision gate for local reflex dispatch (Lean 4 decidable).

    Deterministic 256-state truth table (8 boolean inputs -> 9 exact codes).
    Fails closed in strict priority order:
      1. ``deny_kill_switch``
      2. ``deny_board_paused``
      3. ``deny_budget_band``
      4. ``deny_untrusted_peer``
      5. ``deny_hop_limit``
      6. ``deny_cooldown``
      7. ``deny_slot_cap``
      8. ``deny_no_trigger``
    Returns ``(True, "allow_reflex_wake")`` ONLY when all safety, budget,
    trust, hop, cooldown, slot, and trigger preconditions pass.
    """
    if bool(kill_switch_active):
        return (False, "deny_kill_switch")
    if bool(board_paused):
        return (False, "deny_board_paused")
    if not bool(budget_band_allows):
        return (False, "deny_budget_band")
    if not bool(trust_tier_trusted):
        return (False, "deny_untrusted_peer")
    if not bool(within_hop_limit):
        return (False, "deny_hop_limit")
    if not bool(cooldown_elapsed):
        return (False, "deny_cooldown")
    if not bool(within_slot_cap):
        return (False, "deny_slot_cap")
    if not bool(trigger_matched):
        return (False, "deny_no_trigger")
    return (True, "allow_reflex_wake")


def _utc_iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clamp_int(raw: Any, *, default: int, minimum: int, maximum: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    if val < minimum:
        return minimum
    if val > maximum:
        return maximum
    return val


def _is_trust_tier_trusted(trust_tier: Any) -> bool:
    norm = str(trust_tier or "").strip().lower()
    return norm in TRUSTED_TIERS


def _wake_target_for_classification(classification: str) -> str:
    if classification in ("addressed", "failed"):
        return "llm"
    if classification == "approval":
        return "owner_inbox"
    return "none"


def _resolve_repo_root(repo_root: Path | str) -> Path:
    return Path(repo_root).expanduser().resolve()


def _inproc_lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _INPROC_STATE_LOCKS_GUARD:
        lock = _INPROC_STATE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _INPROC_STATE_LOCKS[key] = lock
        return lock


def _assert_safe_local_path(root: Path, rel_path: str | Path, *, create_dir: bool = False) -> Path:
    """Verify every ancestor and leaf under ``root`` is symlink-free and inside ``root``."""
    parts = Path(rel_path).parts
    cur = root
    for idx, part in enumerate(parts):
        cur = cur / part
        is_leaf = idx == len(parts) - 1
        if os.path.islink(str(cur)) or cur.is_symlink():
            raise ReflexStateError(f"Refusing symlinked reflex path: {cur}")
        if not is_leaf:
            if cur.exists():
                if not cur.is_dir():
                    raise ReflexStateError(f"Expected directory for reflex path: {cur}")
                resolved = cur.resolve()
                if not resolved.is_relative_to(root):
                    raise ReflexStateError(f"Reflex directory escapes repo root: {resolved}")
            elif create_dir:
                cur.mkdir(parents=True, exist_ok=True)
                try:
                    os.chmod(cur, 0o700)
                except OSError:
                    pass
                resolved = cur.resolve()
                if not resolved.is_relative_to(root):
                    raise ReflexStateError(f"Reflex directory escapes repo root: {resolved}")
            else:
                return root / rel_path
    if cur.exists():
        resolved = cur.resolve()
        if not resolved.is_relative_to(root):
            raise ReflexStateError(f"Reflex path escapes repo root: {resolved}")
    return cur


def _ensure_safe_local_dir(root: Path, *, create: bool) -> Path:
    for cand_name in (".cns-local", ".eos-local"):
        cand = root / cand_name
        if os.path.islink(str(cand)) or cand.is_symlink():
            raise ReflexStateError(f"Refusing symlinked {cand_name} directory at {cand}")
    local_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")
    if local_dir.exists():
        if not local_dir.is_dir():
            raise ReflexStateError(f"{local_dir.name} exists and is not a directory: {local_dir}")
        resolved = local_dir.resolve()
        if not resolved.is_relative_to(root):
            raise ReflexStateError(f"{local_dir.name} resolves outside repo root: {resolved}")
        return resolved
    if not create:
        return local_dir
    local_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(local_dir, 0o700)
    except OSError:
        pass
    resolved = local_dir.resolve()
    if not resolved.is_relative_to(root):
        raise ReflexStateError(f"{local_dir.name} resolves outside repo root: {resolved}")
    return resolved


def _validated_local_file(root: Path, rel_path: str, *, create_dir: bool = False) -> Path:
    local_dir = _ensure_safe_local_dir(root, create=create_dir)
    norm_rel = rel_path.replace("\\", "/").lstrip("/")
    for prefix in (".eos-local/", ".cns-local/"):
        if norm_rel.startswith(prefix):
            norm_rel = f"{local_dir.name}/{norm_rel[len(prefix):]}"
            break
    return _assert_safe_local_path(root, norm_rel, create_dir=create_dir)


@contextlib.contextmanager
def _reflex_state_lock(
    root: Path,
    *,
    leases: Any = None,
    store: Any = None,
) -> Iterator[Path]:
    """Acquire dedicated non-nested reflex state mutex via ``LeaseProvider``."""
    cs = _storage_spi()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    if _is_posix_store(eff_store, root):
        local_dir = _ensure_safe_local_dir(root, create=True)
        lock_path = local_dir / "reflex_state.lock"
        if lock_path.is_symlink():
            raise ReflexStateError(f"Refusing symlinked reflex lock file: {lock_path}")
    else:
        lock_path = root / ".cns-local" / "reflex_state.lock"
    inproc = _inproc_lock_for(lock_path)
    with inproc:
        eff_leases = leases
        if eff_leases is None:
            if eff_store is not None and callable(getattr(eff_store, "lease_provider", None)):
                eff_leases = eff_store.lease_provider()
            else:
                eff_leases = _leases_spi().GitPlainLeaseProvider(root)
        mount_id = str(getattr(eff_store, "mount_id", None) or getattr(eff_leases, "mount_id", None) or cs.DEFAULT_MOUNT)
        with eff_leases.acquire_mutex(mount_id, "guard", key=f"reflex_state:{root}"):
            yield lock_path


def _find_shared_repo_config_path(root: Path) -> Path | None:
    for rel in ("cns/cns_repo_config.yaml", "eos/cns_repo_config.yaml", "framework/cns_repo_config.yaml", "cns_repo_config.yaml"):
        cand = root / rel
        if cand.is_symlink() or cand.is_file():
            return cand
    return None


def _safe_load_yaml_dict(
    path: Path,
    *,
    label: str,
    repo_root: Path | None = None,
    store: Any = None,
    viewer: Any = None,
) -> tuple[dict[str, Any], list[str]]:
    cs = _storage_spi()
    if path.is_symlink():
        return {}, [f"Refused symlinked {label} at {path.name}"]
    eff_root = repo_root if repo_root is not None else path.parent
    if not path.is_file():
        try:
            eff_store = store if store is not None else cs.StoreRegistry.for_repo(eff_root).get_provider()
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            raise
        except (OSError, cs.StorageError) as exc:
            return {}, [f"Failed to read {label}: {exc}"]
        if not bool(eff_store.capabilities().posix_path_backed):
            try:
                raw_text = _spi_read_text(path, repo_root=eff_root, store=eff_store, viewer=viewer)
            except (cs.ArtifactNotFoundError, FileNotFoundError):
                return {}, []
            except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
                raise
            except (OSError, cs.StorageError) as exc:
                return {}, [f"Failed to read {label}: {exc}"]
        else:
            return {}, []
    else:
        try:
            raw_text = _spi_read_posix_text(path, repo_root=eff_root, store=store, viewer=viewer)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            raise
        except (OSError, cs.StorageError) as exc:
            return {}, [f"Failed to read {label}: {exc}"]
    if not raw_text.strip():
        return {}, []
    try:
        loaded = cns_config.yaml_safe_load(raw_text)
    except Exception as exc:  # noqa: BLE001
        return {}, [f"Invalid YAML in {label}: {exc}"]
    if loaded is None:
        return {}, []
    if not isinstance(loaded, dict):
        return {}, [f"{label} must be a YAML mapping, got {type(loaded).__name__}"]
    return dict(loaded), []


def _sanitize_declarative_rule(
    raw_rule: Any,
    *,
    default_cooldown: int,
    default_max_hops: int,
    source: str,
    warnings: list[str],
) -> dict[str, Any] | None:
    if not isinstance(raw_rule, dict):
        warnings.append(f"Ignored non-mapping reflex rule in {source}")
        return None
    forbidden = sorted(k for k in raw_rule if str(k).strip().lower() in FORBIDDEN_RULE_KEYS)
    if forbidden:
        warnings.append(f"Rejected unsafe executable keys {forbidden} in {source} reflex rule")
        return None
    rule_id = str(raw_rule.get("id") or raw_rule.get("event_type") or "").strip()
    event_type = str(raw_rule.get("event_type") or rule_id).strip()
    if not rule_id or not _SAFE_ID_RE.fullmatch(rule_id):
        warnings.append(f"Ignored reflex rule with invalid id {rule_id!r} in {source}")
        return None
    if not event_type or not _SAFE_ID_RE.fullmatch(event_type):
        warnings.append(f"Ignored reflex rule with invalid event_type {event_type!r} in {source}")
        return None

    raw_cls = str(raw_rule.get("classification") or "").strip().lower()
    if raw_cls not in REFLEX_WAKE_CLASSIFICATIONS:
        warnings.append(
            f"Ignored reflex rule {rule_id!r} with invalid classification {raw_cls!r} in {source}"
        )
        return None
    if event_type in IMMUTABLE_NOOP_EVENT_TYPES and raw_cls != "local_noop":
        warnings.append(
            f"Refused elevating immutable safety event {event_type!r} from 'local_noop' in {source}"
        )
        raw_cls = "local_noop"

    raw_action = str(raw_rule.get("action") or f"reflex_{rule_id}").strip()
    clean_action = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_action)[:128].strip("_") or f"reflex_{rule_id}"
    desc = str(raw_rule.get("description") or "").strip()[:240]
    enabled = bool(raw_rule.get("enabled", True))
    cooldown_sec = _clamp_int(
        raw_rule.get("cooldown_seconds"),
        default=default_cooldown,
        minimum=MIN_COOLDOWN_SECONDS,
        maximum=MAX_COOLDOWN_SECONDS_LIMIT,
    )
    max_hops = _clamp_int(
        raw_rule.get("max_hops"),
        default=default_max_hops,
        minimum=MIN_REFLEX_HOPS,
        maximum=MAX_REFLEX_HOPS_LIMIT,
    )
    priority = _clamp_int(raw_rule.get("priority"), default=100, minimum=0, maximum=1000)
    scope = str(raw_rule.get("cooldown_scope") or "target").strip().lower()
    if scope not in ("rule", "target"):
        scope = "rule"

    return {
        "id": rule_id,
        "event_type": event_type,
        "classification": raw_cls,
        "action": clean_action,
        "wake_target": _wake_target_for_classification(raw_cls),
        "auto_execute": False,
        "enabled": enabled,
        "cooldown_seconds": cooldown_sec,
        "max_hops": max_hops,
        "cooldown_scope": scope,
        "priority": priority,
        "source": source,
        "description": desc,
    }


def _raw_master_policy_path() -> Path:
    override = (
        os.environ.get("CNS_MASTER_POLICY_PATH", "").strip()
        or os.environ.get("EOS_MASTER_POLICY_PATH", "").strip()
    )
    if override:
        return Path(override).expanduser()
    global_home = (
        os.environ.get("CNS_GLOBAL_HOME", "").strip()
        or os.environ.get("EOS_GLOBAL_HOME", "").strip()
    )
    if global_home:
        return Path(global_home).expanduser() / "master_policy.yaml"
    cand_new = Path.home() / ".cns" / "master_policy.yaml"
    try:
        if cand_new.exists() or cand_new.is_symlink():
            return cand_new
    except PermissionError:
        return cand_new
    cand_old = Path.home() / ".eos" / "master_policy.yaml"
    try:
        if cand_old.exists() or cand_old.is_symlink():
            return cand_old
    except PermissionError:
        return cand_new
    return cand_new


def _load_master_policy_for_reflex() -> dict[str, Any]:
    raw_mp = _raw_master_policy_path()
    parent = raw_mp.parent
    try:
        if os.path.islink(str(raw_mp)) or raw_mp.is_symlink():
            raise ReflexError(f"Refusing symlinked master_policy.yaml: {raw_mp}")
        if parent.name in (".cns", ".cns-local", ".eos", ".eos-local") or (
            os.environ.get("CNS_GLOBAL_HOME", "").strip()
            or os.environ.get("EOS_GLOBAL_HOME", "").strip()
        ):
            if os.path.islink(str(parent)) or parent.is_symlink():
                raise ReflexError(f"Refusing symlinked master_policy directory: {parent}")
        if not raw_mp.exists():
            return {}
        if not raw_mp.is_file():
            raise ReflexError(f"master_policy.yaml is not a regular file: {raw_mp}")
    except PermissionError:
        return {}
    try:
        raw_text = _spi_read_text(raw_mp, repo_root=raw_mp.parent)
    except PermissionError:
        return {}
    except Exception as exc:  # noqa: BLE001
        raise ReflexError(f"Failed to read master_policy.yaml ({raw_mp}): {exc}") from exc
    if not raw_text.strip():
        return {}
    try:
        loaded = cns_config.yaml_safe_load(raw_text)
    except Exception as exc:  # noqa: BLE001
        raise ReflexError(f"Invalid YAML in master_policy.yaml ({raw_mp}): {exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ReflexError(f"master_policy.yaml ({raw_mp}) must be a YAML mapping")
    return dict(loaded)


def _load_reflex_config(
    root: Path, *, viewer: Any = None
) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    cs = _storage_spi()
    warnings: list[str] = []
    mp = _load_master_policy_for_reflex()
    mp_reflex_top = mp.get("reflex")
    if mp_reflex_top is not None and not isinstance(mp_reflex_top, dict):
        raise ReflexError("master_policy.yaml 'reflex' section must be a YAML mapping")
    mp_ap_top = mp.get("autopilot")
    if mp_ap_top is not None and not isinstance(mp_ap_top, dict):
        raise ReflexError("master_policy.yaml 'autopilot' section must be a YAML mapping")
    mp_ap_reflex = mp_ap_top.get("reflex") if isinstance(mp_ap_top, dict) else None
    if mp_ap_reflex is not None and not isinstance(mp_ap_reflex, dict):
        raise ReflexError("master_policy.yaml 'autopilot.reflex' section must be a YAML mapping")
    mp_rx_candidates = [src for src in (mp_reflex_top, mp_ap_reflex) if isinstance(src, dict)]

    _numeric_bound_keys = (
        "max_reflex_hops",
        "cooldown_seconds",
        "slot_cap",
        "stale_claim_seconds",
        "max_reflex_wakes_per_minute",
    )

    shared_path = _find_shared_repo_config_path(root)
    shared_doc: dict[str, Any] = {}
    shared_locked = False
    if shared_path is not None:
        try:
            shared_doc, shared_warns = _safe_load_yaml_dict(
                shared_path, label=shared_path.name, repo_root=root, viewer=viewer
            )
            warnings.extend(shared_warns)
        except cs.ArtifactLockedError:
            # Control-plane repo config may inherit a non-public root storage.default_scope
            # (e.g. mount:vault); read POSIX config via cns_config.load_repo_config (matching
            # _load_mount_scope_roots) so cleared and restricted callers enforce numeric bounds
            # without crashing or leaking viewer-restricted fields (e.g. intel_sender_allowlist).
            if not (shared_path.is_file() and not shared_path.is_symlink()):
                raise
            loaded_cfg = cns_config.load_repo_config(shared_path, repo_root=root)
            shared_doc = dict(loaded_cfg) if isinstance(loaded_cfg, dict) else {}
            shared_locked = True

    shared_reflex = shared_doc.get("reflex")
    if shared_reflex is not None and not isinstance(shared_reflex, dict):
        if not shared_locked:
            warnings.append("Shared repo config 'reflex' section must be a mapping; ignoring")
        shared_reflex = {}
    shared_reflex = dict(shared_reflex or {})
    if shared_locked:
        shared_reflex = {
            k: v for k, v in shared_reflex.items() if k in _numeric_bound_keys
        }

    local_doc: dict[str, Any] = {}
    if (root / ".cns-local").is_symlink() or (root / ".eos-local").is_symlink():
        warnings.append("Refused symlinked local state directory when loading reflex config")
    else:
        local_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")
        local_path = local_dir / "reflex.yaml"
        if not local_path.exists():
            alt_dir = root / (".eos-local" if local_dir.name == ".cns-local" else ".cns-local")
            if (alt_dir / "reflex.yaml").exists():
                local_path = alt_dir / "reflex.yaml"
        try:
            local_doc, local_warns = _safe_load_yaml_dict(
                local_path,
                label=f"{local_path.parent.name}/reflex.yaml",
                repo_root=root,
                viewer=viewer,
            )
            warnings.extend(local_warns)
        except cs.ArtifactLockedError:
            local_doc = {}

    local_nested = local_doc.get("reflex")
    if local_nested is not None and not isinstance(local_nested, dict):
        warnings.append("Local reflex.yaml 'reflex' section must be a mapping; ignoring")
        local_reflex: dict[str, Any] = {}
    elif isinstance(local_nested, dict) and len(local_doc) == 1:
        local_reflex = dict(local_nested)
    else:
        local_reflex = dict(local_doc)
        if isinstance(local_nested, dict):
            for k, v in local_nested.items():
                local_reflex.setdefault(k, v)

    merged: dict[str, Any] = {}
    explicit_wake_rate_configured = False
    for layer in (shared_reflex, local_reflex):
        for k in _numeric_bound_keys:
            if k in layer and layer[k] is not None:
                merged[k] = layer[k]
                if k == "max_reflex_wakes_per_minute":
                    explicit_wake_rate_configured = True

    max_reflex_hops = _clamp_int(
        merged.get("max_reflex_hops"),
        default=DEFAULT_MAX_REFLEX_HOPS,
        minimum=MIN_REFLEX_HOPS,
        maximum=MAX_REFLEX_HOPS_LIMIT,
    )
    cooldown_seconds = _clamp_int(
        merged.get("cooldown_seconds"),
        default=DEFAULT_COOLDOWN_SECONDS,
        minimum=MIN_COOLDOWN_SECONDS,
        maximum=MAX_COOLDOWN_SECONDS_LIMIT,
    )
    slot_cap = _clamp_int(
        merged.get("slot_cap"),
        default=DEFAULT_SLOT_CAP,
        minimum=MIN_SLOT_CAP,
        maximum=MAX_SLOT_CAP_LIMIT,
    )
    stale_claim_seconds = _clamp_int(
        merged.get("stale_claim_seconds"),
        default=DEFAULT_STALE_CLAIM_SECONDS,
        minimum=60,
        maximum=86400 * 7,
    )
    max_reflex_wakes_per_minute = _clamp_int(
        merged.get("max_reflex_wakes_per_minute"),
        default=DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE,
        minimum=MIN_MAX_REFLEX_WAKES_PER_MINUTE,
        maximum=DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE,
    )

    mp_max_hops_cap: int | None = None
    mp_min_cooldown_floor: int | None = None
    for mp_rx in mp_rx_candidates:
        if "max_reflex_hops" in mp_rx and mp_rx["max_reflex_hops"] is not None:
            mp_hops = _clamp_int(
                mp_rx["max_reflex_hops"],
                default=max_reflex_hops,
                minimum=MIN_REFLEX_HOPS,
                maximum=MAX_REFLEX_HOPS_LIMIT,
            )
            max_reflex_hops = min(max_reflex_hops, mp_hops)
            mp_max_hops_cap = mp_hops if mp_max_hops_cap is None else min(mp_max_hops_cap, mp_hops)
        if "cooldown_seconds" in mp_rx and mp_rx["cooldown_seconds"] is not None:
            mp_cd = _clamp_int(
                mp_rx["cooldown_seconds"],
                default=cooldown_seconds,
                minimum=MIN_COOLDOWN_SECONDS,
                maximum=MAX_COOLDOWN_SECONDS_LIMIT,
            )
            cooldown_seconds = max(cooldown_seconds, mp_cd)
            mp_min_cooldown_floor = mp_cd if mp_min_cooldown_floor is None else max(mp_min_cooldown_floor, mp_cd)
        if "slot_cap" in mp_rx and mp_rx["slot_cap"] is not None:
            mp_sc = _clamp_int(
                mp_rx["slot_cap"],
                default=slot_cap,
                minimum=MIN_SLOT_CAP,
                maximum=MAX_SLOT_CAP_LIMIT,
            )
            slot_cap = min(slot_cap, mp_sc)
        if "stale_claim_seconds" in mp_rx and mp_rx["stale_claim_seconds"] is not None:
            mp_stale = _clamp_int(
                mp_rx["stale_claim_seconds"],
                default=stale_claim_seconds,
                minimum=60,
                maximum=86400 * 7,
            )
            stale_claim_seconds = min(stale_claim_seconds, mp_stale)
        if "max_reflex_wakes_per_minute" in mp_rx and mp_rx["max_reflex_wakes_per_minute"] is not None:
            mp_wakes = _clamp_int(
                mp_rx["max_reflex_wakes_per_minute"],
                default=max_reflex_wakes_per_minute,
                minimum=MIN_MAX_REFLEX_WAKES_PER_MINUTE,
                maximum=DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE,
            )
            max_reflex_wakes_per_minute = min(max_reflex_wakes_per_minute, mp_wakes)
            explicit_wake_rate_configured = True

    for mp_extra in (mp.get("dials"), mp.get("autopilot_v2")):
        if isinstance(mp_extra, dict) and mp_extra.get("max_reflex_wakes_per_minute") is not None:
            mp_wakes = _clamp_int(
                mp_extra["max_reflex_wakes_per_minute"],
                default=max_reflex_wakes_per_minute,
                minimum=MIN_MAX_REFLEX_WAKES_PER_MINUTE,
                maximum=DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE,
            )
            max_reflex_wakes_per_minute = min(max_reflex_wakes_per_minute, mp_wakes)
            explicit_wake_rate_configured = True

    rules_by_id: dict[str, dict[str, Any]] = {}
    for base_rule in DEFAULT_REFLEX_RULES:
        copy_rule = dict(base_rule)
        copy_rule["cooldown_seconds"] = cooldown_seconds
        copy_rule["max_hops"] = max_reflex_hops
        copy_rule["source"] = "builtin"
        rules_by_id[copy_rule["id"]] = copy_rule

    for layer_src, layer_doc in (("repo_config", shared_reflex), ("local_config", local_reflex)):
        raw_rules = layer_doc.get("rules")
        if raw_rules is None:
            continue
        if not isinstance(raw_rules, list):
            warnings.append(f"Reflex rules in {layer_src} must be a list; ignoring")
            continue
        for raw_item in raw_rules[:MAX_LOCAL_RULES]:
            sanitized = _sanitize_declarative_rule(
                raw_item,
                default_cooldown=cooldown_seconds,
                default_max_hops=max_reflex_hops,
                source=layer_src,
                warnings=warnings,
            )
            if sanitized is not None:
                rules_by_id[sanitized["id"]] = sanitized

    # Enforce monotonic master_policy clamping on EVERY rule (including per-rule overrides).
    if mp_max_hops_cap is not None or mp_min_cooldown_floor is not None:
        for r in rules_by_id.values():
            if mp_max_hops_cap is not None:
                r["max_hops"] = min(int(r["max_hops"]), mp_max_hops_cap)
            if mp_min_cooldown_floor is not None:
                r["cooldown_seconds"] = max(int(r["cooldown_seconds"]), mp_min_cooldown_floor)

    auto_route_allowlisted_intel = False
    for layer in (shared_reflex, local_reflex):
        if isinstance(layer.get("auto_route_allowlisted_intel"), bool):
            auto_route_allowlisted_intel = bool(layer["auto_route_allowlisted_intel"])
    for mp_rx in mp_rx_candidates:
        if mp_rx.get("auto_route_allowlisted_intel") is False:
            auto_route_allowlisted_intel = False

    intel_allowlist: list[str] = []
    for layer in (shared_reflex, local_reflex):
        raw_al = layer.get("intel_sender_allowlist")
        if isinstance(raw_al, list):
            for item in raw_al:
                if isinstance(item, str):
                    clean_s = item.strip().lower()
                    if clean_s and clean_s not in intel_allowlist:
                        intel_allowlist.append(clean_s)

    ordered_rules = sorted(
        rules_by_id.values(),
        key=lambda r: (-int(r.get("priority", 100)), str(r.get("id", ""))),
    )
    cfg = {
        "max_reflex_hops": max_reflex_hops,
        "cooldown_seconds": cooldown_seconds,
        "slot_cap": slot_cap,
        "stale_claim_seconds": stale_claim_seconds,
        "max_reflex_wakes_per_minute": max_reflex_wakes_per_minute,
        "explicit_wake_rate_configured": explicit_wake_rate_configured,
        "auto_route_allowlisted_intel": auto_route_allowlisted_intel,
        "intel_sender_allowlist": intel_allowlist,
    }
    return cfg, ordered_rules, warnings


def list_reflex_rules(repo_root: Path | str) -> list[dict[str, Any]]:
    """Return active declarative `$0` reflex rules for ``repo_root``."""
    root = _resolve_repo_root(repo_root)
    _cfg, rules, _warnings = _load_reflex_config(root)
    return rules


def canonical_card_hop_key(epic_id: str | None = "", card_id: str | None = "") -> str:
    """Return canonical durable ``card_hops`` key ``card:<epic_id>/<card_id>``.

    When ``epic_id`` is omitted (or encoded inside ``card_id`` as
    ``<epic_id>/<card_id>`` or ``card:<epic_id>/<card_id>``), extracts both
    canonically; falls back to ``card:<card_id>`` when no epic ID is present, or
    ``""`` when neither identifies a card.
    """
    eid = str(epic_id or "").strip()
    cid = str(card_id or "").strip()

    for pfx in ("card:", "wake_on:"):
        if eid.startswith(pfx):
            eid = eid[len(pfx) :].strip()
        if cid.startswith(pfx):
            cid = cid[len(pfx) :].strip()

    if not eid and "/" in cid:
        left, right = cid.split("/", 1)
        eid = left.strip()
        cid = right.strip()
    elif not cid and "/" in eid:
        left, right = eid.split("/", 1)
        eid = left.strip()
        cid = right.strip()

    if not cid:
        return ""
    if eid:
        return f"card:{eid}/{cid}"
    return f"card:{cid}"


def _extract_event_card_hop_key(ev: dict[str, Any]) -> str:
    """Extract canonical ``card:<epic_id>/<card_id>`` key for card events, else ``""``."""
    eid = str(ev.get("epic_id") or ev.get("epic") or "").strip()
    cid = str(ev.get("card_id") or "").strip()
    if not cid:
        for cand in (ev.get("target_key"), ev.get("chain_id")):
            s = str(cand or "").strip()
            for pfx in ("card:", "wake_on:"):
                if s.startswith(pfx):
                    s = s[len(pfx) :]
            if "/" in s and not s.startswith(("board:", "budget:", "schedule:", "unmatched:", "/", "http:", "https:")):
                left, right = s.split("/", 1)
                if left.strip() and right.strip() and "/" not in right:
                    eid = eid or left.strip()
                    cid = right.strip()
                    break
    if not cid:
        return ""
    return canonical_card_hop_key(eid, cid)


def _legacy_hop_key_to_card_key(raw_key: str) -> str:
    """Convert a legacy ``hop_counts`` key into a canonical ``card_hops`` key if it names a card."""
    s = str(raw_key or "").strip()
    if not s or s.startswith(("board:", "budget:", "schedule:", "unmatched:", "/")):
        return ""
    if s.startswith("card:"):
        return canonical_card_hop_key("", s)
    if s.startswith("wake_on:"):
        rest = s[len("wake_on:") :].strip()
        if "/" in rest:
            return canonical_card_hop_key("", rest)
        return canonical_card_hop_key("", rest) if rest else ""
    if "/" in s:
        left, right = s.split("/", 1)
        if left.strip() and right.strip() and "/" not in right:
            return canonical_card_hop_key(left.strip(), right.strip())
    return ""


def _default_state() -> dict[str, Any]:
    return {
        "schema_version": REFLEX_SCHEMA_VERSION,
        "updated_at": 0.0,
        "updated_iso": "",
        "card_hops": {},
        "hop_counts": {},
        "last_fired_at": {},
        "dedup_history": [],
        "wake_timestamps": [],
        "private_keys": [],
        "counters": {
            "total_evaluations": 0,
            "total_allowed_wakes": 0,
            "total_suppressed": 0,
            "total_local_noops": 0,
            "total_dedup_hits": 0,
            "total_hop_blocks": 0,
            "total_cooldown_blocks": 0,
            "total_rate_limit_blocks": 0,
            "total_governance_blocks": 0,
            "total_decision_blocks": 0,
        },
    }


def _trim_dict_fifo(mapping: dict[str, Any], max_items: int) -> dict[str, Any]:
    if len(mapping) <= max_items:
        return mapping
    items = list(mapping.items())[-max_items:]
    return dict(items)


def _coerce_state(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ReflexStateError("reflex_state.json root must be a JSON object")
    state = _default_state()
    state["updated_at"] = float(raw.get("updated_at") or 0.0)
    state["updated_iso"] = str(raw.get("updated_iso") or "")

    all_hops: dict[str, int] = {}
    raw_hops = raw.get("hop_counts")
    if raw_hops is not None:
        if not isinstance(raw_hops, dict):
            raise ReflexStateError("reflex_state.json hop_counts must be a JSON object")
        for k, v in raw_hops.items():
            if isinstance(k, str) and k:
                all_hops[k] = max(0, int(v)) if not isinstance(v, bool) else 0
        state["hop_counts"] = _trim_dict_fifo(all_hops, MAX_HOP_ENTRIES)

    card_hops: dict[str, int] = {}
    raw_card_hops = raw.get("card_hops")
    if raw_card_hops is not None:
        if not isinstance(raw_card_hops, dict):
            raise ReflexStateError("reflex_state.json card_hops must be a JSON object")
        for k, v in raw_card_hops.items():
            if isinstance(k, str) and k:
                val = max(0, int(v)) if not isinstance(v, bool) else 0
                canon = canonical_card_hop_key("", k)
                if canon:
                    card_hops[canon] = max(card_hops.get(canon, 0), val)

    raw_hist = raw.get("dedup_history")
    if raw_hist is not None:
        if not isinstance(raw_hist, list):
            raise ReflexStateError("reflex_state.json dedup_history must be a JSON array")
        hist: list[dict[str, Any]] = []
        for entry in raw_hist[-MAX_DEDUP_HISTORY:]:
            if isinstance(entry, dict) and entry.get("fingerprint"):
                hist.append(dict(entry))
        state["dedup_history"] = hist

    # Legacy v1 migration: preserve all card hop counts from pre-trim hop_counts
    # (and dedup_history target mappings when card_hops was absent).
    raw_ver = raw.get("schema_version")
    legacy_mode = raw_card_hops is None or (
        isinstance(raw_ver, int) and not isinstance(raw_ver, bool) and raw_ver < REFLEX_SCHEMA_VERSION
    )
    if legacy_mode:
        for hk, hv in all_hops.items():
            canon = _legacy_hop_key_to_card_key(hk)
            if canon:
                card_hops[canon] = max(card_hops.get(canon, 0), hv)
        if raw_card_hops is None and isinstance(raw_hist, list):
            for entry in raw_hist:
                if not isinstance(entry, dict):
                    continue
                tk = str(entry.get("target_key") or "").strip()
                hk = str(entry.get("hop_key") or "").strip()
                canon = _legacy_hop_key_to_card_key(tk)
                if canon and hk in all_hops:
                    ehop = entry.get("hop_count")
                    ev_val = max(0, int(ehop)) if isinstance(ehop, int) and not isinstance(ehop, bool) else 0
                    card_hops[canon] = max(card_hops.get(canon, 0), all_hops[hk], ev_val)
    state["card_hops"] = card_hops

    raw_cd = raw.get("last_fired_at")
    if raw_cd is not None:
        if not isinstance(raw_cd, dict):
            raise ReflexStateError("reflex_state.json last_fired_at must be a JSON object")
        cds: dict[str, float] = {}
        for k, v in raw_cd.items():
            if isinstance(k, str) and k and not isinstance(v, bool):
                cds[k] = float(v)
        state["last_fired_at"] = _trim_dict_fifo(cds, MAX_COOLDOWN_ENTRIES)

    raw_wakes = raw.get("wake_timestamps")
    if raw_wakes is not None:
        if not isinstance(raw_wakes, list):
            raise ReflexStateError("reflex_state.json wake_timestamps must be a JSON array")
        wakes: list[float] = []
        for ts in raw_wakes[-MAX_WAKE_TIMESTAMPS:]:
            if not isinstance(ts, bool):
                wakes.append(float(ts))
        state["wake_timestamps"] = wakes

    raw_pk = raw.get("private_keys")
    if raw_pk is not None:
        if not isinstance(raw_pk, list):
            raise ReflexStateError("reflex_state.json private_keys must be a JSON array")
        pkeys: list[str] = []
        seen_pk: set[str] = set()
        for k in raw_pk[-MAX_PRIVATE_KEYS:]:
            if isinstance(k, str) and k and k not in seen_pk:
                seen_pk.add(k)
                pkeys.append(k)
        state["private_keys"] = pkeys

    raw_cnt = raw.get("counters")
    if isinstance(raw_cnt, dict):
        for k in state["counters"]:
            val = raw_cnt.get(k, 0)
            state["counters"][k] = max(0, int(val)) if not isinstance(val, bool) else 0

    return state


def _load_reflex_state_readonly(
    root: Path,
    *,
    store: Any = None,
    viewer: Any = None,
) -> tuple[dict[str, Any], bool, bool, bool]:
    """Read ``.cns-local/reflex_state.json`` (or legacy ``.eos-local/reflex_state.json``) via Storage SPI.

    Returns ``(state, exists, corrupt, mode_ok)``. Fails closed on ``Locked`` / ``Redacted``.
    """
    cs = _storage_spi()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    if not _is_posix_store(eff_store):
        caps = eff_store.capabilities()
        mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
        ref = cs.ObjRef(
            backend=caps.backend_id,
            mount=mount_id,
            logical_key=".cns-local/reflex_state.json",
        )
        try:
            raw_text = _spi_read_text(ref, repo_root=root, store=eff_store, viewer=viewer)
        except (cs.ArtifactNotFoundError, FileNotFoundError):
            return _default_state(), False, False, True
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            raise
        except (cs.StorageError, OSError):
            return _default_state(), True, True, False
        if not raw_text.strip():
            return _default_state(), True, True, True
        try:
            loaded = json.loads(raw_text)
            return _coerce_state(loaded), True, False, True
        except (ValueError, TypeError, ReflexStateError):
            return _default_state(), True, True, True

    try:
        state_path = _validated_local_file(root, REFLEX_STATE_REL_PATH, create_dir=False)
    except ReflexStateError:
        return _default_state(), True, True, False

    if not state_path.exists():
        return _default_state(), False, False, True

    if not state_path.is_file():
        return _default_state(), True, True, False

    mode_ok = True
    try:
        st = state_path.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return _default_state(), True, True, False
        st_mode = stat.S_IMODE(st.st_mode)
        mode_ok = (st_mode & 0o077) == 0
    except OSError:
        return _default_state(), True, True, False

    try:
        raw_text = _spi_read_text(state_path, repo_root=root, store=eff_store, viewer=viewer)
    except (cs.ArtifactNotFoundError, FileNotFoundError):
        return _default_state(), False, False, True
    except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
        raise
    except (cs.StorageError, OSError):
        return _default_state(), True, True, mode_ok

    try:
        if not raw_text.strip():
            return _default_state(), True, True, mode_ok
        loaded = json.loads(raw_text)
        return _coerce_state(loaded), True, False, mode_ok
    except (ValueError, TypeError, ReflexStateError):
        return _default_state(), True, True, mode_ok


def _save_reflex_state(
    root: Path,
    state: dict[str, Any],
    *,
    store: Any = None,
) -> Path | str:
    state["schema_version"] = REFLEX_SCHEMA_VERSION
    # Partitioned card_hops namespace is intentionally isolated from bounded event rings
    # so unrelated noise storms can NEVER evict active card hop counters.
    raw_card_hops = dict(state.get("card_hops") or {})
    clean_card_hops: dict[str, int] = {}
    for k, v in raw_card_hops.items():
        if isinstance(k, str) and k and not isinstance(v, bool):
            canon = canonical_card_hop_key("", k)
            if canon:
                clean_card_hops[canon] = max(clean_card_hops.get(canon, 0), max(0, int(v)))
    state["card_hops"] = clean_card_hops

    state["hop_counts"] = _trim_dict_fifo(dict(state.get("hop_counts") or {}), MAX_HOP_ENTRIES)
    state["last_fired_at"] = _trim_dict_fifo(dict(state.get("last_fired_at") or {}), MAX_COOLDOWN_ENTRIES)
    hist = list(state.get("dedup_history") or [])
    if len(hist) > MAX_DEDUP_HISTORY:
        hist = hist[-MAX_DEDUP_HISTORY:]
    state["dedup_history"] = hist
    wakes = [float(t) for t in (state.get("wake_timestamps") or []) if not isinstance(t, bool)]
    if len(wakes) > MAX_WAKE_TIMESTAMPS:
        wakes = wakes[-MAX_WAKE_TIMESTAMPS:]
    state["wake_timestamps"] = wakes
    pk = [str(k) for k in (state.get("private_keys") or []) if isinstance(k, str) and k]
    if len(pk) > MAX_PRIVATE_KEYS:
        pk = pk[-MAX_PRIVATE_KEYS:]
    state["private_keys"] = pk

    cs = _storage_spi()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    if not _is_posix_store(eff_store):
        caps = eff_store.capabilities()
        mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
        ref = cs.ObjRef(
            backend=caps.backend_id,
            mount=mount_id,
            logical_key=".cns-local/reflex_state.json",
        )
        _spi_write_json(ref, state, repo_root=root, store=eff_store, scope_id=cs.SCOPE_LOCAL_PRIVATE, mode=0o600)
        return ref.uri
    state_path = _validated_local_file(root, REFLEX_STATE_REL_PATH, create_dir=True)
    _spi_write_json(state_path, state, repo_root=root, store=store, scope_id=cs.SCOPE_LOCAL_PRIVATE, mode=0o600)
    return state_path


def reset_reflex_state(
    repo_root: Path | str,
    *,
    store: Any = None,
    viewer: Any = None,
    leases: Any = None,
) -> dict[str, Any]:
    """Atomically reset ``.cns-local/reflex_state.json`` (or legacy ``.eos-local/reflex_state.json``) to clean ``0o600`` state."""
    root = _resolve_repo_root(repo_root)
    eff_store = store if store is not None else _storage_spi().StoreRegistry.for_repo(root).get_provider()
    with _reflex_state_lock(root, leases=leases, store=eff_store):
        prev_state, existed, was_corrupt, _mode_ok = _load_reflex_state_readonly(root, store=eff_store, viewer=viewer)
        fresh = _default_state()
        now_ts = time.time()
        fresh["updated_at"] = now_ts
        fresh["updated_iso"] = _utc_iso(now_ts)
        _save_reflex_state(root, fresh, store=eff_store)
    return {
        "ok": True,
        "reset": True,
        "existed": existed,
        "was_corrupt": was_corrupt,
        "state_path": REFLEX_STATE_REL_PATH,
        "previous_counters": prev_state.get("counters", {}),
    }


def _is_kill_switch_active_on_disk(
    root: Path,
    *,
    store: Any = None,
    viewer: Any = None,
) -> bool:
    """Read ``.cns-local/kill_switch.json`` (or legacy ``.eos-local/kill_switch.json``) via Storage SPI; fail-closed."""
    cs = _storage_spi()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    if not _is_posix_store(eff_store):
        caps = eff_store.capabilities()
        mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
        for dir_name in (".cns-local", ".eos-local"):
            ref = cs.ObjRef(
                backend=caps.backend_id,
                mount=mount_id,
                logical_key=f"{dir_name}/kill_switch.json",
            )
            try:
                raw_text = _spi_read_text(ref, repo_root=root, store=eff_store, viewer=viewer)
                data = json.loads(raw_text)
            except (cs.ArtifactNotFoundError, FileNotFoundError):
                continue
            except Exception:  # noqa: BLE001 - fail closed on Locked/Redacted/corrupt
                return True
            if not isinstance(data, dict) or bool(data.get("active", False)):
                return True
        return False

    for dir_name in (".cns-local", ".eos-local"):
        local_dir = root / dir_name
        if local_dir.is_symlink():
            return True
        ks_path = local_dir / "kill_switch.json"
        if ks_path.is_symlink():
            return True
        if not ks_path.exists():
            continue
        if not ks_path.is_file():
            return True
        try:
            if not ks_path.resolve().is_relative_to(root):
                return True
            raw_text = _spi_read_text(ks_path, repo_root=root, store=eff_store, viewer=viewer)
            data = json.loads(raw_text)
        except Exception:  # noqa: BLE001 - fail closed on Locked/Redacted/corrupt
            return True
        if not isinstance(data, dict):
            return True
        if bool(data.get("active", False)):
            return True
    return False


def _is_board_paused_on_disk(root: Path) -> bool:
    """Read ``.eos-board/control.json`` lock-free; fail-closed on corruption."""
    try:
        bdir = cns_board.board_dir(root)
        ctrl_path = cns_board._control_path(bdir)
        ctrl = cns_board._load_control_readonly(ctrl_path)
        return bool(ctrl.get("paused", False))
    except Exception:  # noqa: BLE001
        return True


def _count_managed_autopilot_slots_on_disk(root: Path) -> int:
    """Count active Autopilot-managed slots from presence.json lock-free."""
    try:
        entries = cns_board.list_presence(root, include_inactive=False)
    except Exception:  # noqa: BLE001
        return 0
    count = 0
    for rec in entries:
        if isinstance(rec, dict) and bool(rec.get("managed_by_autopilot", False)):
            count += 1
    return count


def _is_event_private(
    event: dict[str, Any],
    *,
    root: Path,
    policy: dict[str, Any],
    private_epic_ids: set[str],
) -> bool:
    if bool(event.get("private", False)):
        return True
    if str(event.get("visibility") or "").strip().lower() == "private":
        return True
    epic_id = str(event.get("epic_id") or "").strip()
    if epic_id and epic_id in private_epic_ids:
        return True
    raw_ep_dir = event.get("epic_dir")
    if isinstance(raw_ep_dir, (str, Path)) and str(raw_ep_dir).strip():
        try:
            ep_p = Path(raw_ep_dir)
            if not ep_p.is_absolute():
                ep_p = root / ep_p
            if cns_privacy.is_epic_in_private_stream(root, ep_p):
                return True
        except Exception:  # noqa: BLE001
            return True
    raw_card_path = event.get("card_path")
    if isinstance(raw_card_path, (str, Path)) and str(raw_card_path).strip():
        try:
            cp = Path(raw_card_path)
            if not cp.is_absolute():
                cp = root / cp
            if cns_privacy._is_under_private_storage(cp, root, policy):
                return True
        except Exception:  # noqa: BLE001
            return True
    return cns_privacy.card_matches_private_policy(
        visibility=str(event.get("visibility") or "") or None,
        stream_id=str(event.get("stream") or "") or None,
        tags=event.get("tags") if isinstance(event.get("tags"), (list, tuple)) else None,
        card_meta=event,
        policy=policy,
        repo_root=root,
    )


def _parse_iso_timestamp(raw: Any) -> float | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


_KNOWN_VALID_TRUST_TIERS: frozenset[str] = TRUSTED_TIERS | frozenset({
    "untrusted_external",
    "unverified_peer",
})


def _has_untrusted_markup(meta: dict[str, Any], body_text: str = "") -> bool:
    if body_text and "<untrusted_" in body_text.lower():
        return True
    for k in ("_body", "body", "summary", "title", "scope", "message", "raw_message", "hold_reason"):
        v = meta.get(k)
        if isinstance(v, str) and "<untrusted_" in v.lower():
            return True
    return False


def _is_triage_or_intake_meta(meta: dict[str, Any], *, is_triage_inbox: bool = False) -> bool:
    cid = str(meta.get("id") or meta.get("card_id") or "").strip().upper()
    stage = str(meta.get("stage") or "").strip().upper()
    stream_kind = str(meta.get("kind") or meta.get("stream_kind") or "").strip().lower()
    stream_id = str(meta.get("stream_id") or meta.get("stream") or "").strip().lower()
    card_path = str(meta.get("_card_path") or meta.get("card_path") or "").replace("\\", "/").lower()
    return bool(
        is_triage_inbox
        or cid.startswith("INB-")
        or stage == "INB"
        or stream_kind == "triage_inbox"
        or stream_id == "inbox"
        or "/streams/inbox/" in card_path
        or "/inbox/_cns/" in card_path
        or "/inbox/_eos/" in card_path
        or meta.get("quarantine") is True
        or str(meta.get("event_type") or "").strip().lower() in ("inbox_new_drop", "email_intake_drop")
    )


def _resolve_card_trust_tier(
    meta: dict[str, Any],
    *,
    is_triage_inbox: bool = False,
    body_text: str = "",
) -> str:
    """Resolve card/event trust tier, failing closed to ``untrusted_external`` for intake drops.

    CRITICAL v1.8.0 fix: missing or unknown ``trust_tier`` on ANY ``INB-*``,
    ``triage_inbox``, ``source_channel``, or ``<untrusted_*>`` card MUST fail
    closed to ``"untrusted_external"``, NEVER ``"local_self"``.
    """
    raw = str(meta.get("trust_tier") or "").strip().lower()
    in_triage_or_inb = _is_triage_or_intake_meta(meta, is_triage_inbox=is_triage_inbox)
    has_source_channel = bool(str(meta.get("source_channel") or "").strip())
    has_untrusted = _has_untrusted_markup(meta, body_text=body_text)

    if in_triage_or_inb:
        if raw in ("untrusted_external", "unverified_peer"):
            return raw
        # Active INB-* / triage_inbox / quarantine:true drops ALWAYS fail closed to untrusted_external
        # unless explicitly promoted out of triage into a non-INB card with human_promoted=True.
        cid = str(meta.get("id") or meta.get("card_id") or "").strip().upper()
        if (
            raw in TRUSTED_TIERS
            and bool(meta.get("human_promoted", False))
            and not bool(is_triage_inbox)
            and not cid.startswith("INB-")
            and meta.get("quarantine") is not True
        ):
            return raw
        return "untrusted_external"

    if has_source_channel or has_untrusted:
        if not raw or raw not in _KNOWN_VALID_TRUST_TIERS:
            return "untrusted_external"
        return raw

    if not raw:
        return "local_self"
    if raw in _KNOWN_VALID_TRUST_TIERS:
        return raw
    return "untrusted_external"


def _should_skip_locked_scope(exc: BaseException, *, exclude_private: bool, viewer: Any) -> bool:
    """Return True if a locked/redacted error is out of ``viewer`` scope, excluded, or a scope conflict."""
    if exclude_private:
        return True
    if getattr(exc, "reason", None) == "scope_conflict":
        return True
    exc_scope = getattr(exc, "scope_id", None)
    return bool(exc_scope and viewer is not None and not viewer.can_see(exc_scope))


def _is_epic_triage_inbox(
    ep_dir: Path,
    inbox_ep_dir: Path | None,
    *,
    viewer: Any = None,
    repo_root: Path | None = None,
) -> bool:
    """Return True if ``ep_dir`` is the configured or declared ``triage_inbox`` epic."""
    try:
        ep_res = ep_dir.resolve()
    except OSError:
        return False
    if inbox_ep_dir is not None:
        try:
            if ep_res == inbox_ep_dir.resolve():
                return True
        except OSError:
            pass
    epic_md = cns_config.resolve_epic_meta_dir(ep_dir) / "EPIC.md"
    if epic_md.is_file() and not epic_md.is_symlink():
        cs = _storage_spi()
        try:
            fm = cns_triggers._split_front_matter(epic_md, viewer=viewer, repo_root=repo_root)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            return False
        if str(fm.get("kind") or "").strip().lower() == "triage_inbox":
            return True
    return False


def _evaluate_card_quarantine_for_coding_worker(
    meta: dict[str, Any],
    *,
    is_triage_inbox: bool,
    trust_tier: str,
) -> str:
    """Evaluate ``cns_intake.evaluate_inbox_quarantine_gate`` for a coding worker."""
    norm_tier = trust_tier if trust_tier in cns_intake.VALID_INTAKE_TRUST_TIERS else (
        "local_self" if trust_tier in TRUSTED_TIERS else "untrusted_external"
    )
    auto_dispatch = False if is_triage_inbox else bool(meta.get("auto_dispatch", True))
    if meta.get("quarantine") is True or str(meta.get("id") or meta.get("card_id") or "").strip().upper().startswith("INB-"):
        auto_dispatch = False
    return cns_intake.evaluate_inbox_quarantine_gate(
        is_triage_inbox=bool(is_triage_inbox),
        auto_dispatch=auto_dispatch,
        trust_tier=norm_tier,
        human_promoted=bool(meta.get("human_promoted", False)),
        actor="coding_worker",
    )


def _tokenize_title_for_dedup(text: str) -> set[str]:
    return {tok for tok in re.findall(r"[a-z0-9]{3,}", str(text or "").lower()) if tok not in {"the", "and", "for", "with", "from"}}


def _suggest_stream_for_drop(
    *,
    explicit_suggested: str | None,
    title: str,
    tags: list[str],
    configured_streams: list[dict[str, Any]],
) -> str:
    """Deterministic $0 stream suggestion for a quarantined ``INB-*`` drop."""
    if explicit_suggested and str(explicit_suggested).strip():
        clean = re.sub(r"[^a-z0-9._-]", "", str(explicit_suggested).strip().lower())
        if clean and clean != "inbox":
            return clean

    stream_ids = {
        str(s.get("id") or "").strip().lower(): s
        for s in configured_streams
        if isinstance(s, dict) and s.get("id")
    }
    cats = {
        str(s.get("category") or "").strip().lower(): str(s.get("id") or "").strip().lower()
        for s in configured_streams
        if isinstance(s, dict) and s.get("category") and s.get("id")
    }

    haystack = " ".join([str(title or ""), *(str(t) for t in tags)]).lower()
    if any(kw in haystack for kw in ("competitor", "benchmark", "rival", "market", "pricing", "competing")):
        if "competitors" in stream_ids:
            return "competitors"
        if "competitors" in cats:
            return cats["competitors"]
        if "watchlist" in stream_ids:
            return "watchlist"
    if any(kw in haystack for kw in ("watchlist", "rfc", "standard", "protocol", "tool", "library", "framework", "cve", "advisory", "release")):
        if "watchlist" in stream_ids:
            return "watchlist"
        if "watchlist" in cats:
            return cats["watchlist"]
    if any(kw in haystack for kw in ("investor", "partner", "crm", "outreach", "intro", "customer")):
        if "crm" in stream_ids:
            return "crm"
    if any(kw in haystack for kw in ("idea", "proposal", "experiment", "feature", "brainstorm")):
        if "ideas" in stream_ids:
            return "ideas"
    if any(kw in haystack for kw in ("bug", "crash", "error", "incident", "security", "regression", "fix")):
        if "epics" in stream_ids:
            return "epics"
        return "epics"
    if "ideas" in stream_ids:
        return "ideas"
    return "watchlist" if "watchlist" in stream_ids else ""


def _compute_dedup_hints_for_drop(
    title: str,
    existing_titles: list[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Deterministic $0 Jaccard/substring dedup hints against existing repo items."""
    clean_title = str(title or "").strip().lower()
    if not clean_title:
        return []
    q_tokens = _tokenize_title_for_dedup(clean_title)
    hints: list[dict[str, Any]] = []
    for uid, ex_title in existing_titles:
        ex_low = str(ex_title or "").strip().lower()
        if not ex_low:
            continue
        if clean_title == ex_low:
            sim = 1.0
        else:
            e_tokens = _tokenize_title_for_dedup(ex_low)
            if not q_tokens or not e_tokens:
                continue
            union = q_tokens | e_tokens
            inter = q_tokens & e_tokens
            sim = len(inter) / len(union) if union else 0.0
        if sim >= 0.45:
            hints.append({
                "uid": uid,
                "title": ex_title,
                "similarity": round(sim, 3),
            })
    hints.sort(key=lambda h: (-float(h["similarity"]), str(h["uid"])))
    return hints[:3]


def _is_non_code_allowlisted_intel_stream(stream_rec: dict[str, Any] | None) -> bool:
    """True ONLY when target stream is a non-code, ``auto_dispatch: false`` Competitors/Watchlist ledger."""
    if not isinstance(stream_rec, dict):
        return False
    sid = str(stream_rec.get("id") or "").strip().lower()
    cat = str(stream_rec.get("category") or "").strip().lower()
    kind = str(stream_rec.get("kind") or "").strip().lower()
    if sid == "inbox" or kind == "triage_inbox":
        return False
    if sid not in ALLOWLISTED_INTEL_STREAMS and cat not in ALLOWLISTED_INTEL_STREAMS:
        return False
    if stream_rec.get("auto_dispatch") is not False:
        return False
    if kind in ("epics_dir", "epics_list"):
        return False
    return True


def _sender_matches_allowlist(sender: str, allowlist: list[str]) -> bool:
    if not sender or not allowlist:
        return False
    return cns_intake._sender_is_allowlisted(sender, allowlist)


def compute_inbox_drop_suggestion(
    ev: dict[str, Any],
    *,
    configured_streams: list[dict[str, Any]],
    existing_titles: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Compute suggest-only $0 triage hint (`suggested_stream:` + dedup hints) without mutating streams."""
    card_id = str(ev.get("card_id") or ev.get("id") or "").strip()
    title = str(ev.get("title") or ev.get("summary") or card_id).strip()
    raw_tags = ev.get("tags")
    tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else []
    suggested = _suggest_stream_for_drop(
        explicit_suggested=ev.get("suggested_stream"),
        title=title,
        tags=tags,
        configured_streams=configured_streams,
    )
    dedup_hints = _compute_dedup_hints_for_drop(title, existing_titles or [])
    quarantine_decision = cns_intake.evaluate_inbox_quarantine_gate(
        is_triage_inbox=True,
        auto_dispatch=False,
        trust_tier="untrusted_external",
        human_promoted=False,
        actor="coding_worker",
    )
    return {
        "card_id": card_id,
        "epic_id": str(ev.get("epic_id") or "").strip(),
        "suggested_stream": suggested,
        "suggested_stream_tag": f"suggested_stream:{suggested}" if suggested else "",
        "dedup_hints": dedup_hints,
        "quarantine_decision": quarantine_decision,
        "action_taken": "suggest_only",
        "auto_routed": False,
        "mutated_streams": False,
        "source_channel": str(ev.get("source_channel") or "").strip(),
        "sender": str(ev.get("sender") or "").strip(),
        "private": bool(ev.get("private", True)),
    }


def _narrow_scope_monotonic(base_scope: str, extra_scope: str | None) -> str:
    try:
        import cns_storage as _cs_ns
        import cns_storage_git as _cs_git_ns
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs_ns  # type: ignore[no-redef]
        from . import cns_storage_git as _cs_git_ns  # type: ignore[no-redef]

    b = str(base_scope or "public").strip() or "public"
    b_low = b if b == _cs_git_ns._SCOPE_CONFLICT else b.lower()
    if b_low == _cs_git_ns._SCOPE_CONFLICT or not _cs_ns.is_valid_scope_id(b_low):
        return _cs_git_ns._SCOPE_CONFLICT
    e = str(extra_scope or "").strip()
    if not e:
        return b_low
    e_low = e if e == _cs_git_ns._SCOPE_CONFLICT else e.lower()
    if e_low == _cs_git_ns._SCOPE_CONFLICT or not _cs_ns.is_valid_scope_id(e_low):
        return _cs_git_ns._SCOPE_CONFLICT
    return _cs_git_ns._clamp_boundary_scope(b_low, e_low)


def _narrow_visibility_scope(
    eff_scope: str,
    vis_low: str,
    *,
    allow_tracked: bool = False,
) -> str:
    """Fold a lowercased visibility token monotonically, rejecting invalid namespaced scopes."""
    if not vis_low or vis_low == "public":
        return eff_scope
    if vis_low == "repo_private" or (allow_tracked and vis_low == "tracked"):
        return _narrow_scope_monotonic(eff_scope, "repo_private")
    if vis_low.startswith(("mount:", "tenant:", "stream:")) or cns_privacy._is_isolated_visibility(vis_low):
        return _narrow_scope_monotonic(eff_scope, vis_low)
    try:
        import cns_storage_git as _cs_git_ns
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_git as _cs_git_ns  # type: ignore[no-redef]
    if vis_low == _cs_git_ns._SCOPE_CONFLICT:
        return _cs_git_ns._SCOPE_CONFLICT
    return _narrow_scope_monotonic(eff_scope, "local_private")


def _load_sidecar_scope_map_readonly(root: Path) -> tuple[bool, dict[str, str]]:
    """Read and monotonically merge ``.cns-local`` and legacy ``.eos-local`` ``storage_scopes_default.json``.

    Returns ``(ok, scopes)``. When both files are absent returns ``(True, {})``.
    When either directory or sidecar file is a symlink, non-directory/non-regular,
    corrupt, or unreadable returns ``(False, {})`` so callers fail closed.
    """
    has_any = False
    for dir_name in (".cns-local", ".eos-local"):
        d_path = root / dir_name
        try:
            st_d = os.lstat(str(d_path))
        except FileNotFoundError:
            continue
        except OSError:
            return False, {}
        if stat.S_ISLNK(st_d.st_mode) or not stat.S_ISDIR(st_d.st_mode):
            return False, {}
        sc_p = d_path / "storage_scopes_default.json"
        try:
            st_f = os.lstat(str(sc_p))
        except FileNotFoundError:
            continue
        except OSError:
            return False, {}
        if stat.S_ISLNK(st_f.st_mode) or not stat.S_ISREG(st_f.st_mode):
            return False, {}
        has_any = True
    if not has_any:
        return True, {}
    try:
        import cns_storage_git as _cs_git_sc

        _sc_store = _cs_git_sc.GitPlainStore(root)
        with _sc_store._lock:
            raw_map = dict(_sc_store._load_scope_map_locked())
    except Exception:  # noqa: BLE001 — fail closed on corrupt/symlink sidecar
        return False, {}
    merged: dict[str, str] = {}
    for k, v in raw_map.items():
        if not isinstance(k, str) or not k.strip():
            return False, {}
        val = str(v or "").strip()
        if not val:
            return False, {}
        norm_k = k.replace("\\", "/").strip("/")
        if norm_k:
            prev = merged.get(norm_k)
            merged[norm_k] = _narrow_scope_monotonic(prev, val) if prev else val
    return True, merged


def _sidecar_scope_for_rel(sidecar_scopes: dict[str, str], rel_posix: str) -> str | None:
    if not sidecar_scopes:
        return None
    norm = rel_posix.replace("\\", "/").strip("/")
    hit = sidecar_scopes.get(norm)
    alt: str | None = None
    if "/_cns/" in norm:
        alt = sidecar_scopes.get(norm.replace("/_cns/", "/_eos/", 1))
    elif "/_eos/" in norm:
        alt = sidecar_scopes.get(norm.replace("/_eos/", "/_cns/", 1))
    if hit and alt:
        return _narrow_scope_monotonic(hit, alt)
    return hit or alt


def _epic_sidecar_scope(
    root: Path,
    ep_dir: Path,
    ep_rel: str,
    sidecar_scopes: dict[str, str],
) -> str | None:
    """Monotonically narrow epic-level sidecar scope across bare ``<ep_rel>`` and ``EPIC.md`` variants."""
    if not sidecar_scopes:
        return None
    rel_cands: list[str] = []
    seen: set[str] = set()

    def _add(raw_rel: str) -> None:
        norm = raw_rel.replace("\\", "/").strip("/")
        if norm and norm not in seen:
            seen.add(norm)
            rel_cands.append(norm)

    _add(ep_rel)
    _add(f"{ep_rel}/_cns/EPIC.md")
    _add(f"{ep_rel}/_eos/EPIC.md")
    _add(f"{ep_rel}/EPIC.md")
    try:
        meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
        md_res = (meta_dir / "EPIC.md").resolve()
        if md_res.is_relative_to(root):
            _add(md_res.relative_to(root).as_posix())
    except OSError:
        return "local_private"

    eff: str | None = None
    for cand_rel in rel_cands:
        try:
            sc_val = _sidecar_scope_for_rel(sidecar_scopes, cand_rel)
        except Exception:  # noqa: BLE001 — fail closed on invalid sidecar scope token
            return "local_private"
        if sc_val:
            eff = _narrow_scope_monotonic(eff, sc_val) if eff is not None else _narrow_scope_monotonic("public", sc_val)
    return eff


def _is_truthy_priv(val: Any) -> bool:
    if val is True:
        return True
    if isinstance(val, str):
        return val.strip().lower() in ("true", "yes", "1")
    return False


def _owning_stream_scope_for_epic(
    root: Path,
    ep_dir: Path,
    configured_streams: list[dict[str, Any]] | None = None,
) -> tuple[bool, bool, str | None]:
    """Return ``(ok, stream_is_lp, stream_scope_floor)`` for the stream owning ``ep_dir``."""
    cs = _storage_spi()
    try:
        eff_streams = (
            configured_streams
            if configured_streams is not None
            else cns_privacy._load_all_configured_streams(root)
        )
        owning_st = cns_privacy._resolve_stream_for_epic(ep_dir, root, eff_streams)
    except Exception:  # noqa: BLE001 — fail closed on unreadable/invalid stream config
        return False, True, cs.SCOPE_LOCAL_PRIVATE
    if not isinstance(owning_st, dict):
        return True, False, None
    st_vis_raw = owning_st.get("_normalized_visibility")
    if st_vis_raw is None:
        st_vis_raw = owning_st.get("visibility")
    st_vis = "private" if st_vis_raw is True else str(st_vis_raw or "").strip().lower()
    st_is_lp = (
        _is_truthy_priv(owning_st.get("private"))
        or _is_truthy_priv(owning_st.get("is_private"))
        or _is_truthy_priv(owning_st.get("local_private"))
        or st_vis in ("private", "local_private")
    )
    st_scope_raw = str(owning_st.get("scope_id") or "").strip()
    eff_sc = cs.SCOPE_PUBLIC
    try:
        if st_vis:
            eff_sc = _narrow_visibility_scope(eff_sc, st_vis, allow_tracked=True)
        if st_scope_raw and st_scope_raw.lower() != "public":
            eff_sc = _narrow_scope_monotonic(eff_sc, st_scope_raw)
        if st_is_lp:
            eff_sc = _narrow_scope_monotonic(eff_sc, cs.SCOPE_LOCAL_PRIVATE)
    except Exception:  # noqa: BLE001 — fail closed on invalid stream scope/visibility token
        return False, True, cs.SCOPE_LOCAL_PRIVATE
    return True, st_is_lp, (eff_sc if eff_sc != cs.SCOPE_PUBLIC else None)


def _card_rel_and_effective_scope(
    root: Path,
    meta: dict[str, Any],
    ep_eff_sc: str,
    sidecar_scopes: dict[str, str],
    *,
    policy: dict[str, Any] | None = None,
    ep_dir: Path | None = None,
    mount_scope_roots: list[tuple[Path, str]] | None = None,
) -> tuple[bool, str, str]:
    """Return ``(ok, rel_card_path, card_eff_scope)`` with fail-closed monotonic narrowing.

    Returns ``ok=False`` when ``_card_path`` is a symlink or escapes ``root``.
    Applies deferred policy-only narrowing (``force_private_tags`` / ``card_matches_private_policy``)
    only AFTER explicit, epic, stream, mount, and sidecar boundary clamping.
    """
    cs = _storage_spi()
    card_path_obj = meta.get("_card_path")
    rel_card_path = ""
    cp_res: Path | None = None
    if card_path_obj:
        raw_p = str(card_path_obj)
        if isinstance(card_path_obj, Path) or "://" not in raw_p:
            cp = Path(card_path_obj)
            if not cp.is_absolute():
                cp = root / cp
            try:
                if cp.is_symlink():
                    return False, "", cs.SCOPE_LOCAL_PRIVATE
                cp_res = cp.resolve()
                if not cp_res.is_relative_to(root):
                    return False, "", cs.SCOPE_LOCAL_PRIVATE
                rel_card_path = cp_res.relative_to(root).as_posix()
            except OSError:
                return False, "", cs.SCOPE_LOCAL_PRIVATE
        else:
            rel_card_path = raw_p

    try:
        card_eff_sc = _narrow_scope_monotonic(cs.SCOPE_PUBLIC, ep_eff_sc or cs.SCOPE_PUBLIC)
        if mount_scope_roots and cp_res is not None:
            root_res = root.resolve()
            for mr, m_scope in mount_scope_roots:
                if _mount_root_applies(root_res, cp_res, mr):
                    card_eff_sc = _narrow_scope_monotonic(card_eff_sc, m_scope)
        raw_card_sc = str(meta.get("scope_id") or "").strip()
        if raw_card_sc:
            card_eff_sc = _narrow_scope_monotonic(card_eff_sc, raw_card_sc)
        if rel_card_path:
            c_sc_val = _sidecar_scope_for_rel(sidecar_scopes, rel_card_path)
            if c_sc_val is not None:
                card_eff_sc = _narrow_scope_monotonic(card_eff_sc, c_sc_val)
        raw_card_vis = meta.get("visibility")
        card_vis_fm = "private" if raw_card_vis is True else str(raw_card_vis or "").strip().lower()
        if card_vis_fm:
            card_eff_sc = _narrow_visibility_scope(card_eff_sc, card_vis_fm)
        if (
            _is_truthy_priv(meta.get("private"))
            or _is_truthy_priv(meta.get("is_private"))
            or _is_truthy_priv(meta.get("local_private"))
            or card_vis_fm in ("private", "local_private", "internal")
            or str(meta.get("stream") or "").strip().lower() == "private"
        ):
            card_eff_sc = _narrow_scope_monotonic(card_eff_sc, cs.SCOPE_LOCAL_PRIVATE)
        if card_eff_sc in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
            if cns_privacy.card_has_local_private_policy(
                meta, root, epic_root=ep_dir, policy=policy
            ):
                card_eff_sc = cs.SCOPE_LOCAL_PRIVATE
            elif card_eff_sc == cs.SCOPE_PUBLIC and cns_privacy.card_matches_private_policy(
                card_meta=meta, policy=policy, repo_root=root
            ):
                card_eff_sc = cs.SCOPE_REPO_PRIVATE
    except Exception:  # noqa: BLE001 — fail closed on invalid scope tokens
        return True, rel_card_path, cs.SCOPE_LOCAL_PRIVATE
    return True, rel_card_path, card_eff_sc


def _load_mount_scope_roots(root: Path) -> tuple[bool, list[tuple[Path, str]]]:
    """Return ``(ok, [(resolved_mount_root, default_scope), ...])`` for non-public configured mounts."""
    cs = _storage_spi()
    try:
        cfg_doc = cns_config.load_repo_config(repo_root=root)
    except Exception:  # noqa: BLE001 — fail closed on unreadable/corrupt repo config
        return False, []
    if not isinstance(cfg_doc, dict):
        return True, []
    out: list[tuple[Path, str]] = []
    storage_cfg = cfg_doc.get("storage")
    if isinstance(storage_cfg, dict):
        raw_def_sc = str(storage_cfg.get("default_scope") or "").strip()
        if raw_def_sc:
            try:
                norm_def_sc = cs.validate_scope_id(raw_def_sc)
            except Exception:  # noqa: BLE001
                return False, []
            if norm_def_sc != cs.SCOPE_PUBLIC:
                out.append((root, norm_def_sc))
    try:
        mounts_cfg = cns_config.load_storage_mounts_config(cfg_doc, repo_root=root)
    except Exception:  # noqa: BLE001 — fail closed on invalid storage.mounts config
        return False, []
    for mspec in mounts_cfg.values():
        if not isinstance(mspec, dict):
            continue
        raw_ms = str(mspec.get("default_scope") or "").strip()
        if not raw_ms:
            continue
        try:
            norm_ms = cs.validate_scope_id(raw_ms)
        except Exception:  # noqa: BLE001
            return False, []
        if norm_ms == cs.SCOPE_PUBLIC:
            continue
        raw_p = mspec.get("path") or mspec.get("root")
        if not isinstance(raw_p, str) or not raw_p.strip():
            continue
        mp = Path(raw_p.strip()).expanduser()
        if not mp.is_absolute():
            mp = root / mp
        try:
            out.append((mp.resolve(), norm_ms))
        except OSError:
            return False, []
    return True, out


def _mount_root_applies(root_res: Path, target_res: Path, mr: Path) -> bool:
    """Return True when a configured mount floor ``mr`` applies to ``target_res``.

    Mirrors ``GitPlainStore._default_scope_for_rel``: root ``storage.default_scope``
    (``mr == root_res``) does not override ``_LOCAL_PRIVATE_PREFIXES``.
    """
    if target_res != mr and not target_res.is_relative_to(mr):
        return False
    if mr == root_res and target_res.is_relative_to(root_res):
        import cns_storage_git as _cs_git_mr  # noqa: PLC0415

        rel_posix = target_res.relative_to(root_res).as_posix()
        if _cs_git_mr._is_local_private_rel(rel_posix):
            return False
    return True


def _compute_epic_effective_scope(
    root: Path,
    ep_dir: Path,
    ep_res: Path,
    ep_sc_val: str | None,
    *,
    is_priv_ep: bool,
    is_policy_triage_ep: bool = False,
    eff_viewer: Any,
    mount_scope_roots: list[tuple[Path, str]],
    configured_streams: list[dict[str, Any]] | None = None,
    policy: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Return ``(ok, ep_eff_scope)`` narrowing EPIC.md frontmatter, stream, mount default_scope, privacy, and sidecar.

    Returns ``(False, SCOPE_LOCAL_PRIVATE)`` when ``EPIC.md`` is a symlink,
    non-regular file, or has invalid scope metadata; returns
    ``(True, _SCOPE_CONFLICT)`` on ``scope_conflict`` locked/redacted reads
    and narrows with ``exc.scope_id`` on other locked/redacted reads.
    """
    cs = _storage_spi()
    ep_eff_sc = cs.SCOPE_PUBLIC
    root_res = root.resolve()
    for mr, m_scope in mount_scope_roots:
        try:
            if _mount_root_applies(root_res, ep_res, mr):
                ep_eff_sc = _narrow_scope_monotonic(ep_eff_sc, m_scope)
        except Exception:  # noqa: BLE001 — fail closed on invalid mount scope token
            return False, cs.SCOPE_LOCAL_PRIVATE
    st_ok, st_is_lp, st_scope_floor = _owning_stream_scope_for_epic(
        root, ep_dir, configured_streams=configured_streams
    )
    if not st_ok:
        return False, cs.SCOPE_LOCAL_PRIVATE
    if st_scope_floor:
        try:
            ep_eff_sc = _narrow_scope_monotonic(ep_eff_sc, st_scope_floor)
        except Exception:  # noqa: BLE001 — fail closed on invalid stream scope token
            return False, cs.SCOPE_LOCAL_PRIVATE
    if ep_sc_val is not None:
        try:
            ep_eff_sc = _narrow_scope_monotonic(ep_eff_sc, ep_sc_val)
        except Exception:  # noqa: BLE001
            return False, cs.SCOPE_LOCAL_PRIVATE
    try:
        meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
    except OSError:
        return False, cs.SCOPE_LOCAL_PRIVATE
    ep_md_path = meta_dir / "EPIC.md"
    ep_fm: dict[str, Any] | None = None
    try:
        st_md = os.lstat(str(ep_md_path))
    except FileNotFoundError:
        st_md = None
    except OSError:
        return False, cs.SCOPE_LOCAL_PRIVATE
    if st_md is not None:
        if stat.S_ISLNK(st_md.st_mode) or not stat.S_ISREG(st_md.st_mode):
            return False, cs.SCOPE_LOCAL_PRIVATE
        try:
            ep_fm = cns_triggers._split_front_matter(ep_md_path, viewer=eff_viewer, repo_root=root)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError) as exc:
            if getattr(exc, "reason", None) == "scope_conflict":
                import cns_storage_git as _cs_git_ep  # noqa: PLC0415

                return True, _cs_git_ep._SCOPE_CONFLICT
            exc_sc = str(getattr(exc, "scope_id", "") or "").strip()
            if not exc_sc:
                return False, cs.SCOPE_LOCAL_PRIVATE
            try:
                ep_eff_sc = _narrow_scope_monotonic(ep_eff_sc, exc_sc)
            except Exception:  # noqa: BLE001 — fail closed on invalid exception scope token
                return False, cs.SCOPE_LOCAL_PRIVATE
    if isinstance(ep_fm, dict):
        try:
            ep_fm_scope = str(ep_fm.get("scope_id") or "").strip()
            raw_ep_vis = ep_fm.get("visibility")
            ep_vis_fm = "private" if raw_ep_vis is True else str(raw_ep_vis or "").strip().lower()
            ep_fm_is_lp = (
                _is_truthy_priv(ep_fm.get("private"))
                or _is_truthy_priv(ep_fm.get("is_private"))
                or _is_truthy_priv(ep_fm.get("local_private"))
                or ep_vis_fm in ("private", "local_private", "internal")
            )
            if ep_fm_scope:
                ep_eff_sc = _narrow_scope_monotonic(ep_eff_sc, ep_fm_scope)
            if ep_vis_fm:
                ep_eff_sc = _narrow_visibility_scope(ep_eff_sc, ep_vis_fm)
            if ep_fm_is_lp:
                ep_eff_sc = _narrow_scope_monotonic(ep_eff_sc, cs.SCOPE_LOCAL_PRIVATE)
        except Exception:  # noqa: BLE001 — fail closed on invalid frontmatter scope token
            return False, cs.SCOPE_LOCAL_PRIVATE
    if is_priv_ep or st_is_lp:
        ep_eff_sc = _narrow_scope_monotonic(ep_eff_sc, cs.SCOPE_LOCAL_PRIVATE)
    elif is_policy_triage_ep and ep_eff_sc in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
        ep_eff_sc = cs.SCOPE_LOCAL_PRIVATE
    elif isinstance(ep_fm, dict) and ep_eff_sc in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
        try:
            if cns_privacy.card_has_local_private_policy(
                ep_fm, root, epic_root=ep_dir, policy=policy
            ):
                ep_eff_sc = cs.SCOPE_LOCAL_PRIVATE
            elif ep_eff_sc == cs.SCOPE_PUBLIC and cns_privacy.card_matches_private_policy(
                card_meta=ep_fm, policy=policy, repo_root=root
            ):
                ep_eff_sc = cs.SCOPE_REPO_PRIVATE
        except Exception:  # noqa: BLE001 — fail closed on policy check error
            return False, cs.SCOPE_LOCAL_PRIVATE
    return True, ep_eff_sc


def _parse_sidecar_scope_key(
    sidecar_key: str,
    *,
    known_epic_rels: set[str] | None = None,
) -> tuple[str, str, str] | None:
    """Classify a normalized sidecar key as ``('epic', ep_name, ep_rel)`` or ``('card', ep_name, card_id)``."""
    norm = str(sidecar_key or "").replace("\\", "/").strip("/")
    if not norm:
        return None
    parts = norm.split("/")
    if len(parts) >= 3 and parts[-2] in ("_cns", "_eos") and parts[-1] == "EPIC.md":
        ep_tok = parts[-3].strip()
        ep_rel = "/".join(parts[:-2]).strip("/")
        if ep_tok:
            return ("epic", ep_tok, ep_rel)
        return None
    if len(parts) >= 2 and parts[-1] == "EPIC.md":
        ep_tok = parts[-2].strip()
        ep_rel = "/".join(parts[:-1]).strip("/")
        if ep_tok and ep_tok not in ("_cns", "_eos"):
            return ("epic", ep_tok, ep_rel)
        return None
    if len(parts) >= 4 and parts[-3] in ("_cns", "_eos") and parts[-2] == "work" and parts[-1].endswith(".md"):
        ep_tok = parts[-4].strip()
        cid_tok = parts[-1][:-3].strip()
        if ep_tok and cid_tok:
            return ("card", ep_tok, cid_tok)
        return None
    if (
        len(parts) >= 2
        and "_cns" not in parts
        and "_eos" not in parts
        and "." not in parts[-1]
        and (parts[-1].startswith("EPIC_") or (known_epic_rels is not None and norm in known_epic_rels))
    ):
        ep_tok = parts[-1].strip()
        if ep_tok:
            return ("epic", ep_tok, norm)
    return None


def _collect_repo_events(
    root: Path,
    *,
    epic_dir: Path | str | None,
    exclude_private: bool,
    budget_band: str,
    stale_claim_seconds: int,
    now_ts: float,
    policy: dict[str, Any],
    configured_streams: list[dict[str, Any]],
    viewer: Any = None,
    out_of_scope_epic_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], set[str]]:
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.from_exclude_private(bool(exclude_private))
    events: list[dict[str, Any]] = []
    private_epic_ids: set[str] = set()
    local_oos_epics: set[str] = set(out_of_scope_epic_ids or ())
    out_of_scope_card_uids: set[str] = set()
    visible_epic_dirs: dict[str, Path] = {}
    visible_card_uids: set[str] = set()
    visible_card_ids: set[str] = set()

    epic_filter_str: str | None = None
    explicit_ep_res: Path | None = None
    if epic_dir is not None:
        cand = Path(epic_dir)
        if not cand.is_absolute():
            cand = root / cand
        if cand.is_symlink():
            raise ReflexError(f"Refusing symlinked epic_dir: {cand}")
        explicit_ep_res = cand.expanduser().resolve()
        if not explicit_ep_res.is_relative_to(root):
            raise ReflexError(f"epic_dir escapes repo root: {explicit_ep_res}")
        if explicit_ep_res.name in ("_cns", "_eos"):
            explicit_ep_res = explicit_ep_res.parent
        try:
            epic_filter_str = explicit_ep_res.relative_to(root).as_posix()
        except ValueError:
            epic_filter_str = explicit_ep_res.name

    all_epic_dirs = list(
        cns_triggers._discover_epic_dirs(
            root,
            configured_streams,
            policy,
            epic_filter=epic_filter_str,
        )
    )
    try:
        inbox_ep_dir: Path | None = cns_intake.resolve_triage_inbox_epic_dir(root)
    except Exception:
        inbox_ep_dir = None

    if inbox_ep_dir is not None and (cns_config.resolve_epic_meta_dir(inbox_ep_dir) / "EPIC.md").is_file() and not inbox_ep_dir.is_symlink():
        inbox_res = inbox_ep_dir.resolve()
        known_res = {p.resolve() for p in all_epic_dirs}
        matches_filter = True
        if explicit_ep_res is not None:
            matches_filter = inbox_res == explicit_ep_res
        elif epic_filter_str:
            try:
                rel_inb = inbox_res.relative_to(root).as_posix()
            except ValueError:
                rel_inb = inbox_res.name
            matches_filter = epic_filter_str in (rel_inb, inbox_res.name)
        if matches_filter and inbox_res not in known_res:
            all_epic_dirs.append(inbox_ep_dir)

    sc_ok, sidecar_scopes = _load_sidecar_scope_map_readonly(root)
    if not sc_ok:
        for _ep_d in all_epic_dirs:
            private_epic_ids.add(_ep_d.name)
            local_oos_epics.add(_ep_d.name)
            if out_of_scope_epic_ids is not None:
                out_of_scope_epic_ids.add(_ep_d.name)
        return [], private_epic_ids
    mnt_ok, mount_scope_roots = _load_mount_scope_roots(root)
    if not mnt_ok:
        for _ep_d in all_epic_dirs:
            private_epic_ids.add(_ep_d.name)
            local_oos_epics.add(_ep_d.name)
            if out_of_scope_epic_ids is not None:
                out_of_scope_epic_ids.add(_ep_d.name)
        return [], private_epic_ids

    known_epic_rels: set[str] = set()
    for _ep_d in all_epic_dirs:
        try:
            _ep_res = _ep_d.resolve()
            if _ep_res.is_relative_to(root):
                known_epic_rels.add(_ep_res.relative_to(root).as_posix())
        except OSError:
            continue

    def _record_oos_epic_card_stems(ep_d: Path, ep_names: tuple[str, ...]) -> None:
        try:
            wdir = cns_config.resolve_epic_meta_dir(ep_d) / "work"
            if wdir.is_symlink() or not wdir.is_dir():
                return
            for cf in sorted(wdir.glob("*.md")):
                if cf.is_symlink() or not cf.is_file():
                    continue
                cid_s = cf.stem.strip()
                if not cid_s:
                    continue
                oos_ep_card_ids.add(cid_s)
                for en in ep_names:
                    if en:
                        out_of_scope_card_uids.add(f"{en}/{cid_s}")
        except OSError:
            return

    oos_ep_card_ids: set[str] = set()
    visible_epic_scopes: dict[str, str] = {}
    visible_epics: list[tuple[Path, str, list[dict[str, Any]], bool, str, dict[int, tuple[bool, str, str, bool]]]] = []
    existing_non_inbox_titles: list[tuple[str, str]] = []
    for ep_dir in all_epic_dirs:
        try:
            ep_res = ep_dir.resolve()
        except OSError:
            private_epic_ids.add(ep_dir.name)
            local_oos_epics.add(ep_dir.name)
            if out_of_scope_epic_ids is not None:
                out_of_scope_epic_ids.add(ep_dir.name)
            continue
        try:
            ep_rel = ep_res.relative_to(root).as_posix()
        except ValueError:
            ep_rel = ep_dir.name
        ep_sc_val = _epic_sidecar_scope(root, ep_dir, ep_rel, sidecar_scopes)
        if ep_sc_val is not None:
            if not eff_viewer.can_see(ep_sc_val):
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                local_oos_epics.add(ep_dir.name)
                local_oos_epics.add(ep_rel)
                if out_of_scope_epic_ids is not None:
                    out_of_scope_epic_ids.add(ep_dir.name)
                    out_of_scope_epic_ids.add(ep_rel)
                _record_oos_epic_card_stems(ep_dir, (ep_dir.name, ep_rel))
                continue
            if exclude_private and ep_sc_val != cs.SCOPE_PUBLIC:
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                _record_oos_epic_card_stems(ep_dir, (ep_dir.name, ep_rel))
                continue
        try:
            eid = cns_triggers._epic_id_for_dir(ep_dir, viewer=eff_viewer, repo_root=root)
            ep_is_triage = _is_epic_triage_inbox(ep_dir, inbox_ep_dir, viewer=eff_viewer, repo_root=root)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError) as exc:
            if _should_skip_locked_scope(exc, exclude_private=exclude_private, viewer=eff_viewer):
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                local_oos_epics.add(ep_dir.name)
                local_oos_epics.add(ep_rel)
                if out_of_scope_epic_ids is not None:
                    out_of_scope_epic_ids.add(ep_dir.name)
                    out_of_scope_epic_ids.add(ep_rel)
                _record_oos_epic_card_stems(ep_dir, (ep_dir.name, ep_rel))
                continue
            raise
        ep_in_priv_stream = cns_privacy.is_epic_in_private_stream(
            root, ep_dir, configured_streams=configured_streams
        )
        is_priv_ep = ep_is_triage or ep_in_priv_stream
        try:
            ep_sc_ok, ep_eff_sc = _compute_epic_effective_scope(
                root,
                ep_dir,
                ep_res,
                ep_sc_val,
                is_priv_ep=ep_in_priv_stream,
                is_policy_triage_ep=ep_is_triage,
                eff_viewer=eff_viewer,
                mount_scope_roots=mount_scope_roots,
                configured_streams=configured_streams,
                policy=policy,
            )
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError, cs.PathEscapeError) as exc:
            if isinstance(exc, cs.PathEscapeError) or _should_skip_locked_scope(
                exc, exclude_private=exclude_private, viewer=eff_viewer
            ):
                private_epic_ids.add(eid)
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                local_oos_epics.add(eid)
                local_oos_epics.add(ep_dir.name)
                local_oos_epics.add(ep_rel)
                if out_of_scope_epic_ids is not None:
                    out_of_scope_epic_ids.add(eid)
                    out_of_scope_epic_ids.add(ep_dir.name)
                    out_of_scope_epic_ids.add(ep_rel)
                _record_oos_epic_card_stems(ep_dir, (eid, ep_dir.name, ep_rel))
                continue
            raise
        if not ep_sc_ok:
            private_epic_ids.add(eid)
            private_epic_ids.add(ep_dir.name)
            private_epic_ids.add(ep_rel)
            local_oos_epics.add(eid)
            local_oos_epics.add(ep_dir.name)
            local_oos_epics.add(ep_rel)
            if out_of_scope_epic_ids is not None:
                out_of_scope_epic_ids.add(eid)
                out_of_scope_epic_ids.add(ep_dir.name)
                out_of_scope_epic_ids.add(ep_rel)
            _record_oos_epic_card_stems(ep_dir, (eid, ep_dir.name, ep_rel))
            continue
        if not eff_viewer.can_see(ep_eff_sc):
            private_epic_ids.add(eid)
            private_epic_ids.add(ep_dir.name)
            private_epic_ids.add(ep_rel)
            local_oos_epics.add(eid)
            local_oos_epics.add(ep_dir.name)
            local_oos_epics.add(ep_rel)
            if out_of_scope_epic_ids is not None:
                out_of_scope_epic_ids.add(eid)
                out_of_scope_epic_ids.add(ep_dir.name)
                out_of_scope_epic_ids.add(ep_rel)
            _record_oos_epic_card_stems(ep_dir, (eid, ep_dir.name, ep_rel))
            continue
        if is_priv_ep or ep_eff_sc != cs.SCOPE_PUBLIC:
            private_epic_ids.add(eid)
            private_epic_ids.add(ep_dir.name)
            private_epic_ids.add(ep_rel)
            if exclude_private:
                _record_oos_epic_card_stems(ep_dir, (eid, ep_dir.name, ep_rel))
                continue
        if explicit_ep_res is not None and ep_res != explicit_ep_res:
            continue
        try:
            cards = cns_triggers._read_epic_cards(ep_dir, viewer=eff_viewer, repo_root=root)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError) as exc:
            if _should_skip_locked_scope(exc, exclude_private=exclude_private, viewer=eff_viewer):
                private_epic_ids.add(eid)
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                local_oos_epics.add(eid)
                local_oos_epics.add(ep_dir.name)
                local_oos_epics.add(ep_rel)
                if out_of_scope_epic_ids is not None:
                    out_of_scope_epic_ids.add(eid)
                    out_of_scope_epic_ids.add(ep_dir.name)
                    out_of_scope_epic_ids.add(ep_rel)
                _record_oos_epic_card_stems(ep_dir, (eid, ep_dir.name, ep_rel))
                continue
            raise
        if ep_eff_sc != cs.SCOPE_PUBLIC:
            visible_epic_scopes[eid] = _narrow_scope_monotonic(visible_epic_scopes.get(eid, cs.SCOPE_PUBLIC), ep_eff_sc)
            visible_epic_scopes[ep_dir.name] = _narrow_scope_monotonic(visible_epic_scopes.get(ep_dir.name, cs.SCOPE_PUBLIC), ep_eff_sc)
            visible_epic_scopes[ep_rel] = _narrow_scope_monotonic(visible_epic_scopes.get(ep_rel, cs.SCOPE_PUBLIC), ep_eff_sc)
        visible_epic_dirs[eid] = ep_dir
        visible_epic_dirs[ep_dir.name] = ep_dir
        card_scope_cache: dict[int, tuple[bool, str, str, bool]] = {}
        ep_is_priv_for_vis = (eid in private_epic_ids) or (ep_eff_sc != cs.SCOPE_PUBLIC)
        for m in cards:
            mcid = str(m.get("id") or "").strip()
            c_ok, rel_cp, c_eff_sc = _card_rel_and_effective_scope(
                root,
                m,
                ep_eff_sc,
                sidecar_scopes,
                policy=policy,
                ep_dir=ep_dir,
                mount_scope_roots=mount_scope_roots,
            )
            c_priv = (
                ep_is_priv_for_vis
                or (not c_ok)
                or (c_eff_sc != cs.SCOPE_PUBLIC)
                or cns_privacy.card_matches_private_policy(
                    card_meta=m,
                    policy=policy,
                    repo_root=root,
                )
            )
            card_scope_cache[id(m)] = (c_ok, rel_cp, c_eff_sc, c_priv)
            if not c_ok or (c_eff_sc != cs.SCOPE_PUBLIC and not eff_viewer.can_see(c_eff_sc)):
                cid_stem = Path(rel_cp).stem.strip() if rel_cp else ""
                for _tok in dict.fromkeys(t for t in (mcid, cid_stem) if t):
                    for _en in (eid, ep_dir.name, ep_rel):
                        if _en:
                            out_of_scope_card_uids.add(f"{_en}/{_tok}")
                continue
            if exclude_private and c_priv:
                continue
            if mcid:
                visible_card_uids.add(f"{eid}/{mcid}")
                visible_card_uids.add(f"{ep_dir.name}/{mcid}")
                visible_card_ids.add(mcid)
            if not ep_is_triage:
                mtitle = str(m.get("title") or "").strip()
                if mcid and mtitle:
                    existing_non_inbox_titles.append((f"{eid}/{mcid}", mtitle))
        visible_epics.append((ep_dir, eid, cards, ep_is_triage, ep_eff_sc, card_scope_cache))

    for ep_dir, eid, cards, ep_is_triage, ep_eff_sc, card_scope_cache in visible_epics:
        statuses: dict[str, str] = {}
        for meta in cards:
            cid = str(meta.get("id") or "").strip()
            if cid:
                statuses[cid] = str(meta.get("status") or "").strip().lower()

        for meta in cards:
            c_ok, rel_card_path, card_eff_sc, card_priv = card_scope_cache[id(meta)]
            if not c_ok:
                continue
            if exclude_private and card_priv:
                continue
            if card_eff_sc != cs.SCOPE_PUBLIC and not eff_viewer.can_see(card_eff_sc):
                continue

            cid = str(meta.get("id") or "").strip()
            status = str(meta.get("status") or "").strip().lower()
            hold = meta.get("hold") is True
            agent = meta.get("agent")

            card_trust_tier = _resolve_card_trust_tier(meta, is_triage_inbox=ep_is_triage)
            quarantine_gate = _evaluate_card_quarantine_for_coding_worker(
                meta,
                is_triage_inbox=ep_is_triage,
                trust_tier=card_trust_tier,
            )
            is_intake_drop = (
                ep_is_triage
                or cid.upper().startswith("INB-")
                or str(meta.get("stage") or "").strip().upper() == "INB"
                or meta.get("quarantine") is True
            )

            base_meta = {
                "epic_id": eid,
                "card_id": cid,
                "card_path": rel_card_path,
                "private": card_priv,
                "visibility": str(meta.get("visibility") or ""),
                "trust_tier": card_trust_tier,
                "is_triage_inbox": ep_is_triage,
                "quarantine": bool(meta.get("quarantine", ep_is_triage)),
                "auto_dispatch": False if ep_is_triage else bool(meta.get("auto_dispatch", True)),
                "human_promoted": bool(meta.get("human_promoted", False)),
                "quarantine_gate": quarantine_gate,
                "target_key": f"{eid}/{cid}" if cid else eid,
                "chain_id": f"{eid}/{cid}" if cid else eid,
                "dedup_key": f"{rel_card_path}:{status}:{meta.get('updated') or ''}:{meta.get('claim_epoch') or 0}",
            }
            if card_eff_sc != cs.SCOPE_PUBLIC:
                base_meta["scope_id"] = card_eff_sc

            if is_intake_drop:
                if status == "todo":
                    drop_title = str(meta.get("title") or cid).strip()
                    events.append({
                        **base_meta,
                        "event_type": "inbox_new_drop",
                        "title": drop_title,
                        "sender": str(meta.get("sender") or "").strip(),
                        "source_channel": str(meta.get("source_channel") or "").strip(),
                        "suggested_stream": meta.get("suggested_stream"),
                        "tags": list(meta.get("tags") or []) if isinstance(meta.get("tags"), list) else [],
                        "_existing_titles": existing_non_inbox_titles,
                        "summary": f"Quarantined inbox drop {eid}/{cid}: {drop_title[:80]}",
                    })
                continue

            if quarantine_gate != "allow_dispatch":
                # Quarantined / auto_dispatch:false / unpromoted untrusted_external cards
                # must NEVER trigger coding-worker wakeups, verify/ci fixers, or claims.
                continue

            verify_st = str(meta.get("verify_status") or "").strip().lower()
            ci_st = str(meta.get("ci_status") or "").strip().lower()
            if verify_st == "failed" or meta.get("last_verify_passed") is False:
                events.append({
                    **base_meta,
                    "event_type": "verify_failed",
                    "summary": f"Card {eid}/{cid} verification failed",
                })
            elif ci_st == "failed":
                events.append({
                    **base_meta,
                    "event_type": "ci_failed",
                    "summary": f"Card {eid}/{cid} CI check failed",
                })

            if (
                meta.get("owner_decision_required") is True
                or meta.get("approval_required") is True
                or meta.get("needs_owner") is True
            ):
                events.append({
                    **base_meta,
                    "event_type": "owner_decision_required",
                    "summary": f"Card {eid}/{cid} requires owner decision",
                })

            if meta.get("human_only_capability") is True:
                events.append({
                    **base_meta,
                    "event_type": "human_only_capability",
                    "summary": f"Card {eid}/{cid} requires human-only capability",
                })

            deps = meta.get("depends_on")
            deps_met = True
            if isinstance(deps, list):
                for dep in deps:
                    dep_id = str(dep or "").strip()
                    if dep_id and statuses.get(dep_id) != "done":
                        deps_met = False
                        break

            if status == "todo" and not agent and not hold and deps_met:
                events.append({
                    **base_meta,
                    "event_type": "card_ready_unclaimed",
                    "summary": f"Card {eid}/{cid} is ready and unclaimed",
                })

            if status == "in_progress":
                claimed_ts = _parse_iso_timestamp(meta.get("claimed_at"))
                if meta.get("stale_claim") is True or (
                    claimed_ts is not None and (now_ts - claimed_ts) >= float(stale_claim_seconds)
                ):
                    events.append({
                        **base_meta,
                        "event_type": "stale_claim_timeout",
                        "summary": f"Card {eid}/{cid} claim exceeded stale timeout",
                    })

    wake_scan = cns_triggers.scan_repo_wake_triggers(
        root,
        epic_filter=epic_filter_str,
        exclude_private=exclude_private,
        viewer=eff_viewer,
    )
    for cand in wake_scan.get("woken_candidates") or []:
        eid = str(cand.get("epic_id") or "")
        cid = str(cand.get("card_id") or "")
        cand_path = str(cand.get("card_path") or "")
        cand_path_norm = cand_path.replace("\\", "/").strip("/")
        if eid in local_oos_epics or any(
            cand_path_norm == oos_p or cand_path_norm.startswith(oos_p + "/")
            for oos_p in local_oos_epics
            if oos_p
        ):
            continue
        if exclude_private and eid in private_epic_ids:
            continue
        cand_meta = {
            "id": cid,
            "card_path": cand_path,
            "trust_tier": cand.get("trust_tier"),
            "quarantine": cand.get("quarantine"),
            "auto_dispatch": cand.get("auto_dispatch", True),
            "human_promoted": cand.get("human_promoted", False),
            "source_channel": cand.get("source_channel"),
        }
        cand_in_inbox = _is_triage_or_intake_meta(cand_meta)
        cand_tier = _resolve_card_trust_tier(cand_meta, is_triage_inbox=cand_in_inbox)
        if _evaluate_card_quarantine_for_coding_worker(
            cand_meta,
            is_triage_inbox=cand_in_inbox,
            trust_tier=cand_tier,
        ) != "allow_dispatch":
            continue
        cand_uid = f"{eid}/{cid}" if (eid and cid) else ""
        if cand_uid and cand_uid in out_of_scope_card_uids:
            continue
        cand_scope = visible_epic_scopes.get(eid, cs.SCOPE_PUBLIC)
        if cand_path_norm:
            try:
                _cand_sc_val = _sidecar_scope_for_rel(sidecar_scopes, cand_path_norm)
                if _cand_sc_val is not None:
                    cand_scope = _narrow_scope_monotonic(cand_scope, _cand_sc_val)
            except Exception:  # noqa: BLE001 — fail closed on invalid sidecar scope token
                cand_scope = cs.SCOPE_LOCAL_PRIVATE
        if cand_scope != cs.SCOPE_PUBLIC and not eff_viewer.can_see(cand_scope):
            continue
        if exclude_private and cand_scope != cs.SCOPE_PUBLIC:
            continue
        is_ext_event_wake = cand.get("wake_reason") in ("external_event", "snooze_expired")
        ev_wake: dict[str, Any] = {
            "event_type": "external_event_wake" if is_ext_event_wake else "wake_on_ready",
            "epic_id": eid,
            "card_id": cid,
            "card_path": cand_path,
            "private": (eid in private_epic_ids) or (cand_scope != cs.SCOPE_PUBLIC),
            "trust_tier": cand_tier,
            "target_key": f"{eid}/{cid}" if cid else eid,
            "chain_id": f"wake_on:{eid}/{cid}",
            "dedup_key": f"wake_on:{eid}/{cid}:{cand.get('summary') or ''}",
            "summary": str(cand.get("summary") or f"wake_on ready for {eid}/{cid}"),
        }
        if is_ext_event_wake:
            ev_wake["wake_reason"] = cand.get("wake_reason")
            ev_wake["external_event_gate_decision"] = cand.get("external_event_gate_decision")
            ev_wake["external_events_matched"] = list(cand.get("external_events_matched") or ())
            ev_wake["matched_conditions"] = list(cand.get("matched_conditions") or ())
            ev_wake["consumes_llm_wake_budget"] = False
            ev_wake["cost_usd"] = 0.0
        if cand_scope != cs.SCOPE_PUBLIC:
            ev_wake["scope_id"] = cand_scope
        events.append(ev_wake)

    # Scan board messages lock-free when present
    try:
        bdir = cns_board.board_dir(root)
        msg_path = cns_board._messages_path(bdir)
        messages = cns_board._read_messages_readonly(msg_path) if msg_path.is_file() else []
    except Exception:  # noqa: BLE001
        messages = []

    if messages:
        cfg_doc = cns_config.load_repo_config(repo_root=root)
        team_cfg = cns_config.load_team_config(cfg_doc) if cfg_doc else None
        local_user = (
            str(cns_config.resolve_local_identity(root, cfg_doc).get("handle") or "").strip()
            if cfg_doc
            else None
        )
        sc_epic_scopes: dict[str, str] = {}
        sc_card_scopes_by_uid: dict[str, str] = {}
        sc_card_scopes_by_id: dict[str, str] = {}
        for _sk, _sv in sidecar_scopes.items():
            _parsed = _parse_sidecar_scope_key(_sk, known_epic_rels=known_epic_rels)
            if _parsed is None:
                continue
            _kind, _ep_tok, _val_tok = _parsed
            if _kind == "epic":
                for _tok in (_ep_tok, _val_tok):
                    if _tok:
                        _prev = sc_epic_scopes.get(_tok)
                        sc_epic_scopes[_tok] = _narrow_scope_monotonic(_prev, _sv) if _prev else _narrow_scope_monotonic("public", _sv)
            elif _kind == "card":
                _uid_tok = f"{_ep_tok}/{_val_tok}"
                _prev_u = sc_card_scopes_by_uid.get(_uid_tok)
                sc_card_scopes_by_uid[_uid_tok] = _narrow_scope_monotonic(_prev_u, _sv) if _prev_u else _narrow_scope_monotonic("public", _sv)
                _prev_c = sc_card_scopes_by_id.get(_val_tok)
                sc_card_scopes_by_id[_val_tok] = _narrow_scope_monotonic(_prev_c, _sv) if _prev_c else _narrow_scope_monotonic("public", _sv)
        card_probe_cache: dict[tuple[str, str], tuple[bool, bool]] = {}
        _store_reg: Any = None
        for msg in messages[-50:]:
            if not isinstance(msg, dict):
                continue
            msg_epic = str(msg.get("epic") or msg.get("epic_id") or "").strip()
            msg_card = str(msg.get("card") or msg.get("card_id") or "").strip()
            if "/" in msg_card:
                _ce, _cc = msg_card.split("/", 1)
                if not msg_epic:
                    msg_epic = _ce.strip()
                msg_card = _cc.strip()
            msg_card_uid = f"{msg_epic}/{msg_card}" if (msg_epic and msg_card) else ""
            if not sc_ok and (msg_epic or msg_card):
                continue
            # Explicit message-level scope / visibility checks (enforced even when exclude_private=False)
            raw_msg_scope = str(msg.get("scope_id") or "").strip()
            msg_scope_low = raw_msg_scope.lower() if raw_msg_scope else ""
            if msg_scope_low and not eff_viewer.can_see(msg_scope_low):
                continue
            eff_msg_scope = _narrow_scope_monotonic(cs.SCOPE_PUBLIC, msg_scope_low) if msg_scope_low else cs.SCOPE_PUBLIC
            msg_vis = str(msg.get("visibility") or "").strip().lower()
            if msg_vis:
                eff_msg_scope = _narrow_visibility_scope(eff_msg_scope, msg_vis)
            msg_is_lp = (
                _is_truthy_priv(msg.get("private"))
                or _is_truthy_priv(msg.get("is_private"))
                or _is_truthy_priv(msg.get("local_private"))
                or msg_vis in ("private", "local_private", "internal")
            )
            if msg_is_lp:
                eff_msg_scope = _narrow_scope_monotonic(eff_msg_scope, cs.SCOPE_LOCAL_PRIVATE)
            if not eff_viewer.can_see(eff_msg_scope):
                continue
            # Out-of-scope epics (enforced even when exclude_private=False)
            if msg_epic:
                msg_epic_norm = msg_epic.replace("\\", "/").strip("/")
                if msg_epic in local_oos_epics or msg_epic_norm in local_oos_epics:
                    continue
                _ep_sc_val = sc_epic_scopes.get(msg_epic) or sc_epic_scopes.get(msg_epic_norm)
                if _ep_sc_val:
                    eff_msg_scope = _narrow_scope_monotonic(eff_msg_scope, _ep_sc_val)
                    if not eff_viewer.can_see(eff_msg_scope):
                        local_oos_epics.add(msg_epic)
                        local_oos_epics.add(msg_epic_norm)
                        if out_of_scope_epic_ids is not None:
                            out_of_scope_epic_ids.add(msg_epic)
                            out_of_scope_epic_ids.add(msg_epic_norm)
                        continue
            # Out-of-scope cards & sidecar card scopes (enforced even when exclude_private=False)
            card_non_public = False
            if msg_card:
                if msg_card_uid and msg_card_uid in out_of_scope_card_uids:
                    continue
                if not msg_epic and msg_card in oos_ep_card_ids and msg_card not in visible_card_ids:
                    continue
                if msg_card_uid and msg_card_uid in sc_card_scopes_by_uid:
                    _c_sc_val = sc_card_scopes_by_uid[msg_card_uid]
                    eff_msg_scope = _narrow_scope_monotonic(eff_msg_scope, _c_sc_val)
                    if not eff_viewer.can_see(eff_msg_scope):
                        out_of_scope_card_uids.add(msg_card_uid)
                        continue
                    if _c_sc_val != cs.SCOPE_PUBLIC:
                        card_non_public = True
                elif not msg_epic and msg_card in sc_card_scopes_by_id and msg_card not in visible_card_ids:
                    _c_sc_val = sc_card_scopes_by_id[msg_card]
                    eff_msg_scope = _narrow_scope_monotonic(eff_msg_scope, _c_sc_val)
                    if not eff_viewer.can_see(eff_msg_scope):
                        continue
                    if _c_sc_val != cs.SCOPE_PUBLIC:
                        card_non_public = True
                if msg_epic and msg_epic in visible_epic_dirs:
                    _ep_d = visible_epic_dirs[msg_epic]
                    _meta_d = cns_config.resolve_epic_meta_dir(_ep_d)
                    try:
                        _ep_rel = _ep_d.relative_to(root).as_posix()
                    except ValueError:
                        _ep_rel = _ep_d.name
                    _c_rel = f"{_ep_rel}/{_meta_d.name}/work/{msg_card}.md"
                    _c_sc = _sidecar_scope_for_rel(sidecar_scopes, _c_rel)
                    if _c_sc:
                        eff_msg_scope = _narrow_scope_monotonic(eff_msg_scope, _c_sc)
                        if not eff_viewer.can_see(eff_msg_scope):
                            out_of_scope_card_uids.add(msg_card_uid)
                            continue
                        if _c_sc != cs.SCOPE_PUBLIC:
                            card_non_public = True
                    if msg_card_uid not in visible_card_uids:
                        _probe_key = (msg_epic, msg_card)
                        if _probe_key not in card_probe_cache:
                            _probe_allowed = True
                            _probe_priv = False
                            _c_path = _meta_d / "work" / f"{msg_card}.md"
                            if _c_path.is_file() and not _c_path.is_symlink():
                                try:
                                    if _store_reg is None:
                                        _store_reg = cs.StoreRegistry.for_repo(root)
                                    _ref = _store_reg.to_ref(_c_path, repo_root=root, for_write=False)
                                    _prov = _store_reg.get_provider(_ref.mount)
                                    _res = _prov.read(_ref, viewer=eff_viewer, max_bytes=8192)
                                    if _res.read_state in ("locked", "redacted"):
                                        _probe_allowed = False
                                    else:
                                        _fm, _ = cns_privacy._split_card_front_matter(_c_path)
                                        if isinstance(_fm, dict):
                                            _p_meta = dict(_fm)
                                            _p_meta["_card_path"] = _c_path
                                            _p_c_ok, _, _p_c_sc = _card_rel_and_effective_scope(
                                                root,
                                                _p_meta,
                                                eff_msg_scope,
                                                sidecar_scopes,
                                                policy=policy,
                                                ep_dir=_ep_d,
                                                mount_scope_roots=mount_scope_roots,
                                            )
                                            if not _p_c_ok or not eff_viewer.can_see(_p_c_sc):
                                                _probe_allowed = False
                                            if _p_c_sc != cs.SCOPE_PUBLIC or cns_privacy.card_matches_private_policy(
                                                card_meta=_fm, policy=policy, repo_root=root
                                            ):
                                                _probe_priv = True
                                except (cs.ArtifactLockedError, cs.ArtifactRedactedError, cs.PathEscapeError):
                                    _probe_allowed = False
                                except Exception:  # noqa: BLE001
                                    _probe_allowed = False
                            card_probe_cache[_probe_key] = (_probe_allowed, _probe_priv)
                        _p_ok, _p_priv = card_probe_cache[_probe_key]
                        if not _p_ok:
                            out_of_scope_card_uids.add(msg_card_uid)
                            continue
                        if _p_priv:
                            card_non_public = True
            msg_priv = (
                msg_is_lp
                or msg_vis in ("private", "local_private", "internal", "repo_private")
                or (bool(msg_epic) and msg_epic in private_epic_ids)
                or card_non_public
                or eff_msg_scope != cs.SCOPE_PUBLIC
            )
            if exclude_private and msg_priv:
                continue
            if epic_filter_str and msg_epic and msg_epic not in (
                epic_filter_str,
                explicit_ep_res.name if explicit_ep_res else "",
            ):
                continue

            raw_body = str(msg.get("raw_message") if "raw_message" in msg else msg.get("message") or "")
            is_intake_notice = (
                msg.get("channel") == "inbox"
                or str(msg.get("from_agent") or "").strip().lower() == "cns-intake"
                or "<untrusted_intake_notice" in raw_body.lower()
            )
            author = str(msg.get("from_user") or msg.get("user") or msg.get("from_agent") or "").strip()
            if is_intake_notice:
                tier = "untrusted_external"
            elif team_cfg is not None and str(team_cfg.get("mode") or "solo").strip().lower() == "multi_user":
                tier = cns_security.compute_trust_tier(
                    author or None,
                    local_user or None,
                    team_cfg,
                    verified_sig=bool(msg.get("verified_sig", False)),
                )
            elif msg.get("trust_tier") in ("verified_peer", "unverified_peer", "untrusted_external"):
                tier = str(msg["trust_tier"])
            else:
                tier = "local_self"

            kind = str(msg.get("kind") or "note").strip().lower()
            to_field = str(msg.get("to") or "").strip()
            msg_id = str(msg.get("id") or "").strip()
            mentions = _MENTION_RE.findall(raw_body)
            is_addressed = (
                not is_intake_notice
                and kind != "consult"
                and (
                    kind in ("directive", "request", "handoff", "question")
                    or (to_field.startswith("@") and to_field.lower() not in ("@all", "@everyone"))
                    or any(m.lower() not in ("all", "everyone") for m in mentions)
                )
            )
            if is_intake_notice or kind == "consult":
                ev_type = "board_noise"
            elif kind == "escalation":
                ev_type = "owner_decision_required"
            elif is_addressed:
                ev_type = "board_addressed_message"
            else:
                ev_type = "board_noise"

            safe_summary = (
                cns_security.fence_untrusted(
                    raw_body[:160],
                    kind="peer_content",
                    author=author,
                    trust_tier=tier,
                )
                if tier != "local_self"
                else cns_security.sanitize_untrusted_text(raw_body[:160])
            )
            ev_msg: dict[str, Any] = {
                "event_id": msg_id,
                "event_type": ev_type,
                "epic_id": msg_epic,
                "card_id": msg_card,
                "private": msg_priv,
                "trust_tier": tier,
                "target_key": msg_id or to_field or "board",
                "chain_id": f"board:{msg_id or to_field or 'stream'}",
                "dedup_key": f"board:{msg_id}" if msg_id else "",
                "summary": safe_summary,
            }
            if eff_msg_scope != cs.SCOPE_PUBLIC:
                ev_msg["scope_id"] = eff_msg_scope
            events.append(ev_msg)

    if budget_band == "orange":
        events.append({
            "event_type": "budget_orange",
            "trust_tier": "local_self",
            "target_key": "budget:orange",
            "chain_id": "budget:orange",
            "dedup_key": "budget:orange",
            "summary": "Budget band is orange; deterministic $0 downshift and launch freeze.",
        })
    elif budget_band == "red":
        events.append({
            "event_type": "budget_red",
            "trust_tier": "local_self",
            "target_key": "budget:red",
            "chain_id": "budget:red",
            "dedup_key": "budget:red",
            "summary": "Budget band is red; deterministic $0 hard halt.",
        })

    return events, private_epic_ids


def _card_to_dict(card: Any) -> dict[str, Any]:
    """Normalize a dict or Card-like object into a plain metadata dictionary."""
    if isinstance(card, dict):
        return dict(card)
    meta = getattr(card, "meta", None)
    out = dict(meta) if isinstance(meta, dict) else {}
    for attr, key in (
        ("id", "id"),
        ("status", "status"),
        ("deps", "depends_on"),
        ("title", "title"),
        ("stage", "stage"),
        ("hold", "hold"),
        ("agent", "agent"),
        ("path", "_card_path"),
    ):
        val = getattr(card, attr, None)
        if val is not None and key not in out:
            out[key] = val
    return out


def _collect_repo_cards_index(
    root: Path,
    *,
    epic_dir: Path | str | None,
    exclude_private: bool,
    policy: dict[str, Any],
    configured_streams: list[dict[str, Any]],
    viewer: Any = None,
    out_of_scope_epic_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], set[str]]:
    """Collect repo cards lock-free for cron scheduling and DEC-* blocker resolution."""
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.from_exclude_private(bool(exclude_private))
    cards_out: list[dict[str, Any]] = []
    cards_by_id: dict[str, dict[str, Any]] = {}
    private_epic_ids: set[str] = set()

    epic_filter_str: str | None = None
    explicit_ep_res: Path | None = None
    if epic_dir is not None:
        cand = Path(epic_dir)
        if not cand.is_absolute():
            cand = root / cand
        if cand.is_symlink():
            raise ReflexError(f"Refusing symlinked epic_dir: {cand}")
        explicit_ep_res = cand.expanduser().resolve()
        if not explicit_ep_res.is_relative_to(root):
            raise ReflexError(f"epic_dir escapes repo root: {explicit_ep_res}")
        if explicit_ep_res.name in ("_cns", "_eos"):
            explicit_ep_res = explicit_ep_res.parent
        try:
            epic_filter_str = explicit_ep_res.relative_to(root).as_posix()
        except ValueError:
            epic_filter_str = explicit_ep_res.name

    all_epic_dirs = list(
        cns_triggers._discover_epic_dirs(
            root,
            configured_streams,
            policy,
            epic_filter=epic_filter_str,
        )
    )
    try:
        inbox_ep_dir: Path | None = cns_intake.resolve_triage_inbox_epic_dir(root)
    except Exception:
        inbox_ep_dir = None

    if inbox_ep_dir is not None and (cns_config.resolve_epic_meta_dir(inbox_ep_dir) / "EPIC.md").is_file() and not inbox_ep_dir.is_symlink():
        inbox_res = inbox_ep_dir.resolve()
        known_res = {p.resolve() for p in all_epic_dirs}
        matches_filter = True
        if explicit_ep_res is not None:
            matches_filter = inbox_res == explicit_ep_res
        elif epic_filter_str:
            try:
                rel_inb = inbox_res.relative_to(root).as_posix()
            except ValueError:
                rel_inb = inbox_res.name
            matches_filter = epic_filter_str in (rel_inb, inbox_res.name)
        if matches_filter and inbox_res not in known_res:
            all_epic_dirs.append(inbox_ep_dir)

    sc_ok, sidecar_scopes = _load_sidecar_scope_map_readonly(root)
    if not sc_ok:
        for _ep_d in all_epic_dirs:
            private_epic_ids.add(_ep_d.name)
            if out_of_scope_epic_ids is not None:
                out_of_scope_epic_ids.add(_ep_d.name)
        return cards_out, cards_by_id, private_epic_ids
    mnt_ok, mount_scope_roots = _load_mount_scope_roots(root)
    if not mnt_ok:
        for _ep_d in all_epic_dirs:
            private_epic_ids.add(_ep_d.name)
            if out_of_scope_epic_ids is not None:
                out_of_scope_epic_ids.add(_ep_d.name)
        return cards_out, cards_by_id, private_epic_ids

    for ep_dir in all_epic_dirs:
        try:
            ep_res = ep_dir.resolve()
        except OSError:
            private_epic_ids.add(ep_dir.name)
            if out_of_scope_epic_ids is not None:
                out_of_scope_epic_ids.add(ep_dir.name)
            continue
        try:
            ep_rel = ep_res.relative_to(root).as_posix()
        except ValueError:
            ep_rel = ep_dir.name
        ep_sc_val = _epic_sidecar_scope(root, ep_dir, ep_rel, sidecar_scopes)
        if ep_sc_val is not None:
            if not eff_viewer.can_see(ep_sc_val):
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                if out_of_scope_epic_ids is not None:
                    out_of_scope_epic_ids.add(ep_dir.name)
                    out_of_scope_epic_ids.add(ep_rel)
                continue
            if exclude_private and ep_sc_val != cs.SCOPE_PUBLIC:
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                continue
        try:
            eid = cns_triggers._epic_id_for_dir(ep_dir, viewer=eff_viewer, repo_root=root)
            ep_is_triage = _is_epic_triage_inbox(ep_dir, inbox_ep_dir, viewer=eff_viewer, repo_root=root)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError) as exc:
            if _should_skip_locked_scope(exc, exclude_private=exclude_private, viewer=eff_viewer):
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                if out_of_scope_epic_ids is not None:
                    out_of_scope_epic_ids.add(ep_dir.name)
                    out_of_scope_epic_ids.add(ep_rel)
                continue
            raise
        ep_in_priv_stream = cns_privacy.is_epic_in_private_stream(
            root, ep_dir, configured_streams=configured_streams
        )
        is_priv_ep = ep_is_triage or ep_in_priv_stream
        try:
            ep_sc_ok, ep_eff_sc = _compute_epic_effective_scope(
                root,
                ep_dir,
                ep_res,
                ep_sc_val,
                is_priv_ep=ep_in_priv_stream,
                is_policy_triage_ep=ep_is_triage,
                eff_viewer=eff_viewer,
                mount_scope_roots=mount_scope_roots,
                configured_streams=configured_streams,
                policy=policy,
            )
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError, cs.PathEscapeError) as exc:
            if isinstance(exc, cs.PathEscapeError) or _should_skip_locked_scope(
                exc, exclude_private=exclude_private, viewer=eff_viewer
            ):
                private_epic_ids.add(eid)
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                if out_of_scope_epic_ids is not None:
                    out_of_scope_epic_ids.add(eid)
                    out_of_scope_epic_ids.add(ep_dir.name)
                    out_of_scope_epic_ids.add(ep_rel)
                continue
            raise
        if not ep_sc_ok or not eff_viewer.can_see(ep_eff_sc):
            private_epic_ids.add(eid)
            private_epic_ids.add(ep_dir.name)
            private_epic_ids.add(ep_rel)
            if out_of_scope_epic_ids is not None:
                out_of_scope_epic_ids.add(eid)
                out_of_scope_epic_ids.add(ep_dir.name)
                out_of_scope_epic_ids.add(ep_rel)
            continue
        if is_priv_ep or ep_eff_sc != cs.SCOPE_PUBLIC:
            private_epic_ids.add(eid)
            private_epic_ids.add(ep_dir.name)
            private_epic_ids.add(ep_rel)
            if exclude_private:
                continue
        if explicit_ep_res is not None and ep_res != explicit_ep_res:
            continue
        try:
            ep_cards = cns_triggers._read_epic_cards(ep_dir, viewer=eff_viewer, repo_root=root)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError) as exc:
            if _should_skip_locked_scope(exc, exclude_private=exclude_private, viewer=eff_viewer):
                private_epic_ids.add(eid)
                private_epic_ids.add(ep_dir.name)
                private_epic_ids.add(ep_rel)
                if out_of_scope_epic_ids is not None:
                    out_of_scope_epic_ids.add(eid)
                    out_of_scope_epic_ids.add(ep_dir.name)
                    out_of_scope_epic_ids.add(ep_rel)
                continue
            raise
        for meta in ep_cards:
            cid = str(meta.get("id") or "").strip()
            c_ok, _rel_cp, card_eff_sc = _card_rel_and_effective_scope(
                root,
                meta,
                ep_eff_sc,
                sidecar_scopes,
                policy=policy,
                ep_dir=ep_dir,
                mount_scope_roots=mount_scope_roots,
            )
            if not c_ok or (card_eff_sc != cs.SCOPE_PUBLIC and not eff_viewer.can_see(card_eff_sc)):
                if cid:
                    private_epic_ids.add(f"{eid}/{cid}")
                    private_epic_ids.add(f"{ep_dir.name}/{cid}")
                    private_epic_ids.add(canonical_card_hop_key(eid, cid))
                continue
            card_priv = (
                is_priv_ep
                or (ep_eff_sc != cs.SCOPE_PUBLIC)
                or (card_eff_sc != cs.SCOPE_PUBLIC)
                or cns_privacy.card_matches_private_policy(
                    card_meta=meta,
                    policy=policy,
                    repo_root=root,
                )
            )
            if exclude_private and card_priv:
                if cid:
                    private_epic_ids.add(f"{eid}/{cid}")
                    private_epic_ids.add(f"{ep_dir.name}/{cid}")
                    private_epic_ids.add(canonical_card_hop_key(eid, cid))
                continue
            cdict = dict(meta)
            cdict.setdefault("epic_id", eid)
            cdict["private"] = card_priv
            if card_eff_sc != cs.SCOPE_PUBLIC:
                cdict["scope_id"] = card_eff_sc
            cdict["_is_triage_inbox"] = ep_is_triage
            cdict["_epic_dir"] = str(ep_dir)
            if card_priv and cid:
                private_epic_ids.add(f"{eid}/{cid}")
                private_epic_ids.add(f"{ep_dir.name}/{cid}")
                private_epic_ids.add(canonical_card_hop_key(eid, cid))
            cards_out.append(cdict)
            if cid:
                cards_by_id[f"{eid}/{cid}"] = cdict
                cards_by_id.setdefault(cid, cdict)
    return cards_out, cards_by_id, private_epic_ids


def _resolve_effective_max_wakes_per_minute(
    *,
    cfg: dict[str, Any],
    gov: dict[str, Any],
) -> int:
    """Resolve global wakes/min cap, overridable ONLY downward from 5."""
    cap = DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE
    candidates = [
        cfg.get("max_reflex_wakes_per_minute"),
        (gov.get("dials") or {}).get("max_reflex_wakes_per_minute"),
        (gov.get("autopilot_v2_config") or {}).get("max_reflex_wakes_per_minute"),
    ]
    for raw in candidates:
        if raw is not None and not isinstance(raw, bool):
            try:
                val = int(raw)
            except (TypeError, ValueError):
                continue
            if val >= MIN_MAX_REFLEX_WAKES_PER_MINUTE:
                cap = min(cap, val)
    return max(MIN_MAX_REFLEX_WAKES_PER_MINUTE, min(DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE, cap))


def _normalize_override_event(raw: Any, idx: int) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    ev = dict(raw)
    ev_type = str(
        ev.get("event_type") or ev.get("type") or ev.get("rule_id") or ev.get("kind") or ""
    ).strip()
    epic_id = str(ev.get("epic_id") or ev.get("epic") or "").strip()
    card_id = str(ev.get("card_id") or "").strip()
    if not card_id and isinstance(ev.get("id"), str):
        cand_id = str(ev.get("id") or "").strip()
        if cand_id.upper().startswith(("INB-", "DEC-")):
            card_id = cand_id
    fallback_target = (
        ev.get("decision_id")
        or ev.get("issue_id")
        or ev.get("issue_number")
        or ev.get("discussion_id")
        or ev.get("discussion_number")
    )
    target_key = str(
        ev.get("target_key")
        or ev.get("target")
        or (
            f"{epic_id}/{card_id}"
            if epic_id and card_id
            else card_id or epic_id or (str(fallback_target).strip() if fallback_target else "") or ev_type or f"event-{idx}"
        )
    ).strip()
    chain_id = str(ev.get("chain_id") or ev.get("hop_key") or target_key).strip()
    event_id = str(ev.get("event_id") or ev.get("id") or ev.get("message_id") or "").strip()
    trust_tier = _resolve_card_trust_tier(ev)
    summary = str(ev.get("summary") or ev.get("reason") or ev.get("message") or ev.get("title") or "").strip()

    raw_hop = ev.get("hop_count")
    if isinstance(raw_hop, bool) or raw_hop is None:
        hop_count = 0
        has_explicit_hop = False
    else:
        try:
            hop_count = max(0, int(raw_hop))
            has_explicit_hop = True
        except (TypeError, ValueError):
            hop_count = 0
            has_explicit_hop = False

    return {
        **ev,
        "event_type": ev_type,
        "event_id": event_id,
        "epic_id": epic_id,
        "card_id": card_id,
        "target_key": target_key,
        "chain_id": chain_id,
        "trust_tier": trust_tier,
        "hop_count": hop_count,
        "_has_explicit_hop": has_explicit_hop,
        "summary": summary,
    }


def _compute_event_fingerprint(ev: dict[str, Any], rule_id: str) -> str:
    payload: dict[str, Any] = {
        "rule_id": rule_id,
        "event_type": str(ev.get("event_type") or ""),
        "target_key": str(ev.get("target_key") or ""),
        "event_id": str(ev.get("event_id") or ""),
        "dedup_key": str(ev.get("dedup_key") or ""),
        "summary": str(ev.get("summary") or ""),
    }
    if ev.get("_has_explicit_hop"):
        payload["hop_count"] = int(ev.get("hop_count") or 0)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _prepare_governance_and_blockers(
    root: Path,
    *,
    raw_events: list[dict[str, Any]],
    rules_by_event: dict[str, dict[str, Any]],
    cfg: dict[str, Any],
    eff_now: float,
    all_cards_by_id: dict[str, dict[str, Any]],
    epic_dir: Path | str | None,
) -> tuple[dict[str, Any], int, dict[int, list[dict[str, Any]]], dict[int, str]]:
    """Pre-compute governance state, rate dial, DEC-* blockers, and mandate policy blocks lock-free."""
    gov = cns_mandates.load_effective_governance(root, now_ts=eff_now)
    max_wakes_per_min = _resolve_effective_max_wakes_per_minute(cfg=cfg, gov=gov)
    gov_frozen = bool(gov.get("autopilot_frozen", False))
    gov_fail_closed = bool(gov.get("fail_closed", False))
    gov_shadow = bool(gov.get("shadow_mode", False))
    gov_enforced = bool(gov.get("configured", False)) and str(gov.get("enforcement_mode") or "off") == "enforced"

    epic_root_path: Path | None = None
    if epic_dir is not None:
        epic_root_path = Path(epic_dir)
        if not epic_root_path.is_absolute():
            epic_root_path = root / epic_root_path

    # Build clean card map for transitive DEC-* dependency resolution
    clean_cards_map: dict[str, dict[str, Any]] = {}
    for k, v in all_cards_by_id.items():
        if "/" not in k and isinstance(v, dict):
            clean_cards_map[k] = v

    event_blockers: dict[int, list[dict[str, Any]]] = {}
    event_policy_blocks: dict[int, str] = {}

    for idx, ev in enumerate(raw_events):
        ev_type = str(ev.get("event_type") or "").strip()
        rule = rules_by_event.get(ev_type)
        rule_enabled = bool(rule is not None and rule.get("enabled", True))
        classification = str(rule["classification"]) if (rule_enabled and rule is not None) else "local_noop"
        if classification not in LLM_WAKE_CLASSIFICATIONS:
            continue

        eid = str(ev.get("epic_id") or "").strip()
        cid = str(ev.get("card_id") or "").strip()
        if not cid:
            cand_tk = str(ev.get("target_key") or "").strip()
            if "/" in cand_tk and not cand_tk.startswith(("board:", "budget:", "schedule:", "/")):
                left, right = cand_tk.split("/", 1)
                eid = eid or left.strip()
                cid = right.strip()

        # Human escalation events surface pending decisions to Owner Inbox rather than
        # dispatching a blocked coding worker, so pending DEC-* must not silence them.
        if cid and ev_type not in ("decision_pending", "owner_decision_required", "human_only_capability"):
            base_card = (
                all_cards_by_id.get(f"{eid}/{cid}")
                or all_cards_by_id.get(cid)
                or {}
            )
            card_obj = dict(base_card)
            card_obj["id"] = cid
            if eid:
                card_obj.setdefault("epic_id", eid)
            for field in ("depends_on", "depends_on_decision", "awaiting_decision", "owns_paths", "status"):
                if field in ev and ev[field] is not None:
                    card_obj[field] = ev[field]
            ev_ep_root = card_obj.get("_epic_dir") or epic_root_path
            blockers = cns_mandates.resolve_blocking_decisions(
                root,
                ev_ep_root,
                card_obj,
                all_cards=clean_cards_map,
            )
            if blockers:
                event_blockers[idx] = blockers

        if gov_enforced and not gov_shadow and not gov_frozen and not gov_fail_closed:
            pol_ctx = {
                "action": "reflex_wake",
                "actor": "reflex_engine",
                "actor_tier": "L1",
                "card_id": cid,
                "epic": eid,
                "visibility": "private" if ev.get("private") else "public",
                "trust_tier": _resolve_card_trust_tier(ev),
                "kind": ev_type,
                "autonomous": True,
            }
            pol_res = cns_mandates.evaluate_policy(root, pol_ctx, now_ts=eff_now)
            if pol_res.get("blocked"):
                event_policy_blocks[idx] = str(pol_res.get("gate_decision") or "deny_policy_rule")

    return gov, max_wakes_per_min, event_blockers, event_policy_blocks


def _evaluate_events_against_state(
    *,
    events: list[dict[str, Any]],
    rules_by_event: dict[str, dict[str, Any]],
    cfg: dict[str, Any],
    state: dict[str, Any],
    state_corrupt: bool,
    eff_now: float,
    eff_kill_switch: bool,
    eff_board_paused: bool,
    budget_band_allows: bool,
    global_trust_tier_trusted: bool,
    remaining_slots: int,
    mutate_state: bool,
    enforce_wake_rate_limit: bool = False,
    max_wakes_per_min: int = DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE,
    gov_frozen: bool = False,
    gov_fail_closed: bool = False,
    gov_shadow_mode: bool = False,
    event_blockers: dict[int, list[dict[str, Any]]] | None = None,
    event_policy_blocks: dict[int, str] | None = None,
    cyclic_halted_indices: dict[int, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    evaluated_events: list[dict[str, Any]] = []
    wake_recommendations: list[dict[str, Any]] = []
    suppressed_events: list[dict[str, Any]] = []
    local_noops: list[dict[str, Any]] = []

    seen_fps: set[str] = {
        str(item.get("fingerprint"))
        for item in (state.get("dedup_history") or [])
        if isinstance(item, dict) and item.get("fingerprint")
    }
    card_hops: dict[str, int] = dict(state.get("card_hops") or {})
    hop_counts: dict[str, int] = dict(state.get("hop_counts") or {})
    last_fired_at: dict[str, float] = dict(state.get("last_fired_at") or {})
    dedup_history: list[dict[str, Any]] = list(state.get("dedup_history") or [])
    active_wakes: list[float] = [
        float(ts)
        for ts in (state.get("wake_timestamps") or [])
        if not isinstance(ts, bool) and (eff_now - float(ts)) < 60.0
    ]
    private_keys: list[str] = [str(k) for k in (state.get("private_keys") or []) if isinstance(k, str) and k]
    private_keys_set: set[str] = set(private_keys)
    counters: dict[str, int] = dict(state.get("counters") or _default_state()["counters"])
    initial_slots_left = max(0, int(remaining_slots))
    slots_left = initial_slots_left
    blockers_map = event_blockers or {}
    pol_blocks_map = event_policy_blocks or {}
    halted_map = cyclic_halted_indices or {}

    for idx, ev in enumerate(events):
        ev_type = str(ev.get("event_type") or "").strip()
        rule = rules_by_event.get(ev_type)
        rule_enabled = bool(rule is not None and rule.get("enabled", True))
        rule_id = str(rule["id"]) if rule is not None else f"unmatched:{ev_type or idx}"
        classification = (
            str(rule["classification"])
            if rule_enabled and rule is not None
            else "local_noop"
        )
        action = str(rule["action"]) if rule_enabled and rule is not None else "no_matching_rule"
        wake_target = _wake_target_for_classification(classification)
        is_wake_cls = classification in LLM_WAKE_CLASSIFICATIONS

        target_key = str(ev.get("target_key") or ev_type or f"event-{idx}")
        hop_key = str(ev.get("chain_id") or target_key)
        card_hop_key = _extract_event_card_hop_key(ev)
        cooldown_scope = str(rule.get("cooldown_scope") or "rule") if rule is not None else "rule"
        cooldown_key = f"{rule_id}::{target_key}" if cooldown_scope == "target" else rule_id
        rule_max_hops = int(rule.get("max_hops") or cfg["max_reflex_hops"]) if rule is not None else cfg["max_reflex_hops"]
        rule_cooldown = int(rule.get("cooldown_seconds") if rule is not None else cfg["cooldown_seconds"])

        fingerprint = _compute_event_fingerprint(ev, rule_id)
        dedup_hit = fingerprint in seen_fps

        persisted_card_hop = int(card_hops.get(card_hop_key, 0)) if card_hop_key else 0
        persisted_ring_hop = int(hop_counts.get(hop_key, 0))
        persisted_hop = max(persisted_card_hop, persisted_ring_hop)
        event_hop = int(ev.get("hop_count") or 0)
        effective_hop = max(persisted_hop, event_hop)
        within_hop_limit = (not state_corrupt) and (effective_hop < rule_max_hops)

        last_fired = last_fired_at.get(cooldown_key)
        if rule_cooldown <= 0 or last_fired is None:
            cooldown_elapsed = True
        elif eff_now < float(last_fired):
            cooldown_elapsed = False
        else:
            cooldown_elapsed = (eff_now - float(last_fired)) >= float(rule_cooldown)

        ev_trust_tier = _resolve_card_trust_tier(ev)
        ev_is_triage = _is_triage_or_intake_meta(ev)
        ev_quarantine_gate = _evaluate_card_quarantine_for_coding_worker(
            ev,
            is_triage_inbox=ev_is_triage,
            trust_tier=ev_trust_tier,
        )
        ev_trusted = (
            global_trust_tier_trusted
            and _is_trust_tier_trusted(ev_trust_tier)
            and (
                ev_type
                not in (
                    "card_ready_unclaimed",
                    "verify_failed",
                    "ci_failed",
                    "stale_claim_timeout",
                    "wake_on_ready",
                    "cron_tick",
                    "decision_resolved",
                )
                or ev_quarantine_gate == "allow_dispatch"
            )
        )
        trigger_matched = bool(rule_enabled and is_wake_cls and not dedup_hit)

        ev_within_slot_cap = (slots_left > 0) if wake_target == "llm" else (initial_slots_left > 0)
        gate_allowed, gate_reason = evaluate_reflex_dispatch_gate(
            board_paused=eff_board_paused,
            kill_switch_active=eff_kill_switch,
            budget_band_allows=budget_band_allows,
            cooldown_elapsed=cooldown_elapsed,
            within_hop_limit=within_hop_limit,
            trust_tier_trusted=ev_trusted,
            within_slot_cap=ev_within_slot_cap,
            trigger_matched=trigger_matched,
        )

        blocking_decs = blockers_map.get(idx) or []
        pol_block_reason = pol_blocks_map.get(idx, "")
        shadow_observed = False

        if is_wake_cls:
            if eff_kill_switch or eff_board_paused:
                pass  # preserve highest-priority kill_switch / board_paused denial
            elif gov_fail_closed:
                gate_allowed = False
                gate_reason = "deny_governance_fail_closed"
            elif gov_frozen:
                gate_allowed = False
                gate_reason = "deny_governance_freeze"
            elif gate_allowed and blocking_decs:
                gate_allowed = False
                gate_reason = "deny_blocked_by_pending_decision"
            elif not gate_allowed and blocking_decs and gate_reason in ("deny_cooldown", "deny_slot_cap"):
                gate_reason = "deny_blocked_by_pending_decision"
            elif gate_allowed and pol_block_reason:
                gate_allowed = False
                gate_reason = pol_block_reason
            elif gate_allowed and enforce_wake_rate_limit and len(active_wakes) >= max_wakes_per_min:
                gate_allowed = False
                gate_reason = "deny_rate_limit"
            elif gate_allowed and gov_shadow_mode:
                gate_allowed = False
                gate_reason = "shadow_observe_only"
                shadow_observed = True

        if is_wake_cls and idx in halted_map:
            gate_allowed = False
            gate_reason = "halt_cyclic_deadlock"

        should_wake = bool(gate_allowed and is_wake_cls)
        if should_wake:
            if wake_target == "llm":
                slots_left = max(0, slots_left - 1)
            active_wakes.append(eff_now)

        counters["total_evaluations"] = counters.get("total_evaluations", 0) + 1

        if not is_wake_cls:
            counters["total_local_noops"] = counters.get("total_local_noops", 0) + 1
        elif should_wake:
            counters["total_allowed_wakes"] = counters.get("total_allowed_wakes", 0) + 1
        else:
            counters["total_suppressed"] = counters.get("total_suppressed", 0) + 1
            if dedup_hit and gate_reason == "deny_no_trigger":
                counters["total_dedup_hits"] = counters.get("total_dedup_hits", 0) + 1
            if gate_reason == "deny_hop_limit":
                counters["total_hop_blocks"] = counters.get("total_hop_blocks", 0) + 1
            elif gate_reason == "deny_cooldown":
                counters["total_cooldown_blocks"] = counters.get("total_cooldown_blocks", 0) + 1
            elif gate_reason == "deny_rate_limit":
                counters["total_rate_limit_blocks"] = counters.get("total_rate_limit_blocks", 0) + 1
            elif gate_reason == "deny_blocked_by_pending_decision":
                counters["total_decision_blocks"] = counters.get("total_decision_blocks", 0) + 1
            elif gate_reason in ("deny_governance_freeze", "deny_governance_fail_closed") or pol_block_reason:
                counters["total_governance_blocks"] = counters.get("total_governance_blocks", 0) + 1

        if mutate_state and should_wake and not state_corrupt:
            if card_hop_key:
                card_hops[card_hop_key] = effective_hop + 1
            hop_counts.pop(hop_key, None)
            hop_counts[hop_key] = effective_hop + 1
            last_fired_at.pop(cooldown_key, None)
            last_fired_at[cooldown_key] = eff_now
            seen_fps.add(fingerprint)
            if bool(ev.get("private", False)):
                for pk_cand in (card_hop_key, hop_key, target_key, cooldown_key):
                    if pk_cand:
                        if pk_cand in private_keys_set:
                            private_keys.remove(pk_cand)
                        else:
                            private_keys_set.add(pk_cand)
                        private_keys.append(pk_cand)
                ev_id_str = str(ev.get("event_id") or "").strip()
                if ev_id_str:
                    for b_cand in (ev_id_str, f"board:{ev_id_str}"):
                        if b_cand in private_keys_set:
                            private_keys.remove(b_cand)
                        else:
                            private_keys_set.add(b_cand)
                        private_keys.append(b_cand)
            _ev_cid = str(ev.get("card_id") or "").strip()
            _ev_eid = str(ev.get("epic_id") or "").strip()
            if not _ev_cid and card_hop_key.startswith("card:") and "/" in card_hop_key:
                _left_ch, _right_ch = card_hop_key[len("card:") :].split("/", 1)
                _ev_eid = _ev_eid or _left_ch.strip()
                _ev_cid = _right_ch.strip()
            _hist_row: dict[str, Any] = {
                "fingerprint": fingerprint,
                "rule_id": rule_id,
                "event_type": ev_type,
                "classification": classification,
                "epic_id": _ev_eid,
                "card_id": _ev_cid,
                "phase": "reflex",
                "target_key": target_key,
                "hop_key": hop_key,
                "card_hop_key": card_hop_key,
                "hop_count": effective_hop + 1,
                "private": bool(ev.get("private", False)),
                "decision": gate_reason,
                "timestamp": eff_now,
                "timestamp_iso": _utc_iso(eff_now),
            }
            _ev_scope = str(ev.get("scope_id") or "").strip()
            if _ev_scope:
                _hist_row["scope_id"] = _ev_scope
            dedup_history.append(_hist_row)

        sup_reason = ""
        if not should_wake and is_wake_cls:
            if dedup_hit and gate_reason == "deny_no_trigger":
                sup_reason = "duplicate_event"
            elif gate_reason == "deny_rate_limit":
                sup_reason = "max_reflex_wakes_per_minute"
            elif gate_reason == "deny_governance_freeze":
                sup_reason = "governance_freeze"
            elif gate_reason == "deny_governance_fail_closed":
                sup_reason = "governance_fail_closed"
            elif gate_reason == "deny_blocked_by_pending_decision":
                sup_reason = "blocked_by_pending_decision"
            elif gate_reason == "shadow_observe_only":
                sup_reason = "shadow_mode"
            else:
                sup_reason = gate_reason

        record = {
            "_event_idx": idx,
            "event_type": ev_type,
            "event_id": str(ev.get("event_id") or ""),
            "rule_id": rule_id,
            "rule_matched": bool(rule_enabled),
            "classification": classification,
            "action": action,
            "wake_target": wake_target if should_wake else "none",
            "auto_execute": False,
            "should_wake": should_wake,
            "gate_allowed": gate_allowed,
            "gate_reason": gate_reason,
            "shadow_observed": shadow_observed,
            "deduplicated": dedup_hit,
            "suppressed_reason": sup_reason,
            "fingerprint": fingerprint,
            "epic_id": str(ev.get("epic_id") or ""),
            "card_id": str(ev.get("card_id") or ""),
            "target_key": target_key,
            "hop_key": hop_key,
            "card_hop_key": card_hop_key,
            "hop_count": effective_hop + (1 if (mutate_state and should_wake) else 0),
            "max_reflex_hops": rule_max_hops,
            "cooldown_seconds": rule_cooldown,
            "cooldown_elapsed": cooldown_elapsed,
            "trust_tier": ev_trust_tier,
            "blocking_decisions": [dict(b) for b in blocking_decs],
            "summary": str(ev.get("summary") or ""),
        }
        if idx in halted_map:
            record["reason"] = halted_map[idx]
        if ev_type == "external_event_wake":
            record["wake_reason"] = ev.get("wake_reason")
            record["external_event_gate_decision"] = ev.get("external_event_gate_decision")
            record["external_events_matched"] = list(ev.get("external_events_matched") or ())
            record["matched_conditions"] = list(ev.get("matched_conditions") or ())
            record["consumes_llm_wake_budget"] = False
            record["cost_usd"] = 0.0
        evaluated_events.append(record)
        if not is_wake_cls:
            local_noops.append(record)
        elif should_wake:
            wake_recommendations.append(record)
        else:
            suppressed_events.append(record)

    if mutate_state and not state_corrupt:
        state["updated_at"] = eff_now
        state["updated_iso"] = _utc_iso(eff_now)
        state["card_hops"] = card_hops
        state["hop_counts"] = _trim_dict_fifo(hop_counts, MAX_HOP_ENTRIES)
        state["last_fired_at"] = _trim_dict_fifo(last_fired_at, MAX_COOLDOWN_ENTRIES)
        state["dedup_history"] = dedup_history[-MAX_DEDUP_HISTORY:]
        state["wake_timestamps"] = active_wakes[-MAX_WAKE_TIMESTAMPS:]
        state["private_keys"] = private_keys[-MAX_PRIVATE_KEYS:]
        state["counters"] = counters
    elif not state_corrupt:
        # Expose rolling window snapshot in memory for caller diagnostics without mutating disk
        state["wake_timestamps"] = active_wakes[-MAX_WAKE_TIMESTAMPS:]

    return evaluated_events, wake_recommendations, suppressed_events, local_noops


def _process_inbox_suggestions(
    root: Path,
    *,
    raw_events: list[dict[str, Any]],
    cfg: dict[str, Any],
    configured_streams: list[dict[str, Any]],
    exclude_private: bool,
    dry_run: bool,
) -> list[dict[str, Any]]:
    inbox_suggestions: list[dict[str, Any]] = []
    inbox_drop_events = [
        ev
        for ev in raw_events
        if str(ev.get("event_type") or "") in ("inbox_new_drop", "email_intake_drop")
    ]
    for ev in inbox_drop_events:
        if exclude_private and bool(ev.get("private", True)):
            continue
        sug = compute_inbox_drop_suggestion(
            ev,
            configured_streams=configured_streams,
            existing_titles=ev.get("_existing_titles") if isinstance(ev.get("_existing_titles"), list) else None,
        )
        if not dry_run and cfg.get("auto_route_allowlisted_intel") is True:
            source_channel = str(ev.get("source_channel") or "").strip().lower()
            target_sid = str(sug.get("suggested_stream") or "").strip().lower()
            target_stream = next(
                (
                    s for s in configured_streams
                    if isinstance(s, dict)
                    and str(s.get("id") or "").strip().lower() == target_sid
                ),
                None,
            )
            if (
                source_channel in ("email_gmail", "email_cloudflare")
                and _is_non_code_allowlisted_intel_stream(target_stream)
            ):
                sender = str(ev.get("sender") or "").strip().lower()
                allowlist = list(cfg.get("intel_sender_allowlist") or [])
                if not allowlist:
                    try:
                        bridge_cfg = cns_intake.load_inbox_bridge_config(root, require_0600=True)
                        allowlist = list(bridge_cfg.get("sender_allowlist") or [])
                    except Exception:
                        allowlist = []
                if _sender_matches_allowlist(sender, allowlist) and sug["card_id"] and ev.get("card_path"):
                    target_sid_tok = str(target_stream.get("id") or target_sid)
                    try:
                        try:
                            import cns_control_loops as _eos_control_loops  # type: ignore[import-not-found]
                        except ImportError:
                            from . import cns_control_loops as _eos_control_loops  # type: ignore[no-redef]
                        topo_info = _eos_control_loops.detect_active_topology(root, reflex_enabled=True)
                        ctrl_res = _eos_control_loops.route_control_event(
                            root,
                            event_kind="route_to_swarm",
                            actor="autopilot",
                            target_epic=target_sid_tok,
                            card_id="",
                            item_quarantined=False,
                            reflex_enabled=True,
                            watcher_active=True,
                        )
                    except Exception as exc:  # noqa: BLE001
                        topo_info = {"topology": "solo", "has_cos": False}
                        ctrl_res = {
                            "allowed": False,
                            "decision": "deny_non_authoritative_actor",
                            "reason": str(exc),
                        }
                    if (
                        topo_info.get("topology") == "autopilot_reflex"
                        and not topo_info.get("has_cos")
                        and bool(ctrl_res.get("allowed"))
                    ):
                        try:
                            route_res = cns_intake.route_intake_card(
                                root,
                                card_id=sug["card_id"],
                                to_stream=target_sid_tok,
                                note="reflex auto_route_allowlisted_intel",
                                actor="human_triage",
                            )
                            sug["action_taken"] = "auto_routed_intel"
                            sug["auto_routed"] = True
                            sug["mutated_streams"] = True
                            sug["route_result"] = route_res
                            sug["control_loop_decision"] = ctrl_res.get("decision")
                        except Exception as exc:
                            sug["auto_route_error"] = str(exc)
                    else:
                        sug["action_taken"] = "suggest_only"
                        sug["auto_routed"] = False
                        sug["control_loop_decision"] = ctrl_res.get("decision")
                        sug["control_loop_reason"] = ctrl_res.get("reason")
        inbox_suggestions.append(sug)
    return inbox_suggestions


def _emit_shadow_observations(
    root: Path,
    *,
    evaluated: list[dict[str, Any]],
    eff_now: float,
    dry_run: bool,
) -> list[dict[str, Any]]:
    """Log shadow-mode reflex candidates via ``cns_mandates`` outside ``_reflex_state_lock``."""
    observations: list[dict[str, Any]] = []
    for rec in evaluated:
        if not rec.get("shadow_observed"):
            continue
        shadow_ctx = {
            "action": "reflex_wake",
            "actor": "reflex_engine",
            "actor_tier": "L1",
            "card_id": str(rec.get("card_id") or ""),
            "epic": str(rec.get("epic_id") or ""),
            "trust_tier": str(rec.get("trust_tier") or "local_self"),
            "kind": str(rec.get("event_type") or ""),
            "autonomous": True,
        }
        if not dry_run:
            obs = cns_mandates.evaluate_policy_shadow_readonly(root, shadow_ctx, now_ts=eff_now)
        else:
            pol = cns_mandates.evaluate_policy(root, shadow_ctx, now_ts=eff_now)
            obs = {**pol, "shadow_observed": True, "would_verdict": pol.get("verdict", "allow")}
        observations.append({
            "event_type": rec.get("event_type"),
            "card_id": rec.get("card_id"),
            "epic_id": rec.get("epic_id"),
            "action": rec.get("action"),
            "would_verdict": obs.get("would_verdict"),
            "would_gate_decision": obs.get("would_gate_decision"),
            "mandate_epoch": obs.get("mandate_epoch"),
            "shadow_observed": True,
        })
    return observations


def _redact_card_hops_for_private(
    root: Path,
    raw_card_hops: dict[str, int],
    *,
    exclude_private: bool,
    private_epic_ids: set[str] | None = None,
    state_private_keys: Iterable[str] = (),
    out_of_scope_epic_ids: set[str] | None = None,
    viewer: Any = None,
) -> dict[str, int]:
    if not exclude_private:
        if not out_of_scope_epic_ids:
            return dict(raw_card_hops)
        oos = set(out_of_scope_epic_ids)
        out_oos: dict[str, int] = {}
        for k, v in raw_card_hops.items():
            stripped = k[len("card:") :] if k.startswith("card:") else k
            if k in oos or stripped in oos or any(stripped == p or stripped.startswith(p + "/") for p in oos if p):
                continue
            out_oos[k] = v
        return out_oos
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.from_exclude_private(True)
    priv_ids: set[str] = set(private_epic_ids or ())
    if out_of_scope_epic_ids:
        priv_ids.update(out_of_scope_epic_ids)
    for pk in state_private_keys:
        if isinstance(pk, str) and pk:
            priv_ids.add(pk)
    if private_epic_ids is None:
        policy = cns_privacy.load_privacy_policy(root)
        configured_streams = cns_privacy._load_all_configured_streams(root)
        for ep_d in cns_triggers._discover_epic_dirs(root, configured_streams, policy):
            try:
                if cns_privacy.is_epic_in_private_stream(root, ep_d):
                    priv_ids.add(cns_triggers._epic_id_for_dir(ep_d, viewer=eff_viewer, repo_root=root))
                    priv_ids.add(ep_d.name)
                else:
                    eid_pub = cns_triggers._epic_id_for_dir(ep_d, viewer=eff_viewer, repo_root=root)
                    for meta in cns_triggers._read_epic_cards(ep_d, viewer=eff_viewer, repo_root=root):
                        if cns_privacy.card_matches_private_policy(card_meta=meta, policy=policy, repo_root=root):
                            cid_priv = str(meta.get("id") or "").strip()
                            if cid_priv:
                                priv_ids.add(f"{eid_pub}/{cid_priv}")
                                priv_ids.add(f"{ep_d.name}/{cid_priv}")
            except (cs.ArtifactLockedError, cs.ArtifactRedactedError) as exc:
                if _should_skip_locked_scope(exc, exclude_private=True, viewer=eff_viewer):
                    priv_ids.add(ep_d.name)
                    continue
                raise
    out: dict[str, int] = {}
    for k, v in raw_card_hops.items():
        if k in priv_ids:
            continue
        stripped = k[len("card:") :] if k.startswith("card:") else k
        if stripped in priv_ids or any(stripped == p or stripped.startswith(p + "/") for p in priv_ids if p):
            continue
        if ".cns-local" in k or ".eos-local" in k or "/private/" in k.lower():
            continue
        out[k] = v
    return out


def _collect_human_wait_reminders(
    root: Path,
    *,
    exclude_private: bool,
    private_epic_ids: set[str] | None,
    eff_now: float,
    dry_run: bool,
) -> list[dict[str, Any]]:
    """Collect single deduplicated $0 human-wait reminder nudges without nested locks."""
    try:
        try:
            import cns_human_wait as _eos_human_wait  # type: ignore[import-not-found]
        except ImportError:
            from . import cns_human_wait as _eos_human_wait  # type: ignore[no-redef]
        waits = _eos_human_wait.list_active_human_waits(root)
    except Exception:  # noqa: BLE001
        return []

    reminders: list[dict[str, Any]] = []
    priv_ids = private_epic_ids or set()
    for rec in waits:
        eid = str(rec.get("epic_id") or "").strip()
        cid = str(rec.get("card_id") or "").strip()
        if not eid or not cid:
            continue
        if exclude_private and eid in priv_ids:
            continue
        try:
            rem = _eos_human_wait.evaluate_human_wait_reminder(
                root,
                eid,
                cid,
                now_ts=eff_now,
                record_sent=not dry_run,
            )
            if rem.get("should_remind"):
                reminders.append(rem)
        except Exception:  # noqa: BLE001
            continue
    return reminders


def _apply_cyclic_deadlock_guard(
    wake_recs: list[dict[str, Any]],
    suppressed: list[dict[str, Any]],
    *,
    history_events: list[dict[str, Any]],
    repo_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Consult ``cns_control_loops.detect_cyclic_dispatch_deadlock`` to halt cyclic wake loops."""
    if not wake_recs:
        return []
    try:
        try:
            import cns_control_loops as _eos_control_loops  # type: ignore[import-not-found]
        except ImportError:
            from . import cns_control_loops as _eos_control_loops  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return []

    combined_history: list[dict[str, Any]] = list(history_events or ())
    if repo_root is not None:
        try:
            disk_events = _eos_control_loops.collect_dispatch_cycle_history(repo_root)
            if disk_events:
                seen_sigs: set[tuple[str, str, str]] = {
                    (
                        str(e.get("card_id") or e.get("card") or ""),
                        str(e.get("phase") or e.get("event_type") or ""),
                        str(e.get("timestamp") or e.get("ts") or ""),
                    )
                    for e in combined_history
                    if isinstance(e, dict)
                }
                for de in disk_events:
                    sig = (
                        str(de.get("card_id") or ""),
                        str(de.get("phase") or ""),
                        str(de.get("timestamp") or ""),
                    )
                    if sig not in seen_sigs:
                        seen_sigs.add(sig)
                        combined_history.append(de)
        except Exception:  # noqa: BLE001
            pass

    if not combined_history:
        return []

    tripped: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    for rec in wake_recs:
        cid = str(rec.get("card_id") or "").strip()
        if not cid:
            for k in ("card_hop_key", "target_key"):
                raw_k = str(rec.get(k) or "").strip()
                if raw_k.startswith("card:"):
                    raw_k = raw_k[len("card:") :].strip()
                if "/" in raw_k and not raw_k.startswith(("board:", "budget:", "schedule:", "/")):
                    cid = raw_k.rsplit("/", 1)[-1].strip()
                    if cid:
                        break
        if not cid:
            kept.append(rec)
            continue
        try:
            res = _eos_control_loops.detect_cyclic_dispatch_deadlock(combined_history, card_id=cid)
        except Exception:  # noqa: BLE001
            res = {"cyclic_loop_detected": False}
        if res.get("cyclic_loop_detected"):
            tripped.append(res)
            suppressed.append(
                {
                    **rec,
                    "should_wake": False,
                    "gate_allowed": False,
                    "suppressed": True,
                    "gate_reason": "halt_cyclic_deadlock",
                    "suppressed_reason": "halt_cyclic_deadlock",
                    "reason": str(res.get("reason") or "Cyclic dispatch deadlock halted"),
                }
            )
        else:
            kept.append(rec)
    wake_recs[:] = kept
    return tripped


def _detect_halted_cyclic_indices(
    *,
    root: Path,
    wake_recs: list[dict[str, Any]],
    pre_wake_recs: list[dict[str, Any]],
    suppressed: list[dict[str, Any]],
    orig_history: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[int, str]]:
    """Run ``_apply_cyclic_deadlock_guard`` and map halted candidate wakes to ``{event_idx: reason}``."""
    trial_suppressed = list(suppressed)
    cyclic_deadlocks = _apply_cyclic_deadlock_guard(
        wake_recs,
        trial_suppressed,
        history_events=orig_history + events,
        repo_root=root,
    )
    if not cyclic_deadlocks:
        return [], {}
    kept_ids = {rec.get("_event_idx") for rec in wake_recs}
    halted_indices: dict[int, str] = {}
    for rec in pre_wake_recs:
        eidx = rec.get("_event_idx")
        if isinstance(eidx, int) and eidx not in kept_ids:
            halted_indices[eidx] = "Cyclic dispatch deadlock halted"
    for sup_rec in trial_suppressed:
        eidx = sup_rec.get("_event_idx")
        if isinstance(eidx, int) and eidx in halted_indices and sup_rec.get("reason"):
            halted_indices[eidx] = str(sup_rec["reason"])
    return cyclic_deadlocks, halted_indices


def _strip_internal_event_indices(
    *collections: list[dict[str, Any]],
) -> None:
    for seq in collections:
        for rec in seq:
            rec.pop("_event_idx", None)


def _build_reflex_result(
    *,
    root: Path,
    dry_run: bool,
    exclude_private: bool,
    norm_band: str,
    budget_band_allows: bool,
    eff_kill_switch: bool,
    eff_board_paused: bool,
    eff_active_slots: int,
    cfg: dict[str, Any],
    within_slot_cap: bool,
    eff_trust_tier: str,
    global_trusted: bool,
    state_persisted: bool,
    state_corrupt: bool,
    state: dict[str, Any],
    eff_now: float,
    max_wakes_per_min: int,
    gov: dict[str, Any],
    evaluated: list[dict[str, Any]],
    wake_recs: list[dict[str, Any]],
    suppressed: list[dict[str, Any]],
    noops: list[dict[str, Any]],
    inbox_suggestions: list[dict[str, Any]],
    shadow_observations: list[dict[str, Any]],
    config_warnings: list[str],
    private_epic_ids: set[str] | None = None,
    out_of_scope_epic_ids: set[str] | None = None,
    viewer: Any = None,
    schedule_result: dict[str, Any] | None = None,
    human_wait_reminders: list[dict[str, Any]] | None = None,
    cyclic_deadlocks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    active_wakes = [
        float(ts)
        for ts in (state.get("wake_timestamps") or [])
        if not isinstance(ts, bool) and (eff_now - float(ts)) < 60.0
    ]
    visible_card_hops = _redact_card_hops_for_private(
        root,
        dict(state.get("card_hops") or {}),
        exclude_private=exclude_private,
        private_epic_ids=private_epic_ids,
        state_private_keys=state.get("private_keys") or (),
        out_of_scope_epic_ids=out_of_scope_epic_ids,
        viewer=viewer,
    )
    summary = {
        "total_events": len(evaluated),
        "wake_count": len(wake_recs),
        "addressed_count": sum(1 for r in wake_recs if r["classification"] == "addressed"),
        "failed_count": sum(1 for r in wake_recs if r["classification"] == "failed"),
        "approval_count": sum(1 for r in wake_recs if r["classification"] == "approval"),
        "local_noop_count": len(noops),
        "suppressed_count": len(suppressed),
        "inbox_drop_count": len(inbox_suggestions),
        "dedup_suppressed_count": sum(1 for r in suppressed if r.get("deduplicated")),
        "hop_blocked_count": sum(1 for r in suppressed if r.get("gate_reason") == "deny_hop_limit"),
        "cooldown_blocked_count": sum(1 for r in suppressed if r.get("gate_reason") == "deny_cooldown"),
        "untrusted_blocked_count": sum(1 for r in suppressed if r.get("gate_reason") == "deny_untrusted_peer"),
        "budget_blocked_count": sum(1 for r in suppressed if r.get("gate_reason") == "deny_budget_band"),
        "kill_switch_blocked_count": sum(1 for r in suppressed if r.get("gate_reason") == "deny_kill_switch"),
        "board_paused_blocked_count": sum(1 for r in suppressed if r.get("gate_reason") == "deny_board_paused"),
        "slot_cap_blocked_count": sum(1 for r in suppressed if r.get("gate_reason") == "deny_slot_cap"),
        "rate_limited_count": sum(1 for r in suppressed if r.get("gate_reason") == "deny_rate_limit"),
        "decision_blocked_count": sum(1 for r in suppressed if r.get("gate_reason") == "deny_blocked_by_pending_decision"),
        "governance_blocked_count": sum(
            1
            for r in suppressed
            if str(r.get("gate_reason") or "") in ("deny_governance_freeze", "deny_governance_fail_closed", "deny_policy_rule", "block_hold_for_human", "block_require_cosign")
        ),
        "shadow_observed_count": len(shadow_observations),
        "human_wait_reminder_count": len(human_wait_reminders or ()),
        "cyclic_deadlock_count": len(cyclic_deadlocks or ()),
        "external_event_wake_count": sum(1 for r in noops if r.get("event_type") == "external_event_wake"),
        "llm_tokens_used": 0,
    }

    res: dict[str, Any] = {
        "ok": not state_corrupt and not bool(gov.get("fail_closed", False)),
        "dry_run": bool(dry_run),
        "exclude_private": bool(exclude_private),
        "budget_band": norm_band or "unknown",
        "budget_band_allows": budget_band_allows,
        "kill_switch_active": eff_kill_switch,
        "board_paused": eff_board_paused,
        "active_slots": eff_active_slots,
        "slot_cap": cfg["slot_cap"],
        "within_slot_cap": within_slot_cap,
        "trust_tier": eff_trust_tier,
        "trust_tier_trusted": global_trusted,
        "max_reflex_hops": cfg["max_reflex_hops"],
        "cooldown_seconds": cfg["cooldown_seconds"],
        "max_reflex_wakes_per_minute": max_wakes_per_min,
        "wakes_in_last_minute": len(active_wakes),
        "remaining_wakes_in_minute": max(0, max_wakes_per_min - len(active_wakes)),
        "mandate_epoch": int(gov.get("mandate_epoch") or 1),
        "governance_frozen": bool(gov.get("autopilot_frozen", False)),
        "shadow_mode": bool(gov.get("shadow_mode", False)),
        "fail_closed": bool(gov.get("fail_closed", False)),
        "llm_tokens_used": 0,
        "state_path": REFLEX_STATE_REL_PATH,
        "state_persisted": state_persisted,
        "state_corrupt": state_corrupt,
        "card_hops": visible_card_hops,
        "events": evaluated,
        "wake_recommendations": wake_recs,
        "suppressed_events": suppressed,
        "local_noops": noops,
        "inbox_suggestions": inbox_suggestions,
        "shadow_observations": shadow_observations,
        "human_wait_reminders": list(human_wait_reminders or ()),
        "cyclic_deadlocks_detected": list(cyclic_deadlocks or ()),
        "summary": summary,
        "config_warnings": config_warnings,
    }
    if schedule_result is not None:
        res["schedule_result"] = schedule_result
    return res


def evaluate_reflexes(
    repo_root: Path | str,
    *,
    epic_dir: Path | str | None = None,
    dry_run: bool = True,
    exclude_private: bool = False,
    budget_band: str = "green",
    kill_switch_active: bool = False,
    board_paused: bool = False,
    active_slots: int = 0,
    trust_tier: str = "trusted_owner",
    event_overrides: list[dict[str, Any]] | None = None,
    now: float | None = None,
    enforce_wake_rate_limit: bool | None = None,
    viewer: Any = None,
) -> dict[str, Any]:
    """Evaluate local ``$0`` reflexes against repo/board/card/budget events.

    Never makes LLM or network calls, never acquires nested ``epic_lock`` /
    ``board_lock`` / ``mandate_lock``, and never auto-executes human-only/owner
    approvals. When ``dry_run=True`` (default), performs read-only inspection
    without creating or mutating ``.eos-local/reflex_state.json``.
    """
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.from_exclude_private(bool(exclude_private))
    idx_viewer = viewer if viewer is not None else cs.ViewerContext.from_exclude_private(False)
    out_of_scope_epic_ids: set[str] = set()
    root = _resolve_repo_root(repo_root)
    eff_now = float(now) if now is not None else time.time()
    cfg, rules, config_warnings = _load_reflex_config(root, viewer=eff_viewer)
    rules_by_event: dict[str, dict[str, Any]] = {}
    for r in rules:
        et = str(r.get("event_type") or "")
        if et and et not in rules_by_event:
            rules_by_event[et] = r

    norm_band = str(budget_band or "").strip().lower()
    budget_band_allows = norm_band in ALLOWING_BUDGET_BANDS
    eff_kill_switch = bool(kill_switch_active) or _is_kill_switch_active_on_disk(root)
    eff_board_paused = bool(board_paused) or _is_board_paused_on_disk(root)

    slot_arg = 0 if isinstance(active_slots, bool) else max(0, int(active_slots))
    eff_active_slots = max(slot_arg, _count_managed_autopilot_slots_on_disk(root))
    remaining_slots = max(0, cfg["slot_cap"] - eff_active_slots)
    within_slot_cap = remaining_slots > 0

    eff_trust_tier = str(trust_tier or "").strip() or "unverified_peer"
    global_trusted = _is_trust_tier_trusted(eff_trust_tier)

    policy = cns_privacy.load_privacy_policy(root)
    configured_streams = cns_privacy._load_all_configured_streams(root)
    _cards_list, all_cards_by_id, private_epic_ids = _collect_repo_cards_index(
        root,
        epic_dir=epic_dir,
        exclude_private=False,
        policy=policy,
        configured_streams=configured_streams,
        viewer=idx_viewer,
        out_of_scope_epic_ids=out_of_scope_epic_ids,
    )

    if event_overrides is not None:
        raw_events: list[dict[str, Any]] = []
        for idx, item in enumerate(event_overrides):
            norm_ev = _normalize_override_event(item, idx)
            if norm_ev is None:
                continue
            ev_priv = _is_event_private(
                norm_ev,
                root=root,
                policy=policy,
                private_epic_ids=private_epic_ids,
            )
            norm_ev["private"] = ev_priv
            if exclude_private and ev_priv:
                continue
            raw_events.append(norm_ev)
    else:
        raw_events, scan_priv_ids = _collect_repo_events(
            root,
            epic_dir=epic_dir,
            exclude_private=exclude_private,
            budget_band=norm_band,
            stale_claim_seconds=cfg["stale_claim_seconds"],
            now_ts=eff_now,
            policy=policy,
            configured_streams=configured_streams,
            viewer=eff_viewer,
            out_of_scope_epic_ids=out_of_scope_epic_ids,
        )
        private_epic_ids |= scan_priv_ids

    gov, max_wakes_per_min, event_blockers, event_policy_blocks = _prepare_governance_and_blockers(
        root,
        raw_events=raw_events,
        rules_by_event=rules_by_event,
        cfg=cfg,
        eff_now=eff_now,
        all_cards_by_id=all_cards_by_id,
        epic_dir=epic_dir,
    )
    gov_frozen = bool(gov.get("autopilot_frozen", False))
    gov_fail_closed = bool(gov.get("fail_closed", False))
    gov_shadow_mode = bool(gov.get("shadow_mode", False))
    if enforce_wake_rate_limit is None:
        eff_enforce_rate = bool(cfg.get("explicit_wake_rate_configured")) or bool(gov.get("configured"))
    else:
        eff_enforce_rate = bool(enforce_wake_rate_limit)

    state_corrupt = False
    state_persisted = False

    if dry_run:
        state, _exists, state_corrupt, _mode_ok = _load_reflex_state_readonly(root)
        orig_history = list(state.get("dedup_history") or [])
        evaluated, wake_recs, suppressed, noops = _evaluate_events_against_state(
            events=raw_events,
            rules_by_event=rules_by_event,
            cfg=cfg,
            state=state,
            state_corrupt=state_corrupt,
            eff_now=eff_now,
            eff_kill_switch=eff_kill_switch,
            eff_board_paused=eff_board_paused,
            budget_band_allows=budget_band_allows,
            global_trust_tier_trusted=global_trusted,
            remaining_slots=remaining_slots,
            mutate_state=False,
            enforce_wake_rate_limit=eff_enforce_rate,
            max_wakes_per_min=max_wakes_per_min,
            gov_frozen=gov_frozen,
            gov_fail_closed=gov_fail_closed,
            gov_shadow_mode=gov_shadow_mode,
            event_blockers=event_blockers,
            event_policy_blocks=event_policy_blocks,
        )
        cyclic_deadlocks, halted_indices = _detect_halted_cyclic_indices(
            root=root,
            wake_recs=wake_recs,
            pre_wake_recs=list(wake_recs),
            suppressed=suppressed,
            orig_history=orig_history,
            events=raw_events,
        )
        if halted_indices:
            evaluated, wake_recs, suppressed, noops = _evaluate_events_against_state(
                events=raw_events,
                rules_by_event=rules_by_event,
                cfg=cfg,
                state=state,
                state_corrupt=state_corrupt,
                eff_now=eff_now,
                eff_kill_switch=eff_kill_switch,
                eff_board_paused=eff_board_paused,
                budget_band_allows=budget_band_allows,
                global_trust_tier_trusted=global_trusted,
                remaining_slots=remaining_slots,
                mutate_state=False,
                enforce_wake_rate_limit=eff_enforce_rate,
                max_wakes_per_min=max_wakes_per_min,
                gov_frozen=gov_frozen,
                gov_fail_closed=gov_fail_closed,
                gov_shadow_mode=gov_shadow_mode,
                event_blockers=event_blockers,
                event_policy_blocks=event_policy_blocks,
                cyclic_halted_indices=halted_indices,
            )
        _strip_internal_event_indices(evaluated, wake_recs, suppressed, noops)
    else:
        with _reflex_state_lock(root):
            state, _exists, state_corrupt, _mode_ok = _load_reflex_state_readonly(root)
            orig_history = list(state.get("dedup_history") or [])
            trial_state = copy.deepcopy(state)
            evaluated, wake_recs, suppressed, noops = _evaluate_events_against_state(
                events=raw_events,
                rules_by_event=rules_by_event,
                cfg=cfg,
                state=trial_state,
                state_corrupt=state_corrupt,
                eff_now=eff_now,
                eff_kill_switch=eff_kill_switch,
                eff_board_paused=eff_board_paused,
                budget_band_allows=budget_band_allows,
                global_trust_tier_trusted=global_trusted,
                remaining_slots=remaining_slots,
                mutate_state=not state_corrupt,
                enforce_wake_rate_limit=eff_enforce_rate,
                max_wakes_per_min=max_wakes_per_min,
                gov_frozen=gov_frozen,
                gov_fail_closed=gov_fail_closed,
                gov_shadow_mode=gov_shadow_mode,
                event_blockers=event_blockers,
                event_policy_blocks=event_policy_blocks,
            )
            cyclic_deadlocks, halted_indices = _detect_halted_cyclic_indices(
                root=root,
                wake_recs=wake_recs,
                pre_wake_recs=list(wake_recs),
                suppressed=suppressed,
                orig_history=orig_history,
                events=raw_events,
            )
            if halted_indices:
                evaluated, wake_recs, suppressed, noops = _evaluate_events_against_state(
                    events=raw_events,
                    rules_by_event=rules_by_event,
                    cfg=cfg,
                    state=state,
                    state_corrupt=state_corrupt,
                    eff_now=eff_now,
                    eff_kill_switch=eff_kill_switch,
                    eff_board_paused=eff_board_paused,
                    budget_band_allows=budget_band_allows,
                    global_trust_tier_trusted=global_trusted,
                    remaining_slots=remaining_slots,
                    mutate_state=not state_corrupt,
                    enforce_wake_rate_limit=eff_enforce_rate,
                    max_wakes_per_min=max_wakes_per_min,
                    gov_frozen=gov_frozen,
                    gov_fail_closed=gov_fail_closed,
                    gov_shadow_mode=gov_shadow_mode,
                    event_blockers=event_blockers,
                    event_policy_blocks=event_policy_blocks,
                    cyclic_halted_indices=halted_indices,
                )
            else:
                state = trial_state
            _strip_internal_event_indices(evaluated, wake_recs, suppressed, noops)
            if not state_corrupt:
                _save_reflex_state(root, state)
                state_persisted = True

    shadow_observations = (
        _emit_shadow_observations(root, evaluated=evaluated, eff_now=eff_now, dry_run=dry_run)
        if gov_shadow_mode
        else []
    )
    inbox_suggestions = _process_inbox_suggestions(
        root,
        raw_events=raw_events,
        cfg=cfg,
        configured_streams=configured_streams,
        exclude_private=exclude_private,
        dry_run=dry_run,
    )
    human_wait_reminders = _collect_human_wait_reminders(
        root,
        exclude_private=exclude_private,
        private_epic_ids=private_epic_ids,
        eff_now=eff_now,
        dry_run=dry_run,
    )

    result = _build_reflex_result(
        root=root,
        dry_run=dry_run,
        exclude_private=exclude_private,
        norm_band=norm_band,
        budget_band_allows=budget_band_allows,
        eff_kill_switch=eff_kill_switch,
        eff_board_paused=eff_board_paused,
        eff_active_slots=eff_active_slots,
        cfg=cfg,
        within_slot_cap=within_slot_cap,
        eff_trust_tier=eff_trust_tier,
        global_trusted=global_trusted,
        state_persisted=state_persisted,
        state_corrupt=state_corrupt,
        state=state,
        eff_now=eff_now,
        max_wakes_per_min=max_wakes_per_min,
        gov=gov,
        evaluated=evaluated,
        wake_recs=wake_recs,
        suppressed=suppressed,
        noops=noops,
        inbox_suggestions=inbox_suggestions,
        shadow_observations=shadow_observations,
        config_warnings=config_warnings,
        private_epic_ids=private_epic_ids,
        out_of_scope_epic_ids=out_of_scope_epic_ids,
        viewer=eff_viewer,
        human_wait_reminders=human_wait_reminders,
        cyclic_deadlocks=cyclic_deadlocks,
    )
    try:
        try:
            import cns_scale_advisor as _cns_sa  # noqa: PLC0415
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_scale_advisor as _cns_sa  # type: ignore[no-redef]  # noqa: PLC0415
        auto_adapt_res = _cns_sa.evaluate_and_apply_scale_auto_adapt(
            root,
            viewer=eff_viewer,
            now_epoch=eff_now,
            dry_run=bool(dry_run),
            kill_switch_active=bool(eff_kill_switch),
        )
        if isinstance(result, dict):
            result["scale_auto_adapt"] = auto_adapt_res
    except Exception:  # noqa: BLE001 - auto-adapt never breaks reflex evaluation
        pass
    return result


def reflex_tick(
    repo_root: Path | str,
    *,
    events: Iterable[dict[str, Any]] = (),
    cards: Iterable[dict[str, Any]] | None = None,
    now_utc: datetime | str | int | float | None = None,
    dry_run: bool = False,
    epic_dir: Path | str | None = None,
    exclude_private: bool = False,
    budget_band: str = "green",
    kill_switch_active: bool = False,
    board_paused: bool = False,
    active_slots: int = 0,
    trust_tier: str = "trusted_owner",
    viewer: Any = None,
) -> dict[str, Any]:
    """Run one Watch-and-Act reflex tick (v1.9.0).

    Supports ``cron_tick`` (via ``cns_triggers.evaluate_card_schedules()``),
    ``github_issue_opened``, ``github_discussion_opened``, ``email_intake_drop``,
    ``decision_pending``, and ``decision_resolved`` alongside all v1.7/v1.8
    events. Always enforces:
      - Partitioned ``card_hops`` (``card:<epic_id>/<card_id>``).
      - Global rolling 60s wakes/min token bucket (default 5, downward-only
        via ``cns_mandates.load_effective_governance()`` / ``master_policy.yaml``).
      - Governance freeze / shadow_mode / fail_closed / mandate_epoch.
      - Pending ``DEC-*`` decision & inbox quarantine suppression.
    """
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.from_exclude_private(bool(exclude_private))
    idx_viewer = viewer if viewer is not None else cs.ViewerContext.from_exclude_private(False)
    out_of_scope_epic_ids: set[str] = set()
    root = _resolve_repo_root(repo_root)
    eff_now_dt = cns_triggers._coerce_utc_datetime(now_utc, default_now=True)
    eff_now = eff_now_dt.timestamp()

    cfg, rules, config_warnings = _load_reflex_config(root, viewer=eff_viewer)
    rules_by_event: dict[str, dict[str, Any]] = {}
    for r in rules:
        et = str(r.get("event_type") or "")
        if et and et not in rules_by_event:
            rules_by_event[et] = r

    norm_band = str(budget_band or "").strip().lower()
    budget_band_allows = norm_band in ALLOWING_BUDGET_BANDS
    eff_kill_switch = bool(kill_switch_active) or _is_kill_switch_active_on_disk(root)
    eff_board_paused = bool(board_paused) or _is_board_paused_on_disk(root)

    slot_arg = 0 if isinstance(active_slots, bool) else max(0, int(active_slots))
    eff_active_slots = max(slot_arg, _count_managed_autopilot_slots_on_disk(root))
    remaining_slots = max(0, cfg["slot_cap"] - eff_active_slots)
    within_slot_cap = remaining_slots > 0

    eff_trust_tier = str(trust_tier or "").strip() or "unverified_peer"
    global_trusted = _is_trust_tier_trusted(eff_trust_tier)

    policy = cns_privacy.load_privacy_policy(root)
    configured_streams = cns_privacy._load_all_configured_streams(root)

    repo_cards, all_cards_by_id, private_epic_ids = _collect_repo_cards_index(
        root,
        epic_dir=epic_dir,
        exclude_private=False,
        policy=policy,
        configured_streams=configured_streams,
        viewer=idx_viewer,
        out_of_scope_epic_ids=out_of_scope_epic_ids,
    )

    explicit_events_list = list(events)
    if cards is not None:
        cards_for_cron = [_card_to_dict(c) for c in cards]
        for cdict in cards_for_cron:
            cid = str(cdict.get("id") or cdict.get("card_id") or "").strip()
            eid = str(cdict.get("epic_id") or cdict.get("epic") or "").strip()
            if cid:
                if eid:
                    all_cards_by_id[f"{eid}/{cid}"] = cdict
                all_cards_by_id.setdefault(cid, cdict)
    else:
        cards_for_cron = repo_cards

    # Evaluate coalescing UTC card schedules OUTSIDE _reflex_state_lock.
    schedule_result: dict[str, Any] | None = None
    has_cron_pulse = any(
        isinstance(ev, dict) and str(ev.get("event_type") or "").strip() == "cron_tick"
        for ev in explicit_events_list
    )
    should_eval_cards_cron = (cards is not None) or (not explicit_events_list) or has_cron_pulse

    raw_events: list[dict[str, Any]] = []
    if should_eval_cards_cron and cards_for_cron:
        schedule_result = cns_triggers.evaluate_card_schedules(
            root,
            cards_for_cron,
            now_utc=eff_now_dt,
            record=not dry_run,
        )
        for due_item in schedule_result.get("due_schedules") or []:
            eid = str(due_item.get("epic_id") or "").strip()
            cid = str(due_item.get("card_id") or "").strip()
            sched_id = str(due_item.get("schedule_id") or "").strip()
            tick_iso = str(due_item.get("scheduled_tick_utc") or "")
            card_meta = (
                all_cards_by_id.get(f"{eid}/{cid}")
                or all_cards_by_id.get(cid)
                or {}
            )
            cron_ev: dict[str, Any] = {
                **card_meta,
                "event_type": "cron_tick",
                "event_id": f"cron:{sched_id}:{tick_iso}",
                "epic_id": eid,
                "card_id": cid,
                "card_path": str(due_item.get("card_path") or card_meta.get("_card_path") or ""),
                "schedule_id": sched_id,
                "scheduled_tick_utc": tick_iso,
                "coalesced": bool(due_item.get("coalesced", False)),
                "target_key": f"{eid}/{cid}" if eid and cid else (cid or sched_id),
                "chain_id": canonical_card_hop_key(eid, cid) or sched_id,
                "dedup_key": f"cron:{sched_id}:{tick_iso}",
                "summary": f"Coalesced cron_tick due for {sched_id} at {tick_iso}",
            }
            norm_cron = _normalize_override_event(cron_ev, len(raw_events))
            if norm_cron is not None:
                is_triage = bool(card_meta.get("_is_triage_inbox")) or _is_triage_or_intake_meta(norm_cron)
                norm_cron["trust_tier"] = _resolve_card_trust_tier(norm_cron, is_triage_inbox=is_triage)
                ev_priv = _is_event_private(
                    norm_cron,
                    root=root,
                    policy=policy,
                    private_epic_ids=private_epic_ids,
                )
                norm_cron["private"] = ev_priv
                if not (exclude_private and ev_priv):
                    raw_events.append(norm_cron)

    if explicit_events_list:
        explicit_ext_tokens: set[str] = set()
        for idx, item in enumerate(explicit_events_list):
            if not isinstance(item, dict):
                continue
            ev_type = str(
                item.get("event_type") or item.get("type") or item.get("rule_id") or item.get("kind") or ""
            ).strip()
            if ev_type == "external_event":
                for tok_field in ("token", "external_event", "event_token", "tokens"):
                    raw_tok_val = item.get(tok_field)
                    if raw_tok_val is not None:
                        explicit_ext_tokens |= cns_triggers._normalize_received_external_events(raw_tok_val)
                if not item.get("card_id") and not item.get("target_key") and not item.get("target"):
                    # Bare external_event pulse is handled directly by deterministic card matching below
                    continue
            if ev_type == "cron_tick":
                if "schedule" in item and item.get("schedule") is not None:
                    inline_sched = cns_triggers.evaluate_card_schedules(
                        root,
                        [item],
                        now_utc=eff_now_dt,
                        record=not dry_run,
                    )
                    if schedule_result is None:
                        schedule_result = inline_sched
                    due_list = inline_sched.get("due_schedules") or []
                    if not due_list:
                        continue
                    due0 = due_list[0]
                    merged_cron = {
                        **item,
                        "event_id": str(item.get("event_id") or f"cron:{due0['schedule_id']}:{due0['scheduled_tick_utc']}"),
                        "scheduled_tick_utc": due0["scheduled_tick_utc"],
                        "coalesced": bool(due0.get("coalesced", False)),
                        "dedup_key": str(item.get("dedup_key") or f"cron:{due0['schedule_id']}:{due0['scheduled_tick_utc']}"),
                    }
                    norm_ev = _normalize_override_event(merged_cron, idx)
                elif not item.get("card_id") and not item.get("target_key") and not item.get("target"):
                    # Bare cron_tick pulse merely triggered scheduled card evaluation above
                    continue
                else:
                    norm_ev = _normalize_override_event(item, idx)
            else:
                norm_ev = _normalize_override_event(item, idx)

            if norm_ev is None:
                continue
            ev_priv = _is_event_private(
                norm_ev,
                root=root,
                policy=policy,
                private_epic_ids=private_epic_ids,
            )
            norm_ev["private"] = ev_priv
            if exclude_private and ev_priv:
                continue
            raw_events.append(norm_ev)

        if explicit_ext_tokens and cards_for_cron:
            merged_ext_tokens = set(explicit_ext_tokens)
            if not exclude_private:
                try:
                    persisted_ext = cns_triggers.load_external_events(root, viewer=eff_viewer)
                    if isinstance(persisted_ext, dict):
                        merged_ext_tokens |= set(persisted_ext.keys())
                except Exception:  # noqa: BLE001
                    pass
            ext_seen_uids: set[str] = set()
            for card_meta in cards_for_cron:
                if not isinstance(card_meta, dict):
                    continue
                wo = card_meta.get("wake_on")
                if not isinstance(wo, dict) or "external_event" not in wo:
                    continue
                eid = str(card_meta.get("epic_id") or card_meta.get("epic") or "").strip()
                cid = str(card_meta.get("id") or card_meta.get("card_id") or "").strip()
                if eid in out_of_scope_epic_ids:
                    continue
                ev_priv = _is_event_private(
                    {
                        **card_meta,
                        "epic_id": eid,
                        "card_id": cid,
                        "card_path": str(card_meta.get("_card_path") or card_meta.get("card_path") or ""),
                    },
                    root=root,
                    policy=policy,
                    private_epic_ids=private_epic_ids,
                )
                if exclude_private and ev_priv:
                    continue
                uid = f"{eid}/{cid}" if (eid and cid) else (cid or eid)
                if uid and uid in ext_seen_uids:
                    continue
                ext_res = cns_triggers.evaluate_wake_on(
                    card_meta,
                    repo_root=root,
                    epic_id=eid,
                    today=eff_now_dt.date(),
                    exclude_private=exclude_private,
                    viewer=eff_viewer,
                    received_events=merged_ext_tokens,
                )
                if ext_res.get("decision") == "surface_ready_to_wake" and ext_res.get("wake_reason") in (
                    "external_event",
                    "snooze_expired",
                ):
                    if uid:
                        ext_seen_uids.add(uid)
                    is_triage = bool(card_meta.get("_is_triage_inbox")) or _is_triage_or_intake_meta(card_meta)
                    card_tier = _resolve_card_trust_tier(card_meta, is_triage_inbox=is_triage)
                    if _evaluate_card_quarantine_for_coding_worker(
                        card_meta,
                        is_triage_inbox=is_triage,
                        trust_tier=card_tier,
                    ) != "allow_dispatch":
                        continue
                    ext_ev: dict[str, Any] = {
                        "event_type": "external_event_wake",
                        "epic_id": eid,
                        "card_id": cid,
                        "card_path": str(card_meta.get("_card_path") or card_meta.get("card_path") or ""),
                        "private": ev_priv,
                        "trust_tier": card_tier,
                        "target_key": uid,
                        "chain_id": f"wake_on:{uid}",
                        "dedup_key": f"external_event_wake:{uid}:{ext_res.get('summary') or ''}",
                        "summary": str(ext_res.get("summary") or f"external_event wake for {uid}"),
                        "wake_reason": ext_res.get("wake_reason"),
                        "external_event_gate_decision": ext_res.get("external_event_gate_decision"),
                        "external_events_matched": list(ext_res.get("external_events_matched") or ()),
                        "matched_conditions": list(ext_res.get("matched_conditions") or ()),
                        "consumes_llm_wake_budget": False,
                        "cost_usd": 0.0,
                    }
                    raw_events.append(ext_ev)
    elif cards is None:
        scanned_events, scan_priv_ids = _collect_repo_events(
            root,
            epic_dir=epic_dir,
            exclude_private=exclude_private,
            budget_band=norm_band,
            stale_claim_seconds=cfg["stale_claim_seconds"],
            now_ts=eff_now,
            policy=policy,
            configured_streams=configured_streams,
            viewer=eff_viewer,
            out_of_scope_epic_ids=out_of_scope_epic_ids,
        )
        private_epic_ids |= scan_priv_ids
        raw_events.extend(scanned_events)

    gov, max_wakes_per_min, event_blockers, event_policy_blocks = _prepare_governance_and_blockers(
        root,
        raw_events=raw_events,
        rules_by_event=rules_by_event,
        cfg=cfg,
        eff_now=eff_now,
        all_cards_by_id=all_cards_by_id,
        epic_dir=epic_dir,
    )
    gov_frozen = bool(gov.get("autopilot_frozen", False))
    gov_fail_closed = bool(gov.get("fail_closed", False))
    gov_shadow_mode = bool(gov.get("shadow_mode", False))

    state_corrupt = False
    state_persisted = False

    if dry_run:
        state, _exists, state_corrupt, _mode_ok = _load_reflex_state_readonly(root)
        orig_history = list(state.get("dedup_history") or [])
        evaluated, wake_recs, suppressed, noops = _evaluate_events_against_state(
            events=raw_events,
            rules_by_event=rules_by_event,
            cfg=cfg,
            state=state,
            state_corrupt=state_corrupt,
            eff_now=eff_now,
            eff_kill_switch=eff_kill_switch,
            eff_board_paused=eff_board_paused,
            budget_band_allows=budget_band_allows,
            global_trust_tier_trusted=global_trusted,
            remaining_slots=remaining_slots,
            mutate_state=False,
            enforce_wake_rate_limit=True,
            max_wakes_per_min=max_wakes_per_min,
            gov_frozen=gov_frozen,
            gov_fail_closed=gov_fail_closed,
            gov_shadow_mode=gov_shadow_mode,
            event_blockers=event_blockers,
            event_policy_blocks=event_policy_blocks,
        )
        cyclic_deadlocks, halted_indices = _detect_halted_cyclic_indices(
            root=root,
            wake_recs=wake_recs,
            pre_wake_recs=list(wake_recs),
            suppressed=suppressed,
            orig_history=orig_history,
            events=raw_events,
        )
        if halted_indices:
            evaluated, wake_recs, suppressed, noops = _evaluate_events_against_state(
                events=raw_events,
                rules_by_event=rules_by_event,
                cfg=cfg,
                state=state,
                state_corrupt=state_corrupt,
                eff_now=eff_now,
                eff_kill_switch=eff_kill_switch,
                eff_board_paused=eff_board_paused,
                budget_band_allows=budget_band_allows,
                global_trust_tier_trusted=global_trusted,
                remaining_slots=remaining_slots,
                mutate_state=False,
                enforce_wake_rate_limit=True,
                max_wakes_per_min=max_wakes_per_min,
                gov_frozen=gov_frozen,
                gov_fail_closed=gov_fail_closed,
                gov_shadow_mode=gov_shadow_mode,
                event_blockers=event_blockers,
                event_policy_blocks=event_policy_blocks,
                cyclic_halted_indices=halted_indices,
            )
        _strip_internal_event_indices(evaluated, wake_recs, suppressed, noops)
    else:
        with _reflex_state_lock(root):
            state, _exists, state_corrupt, _mode_ok = _load_reflex_state_readonly(root)
            orig_history = list(state.get("dedup_history") or [])
            trial_state = copy.deepcopy(state)
            evaluated, wake_recs, suppressed, noops = _evaluate_events_against_state(
                events=raw_events,
                rules_by_event=rules_by_event,
                cfg=cfg,
                state=trial_state,
                state_corrupt=state_corrupt,
                eff_now=eff_now,
                eff_kill_switch=eff_kill_switch,
                eff_board_paused=eff_board_paused,
                budget_band_allows=budget_band_allows,
                global_trust_tier_trusted=global_trusted,
                remaining_slots=remaining_slots,
                mutate_state=not state_corrupt,
                enforce_wake_rate_limit=True,
                max_wakes_per_min=max_wakes_per_min,
                gov_frozen=gov_frozen,
                gov_fail_closed=gov_fail_closed,
                gov_shadow_mode=gov_shadow_mode,
                event_blockers=event_blockers,
                event_policy_blocks=event_policy_blocks,
            )
            cyclic_deadlocks, halted_indices = _detect_halted_cyclic_indices(
                root=root,
                wake_recs=wake_recs,
                pre_wake_recs=list(wake_recs),
                suppressed=suppressed,
                orig_history=orig_history,
                events=raw_events,
            )
            if halted_indices:
                evaluated, wake_recs, suppressed, noops = _evaluate_events_against_state(
                    events=raw_events,
                    rules_by_event=rules_by_event,
                    cfg=cfg,
                    state=state,
                    state_corrupt=state_corrupt,
                    eff_now=eff_now,
                    eff_kill_switch=eff_kill_switch,
                    eff_board_paused=eff_board_paused,
                    budget_band_allows=budget_band_allows,
                    global_trust_tier_trusted=global_trusted,
                    remaining_slots=remaining_slots,
                    mutate_state=not state_corrupt,
                    enforce_wake_rate_limit=True,
                    max_wakes_per_min=max_wakes_per_min,
                    gov_frozen=gov_frozen,
                    gov_fail_closed=gov_fail_closed,
                    gov_shadow_mode=gov_shadow_mode,
                    event_blockers=event_blockers,
                    event_policy_blocks=event_policy_blocks,
                    cyclic_halted_indices=halted_indices,
                )
            else:
                state = trial_state
            _strip_internal_event_indices(evaluated, wake_recs, suppressed, noops)
            if not state_corrupt:
                _save_reflex_state(root, state)
                state_persisted = True

    shadow_observations = (
        _emit_shadow_observations(root, evaluated=evaluated, eff_now=eff_now, dry_run=dry_run)
        if gov_shadow_mode
        else []
    )
    inbox_suggestions = _process_inbox_suggestions(
        root,
        raw_events=raw_events,
        cfg=cfg,
        configured_streams=configured_streams,
        exclude_private=exclude_private,
        dry_run=dry_run,
    )
    human_wait_reminders = _collect_human_wait_reminders(
        root,
        exclude_private=exclude_private,
        private_epic_ids=private_epic_ids,
        eff_now=eff_now,
        dry_run=dry_run,
    )

    return _build_reflex_result(
        root=root,
        dry_run=dry_run,
        exclude_private=exclude_private,
        norm_band=norm_band,
        budget_band_allows=budget_band_allows,
        eff_kill_switch=eff_kill_switch,
        eff_board_paused=eff_board_paused,
        eff_active_slots=eff_active_slots,
        cfg=cfg,
        within_slot_cap=within_slot_cap,
        eff_trust_tier=eff_trust_tier,
        global_trusted=global_trusted,
        state_persisted=state_persisted,
        state_corrupt=state_corrupt,
        state=state,
        eff_now=eff_now,
        max_wakes_per_min=max_wakes_per_min,
        gov=gov,
        evaluated=evaluated,
        wake_recs=wake_recs,
        suppressed=suppressed,
        noops=noops,
        inbox_suggestions=inbox_suggestions,
        shadow_observations=shadow_observations,
        config_warnings=config_warnings,
        private_epic_ids=private_epic_ids,
        out_of_scope_epic_ids=out_of_scope_epic_ids,
        viewer=eff_viewer,
        schedule_result=schedule_result,
        human_wait_reminders=human_wait_reminders,
        cyclic_deadlocks=cyclic_deadlocks,
    )


def get_reflex_status(
    repo_root: Path | str,
    *,
    exclude_private: bool = False,
    viewer: Any = None,
) -> dict[str, Any]:
    """Return read-only `$0` reflex status, config bounds, and bounded state summary."""
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.from_exclude_private(bool(exclude_private))
    root = _resolve_repo_root(repo_root)
    cfg, rules, config_warnings = _load_reflex_config(root, viewer=eff_viewer)
    state, exists, corrupt, mode_ok = _load_reflex_state_readonly(root)
    kill_switch_active = _is_kill_switch_active_on_disk(root)
    board_paused = _is_board_paused_on_disk(root)
    now_ts = time.time()
    gov = cns_mandates.load_effective_governance(root, now_ts=now_ts)
    max_wakes_per_min = _resolve_effective_max_wakes_per_minute(cfg=cfg, gov=gov)

    raw_hist = list(state.get("dedup_history") or [])
    raw_card_hops = dict(state.get("card_hops") or {})
    raw_hops = dict(state.get("hop_counts") or {})
    raw_cd = dict(state.get("last_fired_at") or {})
    raw_wakes = [
        float(ts)
        for ts in (state.get("wake_timestamps") or [])
        if not isinstance(ts, bool) and (now_ts - float(ts)) < 60.0
    ]
    sc_ok, sidecar_scopes = _load_sidecar_scope_map_readonly(root)
    if not sc_ok:
        config_warnings = [*config_warnings, "sidecar_scope_map_invalid"]
        visible_hist: list[dict[str, Any]] = []
        visible_card_hops: dict[str, Any] = {}
        visible_hops: dict[str, Any] = {}
        visible_cd: dict[str, Any] = {}
    else:
        out_of_scope_prefixes: set[str] = set()
        out_of_scope_card_uids: set[str] = set()
        oos_cids: set[str] = set()
        vis_cids: set[str] = set()
        private_prefixes: set[str] = set()
        priv_cids: set[str] = set()
        vis_nonpriv_cids: set[str] = set()
        vis_card_uids: set[str] = set()
        vis_ep_ids: set[str] = set()
        vis_iso_card_uids: set[str] = set()
        vis_iso_ep_ids: set[str] = set()
        vis_iso_card_scopes: dict[str, str] = {}
        vis_iso_ep_scopes: dict[str, str] = {}
        need_scope_filter = bool(exclude_private or viewer is not None)
        if need_scope_filter:
            policy = cns_privacy.load_privacy_policy(root)
            configured_streams = cns_privacy._load_all_configured_streams(root)

            def _record_work_dir_stems(
                ep_d: Path,
                ep_names: tuple[str, ...],
                *,
                mark_oos: bool,
                mark_priv: bool,
            ) -> None:
                try:
                    wdir = cns_config.resolve_epic_meta_dir(ep_d) / "work"
                    if wdir.is_symlink() or not wdir.is_dir():
                        return
                    for cf in sorted(wdir.glob("*.md")):
                        if cf.is_symlink() or not cf.is_file():
                            continue
                        cid_s = cf.stem.strip()
                        if not cid_s:
                            continue
                        if mark_oos:
                            oos_cids.add(cid_s)
                            for en in ep_names:
                                if en:
                                    uid_s = f"{en}/{cid_s}"
                                    out_of_scope_card_uids.add(uid_s)
                                    out_of_scope_prefixes.add(uid_s)
                        if mark_priv:
                            priv_cids.add(cid_s)
                            for en in ep_names:
                                if en:
                                    private_prefixes.add(f"{en}/{cid_s}")
                except OSError:
                    return

            discovered_ep_dirs = list(cns_triggers._discover_epic_dirs(root, configured_streams, policy))
            status_mnt_ok, status_mount_roots = _load_mount_scope_roots(root)
            status_root_res = root.resolve()
            known_ep_rels_status: set[str] = set()
            for _ed in discovered_ep_dirs:
                try:
                    _er = _ed.resolve()
                    if _er.is_relative_to(root):
                        known_ep_rels_status.add(_er.relative_to(root).as_posix())
                except OSError:
                    continue

            # Seed out-of-scope and private scopes directly from merged sidecar map
            # (covers bare <ep_rel>, EPIC.md, deleted cards, or legacy _eos/_cns paths not discovered on disk).
            _seed_ep_scopes: dict[str, str] = {}
            _seed_card_scopes: dict[str, tuple[str, str, str]] = {}
            for _sk, _sv in sidecar_scopes.items():
                _parsed = _parse_sidecar_scope_key(_sk, known_epic_rels=known_ep_rels_status)
                if _parsed is None:
                    continue
                _kind, _ep_tok, _val_tok = _parsed
                if _kind == "epic":
                    for _tok in (_ep_tok, _val_tok):
                        if _tok:
                            _prev = _seed_ep_scopes.get(_tok)
                            _seed_ep_scopes[_tok] = (
                                _narrow_scope_monotonic(_prev, _sv) if _prev else _narrow_scope_monotonic("public", _sv)
                            )
                elif _kind == "card":
                    _uid_tok = f"{_ep_tok}/{_val_tok}"
                    _prev_entry = _seed_card_scopes.get(_uid_tok)
                    _merged_sv = (
                        _narrow_scope_monotonic(_prev_entry[2], _sv)
                        if _prev_entry
                        else _narrow_scope_monotonic("public", _sv)
                    )
                    _seed_card_scopes[_uid_tok] = (_ep_tok, _val_tok, _merged_sv)

            for _tok, _sv in _seed_ep_scopes.items():
                if not eff_viewer.can_see(_sv):
                    out_of_scope_prefixes.add(_tok)
                elif _sv not in cs.CORE_SCOPE_TIERS:
                    prev_s = vis_iso_ep_scopes.get(_tok)
                    vis_iso_ep_scopes[_tok] = (
                        _narrow_scope_monotonic(prev_s, _sv) if prev_s is not None else _sv
                    )
                if exclude_private and _sv != "public":
                    private_prefixes.add(_tok)
            for _uid_tok, (_ep_tok, _cid_tok, _sv) in _seed_card_scopes.items():
                if not eff_viewer.can_see(_sv):
                    out_of_scope_card_uids.add(_uid_tok)
                    out_of_scope_prefixes.add(_uid_tok)
                    oos_cids.add(_cid_tok)
                elif _sv not in cs.CORE_SCOPE_TIERS:
                    prev_cs = vis_iso_card_scopes.get(_uid_tok)
                    vis_iso_card_scopes[_uid_tok] = (
                        _narrow_scope_monotonic(prev_cs, _sv) if prev_cs is not None else _sv
                    )
                if exclude_private and _sv != "public":
                    private_prefixes.add(_uid_tok)
                    priv_cids.add(_cid_tok)

            for ep_d in discovered_ep_dirs:
                try:
                    ep_res = ep_d.resolve()
                except OSError:
                    out_of_scope_prefixes.add(ep_d.name)
                    if exclude_private:
                        private_prefixes.add(ep_d.name)
                    continue
                try:
                    ep_rel = ep_res.relative_to(root).as_posix()
                except ValueError:
                    ep_rel = ep_d.name
                meta_dir = cns_config.resolve_epic_meta_dir(ep_d)
                ep_sc_val = _epic_sidecar_scope(root, ep_d, ep_rel, sidecar_scopes)
                ep_is_priv = cns_privacy.is_epic_in_private_stream(
                    root, ep_d, configured_streams=configured_streams
                )
                ep_names_base = (ep_d.name, ep_rel)
                if ep_sc_val is not None and not eff_viewer.can_see(ep_sc_val):
                    out_of_scope_prefixes.add(ep_d.name)
                    out_of_scope_prefixes.add(ep_rel)
                    if exclude_private:
                        private_prefixes.add(ep_d.name)
                        private_prefixes.add(ep_rel)
                    _record_work_dir_stems(ep_d, ep_names_base, mark_oos=True, mark_priv=bool(exclude_private))
                    continue
                try:
                    eid_pub = cns_triggers._epic_id_for_dir(ep_d, viewer=eff_viewer, repo_root=root)
                except (cs.ArtifactLockedError, cs.ArtifactRedactedError) as exc:
                    if _should_skip_locked_scope(exc, exclude_private=exclude_private, viewer=eff_viewer):
                        out_of_scope_prefixes.add(ep_d.name)
                        out_of_scope_prefixes.add(ep_rel)
                        if exclude_private:
                            private_prefixes.add(ep_d.name)
                            private_prefixes.add(ep_rel)
                        _record_work_dir_stems(ep_d, ep_names_base, mark_oos=True, mark_priv=bool(exclude_private))
                        continue
                    raise
                ep_names_all = tuple(dict.fromkeys([eid_pub, ep_d.name, ep_rel]))
                ep_fm_scope = ""
                ep_vis_fm = ""
                ep_fm_is_lp = False
                ep_fm_dict: dict[str, Any] | None = None
                ep_md_path = meta_dir / "EPIC.md"
                if ep_md_path.is_symlink():
                    for en in ep_names_all:
                        if en:
                            out_of_scope_prefixes.add(en)
                            if exclude_private:
                                private_prefixes.add(en)
                    _record_work_dir_stems(ep_d, ep_names_all, mark_oos=True, mark_priv=bool(exclude_private))
                    continue
                if ep_md_path.is_file():
                    try:
                        ep_fm = cns_triggers._split_front_matter(ep_md_path, viewer=eff_viewer, repo_root=root)
                    except (cs.ArtifactLockedError, cs.ArtifactRedactedError, cs.PathEscapeError) as exc:
                        if isinstance(exc, cs.PathEscapeError) or _should_skip_locked_scope(
                            exc, exclude_private=exclude_private, viewer=eff_viewer
                        ):
                            for en in ep_names_all:
                                if en:
                                    out_of_scope_prefixes.add(en)
                                    if exclude_private:
                                        private_prefixes.add(en)
                            _record_work_dir_stems(ep_d, ep_names_all, mark_oos=True, mark_priv=bool(exclude_private))
                            continue
                        raise
                    if isinstance(ep_fm, dict):
                        ep_fm_dict = ep_fm
                        ep_fm_scope = str(ep_fm.get("scope_id") or "").strip()
                        raw_ep_vis = ep_fm.get("visibility")
                        ep_vis_fm = "private" if raw_ep_vis is True else str(raw_ep_vis or "").strip().lower()
                        ep_fm_is_lp = (
                            _is_truthy_priv(ep_fm.get("private"))
                            or _is_truthy_priv(ep_fm.get("is_private"))
                            or _is_truthy_priv(ep_fm.get("local_private"))
                            or ep_vis_fm in ("private", "local_private", "internal")
                        )
                ep_eff_scope = cs.SCOPE_PUBLIC
                try:
                    if not status_mnt_ok:
                        ep_eff_scope = _narrow_scope_monotonic(ep_eff_scope, cs.SCOPE_LOCAL_PRIVATE)
                    else:
                        for _mr, _m_scope in status_mount_roots:
                            if _mount_root_applies(status_root_res, ep_res, _mr):
                                ep_eff_scope = _narrow_scope_monotonic(ep_eff_scope, _m_scope)
                    st_ok, st_is_lp, st_scope_floor = _owning_stream_scope_for_epic(
                        root, ep_d, configured_streams=configured_streams
                    )
                    if not st_ok:
                        ep_eff_scope = _narrow_scope_monotonic(ep_eff_scope, cs.SCOPE_LOCAL_PRIVATE)
                    elif st_scope_floor:
                        ep_eff_scope = _narrow_scope_monotonic(ep_eff_scope, st_scope_floor)
                    if ep_fm_scope:
                        ep_eff_scope = _narrow_scope_monotonic(ep_eff_scope, ep_fm_scope)
                    if ep_sc_val is not None:
                        ep_eff_scope = _narrow_scope_monotonic(ep_eff_scope, ep_sc_val)
                    if ep_vis_fm:
                        ep_eff_scope = _narrow_visibility_scope(ep_eff_scope, ep_vis_fm)
                    if ep_is_priv or st_is_lp or ep_fm_is_lp:
                        ep_eff_scope = _narrow_scope_monotonic(ep_eff_scope, cs.SCOPE_LOCAL_PRIVATE)
                    if ep_fm_dict is not None and ep_eff_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                        if cns_privacy.card_has_local_private_policy(
                            ep_fm_dict, root, epic_root=ep_d, policy=policy
                        ):
                            ep_eff_scope = cs.SCOPE_LOCAL_PRIVATE
                        elif ep_eff_scope == cs.SCOPE_PUBLIC and cns_privacy.card_matches_private_policy(
                            card_meta=ep_fm_dict, policy=policy, repo_root=root
                        ):
                            ep_eff_scope = cs.SCOPE_REPO_PRIVATE
                except Exception:  # noqa: BLE001 — fail closed on invalid scope/visibility token
                    ep_eff_scope = _narrow_scope_monotonic(ep_eff_scope, cs.SCOPE_LOCAL_PRIVATE)
                ep_oos = bool(not eff_viewer.can_see(ep_eff_scope))
                if ep_oos:
                    for en in ep_names_all:
                        if en:
                            out_of_scope_prefixes.add(en)
                if exclude_private and (ep_is_priv or ep_eff_scope != cs.SCOPE_PUBLIC):
                    for en in ep_names_all:
                        if en:
                            private_prefixes.add(en)
                if ep_oos:
                    _record_work_dir_stems(ep_d, ep_names_all, mark_oos=True, mark_priv=bool(exclude_private))
                    continue
                for en in ep_names_all:
                    if en:
                        vis_ep_ids.add(en)
                        if ep_eff_scope not in cs.CORE_SCOPE_TIERS:
                            vis_iso_ep_ids.add(en)
                            prev_es = vis_iso_ep_scopes.get(en)
                            vis_iso_ep_scopes[en] = (
                                _narrow_scope_monotonic(prev_es, ep_eff_scope)
                                if prev_es is not None
                                else ep_eff_scope
                            )

                # Always inspect every card file under work/*.md (including inside public epics
                # and even when exclude_private=False) so sidecar/frontmatter/locked cards are caught.
                work_dir = meta_dir / "work"
                if work_dir.is_symlink() or not work_dir.is_dir():
                    continue
                for cf in sorted(work_dir.glob("*.md")):
                    if cf.is_symlink() or not cf.is_file():
                        continue
                    try:
                        cf_res = cf.resolve()
                    except OSError:
                        continue
                    if not cf_res.is_relative_to(ep_res):
                        continue
                    cid_stem = cf.stem.strip()
                    if not cid_stem:
                        continue
                    try:
                        card_rel = cf_res.relative_to(root).as_posix()
                    except ValueError:
                        card_rel = f"{ep_rel}/{meta_dir.name}/work/{cf.name}"
                    c_sc_val = _sidecar_scope_for_rel(sidecar_scopes, card_rel)
                    if c_sc_val is not None and not eff_viewer.can_see(c_sc_val):
                        oos_cids.add(cid_stem)
                        for en in ep_names_all:
                            if en:
                                uid_s = f"{en}/{cid_stem}"
                                out_of_scope_card_uids.add(uid_s)
                                out_of_scope_prefixes.add(uid_s)
                        if exclude_private:
                            priv_cids.add(cid_stem)
                            for en in ep_names_all:
                                if en:
                                    private_prefixes.add(f"{en}/{cid_stem}")
                        continue
                    try:
                        fm = cns_triggers._split_front_matter(cf, viewer=eff_viewer, repo_root=root)
                    except (cs.ArtifactLockedError, cs.ArtifactRedactedError, cs.PathEscapeError) as exc:
                        if isinstance(exc, cs.PathEscapeError) or _should_skip_locked_scope(
                            exc, exclude_private=exclude_private, viewer=eff_viewer
                        ):
                            oos_cids.add(cid_stem)
                            for en in ep_names_all:
                                if en:
                                    uid_s = f"{en}/{cid_stem}"
                                    out_of_scope_card_uids.add(uid_s)
                                    out_of_scope_prefixes.add(uid_s)
                            if exclude_private:
                                priv_cids.add(cid_stem)
                                for en in ep_names_all:
                                    if en:
                                        private_prefixes.add(f"{en}/{cid_stem}")
                            continue
                        raise
                    meta = dict(fm) if isinstance(fm, dict) else {}
                    cid_val = str(meta.get("id") or cid_stem).strip() or cid_stem
                    cids_both = tuple(dict.fromkeys([cid_val, cid_stem]))
                    card_fm_scope = str(meta.get("scope_id") or "").strip()
                    raw_card_vis = meta.get("visibility")
                    card_vis_fm = "private" if raw_card_vis is True else str(raw_card_vis or "").strip().lower()
                    card_is_lp = (
                        _is_truthy_priv(meta.get("private"))
                        or _is_truthy_priv(meta.get("is_private"))
                        or _is_truthy_priv(meta.get("local_private"))
                        or card_vis_fm in ("private", "local_private", "internal")
                        or str(meta.get("stream") or "").strip().lower() == "private"
                    )
                    card_eff_scope = ep_eff_scope
                    try:
                        if status_mnt_ok:
                            for _mr, _m_scope in status_mount_roots:
                                if _mount_root_applies(status_root_res, cf_res, _mr):
                                    card_eff_scope = _narrow_scope_monotonic(card_eff_scope, _m_scope)
                        if card_fm_scope:
                            card_eff_scope = _narrow_scope_monotonic(card_eff_scope, card_fm_scope)
                        if c_sc_val is not None:
                            card_eff_scope = _narrow_scope_monotonic(card_eff_scope, c_sc_val)
                        if card_vis_fm:
                            card_eff_scope = _narrow_visibility_scope(card_eff_scope, card_vis_fm)
                        if card_is_lp:
                            card_eff_scope = _narrow_scope_monotonic(card_eff_scope, cs.SCOPE_LOCAL_PRIVATE)
                        if card_eff_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                            if cns_privacy.card_has_local_private_policy(
                                meta, root, epic_root=ep_d, policy=policy
                            ):
                                card_eff_scope = cs.SCOPE_LOCAL_PRIVATE
                            elif card_eff_scope == cs.SCOPE_PUBLIC and cns_privacy.card_matches_private_policy(
                                card_meta=meta, policy=policy, repo_root=root
                            ):
                                card_eff_scope = cs.SCOPE_REPO_PRIVATE
                    except Exception:  # noqa: BLE001 — fail closed on invalid scope/visibility token
                        card_eff_scope = _narrow_scope_monotonic(card_eff_scope, cs.SCOPE_LOCAL_PRIVATE)
                    card_oos = bool(not eff_viewer.can_see(card_eff_scope))
                    if card_oos:
                        for c_tok in cids_both:
                            oos_cids.add(c_tok)
                            for en in ep_names_all:
                                if en:
                                    uid_s = f"{en}/{c_tok}"
                                    out_of_scope_card_uids.add(uid_s)
                                    out_of_scope_prefixes.add(uid_s)
                    else:
                        for c_tok in cids_both:
                            vis_cids.add(c_tok)
                            for en in ep_names_all:
                                if en:
                                    vis_card_uids.add(f"{en}/{c_tok}")
                                    if card_eff_scope not in cs.CORE_SCOPE_TIERS:
                                        uid_iso = f"{en}/{c_tok}"
                                        vis_iso_card_uids.add(uid_iso)
                                        prev_cs = vis_iso_card_scopes.get(uid_iso)
                                        vis_iso_card_scopes[uid_iso] = (
                                            _narrow_scope_monotonic(prev_cs, card_eff_scope)
                                            if prev_cs is not None
                                            else card_eff_scope
                                        )
                    if exclude_private:
                        card_priv = bool(
                            ep_is_priv
                            or card_eff_scope != cs.SCOPE_PUBLIC
                            or cns_privacy.card_matches_private_policy(card_meta=meta, policy=policy, repo_root=root)
                            or (c_sc_val is not None and c_sc_val != "public")
                            or (card_fm_scope and card_fm_scope.lower() != "public")
                        )
                        if card_priv:
                            for c_tok in cids_both:
                                priv_cids.add(c_tok)
                                for en in ep_names_all:
                                    if en:
                                        private_prefixes.add(f"{en}/{c_tok}")
                        elif not card_oos:
                            for c_tok in cids_both:
                                vis_nonpriv_cids.add(c_tok)

        oos_only_cids = oos_cids - vis_cids
        priv_only_cids = priv_cids - vis_nonpriv_cids
        blocked_prefixes = out_of_scope_prefixes | (private_prefixes if exclude_private else set())
        blocked_cids = oos_only_cids | (priv_only_cids if exclude_private else set())
        blocked_cid_patterns = [
            re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(cid)}(?![A-Za-z0-9_-])")
            for cid in sorted(blocked_cids, key=len, reverse=True)
            if len(cid) >= 2
        ]
        can_see_lp = bool(eff_viewer.can_see(cs.SCOPE_LOCAL_PRIVATE))

        def _strip_reflex_prefixes(val: str) -> str:
            cur = str(val or "").strip()
            changed = True
            while changed:
                changed = False
                for pfx in ("wake_on:", "board:", "card:"):
                    if cur.startswith(pfx):
                        cur = cur[len(pfx) :]
                        changed = True
            return cur

        def _segment_matches_blocked(seg: str, *, allow_priv_paths: bool) -> bool:
            if not seg:
                return False
            if seg in blocked_prefixes:
                return True
            stripped = _strip_reflex_prefixes(seg)
            if stripped in blocked_prefixes:
                return True
            if not allow_priv_paths and (
                ".cns-local" in seg or ".eos-local" in seg or "/private/" in seg.lower()
            ):
                return True
            if any(
                stripped == p or stripped.startswith(p + "/") or stripped.startswith(p + ":")
                for p in blocked_prefixes
                if p
            ):
                return True
            if blocked_cid_patterns and any(pat.search(stripped) for pat in blocked_cid_patterns):
                return True
            return False

        def _has_visible_anchor(entry: Mapping[str, Any]) -> bool:
            ev_scope = str(entry.get("scope_id") or "").strip().lower()
            if ev_scope:
                return (
                    ev_scope != "__cns_scope_conflict__"
                    and ev_scope not in cs.CORE_SCOPE_TIERS
                    and cs.is_valid_scope_id(ev_scope)
                    and bool(eff_viewer.can_see(ev_scope))
                )
            ev_ep = str(entry.get("epic_id") or entry.get("epic") or "").strip()
            ev_cid = str(entry.get("card_id") or entry.get("card") or "").strip()
            if ev_ep and ev_cid:
                return f"{ev_ep}/{ev_cid}" in vis_iso_card_uids
            ev_uid = str(entry.get("card_uid") or "").strip()
            if ev_uid:
                return _strip_reflex_prefixes(ev_uid) in vis_iso_card_uids
            for fk in ("target_key", "card_hop_key", "hop_key", "dedup_key", "chain_id"):
                raw_v = str(entry.get(fk) or "").strip()
                if not raw_v:
                    continue
                for part in (raw_v, *raw_v.split("::")):
                    st = _strip_reflex_prefixes(part)
                    if st in vis_iso_card_uids:
                        return True
            if ev_ep and not ev_cid:
                return ev_ep in vis_iso_ep_ids
            return False

        def _anchor_isolated_scope(entry: Mapping[str, Any]) -> str | None:
            anc_sc: str | None = None

            def _merge_anc(sc_val: str | None) -> None:
                nonlocal anc_sc
                if not sc_val:
                    return
                anc_sc = _narrow_scope_monotonic(anc_sc, sc_val) if anc_sc is not None else sc_val

            ev_ep = str(entry.get("epic_id") or entry.get("epic") or "").strip()
            ev_cid = str(entry.get("card_id") or entry.get("card") or "").strip()
            if ev_ep and ev_cid:
                _merge_anc(vis_iso_card_scopes.get(f"{ev_ep}/{ev_cid}"))
            ev_uid = str(entry.get("card_uid") or "").strip()
            if ev_uid:
                _merge_anc(vis_iso_card_scopes.get(_strip_reflex_prefixes(ev_uid)))
            for fk in ("target_key", "card_hop_key", "hop_key", "dedup_key", "chain_id"):
                raw_v = str(entry.get(fk) or "").strip()
                if not raw_v:
                    continue
                for part in (raw_v, *raw_v.split("::")):
                    st = _strip_reflex_prefixes(part)
                    if st in vis_iso_card_scopes:
                        _merge_anc(vis_iso_card_scopes[st])
            if ev_ep:
                _merge_anc(vis_iso_ep_scopes.get(ev_ep))
            return anc_sc

        if need_scope_filter:
            priv_keys_state: set[str] = set()
            if exclude_private:
                priv_keys_state = {
                    str(k) for k in (state.get("private_keys") or []) if isinstance(k, str) and k
                }
            try:
                bdir = cns_board.board_dir(root)
                msg_path = cns_board._messages_path(bdir)
                if msg_path.is_file():
                    for msg in cns_board._read_messages_readonly(msg_path):
                        if not isinstance(msg, dict):
                            continue
                        m_ep = str(msg.get("epic") or msg.get("epic_id") or "").strip()
                        m_card = str(msg.get("card") or msg.get("card_id") or "").strip()
                        m_card_uid = str(msg.get("card_uid") or "").strip()
                        if "/" in m_card:
                            _ce, _cc = m_card.split("/", 1)
                            if not m_ep:
                                m_ep = _ce.strip()
                            m_card = _cc.strip()
                        if not m_card_uid and m_ep and m_card:
                            m_card_uid = f"{m_ep}/{m_card}"
                        m_scope = str(msg.get("scope_id") or "").strip()
                        m_scope_low = m_scope.lower() if m_scope else ""
                        m_vis = str(msg.get("visibility") or "").strip().lower()
                        m_eff_scope = _narrow_scope_monotonic(cs.SCOPE_PUBLIC, m_scope_low) if m_scope_low else cs.SCOPE_PUBLIC
                        if m_vis:
                            m_eff_scope = _narrow_visibility_scope(m_eff_scope, m_vis)
                        m_is_lp = (
                            _is_truthy_priv(msg.get("private"))
                            or _is_truthy_priv(msg.get("is_private"))
                            or _is_truthy_priv(msg.get("local_private"))
                            or m_vis in ("private", "local_private", "internal")
                        )
                        if m_is_lp:
                            m_eff_scope = _narrow_scope_monotonic(m_eff_scope, cs.SCOPE_LOCAL_PRIVATE)
                        m_ep_blocked = bool(
                            m_ep
                            and any(m_ep == p or m_ep.startswith(p + "/") for p in blocked_prefixes if p)
                        )
                        m_card_blocked = bool(
                            (
                                m_card_uid
                                and (
                                    m_card_uid in out_of_scope_card_uids
                                    or m_card_uid in blocked_prefixes
                                    or any(
                                        m_card_uid == p or m_card_uid.startswith(p + "/")
                                        for p in blocked_prefixes
                                        if p
                                    )
                                )
                            )
                            or (m_card and m_card in blocked_cids)
                        )
                        m_blocked = bool(
                            (m_scope_low and not eff_viewer.can_see(m_scope_low))
                            or not eff_viewer.can_see(m_eff_scope)
                            or (m_vis == "repo_private" and not eff_viewer.can_see(cs.SCOPE_REPO_PRIVATE))
                            or (m_is_lp and not can_see_lp)
                            or m_ep_blocked
                            or m_card_blocked
                        )
                        m_priv = bool(
                            exclude_private
                            and (
                                m_is_lp
                                or m_vis in ("private", "local_private", "internal", "repo_private")
                                or m_eff_scope != cs.SCOPE_PUBLIC
                                or (m_ep and any(m_ep == p or m_ep.startswith(p + "/") for p in private_prefixes if p))
                                or (
                                    m_card_uid
                                    and any(
                                        m_card_uid == p or m_card_uid.startswith(p + "/")
                                        for p in private_prefixes
                                        if p
                                    )
                                )
                                or (m_card and m_card in priv_only_cids)
                            )
                        )
                        if m_blocked or m_priv:
                            mid = str(msg.get("id") or "").strip()
                            if mid:
                                priv_keys_state.add(mid)
                                priv_keys_state.add(f"board:{mid}")
            except Exception:  # noqa: BLE001
                pass

            allow_priv_paths = bool(not exclude_private and can_see_lp)

            def _is_blocked_target(val: str) -> bool:
                if not val:
                    return False
                if val in priv_keys_state:
                    return True
                stripped = _strip_reflex_prefixes(val)
                if stripped in priv_keys_state:
                    return True
                if _segment_matches_blocked(val, allow_priv_paths=allow_priv_paths):
                    return True
                if "::" in val:
                    for part in val.split("::"):
                        if part in priv_keys_state or _strip_reflex_prefixes(part) in priv_keys_state:
                            return True
                        if _segment_matches_blocked(part, allow_priv_paths=allow_priv_paths):
                            return True
                return False

            blocked_hop_keys: set[str] = set(priv_keys_state)
            blocked_targets: set[str] = set(priv_keys_state)
            visible_hist = []
            _hist_fields = (
                "target_key",
                "hop_key",
                "card_hop_key",
                "dedup_key",
                "chain_id",
                "card_uid",
                "epic_id",
                "epic",
                "card_id",
                "card",
                "summary",
                "title",
                "reason",
                "message",
            )
            for entry in raw_hist:
                if not isinstance(entry, dict):
                    continue
                ent_scope = str(entry.get("scope_id") or "").strip()
                ent_scope_low = ent_scope.lower() if ent_scope else ""
                ent_eff_scope = _narrow_scope_monotonic(cs.SCOPE_PUBLIC, ent_scope_low) if ent_scope_low else cs.SCOPE_PUBLIC
                raw_ent_vis = entry.get("visibility")
                ent_vis = "private" if raw_ent_vis is True else str(raw_ent_vis or "").strip().lower()
                if ent_vis:
                    ent_eff_scope = _narrow_visibility_scope(ent_eff_scope, ent_vis)
                ent_explicit_lp = (
                    _is_truthy_priv(entry.get("is_private"))
                    or _is_truthy_priv(entry.get("local_private"))
                    or ent_vis in ("private", "local_private", "internal")
                )
                ent_priv = _is_truthy_priv(entry.get("private")) or ent_explicit_lp
                if ent_explicit_lp:
                    ent_eff_scope = _narrow_scope_monotonic(ent_eff_scope, cs.SCOPE_LOCAL_PRIVATE)
                if ent_explicit_lp or ent_vis:
                    anc_iso_scope = _anchor_isolated_scope(entry)
                    if anc_iso_scope is not None:
                        ent_eff_scope = _narrow_scope_monotonic(ent_eff_scope, anc_iso_scope)
                drop_entry = False
                if (
                    ent_scope_low and not eff_viewer.can_see(ent_scope_low)
                ) or not eff_viewer.can_see(ent_eff_scope):
                    drop_entry = True
                elif exclude_private and ent_priv:
                    drop_entry = True
                elif ent_priv and not can_see_lp and not _has_visible_anchor(entry):
                    drop_entry = True
                else:
                    for fk in _hist_fields:
                        fval = entry.get(fk)
                        if isinstance(fval, str) and fval and _is_blocked_target(fval):
                            drop_entry = True
                            break
                if drop_entry:
                    for hk_name in ("hop_key", "card_hop_key"):
                        hv = str(entry.get(hk_name) or "").strip()
                        if hv:
                            blocked_hop_keys.add(hv)
                            hs = _strip_reflex_prefixes(hv)
                            if hs:
                                blocked_hop_keys.add(hs)
                    for tk_name in ("target_key", "dedup_key", "chain_id", "card_uid"):
                        tv = str(entry.get(tk_name) or "").strip()
                        if tv:
                            blocked_targets.add(tv)
                            ts_val = _strip_reflex_prefixes(tv)
                            if ts_val:
                                blocked_targets.add(ts_val)
                    continue
                visible_hist.append(entry)
            def _key_in_blocked_sets(key_str: str, *, include_hop_keys: bool = True) -> bool:
                if key_str in blocked_targets or (include_hop_keys and key_str in blocked_hop_keys):
                    return True
                stripped_k = _strip_reflex_prefixes(key_str)
                if stripped_k in blocked_targets or (include_hop_keys and stripped_k in blocked_hop_keys):
                    return True
                if "::" in key_str:
                    for part in key_str.split("::"):
                        sp = _strip_reflex_prefixes(part)
                        if (
                            part in blocked_targets
                            or sp in blocked_targets
                            or (include_hop_keys and (part in blocked_hop_keys or sp in blocked_hop_keys))
                        ):
                            return True
                return False

            visible_card_hops = {
                k: v
                for k, v in raw_card_hops.items()
                if not _key_in_blocked_sets(k, include_hop_keys=True) and not _is_blocked_target(k)
            }
            visible_hops = {
                k: v
                for k, v in raw_hops.items()
                if not _key_in_blocked_sets(k, include_hop_keys=True) and not _is_blocked_target(k)
            }
            visible_cd = {
                k: v
                for k, v in raw_cd.items()
                if not _key_in_blocked_sets(k, include_hop_keys=True) and not _is_blocked_target(k)
            }
        else:
            visible_hist = raw_hist
            visible_card_hops = raw_card_hops
            visible_hops = raw_hops
            visible_cd = raw_cd

    return {
        "ok": not corrupt and sc_ok,
        "exclude_private": bool(exclude_private),
        "schema_version": state.get("schema_version", REFLEX_SCHEMA_VERSION),
        "config": {
            **cfg,
            "max_reflex_wakes_per_minute": max_wakes_per_min,
            "rules_count": len(rules),
            "enabled_rules_count": sum(1 for r in rules if r.get("enabled", True)),
        },
        "kill_switch_active": kill_switch_active,
        "board_paused": board_paused,
        "governance": {
            "mandate_epoch": int(gov.get("mandate_epoch") or 1),
            "frozen": bool(gov.get("autopilot_frozen", False)),
            "shadow_mode": bool(gov.get("shadow_mode", False)),
            "fail_closed": bool(gov.get("fail_closed", False)),
            "enforcement_mode": str(gov.get("enforcement_mode") or "off"),
        },
        "state_exists": exists,
        "state_path": REFLEX_STATE_REL_PATH,
        "state_mode_ok": mode_ok,
        "state_corrupt": corrupt,
        "sidecar_corrupt": not sc_ok,
        "updated_at": state.get("updated_at", 0.0),
        "updated_iso": state.get("updated_iso", ""),
        "card_hops": visible_card_hops,
        "hop_counts": visible_hops,
        "last_fired_at": visible_cd,
        "wake_timestamps": raw_wakes,
        "wakes_in_last_minute": len(raw_wakes),
        "max_reflex_wakes_per_minute": max_wakes_per_min,
        "dedup_history_count": len(visible_hist),
        "recent_events": visible_hist[-20:],
        "counters": dict(state.get("counters") or {}),
        "rules": rules,
        "config_warnings": config_warnings,
    }


def evaluate_reflex_llm_hook(
    repo_root: Path | str,
    *,
    prompt: str = "",
    card_meta: Mapping[str, Any] | None = None,
    card_uid: str = "",
    is_quarantined: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Optional ``autopilot_reflex`` hook routed via ``cns_llm_router`` ($0 local default)."""
    try:
        import cns_llm_router as _eos_llm_router
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_llm_router as _eos_llm_router

    res = _eos_llm_router.route_llm_call(
        repo_root,
        surface="autopilot_reflex",
        min_response_tokens=1536,
        system_prompt="Evaluate the EOS reflex trigger concisely without mutating policy or bypassing gates.",
        prompt=prompt or "Summarize current reflex wake state.",
        card_meta=card_meta,
        card_uid=card_uid,
        is_quarantined=is_quarantined,
        dry_run=dry_run,
        actor="eos-reflex",
        stage="autopilot_reflex",
    )
    return {
        "ok": res.ok,
        "status": res.status,
        "text": res.text,
        "provider": res.provider,
        "model": res.model,
        "gate_decision": res.gate_decision,
        "downgraded_to_zero_cost": res.downgraded_to_zero_cost,
        "cost_usd": res.cost_usd,
    }


__all__ = [
    "ALL_BUDGET_BANDS",
    "ALLOWING_BUDGET_BANDS",
    "ALLOWLISTED_INTEL_STREAMS",
    "DEFAULT_COOLDOWN_SECONDS",
    "DEFAULT_MAX_REFLEX_HOPS",
    "DEFAULT_MAX_REFLEX_WAKES_PER_MINUTE",
    "DEFAULT_REFLEX_RULES",
    "DEFAULT_SLOT_CAP",
    "DEFAULT_STALE_CLAIM_SECONDS",
    "FORBIDDEN_RULE_KEYS",
    "IMMUTABLE_NOOP_EVENT_TYPES",
    "KILL_SWITCH_REL_PATH",
    "LLM_WAKE_CLASSIFICATIONS",
    "LOCAL_REFLEX_CONFIG_REL_PATH",
    "MAX_COOLDOWN_ENTRIES",
    "MAX_COOLDOWN_SECONDS_LIMIT",
    "MAX_DEDUP_HISTORY",
    "MAX_HOP_ENTRIES",
    "MAX_LOCAL_RULES",
    "MAX_REFLEX_HOPS_LIMIT",
    "MAX_SLOT_CAP_LIMIT",
    "MAX_WAKE_TIMESTAMPS",
    "MIN_COOLDOWN_SECONDS",
    "MIN_MAX_REFLEX_WAKES_PER_MINUTE",
    "MIN_REFLEX_HOPS",
    "MIN_SLOT_CAP",
    "REFLEX_DISPATCH_GATE_DECISIONS",
    "REFLEX_LOCK_REL_PATH",
    "REFLEX_SCHEMA_VERSION",
    "REFLEX_STATE_REL_PATH",
    "REFLEX_WAKE_CLASSIFICATIONS",
    "ReflexError",
    "ReflexStateError",
    "TRUSTED_TIERS",
    "WATCH_ACT_TRIGGER_KINDS",
    "canonical_card_hop_key",
    "compute_inbox_drop_suggestion",
    "evaluate_reflex_dispatch_gate",
    "evaluate_reflex_llm_hook",
    "evaluate_reflexes",
    "get_reflex_status",
    "list_reflex_rules",
    "reflex_tick",
    "reset_reflex_state",
]
