---- MODULE CnsK8sSecretBootstrapLock ----
\* Models: framework/cns_deploy.py
\*
\* Bounded TLA+ model of out-of-band Kubernetes secret bootstrapping
\* (init_k8s_secrets) and read-only Kubernetes pod secret mounting:
\*   1. Concurrent bootstrap writers must acquire an exclusive advisory lock
\*      (flock / msvcrt) before modifying secret state on disk.
\*   2. An existing secret file is never overwritten unless rotate = TRUE,
\*      which monotonically increments bootstrap_epoch.
\*   3. Running Kubernetes pods mount the secret read-only and never mutate it.
\*
\* In _Fixed.cfg (BuggyMode = FALSE):
\*   - AcquireLock(w) requires lockHolder = "NONE".
\*   - WriteSecretNoRotateOverwrite(w) is disabled.
\*   - PodAttemptMutateSecret(p) is disabled.
\*   - PodMountReadOnly(p) only observes bootstrapEpoch without mutation.
\*
\* In _Buggy.cfg (BuggyMode = TRUE):
\*   - Omits the exclusive lock guard on AcquireLock(w), allows unrotated
\*     overwrites, and allows PodAttemptMutateSecret(p) (modeling a missing
\*     readOnly mount / secret-write RBAC), violating
\*     InvNoConcurrentBootstrapWrite, InvNoUnrotatedOverwrite, and/or
\*     InvPodNeverMutatesSecret.
\*
\* Safety invariants:
\*   1. InvTypeOK
\*   2. InvNoConcurrentBootstrapWrite
\*   3. InvNoUnrotatedOverwrite
\*   4. InvPodNeverMutatesSecret
\*
\* Liveness property (in _Fixed.cfg under weak fairness):
\*   - PropEventuallyLockReleased

EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    Writers,   \* Finite set of out-of-band init-secrets writer processes, e.g. {"w1", "w2"}
    Pods,      \* Finite set of read-only Kubernetes pods, e.g. {"p1", "p2"}
    MaxEpoch,  \* Bounded monotonic bootstrap epoch ceiling, e.g. 2
    BuggyMode  \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

NoneWriter == "NONE"

VARIABLES
    lockHolder,         \* NoneWriter or writer currently holding exclusive flock
    activeWriters,      \* Subset of Writers currently inside write critical section
    secretExists,       \* BOOLEAN: whether secrets.yaml exists on disk
    bootstrapEpoch,     \* 0..MaxEpoch monotonic epoch counter
    secretVersion,      \* 0..MaxEpoch logical secret content version
    unrotatedOverwrite, \* BOOLEAN ghost flag set if existing secret overwritten without rotate
    podMountedEpoch,    \* [Pods -> 0..MaxEpoch] last epoch observed read-only by pod
    podMutatedSecret    \* BOOLEAN ghost flag: always FALSE for read-only pods

vars == <<lockHolder, activeWriters, secretExists, bootstrapEpoch, secretVersion,
          unrotatedOverwrite, podMountedEpoch, podMutatedSecret>>

Init ==
    /\ lockHolder = NoneWriter
    /\ activeWriters = {}
    /\ secretExists = FALSE
    /\ bootstrapEpoch = 0
    /\ secretVersion = 0
    /\ unrotatedOverwrite = FALSE
    /\ podMountedEpoch = [p \in Pods |-> 0]
    /\ podMutatedSecret = FALSE

\* ---------------------------------------------------------------------------
\* Out-of-Band init-secrets Writer Protocol
\* ---------------------------------------------------------------------------

AcquireLock(w) ==
    /\ w \notin activeWriters
    /\ (BuggyMode \/ lockHolder = NoneWriter)
    /\ lockHolder' = IF lockHolder = NoneWriter THEN w ELSE lockHolder
    /\ activeWriters' = activeWriters \cup {w}
    /\ UNCHANGED <<secretExists, bootstrapEpoch, secretVersion,
                   unrotatedOverwrite, podMountedEpoch, podMutatedSecret>>

