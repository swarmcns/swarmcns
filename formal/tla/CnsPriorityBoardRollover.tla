---- MODULE CnsPriorityBoardRollover ----
\* Models: framework/cns_board.py, framework/cns_board_digest.py, framework/cns_hyperscale_gates.py
\*
\* Bounded TLA+ model of priority-aware board rollover, per-sender unacked critical
\* quotas, quarantine overflow routing, causal digest sequence monotonicity, and
\* weak-fairness acknowledgment liveness.
\*
\* Safety invariants enforced:
\*   1. InvNoUnackedCriticalEviction
\*   2. InvDigestCausalMonotonicity
\*   3. InvQuotaBoundedQuarantine
\*
\* Inductive invariant:
\*   - IndInv (satisfies Init => IndInv, IndInv /\ Next => IndInv', IndInv => Safety)
\*
\* Liveness property (under weak fairness WF):
\*   - LivenessCriticalAcked: []<>(ownerCriticalAcked)

EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    Agents,           \* Finite set of non-owner worker agents, e.g. {"a1", "a2", "a3"}
    MaxQuota,         \* Bounded per-agent unacked critical quota, e.g. 1
    MaxChannelCap,    \* Bounded active ephemeral channel capacity, e.g. 2
    MaxDigestSeq,     \* Bounded causal digest sequence ceiling, e.g. 3
    AllowBuggyEvict   \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

VARIABLES
    ownerCriticalPosted,    \* BOOLEAN: owner critical directive has been posted
    ownerCriticalPinned,    \* BOOLEAN: owner critical directive is currently pinned
    ownerCriticalAcked,     \* BOOLEAN: owner critical directive has been acknowledged
    evictedUnackedCritical, \* BOOLEAN: TRUE if an unacked critical directive was evicted
    agentCriticalCount,     \* [Agents -> 0..MaxQuota]: pinned unacked criticals per agent
    quarantineCount,        \* [Agents -> 0..MaxQuota]: overflow items in quarantine per agent
    channelCount,           \* 0..MaxChannelCap: active non-pinned ephemeral messages
    digestSeq,              \* 0..MaxDigestSeq: current causal digest sequence number
    prevDigestSeq,          \* 0..MaxDigestSeq: previous digest sequence number
    digestRegression        \* BOOLEAN: TRUE if digestSeq ever decreased

vars == <<
    ownerCriticalPosted, ownerCriticalPinned, ownerCriticalAcked,
    evictedUnackedCritical, agentCriticalCount, quarantineCount,
    channelCount, digestSeq, prevDigestSeq, digestRegression
>>

Sym == Permutations(Agents)

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ ownerCriticalPosted = FALSE
    /\ ownerCriticalPinned = FALSE
    /\ ownerCriticalAcked = FALSE
    /\ evictedUnackedCritical = FALSE
    /\ agentCriticalCount = [a \in Agents |-> 0]
    /\ quarantineCount = [a \in Agents |-> 0]
    /\ channelCount = 0
    /\ digestSeq = 0
    /\ prevDigestSeq = 0
    /\ digestRegression = FALSE

\* ---------------------------------------------------------------------------
\* Actions
\* ---------------------------------------------------------------------------

PostOwnerCritical ==
    /\ ~ownerCriticalPosted
    /\ ownerCriticalPosted' = TRUE
    /\ ownerCriticalPinned' = TRUE
    /\ UNCHANGED <<
        ownerCriticalAcked, evictedUnackedCritical, agentCriticalCount,
        quarantineCount, channelCount, digestSeq, prevDigestSeq, digestRegression
       >>

AckOwnerCritical ==
    /\ ownerCriticalPosted
    /\ ownerCriticalPinned
    /\ ~ownerCriticalAcked
    /\ ownerCriticalAcked' = TRUE
    /\ UNCHANGED <<
        ownerCriticalPosted, ownerCriticalPinned, evictedUnackedCritical,
        agentCriticalCount, quarantineCount, channelCount,
        digestSeq, prevDigestSeq, digestRegression
       >>

AgentPostCritical(a) ==
    /\ a \in Agents
    /\ IF agentCriticalCount[a] < MaxQuota THEN
           /\ agentCriticalCount' = [agentCriticalCount EXCEPT ![a] = @ + 1]
           /\ UNCHANGED quarantineCount
       ELSE IF quarantineCount[a] < MaxQuota THEN
           \* Non-leader excess routes to bounded quarantine_overflow (never silent drop)
           /\ quarantineCount' = [quarantineCount EXCEPT ![a] = @ + 1]
           /\ UNCHANGED agentCriticalCount
       ELSE
           \* Backpressure rejects once bounded quarantine ceiling is reached
           /\ UNCHANGED <<agentCriticalCount, quarantineCount>>
    /\ UNCHANGED <<
        ownerCriticalPosted, ownerCriticalPinned, ownerCriticalAcked,
        evictedUnackedCritical, channelCount, digestSeq, prevDigestSeq, digestRegression
       >>

PostEphemeral ==
    /\ channelCount < MaxChannelCap
    /\ channelCount' = channelCount + 1
    /\ UNCHANGED <<
        ownerCriticalPosted, ownerCriticalPinned, ownerCriticalAcked,
        evictedUnackedCritical, agentCriticalCount, quarantineCount,
        digestSeq, prevDigestSeq, digestRegression
       >>

RolloverEvict ==
    /\ channelCount = MaxChannelCap
    /\ IF ~AllowBuggyEvict THEN
           \* Fixed protocol: evict only ephemeral chatter; never evict unacked owner critical
           /\ channelCount' = channelCount - 1
           /\ UNCHANGED <<
               ownerCriticalPosted, ownerCriticalPinned, ownerCriticalAcked,
               evictedUnackedCritical, agentCriticalCount, quarantineCount,
               digestSeq, prevDigestSeq, digestRegression
              >>
       ELSE IF ownerCriticalPinned /\ ~ownerCriticalAcked THEN
           \* Buggy variant: evicts an unacked critical directive during channel rollover
           /\ ownerCriticalPinned' = FALSE
           /\ evictedUnackedCritical' = TRUE
           /\ UNCHANGED <<
               ownerCriticalPosted, ownerCriticalAcked, agentCriticalCount,
               quarantineCount, channelCount, digestSeq, prevDigestSeq, digestRegression
              >>
       ELSE
           /\ channelCount' = channelCount - 1
           /\ UNCHANGED <<
               ownerCriticalPosted, ownerCriticalPinned, ownerCriticalAcked,
               evictedUnackedCritical, agentCriticalCount, quarantineCount,
               digestSeq, prevDigestSeq, digestRegression
              >>

AdvanceDigest ==
    /\ IF ~AllowBuggyEvict THEN
           /\ digestSeq < MaxDigestSeq
           /\ prevDigestSeq' = digestSeq
           /\ digestSeq' = digestSeq + 1
           /\ UNCHANGED digestRegression
       ELSE
           \/ /\ digestSeq < MaxDigestSeq
              /\ prevDigestSeq' = digestSeq
              /\ digestSeq' = digestSeq + 1
              /\ UNCHANGED digestRegression
           \/ \* Buggy variant: causal digest sequence regression
              /\ digestSeq > 0
              /\ prevDigestSeq' = digestSeq
              /\ digestSeq' = digestSeq - 1
              /\ digestRegression' = TRUE
    /\ UNCHANGED <<
        ownerCriticalPosted, ownerCriticalPinned, ownerCriticalAcked,
        evictedUnackedCritical, agentCriticalCount, quarantineCount,
        channelCount
       >>

\* ---------------------------------------------------------------------------
\* Next-State Relation & Specification (with weak fairness WF)
\* ---------------------------------------------------------------------------

Next ==
    \/ PostOwnerCritical
    \/ AckOwnerCritical
    \/ (\E a \in Agents : AgentPostCritical(a))
    \/ PostEphemeral
    \/ RolloverEvict
    \/ AdvanceDigest

Fairness ==
    /\ WF_vars(PostOwnerCritical)
    /\ WF_vars(AckOwnerCritical)

Spec == Init /\ [][Next]_vars /\ Fairness

\* ---------------------------------------------------------------------------
\* Type Invariant, Safety Invariants, Liveness & Inductive Invariant
\* ---------------------------------------------------------------------------

TypeOK ==
    /\ ownerCriticalPosted \in BOOLEAN
    /\ ownerCriticalPinned \in BOOLEAN
    /\ ownerCriticalAcked \in BOOLEAN
    /\ evictedUnackedCritical \in BOOLEAN
    /\ agentCriticalCount \in [Agents -> 0..MaxQuota]
    /\ quarantineCount \in [Agents -> 0..MaxQuota]
    /\ channelCount \in 0..MaxChannelCap
    /\ digestSeq \in 0..MaxDigestSeq
    /\ prevDigestSeq \in 0..MaxDigestSeq
    /\ digestRegression \in BOOLEAN

InvNoUnackedCriticalEviction ==
    /\ ~evictedUnackedCritical
    /\ ((ownerCriticalPosted /\ ~ownerCriticalAcked) => ownerCriticalPinned)

InvDigestCausalMonotonicity ==
    /\ ~digestRegression
    /\ digestSeq >= prevDigestSeq

InvQuotaBoundedQuarantine ==
    \A a \in Agents :
        /\ agentCriticalCount[a] <= MaxQuota
        /\ quarantineCount[a] <= MaxQuota

Safety ==
    /\ InvNoUnackedCriticalEviction
    /\ InvDigestCausalMonotonicity
    /\ InvQuotaBoundedQuarantine

\* Explicit inductive invariant (Init => IndInv, IndInv /\ Next => IndInv', IndInv => Safety)
IndInv ==
    /\ TypeOK
    /\ Safety
    /\ (ownerCriticalAcked => ownerCriticalPosted)
    /\ (ownerCriticalAcked => ownerCriticalPinned)
    /\ (ownerCriticalPinned => ownerCriticalPosted)

IndSpec == IndInv /\ [][Next]_vars

LivenessCriticalAcked == []<>(ownerCriticalAcked)

====
