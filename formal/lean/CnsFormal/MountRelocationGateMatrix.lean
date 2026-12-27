/-
  MountRelocationGateMatrix.lean (#106) — Finite-domain verification of SwarmCNS
  Safe Authoritative Mount Relocation (4-phase fail-closed state machine).

  Mirrors framework/cns_storage_relocate.py:evaluate_mount_relocation_gate exactly.
-/

namespace CnsFormal.MountRelocationGateMatrix

inductive MountRelocationDecision where
  | deny_split_mount_epic
  | deny_invalid_or_same_mount
  | deny_mutex_order
  | deny_active_lease
  | deny_source_not_quiesced
  | deny_parity_mismatch
  | deny_cutover_not_atomic
  | deny_destructive_cleanup
  | allow_relocate
  deriving DecidableEq, Repr, BEq

def isAllowDecision : MountRelocationDecision → Bool
  | MountRelocationDecision.allow_relocate => true
  | _ => false

/-- Pure 256-state finite model matching `cns_storage_relocate.evaluate_mount_relocation_gate`. -/
def evalMountRelocationGateModel
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    MountRelocationDecision :=
  if !singleMountValid then MountRelocationDecision.deny_split_mount_epic
  else if !targetMountValid then MountRelocationDecision.deny_invalid_or_same_mount
  else if !mutexOrderMonotonic then MountRelocationDecision.deny_mutex_order
  else if !noActiveLeases then MountRelocationDecision.deny_active_lease
  else if !sourceQuiesced then MountRelocationDecision.deny_source_not_quiesced
  else if !parityVerified then MountRelocationDecision.deny_parity_mismatch
  else if !cutoverAtomic then MountRelocationDecision.deny_cutover_not_atomic
  else if !noDestructiveCleanup then MountRelocationDecision.deny_destructive_cleanup
  else MountRelocationDecision.allow_relocate

/-- Wrapper preserving exact positional parameter order of Python gate function. -/
def evaluateMountRelocationGate
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    MountRelocationDecision :=
  if !singleMountValid then MountRelocationDecision.deny_split_mount_epic
  else if !targetMountValid then MountRelocationDecision.deny_invalid_or_same_mount
  else if !mutexOrderMonotonic then MountRelocationDecision.deny_mutex_order
  else if !noActiveLeases then MountRelocationDecision.deny_active_lease
  else if !sourceQuiesced then MountRelocationDecision.deny_source_not_quiesced
  else if !parityVerified then MountRelocationDecision.deny_parity_mismatch
  else if !cutoverAtomic then MountRelocationDecision.deny_cutover_not_atomic
  else if !noDestructiveCleanup then MountRelocationDecision.deny_destructive_cleanup
  else MountRelocationDecision.allow_relocate

theorem table_matches_model
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup =
    evalMountRelocationGateModel singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup := by
  rfl

/-- (1) Epics split across two writable mounts are always denied. -/
theorem split_mount_epic_always_denied
    (targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    evaluateMountRelocationGate false targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup =
      MountRelocationDecision.deny_split_mount_epic ∧
    isAllowDecision (evaluateMountRelocationGate false targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  exact ⟨rfl, rfl⟩

/-- (2) Invalid, unregistered, or same source/target mounts are always denied. -/
theorem invalid_or_same_mount_always_denied
    (singleMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateMountRelocationGate singleMountValid false mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases singleMountValid <;> rfl

/-- (3) Non-monotonic multi-mount mutex acquisition order is always denied. -/
theorem mutex_order_violation_always_denied
    (singleMountValid targetMountValid noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateMountRelocationGate singleMountValid targetMountValid false noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases singleMountValid <;> cases targetMountValid <;> rfl

/-- (4) Any active claim or TTL lease held on source blocks relocation. -/
theorem active_lease_blocks_relocation
    (singleMountValid targetMountValid mutexOrderMonotonic
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic false
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases singleMountValid <;> cases targetMountValid <;> cases mutexOrderMonotonic <;> rfl

/-- (5) Unquiesced source mounts cannot cut over. -/
theorem unquiesced_source_blocks_relocation
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      false parityVerified cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases singleMountValid <;> cases targetMountValid <;> cases mutexOrderMonotonic <;> cases noActiveLeases <;> rfl

/-- (6) Any object-count or SHA-256 parity mismatch blocks cutover. -/
theorem parity_mismatch_blocks_cutover
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced cutoverAtomic noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced false cutoverAtomic noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases singleMountValid <;> cases targetMountValid <;> cases mutexOrderMonotonic <;>
    cases noActiveLeases <;> cases sourceQuiesced <;> rfl

/-- (7) Non-atomic cutovers are always denied. -/
theorem non_atomic_cutover_blocks_relocation
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified false noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases singleMountValid <;> cases targetMountValid <;> cases mutexOrderMonotonic <;>
    cases noActiveLeases <;> cases sourceQuiesced <;> cases parityVerified <;> rfl

/-- (8) Autonomous destructive cleanup of the source mount is always denied. -/
theorem destructive_cleanup_always_denied
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic : Bool) :
    isAllowDecision (evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic false) = false := by
  rw [table_matches_model]
  cases singleMountValid <;> cases targetMountValid <;> cases mutexOrderMonotonic <;>
    cases noActiveLeases <;> cases sourceQuiesced <;> cases parityVerified <;>
    cases cutoverAtomic <;> rfl

/-- (9) Exact characterization: relocation is allowed iff all 8 safety invariants hold. -/
theorem allow_iff_all_invariants_hold
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup =
      MountRelocationDecision.allow_relocate ↔
    (singleMountValid = true ∧
     targetMountValid = true ∧
     mutexOrderMonotonic = true ∧
     noActiveLeases = true ∧
     sourceQuiesced = true ∧
     parityVerified = true ∧
     cutoverAtomic = true ∧
     noDestructiveCleanup = true) := by
  rw [table_matches_model]
  cases singleMountValid <;> cases targetMountValid <;> cases mutexOrderMonotonic <;>
    cases noActiveLeases <;> cases sourceQuiesced <;> cases parityVerified <;>
    cases cutoverAtomic <;> cases noDestructiveCleanup <;> decide

/-- (10) Safe relocation invariant: any allowed cutover satisfies all 8 safety properties. -/
theorem safe_relocation_invariant
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool)
    (h : isAllowDecision (evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup) = true) :
    singleMountValid = true ∧
    targetMountValid = true ∧
    mutexOrderMonotonic = true ∧
    noActiveLeases = true ∧
    sourceQuiesced = true ∧
    parityVerified = true ∧
    cutoverAtomic = true ∧
    noDestructiveCleanup = true := by
  have hall : evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup =
      MountRelocationDecision.allow_relocate := by
    cases hdec : evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup <;>
      simp [hdec, isAllowDecision] at h ⊢
  exact (allow_iff_all_invariants_hold singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
    sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup).mp hall

/-- Exhaustive coverage over all 9 `MountRelocationDecision` constructors. -/
theorem gate_exhaustive_coverage
    (singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
     sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup : Bool) :
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup = MountRelocationDecision.deny_split_mount_epic ∨
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup = MountRelocationDecision.deny_invalid_or_same_mount ∨
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup = MountRelocationDecision.deny_mutex_order ∨
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup = MountRelocationDecision.deny_active_lease ∨
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup = MountRelocationDecision.deny_source_not_quiesced ∨
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup = MountRelocationDecision.deny_parity_mismatch ∨
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup = MountRelocationDecision.deny_cutover_not_atomic ∨
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup = MountRelocationDecision.deny_destructive_cleanup ∨
    evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
      sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup = MountRelocationDecision.allow_relocate := by
  cases evaluateMountRelocationGate singleMountValid targetMountValid mutexOrderMonotonic noActiveLeases
    sourceQuiesced parityVerified cutoverAtomic noDestructiveCleanup <;> decide

end CnsFormal.MountRelocationGateMatrix
