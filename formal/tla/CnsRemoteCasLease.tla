---- MODULE CnsRemoteCasLease ----
\* Models: framework/cns_remote_leases.py
\*
\* Bounded TLA+ model of optional Remote Git CAS Leases (`refs/eos/leases/<epic>/<card>`):
\*   - Atomic compare-and-swap claim via `git push --force-with-lease=<ref>:<expected_oid>`
\*   - Strictly monotonic fencing tokens (`prev + 1` on takeover or maintainer revoke)
\*   - TTL expiration while a paused holder still retains its stale local token
\*   - Holder- and token-checked heartbeat renewal and release
\*   - Human/maintainer-only lease revocation invalidating stale holders
\*   - Fenced write verification preventing split-brain / zombie / post-revoke commits
\*
\* Safety invariants enforced:
\*   1. InvSingleActiveFencedWriter
\*   2. InvMonotonicFencingToken
\*   4. InvNoPrematureSkewSteal

EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    Workers,         \* Set of concurrent workers across machines, e.g. {"w1", "w2"}
    MaxToken,        \* Bounded monotonic fencing token ceiling, e.g. 3
    MaxOid,          \* Bounded remote commit OID counter, e.g. 6
    AllowBuggyRace   \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

VARIABLES
    remoteExists,             \* BOOLEAN: whether refs/cns/leases/<epic>/<card> exists on remote
    remoteOid,                \* 0..MaxOid: current remote ref commit OID
    leaseStatus,              \* {"none", "active", "grace", "expired", "released", "revoked"}
    skewGraceElapsed,         \* BOOLEAN: TRUE only after conservative clock-skew grace buffer elapses
    leaseHolder,              \* Workers \cup {"NONE"}
    leaseToken,               \* 0..MaxToken: current remote fencing_token
    prevLeaseToken,           \* 0..MaxToken: prior remote fencing_token for monotonicity check
    revokedTokens,            \* SUBSET (1..MaxToken): fencing tokens invalidated by human revoke
    wPhase,                   \* [Workers -> {"idle", "probed", "holding"}]
    wSnapOid,                 \* [Workers -> 0..MaxOid]: remote OID observed during ls-remote probe
    wToken,                   \* [Workers -> 0..MaxToken]: worker's local fencing_token
    lastCommitToken,          \* 0..MaxToken: highest fencing_token that has committed work
    stolenActiveLease,        \* BOOLEAN: TRUE if an active unexpired lease was overwritten via non-CAS acquire
    prematureSkewSteal,       \* BOOLEAN: TRUE if a peer stole a lease before skewGraceElapsed
    staleOrUnfencedCommit,    \* BOOLEAN: TRUE if a commit occurred without valid active holder+token match
    monotonicTokenViolation,  \* BOOLEAN: TRUE if fencing_token decreased or commit occurred with token < lastCommitToken
    revokedCommitViolation    \* BOOLEAN: TRUE if a commit or renew succeeded with a revoked fencing_token

vars == <<
    remoteExists, remoteOid, leaseStatus, skewGraceElapsed, leaseHolder, leaseToken,
    prevLeaseToken, revokedTokens, wPhase, wSnapOid, wToken,
    lastCommitToken, stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit,
    monotonicTokenViolation, revokedCommitViolation
>>

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ remoteExists = FALSE
    /\ remoteOid = 0
    /\ leaseStatus = "none"
    /\ skewGraceElapsed = FALSE
    /\ leaseHolder = "NONE"
    /\ leaseToken = 0
    /\ prevLeaseToken = 0
    /\ revokedTokens = {}
    /\ wPhase = [w \in Workers |-> "idle"]
    /\ wSnapOid = [w \in Workers |-> 0]
    /\ wToken = [w \in Workers |-> 0]
    /\ lastCommitToken = 0
    /\ stolenActiveLease = FALSE
    /\ prematureSkewSteal = FALSE
    /\ staleOrUnfencedCommit = FALSE
    /\ monotonicTokenViolation = FALSE
    /\ revokedCommitViolation = FALSE

\* ---------------------------------------------------------------------------
\* Remote CAS Acquire (Probe via ls-remote/fetch, then Push --force-with-lease)
\* ---------------------------------------------------------------------------

