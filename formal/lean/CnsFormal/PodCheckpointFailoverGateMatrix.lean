/-
  PodCheckpointFailoverGateMatrix.lean (#112) — Finite-domain verification of SwarmCNS
  Cloud & Global Multi-Pod Continuous Checkpointing, Monotonic `pod_epoch` Zombie Fencing,
  and 4-Phase Zero-Loss Auto-Failover (`cns pod recover`) Gate (9-Bool, 2^9 = 512 states -> 10 outcomes).

  Mirrors framework/cns_pods.py:evaluate_pod_checkpoint_failover_gate and
  evaluate_pod_epoch_write_fence 1:1.
  Preserves unexpired pod liveness (never hijacking pods within TTL + 60s skew grace),
  CAS monotonic `pod_epoch` zombie fencing, PRIV-06 scope non-interference,
  single-authoritative-mount uniqueness (PodLifecycleGateMatrix #107),
  epoch-bound orphan lease reaping, and zero autonomous deletions.
-/

namespace CnsFormal.PodCheckpointFailoverGateMatrix

inductive PodCheckpointFailoverDecision where
  | deny_policy_pin_tampered
  | deny_pod_still_live_within_grace
  | deny_pod_epoch_not_fenced
  | deny_checkpoint_unverified_or_corrupt
  | deny_priv06_scope_or_clearance_violation
  | deny_target_pod_unhealthy
  | deny_split_epic_rebind
  | deny_orphan_leases_unreaped
  | deny_destructive_cleanup
  | allow_pod_failover
  deriving DecidableEq, Repr, BEq

inductive PodWriteFenceDecision where
  | deny_stale_pod_epoch
  | allow_current_pod_epoch
  deriving DecidableEq, Repr, BEq

def isAllowDecision : PodCheckpointFailoverDecision → Bool
  | PodCheckpointFailoverDecision.allow_pod_failover => true
  | _ => false

def isPodEpochWriteAllowed : PodWriteFenceDecision → Bool
  | PodWriteFenceDecision.allow_current_pod_epoch => true
  | _ => false

def decideEpochFence : Bool → PodWriteFenceDecision
  | true => PodWriteFenceDecision.allow_current_pod_epoch
  | false => PodWriteFenceDecision.deny_stale_pod_epoch

/-- Monotonic `pod_epoch` write fence matching `cns_pods.evaluate_pod_epoch_write_fence`. -/
def evaluatePodEpochWriteFence (writerEpoch currentEpoch : Nat) : PodWriteFenceDecision :=
  decideEpochFence (Nat.beq writerEpoch currentEpoch)

/-- Apply `extraBumps + 1` monotonic CAS `pod_epoch` increments (`E -> E + 1 -> ...`). -/
def advancePodEpoch (base extraBumps : Nat) : Nat :=
  match extraBumps with
  | 0 => Nat.succ base
  | Nat.succ k => Nat.succ (advancePodEpoch base k)

theorem advance_pod_epoch_succ (n : Nat) :
    (k : Nat) → advancePodEpoch (Nat.succ n) k = Nat.succ (advancePodEpoch n k)
  | 0 => rfl
  | Nat.succ k => congrArg Nat.succ (advance_pod_epoch_succ n k)

theorem nat_beq_advance_pod_epoch_false :
    (e k : Nat) → Nat.beq e (advancePodEpoch e k) = false
  | 0, 0 => rfl
  | 0, Nat.succ _ => rfl
  | Nat.succ n, k => by
      rw [advance_pod_epoch_succ n k]
      exact nat_beq_advance_pod_epoch_false n k

/-- Pure 512-state finite model matching `cns_pods.evaluate_pod_checkpoint_failover_gate`. -/
def evalPodCheckpointFailoverGateModel
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    PodCheckpointFailoverDecision :=
  if !privacyPinValid then PodCheckpointFailoverDecision.deny_policy_pin_tampered
  else if !ttlAndSkewGraceElapsedOrEvicted then PodCheckpointFailoverDecision.deny_pod_still_live_within_grace
  else if !podEpochFencedCas then PodCheckpointFailoverDecision.deny_pod_epoch_not_fenced
  else if !carrierCheckpointVerified then PodCheckpointFailoverDecision.deny_checkpoint_unverified_or_corrupt
  else if !scopeAndClearanceValid then PodCheckpointFailoverDecision.deny_priv06_scope_or_clearance_violation
  else if !targetPodHealthy then PodCheckpointFailoverDecision.deny_target_pod_unhealthy
  else if !singleMountRebindUnique then PodCheckpointFailoverDecision.deny_split_epic_rebind
  else if !orphanLeasesReapedAtFencedEpoch then PodCheckpointFailoverDecision.deny_orphan_leases_unreaped
  else if !noDestructiveCleanup then PodCheckpointFailoverDecision.deny_destructive_cleanup
  else PodCheckpointFailoverDecision.allow_pod_failover

/-- Wrapper preserving exact positional parameter order of Python gate function. -/
def evaluatePodCheckpointFailoverGate
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    PodCheckpointFailoverDecision :=
  if !privacyPinValid then PodCheckpointFailoverDecision.deny_policy_pin_tampered
  else if !ttlAndSkewGraceElapsedOrEvicted then PodCheckpointFailoverDecision.deny_pod_still_live_within_grace
  else if !podEpochFencedCas then PodCheckpointFailoverDecision.deny_pod_epoch_not_fenced
  else if !carrierCheckpointVerified then PodCheckpointFailoverDecision.deny_checkpoint_unverified_or_corrupt
  else if !scopeAndClearanceValid then PodCheckpointFailoverDecision.deny_priv06_scope_or_clearance_violation
  else if !targetPodHealthy then PodCheckpointFailoverDecision.deny_target_pod_unhealthy
  else if !singleMountRebindUnique then PodCheckpointFailoverDecision.deny_split_epic_rebind
  else if !orphanLeasesReapedAtFencedEpoch then PodCheckpointFailoverDecision.deny_orphan_leases_unreaped
  else if !noDestructiveCleanup then PodCheckpointFailoverDecision.deny_destructive_cleanup
  else PodCheckpointFailoverDecision.allow_pod_failover

theorem table_matches_model
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted
      podEpochFencedCas carrierCheckpointVerified scopeAndClearanceValid
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup =
    evalPodCheckpointFailoverGateModel privacyPinValid ttlAndSkewGraceElapsedOrEvicted
      podEpochFencedCas carrierCheckpointVerified scopeAndClearanceValid
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup := by
  rfl

/-- (1) Tampered out-of-band human privacy pins always deny pod failover. -/
theorem privacy_pin_tampered_always_denied
    (ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    evaluatePodCheckpointFailoverGate false ttlAndSkewGraceElapsedOrEvicted
      podEpochFencedCas carrierCheckpointVerified scopeAndClearanceValid
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup =
      PodCheckpointFailoverDecision.deny_policy_pin_tampered ∧
    isAllowDecision (evaluatePodCheckpointFailoverGate false ttlAndSkewGraceElapsedOrEvicted
      podEpochFencedCas carrierCheckpointVerified scopeAndClearanceValid
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup) = false := by
  rw [table_matches_model]
  exact ⟨rfl, rfl⟩

/-- (2) An unexpired pod within `pod_heartbeat_ttl_s + 60s` skew grace (without a verified
    `SIGTERM_EVICTED` beacon) is never hijacked. -/
theorem unexpired_pod_never_hijacked
    (privacyPinValid podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    evaluatePodCheckpointFailoverGate true false
      podEpochFencedCas carrierCheckpointVerified scopeAndClearanceValid
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup =
      PodCheckpointFailoverDecision.deny_pod_still_live_within_grace ∧
    isAllowDecision (evaluatePodCheckpointFailoverGate privacyPinValid false
      podEpochFencedCas carrierCheckpointVerified scopeAndClearanceValid
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup) = false := by
  repeat rw [table_matches_model]
  cases privacyPinValid <;> exact ⟨rfl, rfl⟩

/-- (3) Failover is unconditionally blocked unless `pod_epoch` has been atomically fenced via CAS. -/
theorem unfenced_epoch_blocks_failover
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    evaluatePodCheckpointFailoverGate true true false
      carrierCheckpointVerified scopeAndClearanceValid
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup =
      PodCheckpointFailoverDecision.deny_pod_epoch_not_fenced ∧
    isAllowDecision (evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted false
      carrierCheckpointVerified scopeAndClearanceValid
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup) = false := by
  repeat rw [table_matches_model]
  cases privacyPinValid <;> cases ttlAndSkewGraceElapsedOrEvicted <;> exact ⟨rfl, rfl⟩

/-- (4) Any thawed zombie pod writing with stale epoch `writerEpoch` after `extraBumps + 1`
    CAS fencing increments (`advancePodEpoch writerEpoch extraBumps`) is always rejected. -/
theorem zombie_old_epoch_always_rejected
    (writerEpoch extraBumps : Nat) :
    evaluatePodEpochWriteFence writerEpoch (advancePodEpoch writerEpoch extraBumps) =
      PodWriteFenceDecision.deny_stale_pod_epoch ∧
    isPodEpochWriteAllowed
      (evaluatePodEpochWriteFence writerEpoch (advancePodEpoch writerEpoch extraBumps)) = false := by
  change decideEpochFence (Nat.beq writerEpoch (advancePodEpoch writerEpoch extraBumps)) =
      PodWriteFenceDecision.deny_stale_pod_epoch ∧
    isPodEpochWriteAllowed
      (decideEpochFence (Nat.beq writerEpoch (advancePodEpoch writerEpoch extraBumps))) = false
  rw [nat_beq_advance_pod_epoch_false writerEpoch extraBumps]
  exact ⟨rfl, rfl⟩

/-- (5) Missing or SHA-256-mismatched carrier checkpoint bundles always block failover. -/
theorem unverified_checkpoint_blocks_failover
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas false
      scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases ttlAndSkewGraceElapsedOrEvicted <;>
    cases podEpochFencedCas <;> rfl

/-- (6) PRIV-06 scope isolation and `<untrusted_cloud_worker>` allowed_scopes clearance are
    strictly preserved on failover; any scope widening or uncleared target denies failover. -/
theorem priv06_scope_preserved_on_failover
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    evaluatePodCheckpointFailoverGate true true true true false
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup =
      PodCheckpointFailoverDecision.deny_priv06_scope_or_clearance_violation ∧
    isAllowDecision (evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified false targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup) = false := by
  repeat rw [table_matches_model]
  cases privacyPinValid <;> cases ttlAndSkewGraceElapsedOrEvicted <;>
    cases podEpochFencedCas <;> cases carrierCheckpointVerified <;> exact ⟨rfl, rfl⟩

/-- (7) Rebinding onto an unhealthy or dead target pod is always denied. -/
theorem unhealthy_target_pod_blocks_failover
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid false
      singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases ttlAndSkewGraceElapsedOrEvicted <;>
    cases podEpochFencedCas <;> cases carrierCheckpointVerified <;>
    cases scopeAndClearanceValid <;> rfl

/-- (8) Binding any recovered epic across multiple authoritative mounts violates #107 and denies. -/
theorem multi_mount_rebind_always_denied
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     orphanLeasesReapedAtFencedEpoch noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy false
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases ttlAndSkewGraceElapsedOrEvicted <;>
    cases podEpochFencedCas <;> cases carrierCheckpointVerified <;>
    cases scopeAndClearanceValid <;> cases targetPodHealthy <;> rfl

/-- (9) Leaving `epoch_E`-bound orphan leases unreaped blocks failover cutover. -/
theorem unreaped_orphan_leases_block_failover
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
      singleMountRebindUnique false noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases ttlAndSkewGraceElapsedOrEvicted <;>
    cases podEpochFencedCas <;> cases carrierCheckpointVerified <;>
    cases scopeAndClearanceValid <;> cases targetPodHealthy <;>
    cases singleMountRebindUnique <;> rfl

/-- (10) Autonomous destructive cleanup of dead pod directories or mirrors is always denied. -/
theorem destructive_cleanup_always_denied
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch : Bool) :
    isAllowDecision (evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
      singleMountRebindUnique orphanLeasesReapedAtFencedEpoch false) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases ttlAndSkewGraceElapsedOrEvicted <;>
    cases podEpochFencedCas <;> cases carrierCheckpointVerified <;>
    cases scopeAndClearanceValid <;> cases targetPodHealthy <;>
    cases singleMountRebindUnique <;> cases orphanLeasesReapedAtFencedEpoch <;> rfl

/-- (11) Exact characterization across all 512 states: `allow_pod_failover` iff all 9 invariants hold. -/
theorem allow_pod_failover_iff_all_9_hold
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted
      podEpochFencedCas carrierCheckpointVerified scopeAndClearanceValid
      targetPodHealthy singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup =
      PodCheckpointFailoverDecision.allow_pod_failover ↔
    (privacyPinValid = true ∧
     ttlAndSkewGraceElapsedOrEvicted = true ∧
     podEpochFencedCas = true ∧
     carrierCheckpointVerified = true ∧
     scopeAndClearanceValid = true ∧
     targetPodHealthy = true ∧
     singleMountRebindUnique = true ∧
     orphanLeasesReapedAtFencedEpoch = true ∧
     noDestructiveCleanup = true) := by
  rw [table_matches_model]
  cases privacyPinValid
  · constructor
    · intro h
      change PodCheckpointFailoverDecision.deny_policy_pin_tampered =
        PodCheckpointFailoverDecision.allow_pod_failover at h
      cases h
    · intro h
      cases h.1
  · cases ttlAndSkewGraceElapsedOrEvicted
    · constructor
      · intro h
        change PodCheckpointFailoverDecision.deny_pod_still_live_within_grace =
          PodCheckpointFailoverDecision.allow_pod_failover at h
        cases h
      · intro h
        cases h.2.1
    · cases podEpochFencedCas <;> cases carrierCheckpointVerified <;>
        cases scopeAndClearanceValid <;> cases targetPodHealthy <;>
        cases singleMountRebindUnique <;> cases orphanLeasesReapedAtFencedEpoch <;>
        cases noDestructiveCleanup <;> decide

/-- (12) Safe failover invariant: any allowed failover satisfies all 9 safety properties. -/
theorem safe_pod_failover_invariant
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool)
    (h : isAllowDecision (evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
      singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup) = true) :
    privacyPinValid = true ∧
    ttlAndSkewGraceElapsedOrEvicted = true ∧
    podEpochFencedCas = true ∧
    carrierCheckpointVerified = true ∧
    scopeAndClearanceValid = true ∧
    targetPodHealthy = true ∧
    singleMountRebindUnique = true ∧
    orphanLeasesReapedAtFencedEpoch = true ∧
    noDestructiveCleanup = true := by
  have hall : evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
      singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup =
      PodCheckpointFailoverDecision.allow_pod_failover := by
    cases hdec : evaluatePodCheckpointFailoverGate privacyPinValid
      ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
      singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
      noDestructiveCleanup <;>
      simp [hdec, isAllowDecision] at h ⊢
  exact (allow_pod_failover_iff_all_9_hold privacyPinValid
    ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
    carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
    singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
    noDestructiveCleanup).mp hall

/-- Exhaustive coverage over all 10 `PodCheckpointFailoverDecision` constructors. -/
theorem gate_exhaustive_coverage
    (privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
     carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
     singleMountRebindUnique orphanLeasesReapedAtFencedEpoch
     noDestructiveCleanup : Bool) :
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.deny_policy_pin_tampered ∨
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.deny_pod_still_live_within_grace ∨
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.deny_pod_epoch_not_fenced ∨
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.deny_checkpoint_unverified_or_corrupt ∨
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.deny_priv06_scope_or_clearance_violation ∨
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.deny_target_pod_unhealthy ∨
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.deny_split_epic_rebind ∨
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.deny_orphan_leases_unreaped ∨
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.deny_destructive_cleanup ∨
    evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted podEpochFencedCas
      carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy singleMountRebindUnique
      orphanLeasesReapedAtFencedEpoch noDestructiveCleanup = PodCheckpointFailoverDecision.allow_pod_failover := by
  cases evaluatePodCheckpointFailoverGate privacyPinValid ttlAndSkewGraceElapsedOrEvicted
    podEpochFencedCas carrierCheckpointVerified scopeAndClearanceValid targetPodHealthy
    singleMountRebindUnique orphanLeasesReapedAtFencedEpoch noDestructiveCleanup <;> decide

end CnsFormal.PodCheckpointFailoverGateMatrix
