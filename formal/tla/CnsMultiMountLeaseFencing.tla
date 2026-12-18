---- MODULE CnsMultiMountLeaseFencing ----
\* Models: framework/cns_storage_leases.py
\*
\* Bounded TLA+ model of SwarmCNS multi-mount mutex ordering, 2-phase
\* `claim_intent` with fenced TTL leases, bounded clock-skew expiry margin,
\* monotonic fencing tokens, and human-only lease revocation:
\*   1. Canonical lexicographic multi-mount lock acquisition (`M1 < M2` via
\*      `acquire_multi_mount_mutexes`); buggy mode permits out-of-order
\*      `M2 -> M1` acquisition causing cross-mount deadlock.
\*   2. Two-phase `claim_intent` (acquire fenced TTL lease -> fence-checked
\*      commit of `claim_epoch` -> compensating rollback on failure); buggy
\*      mode permits unfenced or un-rolled-back split-brain claims.
\*   3. Monotonic clock progression with bounded `MaxClockSkew` margin:
\*      fixed mode waits until `now > expiresAt + MaxClockSkew` before expiry
\*      or takeover; buggy mode permits early steal inside the skew window.
\*   4. Human-only revocation bumping `fencing_token = prev + 1` and setting
\*      `status = "revoked"`, invalidating all prior tokens.
\*
\* Safety invariants enforced:
\*   - InvNoCrossMountDeadlock
\*   - InvSingleActiveFencedWriter
\*   - InvNoSplitBrainClaimIntent
\*   - InvNoClockSkewEarlySteal

EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    Mounts,          \* Ordered mount IDs, e.g. {"M1", "M2"} (canonical: "M1" < "M2")
    Workers,         \* Concurrent workers, e.g. {"w1", "w2"}
    MaxEpoch,        \* Bounded claim_epoch and fencing_token ceiling, e.g. 3
    MaxClockSkew,    \* Bounded clock-skew safety margin in ticks, e.g. 1
    AllowBuggyRace   \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

\* Canonical total order for the two configured mounts ("M1" < "M2").
CanonicalFirst == "M1"
CanonicalSecond == "M2"
MaxClock == MaxEpoch + MaxClockSkew

VARIABLES
    \* --- Multi-mount mutex sweep state ---
    mountMutexHolder,         \* [Mounts -> Workers \cup {"NONE"}]
    wSweepPhase,              \* [Workers -> {"idle", "locked_first", "locked_both"}]
    wFirstMount,              \* [Workers -> Mounts \cup {"NONE"}]
    wWaitingFor,              \* [Workers -> Mounts \cup {"NONE"}]

    \* --- Single-authoritative-mount lease & 2-phase claim_intent state ---
    now,                      \* 0..MaxClock: monotonic logical clock
    leaseStatus,              \* {"none", "active", "expired", "released", "revoked"}
    leaseHolder,              \* Workers \cup {"NONE"}
    leaseToken,               \* 0..MaxEpoch: strictly monotonic fencing_token
    expiresAt,                \* 0..MaxClock: lease expiration timestamp
    claimEpoch,               \* 0..MaxEpoch: committed epic/card claim_epoch
    revokedTokens,            \* SUBSET (1..MaxEpoch): tokens invalidated by human revoke
    wClaimPhase,              \* [Workers -> {"idle", "intent", "committed"}]
    wToken,                   \* [Workers -> 0..MaxEpoch]: worker's local fencing_token
    wIntentEpoch,             \* [Workers -> 0..MaxEpoch]: pending claim_epoch target

    \* --- Safety violation witness flags ---
    lockOrderViolation,       \* BOOLEAN: out-of-order cross-mount mutex acquisition
    unfencedWriteViolation,   \* BOOLEAN: write/renew without active matching non-revoked fence
    splitBrainClaimIntent,    \* BOOLEAN: claim_intent/commit without valid active fenced lease
    clockSkewEarlySteal       \* BOOLEAN: expiry/steal inside [expiresAt, expiresAt + MaxClockSkew]

