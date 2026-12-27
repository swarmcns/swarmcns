---- MODULE CnsShardedCounterCoalesce ----
\* Models: framework/cns_hub.py, framework/cns_hyperscale_gates.py
\*
\* Bounded TLA+ model of Hub sharded counter coalescing under duplicate queue
\* retries and transient batch failures. Models atomic shard-to-parent rollup
\* (delta = delta - observed) and enforces idempotent batch deduplication plus
\* exact delta conservation across parent totals, shards, and in-flight deltas.
\*
\* Note: Shards = {1, 2, 3, 4} in TLC configs is a bounded model proxy for the
\* production N=16 D1 counter_shards ring.
\*
\* Safety & Conservation invariants enforced:
\*   1. InvIdempotentBatchDedup
\*   2. InvEventualExactConservation
\*
\* Liveness property (under weak fairness WF):
\*   - PropEventuallyDrained

EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    DeltaIds,           \* Finite set of unique ledger delta identifiers, e.g. {"d1", "d2"}
    Shards,             \* Finite set of shard indices, e.g. {1, 2, 3, 4}
    AllowBuggyDupDelta  \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

VARIABLES
    issued,              \* SUBSET DeltaIds: deltas committed to authoritative ledger
    deltaShard,          \* [DeltaIds -> Shards]: deterministic shard mapping per delta
    queueCount,          \* [DeltaIds -> 0..2]: in-flight queue delivery multiplicity
    retried,             \* SUBSET DeltaIds: deltas that already received a duplicate retry
    appliedIds,          \* SUBSET DeltaIds: idempotency dedup set
    shardSum,            \* [Shards -> 0..(Cardinality(DeltaIds) * 2)]: unrolled shard deltas
    parentTotal,         \* 0..(Cardinality(DeltaIds) * 2): rolled-up parent counter total
    transientFailsLeft,  \* 0..1: bounded transient DB.batch failure budget
    dupDeltaApplied      \* BOOLEAN: TRUE if a delta was applied more than once

vars == <<
    issued, deltaShard, queueCount, retried, appliedIds,
    shardSum, parentTotal, transientFailsLeft, dupDeltaApplied
>>

\* ---------------------------------------------------------------------------
\* Helpers
\* ---------------------------------------------------------------------------

RECURSIVE SumOver(_, _)
SumOver(f, S) ==
    IF S = {} THEN 0
    ELSE LET x == CHOOSE y \in S : TRUE
         IN f[x] + SumOver(f, S \ {x})

TotalShardSum == SumOver(shardSum, Shards)

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ issued = {}
    /\ deltaShard \in [DeltaIds -> Shards]
    /\ queueCount = [d \in DeltaIds |-> 0]
    /\ retried = {}
    /\ appliedIds = {}
    /\ shardSum = [s \in Shards |-> 0]
    /\ parentTotal = 0
    /\ transientFailsLeft = 1
    /\ dupDeltaApplied = FALSE

\* ---------------------------------------------------------------------------
\* Actions
\* ---------------------------------------------------------------------------

IssueDelta(d) ==
    /\ d \in DeltaIds
    /\ d \notin issued
    /\ issued' = issued \cup {d}
    /\ queueCount' = [queueCount EXCEPT ![d] = 1]
    /\ UNCHANGED <<deltaShard, retried, appliedIds, shardSum, parentTotal, transientFailsLeft, dupDeltaApplied>>

RetryDuplicate(d) ==
    /\ d \in issued
    /\ d \notin retried
    /\ queueCount[d] = 1
    /\ retried' = retried \cup {d}
    /\ queueCount' = [queueCount EXCEPT ![d] = 2]
    /\ UNCHANGED <<issued, deltaShard, appliedIds, shardSum, parentTotal, transientFailsLeft, dupDeltaApplied>>

TransientBatchFailure(d) ==
    /\ d \in issued
    /\ queueCount[d] > 0
    /\ transientFailsLeft > 0
    /\ transientFailsLeft' = transientFailsLeft - 1
    /\ UNCHANGED <<issued, deltaShard, queueCount, retried, appliedIds, shardSum, parentTotal, dupDeltaApplied>>

