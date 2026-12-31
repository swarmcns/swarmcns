---- MODULE CnsAutopilotMicroSwarmDispatch ----
\* Models: framework/cns_autopilot_kernel.py, modules/autopilot/autopilot.py, framework/cns_micro_swarm.py
\*
\* Bounded TLA+ model of opt-in Autopilot micro-swarm step routing enforcing:
\*   1. Kill-switch preemption (no dispatch after killSwitch, mid-run discard on trip).
\*   2. Atomic worst-case USD spend reservation & refund/commit reconciliation.
\*   3. Mandatory S5 <untrusted_micro_swarm> output quarantine.
\*   4. Zero direct write/claim/mutation authority for micro-swarm step outputs.
\*   5. Single-use ActionPolicy approval consumption.
\*
\* In _Fixed.cfg (AllowBuggyDispatch = FALSE):
\*   All invariants and liveness hold across every reachable state.
\*
\* In _Buggy.cfg (AllowBuggyDispatch = TRUE):
\*   Enables buggy transitions that ignore kill-switch preemption, skip reservedUsd
\*   in budget checks, expose unquarantined output, or attempt direct mutation.

EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    Steps,               \* Finite set of micro-swarm step IDs, e.g. {"s1", "s2"}
    MaxBudget,           \* Integer cents burst budget ceiling, e.g. 2
    WorstCost,           \* Integer cents worst-case cost per execute step, e.g. 2
    AllowBuggyDispatch   \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

VARIABLES
    stepState,           \* [Steps -> {"idle", "running", "done", "aborted", "denied"}]
    optIn,               \* BOOLEAN: explicit allow_micro_swarm_steps opt-in (default FALSE)
    killSwitch,          \* BOOLEAN: global emergency kill-switch
    actionApproved,      \* [Steps -> BOOLEAN]: single-use ActionPolicy approval token
    reservedUsd,         \* 0..(Cardinality(Steps) * WorstCost)
    spentUsd,            \* 0..(Cardinality(Steps) * WorstCost)
    outputQuarantined,   \* [Steps -> BOOLEAN]: wrapped in <untrusted_micro_swarm>
    outputExposed,       \* [Steps -> BOOLEAN]: returned to Autopilot caller
    postKillDispatch,    \* BOOLEAN: step dispatched after killSwitch tripped
    mutationAttempted    \* BOOLEAN: step requested/exercised write or claim mutation

vars == <<
    stepState, optIn, killSwitch, actionApproved,
    reservedUsd, spentUsd, outputQuarantined, outputExposed,
    postKillDispatch, mutationAttempted
>>

Init ==
    /\ stepState = [s \in Steps |-> "idle"]
    /\ optIn = FALSE
    /\ killSwitch = FALSE
    /\ actionApproved = [s \in Steps |-> FALSE]
    /\ reservedUsd = 0
    /\ spentUsd = 0
    /\ outputQuarantined = [s \in Steps |-> FALSE]
    /\ outputExposed = [s \in Steps |-> FALSE]
    /\ postKillDispatch = FALSE
    /\ mutationAttempted = FALSE

\* ---------------------------------------------------------------------------
\* Configuration, Approval & Kill-Switch Actions
\* ---------------------------------------------------------------------------

EnableOptIn ==
    /\ ~optIn
    /\ optIn' = TRUE
    /\ UNCHANGED <<
        stepState, killSwitch, actionApproved,
        reservedUsd, spentUsd, outputQuarantined, outputExposed,
        postKillDispatch, mutationAttempted
       >>

GrantApproval(s) ==
    /\ ~killSwitch
    /\ stepState[s] = "idle"
    /\ ~actionApproved[s]
    /\ actionApproved' = [actionApproved EXCEPT ![s] = TRUE]
    /\ UNCHANGED <<
        stepState, optIn, killSwitch,
        reservedUsd, spentUsd, outputQuarantined, outputExposed,
        postKillDispatch, mutationAttempted
       >>

TripKillSwitch ==
    /\ ~killSwitch
    /\ killSwitch' = TRUE
    /\ UNCHANGED <<
        stepState, optIn, actionApproved,
        reservedUsd, spentUsd, outputQuarantined, outputExposed,
        postKillDispatch, mutationAttempted
       >>

\* ---------------------------------------------------------------------------
\* Fixed Protocol: Preemption + Atomic Reservation + S5 Quarantine + No Mutation
\* ---------------------------------------------------------------------------

ReserveAndStartFixed(s) ==
    /\ ~AllowBuggyDispatch
    /\ ~killSwitch
    /\ optIn
    /\ stepState[s] = "idle"
    /\ actionApproved[s]
    /\ IF spentUsd + reservedUsd + WorstCost <= MaxBudget THEN
           /\ actionApproved' = [actionApproved EXCEPT ![s] = FALSE]
           /\ reservedUsd' = reservedUsd + WorstCost
           /\ stepState' = [stepState EXCEPT ![s] = "running"]
       ELSE
           /\ actionApproved' = [actionApproved EXCEPT ![s] = FALSE]
           /\ stepState' = [stepState EXCEPT ![s] = "denied"]
           /\ UNCHANGED reservedUsd
    /\ UNCHANGED <<
        optIn, killSwitch, spentUsd, outputQuarantined, outputExposed,
        postKillDispatch, mutationAttempted
       >>

