/-
  AUTO-GENERATED from cns_micro_swarm.evaluate_micro_swarm_dispatch_gate.
  Source: framework/cns_micro_swarm.py
-/

namespace CnsFormal.MicroSwarmDispatchGateMatrix

inductive MicroSwarmDispatchDecision where
  | dispatch_execute
  | dry_run_only
  | deny_kill_switch_active
  | deny_endpoint_unpinned_ssrf
  | deny_replica_not_allowlisted
  | deny_priv06_remote_scope
  | deny_action_policy
  | deny_budget_not_reserved
  | deny_caps_or_schema_invalid
  deriving DecidableEq, Repr, BEq

def isExecuteAllowed : MicroSwarmDispatchDecision → Bool
  | MicroSwarmDispatchDecision.dispatch_execute => true
  | _ => false

def isDryRunOnly : MicroSwarmDispatchDecision → Bool
  | MicroSwarmDispatchDecision.dry_run_only => true
  | _ => false

def evalMicroSwarmDispatchGateModel
    (explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback scopeAllowedForEndpoint
     actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk killSwitchClear : Bool)
    : MicroSwarmDispatchDecision :=
  if !killSwitchClear then MicroSwarmDispatchDecision.deny_kill_switch_active
  else if !explicitOptIn then MicroSwarmDispatchDecision.dry_run_only
  else if !endpointSsrfPinnedOk then MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  else if !replicaAllowlistedOrLoopback then MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  else if !scopeAllowedForEndpoint then MicroSwarmDispatchDecision.deny_priv06_remote_scope
  else if !actionPolicyAllowed then MicroSwarmDispatchDecision.deny_action_policy
  else if !atomicBudgetReserved then MicroSwarmDispatchDecision.deny_budget_not_reserved
  else if !capsAndSchemaOk then MicroSwarmDispatchDecision.deny_caps_or_schema_invalid
  else MicroSwarmDispatchDecision.dispatch_execute

/-- 256-state Micro-Swarm Dispatch Gate exported directly from
    `cns_micro_swarm.evaluate_micro_swarm_dispatch_gate`. -/
