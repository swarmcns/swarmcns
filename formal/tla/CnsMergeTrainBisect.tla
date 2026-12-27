---- MODULE CnsMergeTrainBisect ----
\* Models: framework/cns_merge_train.py, framework/cns_hyperscale_gates.py
\*
\* Bounded TLA+ model of speculative merge-train batching with automatic bisection
\* and singleton eviction so poisoned branches never land on the protected head while
\* every conflict-free, CI-green branch eventually lands.
\*
\* Safety invariants enforced:
\*   1. InvNoBadCommitMerged
\*   2. InvAtomicHeadMonotonicity
\*
\* Liveness property (under weak fairness WF):
\*   - InvProgressEventuallyLandsGood

EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    Branches,         \* Finite set of candidate branches, e.g. {"g1", "g2", "b1"}
    BadBranches,      \* Subset of poisoned/CI-failing branches, e.g. {"b1"}
    AllowBuggyMerge   \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

VARIABLES
    pending,          \* SUBSET Branches: queued awaiting train batch
    activeBatch,      \* SUBSET Branches: batch currently under CI verification
    merged,           \* SUBSET Branches: branches atomically landed on main
    evicted,          \* SUBSET Branches: failing singleton branches evicted from train
    headVersion,      \* 0..Cardinality(Branches): monotonic landed commit count
    prevHeadVersion,  \* 0..Cardinality(Branches): previous headVersion
    badCommitMerged,  \* BOOLEAN: TRUE if a poisoned branch landed on main
    nonMonotonicHead  \* BOOLEAN: TRUE if headVersion ever regressed

vars == <<
    pending, activeBatch, merged, evicted,
    headVersion, prevHeadVersion, badCommitMerged, nonMonotonicHead
>>

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ pending = Branches
    /\ activeBatch = {}
    /\ merged = {}
    /\ evicted = {}
    /\ headVersion = 0
    /\ prevHeadVersion = 0
    /\ badCommitMerged = FALSE
    /\ nonMonotonicHead = FALSE

\* ---------------------------------------------------------------------------
\* Helpers (deterministic sequence conversion for binary halving)
\* ---------------------------------------------------------------------------

RECURSIVE SetToSeq(_)
SetToSeq(S) ==
    IF S = {} THEN <<>>
    ELSE LET x == CHOOSE y \in S : TRUE
         IN <<x>> \o SetToSeq(S \ {x})

SeqToSet(sq) == {sq[i] : i \in 1..Len(sq)}

\* ---------------------------------------------------------------------------
\* Actions
\* ---------------------------------------------------------------------------

FormBatch ==
    /\ activeBatch = {}
    /\ pending # {}
    /\ activeBatch' = pending
    /\ pending' = {}
    /\ UNCHANGED <<merged, evicted, headVersion, prevHeadVersion, badCommitMerged, nonMonotonicHead>>

LandCleanBatch ==
    /\ activeBatch # {}
    /\ IF ~AllowBuggyMerge THEN
           /\ activeBatch \cap BadBranches = {}
           /\ merged' = merged \cup activeBatch
           /\ prevHeadVersion' = headVersion
           /\ headVersion' = headVersion + Cardinality(activeBatch)
           /\ activeBatch' = {}
           /\ UNCHANGED <<pending, evicted, badCommitMerged, nonMonotonicHead>>
       ELSE
           \* Buggy variant: lands batch without verifying CI/bad-branch guard
           /\ merged' = merged \cup activeBatch
           /\ badCommitMerged' = IF (activeBatch \cap BadBranches # {}) THEN TRUE ELSE badCommitMerged
           /\ prevHeadVersion' = headVersion
           /\ headVersion' = headVersion + Cardinality(activeBatch)
           /\ activeBatch' = {}
           /\ UNCHANGED <<pending, evicted, nonMonotonicHead>>

BisectFailingBatch ==
    /\ activeBatch # {}
    /\ activeBatch \cap BadBranches # {}
    /\ Cardinality(activeBatch) > 1
    /\ LET b == SetToSeq(activeBatch)
           mid == Len(b) \div 2
           left == SeqToSet(SubSeq(b, 1, mid))
           right == SeqToSet(SubSeq(b, mid + 1, Len(b)))
       IN /\ activeBatch' = left
          /\ pending' = pending \cup right
    /\ UNCHANGED <<merged, evicted, headVersion, prevHeadVersion, badCommitMerged, nonMonotonicHead>>

BuggyHeadRegression ==
    /\ AllowBuggyMerge
    /\ headVersion > 0
    /\ prevHeadVersion' = headVersion
    /\ headVersion' = headVersion - 1
    /\ nonMonotonicHead' = TRUE
    /\ UNCHANGED <<pending, activeBatch, merged, evicted, badCommitMerged>>

EvictFailingSingleton ==
    /\ Cardinality(activeBatch) = 1
    /\ activeBatch \cap BadBranches # {}
    /\ evicted' = evicted \cup activeBatch
    /\ activeBatch' = {}
    /\ UNCHANGED <<pending, merged, headVersion, prevHeadVersion, badCommitMerged, nonMonotonicHead>>

\* ---------------------------------------------------------------------------
\* Next-State Relation & Specification (with weak fairness WF)
\* ---------------------------------------------------------------------------

Next ==
    \/ FormBatch
    \/ LandCleanBatch
    \/ BisectFailingBatch
    \/ EvictFailingSingleton
    \/ BuggyHeadRegression

Fairness ==
    /\ WF_vars(FormBatch)
    /\ WF_vars(LandCleanBatch)
    /\ WF_vars(BisectFailingBatch)
    /\ WF_vars(EvictFailingSingleton)

Spec == Init /\ [][Next]_vars /\ Fairness

\* ---------------------------------------------------------------------------
\* Safety Invariants & Liveness
\* ---------------------------------------------------------------------------

TypeOK ==
    /\ pending \subseteq Branches
    /\ activeBatch \subseteq Branches
    /\ merged \subseteq Branches
    /\ evicted \subseteq Branches
    /\ headVersion \in 0..Cardinality(Branches)
    /\ prevHeadVersion \in 0..Cardinality(Branches)
    /\ badCommitMerged \in BOOLEAN
    /\ nonMonotonicHead \in BOOLEAN

InvNoBadCommitMerged ==
    /\ ~badCommitMerged
    /\ (merged \cap BadBranches = {})

InvAtomicHeadMonotonicity ==
    /\ ~nonMonotonicHead
    /\ headVersion >= prevHeadVersion
    /\ headVersion = Cardinality(merged)

InvProgressEventuallyLandsGood ==
    \A b \in (Branches \ BadBranches) : <>(b \in merged)

====