CoalesceApply(d) ==
    /\ d \in issued
    /\ queueCount[d] > 0
    /\ queueCount' = [queueCount EXCEPT ![d] = @ - 1]
    /\ IF ~AllowBuggyDupDelta THEN
           IF d \in appliedIds THEN
               \* Idempotent dedup: duplicate queue retry is absorbed with zero double-count
               /\ UNCHANGED <<issued, deltaShard, retried, appliedIds, shardSum, parentTotal, transientFailsLeft, dupDeltaApplied>>
           ELSE
               /\ appliedIds' = appliedIds \cup {d}
               /\ shardSum' = [shardSum EXCEPT ![deltaShard[d]] = @ + 1]
               /\ UNCHANGED <<issued, deltaShard, retried, parentTotal, transientFailsLeft, dupDeltaApplied>>
       ELSE
           \* Buggy variant: omits idempotency dedup check on retry delivery
           /\ dupDeltaApplied' = IF d \in appliedIds THEN TRUE ELSE dupDeltaApplied
           /\ appliedIds' = appliedIds \cup {d}
           /\ shardSum' = [shardSum EXCEPT ![deltaShard[d]] = @ + 1]
           /\ UNCHANGED <<issued, deltaShard, retried, parentTotal, transientFailsLeft>>

RollupShard(s) ==
    \* Atomic shard-to-parent rollup: delta = delta - observed (conserves sum).
    /\ s \in Shards
    /\ shardSum[s] > 0
    /\ LET observed == shardSum[s]
       IN /\ shardSum' = [shardSum EXCEPT ![s] = @ - observed]
          /\ parentTotal' = parentTotal + observed
    /\ UNCHANGED <<issued, deltaShard, queueCount, retried, appliedIds, transientFailsLeft, dupDeltaApplied>>

\* ---------------------------------------------------------------------------
\* Next-State Relation & Specification (with weak fairness WF)
\* ---------------------------------------------------------------------------

Next ==
    \/ (\E d \in DeltaIds : IssueDelta(d))
    \/ (\E d \in DeltaIds : RetryDuplicate(d))
    \/ (\E d \in DeltaIds : TransientBatchFailure(d))
    \/ (\E d \in DeltaIds : CoalesceApply(d))
    \/ (\E s \in Shards : RollupShard(s))

Fairness ==
    /\ \A d \in DeltaIds : WF_vars(IssueDelta(d))
    /\ \A d \in DeltaIds : WF_vars(CoalesceApply(d))
    /\ \A s \in Shards : WF_vars(RollupShard(s))

Spec == Init /\ [][Next]_vars /\ Fairness

\* ---------------------------------------------------------------------------
\* Safety, Exact Conservation & Liveness
\* ---------------------------------------------------------------------------

TypeOK ==
    /\ issued \subseteq DeltaIds
    /\ deltaShard \in [DeltaIds -> Shards]
    /\ queueCount \in [DeltaIds -> 0..2]
    /\ retried \subseteq DeltaIds
    /\ appliedIds \subseteq issued
    /\ shardSum \in [Shards -> 0..(Cardinality(DeltaIds) * 2)]
    /\ parentTotal \in 0..(Cardinality(DeltaIds) * 2)
    /\ transientFailsLeft \in 0..1
    /\ dupDeltaApplied \in BOOLEAN

InvIdempotentBatchDedup ==
    /\ ~dupDeltaApplied
    /\ (parentTotal + TotalShardSum) = Cardinality(appliedIds)

InvEventualExactConservation ==
    (parentTotal + TotalShardSum + Cardinality(issued \ appliedIds)) = Cardinality(issued)

PropEventuallyDrained ==
    <>((\A d \in DeltaIds : d \in appliedIds /\ queueCount[d] = 0) /\ TotalShardSum = 0)

====
