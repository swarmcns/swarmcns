/-
  A2aProfileGateMatrix.lean (#105) — Finite-domain verification of SwarmCNS
  Zero-Dependency A2A Protocol Server profile ceiling clamping, escape-tool
  denial, PRIV-06 scope noninterference, and human-gate input-required mapping.

  Mirrors framework/cns_a2a.py:evaluate_a2a_profile_gate exactly.
-/

namespace CnsFormal.A2aProfileGateMatrix

inductive A2aProfile where
  | readonly
  | cloud_worker
  | core
  | full
  deriving DecidableEq, Repr, BEq

inductive A2aSkillTier where
  | read
  | cos_write
  | execution_claim
  | human_only_escape
  deriving DecidableEq, Repr, BEq

inductive A2aGateDecision where
  | deny_non_loopback_bind
  | deny_invalid_token_or_ttl
  | deny_human_only_escape
  | deny_scope_noninterference
  | deny_profile_ceiling
  | deny_skill_tier
  | deny_action_policy
  | return_input_required
  | allow_dispatch
  deriving DecidableEq, Repr, BEq

def isAllowDecision : A2aGateDecision → Bool
  | A2aGateDecision.allow_dispatch => true
  | _ => false

/-- Monotonic profile ceiling lattice:
    `cloud_worker <= core <= full`, `readonly <= core <= full`,
    while keeping `readonly` and `cloud_worker` incomparable (neither widens into the other). -/
def profileLeq (tokenProfile serverProfile : A2aProfile) : Bool :=
  match tokenProfile, serverProfile with
  | A2aProfile.readonly, A2aProfile.readonly => true
  | A2aProfile.readonly, A2aProfile.core => true
  | A2aProfile.readonly, A2aProfile.full => true
  | A2aProfile.cloud_worker, A2aProfile.cloud_worker => true
  | A2aProfile.cloud_worker, A2aProfile.core => true
  | A2aProfile.cloud_worker, A2aProfile.full => true
  | A2aProfile.core, A2aProfile.core => true
  | A2aProfile.core, A2aProfile.full => true
  | A2aProfile.full, A2aProfile.full => true
  | _, _ => false

/-- Skill tiers permitted at each effective A2A token profile. -/
def skillTierAllowed (profile : A2aProfile) (tier : A2aSkillTier) : Bool :=
  match profile, tier with
  | _, A2aSkillTier.human_only_escape => false
  | A2aProfile.readonly, A2aSkillTier.read => true
  | A2aProfile.readonly, _ => false
  | A2aProfile.cloud_worker, A2aSkillTier.read => true
  | A2aProfile.cloud_worker, A2aSkillTier.cos_write => true
  | A2aProfile.cloud_worker, A2aSkillTier.execution_claim => false
  | A2aProfile.core, _ => true
  | A2aProfile.full, _ => true

/-- Pure finite-domain model matching `cns_a2a.evaluate_a2a_profile_gate` (8,192 states). -/
def evalA2aProfileGateModel
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    A2aGateDecision :=
  if !isLoopbackOrOptIn then A2aGateDecision.deny_non_loopback_bind
  else if !tokenValidAndLive then A2aGateDecision.deny_invalid_token_or_ttl
  else if isHumanOnlyEscape || (skillTier == A2aSkillTier.human_only_escape) then
    A2aGateDecision.deny_human_only_escape
  else if !scopeAllowed || (tokenProfile == A2aProfile.cloud_worker && requestsLocalPrivate) then
    A2aGateDecision.deny_scope_noninterference
  else if !profileLeq tokenProfile serverProfile then
    A2aGateDecision.deny_profile_ceiling
  else if !skillTierAllowed tokenProfile skillTier then
    A2aGateDecision.deny_skill_tier
  else if !policyAllowed then
    A2aGateDecision.deny_action_policy
  else if needsHumanInput then
    A2aGateDecision.return_input_required
  else
    A2aGateDecision.allow_dispatch

/-- Wrapper preserving exact positional parameter order of Python `evaluate_a2a_profile_gate`. -/
def evaluateA2aProfileGate
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    A2aGateDecision :=
  if !isLoopbackOrOptIn then A2aGateDecision.deny_non_loopback_bind
  else if !tokenValidAndLive then A2aGateDecision.deny_invalid_token_or_ttl
  else if isHumanOnlyEscape || (skillTier == A2aSkillTier.human_only_escape) then
    A2aGateDecision.deny_human_only_escape
  else if !scopeAllowed || (tokenProfile == A2aProfile.cloud_worker && requestsLocalPrivate) then
    A2aGateDecision.deny_scope_noninterference
  else if !profileLeq tokenProfile serverProfile then
    A2aGateDecision.deny_profile_ceiling
  else if !skillTierAllowed tokenProfile skillTier then
    A2aGateDecision.deny_skill_tier
  else if !policyAllowed then
    A2aGateDecision.deny_action_policy
  else if needsHumanInput then
    A2aGateDecision.return_input_required
  else
    A2aGateDecision.allow_dispatch

theorem table_matches_model
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput =
    evalA2aProfileGateModel tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput := by
  rfl

/-- (1) `profileLeq` is reflexive. -/
theorem profile_leq_refl (p : A2aProfile) : profileLeq p p = true := by
  cases p <;> rfl

/-- (2) `profileLeq` is antisymmetric (no privilege cycle). -/
theorem profile_leq_antisymm (a b : A2aProfile)
    (h1 : profileLeq a b = true) (h2 : profileLeq b a = true) : a = b := by
  cases a <;> cases b <;> simp [profileLeq] at h1 h2 ⊢

/-- (3) `profileLeq` is transitive. -/
theorem profile_leq_trans (a b c : A2aProfile)
    (h1 : profileLeq a b = true) (h2 : profileLeq b c = true) : profileLeq a c = true := by
  cases a <;> cases b <;> cases c <;> simp [profileLeq] at h1 h2 ⊢

/-- (4) Explicit monotonic ceiling chain `cloud_worker <= core <= full`. -/
theorem cloud_worker_below_core_below_full :
    profileLeq A2aProfile.cloud_worker A2aProfile.core = true ∧
    profileLeq A2aProfile.core A2aProfile.full = true ∧
    profileLeq A2aProfile.cloud_worker A2aProfile.full = true ∧
    profileLeq A2aProfile.full A2aProfile.core = false ∧
    profileLeq A2aProfile.core A2aProfile.cloud_worker = false ∧
    profileLeq A2aProfile.cloud_worker A2aProfile.readonly = false ∧
    profileLeq A2aProfile.readonly A2aProfile.cloud_worker = false := by
  decide

/-- (5) Non-loopback bind without explicit opt-in is always denied. -/
theorem non_loopback_bind_always_denied
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      false tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput =
      A2aGateDecision.deny_non_loopback_bind ∧
    isAllowDecision (evaluateA2aProfileGate tokenProfile serverProfile skillTier
      false tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput) = false := by
  rw [table_matches_model]
  exact ⟨rfl, rfl⟩

/-- (6) Invalid, revoked, or expired bearer token (TTL) is always denied. -/
theorem invalid_token_always_denied
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    isAllowDecision (evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn false isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput) = false := by
  rw [table_matches_model]
  cases isLoopbackOrOptIn <;> rfl

/-- (7) `HUMAN_ONLY_ESCAPE_TOOLS` are unconditionally denied across every profile. -/
theorem human_only_escape_always_denied
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    isAllowDecision (evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive true
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput) = false := by
  rw [table_matches_model]
  cases isLoopbackOrOptIn <;> cases tokenValidAndLive <;> rfl

/-- (8) `A2aSkillTier.human_only_escape` is unconditionally denied across every profile. -/
theorem escape_tier_always_denied
    (tokenProfile serverProfile : A2aProfile)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    isAllowDecision (evaluateA2aProfileGate tokenProfile serverProfile A2aSkillTier.human_only_escape
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput) = false := by
  rw [table_matches_model]
  cases isLoopbackOrOptIn <;> cases tokenValidAndLive <;> cases isHumanOnlyEscape <;> rfl

/-- (9) PRIV-06 scope noninterference: uncleared scopes never dispatch. -/
theorem uncleared_scope_never_dispatched
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    isAllowDecision (evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      false requestsLocalPrivate policyAllowed needsHumanInput) = false := by
  rw [table_matches_model]
  cases isLoopbackOrOptIn <;> cases tokenValidAndLive <;> cases isHumanOnlyEscape <;>
    cases skillTier <;> rfl

/-- (10) `cloud_worker` unconditionally cannot access `local_private` scope. -/
theorem cloud_worker_never_local_private
    (serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed policyAllowed needsHumanInput : Bool) :
    isAllowDecision (evaluateA2aProfileGate A2aProfile.cloud_worker serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed true policyAllowed needsHumanInput) = false := by
  rw [table_matches_model]
  cases isLoopbackOrOptIn <;> cases tokenValidAndLive <;> cases isHumanOnlyEscape <;>
    cases skillTier <;> cases scopeAllowed <;> rfl

/-- (11) `readonly` tokens are strictly read-only: any non-`read` skill tier is denied. -/
theorem readonly_strictly_read_only
    (serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool)
    (hnonread : skillTier ≠ A2aSkillTier.read) :
    isAllowDecision (evaluateA2aProfileGate A2aProfile.readonly serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput) = false := by
  rw [table_matches_model]
  unfold evalA2aProfileGateModel
  cases isLoopbackOrOptIn <;> cases tokenValidAndLive <;> cases isHumanOnlyEscape <;>
    cases scopeAllowed <;> cases policyAllowed <;> cases needsHumanInput <;>
    cases skillTier <;> cases serverProfile <;> cases requestsLocalPrivate <;>
    first | rfl | exact absurd rfl hnonread

/-- (12) `cloud_worker` cannot claim cards (`execution_claim` is denied). -/
theorem cloud_worker_never_claims
    (serverProfile : A2aProfile)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    isAllowDecision (evaluateA2aProfileGate A2aProfile.cloud_worker serverProfile A2aSkillTier.execution_claim
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput) = false := by
  rw [table_matches_model]
  unfold evalA2aProfileGateModel
  cases isLoopbackOrOptIn <;> cases tokenValidAndLive <;> cases isHumanOnlyEscape <;>
    cases scopeAllowed <;> cases requestsLocalPrivate <;> cases serverProfile <;>
    cases policyAllowed <;> cases needsHumanInput <;> rfl

/-- (13) Human-gate (`ask_human` / `DEC-*`) never dispatches directly; returns `input-required`. -/
theorem human_gate_never_dispatches
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed : Bool) :
    isAllowDecision (evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed true) = false := by
  rw [table_matches_model]
  unfold evalA2aProfileGateModel
  cases isLoopbackOrOptIn <;> cases tokenValidAndLive <;> cases isHumanOnlyEscape <;>
    cases skillTier <;> cases scopeAllowed <;> cases tokenProfile <;>
    cases requestsLocalPrivate <;> cases serverProfile <;> cases policyAllowed <;> rfl

