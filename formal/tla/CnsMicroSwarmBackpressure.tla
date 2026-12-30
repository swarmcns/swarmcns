---- MODULE CnsMicroSwarmBackpressure ----
\* Models: framework/cns_micro_swarm.py, framework/cns_replica_router.py, framework/cns_llm_router.py
\*
\* Bounded TLA+ model of concurrent micro-swarm burst workers sharing per-replica
\* semaphore slots, sticky primary/failover routing, atomic pre-flight USD budget
\* reservation/commit/refund, and emergency kill-switch pause.
\*
\* In _Fixed.cfg (AllowBuggyLeakOrOvershoot = FALSE):
\*   - Each worker atomically reserves WorstCost against (spentUsd + reservedUsd <= MaxBudget)
\*     and acquires a free replica semaphore slot before dispatching.
\*   - On completion (success OR failure OR kill-switch abort), the worker ALWAYS releases
\*     its replica semaphore slot and reconciles reservedUsd (committing ActualCost on
\*     commit or 0 on abort/failure).
\*   - Zero semaphore leaks and zero budget overshoot can ever occur.
\*
\* In _Buggy.cfg (AllowBuggyLeakOrOvershoot = TRUE):
\*   - Budget check inspects only spentUsd (ignoring in-flight reservedUsd), allowing
\*     concurrent workers to overshoot MaxBudget.
\*   - Failure path omits semaphore release, leaking replica slots permanently.
\*
\* Safety invariants enforced:
\*   1. InvTypeOK
\*   2. InvSemaphoreBounded
\*   3. InvNoSemaphoreLeakWhenIdle
\*   4. InvBudgetNeverOvershoots
\*   5. InvExactSlotAccounting
\*   6. InvExactReserveAccounting
\*
\* Liveness property (under weak fairness WF):
\*   - PropEventuallyDrained

EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    Workers,                    \* Finite set of concurrent burst items, e.g. {"w1", "w2", "w3"}
    Replicas,                   \* Finite set of replica ids, e.g. {"r1", "r2"}
    MaxSlots,                   \* Per-replica semaphore slot ceiling, e.g. 1
    MaxBudget,                  \* Burst USD budget ceiling (integer cents), e.g. 2
    WorstCost,                  \* Worst-case reserved cost per item (integer cents), e.g. 1
    AllowBuggyLeakOrOvershoot   \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

NoReplica == "NONE"

VARIABLES
    workerState,   \* [Workers -> {"idle", "reserved", "running", "done", "failed", "aborted", "denied"}]
    workerReplica, \* [Workers -> Replicas \cup {NoReplica}]
    semInUse,      \* [Replicas -> 0..(MaxSlots + Cardinality(Workers))]
    reservedUsd,   \* 0..(Cardinality(Workers) * WorstCost)
    spentUsd,      \* 0..(Cardinality(Workers) * WorstCost)
    killSwitch     \* BOOLEAN: emergency pause flag

vars == <<workerState, workerReplica, semInUse, reservedUsd, spentUsd, killSwitch>>

Init ==
    /\ workerState = [w \in Workers |-> "idle"]
    /\ workerReplica = [w \in Workers |-> NoReplica]
    /\ semInUse = [r \in Replicas |-> 0]
    /\ reservedUsd = 0
    /\ spentUsd = 0
    /\ killSwitch = FALSE

\* ---------------------------------------------------------------------------
\* Emergency Kill Switch
\* ---------------------------------------------------------------------------

TripKillSwitch ==
    /\ ~killSwitch
    /\ killSwitch' = TRUE
    /\ UNCHANGED <<workerState, workerReplica, semInUse, reservedUsd, spentUsd>>

\* ---------------------------------------------------------------------------
\* Fixed Protocol: Atomic Reservation + Guaranteed Release & Reconcile
\* ---------------------------------------------------------------------------

ReserveBudgetFixed(w) ==
    /\ ~AllowBuggyLeakOrOvershoot
    /\ ~killSwitch
    /\ workerState[w] = "idle"
    /\ IF spentUsd + reservedUsd + WorstCost <= MaxBudget THEN
           /\ reservedUsd' = reservedUsd + WorstCost
           /\ workerState' = [workerState EXCEPT ![w] = "reserved"]
       ELSE
           /\ workerState' = [workerState EXCEPT ![w] = "denied"]
           /\ UNCHANGED reservedUsd
    /\ UNCHANGED <<workerReplica, semInUse, spentUsd, killSwitch>>

AcquireSlotAndDispatchFixed(w, r) ==
    /\ ~AllowBuggyLeakOrOvershoot
    /\ workerState[w] = "reserved"
    /\ IF killSwitch THEN
           /\ workerState' = [workerState EXCEPT ![w] = "aborted"]
           /\ reservedUsd' = reservedUsd - WorstCost
           /\ UNCHANGED <<workerReplica, semInUse, spentUsd, killSwitch>>
       ELSE
           /\ semInUse[r] < MaxSlots
           /\ semInUse' = [semInUse EXCEPT ![r] = @ + 1]
           /\ workerReplica' = [workerReplica EXCEPT ![w] = r]
           /\ workerState' = [workerState EXCEPT ![w] = "running"]
           /\ UNCHANGED <<reservedUsd, spentUsd, killSwitch>>

CompleteSuccessFixed(w) ==
    /\ ~AllowBuggyLeakOrOvershoot
    /\ workerState[w] = "running"
    /\ LET r == workerReplica[w] IN
       /\ semInUse' = [semInUse EXCEPT ![r] = @ - 1]
       /\ workerReplica' = [workerReplica EXCEPT ![w] = NoReplica]
       /\ workerState' = [workerState EXCEPT ![w] = "done"]
       /\ reservedUsd' = reservedUsd - WorstCost
       /\ spentUsd' = spentUsd + WorstCost
       /\ UNCHANGED killSwitch

