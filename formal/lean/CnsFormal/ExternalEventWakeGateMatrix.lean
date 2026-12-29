/-
  ExternalEventWakeGateMatrix.lean
  Source: framework/cns_triggers.py (evaluate_external_event_wake_gate)
-/

namespace CnsFormal.ExternalEventWakeGateMatrix

inductive ExternalEventWakeGateDecision where
  | deny_invalid_schema
  | noop_not_waiting
  | waiting_unmet
  | surface_wake_external_event
  | surface_wake_snooze_expired
  | allow_human_wake
  deriving DecidableEq, Repr, BEq

/-- `wake_on.external_event` deterministic wake gate table matching
    `cns_triggers.evaluate_external_event_wake_gate` (all 64 finite states).
    Arguments:
      `schemaValid`, `cardIsWaiting`, `externalEventMatched`,
      `snoozeExpired`, `modeSatisfied`, `humanConfirmed`. -/
def evaluateExternalEventWakeGate :
    Bool → Bool → Bool → Bool → Bool → Bool → ExternalEventWakeGateDecision
  | false, false, false, false, false, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, false, false, false, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, false, false, true, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, false, false, true, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, false, true, false, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, false, true, false, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, false, true, true, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, false, true, true, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, true, false, false, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, true, false, false, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, true, false, true, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, true, false, true, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, true, true, false, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, true, true, false, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, true, true, true, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, false, true, true, true, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, false, false, false, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, false, false, false, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, false, false, true, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, false, false, true, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, false, true, false, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, false, true, false, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, false, true, true, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, false, true, true, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, true, false, false, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, true, false, false, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, true, false, true, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, true, false, true, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, true, true, false, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, true, true, false, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, true, true, true, false => ExternalEventWakeGateDecision.deny_invalid_schema
  | false, true, true, true, true, true => ExternalEventWakeGateDecision.deny_invalid_schema
  | true, false, false, false, false, false => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, false, false, false, true => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, false, false, true, false => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, false, false, true, true => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, false, true, false, false => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, false, true, false, true => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, false, true, true, false => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, false, true, true, true => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, true, false, false, false => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, true, false, false, true => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, true, false, true, false => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, true, false, true, true => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, true, true, false, false => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, true, true, false, true => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, true, true, true, false => ExternalEventWakeGateDecision.noop_not_waiting
  | true, false, true, true, true, true => ExternalEventWakeGateDecision.noop_not_waiting
  | true, true, false, false, false, false => ExternalEventWakeGateDecision.waiting_unmet
  | true, true, false, false, false, true => ExternalEventWakeGateDecision.allow_human_wake
  | true, true, false, false, true, false => ExternalEventWakeGateDecision.waiting_unmet
  | true, true, false, false, true, true => ExternalEventWakeGateDecision.allow_human_wake
  | true, true, false, true, false, false => ExternalEventWakeGateDecision.surface_wake_snooze_expired
  | true, true, false, true, false, true => ExternalEventWakeGateDecision.allow_human_wake
  | true, true, false, true, true, false => ExternalEventWakeGateDecision.surface_wake_snooze_expired
  | true, true, false, true, true, true => ExternalEventWakeGateDecision.allow_human_wake
  | true, true, true, false, false, false => ExternalEventWakeGateDecision.waiting_unmet
  | true, true, true, false, false, true => ExternalEventWakeGateDecision.allow_human_wake
  | true, true, true, false, true, false => ExternalEventWakeGateDecision.surface_wake_external_event
  | true, true, true, false, true, true => ExternalEventWakeGateDecision.allow_human_wake
  | true, true, true, true, false, false => ExternalEventWakeGateDecision.surface_wake_snooze_expired
  | true, true, true, true, false, true => ExternalEventWakeGateDecision.allow_human_wake
  | true, true, true, true, true, false => ExternalEventWakeGateDecision.surface_wake_external_event
  | true, true, true, true, true, true => ExternalEventWakeGateDecision.allow_human_wake

/-- Invalid schema (`schemaValid = false`) ALWAYS fails closed with `deny_invalid_schema`. -/
theorem invalid_schema_always_denied (waiting extMatched snoozeExp modeSat confirmed : Bool) :
    evaluateExternalEventWakeGate false waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.deny_invalid_schema := by
  cases waiting <;> cases extMatched <;> cases snoozeExp <;> cases modeSat <;> cases confirmed <;> decide

