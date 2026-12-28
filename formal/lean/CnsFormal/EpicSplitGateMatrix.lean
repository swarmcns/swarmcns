/-
  EpicSplitGateMatrix.lean (#108) — Finite-domain verification of SwarmCNS
  Safe Multi-Mount `cns epic split` Gate (10-Bool, 2^10 = 1,024 states -> 11 outcomes).

  Mirrors framework/cns_epic_split.py:evaluate_epic_split_gate 1:1.
  Preserves single-authoritative-mount invariants (PodLifecycleGateMatrix #107),
  PRIV-06 non-interference on upward scope narrowing, receipt/evidence SHA-256 parity,
  crash-safe tombstone-before-CAS cutover, and zero autonomous deletions.
-/

namespace CnsFormal.EpicSplitGateMatrix

inductive EpicSplitDecision where
  | deny_policy_pin_or_scope_widening
  | deny_plaintext_index_leak
  | deny_multi_mount_or_overlapping_partition
  | deny_mutex_order
  | deny_active_lease_or_split_journal
  | deny_dag_or_wake_barrier_invalid
  | deny_priv06_unredacted_narrowing
  | deny_receipt_or_acceptance_mismatch
  | deny_cutover_order_unsafe
  | deny_destructive_cleanup
  | allow_epic_split
  deriving DecidableEq, Repr, BEq

def isAllowDecision : EpicSplitDecision → Bool
  | EpicSplitDecision.allow_epic_split => true
  | _ => false

/-- Pure 1,024-state finite model matching `cns_epic_split.evaluate_epic_split_gate`. -/
def evalEpicSplitGateModel
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    EpicSplitDecision :=
  if !privacyPinAndScopeLeq then EpicSplitDecision.deny_policy_pin_or_scope_widening
  else if !plaintextIndexPolicyHonored then EpicSplitDecision.deny_plaintext_index_leak
  else if !partitionDisjointAndSingleMount then EpicSplitDecision.deny_multi_mount_or_overlapping_partition
  else if !mutexOrderMonotonic then EpicSplitDecision.deny_mutex_order
  else if !noActiveLeasesOrJournalOnMoving then EpicSplitDecision.deny_active_lease_or_split_journal
  else if !dagAndWakeBarriersValid then EpicSplitDecision.deny_dag_or_wake_barrier_invalid
  else if !lineageLinksPriv06Safe then EpicSplitDecision.deny_priv06_unredacted_narrowing
  else if !receiptsAndAcceptancePreserved then EpicSplitDecision.deny_receipt_or_acceptance_mismatch
  else if !cutoverTombstonesBeforeConfigCas then EpicSplitDecision.deny_cutover_order_unsafe
  else if !noDestructiveCleanup then EpicSplitDecision.deny_destructive_cleanup
  else EpicSplitDecision.allow_epic_split

/-- Wrapper preserving exact positional parameter order of Python gate function. -/
def evaluateEpicSplitGate
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    EpicSplitDecision :=
  if !privacyPinAndScopeLeq then EpicSplitDecision.deny_policy_pin_or_scope_widening
  else if !plaintextIndexPolicyHonored then EpicSplitDecision.deny_plaintext_index_leak
  else if !partitionDisjointAndSingleMount then EpicSplitDecision.deny_multi_mount_or_overlapping_partition
  else if !mutexOrderMonotonic then EpicSplitDecision.deny_mutex_order
  else if !noActiveLeasesOrJournalOnMoving then EpicSplitDecision.deny_active_lease_or_split_journal
  else if !dagAndWakeBarriersValid then EpicSplitDecision.deny_dag_or_wake_barrier_invalid
  else if !lineageLinksPriv06Safe then EpicSplitDecision.deny_priv06_unredacted_narrowing
  else if !receiptsAndAcceptancePreserved then EpicSplitDecision.deny_receipt_or_acceptance_mismatch
  else if !cutoverTombstonesBeforeConfigCas then EpicSplitDecision.deny_cutover_order_unsafe
  else if !noDestructiveCleanup then EpicSplitDecision.deny_destructive_cleanup
  else EpicSplitDecision.allow_epic_split

theorem table_matches_model
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup =
    evalEpicSplitGateModel privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup := by
  rfl

/-- (1) Tampered privacy pins or downward scope widening (`scope(src) ≰ scope(dst)`) always deny. -/
theorem policy_pin_or_scope_widening_denied
    (plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    evaluateEpicSplitGate false plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup =
      EpicSplitDecision.deny_policy_pin_or_scope_widening ∧
    isAllowDecision (evaluateEpicSplitGate false plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup) = false := by
  rw [table_matches_model]
  exact ⟨rfl, rfl⟩

/-- (2) Violating `allow_plaintext_disk_index: false` on a private target mount is always denied. -/
theorem plaintext_index_leak_denied
    (privacyPinAndScopeLeq partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq false
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq <;> rfl

/-- (3) Binding one epic ID to multiple mounts or overlapping card partitions is always denied (#107 parity). -/
theorem multi_mount_epic_always_denied
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      false mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq <;> cases plaintextIndexPolicyHonored <;> rfl

/-- (4) Non-lexicographic multi-mount + epic mutex acquisition order is always denied. -/
theorem mutex_order_violation_denied
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount false noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq <;> cases plaintextIndexPolicyHonored <;>
    cases partitionDisjointAndSingleMount <;> rfl

/-- (5) Active worker claims, TTL leases, or uncommitted `.splitting_to.json` journals block split. -/
theorem active_lease_blocks_split
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic false
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq <;> cases plaintextIndexPolicyHonored <;>
    cases partitionDisjointAndSingleMount <;> cases mutexOrderMonotonic <;> rfl

/-- (6) Broken cross-cut DAG edges or missing `split_children` wake barriers are always denied. -/
theorem dag_or_wake_barrier_invalid_denied
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      false lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq <;> cases plaintextIndexPolicyHonored <;>
    cases partitionDisjointAndSingleMount <;> cases mutexOrderMonotonic <;>
    cases noActiveLeasesOrJournalOnMoving <;> rfl

/-- (7) Unredacted private IDs on source stubs when splitting into a stricter scope violate PRIV-06 and deny. -/
theorem priv06_unredacted_narrowing_denied
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid false receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq <;> cases plaintextIndexPolicyHonored <;>
    cases partitionDisjointAndSingleMount <;> cases mutexOrderMonotonic <;>
    cases noActiveLeasesOrJournalOnMoving <;> cases dagAndWakeBarriersValid <;> rfl

/-- (8) Any verify-receipt SHA-256 mismatch or acceptance drift blocks split. -/
theorem receipt_or_acceptance_mismatch_denied
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe false
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq <;> cases plaintextIndexPolicyHonored <;>
    cases partitionDisjointAndSingleMount <;> cases mutexOrderMonotonic <;>
    cases noActiveLeasesOrJournalOnMoving <;> cases dagAndWakeBarriersValid <;>
    cases lineageLinksPriv06Safe <;> rfl

/-- (9) Attempting config CAS cutover before writing source moved tombstones is always denied. -/
theorem cutover_order_unsafe_denied
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved noDestructiveCleanup : Bool) :
    isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      false noDestructiveCleanup) = false := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq <;> cases plaintextIndexPolicyHonored <;>
    cases partitionDisjointAndSingleMount <;> cases mutexOrderMonotonic <;>
    cases noActiveLeasesOrJournalOnMoving <;> cases dagAndWakeBarriersValid <;>
    cases lineageLinksPriv06Safe <;> cases receiptsAndAcceptancePreserved <;> rfl

/-- (10) Autonomous destructive cleanup of source epic files or evidence is always denied. -/
theorem destructive_cleanup_always_denied
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas : Bool) :
    isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas false) = false := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq <;> cases plaintextIndexPolicyHonored <;>
    cases partitionDisjointAndSingleMount <;> cases mutexOrderMonotonic <;>
    cases noActiveLeasesOrJournalOnMoving <;> cases dagAndWakeBarriersValid <;>
    cases lineageLinksPriv06Safe <;> cases receiptsAndAcceptancePreserved <;>
    cases cutoverTombstonesBeforeConfigCas <;> rfl

/-- (11) Exact characterization across all 1,024 states: `allow_epic_split` iff all 10 invariants hold. -/
theorem allow_epic_split_iff_all_10_hold
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup =
      EpicSplitDecision.allow_epic_split ↔
    (privacyPinAndScopeLeq = true ∧
     plaintextIndexPolicyHonored = true ∧
     partitionDisjointAndSingleMount = true ∧
     mutexOrderMonotonic = true ∧
     noActiveLeasesOrJournalOnMoving = true ∧
     dagAndWakeBarriersValid = true ∧
     lineageLinksPriv06Safe = true ∧
     receiptsAndAcceptancePreserved = true ∧
     cutoverTombstonesBeforeConfigCas = true ∧
     noDestructiveCleanup = true) := by
  rw [table_matches_model]
  cases privacyPinAndScopeLeq
  · constructor
    · intro h
      change EpicSplitDecision.deny_policy_pin_or_scope_widening = EpicSplitDecision.allow_epic_split at h
      cases h
    · intro h
      cases h.1
  · cases plaintextIndexPolicyHonored
    · constructor
      · intro h
        change EpicSplitDecision.deny_plaintext_index_leak = EpicSplitDecision.allow_epic_split at h
        cases h
      · intro h
        cases h.2.1
    · cases partitionDisjointAndSingleMount <;> cases mutexOrderMonotonic <;>
        cases noActiveLeasesOrJournalOnMoving <;> cases dagAndWakeBarriersValid <;>
        cases lineageLinksPriv06Safe <;> cases receiptsAndAcceptancePreserved <;>
        cases cutoverTombstonesBeforeConfigCas <;> cases noDestructiveCleanup <;> decide

/-- (12) Safe epic split invariant: any allowed split satisfies all 10 safety properties. -/
theorem safe_epic_split_invariant
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool)
    (h : isAllowDecision (evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup) = true) :
    privacyPinAndScopeLeq = true ∧
    plaintextIndexPolicyHonored = true ∧
    partitionDisjointAndSingleMount = true ∧
    mutexOrderMonotonic = true ∧
    noActiveLeasesOrJournalOnMoving = true ∧
    dagAndWakeBarriersValid = true ∧
    lineageLinksPriv06Safe = true ∧
    receiptsAndAcceptancePreserved = true ∧
    cutoverTombstonesBeforeConfigCas = true ∧
    noDestructiveCleanup = true := by
  have hall : evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup =
      EpicSplitDecision.allow_epic_split := by
    cases hdec : evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
      partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
      dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
      cutoverTombstonesBeforeConfigCas noDestructiveCleanup <;>
      simp [hdec, isAllowDecision] at h ⊢
  exact (allow_epic_split_iff_all_10_hold privacyPinAndScopeLeq plaintextIndexPolicyHonored
    partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
    dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
    cutoverTombstonesBeforeConfigCas noDestructiveCleanup).mp hall

