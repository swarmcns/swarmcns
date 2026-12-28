/-
  RaceRollUpCommitGateMatrix.lean (#110) — Finite-domain verification of SwarmCNS
  Receipt-Gated race:<K> Roll-Up Commit & Sibling Lease Supersession Gate.

  Mirrors framework/cns_cortex.py:evaluate_race_rollup_commit_gate across all 256 states.
-/

namespace CnsFormal.RaceRollUpCommitGateMatrix

inductive RaceRollUpCommitDecision where
  | deny_unverified_fact
  | deny_vacuous_proof
  | deny_statement_sha_drift
  | deny_scope_or_envelope_violation
  | deny_stale_epoch
  | deny_rollup_merkle_or_tiebreak
  | deny_loser_branch_deletion
  | allow_commit_and_supersede
  deriving DecidableEq, Repr, BEq

def isAllowDecision : RaceRollUpCommitDecision → Bool
  | RaceRollUpCommitDecision.allow_commit_and_supersede => true
  | _ => false

def supersedesSiblings : RaceRollUpCommitDecision → Bool
  | RaceRollUpCommitDecision.allow_commit_and_supersede => true
  | _ => false

def deletesLoserBranches : RaceRollUpCommitDecision → Bool
  | _ => false

/-- Pure 256-state finite model matching `cns_cortex.evaluate_race_rollup_commit_gate`. -/
def evalRaceRollUpCommitGateModel
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid
     noLoserBranchDeletion : Bool) :
    RaceRollUpCommitDecision :=
  if !receiptPresent || !receiptValid then RaceRollUpCommitDecision.deny_unverified_fact
  else if !noVacuityClean then RaceRollUpCommitDecision.deny_vacuous_proof
  else if !statementShaMatched then RaceRollUpCommitDecision.deny_statement_sha_drift
  else if !scopeAndEnvelopeValid then RaceRollUpCommitDecision.deny_scope_or_envelope_violation
  else if !fencingEpochMatched then RaceRollUpCommitDecision.deny_stale_epoch
  else if !merkleRollupAndTiebreakValid then RaceRollUpCommitDecision.deny_rollup_merkle_or_tiebreak
  else if !noLoserBranchDeletion then RaceRollUpCommitDecision.deny_loser_branch_deletion
  else RaceRollUpCommitDecision.allow_commit_and_supersede

/-- 256-state Race Roll-Up Commit Gate exported directly from
    `cns_cortex.evaluate_race_rollup_commit_gate`. -/
def evaluateRaceRollUpCommitGate :
    Bool → Bool → Bool → Bool → Bool → Bool → Bool → Bool → RaceRollUpCommitDecision
  | false, false, false, false, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, false, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, false, true, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, false, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, false, true, true, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, false, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, false, true, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, false, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | false, true, true, true, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, false, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, false, true, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, false, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, false, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, false, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, false, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, false, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, false, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, false, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, false, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, false, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, true, false, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, true, false, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, true, false, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, true, false, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, true, true, false, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, true, true, false, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, true, true, true, false => RaceRollUpCommitDecision.deny_unverified_fact
  | true, false, true, true, true, true, true, true => RaceRollUpCommitDecision.deny_unverified_fact
  | true, true, false, false, false, false, false, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, false, false, false, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, false, false, true, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, false, false, true, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, false, true, false, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, false, true, false, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, false, true, true, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, false, true, true, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, true, false, false, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, true, false, false, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, true, false, true, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, true, false, true, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, true, true, false, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, true, true, false, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, true, true, true, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, false, true, true, true, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, false, false, false, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, false, false, false, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, false, false, true, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, false, false, true, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, false, true, false, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, false, true, false, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, false, true, true, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, false, true, true, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, true, false, false, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, true, false, false, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, true, false, true, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, true, false, true, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, true, true, false, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, true, true, false, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, true, true, true, false => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, false, true, true, true, true, true => RaceRollUpCommitDecision.deny_vacuous_proof
  | true, true, true, false, false, false, false, false => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, false, false, false, true => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, false, false, true, false => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, false, false, true, true => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, false, true, false, false => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, false, true, false, true => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, false, true, true, false => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, false, true, true, true => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, true, false, false, false => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, true, false, false, true => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, true, false, true, false => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, true, false, true, true => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, true, true, false, false => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, true, true, false, true => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, true, true, true, false => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, false, true, true, true, true => RaceRollUpCommitDecision.deny_statement_sha_drift
  | true, true, true, true, false, false, false, false => RaceRollUpCommitDecision.deny_scope_or_envelope_violation
  | true, true, true, true, false, false, false, true => RaceRollUpCommitDecision.deny_scope_or_envelope_violation
  | true, true, true, true, false, false, true, false => RaceRollUpCommitDecision.deny_scope_or_envelope_violation
  | true, true, true, true, false, false, true, true => RaceRollUpCommitDecision.deny_scope_or_envelope_violation
  | true, true, true, true, false, true, false, false => RaceRollUpCommitDecision.deny_scope_or_envelope_violation
  | true, true, true, true, false, true, false, true => RaceRollUpCommitDecision.deny_scope_or_envelope_violation
  | true, true, true, true, false, true, true, false => RaceRollUpCommitDecision.deny_scope_or_envelope_violation
  | true, true, true, true, false, true, true, true => RaceRollUpCommitDecision.deny_scope_or_envelope_violation
  | true, true, true, true, true, false, false, false => RaceRollUpCommitDecision.deny_stale_epoch
  | true, true, true, true, true, false, false, true => RaceRollUpCommitDecision.deny_stale_epoch
  | true, true, true, true, true, false, true, false => RaceRollUpCommitDecision.deny_stale_epoch
  | true, true, true, true, true, false, true, true => RaceRollUpCommitDecision.deny_stale_epoch
  | true, true, true, true, true, true, false, false => RaceRollUpCommitDecision.deny_rollup_merkle_or_tiebreak
  | true, true, true, true, true, true, false, true => RaceRollUpCommitDecision.deny_rollup_merkle_or_tiebreak
  | true, true, true, true, true, true, true, false => RaceRollUpCommitDecision.deny_loser_branch_deletion
  | true, true, true, true, true, true, true, true => RaceRollUpCommitDecision.allow_commit_and_supersede