def evaluateMicroSwarmDispatchGate :
    Bool → Bool → Bool → Bool → Bool → Bool → Bool → Bool → MicroSwarmDispatchDecision
  | false, false, false, false, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, false, false, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, false, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, false, false, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, false, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, false, false, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, false, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, false, false, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, false, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, false, true, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, false, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, false, true, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, false, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, false, true, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, false, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, false, true, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, true, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, true, false, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, true, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, true, false, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, true, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, true, false, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, true, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, true, false, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, true, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, true, true, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, true, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, true, true, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, true, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, true, true, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, false, true, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, false, true, true, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, false, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, false, false, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, false, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, false, false, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, false, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, false, false, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, false, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, false, false, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, false, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, false, true, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, false, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, false, true, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, false, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, false, true, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, false, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, false, true, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, true, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, true, false, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, true, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, true, false, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, true, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, true, false, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, true, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, true, false, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, true, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, true, true, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, true, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, true, true, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, true, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, true, true, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, false, true, true, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, false, true, true, true, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, false, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, false, false, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, false, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, false, false, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, false, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, false, false, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, false, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, false, false, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, false, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, false, true, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, false, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, false, true, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, false, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, false, true, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, false, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, false, true, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, true, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, true, false, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, true, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, true, false, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, true, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, true, false, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, true, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, true, false, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, true, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, true, true, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, true, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, true, true, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, true, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, true, true, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, false, true, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, false, true, true, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, false, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, false, false, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, false, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, false, false, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, false, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, false, false, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, false, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, false, false, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, false, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, false, true, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, false, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, false, true, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, false, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, false, true, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, false, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, false, true, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, true, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, true, false, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, true, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, true, false, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, true, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, true, false, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, true, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, true, false, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, true, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, true, true, false, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, true, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, true, true, false, true, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, true, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, true, true, true, false, true => MicroSwarmDispatchDecision.dry_run_only
  | false, true, true, true, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | false, true, true, true, true, true, true, true => MicroSwarmDispatchDecision.dry_run_only
  | true, false, false, false, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, false, false, false, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, false, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, false, false, false, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, false, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, false, false, true, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, false, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, false, false, true, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, false, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, false, true, false, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, false, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, false, true, false, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, false, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, false, true, true, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, false, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, false, true, true, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, true, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, true, false, false, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, true, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, true, false, false, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, true, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, true, false, true, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, true, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, true, false, true, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, true, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, true, true, false, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, true, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, true, true, false, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, true, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, true, true, true, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, false, true, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, false, true, true, true, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, false, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, false, false, false, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, false, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, false, false, false, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, false, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, false, false, true, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, false, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, false, false, true, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, false, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, false, true, false, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, false, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, false, true, false, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, false, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, false, true, true, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, false, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, false, true, true, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, true, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, true, false, false, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, true, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, true, false, false, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, true, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, true, false, true, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, true, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, true, false, true, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, true, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, true, true, false, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, true, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, true, true, false, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, true, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, true, true, true, false, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, false, true, true, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, false, true, true, true, true, true, true => MicroSwarmDispatchDecision.deny_endpoint_unpinned_ssrf
  | true, true, false, false, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, false, false, false, false, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, false, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, false, false, false, true, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, false, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, false, false, true, false, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, false, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, false, false, true, true, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, false, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, false, true, false, false, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, false, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, false, true, false, true, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, false, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, false, true, true, false, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, false, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, false, true, true, true, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, true, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, true, false, false, false, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, true, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, true, false, false, true, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, true, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, true, false, true, false, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, true, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, true, false, true, true, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, true, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, true, true, false, false, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, true, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, true, true, false, true, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, true, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, true, true, true, false, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, false, true, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, false, true, true, true, true, true => MicroSwarmDispatchDecision.deny_replica_not_allowlisted
  | true, true, true, false, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, false, false, false, false, true => MicroSwarmDispatchDecision.deny_priv06_remote_scope
  | true, true, true, false, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, false, false, false, true, true => MicroSwarmDispatchDecision.deny_priv06_remote_scope
  | true, true, true, false, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, false, false, true, false, true => MicroSwarmDispatchDecision.deny_priv06_remote_scope
  | true, true, true, false, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, false, false, true, true, true => MicroSwarmDispatchDecision.deny_priv06_remote_scope
  | true, true, true, false, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, false, true, false, false, true => MicroSwarmDispatchDecision.deny_priv06_remote_scope
  | true, true, true, false, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, false, true, false, true, true => MicroSwarmDispatchDecision.deny_priv06_remote_scope
  | true, true, true, false, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, false, true, true, false, true => MicroSwarmDispatchDecision.deny_priv06_remote_scope
  | true, true, true, false, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, false, true, true, true, true => MicroSwarmDispatchDecision.deny_priv06_remote_scope
  | true, true, true, true, false, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, true, false, false, false, true => MicroSwarmDispatchDecision.deny_action_policy
  | true, true, true, true, false, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, true, false, false, true, true => MicroSwarmDispatchDecision.deny_action_policy
  | true, true, true, true, false, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, true, false, true, false, true => MicroSwarmDispatchDecision.deny_action_policy
  | true, true, true, true, false, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, true, false, true, true, true => MicroSwarmDispatchDecision.deny_action_policy
  | true, true, true, true, true, false, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, true, true, false, false, true => MicroSwarmDispatchDecision.deny_budget_not_reserved
  | true, true, true, true, true, false, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, true, true, false, true, true => MicroSwarmDispatchDecision.deny_budget_not_reserved
  | true, true, true, true, true, true, false, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, true, true, true, false, true => MicroSwarmDispatchDecision.deny_caps_or_schema_invalid
  | true, true, true, true, true, true, true, false => MicroSwarmDispatchDecision.deny_kill_switch_active
  | true, true, true, true, true, true, true, true => MicroSwarmDispatchDecision.dispatch_execute