vars == <<
    mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
    now, leaseStatus, leaseHolder, leaseToken, expiresAt, claimEpoch,
    revokedTokens, wClaimPhase, wToken, wIntentEpoch,
    lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
    clockSkewEarlySteal
>>

\* ---------------------------------------------------------------------------
\* Helper Predicates
\* ---------------------------------------------------------------------------

HasLiveFence(w) ==
    /\ leaseStatus = "active"
    /\ leaseHolder = w
    /\ wToken[w] = leaseToken
    /\ wToken[w] > 0
    /\ wToken[w] \notin revokedTokens

CanAcquireFreshLease ==
    leaseStatus \in {"none", "expired", "released", "revoked"}

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ mountMutexHolder = [m \in Mounts |-> "NONE"]
    /\ wSweepPhase = [w \in Workers |-> "idle"]
    /\ wFirstMount = [w \in Workers |-> "NONE"]
    /\ wWaitingFor = [w \in Workers |-> "NONE"]
    /\ now = 0
    /\ leaseStatus = "none"
    /\ leaseHolder = "NONE"
    /\ leaseToken = 0
    /\ expiresAt = 0
    /\ claimEpoch = 0
    /\ revokedTokens = {}
    /\ wClaimPhase = [w \in Workers |-> "idle"]
    /\ wToken = [w \in Workers |-> 0]
    /\ wIntentEpoch = [w \in Workers |-> 0]
    /\ lockOrderViolation = FALSE
    /\ unfencedWriteViolation = FALSE
    /\ splitBrainClaimIntent = FALSE
    /\ clockSkewEarlySteal = FALSE

\* ---------------------------------------------------------------------------
\* Multi-Mount Mutex Sweep (Canonical M1 < M2 vs Out-of-Order Buggy Race)
\* ---------------------------------------------------------------------------

AcquireFirstMount(w, m) ==
    /\ w \in Workers
    /\ m \in Mounts
    /\ wSweepPhase[w] = "idle"
    /\ mountMutexHolder[m] = "NONE"
    /\ (AllowBuggyRace \/ m = CanonicalFirst)
    /\ mountMutexHolder' = [mountMutexHolder EXCEPT ![m] = w]
    /\ wSweepPhase' = [wSweepPhase EXCEPT ![w] = "locked_first"]
    /\ wFirstMount' = [wFirstMount EXCEPT ![w] = m]
    /\ wWaitingFor' = [wWaitingFor EXCEPT ![w] = IF m = CanonicalFirst THEN CanonicalSecond ELSE CanonicalFirst]
    /\ lockOrderViolation' = IF m # CanonicalFirst THEN TRUE ELSE lockOrderViolation
    /\ UNCHANGED <<
        now, leaseStatus, leaseHolder, leaseToken, expiresAt, claimEpoch,
        revokedTokens, wClaimPhase, wToken, wIntentEpoch,
        unfencedWriteViolation, splitBrainClaimIntent, clockSkewEarlySteal
       >>

AcquireSecondMount(w) ==
    /\ w \in Workers
    /\ wSweepPhase[w] = "locked_first"
    /\ LET m2 == wWaitingFor[w] IN
        /\ m2 \in Mounts
        /\ mountMutexHolder[m2] = "NONE"
        /\ mountMutexHolder' = [mountMutexHolder EXCEPT ![m2] = w]
        /\ wSweepPhase' = [wSweepPhase EXCEPT ![w] = "locked_both"]
        /\ wWaitingFor' = [wWaitingFor EXCEPT ![w] = "NONE"]
        /\ UNCHANGED <<
            wFirstMount, now, leaseStatus, leaseHolder, leaseToken, expiresAt,
            claimEpoch, revokedTokens, wClaimPhase, wToken, wIntentEpoch,
            lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
            clockSkewEarlySteal
           >>

