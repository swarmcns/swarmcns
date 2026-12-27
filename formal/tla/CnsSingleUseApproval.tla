---- MODULE CnsSingleUseApproval ----
\* Models: framework/cns_action_policy.py
\*
\* Bounded TLA+ model (#19) of single-use cryptographic approval token consumption
\* under concurrent workers, canonical args_sha256 binding, TTL expiry, and human
\* approval/revocation.
\*
\* Safety invariants enforced:
\*   1. InvAtMostOnceExecution
\*   2. InvExactArgsBinding
\*   3. InvNoExpiredReplay
\*   4. InvHumanOriginRequired
\*   5. InvConsumedMatchesExecutions

EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    Workers,            \* Finite set of concurrent workers, e.g. {"w1", "w2"}
    ArgHashes,          \* Finite set of canonical args SHA-256 digests, e.g. {"h1", "h2"}
    MaxTime,            \* Discrete clock bound, e.g. 2
    AllowBuggyConsume   \* FALSE in _Fixed.cfg (flock atomic consume-once), TRUE in _Buggy.cfg (TOCTOU race)

VARIABLES
    clock,              \* 0..MaxTime: monotonic wall clock
    tokenState,         \* {"pending", "approved", "denied", "consumed"}
    tokenHash,          \* ArgHashes: bound canonical args digest
    tokenExpiry,        \* 0..MaxTime: expiration timestamp when approved
    tokenHumanOrigin,   \* BOOLEAN: TRUE only after human approval
    lockHolder,         \* Workers \cup {"none"}: exclusive flock holder
    workerPhase,        \* [Workers -> {"idle", "checked", "done"}]
    workerHash,         \* [Workers -> ArgHashes]: args digest presented by worker
    executions,         \* 0..Cardinality(Workers) + 1: total times action executed
    execBadHash,        \* BOOLEAN: TRUE if executed with mismatched args_sha256
    execExpired,        \* BOOLEAN: TRUE if executed after TTL expiry
    execUnapproved      \* BOOLEAN: TRUE if executed without human-approved token

vars == <<
    clock, tokenState, tokenHash, tokenExpiry, tokenHumanOrigin,
    lockHolder, workerPhase, workerHash, executions,
    execBadHash, execExpired, execUnapproved
>>

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ clock = 0
    /\ tokenState = "pending"
    /\ tokenHash = "h1"
    /\ tokenExpiry = 1
    /\ tokenHumanOrigin = FALSE
    /\ lockHolder = "none"
    /\ workerPhase = [w \in Workers |-> "idle"]
    /\ workerHash = [w \in Workers |-> "h1"]
    /\ executions = 0
    /\ execBadHash = FALSE
    /\ execExpired = FALSE
    /\ execUnapproved = FALSE

\* ---------------------------------------------------------------------------
\* Human Approval & Revocation Actions
\* ---------------------------------------------------------------------------

ApproveToken ==
    /\ tokenState = "pending"
    /\ lockHolder = "none"
    /\ tokenState' = "approved"
    /\ tokenHumanOrigin' = TRUE
    /\ tokenExpiry' = IF clock + 1 <= MaxTime THEN clock + 1 ELSE MaxTime
    /\ UNCHANGED <<
        clock, tokenHash, lockHolder, workerPhase, workerHash,
        executions, execBadHash, execExpired, execUnapproved
       >>

DenyToken ==
    /\ tokenState \in {"pending", "approved"}
    /\ lockHolder = "none"
    /\ tokenState' = "denied"
    /\ UNCHANGED <<
        clock, tokenHash, tokenExpiry, tokenHumanOrigin,
        lockHolder, workerPhase, workerHash, executions,
        execBadHash, execExpired, execUnapproved
       >>

\* ---------------------------------------------------------------------------
\* Concurrent Worker Actions
\* ---------------------------------------------------------------------------

\* Worker attempts to mutate a single byte of arguments (changing digest to h2).
WorkerTamperArgs(w) ==
    /\ workerPhase[w] = "idle"
    /\ workerHash[w] = "h1"
    /\ workerHash' = [workerHash EXCEPT ![w] = "h2"]
    /\ UNCHANGED <<
        clock, tokenState, tokenHash, tokenExpiry, tokenHumanOrigin,
        lockHolder, workerPhase, executions,
        execBadHash, execExpired, execUnapproved
       >>

\* Fixed protocol: worker acquires exclusive flock BEFORE checking token invariants.
WorkerAcquireAndCheck(w) ==
    /\ ~AllowBuggyConsume
    /\ lockHolder = "none"
    /\ workerPhase[w] = "idle"
    /\ tokenState = "approved"
    /\ tokenHumanOrigin = TRUE
    /\ workerHash[w] = tokenHash
    /\ clock <= tokenExpiry
    /\ lockHolder' = w
    /\ workerPhase' = [workerPhase EXCEPT ![w] = "checked"]
    /\ UNCHANGED <<
        clock, tokenState, tokenHash, tokenExpiry, tokenHumanOrigin,
        workerHash, executions, execBadHash, execExpired, execUnapproved
       >>

\* Fixed protocol: under exclusive flock, re-verify invariants, consume token, execute once, release lock.
WorkerConsumeAndExecute(w) ==
    /\ ~AllowBuggyConsume
    /\ lockHolder = w
    /\ workerPhase[w] = "checked"
    /\ tokenState = "approved"
    /\ tokenHumanOrigin = TRUE
    /\ workerHash[w] = tokenHash
    /\ clock <= tokenExpiry
    /\ tokenState' = "consumed"
    /\ executions' = executions + 1
    /\ lockHolder' = "none"
    /\ workerPhase' = [workerPhase EXCEPT ![w] = "done"]
    /\ UNCHANGED <<
        clock, tokenHash, tokenExpiry, tokenHumanOrigin,
        workerHash, execBadHash, execExpired, execUnapproved
       >>

\* Buggy protocol: check without acquiring flock (TOCTOU race allows double-consume).
BuggyCheckWithoutLock(w) ==
    /\ AllowBuggyConsume
    /\ workerPhase[w] = "idle"
    /\ tokenState = "approved"
    /\ tokenHumanOrigin = TRUE
    /\ workerHash[w] = tokenHash
    /\ clock <= tokenExpiry
    /\ workerPhase' = [workerPhase EXCEPT ![w] = "checked"]
    /\ UNCHANGED <<
        clock, tokenState, tokenHash, tokenExpiry, tokenHumanOrigin,
        lockHolder, workerHash, executions,
        execBadHash, execExpired, execUnapproved
       >>

\* Buggy protocol: execute based on stale pre-check without holding flock or rechecking consumed state.
BuggyExecuteWithoutRecheck(w) ==
    /\ AllowBuggyConsume
    /\ workerPhase[w] = "checked"
    /\ executions < Cardinality(Workers) + 1
    /\ tokenState' = "consumed"
    /\ executions' = executions + 1
    /\ workerPhase' = [workerPhase EXCEPT ![w] = "done"]
    /\ execBadHash' = IF workerHash[w] # tokenHash THEN TRUE ELSE execBadHash
    /\ execExpired' = IF clock > tokenExpiry THEN TRUE ELSE execExpired
    /\ execUnapproved' = IF ~tokenHumanOrigin THEN TRUE ELSE execUnapproved
    /\ UNCHANGED <<
        clock, tokenHash, tokenExpiry, tokenHumanOrigin,
        lockHolder, workerHash
       >>

\* ---------------------------------------------------------------------------
\* Clock & Termination Actions
\* ---------------------------------------------------------------------------

Tick ==
    /\ clock < MaxTime
    /\ lockHolder = "none"
    /\ clock' = clock + 1
    /\ UNCHANGED <<
        tokenState, tokenHash, tokenExpiry, tokenHumanOrigin,
        lockHolder, workerPhase, workerHash, executions,
        execBadHash, execExpired, execUnapproved
       >>

TerminalStutter ==
    /\ lockHolder = "none"
    /\ (tokenState \in {"consumed", "denied"} \/ clock = MaxTime)
    /\ UNCHANGED vars

\* ---------------------------------------------------------------------------
\* Next-State Relation & Specification
\* ---------------------------------------------------------------------------

Next ==
    \/ ApproveToken
    \/ DenyToken
    \/ Tick
    \/ TerminalStutter
    \/ \E w \in Workers :
        \/ WorkerTamperArgs(w)
        \/ WorkerAcquireAndCheck(w)
        \/ WorkerConsumeAndExecute(w)
        \/ BuggyCheckWithoutLock(w)
        \/ BuggyExecuteWithoutRecheck(w)

Spec == Init /\ [][Next]_vars

\* ---------------------------------------------------------------------------
\* Safety Invariants
\* ---------------------------------------------------------------------------

TypeOK ==
    /\ clock \in 0..MaxTime
    /\ tokenState \in {"pending", "approved", "denied", "consumed"}
    /\ tokenHash \in ArgHashes
    /\ tokenExpiry \in 0..MaxTime
    /\ tokenHumanOrigin \in BOOLEAN
    /\ lockHolder \in Workers \cup {"none"}
    /\ workerPhase \in [Workers -> {"idle", "checked", "done"}]
    /\ workerHash \in [Workers -> ArgHashes]
    /\ executions \in 0..(Cardinality(Workers) + 1)
    /\ execBadHash \in BOOLEAN
    /\ execExpired \in BOOLEAN
    /\ execUnapproved \in BOOLEAN

InvAtMostOnceExecution ==
    executions <= 1

InvExactArgsBinding ==
    ~execBadHash

InvNoExpiredReplay ==
    ~execExpired

InvHumanOriginRequired ==
    ~execUnapproved

InvConsumedMatchesExecutions ==
    (executions = 1 => tokenState = "consumed")

====