ProbeForAcquire(w) ==
    /\ w \in Workers
    /\ wPhase[w] = "idle"
    /\ (~remoteExists \/ leaseStatus \in {"expired", "released", "revoked"})
    /\ wPhase' = [wPhase EXCEPT ![w] = "probed"]
    /\ wSnapOid' = [wSnapOid EXCEPT ![w] = remoteOid]
    /\ UNCHANGED <<
        remoteExists, remoteOid, leaseStatus, skewGraceElapsed, leaseHolder, leaseToken,
        prevLeaseToken, revokedTokens, wToken, lastCommitToken,
        stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, monotonicTokenViolation,
        revokedCommitViolation
       >>

CasAcquire(w) ==
    /\ w \in Workers
    /\ wPhase[w] = "probed"
    /\ leaseToken < MaxToken
    /\ remoteOid < MaxOid
    /\ IF ~AllowBuggyRace THEN
           IF wSnapOid[w] = remoteOid /\ (~remoteExists \/ (leaseStatus = "expired" /\ skewGraceElapsed) \/ leaseStatus \in {"released", "revoked"}) THEN
               \* Atomic CAS push succeeds
               /\ remoteExists' = TRUE
               /\ remoteOid' = remoteOid + 1
               /\ leaseStatus' = "active"
               /\ skewGraceElapsed' = FALSE
               /\ leaseHolder' = w
               /\ prevLeaseToken' = leaseToken
               /\ leaseToken' = leaseToken + 1
               /\ wPhase' = [wPhase EXCEPT ![w] = "holding"]
               /\ wSnapOid' = [wSnapOid EXCEPT ![w] = 0]
               /\ wToken' = [wToken EXCEPT ![w] = leaseToken + 1]
               /\ UNCHANGED <<
                   revokedTokens, lastCommitToken, stolenActiveLease, prematureSkewSteal,
                   staleOrUnfencedCommit, monotonicTokenViolation, revokedCommitViolation
                  >>
           ELSE
               \* CAS conflict detected by --force-with-lease: fail closed
               /\ wPhase' = [wPhase EXCEPT ![w] = "idle"]
               /\ wSnapOid' = [wSnapOid EXCEPT ![w] = 0]
               /\ UNCHANGED <<
                   remoteExists, remoteOid, leaseStatus, skewGraceElapsed, leaseHolder, leaseToken,
                   prevLeaseToken, revokedTokens, wToken, lastCommitToken,
                   stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, monotonicTokenViolation,
                   revokedCommitViolation
                  >>
       ELSE
           \* Buggy variant: omits --force-with-lease CAS guard on push, overwriting active/grace lease
           /\ stolenActiveLease' = IF (remoteExists /\ leaseStatus = "active") THEN TRUE ELSE stolenActiveLease
           /\ prematureSkewSteal' = IF (remoteExists /\ leaseStatus = "grace" /\ ~skewGraceElapsed) THEN TRUE ELSE prematureSkewSteal
           /\ remoteExists' = TRUE
           /\ remoteOid' = remoteOid + 1
           /\ leaseStatus' = "active"
           /\ skewGraceElapsed' = FALSE
           /\ leaseHolder' = w
           /\ prevLeaseToken' = leaseToken
           /\ leaseToken' = leaseToken + 1
           /\ wPhase' = [wPhase EXCEPT ![w] = "holding"]
           /\ wSnapOid' = [wSnapOid EXCEPT ![w] = 0]
           /\ wToken' = [wToken EXCEPT ![w] = leaseToken + 1]
           /\ UNCHANGED <<
               revokedTokens, lastCommitToken, staleOrUnfencedCommit,
               monotonicTokenViolation, revokedCommitViolation
              >>

\* Buggy fast-clock worker attempts takeover during the conservative skew grace window
PrematureSkewSteal(w) ==
    /\ AllowBuggyRace
    /\ w \in Workers
    /\ wPhase[w] = "idle"
    /\ remoteExists
    /\ leaseStatus = "grace"
    /\ ~skewGraceElapsed
    /\ leaseToken < MaxToken
    /\ remoteOid < MaxOid
    /\ prematureSkewSteal' = TRUE
    /\ remoteOid' = remoteOid + 1
    /\ leaseStatus' = "active"
    /\ skewGraceElapsed' = FALSE
    /\ leaseHolder' = w
    /\ prevLeaseToken' = leaseToken
    /\ leaseToken' = leaseToken + 1
    /\ wPhase' = [wPhase EXCEPT ![w] = "holding"]
    /\ wSnapOid' = [wSnapOid EXCEPT ![w] = 0]
    /\ wToken' = [wToken EXCEPT ![w] = leaseToken + 1]
    /\ UNCHANGED <<
        remoteExists, revokedTokens, lastCommitToken, stolenActiveLease,
        staleOrUnfencedCommit, monotonicTokenViolation, revokedCommitViolation
       >>