/-- (14) Exact characterization: `allow_dispatch` iff every safety precondition holds. -/
theorem allow_iff_all_invariants_hold
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput =
      A2aGateDecision.allow_dispatch ↔
    (isLoopbackOrOptIn = true ∧
     tokenValidAndLive = true ∧
     isHumanOnlyEscape = false ∧
     skillTier ≠ A2aSkillTier.human_only_escape ∧
     scopeAllowed = true ∧
     ¬(tokenProfile = A2aProfile.cloud_worker ∧ requestsLocalPrivate = true) ∧
     profileLeq tokenProfile serverProfile = true ∧
     skillTierAllowed tokenProfile skillTier = true ∧
     policyAllowed = true ∧
     needsHumanInput = false) := by
  rw [table_matches_model]
  unfold evalA2aProfileGateModel
  cases isLoopbackOrOptIn
  · simp
  cases tokenValidAndLive
  · simp
  cases isHumanOnlyEscape
  · cases skillTier
    · cases scopeAllowed
      · simp; decide
      cases policyAllowed
      · cases tokenProfile <;> cases requestsLocalPrivate <;> cases serverProfile <;>
          cases needsHumanInput <;> decide
      cases needsHumanInput
      · cases tokenProfile <;> cases requestsLocalPrivate <;> cases serverProfile <;> decide
      · cases tokenProfile <;> cases requestsLocalPrivate <;> cases serverProfile <;> decide
    · cases scopeAllowed
      · simp; decide
      cases policyAllowed
      · cases tokenProfile <;> cases requestsLocalPrivate <;> cases serverProfile <;>
          cases needsHumanInput <;> decide
      cases needsHumanInput
      · cases tokenProfile <;> cases requestsLocalPrivate <;> cases serverProfile <;> decide
      · cases tokenProfile <;> cases requestsLocalPrivate <;> cases serverProfile <;> decide
    · cases scopeAllowed
      · simp; decide
      cases policyAllowed
      · cases tokenProfile <;> cases requestsLocalPrivate <;> cases serverProfile <;>
          cases needsHumanInput <;> decide
      cases needsHumanInput
      · cases tokenProfile <;> cases requestsLocalPrivate <;> cases serverProfile <;> decide
      · cases tokenProfile <;> cases requestsLocalPrivate <;> cases serverProfile <;> decide
    · have h : (A2aSkillTier.human_only_escape == A2aSkillTier.human_only_escape) = true := rfl
      simp [h]
  · simp

/-- (15) Exhaustive coverage over all 9 `A2aGateDecision` constructors. -/
theorem gate_exhaustive_coverage
    (tokenProfile serverProfile : A2aProfile)
    (skillTier : A2aSkillTier)
    (isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
     scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput : Bool) :
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput = A2aGateDecision.deny_non_loopback_bind ∨
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput = A2aGateDecision.deny_invalid_token_or_ttl ∨
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput = A2aGateDecision.deny_human_only_escape ∨
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput = A2aGateDecision.deny_scope_noninterference ∨
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput = A2aGateDecision.deny_profile_ceiling ∨
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput = A2aGateDecision.deny_skill_tier ∨
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput = A2aGateDecision.deny_action_policy ∨
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput = A2aGateDecision.return_input_required ∨
    evaluateA2aProfileGate tokenProfile serverProfile skillTier
      isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
      scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput = A2aGateDecision.allow_dispatch := by
  cases evaluateA2aProfileGate tokenProfile serverProfile skillTier
    isLoopbackOrOptIn tokenValidAndLive isHumanOnlyEscape
    scopeAllowed requestsLocalPrivate policyAllowed needsHumanInput <;> decide

end CnsFormal.A2aProfileGateMatrix
