/-
  Generated from framework/cns_inbound_hooks.py (`evaluate_inbound_webhook_gate`).
  Coordinator will wire into scripts/export_cns_tables_to_lean.py and CnsFormal.lean on merge.
-/

namespace CnsFormal.InboundWebhookGateMatrix

inductive InboundWebhookGateDecision where
  | deny_board_paused
  | deny_oversized_body
  | deny_invalid_signature
  | deny_replay_event
  | deny_untrusted_handler
  | deny_invalid_transition
  | allow_dispatch
  deriving DecidableEq, Repr, BEq

def isAllowDecision : InboundWebhookGateDecision → Bool
  | InboundWebhookGateDecision.allow_dispatch => true
  | _ => false

/-- Pure 64-state finite model matching `cns_inbound_hooks.evaluate_inbound_webhook_gate`. -/
def evalInboundWebhookGateModel
    (boardPaused bodyWithinCap signatureAndWindowOk
     eventIsFresh handlerTrusted targetTransitionValid : Bool) :
    InboundWebhookGateDecision :=
  if boardPaused then InboundWebhookGateDecision.deny_board_paused
  else if !bodyWithinCap then InboundWebhookGateDecision.deny_oversized_body
  else if !signatureAndWindowOk then InboundWebhookGateDecision.deny_invalid_signature
  else if !eventIsFresh then InboundWebhookGateDecision.deny_replay_event
  else if !handlerTrusted then InboundWebhookGateDecision.deny_untrusted_handler
  else if !targetTransitionValid then InboundWebhookGateDecision.deny_invalid_transition
  else InboundWebhookGateDecision.allow_dispatch

/-- 64-state DMZ Inbound Webhook Security Gate exported directly from
    `cns_inbound_hooks.evaluate_inbound_webhook_gate`. -/
