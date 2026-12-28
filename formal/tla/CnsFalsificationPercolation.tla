---- MODULE CnsFalsificationPercolation ----
\* Models: framework/cns_frontier.py, framework/cns_cortex.py
\*
\* Bounded TLA+ model (#20) of SwarmCNS Cross-Pod Epistemic AND-OR Falsification
\* Percolation & Zero-Back-Edge PRIV-06 Scope Isolation:
\*   1. Multi-pod out-of-order Cortex delta sync across Scopes = {"public", "local_private"}
\*      where "public" deltas sync via carrier refs while "local_private" subscriptions
\*      and refutations stay strictly inside pod-local private storage (Zero-Back-Edge).
\*   2. 4-tier epistemic rank gating:
\*      - Rank 0/1 (claim / agreement) marks CONTESTED in Query only (0 lease cancels).
\*      - Rank 2 (roundtrip) enters SUSPECT_HOLD dwell and trips premise_oscillation_quarantine
\*        after > 2 flips without cancelling leases while unconfirmed/quarantined.
\*      - Rank 3 (kernel receipt) percolates FALSIFIED across AND-edges, bumps monotonic
\*        invalidationEpoch, and cancels dependent AND-node leases, while OR-nodes with a
\*        viable sibling absorb percolation (0 upward cascade, 0 OR-parent lease cancel).
\*   3. Reverse scope attempts (local_private -> public) spawn a local Clean-Room Public
\*      Reproducer Probe inside local_private with 0 bits leaked to public.
\*
\* Safety invariants enforced:
\*   - InvPriv06ZeroLeakage
\*   - InvNoUnverifiedLeaseCancel
\*   - InvMonotonicInvalidationEpoch
\*
\* Inductive invariant:
\*   - IndInv (under IndSpec == IndInv /\ [][Next]_vars)
\*
\* Liveness property (under weak fairness WF):
\*   - LivenessPercolationTerminates: []<>(percolationQueue = <<>>)

EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    MaxEpoch,              \* Bounded invalidation epoch ceiling, e.g. 2
    MaxFlips,              \* Bounded oscillation flip ceiling, e.g. 3
    AllowBuggyPercolation  \* FALSE in _Fixed.cfg / _IndInv.cfg, TRUE in _Buggy.cfg

Scopes == {"public", "local_private"}
NodeStates == {"ACTIVE", "CONTESTED", "SUSPECT_HOLD", "QUARANTINED", "ABSORBED_OR", "FALSIFIED"}
QueueTokens == {"PUB_KERNEL", "PRIV_REVERSE"}
ValidQueues == {
    <<>>,
    <<"PUB_KERNEL">>,
    <<"PRIV_REVERSE">>,
    <<"PUB_KERNEL", "PRIV_REVERSE">>,
    <<"PRIV_REVERSE", "PUB_KERNEL">>
}

VARIABLES
    pubPremState,            \* Element of NodeStates: public root premise on Pod1/Pod2
    pubAndLeaseCancelled,    \* BOOLEAN: active lease on public AND-consumer cancelled
    pubOrParentState,        \* Element of {"ACTIVE", "ABSORBED_OR", "FALSIFIED"}
    orSiblingViable,         \* BOOLEAN: public OR-node has a viable sibling branch
    privConsumerState,       \* Element of {"ACTIVE", "FALSIFIED"}: private importer of pubPrem
    pubSeenPrivSubCount,     \* 0..1: public-visible count of local_private subscribers (must stay 0)
    pubTaintedByPrivate,     \* BOOLEAN: whether a local_private refutation mutated public state
    cleanRoomProbeQueued,    \* BOOLEAN: Clean-Room Public Probe queued inside local_private
    highestVerifiedPubRank,  \* Element of {0, 1, 2, 3}: highest verified refuter rank on pubPrem
    flipCount,               \* 0..MaxFlips: roundtrip oscillation counter
    invalidationEpoch,       \* 0..MaxEpoch: monotonic invalidation epoch
    epochRegression,         \* BOOLEAN: Sticky witness if invalidationEpoch ever regresses
    remoteKernelSynced,      \* BOOLEAN: Out-of-order cross-pod kernel delta synced to Pod2
    percolationQueue         \* Bounded sequence in ValidQueues

vars == <<
    pubPremState, pubAndLeaseCancelled, pubOrParentState, orSiblingViable,
    privConsumerState, pubSeenPrivSubCount, pubTaintedByPrivate,
    cleanRoomProbeQueued, highestVerifiedPubRank, flipCount,
    invalidationEpoch, epochRegression, remoteKernelSynced, percolationQueue
>>

TokenInQueue(tok, q) ==
    \E i \in 1..Len(q) : q[i] = tok

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ pubPremState = "ACTIVE"
    /\ pubAndLeaseCancelled = FALSE
    /\ pubOrParentState = "ACTIVE"
    /\ orSiblingViable = TRUE
    /\ privConsumerState = "ACTIVE"
    /\ pubSeenPrivSubCount = 0
    /\ pubTaintedByPrivate = FALSE
    /\ cleanRoomProbeQueued = FALSE
    /\ highestVerifiedPubRank = 0
    /\ flipCount = 0
    /\ invalidationEpoch = 0
    /\ epochRegression = FALSE
    /\ remoteKernelSynced = FALSE
    /\ percolationQueue = <<>>

\* ---------------------------------------------------------------------------
\* Actions: 4-Tier Epistemic Refutations, Out-of-Order Sync & AND-OR Percolation
\* ---------------------------------------------------------------------------

\* Rank 0/1 claim or agreement refutation: marks CONTESTED in Query only, 0 lease cancels.
EmitUnverifiedClaimRefutation ==
    /\ pubPremState = "ACTIVE"
    /\ highestVerifiedPubRank < 2
    /\ pubPremState' = "CONTESTED"
    /\ highestVerifiedPubRank' = 1
    /\ UNCHANGED <<
        pubAndLeaseCancelled, pubOrParentState, orSiblingViable,
        privConsumerState, pubSeenPrivSubCount, pubTaintedByPrivate,
        cleanRoomProbeQueued, flipCount, invalidationEpoch,
        epochRegression, remoteKernelSynced, percolationQueue
       >>

\* Rank 2 roundtrip refutation: enters SUSPECT_HOLD dwell or trips >2-flip quarantine fuse.
EmitRoundtripOscillationFlip ==
    /\ pubPremState \in {"ACTIVE", "CONTESTED", "SUSPECT_HOLD"}
    /\ flipCount < MaxFlips
    /\ flipCount' = flipCount + 1
    /\ highestVerifiedPubRank' = IF highestVerifiedPubRank < 2 THEN 2 ELSE highestVerifiedPubRank
    /\ pubPremState' = IF flipCount + 1 > 2 THEN "QUARANTINED" ELSE "SUSPECT_HOLD"
    /\ UNCHANGED <<
        pubAndLeaseCancelled, pubOrParentState, orSiblingViable,
        privConsumerState, pubSeenPrivSubCount, pubTaintedByPrivate,
        cleanRoomProbeQueued, invalidationEpoch, epochRegression,
        remoteKernelSynced, percolationQueue
       >>

\* Out-of-order cross-pod sync delivers a Rank 3 kernel counterexample receipt into percolationQueue.
EnqueueSyncedPublicKernelRefutation ==
    /\ ~remoteKernelSynced
    /\ ~TokenInQueue("PUB_KERNEL", percolationQueue)
    /\ Len(percolationQueue) < 2
    /\ pubPremState # "FALSIFIED"
    /\ remoteKernelSynced' = TRUE
    /\ highestVerifiedPubRank' = 3
    /\ percolationQueue' = Append(percolationQueue, "PUB_KERNEL")
    /\ UNCHANGED <<
        pubPremState, pubAndLeaseCancelled, pubOrParentState, orSiblingViable,
        privConsumerState, pubSeenPrivSubCount, pubTaintedByPrivate,
        cleanRoomProbeQueued, flipCount, invalidationEpoch, epochRegression
       >>

\* Local-private discovery refuting a public premise enqueues reverse-scope check (Zero-Back-Edge).
EnqueuePrivateReverseRefutation ==
    /\ ~cleanRoomProbeQueued
    /\ ~TokenInQueue("PRIV_REVERSE", percolationQueue)
    /\ Len(percolationQueue) < 2
    /\ percolationQueue' = Append(percolationQueue, "PRIV_REVERSE")
    /\ UNCHANGED <<
        pubPremState, pubAndLeaseCancelled, pubOrParentState, orSiblingViable,
        privConsumerState, pubSeenPrivSubCount, pubTaintedByPrivate,
        cleanRoomProbeQueued, highestVerifiedPubRank, flipCount,
        invalidationEpoch, epochRegression, remoteKernelSynced
       >>

\* Drain head of percolationQueue:
\*   - "PUB_KERNEL": falsifies pubPrem + AND consumer + local_private importer (ScopeLattice.leq("public","local_private")),
\*     absorbs at pubOrParent when orSiblingViable = TRUE, and bumps monotonic invalidationEpoch.
\*   - "PRIV_REVERSE": ScopeLattice.leq("local_private","public") = FALSE -> queues Clean-Room Public Probe
\*     inside local_private with ZERO mutations to public state or public subscriber counts.
DrainPercolationStep ==
    /\ Len(percolationQueue) > 0
    /\ LET head == Head(percolationQueue) IN
       /\ percolationQueue' = Tail(percolationQueue)
       /\ IF head = "PUB_KERNEL"
          THEN /\ highestVerifiedPubRank = 3
               /\ pubPremState' = "FALSIFIED"
               /\ pubAndLeaseCancelled' = TRUE
               /\ pubOrParentState' = IF orSiblingViable THEN "ABSORBED_OR" ELSE "FALSIFIED"
               /\ privConsumerState' = "FALSIFIED"
               /\ invalidationEpoch' = IF invalidationEpoch < MaxEpoch THEN invalidationEpoch + 1 ELSE invalidationEpoch
               /\ UNCHANGED <<
                    orSiblingViable, pubSeenPrivSubCount, pubTaintedByPrivate,
                    cleanRoomProbeQueued, highestVerifiedPubRank, flipCount,
                    epochRegression, remoteKernelSynced
                  >>
          ELSE /\ cleanRoomProbeQueued' = TRUE
               /\ UNCHANGED <<
                    pubPremState, pubAndLeaseCancelled, pubOrParentState, orSiblingViable,
                    privConsumerState, pubSeenPrivSubCount, pubTaintedByPrivate,
                    highestVerifiedPubRank, flipCount, invalidationEpoch,
                    epochRegression, remoteKernelSynced
                  >>

\* Terminal stuttering guard when queue is empty so TLC deadlock check is satisfied cleanly.
IdleTerminal ==
    /\ percolationQueue = <<>>
    /\ (remoteKernelSynced \/ pubPremState \in {"QUARANTINED", "FALSIFIED"})
    /\ cleanRoomProbeQueued
    /\ UNCHANGED vars

\* ---------------------------------------------------------------------------
\* Buggy Variants (Enabled ONLY when AllowBuggyPercolation = TRUE)
\* ---------------------------------------------------------------------------

BuggyReverseScopeLeak ==
    /\ AllowBuggyPercolation
    /\ pubTaintedByPrivate = FALSE
    /\ pubTaintedByPrivate' = TRUE
    /\ pubSeenPrivSubCount' = 1
    /\ UNCHANGED <<
        pubPremState, pubAndLeaseCancelled, pubOrParentState, orSiblingViable,
        privConsumerState, cleanRoomProbeQueued, highestVerifiedPubRank,
        flipCount, invalidationEpoch, epochRegression, remoteKernelSynced,
        percolationQueue
       >>

BuggyClaimCancelsLease ==
    /\ AllowBuggyPercolation
    /\ highestVerifiedPubRank <= 1
    /\ ~pubAndLeaseCancelled
    /\ pubAndLeaseCancelled' = TRUE
    /\ UNCHANGED <<
        pubPremState, pubOrParentState, orSiblingViable, privConsumerState,
        pubSeenPrivSubCount, pubTaintedByPrivate, cleanRoomProbeQueued,
        highestVerifiedPubRank, flipCount, invalidationEpoch, epochRegression,
        remoteKernelSynced, percolationQueue
       >>

BuggyEpochRegression ==
    /\ AllowBuggyPercolation
    /\ invalidationEpoch > 0
    /\ invalidationEpoch' = invalidationEpoch - 1
    /\ epochRegression' = TRUE
    /\ UNCHANGED <<
        pubPremState, pubAndLeaseCancelled, pubOrParentState, orSiblingViable,
        privConsumerState, pubSeenPrivSubCount, pubTaintedByPrivate,
        cleanRoomProbeQueued, highestVerifiedPubRank, flipCount,
        remoteKernelSynced, percolationQueue
       >>

Next ==
    \/ EmitUnverifiedClaimRefutation
    \/ EmitRoundtripOscillationFlip
    \/ EnqueueSyncedPublicKernelRefutation
    \/ EnqueuePrivateReverseRefutation
    \/ DrainPercolationStep
    \/ IdleTerminal
    \/ BuggyReverseScopeLeak
    \/ BuggyClaimCancelsLease
    \/ BuggyEpochRegression

\* ---------------------------------------------------------------------------
\* Safety, Inductive & Liveness Properties
\* ---------------------------------------------------------------------------

TypeOK ==
    /\ pubPremState \in NodeStates
    /\ pubAndLeaseCancelled \in BOOLEAN
    /\ pubOrParentState \in {"ACTIVE", "ABSORBED_OR", "FALSIFIED"}
    /\ orSiblingViable \in BOOLEAN
    /\ privConsumerState \in {"ACTIVE", "FALSIFIED"}
    /\ pubSeenPrivSubCount \in {0, 1}
    /\ pubTaintedByPrivate \in BOOLEAN
    /\ cleanRoomProbeQueued \in BOOLEAN
    /\ highestVerifiedPubRank \in {0, 1, 2, 3}
    /\ flipCount \in 0..MaxFlips
    /\ invalidationEpoch \in 0..MaxEpoch
    /\ epochRegression \in BOOLEAN
    /\ remoteKernelSynced \in BOOLEAN
    /\ percolationQueue \in ValidQueues

\* 1. Zero-Back-Edge PRIV-06 non-interference: 0 private subscriber bits or private refutations leak to public.
InvPriv06ZeroLeakage ==
    /\ pubTaintedByPrivate = FALSE
    /\ pubSeenPrivSubCount = 0

\* 2. Unverified claims/agreements (rank <= 1) never cancel leases, and viable OR-siblings absorb percolation.
InvNoUnverifiedLeaseCancel ==
    /\ (pubAndLeaseCancelled => highestVerifiedPubRank = 3)
    /\ (orSiblingViable => pubOrParentState # "FALSIFIED")

\* 3. Monotonic invalidation epoch (never regresses; > 0 iff public falsification committed).
InvMonotonicInvalidationEpoch ==
    /\ epochRegression = FALSE
    /\ (pubPremState = "FALSIFIED" => invalidationEpoch >= 1)

IndInv ==
    /\ TypeOK
    /\ InvPriv06ZeroLeakage
    /\ InvNoUnverifiedLeaseCancel
    /\ InvMonotonicInvalidationEpoch
    /\ orSiblingViable = TRUE
    /\ (TokenInQueue("PUB_KERNEL", percolationQueue) => (remoteKernelSynced /\ highestVerifiedPubRank = 3))
    /\ (pubPremState = "FALSIFIED" => (highestVerifiedPubRank = 3 /\ pubAndLeaseCancelled /\ invalidationEpoch >= 1))
    /\ (invalidationEpoch >= 1 => (pubPremState = "FALSIFIED" /\ highestVerifiedPubRank = 3))

Spec ==
    /\ Init
    /\ [][Next]_vars
    /\ WF_vars(DrainPercolationStep)

IndSpec ==
    /\ IndInv
    /\ [][Next]_vars

LivenessPercolationTerminates ==
    []<>(percolationQueue = <<>>)

====