/-- Exhaustive coverage over all 11 `EpicSplitDecision` constructors. -/
theorem gate_exhaustive_coverage
    (privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
     mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid
     lineageLinksPriv06Safe receiptsAndAcceptancePreserved
     cutoverTombstonesBeforeConfigCas noDestructiveCleanup : Bool) :
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_policy_pin_or_scope_widening ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_plaintext_index_leak ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_multi_mount_or_overlapping_partition ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_mutex_order ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_active_lease_or_split_journal ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_dag_or_wake_barrier_invalid ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_priv06_unredacted_narrowing ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_receipt_or_acceptance_mismatch ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_cutover_order_unsafe ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.deny_destructive_cleanup ∨
    evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored partitionDisjointAndSingleMount
      mutexOrderMonotonic noActiveLeasesOrJournalOnMoving dagAndWakeBarriersValid lineageLinksPriv06Safe
      receiptsAndAcceptancePreserved cutoverTombstonesBeforeConfigCas noDestructiveCleanup = EpicSplitDecision.allow_epic_split := by
  cases evaluateEpicSplitGate privacyPinAndScopeLeq plaintextIndexPolicyHonored
    partitionDisjointAndSingleMount mutexOrderMonotonic noActiveLeasesOrJournalOnMoving
    dagAndWakeBarriersValid lineageLinksPriv06Safe receiptsAndAcceptancePreserved
    cutoverTombstonesBeforeConfigCas noDestructiveCleanup <;> decide

end CnsFormal.EpicSplitGateMatrix
