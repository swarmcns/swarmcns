/-
  PodLifecycleGateMatrix.lean (#107) — Finite-domain verification of SwarmCNS
  Hyperscale Pod Lifecycle Gate (plan, bootstrap, drain, rebalance, collapse/undo).

  Mirrors framework/cns_pods.py:evaluate_pod_lifecycle_gate exactly.
-/

namespace CnsFormal.PodLifecycleGateMatrix

inductive PodLifecycleDecision where
  | deny_policy_pin_tampered
  | deny_invalid_topology
  | deny_mirror_unhealthy
  | deny_split_epic_assignment
  | deny_active_lease
  | deny_parity_mismatch
  | deny_cutover_not_atomic
  | deny_destructive_cleanup
  | allow_lifecycle_op
  deriving DecidableEq, Repr, BEq

def isAllowDecision : PodLifecycleDecision → Bool
  | PodLifecycleDecision.allow_lifecycle_op => true
  | _ => false

/-- Pure 256-state finite model matching `cns_pods.evaluate_pod_lifecycle_gate`. -/
def evalPodLifecycleGateModel
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    PodLifecycleDecision :=
  if !privacyPinValid then PodLifecycleDecision.deny_policy_pin_tampered
  else if !topologyValid then PodLifecycleDecision.deny_invalid_topology
  else if !mirrorHealthy then PodLifecycleDecision.deny_mirror_unhealthy
  else if !epicPartitionUnique then PodLifecycleDecision.deny_split_epic_assignment
  else if !noActiveLeases then PodLifecycleDecision.deny_active_lease
  else if !parityVerified then PodLifecycleDecision.deny_parity_mismatch
  else if !cutoverAtomic then PodLifecycleDecision.deny_cutover_not_atomic
  else if !noDestructiveCleanup then PodLifecycleDecision.deny_destructive_cleanup
  else PodLifecycleDecision.allow_lifecycle_op

/-- Wrapper preserving exact positional parameter order of Python gate function. -/
def evaluatePodLifecycleGate
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    PodLifecycleDecision :=
  if !privacyPinValid then PodLifecycleDecision.deny_policy_pin_tampered
  else if !topologyValid then PodLifecycleDecision.deny_invalid_topology
  else if !mirrorHealthy then PodLifecycleDecision.deny_mirror_unhealthy
  else if !epicPartitionUnique then PodLifecycleDecision.deny_split_epic_assignment
  else if !noActiveLeases then PodLifecycleDecision.deny_active_lease
  else if !parityVerified then PodLifecycleDecision.deny_parity_mismatch
  else if !cutoverAtomic then PodLifecycleDecision.deny_cutover_not_atomic
  else if !noDestructiveCleanup then PodLifecycleDecision.deny_destructive_cleanup
  else PodLifecycleDecision.allow_lifecycle_op

theorem table_matches_model
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup =
    evalPodLifecycleGateModel privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup := by
  rfl

/-- (1) Tampered out-of-band human privacy pins always deny lifecycle operations. -/
theorem privacy_pin_tampered_always_denied
    (topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    evaluatePodLifecycleGate false topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup =
      PodLifecycleDecision.deny_policy_pin_tampered ∧
    isAllowDecision (evaluatePodLifecycleGate false topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  exact ⟨rfl, rfl⟩

/-- (2) Invalid pod topology parameters always deny lifecycle operations. -/
theorem invalid_topology_always_denied
    (privacyPinValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodLifecycleGate privacyPinValid false mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> rfl

/-- (3) Unhealthy or missing pod bare mirrors block lifecycle progression. -/
theorem mirror_unhealthy_always_denied
    (privacyPinValid topologyValid epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodLifecycleGate privacyPinValid topologyValid false epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases topologyValid <;> rfl

/-- (4) Assigning the same epic to multiple authoritative pods is always denied. -/
theorem split_epic_assignment_always_denied
    (privacyPinValid topologyValid mirrorHealthy
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy false
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases topologyValid <;> cases mirrorHealthy <;> rfl

/-- (5) Any active claim or TTL lease blocks drain, rebalance, or relocation. -/
theorem active_lease_blocks_lifecycle_op
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      false parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases topologyValid <;> cases mirrorHealthy <;>
    cases epicPartitionUnique <;> rfl

/-- (6) Any object-count or SHA-256 parity mismatch blocks cutover. -/
theorem parity_mismatch_blocks_lifecycle_op
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases false cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases topologyValid <;> cases mirrorHealthy <;>
    cases epicPartitionUnique <;> cases noActiveLeases <;> rfl

/-- (7) Non-atomic cutovers are always denied. -/
theorem non_atomic_cutover_blocks_lifecycle_op
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified noDestructiveCleanup : Bool) :
    isAllowDecision (evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified false noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases topologyValid <;> cases mirrorHealthy <;>
    cases epicPartitionUnique <;> cases noActiveLeases <;> cases parityVerified <;> rfl

/-- (8) Autonomous destructive cleanup of pods or mirrors is always denied. -/
theorem destructive_cleanup_always_denied
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic : Bool) :
    isAllowDecision (evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic false) = false := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases topologyValid <;> cases mirrorHealthy <;>
    cases epicPartitionUnique <;> cases noActiveLeases <;> cases parityVerified <;>
    cases cutoverAtomic <;> rfl

/-- (9) Exact characterization: lifecycle op allowed iff all 8 safety invariants hold. -/
theorem allow_iff_all_invariants_hold
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup =
      PodLifecycleDecision.allow_lifecycle_op ↔
    (privacyPinValid = true ∧
     topologyValid = true ∧
     mirrorHealthy = true ∧
     epicPartitionUnique = true ∧
     noActiveLeases = true ∧
     parityVerified = true ∧
     cutoverAtomic = true ∧
     noDestructiveCleanup = true) := by
  rw [table_matches_model]
  cases privacyPinValid <;> cases topologyValid <;> cases mirrorHealthy <;>
    cases epicPartitionUnique <;> cases noActiveLeases <;> cases parityVerified <;>
    cases cutoverAtomic <;> cases noDestructiveCleanup <;> decide

/-- (10) Safe lifecycle invariant: any allowed op satisfies all 8 safety properties. -/
theorem safe_pod_lifecycle_invariant
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool)
    (h : isAllowDecision (evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup) = true) :
    privacyPinValid = true ∧
    topologyValid = true ∧
    mirrorHealthy = true ∧
    epicPartitionUnique = true ∧
    noActiveLeases = true ∧
    parityVerified = true ∧
    cutoverAtomic = true ∧
    noDestructiveCleanup = true := by
  have hall : evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup =
      PodLifecycleDecision.allow_lifecycle_op := by
    cases hdec : evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup <;>
      simp [hdec, isAllowDecision] at h ⊢
  exact (allow_iff_all_invariants_hold privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
    noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup).mp hall

/-- Exhaustive coverage over all 9 `PodLifecycleDecision` constructors. -/
theorem gate_exhaustive_coverage
    (privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
     noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup = PodLifecycleDecision.deny_policy_pin_tampered ∨
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup = PodLifecycleDecision.deny_invalid_topology ∨
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup = PodLifecycleDecision.deny_mirror_unhealthy ∨
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup = PodLifecycleDecision.deny_split_epic_assignment ∨
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup = PodLifecycleDecision.deny_active_lease ∨
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup = PodLifecycleDecision.deny_parity_mismatch ∨
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup = PodLifecycleDecision.deny_cutover_not_atomic ∨
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup = PodLifecycleDecision.deny_destructive_cleanup ∨
    evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
      noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup = PodLifecycleDecision.allow_lifecycle_op := by
  cases evaluatePodLifecycleGate privacyPinValid topologyValid mirrorHealthy epicPartitionUnique
    noActiveLeases parityVerified cutoverAtomic noDestructiveCleanup <;> decide

end CnsFormal.PodLifecycleGateMatrix