ReleaseMultiMountLocks(w) ==
    /\ w \in Workers
    /\ wSweepPhase[w] = "locked_both"
    /\ mountMutexHolder' = [m \in Mounts |-> IF mountMutexHolder[m] = w THEN "NONE" ELSE mountMutexHolder[m]]
    /\ wSweepPhase' = [wSweepPhase EXCEPT ![w] = "idle"]
    /\ wFirstMount' = [wFirstMount EXCEPT ![w] = "NONE"]
    /\ wWaitingFor' = [wWaitingFor EXCEPT ![w] = "NONE"]
    /\ UNCHANGED <<
        now, leaseStatus, leaseHolder, leaseToken, expiresAt, claimEpoch,
        revokedTokens, wClaimPhase, wToken, wIntentEpoch,
        lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
        clockSkewEarlySteal
       >>

\* ---------------------------------------------------------------------------
\* Two-Phase claim_intent (Acquire Fenced TTL Lease -> Commit / Rollback)
\* ---------------------------------------------------------------------------

ClaimIntentAcquireLease(w) ==
    /\ w \in Workers
    /\ wClaimPhase[w] = "idle"
    /\ CanAcquireFreshLease
    /\ leaseToken < MaxEpoch
    /\ claimEpoch < MaxEpoch
    /\ now < MaxClock
    /\ leaseStatus' = "active"
    /\ leaseHolder' = w
    /\ leaseToken' = leaseToken + 1
    /\ expiresAt' = now + 1
    /\ wClaimPhase' = [wClaimPhase EXCEPT ![w] = "intent"]
    /\ wToken' = [wToken EXCEPT ![w] = leaseToken + 1]
    /\ wIntentEpoch' = [wIntentEpoch EXCEPT ![w] = claimEpoch + 1]
    /\ UNCHANGED <<
        mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
        now, claimEpoch, revokedTokens,
        lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
        clockSkewEarlySteal
       >>

BuggyUnfencedClaimIntent(w) ==
    /\ AllowBuggyRace
    /\ w \in Workers
    /\ wClaimPhase[w] = "idle"
    /\ claimEpoch < MaxEpoch
    /\ wClaimPhase' = [wClaimPhase EXCEPT ![w] = "intent"]
    /\ wIntentEpoch' = [wIntentEpoch EXCEPT ![w] = claimEpoch + 1]
    /\ splitBrainClaimIntent' = TRUE
    /\ UNCHANGED <<
        mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
        now, leaseStatus, leaseHolder, leaseToken, expiresAt, claimEpoch,
        revokedTokens, wToken,
        lockOrderViolation, unfencedWriteViolation, clockSkewEarlySteal
       >>

CommitClaimIntent(w) ==
    /\ w \in Workers
    /\ wClaimPhase[w] = "intent"
    /\ IF HasLiveFence(w) THEN
           /\ claimEpoch' = IF wIntentEpoch[w] > claimEpoch THEN wIntentEpoch[w] ELSE claimEpoch
           /\ wClaimPhase' = [wClaimPhase EXCEPT ![w] = "committed"]
           /\ UNCHANGED <<
               mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
               now, leaseStatus, leaseHolder, leaseToken, expiresAt,
               revokedTokens, wToken, wIntentEpoch,
               lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
               clockSkewEarlySteal
              >>
       ELSE IF AllowBuggyRace THEN
           \* Buggy variant: commits claim_epoch without fence validation or rollback
           /\ claimEpoch' = IF wIntentEpoch[w] > claimEpoch THEN wIntentEpoch[w] ELSE claimEpoch
           /\ wClaimPhase' = [wClaimPhase EXCEPT ![w] = "committed"]
           /\ splitBrainClaimIntent' = TRUE
           /\ unfencedWriteViolation' = TRUE
           /\ UNCHANGED <<
               mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
               now, leaseStatus, leaseHolder, leaseToken, expiresAt,
               revokedTokens, wToken, wIntentEpoch,
               lockOrderViolation, clockSkewEarlySteal
              >>
       ELSE
           \* Fixed protocol: compensating rollback clears pending claim_intent
           /\ wClaimPhase' = [wClaimPhase EXCEPT ![w] = "idle"]
           /\ wToken' = [wToken EXCEPT ![w] = 0]
           /\ wIntentEpoch' = [wIntentEpoch EXCEPT ![w] = 0]
           /\ UNCHANGED <<
               mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
               now, leaseStatus, leaseHolder, leaseToken, expiresAt, claimEpoch,
               revokedTokens,
               lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
               clockSkewEarlySteal
              >>

