/-
  SingleUseApprovalGateMatrix.lean (#103) — Finite-domain verification of SwarmCNS
  Single-Use Cryptographic Approval Token Gate.

  Mirrors framework/cns_action_policy.py:evaluate_single_use_approval_gate exactly.
-/

namespace CnsFormal.SingleUseApprovalGateMatrix

inductive SingleUseApprovalDecision where
  | deny_missing
  | deny_untrusted_origin
  | deny_revoked
  | deny_args_mismatch
  | deny_expired
  | deny_replayed
  | deny_lock_contention
  | allow_consume_once
  deriving DecidableEq, Repr, BEq

def isAllowDecision : SingleUseApprovalDecision → Bool
  | SingleUseApprovalDecision.allow_consume_once => true
  | _ => false

/-- Pure 128-state finite model matching `cns_action_policy.evaluate_single_use_approval_gate`. -/
def evalSingleUseApprovalGateModel
    (tokenExists humanOriginVerified isRevokedOrDenied
     argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired : Bool) :
    SingleUseApprovalDecision :=
  if !tokenExists then SingleUseApprovalDecision.deny_missing
  else if !humanOriginVerified then SingleUseApprovalDecision.deny_untrusted_origin
  else if isRevokedOrDenied then SingleUseApprovalDecision.deny_revoked
  else if !argsHashMatched then SingleUseApprovalDecision.deny_args_mismatch
  else if !isUnexpired then SingleUseApprovalDecision.deny_expired
  else if alreadyConsumed then SingleUseApprovalDecision.deny_replayed
  else if !atomicLockAcquired then SingleUseApprovalDecision.deny_lock_contention
  else SingleUseApprovalDecision.allow_consume_once

/-- Wrapper preserving exact positional parameter order of Python gate function. -/
def evaluateSingleUseApprovalGate
    (tokenExists humanOriginVerified isRevokedOrDenied
     argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired : Bool) :
    SingleUseApprovalDecision :=
  if !tokenExists then SingleUseApprovalDecision.deny_missing
  else if !humanOriginVerified then SingleUseApprovalDecision.deny_untrusted_origin
  else if isRevokedOrDenied then SingleUseApprovalDecision.deny_revoked
  else if !argsHashMatched then SingleUseApprovalDecision.deny_args_mismatch
  else if !isUnexpired then SingleUseApprovalDecision.deny_expired
  else if alreadyConsumed then SingleUseApprovalDecision.deny_replayed
  else if !atomicLockAcquired then SingleUseApprovalDecision.deny_lock_contention
  else SingleUseApprovalDecision.allow_consume_once

theorem table_matches_model
    (tokenExists humanOriginVerified isRevokedOrDenied
     argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired : Bool) :
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired =
    evalSingleUseApprovalGateModel tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired := by
  cases tokenExists <;> cases humanOriginVerified <;> cases isRevokedOrDenied <;>
    cases argsHashMatched <;> cases isUnexpired <;> cases alreadyConsumed <;>
    cases atomicLockAcquired <;> rfl

/-- (1) Missing token is always denied. -/
theorem missing_token_always_denied
    (humanOriginVerified isRevokedOrDenied argsHashMatched
     isUnexpired alreadyConsumed atomicLockAcquired : Bool) :
    isAllowDecision (evaluateSingleUseApprovalGate false humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired) = false := by
  rw [table_matches_model]
  rfl

/-- (2) Untrusted (non-human) approval origin is always denied. -/
theorem untrusted_origin_always_denied
    (tokenExists isRevokedOrDenied argsHashMatched
     isUnexpired alreadyConsumed atomicLockAcquired : Bool) :
    isAllowDecision (evaluateSingleUseApprovalGate tokenExists false isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired) = false := by
  rw [table_matches_model]
  cases tokenExists <;> rfl

/-- (3) Revoked or denied token is always rejected. -/
theorem revoked_token_always_denied
    (tokenExists humanOriginVerified argsHashMatched
     isUnexpired alreadyConsumed atomicLockAcquired : Bool) :
    isAllowDecision (evaluateSingleUseApprovalGate tokenExists humanOriginVerified true
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired) = false := by
  rw [table_matches_model]
  cases tokenExists <;> cases humanOriginVerified <;> rfl

/-- (4) Any argument-hash mismatch (even 1-byte mutation) is always rejected. -/
theorem args_mismatch_always_denied
    (tokenExists humanOriginVerified isRevokedOrDenied
     isUnexpired alreadyConsumed atomicLockAcquired : Bool) :
    isAllowDecision (evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      false isUnexpired alreadyConsumed atomicLockAcquired) = false := by
  rw [table_matches_model]
  cases tokenExists <;> cases humanOriginVerified <;> cases isRevokedOrDenied <;> rfl

/-- (5) Expired token is always rejected. -/
theorem expired_token_always_denied
    (tokenExists humanOriginVerified isRevokedOrDenied
     argsHashMatched alreadyConsumed atomicLockAcquired : Bool) :
    isAllowDecision (evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched false alreadyConsumed atomicLockAcquired) = false := by
  rw [table_matches_model]
  cases tokenExists <;> cases humanOriginVerified <;> cases isRevokedOrDenied <;>
    cases argsHashMatched <;> rfl

/-- (6) Already-consumed token can never be replayed. -/
theorem replayed_token_always_denied
    (tokenExists humanOriginVerified isRevokedOrDenied
     argsHashMatched isUnexpired atomicLockAcquired : Bool) :
    isAllowDecision (evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired true atomicLockAcquired) = false := by
  rw [table_matches_model]
  cases tokenExists <;> cases humanOriginVerified <;> cases isRevokedOrDenied <;>
    cases argsHashMatched <;> cases isUnexpired <;> rfl

/-- (7) Consumption without exclusive atomic lock is always rejected. -/
theorem unlocked_consume_always_denied
    (tokenExists humanOriginVerified isRevokedOrDenied
     argsHashMatched isUnexpired alreadyConsumed : Bool) :
    isAllowDecision (evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed false) = false := by
  rw [table_matches_model]
  cases tokenExists <;> cases humanOriginVerified <;> cases isRevokedOrDenied <;>
    cases argsHashMatched <;> cases isUnexpired <;> cases alreadyConsumed <;> rfl

/-- (8) Exact characterization: consumption is allowed iff all 7 safety preconditions hold. -/
theorem allow_iff_all_preconditions_hold
    (tokenExists humanOriginVerified isRevokedOrDenied
     argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired : Bool) :
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired =
      SingleUseApprovalDecision.allow_consume_once ↔
    (tokenExists = true ∧
     humanOriginVerified = true ∧
     isRevokedOrDenied = false ∧
     argsHashMatched = true ∧
     isUnexpired = true ∧
     alreadyConsumed = false ∧
     atomicLockAcquired = true) := by
  rw [table_matches_model]
  cases tokenExists <;> cases humanOriginVerified <;> cases isRevokedOrDenied <;>
    cases argsHashMatched <;> cases isUnexpired <;> cases alreadyConsumed <;>
    cases atomicLockAcquired <;> decide

/-- Exhaustive coverage over all 8 `SingleUseApprovalDecision` constructors. -/
theorem gate_exhaustive_coverage
    (tokenExists humanOriginVerified isRevokedOrDenied
     argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired : Bool) :
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired = SingleUseApprovalDecision.deny_missing ∨
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired = SingleUseApprovalDecision.deny_untrusted_origin ∨
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired = SingleUseApprovalDecision.deny_revoked ∨
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired = SingleUseApprovalDecision.deny_args_mismatch ∨
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired = SingleUseApprovalDecision.deny_expired ∨
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired = SingleUseApprovalDecision.deny_replayed ∨
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired = SingleUseApprovalDecision.deny_lock_contention ∨
    evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
      argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired = SingleUseApprovalDecision.allow_consume_once := by
  cases evaluateSingleUseApprovalGate tokenExists humanOriginVerified isRevokedOrDenied
    argsHashMatched isUnexpired alreadyConsumed atomicLockAcquired <;> decide

end CnsFormal.SingleUseApprovalGateMatrix
