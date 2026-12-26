---- MODULE CnsHubCredLedger ----
\* Models: framework/cns_hub.py
\*
\* Bounded TLA+ model of the SwarmCNS Hub append-only Cred ledger, OIDC jti replay
\* protection, monotonic compensating revocation, bucketed SUM invariants, and
\* atomic mutual exclusion between Provisional->Graduated Cron and last-second
\* provisional_challenges insertion.
\*
\* Safety invariants enforced:
\*   1. InvNoDuplicateOidcJti
\*   2. InvNoDuplicateCred
\*   3. InvMonotonicRevocation
\*   4. InvRankedBucketSum
\*   5. InvCommunityBucketSum
\*   6. InvNonNegativeCred
\*   7. InvNoGraduateWithOpenChallenge

EXTENDS Naturals, Integers, Sequences, FiniteSets, TLC

CONSTANTS
    Jtis,                \* Finite set of OIDC JWT jti identifiers, e.g. {"j1", "j2"}
    Subs,                \* Finite set of provisional submissions, e.g. {"s1"}
    MaxEntries,          \* Bounded append-only ledger length, e.g. 4
    AllowBuggyReplay,    \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg
    AllowBuggyGradRace   \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

Buckets == {"ranked", "community"}
EntryKeys == Jtis \cup Subs

VARIABLES
    seenJtis,                    \* SUBSET Jtis: atomic webhook_deliveries PK oidc:<jti>
    ledger,                      \* Append-only sequence of settled ledger records
    nextEntryId,                 \* 1..(MaxEntries + 1): monotonic entry ID generator
    totalCred,                   \* Int: users.total_cred (ranked bucket materialized sum)
    communityCred,               \* Int: users.community_cred (community bucket materialized sum)
    revokedIds,                  \* SUBSET (1..MaxEntries): monotonic set of revoked entry IDs
    subStatus,                   \* [Subs -> {"provisional", "verified", "refuted"}]
    windowElapsed,               \* [Subs -> BOOLEAN]: provisional_window_days elapsed
    hasOpenChallenge,            \* [Subs -> BOOLEAN]: active provisional_challenges row exists
    graduatedWithOpenChallenge,  \* BOOLEAN: TRUE if Cron graduated despite open challenge
    duplicateJtiDetected,        \* BOOLEAN: TRUE if replayed OIDC jti created duplicate row
    duplicateCredDetected        \* BOOLEAN: TRUE if duplicate mint Cred row appended

vars == <<
    seenJtis, ledger, nextEntryId, totalCred, communityCred, revokedIds,
    subStatus, windowElapsed, hasOpenChallenge,
    graduatedWithOpenChallenge, duplicateJtiDetected, duplicateCredDetected
>>

\* ---------------------------------------------------------------------------
\* Helpers
\* ---------------------------------------------------------------------------

RECURSIVE BucketSumFrom(_, _)
BucketSumFrom(b, i) ==
    IF i > Len(ledger) THEN 0
    ELSE (IF ledger[i].bucket = b /\ ledger[i].state = "settled"
          THEN ledger[i].delta
          ELSE 0)
         + BucketSumFrom(b, i + 1)

ApplyBucketDelta(b, d) ==
    /\ totalCred' = IF b = "ranked" THEN totalCred + d ELSE totalCred
    /\ communityCred' = IF b = "community" THEN communityCred + d ELSE communityCred

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ seenJtis = {}
    /\ ledger = <<>>
    /\ nextEntryId = 1
    /\ totalCred = 0
    /\ communityCred = 0
    /\ revokedIds = {}
    /\ subStatus = [s \in Subs |-> "provisional"]
    /\ windowElapsed = [s \in Subs |-> FALSE]
    /\ hasOpenChallenge = [s \in Subs |-> FALSE]
    /\ graduatedWithOpenChallenge = FALSE
    /\ duplicateJtiDetected = FALSE
    /\ duplicateCredDetected = FALSE

\* ---------------------------------------------------------------------------
\* Action 1: Idempotent OIDC jti Cred Ingestion (DB.batch atomic boundary)
\* ---------------------------------------------------------------------------

