/-
  TopologyAccessGateMatrix.lean (#118, SwarmCNS v2.17.0)
  Source: framework/cns_topology.py::evaluate_topology_access_gate
  (192 finite states = 3 action kinds * 2^6 booleans; zero holes, zero extra postulates).
  Note: S2-01 wires scripts/export_cns_tables_to_lean.py and CnsFormal.lean.
-/

namespace CnsFormal.TopologyAccessGateMatrix

inductive TopologyActionKind where
  | post
  | read
  | model_call
  deriving DecidableEq, Repr, BEq

inductive TopologyAccessDecision where
  | allow
  | allow_owner_override
  | deny_scope_widening
  | deny_spoofed_sender
  | deny_channel_disallowed
  | deny_budget_exhausted
  | deny_model_disallowed
  deriving DecidableEq, Repr, BEq

/-- Declarative topology access gate exported from
    `cns_topology.evaluate_topology_access_gate` (all 192 finite states). -/
def evaluateTopologyAccessGate :
    TopologyActionKind → Bool → Bool → Bool → Bool → Bool → Bool → TopologyAccessDecision
  | TopologyActionKind.post, false, false, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, false, false, false, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.post, false, false, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, false, false, false, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.post, false, false, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, false, false, true, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.post, false, false, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, false, false, true, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.post, false, false, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, false, true, false, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.post, false, false, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, false, true, false, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.post, false, false, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, false, true, true, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.post, false, false, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, false, true, true, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.post, false, true, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, true, false, false, false, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.post, false, true, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, true, false, false, true, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.post, false, true, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, true, false, true, false, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.post, false, true, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, true, false, true, true, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.post, false, true, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, true, true, false, false, true => TopologyAccessDecision.deny_budget_exhausted
  | TopologyActionKind.post, false, true, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, true, true, false, true, true => TopologyAccessDecision.deny_budget_exhausted
  | TopologyActionKind.post, false, true, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, true, true, true, false, true => TopologyAccessDecision.allow
  | TopologyActionKind.post, false, true, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, false, true, true, true, true, true => TopologyAccessDecision.allow
  | TopologyActionKind.post, true, false, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, false, false, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, false, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, false, false, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, false, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, false, false, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, false, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, false, false, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, false, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, false, true, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, false, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, false, true, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, false, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, false, true, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, false, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, false, true, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, true, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, true, false, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, true, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, true, false, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, true, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, true, false, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, true, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, true, false, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, true, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, true, true, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, true, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, true, true, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, true, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, true, true, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.post, true, true, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.post, true, true, true, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, false, false, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, false, false, false, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.read, false, false, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, false, false, false, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.read, false, false, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, false, false, true, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.read, false, false, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, false, false, true, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.read, false, false, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, false, true, false, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.read, false, false, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, false, true, false, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.read, false, false, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, false, true, true, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.read, false, false, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, false, true, true, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.read, false, true, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, true, false, false, false, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.read, false, true, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, true, false, false, true, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.read, false, true, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, true, false, true, false, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.read, false, true, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, true, false, true, true, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.read, false, true, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, true, true, false, false, true => TopologyAccessDecision.deny_budget_exhausted
  | TopologyActionKind.read, false, true, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, true, true, false, true, true => TopologyAccessDecision.deny_budget_exhausted
  | TopologyActionKind.read, false, true, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, true, true, true, false, true => TopologyAccessDecision.allow
  | TopologyActionKind.read, false, true, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, false, true, true, true, true, true => TopologyAccessDecision.allow
  | TopologyActionKind.read, true, false, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, false, false, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, false, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, false, false, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, false, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, false, false, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, false, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, false, false, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, false, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, false, true, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, false, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, false, true, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, false, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, false, true, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, false, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, false, true, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, true, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, true, false, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, true, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, true, false, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, true, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, true, false, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, true, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, true, false, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, true, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, true, true, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, true, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, true, true, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, true, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, true, true, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.read, true, true, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.read, true, true, true, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, false, false, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, false, false, false, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.model_call, false, false, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, false, false, false, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.model_call, false, false, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, false, false, true, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.model_call, false, false, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, false, false, true, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.model_call, false, false, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, false, true, false, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.model_call, false, false, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, false, true, false, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.model_call, false, false, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, false, true, true, false, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.model_call, false, false, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, false, true, true, true, true => TopologyAccessDecision.deny_spoofed_sender
  | TopologyActionKind.model_call, false, true, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, true, false, false, false, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.model_call, false, true, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, true, false, false, true, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.model_call, false, true, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, true, false, true, false, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.model_call, false, true, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, true, false, true, true, true => TopologyAccessDecision.deny_channel_disallowed
  | TopologyActionKind.model_call, false, true, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, true, true, false, false, true => TopologyAccessDecision.deny_budget_exhausted
  | TopologyActionKind.model_call, false, true, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, true, true, false, true, true => TopologyAccessDecision.deny_budget_exhausted
  | TopologyActionKind.model_call, false, true, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, true, true, true, false, true => TopologyAccessDecision.deny_model_disallowed
  | TopologyActionKind.model_call, false, true, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, false, true, true, true, true, true => TopologyAccessDecision.allow
  | TopologyActionKind.model_call, true, false, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, false, false, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, false, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, false, false, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, false, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, false, false, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, false, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, false, false, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, false, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, false, true, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, false, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, false, true, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, false, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, false, true, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, false, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, false, true, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, true, false, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, true, false, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, true, false, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, true, false, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, true, false, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, true, false, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, true, false, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, true, false, true, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, true, true, false, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, true, true, false, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, true, true, false, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, true, true, false, true, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, true, true, true, false, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, true, true, true, false, true => TopologyAccessDecision.allow_owner_override
  | TopologyActionKind.model_call, true, true, true, true, true, false => TopologyAccessDecision.deny_scope_widening
  | TopologyActionKind.model_call, true, true, true, true, true, true => TopologyAccessDecision.allow_owner_override

/-- PRIV-06 scope widening (`scopeOk = false`) is ALWAYS denied, even for human owners. -/
theorem scope_widening_always_denied
    (kind : TopologyActionKind) (isOwner hostBound edgeOk budgetOk modelOk : Bool) :
    evaluateTopologyAccessGate kind isOwner hostBound edgeOk budgetOk modelOk false
      = TopologyAccessDecision.deny_scope_widening := by
  cases kind <;> cases isOwner <;> cases hostBound <;> cases edgeOk <;> cases budgetOk <;> cases modelOk <;> decide

/-- Verified human owner / leader override is preserved whenever PRIV-06 scope monotonicity holds. -/
theorem human_owner_override_preserved
    (kind : TopologyActionKind) (hostBound edgeOk budgetOk modelOk : Bool) :
    evaluateTopologyAccessGate kind true hostBound edgeOk budgetOk modelOk true
      = TopologyAccessDecision.allow_owner_override := by
  cases kind <;> cases hostBound <;> cases edgeOk <;> cases budgetOk <;> cases modelOk <;> decide

/-- Unbound or spoofed non-owner senders (`hostBound = false`) are ALWAYS denied. -/
theorem spoofed_sender_always_denied
    (kind : TopologyActionKind) (edgeOk budgetOk modelOk : Bool) :
    evaluateTopologyAccessGate kind false false edgeOk budgetOk modelOk true
      = TopologyAccessDecision.deny_spoofed_sender := by
  cases kind <;> cases edgeOk <;> cases budgetOk <;> cases modelOk <;> decide

/-- Disallowed channel or direct edges (`edgeOk = false`) are ALWAYS denied for non-owners. -/
theorem disallowed_edge_always_denied
    (kind : TopologyActionKind) (budgetOk modelOk : Bool) :
    evaluateTopologyAccessGate kind false true false budgetOk modelOk true
      = TopologyAccessDecision.deny_channel_disallowed := by
  cases kind <;> cases budgetOk <;> cases modelOk <;> decide

/-- Exhausted send/char budgets (`budgetOk = false`) are ALWAYS denied for non-owners. -/
theorem budget_exhausted_always_denied
    (kind : TopologyActionKind) (modelOk : Bool) :
    evaluateTopologyAccessGate kind false true true false modelOk true
      = TopologyAccessDecision.deny_budget_exhausted := by
  cases kind <;> cases modelOk <;> decide

/-- Model-tier escalation (`modelOk = false`) is denied on `model_call` actions. -/
theorem model_escalation_denied_on_model_call :
    evaluateTopologyAccessGate TopologyActionKind.model_call false true true true false true
      = TopologyAccessDecision.deny_model_disallowed := by
  decide

/-- `post` and `read` ignore `modelOk` once identity, edge, budget, and scope hold. -/
theorem post_and_read_ignore_model_tier_when_authorized (modelOk : Bool) :
    evaluateTopologyAccessGate TopologyActionKind.post false true true true modelOk true = TopologyAccessDecision.allow ∧
    evaluateTopologyAccessGate TopologyActionKind.read false true true true modelOk true = TopologyAccessDecision.allow := by
  cases modelOk <;> decide

/-- Exact characterization of non-owner `allow`. -/
theorem non_owner_allow_iff
    (kind : TopologyActionKind) (hostBound edgeOk budgetOk modelOk scopeOk : Bool) :
    evaluateTopologyAccessGate kind false hostBound edgeOk budgetOk modelOk scopeOk = TopologyAccessDecision.allow
      ↔ (hostBound = true ∧ edgeOk = true ∧ budgetOk = true ∧ scopeOk = true ∧
           (kind ≠ TopologyActionKind.model_call ∨ modelOk = true)) := by
  cases kind <;> cases hostBound <;> cases edgeOk <;> cases budgetOk <;> cases modelOk <;> cases scopeOk <;> decide

/-- Exhaustive coverage: every state maps to one of the 7 decision constructors. -/
theorem gate_exhaustive_coverage
    (kind : TopologyActionKind) (isOwner hostBound edgeOk budgetOk modelOk scopeOk : Bool) :
    evaluateTopologyAccessGate kind isOwner hostBound edgeOk budgetOk modelOk scopeOk = TopologyAccessDecision.allow ∨
    evaluateTopologyAccessGate kind isOwner hostBound edgeOk budgetOk modelOk scopeOk = TopologyAccessDecision.allow_owner_override ∨
    evaluateTopologyAccessGate kind isOwner hostBound edgeOk budgetOk modelOk scopeOk = TopologyAccessDecision.deny_scope_widening ∨
    evaluateTopologyAccessGate kind isOwner hostBound edgeOk budgetOk modelOk scopeOk = TopologyAccessDecision.deny_spoofed_sender ∨
    evaluateTopologyAccessGate kind isOwner hostBound edgeOk budgetOk modelOk scopeOk = TopologyAccessDecision.deny_channel_disallowed ∨
    evaluateTopologyAccessGate kind isOwner hostBound edgeOk budgetOk modelOk scopeOk = TopologyAccessDecision.deny_budget_exhausted ∨
    evaluateTopologyAccessGate kind isOwner hostBound edgeOk budgetOk modelOk scopeOk = TopologyAccessDecision.deny_model_disallowed := by
  cases evaluateTopologyAccessGate kind isOwner hostBound edgeOk budgetOk modelOk scopeOk <;> decide

end CnsFormal.TopologyAccessGateMatrix