\* ---------------------------------------------------------------------------
\* Heartbeat Renew & Release (Requires active lease + matching holder & token)
\* ---------------------------------------------------------------------------

RenewLease(w) ==
    /\ w \in Workers
    /\ wPhase[w] = "holding"
    /\ remoteOid < MaxOid
    /\ IF remoteExists /\ leaseStatus = "active" /\ leaseHolder = w /\ wToken[w] = leaseToken THEN
           /\ remoteOid' = remoteOid + 1
           /\ UNCHANGED <<
               remoteExists, leaseStatus, skewGraceElapsed, leaseHolder, leaseToken, prevLeaseToken,
               revokedTokens, wPhase, wSnapOid, wToken, lastCommitToken,
               stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, monotonicTokenViolation,
               revokedCommitViolation
              >>
       ELSE IF AllowBuggyRace /\ remoteExists /\ leaseStatus = "revoked" THEN
           \* Buggy variant: allows stale holder to renew after revocation
           /\ remoteOid' = remoteOid + 1
           /\ revokedCommitViolation' = TRUE
           /\ UNCHANGED <<
               remoteExists, leaseStatus, skewGraceElapsed, leaseHolder, leaseToken, prevLeaseToken,
               revokedTokens, wPhase, wSnapOid, wToken, lastCommitToken,
               stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, monotonicTokenViolation
              >>
       ELSE
           \* Stale holder rejected cleanly on renew
           /\ wPhase' = [wPhase EXCEPT ![w] = "idle"]
           /\ wToken' = [wToken EXCEPT ![w] = 0]
           /\ UNCHANGED <<
               remoteExists, remoteOid, leaseStatus, skewGraceElapsed, leaseHolder, leaseToken,
               prevLeaseToken, revokedTokens, wSnapOid, lastCommitToken,
               stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, monotonicTokenViolation,
               revokedCommitViolation
              >>

ReleaseLease(w) ==
    /\ w \in Workers
    /\ wPhase[w] = "holding"
    /\ remoteOid < MaxOid
    /\ IF remoteExists /\ leaseStatus = "active" /\ leaseHolder = w /\ wToken[w] = leaseToken THEN
           /\ remoteOid' = remoteOid + 1
           /\ leaseStatus' = "released"
           /\ skewGraceElapsed' = FALSE
           /\ leaseHolder' = "NONE"
           /\ wPhase' = [wPhase EXCEPT ![w] = "idle"]
           /\ wToken' = [wToken EXCEPT ![w] = 0]
       ELSE
           /\ wPhase' = [wPhase EXCEPT ![w] = "idle"]
           /\ wToken' = [wToken EXCEPT ![w] = 0]
           /\ UNCHANGED <<remoteOid, leaseStatus, skewGraceElapsed, leaseHolder>>
    /\ UNCHANGED <<
        remoteExists, leaseToken, prevLeaseToken, revokedTokens, wSnapOid,
        lastCommitToken, stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit,
        monotonicTokenViolation, revokedCommitViolation
       >>

\* ---------------------------------------------------------------------------
\* Fenced Work Commit (verify_fencing_token before protected side-effect)
\* ---------------------------------------------------------------------------