def evaluateInboundWebhookGate :
    Bool → Bool → Bool → Bool → Bool → Bool → InboundWebhookGateDecision
  | false, false, false, false, false, false => InboundWebhookGateDecision.deny_oversized_body
  | false, false, false, false, false, true => InboundWebhookGateDecision.deny_oversized_body
  | false, false, false, false, true, false => InboundWebhookGateDecision.deny_oversized_body
  | false, false, false, false, true, true => InboundWebhookGateDecision.deny_oversized_body
  | false, false, false, true, false, false => InboundWebhookGateDecision.deny_oversized_body
  | false, false, false, true, false, true => InboundWebhookGateDecision.deny_oversized_body
  | false, false, false, true, true, false => InboundWebhookGateDecision.deny_oversized_body
  | false, false, false, true, true, true => InboundWebhookGateDecision.deny_oversized_body
  | false, false, true, false, false, false => InboundWebhookGateDecision.deny_oversized_body
  | false, false, true, false, false, true => InboundWebhookGateDecision.deny_oversized_body
  | false, false, true, false, true, false => InboundWebhookGateDecision.deny_oversized_body
  | false, false, true, false, true, true => InboundWebhookGateDecision.deny_oversized_body
  | false, false, true, true, false, false => InboundWebhookGateDecision.deny_oversized_body
  | false, false, true, true, false, true => InboundWebhookGateDecision.deny_oversized_body
  | false, false, true, true, true, false => InboundWebhookGateDecision.deny_oversized_body
  | false, false, true, true, true, true => InboundWebhookGateDecision.deny_oversized_body
  | false, true, false, false, false, false => InboundWebhookGateDecision.deny_invalid_signature
  | false, true, false, false, false, true => InboundWebhookGateDecision.deny_invalid_signature
  | false, true, false, false, true, false => InboundWebhookGateDecision.deny_invalid_signature
  | false, true, false, false, true, true => InboundWebhookGateDecision.deny_invalid_signature
  | false, true, false, true, false, false => InboundWebhookGateDecision.deny_invalid_signature
  | false, true, false, true, false, true => InboundWebhookGateDecision.deny_invalid_signature
  | false, true, false, true, true, false => InboundWebhookGateDecision.deny_invalid_signature
  | false, true, false, true, true, true => InboundWebhookGateDecision.deny_invalid_signature
  | false, true, true, false, false, false => InboundWebhookGateDecision.deny_replay_event
  | false, true, true, false, false, true => InboundWebhookGateDecision.deny_replay_event
  | false, true, true, false, true, false => InboundWebhookGateDecision.deny_replay_event
  | false, true, true, false, true, true => InboundWebhookGateDecision.deny_replay_event
  | false, true, true, true, false, false => InboundWebhookGateDecision.deny_untrusted_handler
  | false, true, true, true, false, true => InboundWebhookGateDecision.deny_untrusted_handler
  | false, true, true, true, true, false => InboundWebhookGateDecision.deny_invalid_transition
  | false, true, true, true, true, true => InboundWebhookGateDecision.allow_dispatch
  | true, false, false, false, false, false => InboundWebhookGateDecision.deny_board_paused
  | true, false, false, false, false, true => InboundWebhookGateDecision.deny_board_paused
  | true, false, false, false, true, false => InboundWebhookGateDecision.deny_board_paused
  | true, false, false, false, true, true => InboundWebhookGateDecision.deny_board_paused
  | true, false, false, true, false, false => InboundWebhookGateDecision.deny_board_paused
  | true, false, false, true, false, true => InboundWebhookGateDecision.deny_board_paused
  | true, false, false, true, true, false => InboundWebhookGateDecision.deny_board_paused
  | true, false, false, true, true, true => InboundWebhookGateDecision.deny_board_paused
  | true, false, true, false, false, false => InboundWebhookGateDecision.deny_board_paused
  | true, false, true, false, false, true => InboundWebhookGateDecision.deny_board_paused
  | true, false, true, false, true, false => InboundWebhookGateDecision.deny_board_paused
  | true, false, true, false, true, true => InboundWebhookGateDecision.deny_board_paused
  | true, false, true, true, false, false => InboundWebhookGateDecision.deny_board_paused
  | true, false, true, true, false, true => InboundWebhookGateDecision.deny_board_paused
  | true, false, true, true, true, false => InboundWebhookGateDecision.deny_board_paused
  | true, false, true, true, true, true => InboundWebhookGateDecision.deny_board_paused
  | true, true, false, false, false, false => InboundWebhookGateDecision.deny_board_paused
  | true, true, false, false, false, true => InboundWebhookGateDecision.deny_board_paused
  | true, true, false, false, true, false => InboundWebhookGateDecision.deny_board_paused
  | true, true, false, false, true, true => InboundWebhookGateDecision.deny_board_paused
  | true, true, false, true, false, false => InboundWebhookGateDecision.deny_board_paused
  | true, true, false, true, false, true => InboundWebhookGateDecision.deny_board_paused
  | true, true, false, true, true, false => InboundWebhookGateDecision.deny_board_paused
  | true, true, false, true, true, true => InboundWebhookGateDecision.deny_board_paused
  | true, true, true, false, false, false => InboundWebhookGateDecision.deny_board_paused
  | true, true, true, false, false, true => InboundWebhookGateDecision.deny_board_paused
  | true, true, true, false, true, false => InboundWebhookGateDecision.deny_board_paused
  | true, true, true, false, true, true => InboundWebhookGateDecision.deny_board_paused
  | true, true, true, true, false, false => InboundWebhookGateDecision.deny_board_paused
  | true, true, true, true, false, true => InboundWebhookGateDecision.deny_board_paused
  | true, true, true, true, true, false => InboundWebhookGateDecision.deny_board_paused
  | true, true, true, true, true, true => InboundWebhookGateDecision.deny_board_paused

/-- Exported 64-state Python table matches `evalInboundWebhookGateModel` everywhere. -/
theorem table_matches_model
    (boardPaused bodyWithinCap signatureAndWindowOk
     eventIsFresh handlerTrusted targetTransitionValid : Bool) :
    evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid =
    evalInboundWebhookGateModel boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid := by
  cases boardPaused <;> cases bodyWithinCap <;> cases signatureAndWindowOk <;>
    cases eventIsFresh <;> cases handlerTrusted <;> cases targetTransitionValid <;> rfl

/-- Paused board (`boardPaused = true`) ALWAYS denies with `deny_board_paused`. -/
theorem paused_board_always_denies
    (bodyWithinCap signatureAndWindowOk eventIsFresh handlerTrusted targetTransitionValid : Bool) :
    evaluateInboundWebhookGate true bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid = InboundWebhookGateDecision.deny_board_paused ∧
    isAllowDecision (evaluateInboundWebhookGate true bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid) = false := by
  rw [table_matches_model]
  cases bodyWithinCap <;> cases signatureAndWindowOk <;>
    cases eventIsFresh <;> cases handlerTrusted <;> cases targetTransitionValid <;> decide

