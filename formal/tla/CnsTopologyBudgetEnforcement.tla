---- MODULE CnsTopologyBudgetEnforcement ----
\* Models: framework/cns_topology.py, framework/cns_board.py
\*
\* Bounded TLA+ model of concurrent agent posts under board_lock enforcing
\* declarative per-role max_sends budgets and unconditional human_owner override.
\*
\* In _Fixed.cfg (AllowBuggyCheckThenSend = FALSE):
\*   Agents acquire board_lock, check sentCount[a] < MaxSends, append atomically,
\*   and release board_lock. Zero check-then-send TOCTOU races can ever occur.
\*
\* In _Buggy.cfg (AllowBuggyCheckThenSend = TRUE):
\*   Agents perform an unlocked check (sentCount[a] < MaxSends) before appending,
\*   allowing two concurrent requests from the same agent to pass the check when
\*   sentCount[a] = MaxSends - 1 and overshoot MaxSends.
\*
\* Safety invariants enforced:
\*   1. InvTypeOK
\*   2. InvMutualExclusion
\*   3. InvAgentBudgetNeverExceeded
\*   4. InvOwnerOverridePreserved
\*
\* Liveness property (under weak fairness WF):
\*   - PropEventuallyLockReleased

EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    Agents,                  \* Finite set of agent identifiers, e.g. {"a1", "a2"}
    Workers,                 \* Finite set of concurrent request slots per agent, e.g. {1, 2}
    MaxSends,                \* Per-agent send ceiling in current topology_epoch, e.g. 2
    AllowBuggyCheckThenSend  \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

NoHolder == <<"NONE", 0>>

VARIABLES
    lockHolder,        \* NoHolder or an <<agent, worker>> request holding board_lock
    reqState,          \* [Agents \X Workers -> {"idle", "checked", "holding", "done", "denied"}]
    sentCount,         \* [Agents -> 0..(MaxSends + Cardinality(Workers))]
    ownerSentCount     \* 0..2: bounded human_owner override directives (independent of MaxSends)

vars == <<lockHolder, reqState, sentCount, ownerSentCount>>

ReqIds == Agents \X Workers

Init ==
    /\ lockHolder = NoHolder
    /\ reqState = [r \in ReqIds |-> "idle"]
    /\ sentCount = [a \in Agents |-> 0]
    /\ ownerSentCount = 0

\* ---------------------------------------------------------------------------
\* Fixed Protocol: board_lock serializes check + append
\* ---------------------------------------------------------------------------

AcquireBoardLock(a, w) ==
    /\ ~AllowBuggyCheckThenSend
    /\ lockHolder = NoHolder
    /\ reqState[<<a, w>>] = "idle"
    /\ lockHolder' = <<a, w>>
    /\ reqState' = [reqState EXCEPT ![<<a, w>>] = "holding"]
    /\ UNCHANGED <<sentCount, ownerSentCount>>

CheckAndAppendLocked(a, w) ==
    /\ ~AllowBuggyCheckThenSend
    /\ lockHolder = <<a, w>>
    /\ reqState[<<a, w>>] = "holding"
    /\ IF sentCount[a] < MaxSends THEN
           /\ sentCount' = [sentCount EXCEPT ![a] = @ + 1]
           /\ reqState' = [reqState EXCEPT ![<<a, w>>] = "done"]
       ELSE
           /\ reqState' = [reqState EXCEPT ![<<a, w>>] = "denied"]
           /\ UNCHANGED sentCount
    /\ lockHolder' = NoHolder
    /\ UNCHANGED ownerSentCount

\* ---------------------------------------------------------------------------
\* Buggy Protocol: unlocked check followed by append (TOCTOU race)
\* ---------------------------------------------------------------------------

UnlockedCheckBudget(a, w) ==
    /\ AllowBuggyCheckThenSend
    /\ reqState[<<a, w>>] = "idle"
    /\ IF sentCount[a] < MaxSends THEN
           reqState' = [reqState EXCEPT ![<<a, w>>] = "checked"]
       ELSE
           reqState' = [reqState EXCEPT ![<<a, w>>] = "denied"]
    /\ UNCHANGED <<lockHolder, sentCount, ownerSentCount>>

UnlockedAppendAfterCheck(a, w) ==
    /\ AllowBuggyCheckThenSend
    /\ reqState[<<a, w>>] = "checked"
    /\ sentCount' = [sentCount EXCEPT ![a] = @ + 1]
    /\ reqState' = [reqState EXCEPT ![<<a, w>>] = "done"]
    /\ UNCHANGED <<lockHolder, ownerSentCount>>

\* ---------------------------------------------------------------------------
\* Human Owner Override: unconditionally bypasses agent MaxSends cap
\* ---------------------------------------------------------------------------

HumanOwnerOverride ==
    /\ lockHolder = NoHolder
    /\ ownerSentCount < 2
    /\ ownerSentCount' = ownerSentCount + 1
    /\ UNCHANGED <<lockHolder, reqState, sentCount>>

Done ==
    /\ lockHolder = NoHolder
    /\ \A r \in ReqIds : reqState[r] \in {"done", "denied"}
    /\ ownerSentCount = 2
    /\ UNCHANGED vars

Next ==
    \/ (\E a \in Agents, w \in Workers :
            AcquireBoardLock(a, w)
         \/ CheckAndAppendLocked(a, w)
         \/ UnlockedCheckBudget(a, w)
         \/ UnlockedAppendAfterCheck(a, w))
    \/ HumanOwnerOverride
    \/ Done

Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

\* ---------------------------------------------------------------------------
\* Invariants & Liveness
\* ---------------------------------------------------------------------------

InvTypeOK ==
    /\ (lockHolder = NoHolder \/ lockHolder \in ReqIds)
    /\ \A r \in ReqIds : reqState[r] \in {"idle", "checked", "holding", "done", "denied"}
    /\ \A a \in Agents : sentCount[a] \in 0..(MaxSends + Cardinality(Workers))
    /\ ownerSentCount \in 0..2

InvMutualExclusion ==
    Cardinality({r \in ReqIds : reqState[r] = "holding"}) <= 1

InvAgentBudgetNeverExceeded ==
    \A a \in Agents : sentCount[a] <= MaxSends

InvOwnerBudgetIndependent ==
    ownerSentCount <= 2

PropEventuallyLockReleased ==
    [](lockHolder # NoHolder => <>(lockHolder = NoHolder))

====
