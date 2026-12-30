/-
  AUTO-GENERATED from cns_replica_router.evaluate_replica_affinity_route_gate.
  Source: framework/cns_replica_router.py
-/

namespace CnsFormal.ReplicaAffinityRouteGateMatrix

inductive ReplicaAffinityRouteDecision where
  | route_primary_sticky
  | failover_secondary_healthy
  | deny_empty_pool
  | deny_egress_noncompliant
  | deny_unpinned_private_lan
  | deny_no_healthy_capacity
  deriving DecidableEq, Repr, BEq

def isRouteAllowed : ReplicaAffinityRouteDecision → Bool
  | ReplicaAffinityRouteDecision.route_primary_sticky => true
  | ReplicaAffinityRouteDecision.failover_secondary_healthy => true
  | _ => false

def isPrimarySticky : ReplicaAffinityRouteDecision → Bool
  | ReplicaAffinityRouteDecision.route_primary_sticky => true
  | _ => false

def isFailover : ReplicaAffinityRouteDecision → Bool
  | ReplicaAffinityRouteDecision.failover_secondary_healthy => true
  | _ => false

def evalReplicaAffinityRouteGateModel
    (poolNonempty primaryHealthy primaryCircuitClosed primarySlotsFree
     fallbackHealthyAvailable egressCompliant lanPinAuthorized : Bool)
    : ReplicaAffinityRouteDecision :=
  if !poolNonempty then ReplicaAffinityRouteDecision.deny_empty_pool
  else if !egressCompliant then ReplicaAffinityRouteDecision.deny_egress_noncompliant
  else if !lanPinAuthorized then ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  else if primaryHealthy && primaryCircuitClosed && primarySlotsFree then ReplicaAffinityRouteDecision.route_primary_sticky
  else if fallbackHealthyAvailable then ReplicaAffinityRouteDecision.failover_secondary_healthy
  else ReplicaAffinityRouteDecision.deny_no_healthy_capacity

/-- 128-state Replica Prefix-Cache Affinity Route Gate exported directly from
    `cns_replica_router.evaluate_replica_affinity_route_gate`. -/
