/-
  ActionPolicyGateMatrix.lean (#102) — Finite-domain verification of SwarmCNS
  Declarative Default-Deny Action Policy Gate (cns/action_policy.yaml).

  Mirrors framework/cns_action_policy.py:evaluate_action_policy_gate exactly.
-/

namespace CnsFormal.ActionPolicyGateMatrix

inductive ActionPolicyDecision where
  | deny_escape_tool
  | deny_constitution
  | deny_forbid
  | deny_default
  | ask_human
  | allow_with_approval
  | allow
  deriving DecidableEq, Repr, BEq

def isAllowDecision : ActionPolicyDecision → Bool
  | ActionPolicyDecision.allow => true
  | ActionPolicyDecision.allow_with_approval => true
  | _ => false

/-- Pure 128-state finite model matching `cns_action_policy.evaluate_action_policy_gate`. -/
def evalActionPolicyGateModel
    (isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
     forbidMatched askMatched permitMatched hasValidApproval : Bool) :
    ActionPolicyDecision :=
  if isHumanOnlyEscape then ActionPolicyDecision.deny_escape_tool
  else if violatesConstitutionOrPriv then ActionPolicyDecision.deny_constitution
  else if !policyPresent then ActionPolicyDecision.allow
  else if forbidMatched then ActionPolicyDecision.deny_forbid
  else if askMatched then
    if hasValidApproval then ActionPolicyDecision.allow_with_approval
    else ActionPolicyDecision.ask_human
  else if permitMatched then ActionPolicyDecision.allow
  else ActionPolicyDecision.deny_default

/-- Wrapper preserving exact positional parameter order of Python gate function. -/
def evaluateActionPolicyGate
    (isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
     forbidMatched askMatched permitMatched hasValidApproval : Bool) :
    ActionPolicyDecision :=
  if isHumanOnlyEscape then ActionPolicyDecision.deny_escape_tool
  else if violatesConstitutionOrPriv then ActionPolicyDecision.deny_constitution
  else if !policyPresent then ActionPolicyDecision.allow
  else if forbidMatched then ActionPolicyDecision.deny_forbid
  else if askMatched then
    if hasValidApproval then ActionPolicyDecision.allow_with_approval
    else ActionPolicyDecision.ask_human
  else if permitMatched then ActionPolicyDecision.allow
  else ActionPolicyDecision.deny_default

theorem table_matches_model
    (isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
     forbidMatched askMatched permitMatched hasValidApproval : Bool) :
    evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval =
    evalActionPolicyGateModel isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval := by
  cases isHumanOnlyEscape <;> cases violatesConstitutionOrPriv <;> cases policyPresent <;>
    cases forbidMatched <;> cases askMatched <;> cases permitMatched <;>
    cases hasValidApproval <;> rfl

/-- (1) `HUMAN_ONLY_ESCAPE_TOOLS` are unconditionally forbidden regardless of policy or approval. -/
theorem escape_tool_always_denied
    (violatesConstitutionOrPriv policyPresent
     forbidMatched askMatched permitMatched hasValidApproval : Bool) :
    evaluateActionPolicyGate true violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval =
      ActionPolicyDecision.deny_escape_tool ∧
    isAllowDecision (evaluateActionPolicyGate true violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval) = false := by
  rw [table_matches_model]
  exact ⟨rfl, rfl⟩

/-- (2) Layer 0.5 Constitution / PRIV-06 violations cannot be weakened by policy or approval. -/
theorem constitution_violation_always_denied
    (isHumanOnlyEscape policyPresent
     forbidMatched askMatched permitMatched hasValidApproval : Bool) :
    isAllowDecision (evaluateActionPolicyGate isHumanOnlyEscape true policyPresent
      forbidMatched askMatched permitMatched hasValidApproval) = false := by
  rw [table_matches_model]
  cases isHumanOnlyEscape <;> cases policyPresent <;> cases forbidMatched <;>
    cases askMatched <;> cases permitMatched <;> cases hasValidApproval <;> decide

/-- (3) When policy is present, `forbid` strictly dominates `permit`, `ask`, and valid approvals. -/
theorem forbid_dominates_permit_and_approval
    (isHumanOnlyEscape violatesConstitutionOrPriv
     askMatched permitMatched hasValidApproval : Bool) :
    isAllowDecision (evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv true
      true askMatched permitMatched hasValidApproval) = false := by
  rw [table_matches_model]
  cases isHumanOnlyEscape <;> cases violatesConstitutionOrPriv <;>
    cases askMatched <;> cases permitMatched <;> cases hasValidApproval <;> decide

/-- (4) When policy is present and no rule matches, action fails closed to `deny_default`. -/
theorem unmatched_policy_default_denies
    (hasValidApproval : Bool) :
    evaluateActionPolicyGate false false true false false false hasValidApproval =
      ActionPolicyDecision.deny_default ∧
    isAllowDecision (evaluateActionPolicyGate false false true false false false hasValidApproval) = false := by
  rw [table_matches_model]
  exact ⟨rfl, rfl⟩

/-- (5) `ask` strictly requires a valid approval token (even if a broader `permit` rule matched). -/
theorem ask_requires_valid_approval
    (isHumanOnlyEscape violatesConstitutionOrPriv permitMatched : Bool) :
    isAllowDecision (evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv true
      false true permitMatched false) = false := by
  rw [table_matches_model]
  cases isHumanOnlyEscape <;> cases violatesConstitutionOrPriv <;> cases permitMatched <;> decide

/-- (6) When policy is absent (and no escape/constitution violation), default local workflow is preserved. -/
theorem absent_policy_preserves_default_workflow
    (forbidMatched askMatched permitMatched hasValidApproval : Bool) :
    evaluateActionPolicyGate false false false forbidMatched askMatched permitMatched hasValidApproval =
      ActionPolicyDecision.allow := by
  rw [table_matches_model]
  rfl

/-- Exhaustive coverage over all 7 `ActionPolicyDecision` constructors. -/
theorem gate_exhaustive_coverage
    (isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
     forbidMatched askMatched permitMatched hasValidApproval : Bool) :
    evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval = ActionPolicyDecision.deny_escape_tool ∨
    evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval = ActionPolicyDecision.deny_constitution ∨
    evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval = ActionPolicyDecision.deny_forbid ∨
    evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval = ActionPolicyDecision.deny_default ∨
    evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval = ActionPolicyDecision.ask_human ∨
    evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval = ActionPolicyDecision.allow_with_approval ∨
    evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
      forbidMatched askMatched permitMatched hasValidApproval = ActionPolicyDecision.allow := by
  cases evaluateActionPolicyGate isHumanOnlyEscape violatesConstitutionOrPriv policyPresent
    forbidMatched askMatched permitMatched hasValidApproval <;> decide

end CnsFormal.ActionPolicyGateMatrix