RollbackClaimIntent(w) ==
    /\ w \in Workers
    /\ wClaimPhase[w] = "intent"
    /\ wClaimPhase' = [wClaimPhase EXCEPT ![w] = "idle"]
    /\ wToken' = [wToken EXCEPT ![w] = 0]
    /\ wIntentEpoch' = [wIntentEpoch EXCEPT ![w] = 0]
    /\ IF HasLiveFence(w) THEN
           /\ leaseStatus' = "released"
           /\ leaseHolder' = "NONE"
       ELSE
           /\ UNCHANGED <<leaseStatus, leaseHolder>>
    /\ UNCHANGED <<
        mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
        now, leaseToken, expiresAt, claimEpoch, revokedTokens,
        lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
        clockSkewEarlySteal
       >>

\* ---------------------------------------------------------------------------
\* Fenced Write, Release, Clock Progression, Skew Expiry & Human Revocation
\* ---------------------------------------------------------------------------

WriteWithFencingToken(w) ==
    /\ w \in Workers
    /\ wClaimPhase[w] = "committed"
    /\ IF HasLiveFence(w) THEN
           /\ UNCHANGED <<
               mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
               now, leaseStatus, leaseHolder, leaseToken, expiresAt, claimEpoch,
               revokedTokens, wClaimPhase, wToken, wIntentEpoch,
               lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
               clockSkewEarlySteal
              >>
       ELSE IF AllowBuggyRace THEN
           \* Buggy variant: writes protected state after lease expiry or revocation
           /\ unfencedWriteViolation' = TRUE
           /\ UNCHANGED <<
               mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
               now, leaseStatus, leaseHolder, leaseToken, expiresAt, claimEpoch,
               revokedTokens, wClaimPhase, wToken, wIntentEpoch,
               lockOrderViolation, splitBrainClaimIntent, clockSkewEarlySteal
              >>
       ELSE
           \* Fixed protocol: fence_check fails closed; worker relinquishes stale handle
           /\ wClaimPhase' = [wClaimPhase EXCEPT ![w] = "idle"]
           /\ wToken' = [wToken EXCEPT ![w] = 0]
           /\ wIntentEpoch' = [wIntentEpoch EXCEPT ![w] = 0]
           /\ UNCHANGED <<
               mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
               now, leaseStatus, leaseHolder, leaseToken, expiresAt, claimEpoch,
               revokedTokens,
               lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
               clockSkewEarlySteal
              >>

ReleaseLease(w) ==
    /\ w \in Workers
    /\ wClaimPhase[w] = "committed"
    /\ IF HasLiveFence(w) THEN
           /\ leaseStatus' = "released"
           /\ leaseHolder' = "NONE"
       ELSE
           /\ UNCHANGED <<leaseStatus, leaseHolder>>
    /\ wClaimPhase' = [wClaimPhase EXCEPT ![w] = "idle"]
    /\ wToken' = [wToken EXCEPT ![w] = 0]
    /\ wIntentEpoch' = [wIntentEpoch EXCEPT ![w] = 0]
    /\ UNCHANGED <<
        mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
        now, leaseToken, expiresAt, claimEpoch, revokedTokens,
        lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
        clockSkewEarlySteal
       >>

AdvanceClock ==
    /\ now < MaxClock
    /\ now' = now + 1
    /\ UNCHANGED <<
        mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
        leaseStatus, leaseHolder, leaseToken, expiresAt, claimEpoch,
        revokedTokens, wClaimPhase, wToken, wIntentEpoch,
        lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
        clockSkewEarlySteal
       >>

ExpireLeaseSafe ==
    /\ leaseStatus = "active"
    /\ now > expiresAt + MaxClockSkew
    /\ leaseStatus' = "expired"
    /\ UNCHANGED <<
        mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
        now, leaseHolder, leaseToken, expiresAt, claimEpoch,
        revokedTokens, wClaimPhase, wToken, wIntentEpoch,
        lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
        clockSkewEarlySteal
       >>