def evaluateReplicaAffinityRouteGate :
    Bool → Bool → Bool → Bool → Bool → Bool → Bool → ReplicaAffinityRouteDecision
  | false, false, false, false, false, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, false, false, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, false, false, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, false, false, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, false, true, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, false, true, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, false, true, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, false, true, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, true, false, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, true, false, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, true, false, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, true, false, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, true, true, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, true, true, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, true, true, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, false, true, true, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, false, false, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, false, false, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, false, false, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, false, false, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, false, true, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, false, true, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, false, true, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, false, true, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, true, false, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, true, false, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, true, false, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, true, false, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, true, true, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, true, true, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, true, true, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, false, true, true, true, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, false, false, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, false, false, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, false, false, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, false, false, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, false, true, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, false, true, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, false, true, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, false, true, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, true, false, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, true, false, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, true, false, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, true, false, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, true, true, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, true, true, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, true, true, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, false, true, true, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, false, false, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, false, false, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, false, false, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, false, false, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, false, true, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, false, true, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, false, true, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, false, true, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, true, false, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, true, false, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, true, false, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, true, false, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, true, true, false, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, true, true, false, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, true, true, true, false => ReplicaAffinityRouteDecision.deny_empty_pool
  | false, true, true, true, true, true, true => ReplicaAffinityRouteDecision.deny_empty_pool
  | true, false, false, false, false, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, false, false, false, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, false, false, false, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, false, false, false, false, true, true => ReplicaAffinityRouteDecision.deny_no_healthy_capacity
  | true, false, false, false, true, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, false, false, true, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, false, false, true, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, false, false, false, true, true, true => ReplicaAffinityRouteDecision.failover_secondary_healthy
  | true, false, false, true, false, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, false, true, false, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, false, true, false, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, false, false, true, false, true, true => ReplicaAffinityRouteDecision.deny_no_healthy_capacity
  | true, false, false, true, true, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, false, true, true, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, false, true, true, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, false, false, true, true, true, true => ReplicaAffinityRouteDecision.failover_secondary_healthy
  | true, false, true, false, false, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, true, false, false, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, true, false, false, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, false, true, false, false, true, true => ReplicaAffinityRouteDecision.deny_no_healthy_capacity
  | true, false, true, false, true, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, true, false, true, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, true, false, true, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, false, true, false, true, true, true => ReplicaAffinityRouteDecision.failover_secondary_healthy
  | true, false, true, true, false, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, true, true, false, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, true, true, false, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, false, true, true, false, true, true => ReplicaAffinityRouteDecision.deny_no_healthy_capacity
  | true, false, true, true, true, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, true, true, true, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, false, true, true, true, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, false, true, true, true, true, true => ReplicaAffinityRouteDecision.failover_secondary_healthy
  | true, true, false, false, false, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, false, false, false, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, false, false, false, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, true, false, false, false, true, true => ReplicaAffinityRouteDecision.deny_no_healthy_capacity
  | true, true, false, false, true, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, false, false, true, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, false, false, true, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, true, false, false, true, true, true => ReplicaAffinityRouteDecision.failover_secondary_healthy
  | true, true, false, true, false, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, false, true, false, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, false, true, false, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, true, false, true, false, true, true => ReplicaAffinityRouteDecision.deny_no_healthy_capacity
  | true, true, false, true, true, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, false, true, true, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, false, true, true, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, true, false, true, true, true, true => ReplicaAffinityRouteDecision.failover_secondary_healthy
  | true, true, true, false, false, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, true, false, false, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, true, false, false, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, true, true, false, false, true, true => ReplicaAffinityRouteDecision.deny_no_healthy_capacity
  | true, true, true, false, true, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, true, false, true, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, true, false, true, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, true, true, false, true, true, true => ReplicaAffinityRouteDecision.failover_secondary_healthy
  | true, true, true, true, false, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, true, true, false, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, true, true, false, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, true, true, true, false, true, true => ReplicaAffinityRouteDecision.route_primary_sticky
  | true, true, true, true, true, false, false => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, true, true, true, false, true => ReplicaAffinityRouteDecision.deny_egress_noncompliant
  | true, true, true, true, true, true, false => ReplicaAffinityRouteDecision.deny_unpinned_private_lan
  | true, true, true, true, true, true, true => ReplicaAffinityRouteDecision.route_primary_sticky

theorem table_matches_model
    (poolNonempty primaryHealthy primaryCircuitClosed primarySlotsFree
     fallbackHealthyAvailable egressCompliant lanPinAuthorized : Bool) :
    evaluateReplicaAffinityRouteGate poolNonempty primaryHealthy primaryCircuitClosed primarySlotsFree
      fallbackHealthyAvailable egressCompliant lanPinAuthorized =
      evalReplicaAffinityRouteGateModel poolNonempty primaryHealthy primaryCircuitClosed primarySlotsFree
        fallbackHealthyAvailable egressCompliant lanPinAuthorized := by
  cases poolNonempty <;> cases primaryHealthy <;> cases primaryCircuitClosed <;>
    cases primarySlotsFree <;> cases fallbackHealthyAvailable <;> cases egressCompliant <;>
    cases lanPinAuthorized <;> rfl

/-- Empty pool is always denied. -/
theorem empty_pool_always_denied
    (primaryHealthy primaryCircuitClosed primarySlotsFree
     fallbackHealthyAvailable egressCompliant lanPinAuthorized : Bool) :
    evaluateReplicaAffinityRouteGate false primaryHealthy primaryCircuitClosed primarySlotsFree
      fallbackHealthyAvailable egressCompliant lanPinAuthorized =
      ReplicaAffinityRouteDecision.deny_empty_pool := by
  rw [table_matches_model]
  rfl