theorem table_matches_model
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid
     noLoserBranchDeletion : Bool) :
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean
      statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion =
    evalRaceRollUpCommitGateModel receiptPresent receiptValid noVacuityClean
      statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion := by
  cases receiptPresent <;> cases receiptValid <;> cases noVacuityClean <;>
    cases statementShaMatched <;> cases scopeAndEnvelopeValid <;>
    cases fencingEpochMatched <;> cases merkleRollupAndTiebreakValid <;>
    cases noLoserBranchDeletion <;> rfl

/-- (1) Missing or invalid verification receipts never commit or supersede racing siblings. -/
theorem unverified_fact_never_supersedes_siblings
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid
     noLoserBranchDeletion : Bool)
    (hunver : receiptPresent = false ∨ receiptValid = false) :
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean
      statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion =
      RaceRollUpCommitDecision.deny_unverified_fact ∧
    supersedesSiblings (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion) = false ∧
    isAllowDecision (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion) = false := by
  repeat rw [table_matches_model]
  cases hunver with
  | inl h =>
    subst h
    exact ⟨rfl, rfl, rfl⟩
  | inr h =>
    subst h
    cases receiptPresent <;> exact ⟨rfl, rfl, rfl⟩

/-- (2) Vacuous or incomplete proof candidates never commit or supersede siblings. -/
theorem vacuous_proof_always_denied
    (receiptPresent receiptValid statementShaMatched
     scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid
     noLoserBranchDeletion : Bool) :
    isAllowDecision (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      false statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion) = false := by
  rw [table_matches_model]
  cases receiptPresent <;> cases receiptValid <;> rfl

/-- (3) Pinned statement or contract SHA-256 drift is unconditionally rejected. -/
theorem statement_sha_drift_rejected
    (receiptPresent receiptValid noVacuityClean
     scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid
     noLoserBranchDeletion : Bool) :
    isAllowDecision (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean false scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion) = false ∧
    supersedesSiblings (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean false scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion) = false := by
  repeat rw [table_matches_model]
  cases receiptPresent <;> cases receiptValid <;> cases noVacuityClean <;>
    exact ⟨rfl, rfl⟩

/-- (4) PRIV-06 scope or non-widening subtask envelope violations are always denied. -/
theorem scope_or_envelope_violation_denied
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     fencingEpochMatched merkleRollupAndTiebreakValid noLoserBranchDeletion : Bool) :
    isAllowDecision (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched false fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion) = false := by
  rw [table_matches_model]
  cases receiptPresent <;> cases receiptValid <;> cases noVacuityClean <;>
    cases statementShaMatched <;> rfl

/-- (5) Stale claim_epoch or pod_epoch fencing mismatches are always denied. -/
theorem stale_epoch_always_denied
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     scopeAndEnvelopeValid merkleRollupAndTiebreakValid noLoserBranchDeletion : Bool) :
    isAllowDecision (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched scopeAndEnvelopeValid false
      merkleRollupAndTiebreakValid noLoserBranchDeletion) = false := by
  rw [table_matches_model]
  cases receiptPresent <;> cases receiptValid <;> cases noVacuityClean <;>
    cases statementShaMatched <;> cases scopeAndEnvelopeValid <;> rfl