WriteWithFencingToken(w) ==
    /\ w \in Workers
    /\ wPhase[w] = "holding"
    /\ LET tok == wToken[w]
           valid == /\ remoteExists
                    /\ leaseStatus = "active"
                    /\ leaseHolder = w
                    /\ tok = leaseToken
                    /\ tok \notin revokedTokens
       IN
        IF valid THEN
            /\ lastCommitToken' = IF tok > lastCommitToken THEN tok ELSE lastCommitToken
            /\ monotonicTokenViolation' = IF tok < lastCommitToken THEN TRUE ELSE monotonicTokenViolation
            /\ UNCHANGED <<
                remoteExists, remoteOid, leaseStatus, skewGraceElapsed, leaseHolder, leaseToken,
                prevLeaseToken, revokedTokens, wPhase, wSnapOid, wToken,
                stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, revokedCommitViolation
               >>
        ELSE IF AllowBuggyRace THEN
            \* Buggy variant: omits verify_fencing_token check before commit
            /\ staleOrUnfencedCommit' = TRUE
            /\ monotonicTokenViolation' = IF tok < lastCommitToken THEN TRUE ELSE monotonicTokenViolation
            /\ revokedCommitViolation' = IF tok \in revokedTokens THEN TRUE ELSE revokedCommitViolation
            /\ lastCommitToken' = IF tok > lastCommitToken THEN tok ELSE lastCommitToken
            /\ UNCHANGED <<
                remoteExists, remoteOid, leaseStatus, skewGraceElapsed, leaseHolder, leaseToken,
                prevLeaseToken, revokedTokens, wPhase, wSnapOid, wToken,
                stolenActiveLease, prematureSkewSteal
               >>
        ELSE
            \* Fixed protocol: verify_fencing_token fails closed, worker drops stale lease
            /\ wPhase' = [wPhase EXCEPT ![w] = "idle"]
            /\ wToken' = [wToken EXCEPT ![w] = 0]
            /\ UNCHANGED <<
                remoteExists, remoteOid, leaseStatus, skewGraceElapsed, leaseHolder, leaseToken,
                prevLeaseToken, revokedTokens, wSnapOid, lastCommitToken,
                stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, monotonicTokenViolation,
                revokedCommitViolation
               >>

\* ---------------------------------------------------------------------------
\* TTL Expiry, Clock-Skew Grace Window & Human Maintainer Revocation
\* ---------------------------------------------------------------------------

ExpireLease ==
    /\ remoteExists
    /\ leaseStatus = "active"
    \* Lease enters conservative skew grace window before peers may take over
    /\ leaseStatus' = "grace"
    /\ skewGraceElapsed' = FALSE
    /\ UNCHANGED <<
        remoteExists, remoteOid, leaseHolder, leaseToken, prevLeaseToken,
        revokedTokens, wPhase, wSnapOid, wToken, lastCommitToken,
        stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, monotonicTokenViolation,
        revokedCommitViolation
       >>

AdvanceSkewGrace ==
    /\ remoteExists
    /\ leaseStatus = "grace"
    /\ ~skewGraceElapsed
    \* After skew grace elapses, peers may safely probe and CAS-takeover
    /\ leaseStatus' = "expired"
    /\ skewGraceElapsed' = TRUE
    /\ UNCHANGED <<
        remoteExists, remoteOid, leaseHolder, leaseToken, prevLeaseToken,
        revokedTokens, wPhase, wSnapOid, wToken, lastCommitToken,
        stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, monotonicTokenViolation,
        revokedCommitViolation
       >>

HumanRevoke ==
    /\ remoteExists
    /\ leaseStatus \in {"active", "grace", "expired"}
    /\ leaseToken < MaxToken
    /\ remoteOid < MaxOid
    /\ revokedTokens' = revokedTokens \cup {leaseToken}
    /\ prevLeaseToken' = leaseToken
    /\ leaseToken' = leaseToken + 1
    /\ leaseStatus' = "revoked"
    /\ skewGraceElapsed' = FALSE
    /\ leaseHolder' = "NONE"
    /\ remoteOid' = remoteOid + 1
    /\ UNCHANGED <<
        remoteExists, wPhase, wSnapOid, wToken, lastCommitToken,
        stolenActiveLease, prematureSkewSteal, staleOrUnfencedCommit, monotonicTokenViolation,
        revokedCommitViolation
       >>

\* ---------------------------------------------------------------------------
\* Next-State Relation & Spec
\* ---------------------------------------------------------------------------

Next ==
    \/ (\E w \in Workers : ProbeForAcquire(w))
    \/ (\E w \in Workers : CasAcquire(w))
    \/ (\E w \in Workers : PrematureSkewSteal(w))
    \/ (\E w \in Workers : RenewLease(w))
    \/ (\E w \in Workers : ReleaseLease(w))
    \/ (\E w \in Workers : WriteWithFencingToken(w))
    \/ ExpireLease
    \/ AdvanceSkewGrace
    \/ HumanRevoke