CompleteFixed(s) ==
    /\ ~AllowBuggyDispatch
    /\ stepState[s] = "running"
    /\ reservedUsd' = reservedUsd - WorstCost
    /\ IF killSwitch THEN
           \* Mid-run kill-switch preemption: discard output & refund reservation.
           /\ stepState' = [stepState EXCEPT ![s] = "aborted"]
           /\ outputQuarantined' = [outputQuarantined EXCEPT ![s] = FALSE]
           /\ outputExposed' = [outputExposed EXCEPT ![s] = FALSE]
           /\ UNCHANGED spentUsd
       ELSE
           \* S5 quarantine mandatory before exposing advisory output.
           /\ stepState' = [stepState EXCEPT ![s] = "done"]
           /\ spentUsd' = spentUsd + WorstCost
           /\ outputQuarantined' = [outputQuarantined EXCEPT ![s] = TRUE]
           /\ outputExposed' = [outputExposed EXCEPT ![s] = TRUE]
    /\ UNCHANGED <<
        optIn, killSwitch, actionApproved, postKillDispatch, mutationAttempted
       >>

AbortFixed(s) ==
    /\ ~AllowBuggyDispatch
    /\ stepState[s] = "running"
    /\ reservedUsd' = reservedUsd - WorstCost
    /\ stepState' = [stepState EXCEPT ![s] = "aborted"]
    /\ outputQuarantined' = [outputQuarantined EXCEPT ![s] = FALSE]
    /\ outputExposed' = [outputExposed EXCEPT ![s] = FALSE]
    /\ UNCHANGED <<
        optIn, killSwitch, actionApproved, spentUsd, postKillDispatch, mutationAttempted
       >>

\* ---------------------------------------------------------------------------
\* Buggy Protocol (Enabled ONLY when AllowBuggyDispatch = TRUE)
\* ---------------------------------------------------------------------------

BuggyStartIgnoringKillAndReserve(s) ==
    /\ AllowBuggyDispatch
    /\ stepState[s] = "idle"
    /\ IF spentUsd + WorstCost <= MaxBudget THEN
           /\ stepState' = [stepState EXCEPT ![s] = "running"]
           /\ postKillDispatch' = (postKillDispatch \/ killSwitch)
           /\ UNCHANGED reservedUsd
       ELSE
           /\ stepState' = [stepState EXCEPT ![s] = "denied"]
           /\ UNCHANGED <<reservedUsd, postKillDispatch>>
    /\ UNCHANGED <<
        optIn, killSwitch, actionApproved, spentUsd,
        outputQuarantined, outputExposed, mutationAttempted
       >>

BuggyCompleteUnquarantinedAndMutate(s) ==
    /\ AllowBuggyDispatch
    /\ stepState[s] = "running"
    /\ stepState' = [stepState EXCEPT ![s] = "done"]
    /\ spentUsd' = spentUsd + WorstCost
    /\ outputQuarantined' = [outputQuarantined EXCEPT ![s] = FALSE]
    /\ outputExposed' = [outputExposed EXCEPT ![s] = TRUE]
    /\ mutationAttempted' = TRUE
    /\ UNCHANGED <<optIn, killSwitch, actionApproved, reservedUsd, postKillDispatch>>

AllSettled ==
    /\ \A s \in Steps : stepState[s] /= "running"
    /\ UNCHANGED vars

Next ==
    \/ EnableOptIn
    \/ TripKillSwitch
    \/ AllSettled
    \/ (\E s \in Steps :
            GrantApproval(s)
         \/ ReserveAndStartFixed(s)
         \/ CompleteFixed(s)
         \/ AbortFixed(s)
         \/ BuggyStartIgnoringKillAndReserve(s)
         \/ BuggyCompleteUnquarantinedAndMutate(s))

Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

\* ---------------------------------------------------------------------------
\* Safety Invariants & Liveness
\* ---------------------------------------------------------------------------

InvTypeOK ==
    /\ \A s \in Steps : stepState[s] \in {"idle", "running", "done", "aborted", "denied"}
    /\ optIn \in BOOLEAN
    /\ killSwitch \in BOOLEAN
    /\ \A s \in Steps : actionApproved[s] \in BOOLEAN
    /\ reservedUsd \in 0..(Cardinality(Steps) * WorstCost)
    /\ spentUsd \in 0..(Cardinality(Steps) * WorstCost)
    /\ \A s \in Steps : outputQuarantined[s] \in BOOLEAN
    /\ \A s \in Steps : outputExposed[s] \in BOOLEAN
    /\ postKillDispatch \in BOOLEAN
    /\ mutationAttempted \in BOOLEAN

InvBudgetNeverOvershoots ==
    spentUsd + reservedUsd <= MaxBudget

InvExactReserveAccounting ==
    reservedUsd = Cardinality({s \in Steps : stepState[s] = "running"}) * WorstCost

InvOutputsAlwaysQuarantined ==
    \A s \in Steps : outputExposed[s] => outputQuarantined[s]

InvZeroMutationAuthority ==
    ~mutationAttempted

InvNoPostKillDispatch ==
    ~postKillDispatch

PropEventuallySettled ==
    \A s \in Steps : [](stepState[s] = "running" => <>(stepState[s] \in {"done", "aborted"}))

====