/-- Egress violation is always denied and never relaxed on failover. -/
theorem egress_violation_always_denied
    (poolNonempty primaryHealthy primaryCircuitClosed primarySlotsFree
     fallbackHealthyAvailable lanPinAuthorized : Bool) :
    isRouteAllowed (evaluateReplicaAffinityRouteGate poolNonempty primaryHealthy primaryCircuitClosed
      primarySlotsFree fallbackHealthyAvailable false lanPinAuthorized) = false := by
  rw [table_matches_model]
  cases poolNonempty <;> rfl

/-- Unpinned private-LAN replicas are always denied on both primary and failover paths. -/
theorem unpinned_lan_always_denied
    (poolNonempty primaryHealthy primaryCircuitClosed primarySlotsFree
     fallbackHealthyAvailable egressCompliant : Bool) :
    isRouteAllowed (evaluateReplicaAffinityRouteGate poolNonempty primaryHealthy primaryCircuitClosed
      primarySlotsFree fallbackHealthyAvailable egressCompliant false) = false := by
  rw [table_matches_model]
  cases poolNonempty <;> cases egressCompliant <;> rfl

/-- Sticky primary is selected iff pool nonempty, egress compliant, LAN pin authorized,
    primary healthy, primary circuit closed, and primary slots free. -/
theorem sticky_primary_iff
    (poolNonempty primaryHealthy primaryCircuitClosed primarySlotsFree
     fallbackHealthyAvailable egressCompliant lanPinAuthorized : Bool) :
    isPrimarySticky (evaluateReplicaAffinityRouteGate poolNonempty primaryHealthy primaryCircuitClosed
      primarySlotsFree fallbackHealthyAvailable egressCompliant lanPinAuthorized) = true ↔
      (poolNonempty = true ∧ egressCompliant = true ∧ lanPinAuthorized = true ∧
       primaryHealthy = true ∧ primaryCircuitClosed = true ∧ primarySlotsFree = true) := by
  rw [table_matches_model]
  cases poolNonempty <;> cases primaryHealthy <;> cases primaryCircuitClosed <;>
    cases primarySlotsFree <;> cases fallbackHealthyAvailable <;> cases egressCompliant <;>
    cases lanPinAuthorized <;> simp [evalReplicaAffinityRouteGateModel, isPrimarySticky]

/-- Failover strictly preserves pool, egress, and LAN pin invariants. -/
theorem failover_preserves_egress_and_lan_pin
    (poolNonempty primaryHealthy primaryCircuitClosed primarySlotsFree
     fallbackHealthyAvailable egressCompliant lanPinAuthorized : Bool)
    (h : isFailover (evaluateReplicaAffinityRouteGate poolNonempty primaryHealthy primaryCircuitClosed
      primarySlotsFree fallbackHealthyAvailable egressCompliant lanPinAuthorized) = true) :
    poolNonempty = true ∧ egressCompliant = true ∧ lanPinAuthorized = true ∧ fallbackHealthyAvailable = true := by
  rw [table_matches_model] at h
  cases poolNonempty <;> cases egressCompliant <;> cases lanPinAuthorized <;>
    cases primaryHealthy <;> cases primaryCircuitClosed <;> cases primarySlotsFree <;>
    cases fallbackHealthyAvailable <;> first | exact ⟨rfl, rfl, rfl, rfl⟩ | cases h

/-- Any allowed route guarantees pool nonempty, egress compliant, and LAN pin authorized. -/
theorem allowed_requires_egress_and_lan_pin
    (poolNonempty primaryHealthy primaryCircuitClosed primarySlotsFree
     fallbackHealthyAvailable egressCompliant lanPinAuthorized : Bool)
    (h : isRouteAllowed (evaluateReplicaAffinityRouteGate poolNonempty primaryHealthy primaryCircuitClosed
      primarySlotsFree fallbackHealthyAvailable egressCompliant lanPinAuthorized) = true) :
    poolNonempty = true ∧ egressCompliant = true ∧ lanPinAuthorized = true := by
  rw [table_matches_model] at h
  cases poolNonempty <;> cases egressCompliant <;> cases lanPinAuthorized <;>
    first | exact ⟨rfl, rfl, rfl⟩ | cases h

end CnsFormal.ReplicaAffinityRouteGateMatrix