theorem table_matches_model
    (explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback scopeAllowedForEndpoint
     actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk killSwitchClear : Bool) :
    evaluateMicroSwarmDispatchGate explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback
      scopeAllowedForEndpoint actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk killSwitchClear =
      evalMicroSwarmDispatchGateModel explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback
        scopeAllowedForEndpoint actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk killSwitchClear := by
  cases explicitOptIn <;> cases endpointSsrfPinnedOk <;> cases replicaAllowlistedOrLoopback <;>
    cases scopeAllowedForEndpoint <;> cases actionPolicyAllowed <;> cases atomicBudgetReserved <;>
    cases capsAndSchemaOk <;> cases killSwitchClear <;> rfl

/-- Kill switch dominates all other guards including dry-run and execute. -/
theorem kill_switch_dominates
    (explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback scopeAllowedForEndpoint
     actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk : Bool) :
    evaluateMicroSwarmDispatchGate explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback
      scopeAllowedForEndpoint actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk false =
      MicroSwarmDispatchDecision.deny_kill_switch_active := by
  rw [table_matches_model]
  rfl

/-- Zero-network default: without explicit opt-in, execution is never allowed. -/
theorem zero_network_default
    (endpointSsrfPinnedOk replicaAllowlistedOrLoopback scopeAllowedForEndpoint
     actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk killSwitchClear : Bool) :
    isExecuteAllowed (evaluateMicroSwarmDispatchGate false endpointSsrfPinnedOk
      replicaAllowlistedOrLoopback scopeAllowedForEndpoint actionPolicyAllowed
      atomicBudgetReserved capsAndSchemaOk killSwitchClear) = false := by
  rw [table_matches_model]
  cases killSwitchClear <;> rfl

/-- Unpinned or SSRF-failing endpoints are never allowed to execute. -/
theorem unpinned_ssrf_denied
    (explicitOptIn replicaAllowlistedOrLoopback scopeAllowedForEndpoint
     actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk killSwitchClear : Bool) :
    isExecuteAllowed (evaluateMicroSwarmDispatchGate explicitOptIn false
      replicaAllowlistedOrLoopback scopeAllowedForEndpoint actionPolicyAllowed
      atomicBudgetReserved capsAndSchemaOk killSwitchClear) = false := by
  rw [table_matches_model]
  cases killSwitchClear <;> cases explicitOptIn <;> rfl

/-- Unallowlisted non-loopback replicas are never allowed to execute. -/
theorem unallowlisted_replica_denied
    (explicitOptIn endpointSsrfPinnedOk scopeAllowedForEndpoint
     actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk killSwitchClear : Bool) :
    isExecuteAllowed (evaluateMicroSwarmDispatchGate explicitOptIn endpointSsrfPinnedOk
      false scopeAllowedForEndpoint actionPolicyAllowed
      atomicBudgetReserved capsAndSchemaOk killSwitchClear) = false := by
  rw [table_matches_model]
  cases killSwitchClear <;> cases explicitOptIn <;> cases endpointSsrfPinnedOk <;> rfl

/-- PRIV-06 remote scope violation is never allowed to execute. -/
theorem priv06_remote_scope_denied
    (explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback
     actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk killSwitchClear : Bool) :
    isExecuteAllowed (evaluateMicroSwarmDispatchGate explicitOptIn endpointSsrfPinnedOk
      replicaAllowlistedOrLoopback false actionPolicyAllowed
      atomicBudgetReserved capsAndSchemaOk killSwitchClear) = false := by
  rw [table_matches_model]
  cases killSwitchClear <;> cases explicitOptIn <;> cases endpointSsrfPinnedOk <;>
    cases replicaAllowlistedOrLoopback <;> rfl