/-- (6) Invalid RollUpDecisionNode Merkle fold or compression tie-break is always denied. -/
theorem rollup_merkle_or_tiebreak_invalid_denied
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     scopeAndEnvelopeValid fencingEpochMatched noLoserBranchDeletion : Bool) :
    isAllowDecision (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      false noLoserBranchDeletion) = false := by
  rw [table_matches_model]
  cases receiptPresent <;> cases receiptValid <;> cases noVacuityClean <;>
    cases statementShaMatched <;> cases scopeAndEnvelopeValid <;>
    cases fencingEpochMatched <;> rfl

/-- (7) Destructive deletion of superseded loser branches or helper lemmas is always denied. -/
theorem loser_branch_deletion_denied
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid : Bool) :
    isAllowDecision (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid false) = false ∧
    supersedesSiblings (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid false) = false ∧
    deletesLoserBranches (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid false) = false ∧
    deletesLoserBranches (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid true) = false := by
  repeat rw [table_matches_model]
  cases receiptPresent <;> cases receiptValid <;> cases noVacuityClean <;>
    cases statementShaMatched <;> cases scopeAndEnvelopeValid <;>
    cases fencingEpochMatched <;> cases merkleRollupAndTiebreakValid <;>
    exact ⟨rfl, rfl, rfl, rfl⟩

/-- (8) Exact characterization: roll-up commit and supersession allowed iff all 8 invariants hold. -/
theorem allow_iff_all_8_hold
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid
     noLoserBranchDeletion : Bool) :
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean
      statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion =
      RaceRollUpCommitDecision.allow_commit_and_supersede ↔
    (receiptPresent = true ∧
     receiptValid = true ∧
     noVacuityClean = true ∧
     statementShaMatched = true ∧
     scopeAndEnvelopeValid = true ∧
     fencingEpochMatched = true ∧
     merkleRollupAndTiebreakValid = true ∧
     noLoserBranchDeletion = true) := by
  rw [table_matches_model]
  cases receiptPresent <;> cases receiptValid <;> cases noVacuityClean <;>
    cases statementShaMatched <;> cases scopeAndEnvelopeValid <;>
    cases fencingEpochMatched <;> cases merkleRollupAndTiebreakValid <;>
    cases noLoserBranchDeletion <;> decide

/-- (9) Safe roll-up invariant: any allowed commit satisfies all 8 safety properties. -/
theorem safe_race_rollup_invariant
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid
     noLoserBranchDeletion : Bool)
    (h : isAllowDecision (evaluateRaceRollUpCommitGate receiptPresent receiptValid
      noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion) = true) :
    receiptPresent = true ∧
    receiptValid = true ∧
    noVacuityClean = true ∧
    statementShaMatched = true ∧
    scopeAndEnvelopeValid = true ∧
    fencingEpochMatched = true ∧
    merkleRollupAndTiebreakValid = true ∧
    noLoserBranchDeletion = true := by
  have hall : evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean
      statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion =
      RaceRollUpCommitDecision.allow_commit_and_supersede := by
    cases hdec : evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean
      statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
      merkleRollupAndTiebreakValid noLoserBranchDeletion <;>
      simp [hdec, isAllowDecision] at h ⊢
  exact (allow_iff_all_8_hold receiptPresent receiptValid noVacuityClean
    statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
    merkleRollupAndTiebreakValid noLoserBranchDeletion).mp hall

/-- Exhaustive coverage over all 8 `RaceRollUpCommitDecision` constructors. -/
theorem gate_exhaustive_coverage
    (receiptPresent receiptValid noVacuityClean statementShaMatched
     scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid
     noLoserBranchDeletion : Bool) :
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid noLoserBranchDeletion = RaceRollUpCommitDecision.deny_unverified_fact ∨
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid noLoserBranchDeletion = RaceRollUpCommitDecision.deny_vacuous_proof ∨
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid noLoserBranchDeletion = RaceRollUpCommitDecision.deny_statement_sha_drift ∨
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid noLoserBranchDeletion = RaceRollUpCommitDecision.deny_scope_or_envelope_violation ∨
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid noLoserBranchDeletion = RaceRollUpCommitDecision.deny_stale_epoch ∨
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid noLoserBranchDeletion = RaceRollUpCommitDecision.deny_rollup_merkle_or_tiebreak ∨
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid noLoserBranchDeletion = RaceRollUpCommitDecision.deny_loser_branch_deletion ∨
    evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean statementShaMatched scopeAndEnvelopeValid fencingEpochMatched merkleRollupAndTiebreakValid noLoserBranchDeletion = RaceRollUpCommitDecision.allow_commit_and_supersede := by
  cases evaluateRaceRollUpCommitGate receiptPresent receiptValid noVacuityClean
    statementShaMatched scopeAndEnvelopeValid fencingEpochMatched
    merkleRollupAndTiebreakValid noLoserBranchDeletion <;> decide

end CnsFormal.RaceRollUpCommitGateMatrix