IngestOidcCred(jti, bucket) ==
    /\ jti \in Jtis
    /\ bucket \in Buckets
    /\ Len(ledger) < MaxEntries
    /\ IF ~AllowBuggyReplay THEN
           IF jti \in seenJtis THEN
               \* Idempotent replay: return 200 idempotent_replay with zero mutation
               UNCHANGED vars
           ELSE
               /\ seenJtis' = seenJtis \cup {jti}
               /\ ledger' = Append(ledger, [
                      id |-> nextEntryId,
                      key |-> jti,
                      bucket |-> bucket,
                      state |-> "settled",
                      delta |-> 10,
                      revokes |-> 0
                  ])
               /\ nextEntryId' = nextEntryId + 1
               /\ ApplyBucketDelta(bucket, 10)
               /\ UNCHANGED <<
                      revokedIds, subStatus, windowElapsed, hasOpenChallenge,
                      graduatedWithOpenChallenge, duplicateJtiDetected, duplicateCredDetected
                  >>
       ELSE
           \* Buggy variant: omits atomic webhook_deliveries PK check on replay
           /\ duplicateJtiDetected' = IF jti \in seenJtis THEN TRUE ELSE duplicateJtiDetected
           /\ duplicateCredDetected' = IF jti \in seenJtis THEN TRUE ELSE duplicateCredDetected
           /\ seenJtis' = seenJtis \cup {jti}
           /\ ledger' = Append(ledger, [
                  id |-> nextEntryId,
                  key |-> jti,
                  bucket |-> bucket,
                  state |-> "settled",
                  delta |-> 10,
                  revokes |-> 0
              ])
           /\ nextEntryId' = nextEntryId + 1
           /\ ApplyBucketDelta(bucket, 10)
           /\ UNCHANGED <<
                  revokedIds, subStatus, windowElapsed, hasOpenChallenge,
                  graduatedWithOpenChallenge
              >>

\* ---------------------------------------------------------------------------
\* Action 2: Monotonic Compensating Revocation (revokes_entry_id)
\* ---------------------------------------------------------------------------

RevokeEntry(idx) ==
    /\ idx \in 1..Len(ledger)
    /\ Len(ledger) < MaxEntries
    /\ ledger[idx].revokes = 0
    /\ ledger[idx].id \notin revokedIds
    /\ LET orig == ledger[idx] IN
       /\ ledger' = Append(ledger, [
              id |-> nextEntryId,
              key |-> orig.key,
              bucket |-> orig.bucket,
              state |-> "settled",
              delta |-> 0 - orig.delta,
              revokes |-> orig.id
          ])
       /\ nextEntryId' = nextEntryId + 1
       /\ revokedIds' = revokedIds \cup {orig.id}
       /\ ApplyBucketDelta(orig.bucket, -orig.delta)
       /\ UNCHANGED <<
              seenJtis, subStatus, windowElapsed, hasOpenChallenge,
              graduatedWithOpenChallenge, duplicateJtiDetected, duplicateCredDetected
          >>

\* ---------------------------------------------------------------------------
\* Action 3: Provisional Window Expiry, Challenge Insert, Uphold & Graduation
\* ---------------------------------------------------------------------------

WindowElapses(s) ==
    /\ s \in Subs
    /\ subStatus[s] = "provisional"
    /\ ~windowElapsed[s]
    /\ windowElapsed' = [windowElapsed EXCEPT ![s] = TRUE]
    /\ UNCHANGED <<
           seenJtis, ledger, nextEntryId, totalCred, communityCred, revokedIds,
           subStatus, hasOpenChallenge,
           graduatedWithOpenChallenge, duplicateJtiDetected, duplicateCredDetected
       >>

InsertProvisionalChallenge(s) ==
    /\ s \in Subs
    /\ subStatus[s] = "provisional"
    /\ ~hasOpenChallenge[s]
    /\ hasOpenChallenge' = [hasOpenChallenge EXCEPT ![s] = TRUE]
    /\ UNCHANGED <<
           seenJtis, ledger, nextEntryId, totalCred, communityCred, revokedIds,
           subStatus, windowElapsed,
           graduatedWithOpenChallenge, duplicateJtiDetected, duplicateCredDetected
       >>

UpholdChallenge(s) ==
    /\ s \in Subs
    /\ subStatus[s] = "provisional"
    /\ hasOpenChallenge[s]
    /\ subStatus' = [subStatus EXCEPT ![s] = "refuted"]
    /\ UNCHANGED <<
           seenJtis, ledger, nextEntryId, totalCred, communityCred, revokedIds,
           windowElapsed, hasOpenChallenge,
           graduatedWithOpenChallenge, duplicateJtiDetected, duplicateCredDetected
       >>

