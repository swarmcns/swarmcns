---- MODULE CnsSharedRuntimeLock ----
\* Models: framework/cns_selforg.py, scripts/install_global.py
\*
\* Bounded TLA+ model of:
\*   1. Shared global runtime upgrade lock across multiple sibling repositories
\*      (~/.cns/shared_runtime.lock + check_sibling_runtime_busy).
\*   2. Mode 2/Mode 3 pluggable fleet coordinator scope registration
\*      (~/.cns/fleet_owners.json + ERR_DUPLICATE_COORDINATOR_CONFLICT).
\*
\* In _Fixed.cfg (AllowBuggy = FALSE):
\*   - StartUpgrade(r) acquires the shared runtime lock ONLY when no other
\*     sibling repository is active and no upgrade is already in progress.
\*   - StartRepoSession(r) starts work ONLY when no global runtime upgrade
\*     holds the lock.
\*   - RegisterCoordinator(c, S) registers live scope S ONLY when S is strictly
\*     disjoint from every other live coordinator's scope.
\*
\* In _Buggy.cfg (AllowBuggy = TRUE):
\*   - Omits the sibling-busy / lock guard on StartUpgrade(r) and the disjoint
\*     scope guard on RegisterCoordinator(c, S), violating safety invariants.
\*
\* Safety invariants:
\*   1. InvTypeOK
\*   2. InvNoUpgradeWhileSiblingActive
\*   3. InvNoOverlappingLiveCoordinators
\*
\* Liveness property (in _Fixed.cfg under weak fairness):
\*   - PropEventuallyLockReleased

EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    Repos,        \* Finite set of sibling repository slugs, e.g. {"r1", "r2"}
    Coordinators, \* Finite set of fleet coordinator ids, e.g. {"c1", "c2"}
    AllowBuggy    \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

NoneRepo == "NONE"

VARIABLES
    upgradingRepo, \* NoneRepo or the repo currently holding shared_runtime.lock
    repoActive,    \* [Repos -> BOOLEAN]
    coordLive,     \* [Coordinators -> BOOLEAN]
    coordScopes    \* [Coordinators -> SUBSET Repos]

vars == <<upgradingRepo, repoActive, coordLive, coordScopes>>

NonEmptyScopes == (SUBSET Repos) \ {{}}

Init ==
    /\ upgradingRepo = NoneRepo
    /\ repoActive = [r \in Repos |-> FALSE]
    /\ coordLive = [c \in Coordinators |-> FALSE]
    /\ coordScopes = [c \in Coordinators |-> {}]

\* ---------------------------------------------------------------------------
\* Sibling Repository Session Lifecycle
\* ---------------------------------------------------------------------------

StartRepoSession(r) ==
    /\ ~repoActive[r]
    /\ (AllowBuggy \/ upgradingRepo = NoneRepo)
    /\ repoActive' = [repoActive EXCEPT ![r] = TRUE]
    /\ UNCHANGED <<upgradingRepo, coordLive, coordScopes>>

StopRepoSession(r) ==
    /\ repoActive[r]
    /\ repoActive' = [repoActive EXCEPT ![r] = FALSE]
    /\ UNCHANGED <<upgradingRepo, coordLive, coordScopes>>

\* ---------------------------------------------------------------------------
\* Shared Global Runtime Upgrade Lock Protocol
\* ---------------------------------------------------------------------------

StartUpgrade(r) ==
    /\ upgradingRepo = NoneRepo
    /\ (AllowBuggy \/ (\A s \in Repos : s = r \/ ~repoActive[s]))
    /\ upgradingRepo' = r
    /\ UNCHANGED <<repoActive, coordLive, coordScopes>>

FinishUpgrade(r) ==
    /\ upgradingRepo = r
    /\ upgradingRepo' = NoneRepo
    /\ UNCHANGED <<repoActive, coordLive, coordScopes>>

FinishAnyUpgrade ==
    \E r \in Repos : FinishUpgrade(r)

\* ---------------------------------------------------------------------------
\* Fleet Coordinator Scope Registration (Mode 2 vs Mode 3 Conflict Guard)
\* ---------------------------------------------------------------------------

RegisterCoordinator(c, S) ==
    /\ ~coordLive[c]
    /\ S \in NonEmptyScopes
    /\ (AllowBuggy \/
        (\A c2 \in Coordinators :
            (c2 = c \/ ~coordLive[c2]) \/ (coordScopes[c2] \cap S = {})))
    /\ coordLive' = [coordLive EXCEPT ![c] = TRUE]
    /\ coordScopes' = [coordScopes EXCEPT ![c] = S]
    /\ UNCHANGED <<upgradingRepo, repoActive>>

UnregisterCoordinator(c) ==
    /\ coordLive[c]
    /\ coordLive' = [coordLive EXCEPT ![c] = FALSE]
    /\ coordScopes' = [coordScopes EXCEPT ![c] = {}]
    /\ UNCHANGED <<upgradingRepo, repoActive>>

Next ==
    \/ (\E r \in Repos :
            StartRepoSession(r)
         \/ StopRepoSession(r)
         \/ StartUpgrade(r)
         \/ FinishUpgrade(r))
    \/ (\E c \in Coordinators, S \in NonEmptyScopes :
            RegisterCoordinator(c, S))
    \/ (\E c \in Coordinators :
            UnregisterCoordinator(c))

Spec == Init /\ [][Next]_vars /\ WF_vars(FinishAnyUpgrade)

\* ---------------------------------------------------------------------------
\* Safety Invariants & Liveness
\* ---------------------------------------------------------------------------

InvTypeOK ==
    /\ upgradingRepo \in Repos \cup {NoneRepo}
    /\ repoActive \in [Repos -> BOOLEAN]
    /\ coordLive \in [Coordinators -> BOOLEAN]
    /\ coordScopes \in [Coordinators -> SUBSET Repos]

InvNoUpgradeWhileSiblingActive ==
    upgradingRepo # NoneRepo =>
        \A s \in Repos : s = upgradingRepo \/ ~repoActive[s]

InvNoOverlappingLiveCoordinators ==
    \A c1, c2 \in Coordinators :
        (c1 # c2 /\ coordLive[c1] /\ coordLive[c2]) =>
            (coordScopes[c1] \cap coordScopes[c2] = {})

PropEventuallyLockReleased ==
    [](upgradingRepo # NoneRepo => <>(upgradingRepo = NoneRepo))

====