/-- ActionPolicy denial always prevents execution. -/
theorem action_policy_required
    (explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback scopeAllowedForEndpoint
     atomicBudgetReserved capsAndSchemaOk killSwitchClear : Bool) :
    isExecuteAllowed (evaluateMicroSwarmDispatchGate explicitOptIn endpointSsrfPinnedOk
      replicaAllowlistedOrLoopback scopeAllowedForEndpoint false
      atomicBudgetReserved capsAndSchemaOk killSwitchClear) = false := by
  rw [table_matches_model]
  cases killSwitchClear <;> cases explicitOptIn <;> cases endpointSsrfPinnedOk <;>
    cases replicaAllowlistedOrLoopback <;> cases scopeAllowedForEndpoint <;> rfl

/-- Unreserved budget always prevents execution. -/
theorem unreserved_budget_denied
    (explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback scopeAllowedForEndpoint
     actionPolicyAllowed capsAndSchemaOk killSwitchClear : Bool) :
    isExecuteAllowed (evaluateMicroSwarmDispatchGate explicitOptIn endpointSsrfPinnedOk
      replicaAllowlistedOrLoopback scopeAllowedForEndpoint actionPolicyAllowed
      false capsAndSchemaOk killSwitchClear) = false := by
  rw [table_matches_model]
  cases killSwitchClear <;> cases explicitOptIn <;> cases endpointSsrfPinnedOk <;>
    cases replicaAllowlistedOrLoopback <;> cases scopeAllowedForEndpoint <;>
    cases actionPolicyAllowed <;> rfl

/-- Invalid caps or schema always prevents execution. -/
theorem invalid_caps_or_schema_denied
    (explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback scopeAllowedForEndpoint
     actionPolicyAllowed atomicBudgetReserved killSwitchClear : Bool) :
    isExecuteAllowed (evaluateMicroSwarmDispatchGate explicitOptIn endpointSsrfPinnedOk
      replicaAllowlistedOrLoopback scopeAllowedForEndpoint actionPolicyAllowed
      atomicBudgetReserved false killSwitchClear) = false := by
  rw [table_matches_model]
  cases killSwitchClear <;> cases explicitOptIn <;> cases endpointSsrfPinnedOk <;>
    cases replicaAllowlistedOrLoopback <;> cases scopeAllowedForEndpoint <;>
    cases actionPolicyAllowed <;> cases atomicBudgetReserved <;> rfl

/-- Execution is allowed iff all 8 safety guards hold simultaneously. -/
theorem dispatch_execute_iff
    (explicitOptIn endpointSsrfPinnedOk replicaAllowlistedOrLoopback scopeAllowedForEndpoint
     actionPolicyAllowed atomicBudgetReserved capsAndSchemaOk killSwitchClear : Bool) :
    isExecuteAllowed (evaluateMicroSwarmDispatchGate explicitOptIn endpointSsrfPinnedOk
      replicaAllowlistedOrLoopback scopeAllowedForEndpoint actionPolicyAllowed
      atomicBudgetReserved capsAndSchemaOk killSwitchClear) = true ↔
      (explicitOptIn = true ∧ endpointSsrfPinnedOk = true ∧ replicaAllowlistedOrLoopback = true ∧
       scopeAllowedForEndpoint = true ∧ actionPolicyAllowed = true ∧ atomicBudgetReserved = true ∧
       capsAndSchemaOk = true ∧ killSwitchClear = true) := by
  rw [table_matches_model]
  cases killSwitchClear <;> cases explicitOptIn <;> cases endpointSsrfPinnedOk <;>
    cases replicaAllowlistedOrLoopback <;> cases scopeAllowedForEndpoint <;>
    cases actionPolicyAllowed <;> cases atomicBudgetReserved <;> cases capsAndSchemaOk <;>
    decide

end CnsFormal.MicroSwarmDispatchGateMatrix
