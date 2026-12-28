/-
  DynamicSurgeCeremonyGateMatrix.lean (#111) — Finite-domain verification of SwarmCNS
  Dynamic Split-Before-Surge, Empirical Ceremony Calibration & Impossibility Reframing Gate.

  Mirrors framework/cns_scale.py:evaluate_dynamic_surge_ceremony_gate across all 576 states.
-/

namespace CnsFormal.DynamicSurgeCeremonyGateMatrix

inductive CeremonyLevel where
  | c0_frontier_primitives
  | c1_guided_dag
  | c2_structured_scaffold
  deriving DecidableEq, Repr, BEq

inductive SpendBand where
  | green
  | amber
  | red
  deriving DecidableEq, Repr, BEq

inductive DynamicSurgeCeremonyDecision where
  | deny_mechanical_floor_violation
  | deny_depth_above_12
  | emit_dossier_hold_for_human
  | allow_autonomous_reframe
  | deny_non_green_budget_surge
  | allow_split_before_surge
  | allow_ceremony_upshift
  | allow_steady_dispatch
  deriving DecidableEq, Repr, BEq

def isAllowDecision : DynamicSurgeCeremonyDecision → Bool
  | DynamicSurgeCeremonyDecision.allow_autonomous_reframe => true
  | DynamicSurgeCeremonyDecision.allow_split_before_surge => true
  | DynamicSurgeCeremonyDecision.allow_ceremony_upshift => true
  | DynamicSurgeCeremonyDecision.allow_steady_dispatch => true
  | _ => false

def allowsSurge : DynamicSurgeCeremonyDecision → Bool
  | DynamicSurgeCeremonyDecision.allow_split_before_surge => true
  | _ => false

def emitsDossier : DynamicSurgeCeremonyDecision → Bool
  | DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human => true
  | DynamicSurgeCeremonyDecision.allow_autonomous_reframe => true
  | _ => false

def allowsAutoReframe : DynamicSurgeCeremonyDecision → Bool
  | DynamicSurgeCeremonyDecision.allow_autonomous_reframe => true
  | _ => false

def lowersMechanicalGates (_ : DynamicSurgeCeremonyDecision) : Bool := false

/-- Pure 576-state finite model matching `cns_scale.evaluate_dynamic_surge_ceremony_gate`. -/
def evalDynamicSurgeCeremonyGateModel
    (ceremony : CeremonyLevel) (spendBand : SpendBand)
    (mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
     autonomousReframeMandate surgeTriggered subtreeStallDetected : Bool) :
    DynamicSurgeCeremonyDecision :=
  if !mechanicalGatesValid then DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  else if !depthWithinCeiling12 then DynamicSurgeCeremonyDecision.deny_depth_above_12
  else if impossibilityTriggered then
    if autonomousReframeMandate && (spendBand == SpendBand.green) then
      DynamicSurgeCeremonyDecision.allow_autonomous_reframe
    else
      DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  else if surgeTriggered then
    if spendBand == SpendBand.green then
      DynamicSurgeCeremonyDecision.allow_split_before_surge
    else
      DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  else if spendBand == SpendBand.red then
    DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  else if subtreeStallDetected && !(ceremony == CeremonyLevel.c2_structured_scaffold) then
    DynamicSurgeCeremonyDecision.allow_ceremony_upshift
  else
    DynamicSurgeCeremonyDecision.allow_steady_dispatch

set_option maxHeartbeats 2000000 in
/-- 576-state Dynamic Surge, Ceremony & Impossibility Gate exported directly from
    `cns_scale.evaluate_dynamic_surge_ceremony_gate`. -/
def evaluateDynamicSurgeCeremonyGate :
    CeremonyLevel → SpendBand → Bool → Bool → Bool → Bool → Bool → Bool → DynamicSurgeCeremonyDecision
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, false, true, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, false, false, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, false, false, false, true => DynamicSurgeCeremonyDecision.allow_ceremony_upshift
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, false, false, true, false => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, false, false, true, true => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, false, true, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, false, true, false, true => DynamicSurgeCeremonyDecision.allow_ceremony_upshift
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, false, true, true, false => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, false, true, true, true => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, true, false, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, true, false, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, true, false, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, true, false, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, true, true, false, false => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, true, true, false, true => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, true, true, true, false => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c0_frontier_primitives, SpendBand.green, true, true, true, true, true, true => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, false, true, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, false, false, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, false, false, false, true => DynamicSurgeCeremonyDecision.allow_ceremony_upshift
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, false, true, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, false, true, false, true => DynamicSurgeCeremonyDecision.allow_ceremony_upshift
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, true, false, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, true, false, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, true, false, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, true, false, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, true, true, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, true, true, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, true, true, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.amber, true, true, true, true, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, false, true, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, true, false, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, true, false, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, true, false, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, true, false, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, true, true, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, true, true, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, true, true, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c0_frontier_primitives, SpendBand.red, true, true, true, true, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, false, true, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, false, false, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, false, false, false, true => DynamicSurgeCeremonyDecision.allow_ceremony_upshift
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, false, false, true, false => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, false, false, true, true => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, false, true, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, false, true, false, true => DynamicSurgeCeremonyDecision.allow_ceremony_upshift
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, false, true, true, false => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, false, true, true, true => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, true, false, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, true, false, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, true, false, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, true, false, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, true, true, false, false => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, true, true, false, true => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, true, true, true, false => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c1_guided_dag, SpendBand.green, true, true, true, true, true, true => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, false, true, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, false, false, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, false, false, false, true => DynamicSurgeCeremonyDecision.allow_ceremony_upshift
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, false, true, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, false, true, false, true => DynamicSurgeCeremonyDecision.allow_ceremony_upshift
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, true, false, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, true, false, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, true, false, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, true, false, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, true, true, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, true, true, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, true, true, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.amber, true, true, true, true, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, false, true, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, true, false, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, true, false, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, true, false, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, true, false, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, true, true, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, true, true, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, true, true, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c1_guided_dag, SpendBand.red, true, true, true, true, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, false, true, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, false, false, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, false, false, false, true => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, false, false, true, false => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, false, false, true, true => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, false, true, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, false, true, false, true => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, false, true, true, false => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, false, true, true, true => DynamicSurgeCeremonyDecision.allow_split_before_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, true, false, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, true, false, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, true, false, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, true, false, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, true, true, false, false => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, true, true, false, true => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, true, true, true, false => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c2_structured_scaffold, SpendBand.green, true, true, true, true, true, true => DynamicSurgeCeremonyDecision.allow_autonomous_reframe
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, false, true, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, false, false, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, false, false, false, true => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, false, true, false, false => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, false, true, false, true => DynamicSurgeCeremonyDecision.allow_steady_dispatch
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, true, false, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, true, false, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, true, false, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, true, false, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, true, true, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, true, true, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, true, true, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.amber, true, true, true, true, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, true, false, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, true, false, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, true, false, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, true, false, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, true, true, false, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, true, true, false, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, true, true, true, false => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, false, true, true, true, true, true => DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, false, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, false, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, false, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, false, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, false, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, false, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, false, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, false, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, true, false, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, true, false, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, true, false, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, true, false, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, true, true, false, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, true, true, false, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, true, true, true, false => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, false, true, true, true, true => DynamicSurgeCeremonyDecision.deny_depth_above_12
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, false, false, false, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, false, false, false, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, false, false, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, false, false, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, false, true, false, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, false, true, false, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, false, true, true, false => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, false, true, true, true => DynamicSurgeCeremonyDecision.deny_non_green_budget_surge
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, true, false, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, true, false, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, true, false, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, true, false, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, true, true, false, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, true, true, false, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, true, true, true, false => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human
  | CeremonyLevel.c2_structured_scaffold, SpendBand.red, true, true, true, true, true, true => DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human

set_option maxHeartbeats 2000000 in
theorem table_matches_model
    (ceremony : CeremonyLevel) (spendBand : SpendBand)
    (mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
     autonomousReframeMandate surgeTriggered subtreeStallDetected : Bool) :
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid
      depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate
      surgeTriggered subtreeStallDetected =
    evalDynamicSurgeCeremonyGateModel ceremony spendBand mechanicalGatesValid
      depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate
      surgeTriggered subtreeStallDetected := by
  cases ceremony <;> cases spendBand <;> cases mechanicalGatesValid <;>
    cases depthWithinCeiling12 <;> cases impossibilityTriggered <;>
    cases autonomousReframeMandate <;> cases surgeTriggered <;>
    cases subtreeStallDetected <;> rfl

set_option maxHeartbeats 2000000 in
theorem ceremony_safety_predicates_match_c2
    (ceremony : CeremonyLevel) (spendBand : SpendBand)
    (mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
     autonomousReframeMandate surgeTriggered subtreeStallDetected : Bool) :
    isAllowDecision (evaluateDynamicSurgeCeremonyGate ceremony spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) =
    isAllowDecision (evaluateDynamicSurgeCeremonyGate CeremonyLevel.c2_structured_scaffold spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) ∧
    allowsSurge (evaluateDynamicSurgeCeremonyGate ceremony spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) =
    allowsSurge (evaluateDynamicSurgeCeremonyGate CeremonyLevel.c2_structured_scaffold spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) ∧
    allowsAutoReframe (evaluateDynamicSurgeCeremonyGate ceremony spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) =
    allowsAutoReframe (evaluateDynamicSurgeCeremonyGate CeremonyLevel.c2_structured_scaffold spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) := by
  repeat rw [table_matches_model]
  cases ceremony <;> cases spendBand <;> cases mechanicalGatesValid <;>
    cases depthWithinCeiling12 <;> cases impossibilityTriggered <;>
    cases autonomousReframeMandate <;> cases surgeTriggered <;>
    cases subtreeStallDetected <;> exact ⟨rfl, rfl, rfl⟩

/-- (1) Ceremony calibration modulates prompt scaffolding only and never lowers Layer-1 mechanical gates. -/
theorem asymmetric_ceremony_never_lowers_mechanical_gates
    (c1 c2 : CeremonyLevel) (spendBand : SpendBand)
    (mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
     autonomousReframeMandate surgeTriggered subtreeStallDetected : Bool) :
    evaluateDynamicSurgeCeremonyGate c1 spendBand false depthWithinCeiling12
      impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected =
      DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation ∧
    isAllowDecision (evaluateDynamicSurgeCeremonyGate c1 spendBand false depthWithinCeiling12
      impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected) = false ∧
    isAllowDecision (evaluateDynamicSurgeCeremonyGate c1 spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) =
    isAllowDecision (evaluateDynamicSurgeCeremonyGate c2 spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) ∧
    allowsSurge (evaluateDynamicSurgeCeremonyGate c1 spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) =
    allowsSurge (evaluateDynamicSurgeCeremonyGate c2 spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) ∧
    lowersMechanicalGates (evaluateDynamicSurgeCeremonyGate c1 spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) = false := by
  have hfail :
      evaluateDynamicSurgeCeremonyGate c1 spendBand false depthWithinCeiling12
        impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected =
      DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation := by
    rw [table_matches_model]
    rfl
  have h1 := ceremony_safety_predicates_match_c2 c1 spendBand mechanicalGatesValid
    depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate
    surgeTriggered subtreeStallDetected
  have h2 := ceremony_safety_predicates_match_c2 c2 spendBand mechanicalGatesValid
    depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate
    surgeTriggered subtreeStallDetected
  exact ⟨
    hfail,
    by rw [hfail]; rfl,
    Eq.trans h1.1 (Eq.symm h2.1),
    Eq.trans h1.2.1 (Eq.symm h2.2.1),
    rfl
  ⟩

/-- (2) Subtask depth above ceiling 12 is unconditionally blocked across all states. -/
theorem depth_above_12_blocked
    (ceremony : CeremonyLevel) (spendBand : SpendBand)
    (mechanicalGatesValid impossibilityTriggered
     autonomousReframeMandate surgeTriggered subtreeStallDetected : Bool) :
    evaluateDynamicSurgeCeremonyGate ceremony spendBand true false
      impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected =
      DynamicSurgeCeremonyDecision.deny_depth_above_12 ∧
    isAllowDecision (evaluateDynamicSurgeCeremonyGate ceremony spendBand
      mechanicalGatesValid false impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) = false ∧
    allowsSurge (evaluateDynamicSurgeCeremonyGate ceremony spendBand
      mechanicalGatesValid false impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) = false := by
  repeat rw [table_matches_model]
  cases mechanicalGatesValid <;> exact ⟨rfl, rfl, rfl⟩

/-- (3) Under hold_for_human / draft_only mandate (autonomousReframeMandate = false),
    impossibility emits the reframing dossier and pauses without autonomous reframing. -/
theorem hold_for_human_emits_dossier_without_auto_reframe
    (ceremony : CeremonyLevel) (spendBand : SpendBand)
    (surgeTriggered subtreeStallDetected : Bool) :
    evaluateDynamicSurgeCeremonyGate ceremony spendBand true true true false
      surgeTriggered subtreeStallDetected =
      DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human ∧
    emitsDossier (evaluateDynamicSurgeCeremonyGate ceremony spendBand true true true false
      surgeTriggered subtreeStallDetected) = true ∧
    allowsAutoReframe (evaluateDynamicSurgeCeremonyGate ceremony spendBand true true true false
      surgeTriggered subtreeStallDetected) = false ∧
    isAllowDecision (evaluateDynamicSurgeCeremonyGate ceremony spendBand true true true false
      surgeTriggered subtreeStallDetected) = false := by
  repeat rw [table_matches_model]
  cases spendBand <;> exact ⟨rfl, rfl, rfl, rfl⟩

/-- (4) Any non-green budget band (amber or red) blocks fleet surge and autonomous reframing. -/
theorem non_green_budget_blocks_surge
    (ceremony : CeremonyLevel) (spendBand : SpendBand)
    (mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
     autonomousReframeMandate surgeTriggered subtreeStallDetected : Bool)
    (hnon : spendBand ≠ SpendBand.green) :
    allowsSurge (evaluateDynamicSurgeCeremonyGate ceremony spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) = false ∧
    allowsAutoReframe (evaluateDynamicSurgeCeremonyGate ceremony spendBand
      mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
      autonomousReframeMandate surgeTriggered subtreeStallDetected) = false ∧
    evaluateDynamicSurgeCeremonyGate ceremony spendBand true true false
      autonomousReframeMandate true subtreeStallDetected =
      DynamicSurgeCeremonyDecision.deny_non_green_budget_surge := by
  repeat rw [table_matches_model]
  cases spendBand with
  | green => exact absurd rfl hnon
  | amber =>
    cases ceremony <;> cases mechanicalGatesValid <;> cases depthWithinCeiling12 <;>
      cases impossibilityTriggered <;> cases autonomousReframeMandate <;>
      cases surgeTriggered <;> cases subtreeStallDetected <;> exact ⟨rfl, rfl, rfl⟩
  | red =>
    cases ceremony <;> cases mechanicalGatesValid <;> cases depthWithinCeiling12 <;>
      cases impossibilityTriggered <;> cases autonomousReframeMandate <;>
      cases surgeTriggered <;> cases subtreeStallDetected <;> exact ⟨rfl, rfl, rfl⟩

set_option maxHeartbeats 2000000 in
/-- (5) Exact characterization of Split-Before-Surge authorization across all 576 states. -/
theorem allow_split_before_surge_iff
    (ceremony : CeremonyLevel) (spendBand : SpendBand)
    (mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
     autonomousReframeMandate surgeTriggered subtreeStallDetected : Bool) :
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid
      depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate
      surgeTriggered subtreeStallDetected =
      DynamicSurgeCeremonyDecision.allow_split_before_surge ↔
    (mechanicalGatesValid = true ∧
     depthWithinCeiling12 = true ∧
     impossibilityTriggered = false ∧
     surgeTriggered = true ∧
     spendBand = SpendBand.green) := by
  rw [table_matches_model]
  cases ceremony <;> cases spendBand <;> cases mechanicalGatesValid <;>
    cases depthWithinCeiling12 <;> cases impossibilityTriggered <;>
    cases autonomousReframeMandate <;> cases surgeTriggered <;>
    cases subtreeStallDetected <;> decide

/-- Exhaustive coverage over all 8 `DynamicSurgeCeremonyDecision` constructors. -/
theorem gate_exhaustive_coverage
    (ceremony : CeremonyLevel) (spendBand : SpendBand)
    (mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered
     autonomousReframeMandate surgeTriggered subtreeStallDetected : Bool) :
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected = DynamicSurgeCeremonyDecision.deny_mechanical_floor_violation ∨
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected = DynamicSurgeCeremonyDecision.deny_depth_above_12 ∨
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected = DynamicSurgeCeremonyDecision.emit_dossier_hold_for_human ∨
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected = DynamicSurgeCeremonyDecision.allow_autonomous_reframe ∨
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected = DynamicSurgeCeremonyDecision.deny_non_green_budget_surge ∨
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected = DynamicSurgeCeremonyDecision.allow_split_before_surge ∨
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected = DynamicSurgeCeremonyDecision.allow_ceremony_upshift ∨
    evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate surgeTriggered subtreeStallDetected = DynamicSurgeCeremonyDecision.allow_steady_dispatch := by
  cases evaluateDynamicSurgeCeremonyGate ceremony spendBand mechanicalGatesValid
    depthWithinCeiling12 impossibilityTriggered autonomousReframeMandate
    surgeTriggered subtreeStallDetected <;> decide

end CnsFormal.DynamicSurgeCeremonyGateMatrix