CompleteFailureOrAbortFixed(w) ==
    /\ ~AllowBuggyLeakOrOvershoot
    /\ workerState[w] = "running"
    /\ LET r == workerReplica[w] IN
       /\ semInUse' = [semInUse EXCEPT ![r] = @ - 1]
       /\ workerReplica' = [workerReplica EXCEPT ![w] = NoReplica]
       /\ workerState' = [workerState EXCEPT ![w] = IF killSwitch THEN "aborted" ELSE "failed"]
       /\ reservedUsd' = reservedUsd - WorstCost
       /\ UNCHANGED <<spentUsd, killSwitch>>

\* ---------------------------------------------------------------------------
\* Buggy Protocol: Ignores reservedUsd & Leaks Semaphore on Failure
\* ---------------------------------------------------------------------------

ReserveBudgetBuggy(w) ==
    /\ AllowBuggyLeakOrOvershoot
    /\ ~killSwitch
    /\ workerState[w] = "idle"
    /\ IF spentUsd + WorstCost <= MaxBudget THEN
           /\ workerState' = [workerState EXCEPT ![w] = "reserved"]
       ELSE
           /\ workerState' = [workerState EXCEPT ![w] = "denied"]
    /\ UNCHANGED <<workerReplica, semInUse, reservedUsd, spentUsd, killSwitch>>

AcquireSlotAndDispatchBuggy(w, r) ==
    /\ AllowBuggyLeakOrOvershoot
    /\ workerState[w] = "reserved"
    /\ ~killSwitch
    /\ semInUse[r] < MaxSlots
    /\ semInUse' = [semInUse EXCEPT ![r] = @ + 1]
    /\ workerReplica' = [workerReplica EXCEPT ![w] = r]
    /\ workerState' = [workerState EXCEPT ![w] = "running"]
    /\ UNCHANGED <<reservedUsd, spentUsd, killSwitch>>

CompleteSuccessBuggy(w) ==
    /\ AllowBuggyLeakOrOvershoot
    /\ workerState[w] = "running"
    /\ LET r == workerReplica[w] IN
       /\ semInUse' = [semInUse EXCEPT ![r] = @ - 1]
       /\ workerReplica' = [workerReplica EXCEPT ![w] = NoReplica]
       /\ workerState' = [workerState EXCEPT ![w] = "done"]
       /\ spentUsd' = spentUsd + WorstCost
       /\ UNCHANGED <<reservedUsd, killSwitch>>

CompleteFailureLeakBuggy(w) ==
    /\ AllowBuggyLeakOrOvershoot
    /\ workerState[w] = "running"
    /\ workerReplica' = [workerReplica EXCEPT ![w] = NoReplica]
    /\ workerState' = [workerState EXCEPT ![w] = "failed"]
    \* BUG: semInUse[r] is NOT decremented on failure path!
    /\ UNCHANGED <<semInUse, reservedUsd, spentUsd, killSwitch>>

AllDrained ==
    /\ \A w \in Workers :
        workerState[w] \in {"done", "failed", "aborted", "denied"}
        \/ (killSwitch /\ workerState[w] = "idle")
    /\ UNCHANGED vars

Next ==
    \/ AllDrained
    \/ TripKillSwitch
    \/ (\E w \in Workers :
            ReserveBudgetFixed(w)
         \/ CompleteSuccessFixed(w)
         \/ CompleteFailureOrAbortFixed(w)
         \/ ReserveBudgetBuggy(w)
         \/ CompleteSuccessBuggy(w)
         \/ CompleteFailureLeakBuggy(w)
         \/ (\E r \in Replicas :
                AcquireSlotAndDispatchFixed(w, r)
             \/ AcquireSlotAndDispatchBuggy(w, r)))

Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

\* ---------------------------------------------------------------------------
\* Invariants & Liveness
\* ---------------------------------------------------------------------------

InvTypeOK ==
    /\ \A w \in Workers :
        workerState[w] \in {"idle", "reserved", "running", "done", "failed", "aborted", "denied"}
    /\ \A w \in Workers :
        workerReplica[w] \in Replicas \cup {NoReplica}
    /\ \A r \in Replicas :
        semInUse[r] \in 0..(MaxSlots + Cardinality(Workers))
    /\ reservedUsd \in 0..(Cardinality(Workers) * WorstCost)
    /\ spentUsd \in 0..(Cardinality(Workers) * WorstCost)
    /\ killSwitch \in BOOLEAN

InvSemaphoreBounded ==
    \A r \in Replicas : semInUse[r] <= MaxSlots

InvNoSemaphoreLeakWhenIdle ==
    (\A w \in Workers : workerState[w] # "running") =>
        (\A r \in Replicas : semInUse[r] = 0)

InvBudgetNeverOvershoots ==
    spentUsd + reservedUsd <= MaxBudget

InvExactSlotAccounting ==
    \A r \in Replicas :
        semInUse[r] = Cardinality({w \in Workers : workerState[w] = "running" /\ workerReplica[w] = r})

InvExactReserveAccounting ==
    reservedUsd = Cardinality({w \in Workers : workerState[w] \in {"reserved", "running"}}) * WorstCost

PropEventuallyDrained ==
    <>(\A w \in Workers : workerState[w] \in {"done", "failed", "aborted", "denied"} \/ (killSwitch /\ workerState[w] = "idle"))

====
