"""Pure deterministic finite decision gates for SwarmCNS hyperscale subsystems.

All functions in this module are 100% offline, side-effect-free, pure Python
stdlib, and directly exported to Lean 4 ``decide`` proofs via
``scripts/export_cns_tables_to_lean.py`` (modules #96-#100).

Modules exported:
  - #96 ``BoardPriorityRolloverGateMatrix.lean``
  - #97 ``LeaseReapFencingGateMatrix.lean``
  - #98 ``MergeTrainBatchGateMatrix.lean``
  - #99 ``ShardedDigestScopeMatrix.lean``
  - #100 ``RateCapBackpressureGateMatrix.lean``
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# #96 Board Priority Rollover Gate (480 states)
# ---------------------------------------------------------------------------

BOARD_PRIORITIES: tuple[str, ...] = (
    "critical",
    "directive",
    "escalation",
    "normal",
    "ephemeral",
)
BOARD_SENDER_ROLES: tuple[str, ...] = (
    "human_owner",
    "leader",
    "member",
    "rogue_agent",
)
BOARD_SCOPE_TIERS: tuple[str, ...] = (
    "public_scope",
    "repo_private",
    "local_private",
)
BOARD_PRIORITY_ROLLOVER_DECISIONS: tuple[str, ...] = (
    "pin_retain",
    "quarantine_overflow",
    "evict_rollover",
    "retain_active",
)

_HIGH_PRIORITIES: frozenset[str] = frozenset({"critical", "directive", "escalation"})
_AUTHORITATIVE_ROLES: frozenset[str] = frozenset({"human_owner", "leader"})


def evaluate_board_priority_rollover_gate(
    msg_priority: str,
    sender_role: str,
    acked: bool,
    per_sender_quota_exceeded: bool,
    channel_cap_hit: bool,
    scope_tier: str,
) -> str:
    """Evaluate the 480-state board priority rollover decision gate (#96).

    Invariants enforced:
      - Unacked ``human_owner`` or ``leader`` ``critical``/``directive``/``escalation``
        messages always return ``pin_retain`` and are never evicted or quarantined.
      - Non-authoritative unacked high-priority messages exceeding per-sender quota
        always route to ``quarantine_overflow`` (never silent drop or eviction).
      - No unacked high-priority message is ever evicted.
      - Acked messages (including acked ephemeral chatter) roll over cleanly
        when ``channel_cap_hit`` is true.
    """
    if msg_priority not in BOARD_PRIORITIES:
        raise ValueError(f"Invalid msg_priority: {msg_priority!r}")
    if sender_role not in BOARD_SENDER_ROLES:
        raise ValueError(f"Invalid sender_role: {sender_role!r}")
    if scope_tier not in BOARD_SCOPE_TIERS:
        raise ValueError(f"Invalid scope_tier: {scope_tier!r}")

    is_high = msg_priority in _HIGH_PRIORITIES
    is_auth = sender_role in _AUTHORITATIVE_ROLES
    is_acked = bool(acked)
    quota_hit = bool(per_sender_quota_exceeded)
    cap_hit = bool(channel_cap_hit)

    if is_high and not is_acked:
        if is_auth:
            return "pin_retain"
        if quota_hit:
            return "quarantine_overflow"
        return "pin_retain"
    if is_acked and cap_hit:
        return "evict_rollover"
    if msg_priority == "ephemeral" and cap_hit:
        return "evict_rollover"
    if not is_auth and quota_hit and cap_hit:
        return "quarantine_overflow"
    return "retain_active"


# ---------------------------------------------------------------------------
# #97 Lease Reap & Fencing Gate (64 states)
# ---------------------------------------------------------------------------

LEASE_REAP_FENCING_DECISIONS: tuple[str, ...] = (
    "allow_fenced_write",
    "deny_stale_fencing_token",
    "deny_human_revoked",
    "deny_holder_active",
    "deny_ttl_unexpired",
    "deny_skew_grace_unelapsed",
    "require_backup_before_reap",
    "allow_reap_and_reset",
)


def evaluate_lease_reap_fencing_gate(
    holder_alive: bool,
    ttl_expired: bool,
    skew_grace_elapsed: bool,
    fencing_token_match: bool,
    human_revoked: bool,
    dirty_backup_present: bool,
) -> str:
    """Evaluate the 64-state lease reap & fencing decision gate (#97).

    Invariants enforced:
      - Stale fencing token (``fencing_token_match=False``) is unconditionally rejected.
      - Human-revoked leases never allow write or reap-reset.
      - Active holders and unelapsed TTL/skew-grace leases are never stolen/reaped.
      - Expired dirty worktrees require a backup snapshot ref before reset.
    """
    alive = bool(holder_alive)
    expired = bool(ttl_expired)
    grace_done = bool(skew_grace_elapsed)
    token_ok = bool(fencing_token_match)
    revoked = bool(human_revoked)
    backup_ok = bool(dirty_backup_present)

    if not token_ok:
        return "deny_stale_fencing_token"
    if revoked:
        return "deny_human_revoked"
    if alive:
        if not expired:
            return "allow_fenced_write"
        return "deny_holder_active"
    if not expired:
        return "deny_ttl_unexpired"
    if not grace_done:
        return "deny_skew_grace_unelapsed"
    if not backup_ok:
        return "require_backup_before_reap"
    return "allow_reap_and_reset"


# ---------------------------------------------------------------------------
# #98 Merge-Train Batch Gate (64 states)
# ---------------------------------------------------------------------------

MERGE_TRAIN_BATCH_DECISIONS: tuple[str, ...] = (
    "land_batch",
    "deny_invalid_receipt",
    "deny_outside_conflict",
    "rebase_stale_base",
    "bisect_batch",
    "evict_branch",
)


def evaluate_merge_train_batch_gate(
    merge_tree_clean: bool,
    batch_ci_green: bool,
    outside_conflict_clean: bool,
    batch_size_gt_1: bool,
    base_head_match: bool,
    receipt_sha_valid: bool,
) -> str:
    """Evaluate the 64-state speculative merge-train batch gate (#98).

    Invariants enforced:
      - Invalid receipt SHA or outside-conflict edit is never landed.
      - Stale base head always rebases rather than force-overwriting.
      - Failing batch of size ``>1`` transitions to ``bisect_batch``; size ``1``
        transitions to ``evict_branch``.
      - ``land_batch`` occurs if and only if all safety preconditions hold.
    """
    tree_clean = bool(merge_tree_clean)
    ci_green = bool(batch_ci_green)
    outside_clean = bool(outside_conflict_clean)
    gt_1 = bool(batch_size_gt_1)
    base_ok = bool(base_head_match)
    receipt_ok = bool(receipt_sha_valid)

    if not receipt_ok:
        return "deny_invalid_receipt"
    if not outside_clean:
        return "deny_outside_conflict"
    if not base_ok:
        return "rebase_stale_base"
    if not tree_clean or not ci_green:
        return "bisect_batch" if gt_1 else "evict_branch"
    return "land_batch"


# ---------------------------------------------------------------------------
# #99 Sharded Digest Scope Lattice Gate (288 states)
# ---------------------------------------------------------------------------

DIGEST_SCOPES: tuple[str, ...] = (
    "public_scope",
    "repo_private",
    "local_private",
    "tenant_a",
    "tenant_b",
    "isolated_mount",
)
SHARDED_DIGEST_SCOPE_DECISIONS: tuple[str, ...] = (
    "include_plaintext",
    "emit_redacted_pointer",
    "deny_priv06_leak",
    "deny_viewer_uncleared",
    "deny_public_export",
)


def _digest_scope_allows_plaintext(source_scope: str, target_digest_scope: str) -> bool:
    if source_scope == target_digest_scope:
        return True
    if source_scope == "public_scope":
        return True
    if source_scope == "repo_private" and target_digest_scope == "local_private":
        return True
    return False


def evaluate_sharded_digest_scope_gate(
    source_scope: str,
    target_digest_scope: str,
    viewer_cleared: bool,
    bridge_grant: bool,
    public_export: bool,
) -> str:
    """Evaluate the 288-state sharded digest PRIV-06 scope gate (#99).

    Invariants enforced:
      - Non-public sources never enter a ``public_export`` (even with ``bridge_grant``).
      - Uncleared viewers never receive plaintext or redacted pointers.
      - ``local_private``, ``tenant_*``, and ``isolated_mount`` plaintext never
        enters a ``public_scope`` or foreign-scope digest.
      - Cross-scope ``emit_redacted_pointer`` requires ``viewer_cleared=True``,
        ``bridge_grant=True``, and ``public_export=False``.
    """
    if source_scope not in DIGEST_SCOPES:
        raise ValueError(f"Invalid source_scope: {source_scope!r}")
    if target_digest_scope not in DIGEST_SCOPES:
        raise ValueError(f"Invalid target_digest_scope: {target_digest_scope!r}")

    cleared = bool(viewer_cleared)
    bridged = bool(bridge_grant)
    pub_exp = bool(public_export)

    if pub_exp and source_scope != "public_scope":
        return "deny_public_export"
    if not cleared:
        return "deny_viewer_uncleared"
    if _digest_scope_allows_plaintext(source_scope, target_digest_scope):
        return "include_plaintext"
    if bridged and not pub_exp:
        return "emit_redacted_pointer"
    return "deny_priv06_leak"


# ---------------------------------------------------------------------------
# #100 Rate-Cap & Backpressure Gate (192 states)
# ---------------------------------------------------------------------------

BUCKET_LEVELS: tuple[str, ...] = ("normal", "soft_warn", "saturated")
RATE_PRIORITY_CLASSES: tuple[str, ...] = ("critical", "moderation", "normal", "chatter")
RATE_ACTOR_TIERS: tuple[str, ...] = ("human_owner", "leader", "worker", "external")
RATE_CAP_BACKPRESSURE_DECISIONS: tuple[str, ...] = (
    "dispatch_now",
    "halt_global_pause",
    "shed_low_priority",
    "route_dlq",
    "throttle_backpressure",
    "halt_dlq_unhealthy",
)


def evaluate_rate_cap_backpressure_gate(
    bucket_level: str,
    priority_class: str,
    actor_tier: str,
    global_pause: bool,
    dlq_healthy: bool,
) -> str:
    """Evaluate the 192-state rate-cap & backpressure decision gate (#100).

    Invariants enforced:
      - ``global_pause`` halts all new non-owner dispatch.
      - ``human_owner`` directives bypass global pause and chatter backpressure.
      - Low-priority ``chatter`` sheds at ``soft_warn`` before ``critical``/``moderation``.
      - ``critical``/``moderation`` lanes never shed as low priority.
      - Unhealthy DLQ never returns ``route_dlq`` (fails closed to ``halt_dlq_unhealthy``).
    """
    if bucket_level not in BUCKET_LEVELS:
        raise ValueError(f"Invalid bucket_level: {bucket_level!r}")
    if priority_class not in RATE_PRIORITY_CLASSES:
        raise ValueError(f"Invalid priority_class: {priority_class!r}")
    if actor_tier not in RATE_ACTOR_TIERS:
        raise ValueError(f"Invalid actor_tier: {actor_tier!r}")

    paused = bool(global_pause)
    dlq_ok = bool(dlq_healthy)

    if actor_tier == "human_owner":
        return "dispatch_now"
    if paused:
        return "halt_global_pause"
    if bucket_level == "saturated":
        if priority_class == "chatter":
            return "shed_low_priority"
        if priority_class == "normal":
            return "route_dlq" if dlq_ok else "halt_dlq_unhealthy"
        if actor_tier == "leader":
            return "dispatch_now"
        return "route_dlq" if dlq_ok else "halt_dlq_unhealthy"
    if bucket_level == "soft_warn":
        if priority_class == "chatter":
            return "shed_low_priority"
        if priority_class == "normal" and actor_tier == "external":
            return "throttle_backpressure"
        return "dispatch_now"
    return "dispatch_now"