/-- Valid-schema non-waiting or closed cards (`cardIsWaiting = false`) ALWAYS return `noop_not_waiting`. -/
theorem non_waiting_card_always_noop (extMatched snoozeExp modeSat confirmed : Bool) :
    evaluateExternalEventWakeGate true false extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.noop_not_waiting := by
  cases extMatched <;> cases snoozeExp <;> cases modeSat <;> cases confirmed <;> decide

/-- Non-waiting or closed cards NEVER wake under any condition or override. -/
theorem non_waiting_never_wakes (schemaValid extMatched snoozeExp modeSat confirmed : Bool) :
    evaluateExternalEventWakeGate schemaValid false extMatched snoozeExp modeSat confirmed ≠
      ExternalEventWakeGateDecision.surface_wake_external_event ∧
    evaluateExternalEventWakeGate schemaValid false extMatched snoozeExp modeSat confirmed ≠
      ExternalEventWakeGateDecision.surface_wake_snooze_expired ∧
    evaluateExternalEventWakeGate schemaValid false extMatched snoozeExp modeSat confirmed ≠
      ExternalEventWakeGateDecision.allow_human_wake := by
  cases schemaValid <;> cases extMatched <;> cases snoozeExp <;> cases modeSat <;> cases confirmed <;> decide

/-- Explicit human wake override ALWAYS succeeds on valid waiting cards. -/
theorem human_override_allows_valid_waiting (extMatched snoozeExp modeSat : Bool) :
    evaluateExternalEventWakeGate true true extMatched snoozeExp modeSat true =
      ExternalEventWakeGateDecision.allow_human_wake := by
  cases extMatched <;> cases snoozeExp <;> cases modeSat <;> decide

/-- `surface_wake_external_event` requires valid schema, waiting card, matched event,
    satisfied mode, and no human override. -/
theorem external_event_wake_iff (schemaValid waiting extMatched snoozeExp modeSat confirmed : Bool) :
    evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.surface_wake_external_event ↔
    (schemaValid = true ∧ waiting = true ∧ extMatched = true ∧ modeSat = true ∧ confirmed = false) := by
  cases schemaValid <;> cases waiting <;> cases extMatched <;> cases snoozeExp <;> cases modeSat <;> cases confirmed <;> decide

/-- `surface_wake_snooze_expired` fires iff valid waiting card, snooze expired,
    human override absent, and event-plus-mode did not already wake first. -/
theorem snooze_expired_wake_iff (schemaValid waiting extMatched snoozeExp modeSat confirmed : Bool) :
    evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.surface_wake_snooze_expired ↔
    (schemaValid = true ∧ waiting = true ∧ snoozeExp = true ∧ confirmed = false ∧
      ¬(extMatched = true ∧ modeSat = true)) := by
  cases schemaValid <;> cases waiting <;> cases extMatched <;> cases snoozeExp <;> cases modeSat <;> cases confirmed <;> decide

/-- `waiting_unmet` fires iff valid waiting card, no human override, snooze not expired,
    and event-plus-mode is not satisfied. -/
theorem waiting_unmet_iff (schemaValid waiting extMatched snoozeExp modeSat confirmed : Bool) :
    evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.waiting_unmet ↔
    (schemaValid = true ∧ waiting = true ∧ snoozeExp = false ∧ confirmed = false ∧
      ¬(extMatched = true ∧ modeSat = true)) := by
  cases schemaValid <;> cases waiting <;> cases extMatched <;> cases snoozeExp <;> cases modeSat <;> cases confirmed <;> decide

/-- Exhaustive coverage: every state maps to one of the 6 `ExternalEventWakeGateDecision` constructors. -/
theorem gate_exhaustive_coverage (schemaValid waiting extMatched snoozeExp modeSat confirmed : Bool) :
    evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.deny_invalid_schema ∨
    evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.noop_not_waiting ∨
    evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.waiting_unmet ∨
    evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.surface_wake_external_event ∨
    evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.surface_wake_snooze_expired ∨
    evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed =
      ExternalEventWakeGateDecision.allow_human_wake := by
  cases evaluateExternalEventWakeGate schemaValid waiting extMatched snoozeExp modeSat confirmed <;> decide

end CnsFormal.ExternalEventWakeGateMatrix
