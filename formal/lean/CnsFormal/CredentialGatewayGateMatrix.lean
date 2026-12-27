/-
  CredentialGatewayGateMatrix.lean (#104) — Finite-domain verification of SwarmCNS
  Loopback Credential-Isolated Tool & OpenAPI Gateway.

  Mirrors framework/cns_cred_gateway.py:evaluate_credential_gateway_gate exactly.
-/

namespace CnsFormal.CredentialGatewayGateMatrix

inductive CredentialGatewayDecision where
  | deny_non_loopback_bind
  | deny_ssrf_host
  | deny_unsafe_scheme
  | deny_unsafe_redirect
  | deny_action_policy
  | deny_approval_required
  | deny_credential_custody
  | deny_unscrubbed_response
  | allow_inject_and_forward
  deriving DecidableEq, Repr, BEq

def isAllowDecision : CredentialGatewayDecision → Bool
  | CredentialGatewayDecision.allow_inject_and_forward => true
  | _ => false

/-- Pure 256-state finite model matching `cns_cred_gateway.evaluate_credential_gateway_gate`. -/
def evalCredentialGatewayGateModel
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool) :
    CredentialGatewayDecision :=
  if !bindIsLoopback then CredentialGatewayDecision.deny_non_loopback_bind
  else if !hostAllowlisted then CredentialGatewayDecision.deny_ssrf_host
  else if !schemeSafe then CredentialGatewayDecision.deny_unsafe_scheme
  else if !redirectSafe then CredentialGatewayDecision.deny_unsafe_redirect
  else if !policyAllowed then CredentialGatewayDecision.deny_action_policy
  else if !approvalValid then CredentialGatewayDecision.deny_approval_required
  else if !credentialInCustody then CredentialGatewayDecision.deny_credential_custody
  else if !responseScrubbed then CredentialGatewayDecision.deny_unscrubbed_response
  else CredentialGatewayDecision.allow_inject_and_forward

/-- Wrapper preserving exact positional parameter order of Python gate function. -/
def evaluateCredentialGatewayGate
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool) :
    CredentialGatewayDecision :=
  if !bindIsLoopback then CredentialGatewayDecision.deny_non_loopback_bind
  else if !hostAllowlisted then CredentialGatewayDecision.deny_ssrf_host
  else if !schemeSafe then CredentialGatewayDecision.deny_unsafe_scheme
  else if !redirectSafe then CredentialGatewayDecision.deny_unsafe_redirect
  else if !policyAllowed then CredentialGatewayDecision.deny_action_policy
  else if !approvalValid then CredentialGatewayDecision.deny_approval_required
  else if !credentialInCustody then CredentialGatewayDecision.deny_credential_custody
  else if !responseScrubbed then CredentialGatewayDecision.deny_unscrubbed_response
  else CredentialGatewayDecision.allow_inject_and_forward

theorem table_matches_model
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool) :
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed =
    evalCredentialGatewayGateModel bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed := by
  rfl

/-- (1) Non-loopback gateway bind (e.g. `0.0.0.0` or external interface) is always denied. -/
theorem non_loopback_bind_always_denied
    (hostAllowlisted schemeSafe redirectSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool) :
    evaluateCredentialGatewayGate false hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed =
      CredentialGatewayDecision.deny_non_loopback_bind ∧
    isAllowDecision (evaluateCredentialGatewayGate false hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed) = false := by
  rw [table_matches_model]
  exact ⟨rfl, rfl⟩

/-- (2) Unapproved or SSRF-blocked host never receives injected credentials or forwarded requests. -/
theorem unapproved_host_never_injected
    (bindIsLoopback schemeSafe redirectSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool) :
    isAllowDecision (evaluateCredentialGatewayGate bindIsLoopback false schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed) = false := by
  rw [table_matches_model]
  cases bindIsLoopback <;> rfl

/-- (3) Unsafe URL scheme (or embedded credentials) is always denied. -/
theorem unsafe_scheme_always_denied
    (bindIsLoopback hostAllowlisted redirectSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool) :
    isAllowDecision (evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted false redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed) = false := by
  rw [table_matches_model]
  cases bindIsLoopback <;> cases hostAllowlisted <;> rfl

/-- (4) Redirect targeting an unapproved or unsafe host is always denied. -/
theorem unsafe_redirect_always_denied
    (bindIsLoopback hostAllowlisted schemeSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool) :
    isAllowDecision (evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe false
      policyAllowed approvalValid credentialInCustody responseScrubbed) = false := by
  rw [table_matches_model]
  cases bindIsLoopback <;> cases hostAllowlisted <;> cases schemeSafe <;> rfl