BuggyEarlyStealOnClockSkew(w) ==
    /\ AllowBuggyRace
    /\ w \in Workers
    /\ leaseStatus = "active"
    /\ leaseHolder # w
    /\ now >= expiresAt
    /\ now <= expiresAt + MaxClockSkew
    /\ leaseToken < MaxEpoch
    /\ now < MaxClock
    /\ clockSkewEarlySteal' = TRUE
    /\ leaseStatus' = "active"
    /\ leaseHolder' = w
    /\ leaseToken' = leaseToken + 1
    /\ expiresAt' = now + 1
    /\ UNCHANGED <<
        mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
        now, claimEpoch, revokedTokens, wClaimPhase, wToken, wIntentEpoch,
        lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent
       >>

HumanRevoke ==
    /\ leaseStatus \in {"active", "expired"}
    /\ leaseToken < MaxEpoch
    /\ revokedTokens' = revokedTokens \cup {leaseToken}
    /\ leaseToken' = leaseToken + 1
    /\ leaseStatus' = "revoked"
    /\ leaseHolder' = "NONE"
    /\ UNCHANGED <<
        mountMutexHolder, wSweepPhase, wFirstMount, wWaitingFor,
        now, expiresAt, claimEpoch, wClaimPhase, wToken, wIntentEpoch,
        lockOrderViolation, unfencedWriteViolation, splitBrainClaimIntent,
        clockSkewEarlySteal
       >>

\* ---------------------------------------------------------------------------
\* Next-State Relation & Specification
\* ---------------------------------------------------------------------------

Next ==
    \/ (\E w \in Workers, m \in Mounts : AcquireFirstMount(w, m))
    \/ (\E w \in Workers : AcquireSecondMount(w))
    \/ (\E w \in Workers : ReleaseMultiMountLocks(w))
    \/ (\E w \in Workers : ClaimIntentAcquireLease(w))
    \/ (\E w \in Workers : BuggyUnfencedClaimIntent(w))
    \/ (\E w \in Workers : CommitClaimIntent(w))
    \/ (\E w \in Workers : RollbackClaimIntent(w))
    \/ (\E w \in Workers : WriteWithFencingToken(w))
    \/ (\E w \in Workers : ReleaseLease(w))
    \/ AdvanceClock
    \/ ExpireLeaseSafe
    \/ (\E w \in Workers : BuggyEarlyStealOnClockSkew(w))
    \/ HumanRevoke

Spec == Init /\ [][Next]_vars

\* ---------------------------------------------------------------------------
\* Safety Invariants
\* ---------------------------------------------------------------------------

InvNoCrossMountDeadlock ==
    /\ ~lockOrderViolation
    /\ ~(\E w1, w2 \in Workers :
            /\ w1 # w2
            /\ \E m1, m2 \in Mounts :
                /\ m1 # m2
                /\ mountMutexHolder[m1] = w1
                /\ wWaitingFor[w1] = m2
                /\ mountMutexHolder[m2] = w2
                /\ wWaitingFor[w2] = m1)

InvSingleActiveFencedWriter ==
    /\ ~unfencedWriteViolation
    /\ Cardinality({w \in Workers : wClaimPhase[w] \in {"intent", "committed"} /\ HasLiveFence(w)}) <= 1

InvNoSplitBrainClaimIntent ==
    /\ ~splitBrainClaimIntent
    /\ Cardinality({w \in Workers : wClaimPhase[w] = "intent" /\ HasLiveFence(w)}) <= 1
    /\ (\A w \in Workers :
            (wClaimPhase[w] = "committed" /\ HasLiveFence(w)) => wIntentEpoch[w] <= claimEpoch)

InvNoClockSkewEarlySteal ==
    /\ ~clockSkewEarlySteal
    /\ (leaseStatus = "expired" => now > expiresAt + MaxClockSkew)

====