WriteSecretInitial(w) ==
    /\ w \in activeWriters
    /\ ~secretExists
    /\ bootstrapEpoch < MaxEpoch
    /\ secretExists' = TRUE
    /\ bootstrapEpoch' = bootstrapEpoch + 1
    /\ secretVersion' = bootstrapEpoch + 1
    /\ UNCHANGED <<lockHolder, activeWriters, unrotatedOverwrite,
                   podMountedEpoch, podMutatedSecret>>

WriteSecretRotate(w) ==
    /\ w \in activeWriters
    /\ secretExists
    /\ bootstrapEpoch < MaxEpoch
    /\ bootstrapEpoch' = bootstrapEpoch + 1
    /\ secretVersion' = bootstrapEpoch + 1
    /\ UNCHANGED <<lockHolder, activeWriters, secretExists,
                   unrotatedOverwrite, podMountedEpoch, podMutatedSecret>>

\* Only reachable when BuggyMode = TRUE (models skipping the rotate=TRUE guard).
WriteSecretNoRotateOverwrite(w) ==
    /\ BuggyMode
    /\ w \in activeWriters
    /\ secretExists
    /\ unrotatedOverwrite' = TRUE
    /\ UNCHANGED <<lockHolder, activeWriters, secretExists, bootstrapEpoch,
                   secretVersion, podMountedEpoch, podMutatedSecret>>

ReleaseLock(w) ==
    /\ w \in activeWriters
    /\ activeWriters' = activeWriters \ {w}
    /\ lockHolder' = IF lockHolder = w THEN NoneWriter ELSE lockHolder
    /\ UNCHANGED <<secretExists, bootstrapEpoch, secretVersion,
                   unrotatedOverwrite, podMountedEpoch, podMutatedSecret>>

ReleaseAnyWriter ==
    \E w \in Writers : ReleaseLock(w)

\* ---------------------------------------------------------------------------
\* Read-Only Kubernetes Pod Secret Mount Observation
\* ---------------------------------------------------------------------------

PodMountReadOnly(p) ==
    /\ podMountedEpoch' = [podMountedEpoch EXCEPT ![p] = bootstrapEpoch]
    /\ UNCHANGED <<lockHolder, activeWriters, secretExists, bootstrapEpoch,
                   secretVersion, unrotatedOverwrite, podMutatedSecret>>

\* Only reachable when BuggyMode = TRUE (models missing readOnly mount / secret-write RBAC).
PodAttemptMutateSecret(p) ==
    /\ BuggyMode
    /\ secretExists
    /\ podMutatedSecret' = TRUE
    /\ UNCHANGED <<lockHolder, activeWriters, secretExists, bootstrapEpoch,
                   secretVersion, unrotatedOverwrite, podMountedEpoch>>

Next ==
    \/ (\E w \in Writers :
            AcquireLock(w)
         \/ WriteSecretInitial(w)
         \/ WriteSecretRotate(w)
         \/ WriteSecretNoRotateOverwrite(w)
         \/ ReleaseLock(w))
    \/ (\E p \in Pods :
            PodMountReadOnly(p)
         \/ PodAttemptMutateSecret(p))

Spec == Init /\ [][Next]_vars /\ WF_vars(ReleaseAnyWriter)

\* ---------------------------------------------------------------------------
\* Safety Invariants & Liveness
\* ---------------------------------------------------------------------------

InvTypeOK ==
    /\ lockHolder \in Writers \cup {NoneWriter}
    /\ activeWriters \subseteq Writers
    /\ secretExists \in BOOLEAN
    /\ bootstrapEpoch \in 0..MaxEpoch
    /\ secretVersion \in 0..MaxEpoch
    /\ unrotatedOverwrite \in BOOLEAN
    /\ podMountedEpoch \in [Pods -> 0..MaxEpoch]
    /\ podMutatedSecret \in BOOLEAN

InvNoConcurrentBootstrapWrite ==
    Cardinality(activeWriters) <= 1

InvNoUnrotatedOverwrite ==
    ~unrotatedOverwrite

InvPodNeverMutatesSecret ==
    ~podMutatedSecret

PropEventuallyLockReleased ==
    [](lockHolder # NoneWriter => <>(lockHolder = NoneWriter))

====