Spec == Init /\ [][Next]_vars

\* ---------------------------------------------------------------------------
\* Safety Invariants
\* ---------------------------------------------------------------------------

InvSingleActiveFencedWriter ==
    /\ ~stolenActiveLease
    /\ ~staleOrUnfencedCommit
    /\ Cardinality({
           w \in Workers :
               /\ wPhase[w] = "holding"
               /\ remoteExists
               /\ leaseStatus = "active"
               /\ leaseHolder = w
               /\ wToken[w] = leaseToken
       }) <= 1

InvMonotonicFencingToken ==
    /\ leaseToken >= prevLeaseToken
    /\ ~monotonicTokenViolation

InvRevokedTokenCannotCommit ==
    /\ ~revokedCommitViolation
    /\ (\A w \in Workers :
            (wPhase[w] = "holding" /\ wToken[w] \in revokedTokens) =>
                ~(remoteExists /\ leaseStatus = "active" /\ leaseHolder = w /\ wToken[w] = leaseToken))

InvNoPrematureSkewSteal ==
    ~prematureSkewSteal

\* ---------------------------------------------------------------------------
\* Symmetry Reduction & Explicit Inductive Invariant (arbitrary-N bridge)
\* ---------------------------------------------------------------------------

Sym == Permutations(Workers)

TypeOK ==
    /\ remoteExists \in BOOLEAN
    /\ remoteOid \in 0..MaxOid
    /\ leaseStatus \in {"none", "active", "grace", "expired", "released", "revoked"}
    /\ skewGraceElapsed \in BOOLEAN
    /\ leaseHolder \in (Workers \cup {"NONE"})
    /\ leaseToken \in 0..MaxToken
    /\ prevLeaseToken \in 0..MaxToken
    /\ revokedTokens \subseteq (1..MaxToken)
    /\ wPhase \in [Workers -> {"idle", "probed", "holding"}]
    /\ wSnapOid \in [Workers -> 0..MaxOid]
    /\ wToken \in [Workers -> 0..MaxToken]
    /\ lastCommitToken \in 0..MaxToken
    /\ stolenActiveLease \in BOOLEAN
    /\ prematureSkewSteal \in BOOLEAN
    /\ staleOrUnfencedCommit \in BOOLEAN
    /\ monotonicTokenViolation \in BOOLEAN
    /\ revokedCommitViolation \in BOOLEAN

Safety ==
    /\ InvSingleActiveFencedWriter
    /\ InvMonotonicFencingToken
    /\ InvRevokedTokenCannotCommit
    /\ InvNoPrematureSkewSteal

IndInv ==
    /\ TypeOK
    /\ Safety
    /\ (~remoteExists =>
           /\ leaseStatus = "none"
           /\ leaseHolder = "NONE"
           /\ leaseToken = 0
           /\ prevLeaseToken = 0
           /\ remoteOid = 0
           /\ revokedTokens = {}
           /\ ~skewGraceElapsed)
    /\ (remoteExists =>
           /\ leaseStatus \in {"active", "grace", "expired", "released", "revoked"}
           /\ leaseToken >= 1
           /\ remoteOid >= 1)
    /\ ((leaseStatus = "active") =>
           /\ leaseHolder \in Workers
           /\ ~skewGraceElapsed
           /\ leaseToken \notin revokedTokens
           /\ wPhase[leaseHolder] = "holding"
           /\ wToken[leaseHolder] = leaseToken)
    /\ ((leaseStatus = "grace") => ~skewGraceElapsed)
    /\ ((leaseStatus = "expired") => skewGraceElapsed)
    /\ ((leaseStatus \in {"released", "revoked"}) => leaseHolder = "NONE")
    /\ (\A t \in revokedTokens : t < leaseToken)
    /\ lastCommitToken <= leaseToken
    /\ (\A w \in Workers :
           /\ wToken[w] <= leaseToken
           /\ ((wPhase[w] = "holding") => wToken[w] >= 1)
           /\ ((wPhase[w] = "idle") => wToken[w] = 0)
           /\ ((wPhase[w] = "probed") => (wSnapOid[w] <= remoteOid /\ wToken[w] = 0))
           /\ ((remoteExists /\ leaseStatus = "active" /\ w # leaseHolder) => wToken[w] < leaseToken))

IndSpec == IndInv /\ [][Next]_vars

====