/-- (5) Action policy denial always blocks credential injection and forwarding. -/
theorem policy_denied_blocks_injection
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     approvalValid credentialInCustody responseScrubbed : Bool) :
    isAllowDecision (evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      false approvalValid credentialInCustody responseScrubbed) = false := by
  rw [table_matches_model]
  cases bindIsLoopback <;> cases hostAllowlisted <;> cases schemeSafe <;> cases redirectSafe <;> rfl

/-- (6) Missing or invalid single-use approval always blocks credential injection and forwarding. -/
theorem missing_approval_blocks_injection
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     policyAllowed credentialInCustody responseScrubbed : Bool) :
    isAllowDecision (evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed false credentialInCustody responseScrubbed) = false := by
  rw [table_matches_model]
  cases bindIsLoopback <;> cases hostAllowlisted <;> cases schemeSafe <;>
    cases redirectSafe <;> cases policyAllowed <;> rfl

/-- (7) Missing custody credential (outside worker sandbox) always blocks injection. -/
theorem missing_custody_blocks_injection
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     policyAllowed approvalValid responseScrubbed : Bool) :
    isAllowDecision (evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid false responseScrubbed) = false := by
  rw [table_matches_model]
  cases bindIsLoopback <;> cases hostAllowlisted <;> cases schemeSafe <;>
    cases redirectSafe <;> cases policyAllowed <;> cases approvalValid <;> rfl

/-- (8) Responses without active token scrubbing are never returned to workers. -/
theorem unscrubbed_response_always_denied
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     policyAllowed approvalValid credentialInCustody : Bool) :
    isAllowDecision (evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody false) = false := by
  rw [table_matches_model]
  cases bindIsLoopback <;> cases hostAllowlisted <;> cases schemeSafe <;>
    cases redirectSafe <;> cases policyAllowed <;> cases approvalValid <;>
    cases credentialInCustody <;> rfl

/-- (9) Exact characterization: credential injection & forwarding is allowed iff all 8 invariants hold. -/
theorem allow_iff_all_invariants_hold
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool) :
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed =
      CredentialGatewayDecision.allow_inject_and_forward ↔
    (bindIsLoopback = true ∧
     hostAllowlisted = true ∧
     schemeSafe = true ∧
     redirectSafe = true ∧
     policyAllowed = true ∧
     approvalValid = true ∧
     credentialInCustody = true ∧
     responseScrubbed = true) := by
  rw [table_matches_model]
  cases bindIsLoopback <;> cases hostAllowlisted <;> cases schemeSafe <;>
    cases redirectSafe <;> cases policyAllowed <;> cases approvalValid <;>
    cases credentialInCustody <;> cases responseScrubbed <;> decide

/-- (10) Zero secret exposure: any allowed call guarantees loopback bind, allowlisted host,
    policy + approval enforcement, custody isolation, and active response scrubbing. -/
theorem zero_secret_exposure_invariant
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool)
    (h : isAllowDecision (evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed) = true) :
    bindIsLoopback = true ∧
    hostAllowlisted = true ∧
    schemeSafe = true ∧
    redirectSafe = true ∧
    policyAllowed = true ∧
    approvalValid = true ∧
    credentialInCustody = true ∧
    responseScrubbed = true := by
  have hall : evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed =
      CredentialGatewayDecision.allow_inject_and_forward := by
    cases hdec : evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed <;>
      simp [hdec, isAllowDecision] at h ⊢
  exact (allow_iff_all_invariants_hold bindIsLoopback hostAllowlisted schemeSafe redirectSafe
    policyAllowed approvalValid credentialInCustody responseScrubbed).mp hall

/-- Exhaustive coverage over all 9 `CredentialGatewayDecision` constructors. -/
theorem gate_exhaustive_coverage
    (bindIsLoopback hostAllowlisted schemeSafe redirectSafe
     policyAllowed approvalValid credentialInCustody responseScrubbed : Bool) :
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed = CredentialGatewayDecision.deny_non_loopback_bind ∨
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed = CredentialGatewayDecision.deny_ssrf_host ∨
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed = CredentialGatewayDecision.deny_unsafe_scheme ∨
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed = CredentialGatewayDecision.deny_unsafe_redirect ∨
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed = CredentialGatewayDecision.deny_action_policy ∨
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed = CredentialGatewayDecision.deny_approval_required ∨
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed = CredentialGatewayDecision.deny_credential_custody ∨
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed = CredentialGatewayDecision.deny_unscrubbed_response ∨
    evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
      policyAllowed approvalValid credentialInCustody responseScrubbed = CredentialGatewayDecision.allow_inject_and_forward := by
  cases evaluateCredentialGatewayGate bindIsLoopback hostAllowlisted schemeSafe redirectSafe
    policyAllowed approvalValid credentialInCustody responseScrubbed <;> decide

end CnsFormal.CredentialGatewayGateMatrix