/-- Oversized bodies (`bodyWithinCap = false`) NEVER dispatch. -/
theorem oversized_body_never_dispatches
    (boardPaused signatureAndWindowOk eventIsFresh handlerTrusted targetTransitionValid : Bool) :
    isAllowDecision (evaluateInboundWebhookGate boardPaused false signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid) = false := by
  rw [table_matches_model]
  cases boardPaused <;> cases signatureAndWindowOk <;>
    cases eventIsFresh <;> cases handlerTrusted <;> cases targetTransitionValid <;> decide

/-- Bad or out-of-window signatures (`signatureAndWindowOk = false`) NEVER dispatch. -/
theorem invalid_signature_never_dispatches
    (boardPaused bodyWithinCap eventIsFresh handlerTrusted targetTransitionValid : Bool) :
    isAllowDecision (evaluateInboundWebhookGate boardPaused bodyWithinCap false
      eventIsFresh handlerTrusted targetTransitionValid) = false := by
  rw [table_matches_model]
  cases boardPaused <;> cases bodyWithinCap <;>
    cases eventIsFresh <;> cases handlerTrusted <;> cases targetTransitionValid <;> decide

/-- Replayed events (`eventIsFresh = false`) NEVER dispatch. -/
theorem replayed_event_never_dispatches
    (boardPaused bodyWithinCap signatureAndWindowOk handlerTrusted targetTransitionValid : Bool) :
    isAllowDecision (evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      false handlerTrusted targetTransitionValid) = false := by
  rw [table_matches_model]
  cases boardPaused <;> cases bodyWithinCap <;> cases signatureAndWindowOk <;>
    cases handlerTrusted <;> cases targetTransitionValid <;> decide

/-- Missing or untrusted handlers (`handlerTrusted = false`) NEVER dispatch. -/
theorem untrusted_handler_never_dispatches
    (boardPaused bodyWithinCap signatureAndWindowOk eventIsFresh targetTransitionValid : Bool) :
    isAllowDecision (evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh false targetTransitionValid) = false := by
  rw [table_matches_model]
  cases boardPaused <;> cases bodyWithinCap <;> cases signatureAndWindowOk <;>
    cases eventIsFresh <;> cases targetTransitionValid <;> decide

/-- Invalid targets or disallowed transitions (`targetTransitionValid = false`) NEVER dispatch. -/
theorem invalid_transition_never_dispatches
    (boardPaused bodyWithinCap signatureAndWindowOk eventIsFresh handlerTrusted : Bool) :
    isAllowDecision (evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted false) = false := by
  rw [table_matches_model]
  cases boardPaused <;> cases bodyWithinCap <;> cases signatureAndWindowOk <;>
    cases eventIsFresh <;> cases handlerTrusted <;> decide

/-- `allow_dispatch` is possible IFF every single safety precondition holds. -/
theorem allow_dispatch_iff
    (boardPaused bodyWithinCap signatureAndWindowOk
     eventIsFresh handlerTrusted targetTransitionValid : Bool) :
    evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid = InboundWebhookGateDecision.allow_dispatch ↔
    (boardPaused = false ∧ bodyWithinCap = true ∧ signatureAndWindowOk = true ∧
     eventIsFresh = true ∧ handlerTrusted = true ∧ targetTransitionValid = true) := by
  rw [table_matches_model]
  cases boardPaused <;> cases bodyWithinCap <;> cases signatureAndWindowOk <;>
    cases eventIsFresh <;> cases handlerTrusted <;> cases targetTransitionValid <;> decide

/-- Exhaustive coverage: every state maps to one of the 7 `InboundWebhookGateDecision` constructors. -/
theorem gate_exhaustive_coverage
    (boardPaused bodyWithinCap signatureAndWindowOk
     eventIsFresh handlerTrusted targetTransitionValid : Bool) :
    evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid = InboundWebhookGateDecision.deny_board_paused ∨
    evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid = InboundWebhookGateDecision.deny_oversized_body ∨
    evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid = InboundWebhookGateDecision.deny_invalid_signature ∨
    evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid = InboundWebhookGateDecision.deny_replay_event ∨
    evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid = InboundWebhookGateDecision.deny_untrusted_handler ∨
    evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid = InboundWebhookGateDecision.deny_invalid_transition ∨
    evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
      eventIsFresh handlerTrusted targetTransitionValid = InboundWebhookGateDecision.allow_dispatch := by
  cases evaluateInboundWebhookGate boardPaused bodyWithinCap signatureAndWindowOk
    eventIsFresh handlerTrusted targetTransitionValid <;> decide

end CnsFormal.InboundWebhookGateMatrix
