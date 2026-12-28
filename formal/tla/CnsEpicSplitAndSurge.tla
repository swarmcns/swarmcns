---- MODULE CnsEpicSplitAndSurge ----
\* Models: framework/cns_epic_split.py
\*
\* Bounded TLA+ model (#21) of SwarmCNS 2-phase crash-safe `cns epic split`
\* racing concurrent worker claims and Split-Before-Surge reallocation:
\*   1. Crash-safe 2-phase split (`IDLE -> QUIESCING -> COPIED_VERIFIED ->
\*      TOMBSTONED -> COMMITTED` with `.splitting_to.json` fence and
\*      tombstone-before-CAS cutover, or fail-closed `ROLLED_BACK` on active
\*      lease / pre-CAS fault).
\*   2. Single-authoritative-mount ownership (#107 / #108): distinct child
\*      epics (`E_DST1`, `E_DST2`) each bind 1:1 to a single pod mount, never
\*      binding one epic across multiple authoritative mounts.
\*   3. Split-Before-Surge reallocation: critical `<1%` ETA surge shifts
\*      capacity across sharded child sub-pods strictly after 1:1 split
\*      commit; buggy mode either binds one epic across two surge mounts or
\*      cuts over before writing `status: moved` tombstones (allowing
\*      split-brain worker claims across `E_SRC` and `E_DST1`).
\*
\* Safety invariants enforced:
\*   - InvSingleAuthoritativeMountPerEpic
\*   - InvNoSplitBrainClaimAcrossMovedTombstone
\*
\* Inductive invariant:
\*   - IndInv (under IndSpec == IndInv /\ [][Next]_vars)
\*
\* Liveness property (under weak fairness WF):
\*   - LivenessSplitTerminates: []<>(splitPhase \in {"COMMITTED", "ROLLED_BACK"})

EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    Workers,          \* Finite set of concurrent workers, e.g. {"w1", "w2"}
    MaxSurgePods,     \* Target virtual sub-pod count on surge, e.g. 2
    AllowBuggySplit   \* FALSE in _Fixed.cfg / _IndInv.cfg, TRUE in _Buggy.cfg

ChildEpics == {"E_DST1", "E_DST2"}
AllEpics == {"E_SRC"} \cup ChildEpics
Mounts == {"M_SRC", "M_POD1", "M_POD2"}
SplitPhases == {"IDLE", "QUIESCING", "COPIED_VERIFIED", "TOMBSTONED", "COMMITTED", "ROLLED_BACK"}
SurgeStates == {"NORMAL", "BOTTLENECK_DETECTED", "SHARDED_SURGE"}
ClaimTargets == {"NONE"} \cup AllEpics

ChildTargetMount(e) ==
    IF e = "E_DST1" THEN "M_POD1" ELSE "M_POD2"

VARIABLES
    splitPhase,           \* Element of SplitPhases
    splittingLockActive,  \* BOOLEAN: .splitting_to.json active quiesce fence on E_SRC
    srcTombstoned,        \* BOOLEAN: status: moved tombstones committed on E_SRC before CAS
    epicMounts,           \* [AllEpics -> SUBSET Mounts]: authoritative mount bindings
    workerClaim,          \* [Workers -> ClaimTargets]: active worker card claims
    surgeState,           \* Element of SurgeStates
    surgeSubPods          \* 0..MaxSurgePods: allocated surge sub-pods

vars == <<
    splitPhase, splittingLockActive, srcTombstoned,
    epicMounts, workerClaim, surgeState, surgeSubPods
>>

Sym == Permutations(Workers)

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ splitPhase = "IDLE"
    /\ splittingLockActive = FALSE
    /\ srcTombstoned = FALSE
    /\ epicMounts = [e \in AllEpics |-> IF e = "E_SRC" THEN {"M_SRC"} ELSE {}]
    /\ workerClaim = [w \in Workers |-> "NONE"]
    /\ surgeState = "NORMAL"
    /\ surgeSubPods = 0

\* ---------------------------------------------------------------------------
\* Worker Claim & Release Actions (Racing 2-Phase Epic Split)
\* ---------------------------------------------------------------------------

WorkerClaimSrc(w) ==
    /\ w \in Workers
    /\ workerClaim[w] = "NONE"
    /\ ~splittingLockActive
    /\ ~srcTombstoned
    /\ (\A u \in Workers : workerClaim[u] # "E_SRC")
    /\ workerClaim' = [workerClaim EXCEPT ![w] = "E_SRC"]
    /\ UNCHANGED <<
        splitPhase, splittingLockActive, srcTombstoned,
        epicMounts, surgeState, surgeSubPods
       >>

WorkerClaimChild(w, c) ==
    /\ w \in Workers
    /\ c \in ChildEpics
    /\ workerClaim[w] = "NONE"
    /\ splitPhase = "COMMITTED"
    /\ epicMounts[c] # {}
    /\ (\A u \in Workers : workerClaim[u] # c)
    /\ workerClaim' = [workerClaim EXCEPT ![w] = c]
    /\ UNCHANGED <<
        splitPhase, splittingLockActive, srcTombstoned,
        epicMounts, surgeState, surgeSubPods
       >>

WorkerRelease(w) ==
    /\ w \in Workers
    /\ workerClaim[w] # "NONE"
    /\ workerClaim' = [workerClaim EXCEPT ![w] = "NONE"]
    /\ UNCHANGED <<
        splitPhase, splittingLockActive, srcTombstoned,
        epicMounts, surgeState, surgeSubPods
       >>

\* ---------------------------------------------------------------------------
\* 2-Phase Crash-Safe `cns epic split` Lifecycle
\* ---------------------------------------------------------------------------

InitiateSplitAttempt ==
    /\ splitPhase = "IDLE"
    /\ IF (\A w \in Workers : workerClaim[w] # "E_SRC") THEN
           \* Zero active leases on E_SRC: acquire mutex & write .splitting_to.json fence
           /\ splitPhase' = "QUIESCING"
           /\ splittingLockActive' = TRUE
           /\ UNCHANGED <<srcTombstoned, epicMounts, workerClaim, surgeState, surgeSubPods>>
       ELSE
           \* Active worker lease on E_SRC: fail-closed (deny_active_lease_or_split_journal)
           /\ splitPhase' = "ROLLED_BACK"
           /\ splittingLockActive' = FALSE
           /\ UNCHANGED <<srcTombstoned, epicMounts, workerClaim, surgeState, surgeSubPods>>

CopyAndVerifyChildren ==
    /\ splitPhase = "QUIESCING"
    /\ splittingLockActive = TRUE
    /\ splitPhase' = "COPIED_VERIFIED"
    /\ UNCHANGED <<
        splittingLockActive, srcTombstoned,
        epicMounts, workerClaim, surgeState, surgeSubPods
       >>

WriteMovedTombstonesBeforeCas ==
    /\ splitPhase = "COPIED_VERIFIED"
    /\ splittingLockActive = TRUE
    /\ srcTombstoned' = TRUE
    /\ splitPhase' = "TOMBSTONED"
    /\ UNCHANGED <<
        splittingLockActive, epicMounts, workerClaim, surgeState, surgeSubPods
       >>

AtomicConfigCasCommit ==
    /\ splitPhase = "TOMBSTONED"
    /\ splittingLockActive = TRUE
    /\ srcTombstoned = TRUE
    /\ epicMounts' = [e \in AllEpics |->
        IF e = "E_SRC" THEN {"M_SRC"}
        ELSE {ChildTargetMount(e)}]
    /\ splittingLockActive' = FALSE
    /\ splitPhase' = "COMMITTED"
    /\ UNCHANGED <<srcTombstoned, workerClaim, surgeState, surgeSubPods>>

AbortBeforeCutover ==
    /\ splitPhase \in {"QUIESCING", "COPIED_VERIFIED"}
    /\ splitPhase' = "ROLLED_BACK"
    /\ splittingLockActive' = FALSE
    /\ srcTombstoned' = FALSE
    /\ UNCHANGED <<epicMounts, workerClaim, surgeState, surgeSubPods>>

\* ---------------------------------------------------------------------------
\* Split-Before-Surge Reallocation (<1% ETA Critical Bottleneck)
\* ---------------------------------------------------------------------------

DetectBottleneckSurge ==
    /\ surgeState = "NORMAL"
    /\ surgeState' = "BOTTLENECK_DETECTED"
    /\ UNCHANGED <<
        splitPhase, splittingLockActive, srcTombstoned,
        epicMounts, workerClaim, surgeSubPods
       >>

SplitBeforeSurgeAllocate ==
    /\ surgeState = "BOTTLENECK_DETECTED"
    /\ splitPhase = "COMMITTED"
    /\ surgeState' = "SHARDED_SURGE"
    /\ surgeSubPods' = MaxSurgePods
    /\ UNCHANGED <<
        splitPhase, splittingLockActive, srcTombstoned,
        epicMounts, workerClaim
       >>

\* ---------------------------------------------------------------------------
\* Buggy Variants (Enabled ONLY when AllowBuggySplit = TRUE)
\* ---------------------------------------------------------------------------

BuggyCutoverWithoutTombstone ==
    /\ AllowBuggySplit
    /\ splitPhase = "IDLE"
    \* Cuts over child mounts without .splitting_to.json fence or moved tombstones
    /\ splitPhase' = "COMMITTED"
    /\ splittingLockActive' = FALSE
    /\ srcTombstoned' = FALSE
    /\ epicMounts' = [e \in AllEpics |->
        IF e = "E_SRC" THEN {"M_SRC"}
        ELSE {ChildTargetMount(e)}]
    /\ UNCHANGED <<workerClaim, surgeState, surgeSubPods>>

BuggyMultiMountSurgeWithoutSplit ==
    /\ AllowBuggySplit
    /\ surgeState = "BOTTLENECK_DETECTED"
    \* Violates #107/#108 by binding E_SRC across multiple surge pod mounts
    /\ epicMounts' = [epicMounts EXCEPT !["E_SRC"] = {"M_POD1", "M_POD2"}]
    /\ surgeState' = "SHARDED_SURGE"
    /\ surgeSubPods' = MaxSurgePods
    /\ UNCHANGED <<
        splitPhase, splittingLockActive, srcTombstoned, workerClaim
       >>

TerminalStutter ==
    /\ splitPhase \in {"COMMITTED", "ROLLED_BACK"}
    /\ UNCHANGED vars

\* ---------------------------------------------------------------------------
\* Next-State Relation & Fair Specification
\* ---------------------------------------------------------------------------

Next ==
    \/ (\E w \in Workers : WorkerClaimSrc(w))
    \/ (\E w \in Workers, c \in ChildEpics : WorkerClaimChild(w, c))
    \/ (\E w \in Workers : WorkerRelease(w))
    \/ InitiateSplitAttempt
    \/ CopyAndVerifyChildren
    \/ WriteMovedTombstonesBeforeCas
    \/ AtomicConfigCasCommit
    \/ AbortBeforeCutover
    \/ DetectBottleneckSurge
    \/ SplitBeforeSurgeAllocate
    \/ BuggyCutoverWithoutTombstone
    \/ BuggyMultiMountSurgeWithoutSplit
    \/ TerminalStutter

Fairness ==
    /\ WF_vars(InitiateSplitAttempt)
    /\ WF_vars(CopyAndVerifyChildren)
    /\ WF_vars(WriteMovedTombstonesBeforeCas)
    /\ WF_vars(AtomicConfigCasCommit)

Spec == Init /\ [][Next]_vars /\ Fairness

\* ---------------------------------------------------------------------------
\* Type Invariant, Safety Invariants, Inductive Invariant & Liveness
\* ---------------------------------------------------------------------------

TypeOK ==
    /\ splitPhase \in SplitPhases
    /\ splittingLockActive \in BOOLEAN
    /\ srcTombstoned \in BOOLEAN
    /\ epicMounts \in [AllEpics -> SUBSET Mounts]
    /\ workerClaim \in [Workers -> ClaimTargets]
    /\ surgeState \in SurgeStates
    /\ surgeSubPods \in 0..MaxSurgePods

InvSingleAuthoritativeMountPerEpic ==
    /\ \A e \in AllEpics : Cardinality(epicMounts[e]) <= 1
    /\ epicMounts["E_SRC"] = {"M_SRC"}
    /\ (splitPhase = "COMMITTED" =>
          /\ epicMounts["E_DST1"] = {"M_POD1"}
          /\ epicMounts["E_DST2"] = {"M_POD2"}
          /\ epicMounts["E_DST1"] \cap epicMounts["E_DST2"] = {})
    /\ (splitPhase # "COMMITTED" =>
          /\ epicMounts["E_DST1"] = {}
          /\ epicMounts["E_DST2"] = {})

InvNoSplitBrainClaimAcrossMovedTombstone ==
    /\ ~((\E w1 \in Workers : workerClaim[w1] = "E_SRC")
         /\ (\E w2 \in Workers : workerClaim[w2] \in ChildEpics))
    /\ ((srcTombstoned \/ splitPhase = "COMMITTED") =>
          (\A w \in Workers : workerClaim[w] # "E_SRC"))
    /\ \A w1, w2 \in Workers :
          (w1 # w2 /\ workerClaim[w1] # "NONE") => workerClaim[w1] # workerClaim[w2]

Safety ==
    /\ InvSingleAuthoritativeMountPerEpic
    /\ InvNoSplitBrainClaimAcrossMovedTombstone

IndInv ==
    /\ TypeOK
    /\ Safety
    /\ (splittingLockActive <=> splitPhase \in {"QUIESCING", "COPIED_VERIFIED", "TOMBSTONED"})
    /\ (srcTombstoned <=> splitPhase \in {"TOMBSTONED", "COMMITTED"})
    /\ (splitPhase \in {"QUIESCING", "COPIED_VERIFIED", "TOMBSTONED", "COMMITTED"} =>
          (\A w \in Workers : workerClaim[w] # "E_SRC"))
    /\ ((\E w \in Workers : workerClaim[w] \in ChildEpics) => splitPhase = "COMMITTED")
    /\ ((surgeState = "SHARDED_SURGE") => (splitPhase = "COMMITTED" /\ surgeSubPods = MaxSurgePods))
    /\ ((surgeState # "SHARDED_SURGE") => (surgeSubPods = 0))

IndSpec == IndInv /\ [][Next]_vars

LivenessSplitTerminates == []<>(splitPhase \in {"COMMITTED", "ROLLED_BACK"})

====