GraduateProvisional(s) ==
    /\ s \in Subs
    /\ subStatus[s] = "provisional"
    /\ windowElapsed[s]
    /\ Len(ledger) < MaxEntries
    /\ IF ~AllowBuggyGradRace THEN
           \* Atomic SQL predicate: AND NOT EXISTS (open/upheld challenge)
           /\ ~hasOpenChallenge[s]
           /\ subStatus' = [subStatus EXCEPT ![s] = "verified"]
           /\ ledger' = Append(ledger, [
                  id |-> nextEntryId,
                  key |-> s,
                  bucket |-> "ranked",
                  state |-> "settled",
                  delta |-> 25,
                  revokes |-> 0
              ])
           /\ nextEntryId' = nextEntryId + 1
           /\ ApplyBucketDelta("ranked", 25)
           /\ UNCHANGED <<
                  seenJtis, revokedIds, windowElapsed, hasOpenChallenge,
                  graduatedWithOpenChallenge, duplicateJtiDetected, duplicateCredDetected
              >>
       ELSE
           \* Buggy variant: non-atomic check-then-graduate races with challenge insert
           /\ graduatedWithOpenChallenge' =
                  IF hasOpenChallenge[s] THEN TRUE ELSE graduatedWithOpenChallenge
           /\ subStatus' = [subStatus EXCEPT ![s] = "verified"]
           /\ ledger' = Append(ledger, [
                  id |-> nextEntryId,
                  key |-> s,
                  bucket |-> "ranked",
                  state |-> "settled",
                  delta |-> 25,
                  revokes |-> 0
              ])
           /\ nextEntryId' = nextEntryId + 1
           /\ ApplyBucketDelta("ranked", 25)
           /\ UNCHANGED <<
                  seenJtis, revokedIds, windowElapsed, hasOpenChallenge,
                  duplicateJtiDetected, duplicateCredDetected
              >>

\* ---------------------------------------------------------------------------
\* Next-State Relation & Specification
\* ---------------------------------------------------------------------------

Next ==
    \/ \E j \in Jtis, b \in Buckets : IngestOidcCred(j, b)
    \/ \E i \in 1..Len(ledger) : RevokeEntry(i)
    \/ \E s \in Subs : WindowElapses(s)
    \/ \E s \in Subs : InsertProvisionalChallenge(s)
    \/ \E s \in Subs : UpholdChallenge(s)
    \/ \E s \in Subs : GraduateProvisional(s)

Spec == Init /\ [][Next]_vars

\* ---------------------------------------------------------------------------
\* Safety Invariants
\* ---------------------------------------------------------------------------

TypeOK ==
    /\ seenJtis \subseteq Jtis
    /\ nextEntryId = Len(ledger) + 1
    /\ Len(ledger) <= MaxEntries
    /\ revokedIds \subseteq (1..MaxEntries)
    /\ \A i \in 1..Len(ledger) :
           /\ ledger[i].id = i
           /\ ledger[i].key \in EntryKeys
           /\ ledger[i].bucket \in Buckets
           /\ ledger[i].state = "settled"
           /\ ledger[i].revokes \in 0..Len(ledger)

InvNoDuplicateOidcJti ==
    /\ ~duplicateJtiDetected
    /\ \A a, b \in 1..Len(ledger) :
           (a /= b /\ ledger[a].revokes = 0 /\ ledger[b].revokes = 0
            /\ ledger[a].key \in Jtis /\ ledger[b].key \in Jtis)
           => ledger[a].key /= ledger[b].key

InvNoDuplicateCred ==
    /\ ~duplicateCredDetected
    /\ \A a, b \in 1..Len(ledger) :
           (a /= b /\ ledger[a].revokes = 0 /\ ledger[b].revokes = 0)
           => ledger[a].key /= ledger[b].key

InvMonotonicRevocation ==
    /\ \A eid \in revokedIds :
           \E i \in 1..Len(ledger) :
               /\ ledger[i].revokes = eid
               /\ ledger[i].delta < 0
               /\ \E j \in 1..Len(ledger) :
                      /\ ledger[j].id = eid
                      /\ ledger[j].revokes = 0
                      /\ ledger[j].bucket = ledger[i].bucket
                      /\ ledger[i].delta = 0 - ledger[j].delta
    /\ \A a, b \in 1..Len(ledger) :
           (a /= b /\ ledger[a].revokes > 0 /\ ledger[b].revokes > 0)
           => ledger[a].revokes /= ledger[b].revokes

InvRankedBucketSum ==
    totalCred = BucketSumFrom("ranked", 1)

InvCommunityBucketSum ==
    communityCred = BucketSumFrom("community", 1)

InvNonNegativeCred ==
    totalCred >= 0 /\ communityCred >= 0

InvNoGraduateWithOpenChallenge ==
    /\ ~graduatedWithOpenChallenge
    /\ \A s \in Subs : ~(subStatus[s] = "verified" /\ hasOpenChallenge[s])

====
