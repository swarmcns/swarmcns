---- MODULE CnsPodFailoverFencing ----
\* Models: framework/cns_multipod.py, framework/cns_pods.py
\*
\* Bounded TLA+ model (#22) of SwarmCNS Cloud & Global Multi-Pod Continuous
\* Checkpointing, `SIGTERM` Eviction Flush, Monotonic `pod_epoch` Zombie Fencing,
\* and 4-Phase Zero-Loss Auto-Failover (`cns pod recover`):
\*   1. Continuous incremental carrier checkpointing + immediate `SIGTERM`
\*      preemption flush (`RPO = 0` on `SIGTERM`, `RPO <= 15-30s` on sudden
\*      `SIGKILL` + total local disk wipe).
\*   2. Pod liveness transitions (`HEALTHY -> EVICTING/SUSPECT -> DEAD_FENCED ->
\*      RECOVERED`) after `pod_heartbeat_ttl_s + 60s` clock-skew grace or signed
\*      `SIGTERM_EVICTED` beacon, atomically bumping `carrierPodEpoch (E -> E+1)`
\*      via CAS on the shared carrier.
\*   3. Freeze/thaw zombie rejection: a VM frozen across a partition that thaws
\*      at stale `pod1LocalEpoch < carrierPodEpoch` is deterministically rejected
\*      (`StalePodEpochError`) across shared refs, CAS leases, Cortex sync, and
\*      checkpoints without corrupting the carrier.
\*   4. 4-phase survivor takeover (`cns pod recover`): (1) hydrates verified
\*      carrier checkpoint even after total local disk wipe, (2) reaps
\*      `epoch_E`-bound orphan leases, (3) atomically rebinds orphaned epics 1:1
\*      onto the healthy survivor pod, and (4) hot-resumes from `step-k`.
\*
\* Safety invariants enforced:
\*   - InvZombiePodNeverCorruptsCarrier
\*   - InvZeroVerifiedCheckpointLoss
\*   - InvSingleAuthoritativePodEpoch
\*
\* Inductive invariant:
\*   - IndInv (under IndSpec == IndInv /\ [][Next]_vars)
\*
\* Liveness property (under weak fairness WF):
\*   - LivenessAllOrphanEpicsRecoveredAndResumed: []<>(AllOrphanEpicsRecoveredAndResumed)

EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    MaxSteps,           \* Bounded step count on primary pod, e.g. 2
    MaxEpoch,           \* Bounded CAS epoch ceiling, e.g. 2
    AllowBuggyFailover  \* FALSE in _Fixed.cfg / _IndInv.cfg, TRUE in _Buggy.cfg

Pods == {"pod1", "pod2"}
LivenessStates == {"HEALTHY", "EVICTING", "SUSPECT", "DEAD_FENCED", "RECOVERED"}
FailureModes == {"NONE", "SIGTERM", "DISK_WIPE", "FREEZE"}
RecoverPhases == {"IDLE", "HYDRATED_REAPED", "COMPLETED"}
ZombieOutcomes == {"NONE", "REJECTED", "CORRUPTED"}

VARIABLES
    pod1Liveness,            \* Element of LivenessStates
    failureMode,             \* Element of FailureModes
    pod1LocalEpoch,          \* 1..MaxEpoch: epoch held in pod1 memory
    carrierPodEpoch,         \* 1..MaxEpoch: authoritative CAS pod_epoch on carrier
    pod1LocalStep,           \* 0..MaxSteps: local disk step (0 after disk wipe)
    pod1DiskWiped,           \* BOOLEAN: total local disk wipe occurred on pod1
    pod1ThawedZombie,        \* BOOLEAN: frozen pod1 thawed after partition
    zombieWriteOutcome,      \* Element of ZombieOutcomes
    maxVerifiedFlushedStep,  \* 0..MaxSteps: highest verified step flushed to carrier
    carrierCheckpointStep,   \* 0..MaxSteps: verified checkpoint step on carrier
    evictionBeaconSigned,    \* BOOLEAN: signed SIGTERM_EVICTED beacon recorded
    orphanLeaseActive,       \* BOOLEAN: epoch-1 lease still active on carrier
    epicMounts,              \* SUBSET Pods: authoritative mount bindings for epic
    recoverPhase,            \* Element of RecoverPhases
    survivorHydratedStep,    \* 0..MaxSteps: step OID hydrated by survivor pod2
    resumedOnSurvivor        \* BOOLEAN: survivor pod2 resumed hot from checkpoint

vars == <<
    pod1Liveness, failureMode, pod1LocalEpoch, carrierPodEpoch,
    pod1LocalStep, pod1DiskWiped, pod1ThawedZombie, zombieWriteOutcome,
    maxVerifiedFlushedStep, carrierCheckpointStep, evictionBeaconSigned,
    orphanLeaseActive, epicMounts, recoverPhase, survivorHydratedStep,
    resumedOnSurvivor
>>

\* ---------------------------------------------------------------------------
\* Initial State
\* ---------------------------------------------------------------------------

Init ==
    /\ pod1Liveness = "HEALTHY"
    /\ failureMode = "NONE"
    /\ pod1LocalEpoch = 1
    /\ carrierPodEpoch = 1
    /\ pod1LocalStep = 0
    /\ pod1DiskWiped = FALSE
    /\ pod1ThawedZombie = FALSE
    /\ zombieWriteOutcome = "NONE"
    /\ maxVerifiedFlushedStep = 0
    /\ carrierCheckpointStep = 0
    /\ evictionBeaconSigned = FALSE
    /\ orphanLeaseActive = TRUE
    /\ epicMounts = {"pod1"}
    /\ recoverPhase = "IDLE"
    /\ survivorHydratedStep = 0
    /\ resumedOnSurvivor = FALSE

\* ---------------------------------------------------------------------------
\* Normal Pod1 Execution & Continuous Carrier Checkpointing
\* ---------------------------------------------------------------------------

Pod1AdvanceLocalStep ==
    /\ pod1Liveness = "HEALTHY"
    /\ failureMode = "NONE"
    /\ pod1LocalStep < MaxSteps
    /\ pod1LocalStep' = pod1LocalStep + 1
    /\ UNCHANGED <<
        pod1Liveness, failureMode, pod1LocalEpoch, carrierPodEpoch,
        pod1DiskWiped, pod1ThawedZombie, zombieWriteOutcome,
        maxVerifiedFlushedStep, carrierCheckpointStep, evictionBeaconSigned,
        orphanLeaseActive, epicMounts, recoverPhase, survivorHydratedStep,
        resumedOnSurvivor
       >>

Pod1StreamPeriodicCheckpoint ==
    /\ pod1Liveness = "HEALTHY"
    /\ failureMode = "NONE"
    /\ pod1LocalEpoch = carrierPodEpoch
    /\ pod1LocalStep > carrierCheckpointStep
    /\ carrierCheckpointStep' = pod1LocalStep
    /\ maxVerifiedFlushedStep' = pod1LocalStep
    /\ UNCHANGED <<
        pod1Liveness, failureMode, pod1LocalEpoch, carrierPodEpoch,
        pod1LocalStep, pod1DiskWiped, pod1ThawedZombie, zombieWriteOutcome,
        evictionBeaconSigned, orphanLeaseActive, epicMounts, recoverPhase,
        survivorHydratedStep, resumedOnSurvivor
       >>

\* ---------------------------------------------------------------------------
\* Preemption, Disk Wipe & Freeze Failure Events
\* ---------------------------------------------------------------------------

Pod1SigtermEvictionFlush ==
    /\ pod1Liveness = "HEALTHY"
    /\ failureMode = "NONE"
    /\ pod1LocalEpoch = carrierPodEpoch
    /\ failureMode' = "SIGTERM"
    /\ pod1Liveness' = "EVICTING"
    /\ carrierCheckpointStep' = pod1LocalStep
    /\ maxVerifiedFlushedStep' = pod1LocalStep
    /\ evictionBeaconSigned' = TRUE
    /\ UNCHANGED <<
        pod1LocalEpoch, carrierPodEpoch, pod1LocalStep, pod1DiskWiped,
        pod1ThawedZombie, zombieWriteOutcome, orphanLeaseActive, epicMounts,
        recoverPhase, survivorHydratedStep, resumedOnSurvivor
       >>

Pod1SuddenKillAndDiskWipe ==
    /\ pod1Liveness = "HEALTHY"
    /\ failureMode = "NONE"
    /\ failureMode' = "DISK_WIPE"
    /\ pod1Liveness' = "SUSPECT"
    /\ pod1DiskWiped' = TRUE
    /\ pod1LocalStep' = 0
    /\ UNCHANGED <<
        pod1LocalEpoch, carrierPodEpoch, pod1ThawedZombie, zombieWriteOutcome,
        maxVerifiedFlushedStep, carrierCheckpointStep, evictionBeaconSigned,
        orphanLeaseActive, epicMounts, recoverPhase, survivorHydratedStep,
        resumedOnSurvivor
       >>

Pod1FreezeTimeoutSuspect ==
    /\ pod1Liveness = "HEALTHY"
    /\ failureMode = "NONE"
    /\ failureMode' = "FREEZE"
    /\ pod1Liveness' = "SUSPECT"
    /\ UNCHANGED <<
        pod1LocalEpoch, carrierPodEpoch, pod1LocalStep, pod1DiskWiped,
        pod1ThawedZombie, zombieWriteOutcome, maxVerifiedFlushedStep,
        carrierCheckpointStep, evictionBeaconSigned, orphanLeaseActive,
        epicMounts, recoverPhase, survivorHydratedStep, resumedOnSurvivor
       >>

\* ---------------------------------------------------------------------------
\* Atomic Monotonic `pod_epoch` CAS Fencing & Zombie Rejection
\* ---------------------------------------------------------------------------

FleetFencePodEpochCas ==
    /\ pod1Liveness \in {"EVICTING", "SUSPECT"}
    /\ (evictionBeaconSigned \/ pod1Liveness = "SUSPECT")
    /\ carrierPodEpoch = 1
    /\ carrierPodEpoch < MaxEpoch
    /\ carrierPodEpoch' = carrierPodEpoch + 1
    /\ pod1Liveness' = "DEAD_FENCED"
    /\ UNCHANGED <<
        failureMode, pod1LocalEpoch, pod1LocalStep, pod1DiskWiped,
        pod1ThawedZombie, zombieWriteOutcome, maxVerifiedFlushedStep,
        carrierCheckpointStep, evictionBeaconSigned, orphanLeaseActive,
        epicMounts, recoverPhase, survivorHydratedStep, resumedOnSurvivor
       >>

FrozenVmThawAsZombie ==
    /\ failureMode = "FREEZE"
    /\ pod1Liveness \in {"DEAD_FENCED", "RECOVERED"}
    /\ ~pod1ThawedZombie
    /\ pod1ThawedZombie' = TRUE
    /\ UNCHANGED <<
        pod1Liveness, failureMode, pod1LocalEpoch, carrierPodEpoch,
        pod1LocalStep, pod1DiskWiped, zombieWriteOutcome,
        maxVerifiedFlushedStep, carrierCheckpointStep, evictionBeaconSigned,
        orphanLeaseActive, epicMounts, recoverPhase, survivorHydratedStep,
        resumedOnSurvivor
       >>

ZombieAttemptCarrierWrite ==
    /\ pod1ThawedZombie = TRUE
    /\ zombieWriteOutcome = "NONE"
    /\ pod1LocalEpoch < carrierPodEpoch
    /\ zombieWriteOutcome' = "REJECTED"
    /\ UNCHANGED <<
        pod1Liveness, failureMode, pod1LocalEpoch, carrierPodEpoch,
        pod1LocalStep, pod1DiskWiped, pod1ThawedZombie,
        maxVerifiedFlushedStep, carrierCheckpointStep, evictionBeaconSigned,
        orphanLeaseActive, epicMounts, recoverPhase, survivorHydratedStep,
        resumedOnSurvivor
       >>

\* ---------------------------------------------------------------------------
\* 4-Phase Survivor Failover (`cns pod recover`)
\* ---------------------------------------------------------------------------

SurvivorPhase1HydrateAndPhase2Reap ==
    /\ pod1Liveness = "DEAD_FENCED"
    /\ carrierPodEpoch > pod1LocalEpoch
    /\ recoverPhase = "IDLE"
    /\ survivorHydratedStep' = carrierCheckpointStep
    /\ orphanLeaseActive' = FALSE
    /\ recoverPhase' = "HYDRATED_REAPED"
    /\ UNCHANGED <<
        pod1Liveness, failureMode, pod1LocalEpoch, carrierPodEpoch,
        pod1LocalStep, pod1DiskWiped, pod1ThawedZombie, zombieWriteOutcome,
        maxVerifiedFlushedStep, carrierCheckpointStep, evictionBeaconSigned,
        epicMounts, resumedOnSurvivor
       >>

SurvivorPhase3RebindAndPhase4HotResume ==
    /\ pod1Liveness = "DEAD_FENCED"
    /\ carrierPodEpoch > pod1LocalEpoch
    /\ recoverPhase = "HYDRATED_REAPED"
    /\ ~orphanLeaseActive
    /\ epicMounts' = {"pod2"}
    /\ resumedOnSurvivor' = TRUE
    /\ pod1Liveness' = "RECOVERED"
    /\ recoverPhase' = "COMPLETED"
    /\ UNCHANGED <<
        failureMode, pod1LocalEpoch, carrierPodEpoch, pod1LocalStep,
        pod1DiskWiped, pod1ThawedZombie, zombieWriteOutcome,
        maxVerifiedFlushedStep, carrierCheckpointStep, evictionBeaconSigned,
        orphanLeaseActive, survivorHydratedStep
       >>

\* ---------------------------------------------------------------------------
\* Buggy Variants (Enabled ONLY when AllowBuggyFailover = TRUE)
\* ---------------------------------------------------------------------------

BuggyZombieUnfencedWrite ==
    /\ AllowBuggyFailover
    /\ pod1ThawedZombie = TRUE
    /\ zombieWriteOutcome = "NONE"
    \* Accepts write from thawed zombie at stale pod1LocalEpoch < carrierPodEpoch
    /\ zombieWriteOutcome' = "CORRUPTED"
    /\ carrierCheckpointStep' = 0
    /\ UNCHANGED <<
        pod1Liveness, failureMode, pod1LocalEpoch, carrierPodEpoch,
        pod1LocalStep, pod1DiskWiped, pod1ThawedZombie,
        maxVerifiedFlushedStep, evictionBeaconSigned, orphanLeaseActive,
        epicMounts, recoverPhase, survivorHydratedStep, resumedOnSurvivor
       >>

BuggyHijackWithoutEpochFence ==
    /\ AllowBuggyFailover
    /\ pod1Liveness = "SUSPECT"
    \* Binds survivor pod2 without bumping carrierPodEpoch or reaping orphan lease
    /\ epicMounts' = {"pod1", "pod2"}
    /\ resumedOnSurvivor' = TRUE
    /\ UNCHANGED <<
        pod1Liveness, failureMode, pod1LocalEpoch, carrierPodEpoch,
        pod1LocalStep, pod1DiskWiped, pod1ThawedZombie, zombieWriteOutcome,
        maxVerifiedFlushedStep, carrierCheckpointStep, evictionBeaconSigned,
        orphanLeaseActive, recoverPhase, survivorHydratedStep
       >>

TerminalStutter ==
    /\ ((pod1Liveness = "HEALTHY" /\ failureMode = "NONE")
        \/ recoverPhase = "COMPLETED")
    /\ UNCHANGED vars

\* ---------------------------------------------------------------------------
\* Next-State Relation & Fair Specification
\* ---------------------------------------------------------------------------

Next ==
    \/ Pod1AdvanceLocalStep
    \/ Pod1StreamPeriodicCheckpoint
    \/ Pod1SigtermEvictionFlush
    \/ Pod1SuddenKillAndDiskWipe
    \/ Pod1FreezeTimeoutSuspect
    \/ FleetFencePodEpochCas
    \/ FrozenVmThawAsZombie
    \/ ZombieAttemptCarrierWrite
    \/ SurvivorPhase1HydrateAndPhase2Reap
    \/ SurvivorPhase3RebindAndPhase4HotResume
    \/ BuggyZombieUnfencedWrite
    \/ BuggyHijackWithoutEpochFence
    \/ TerminalStutter

Fairness ==
    /\ WF_vars(FleetFencePodEpochCas)
    /\ WF_vars(SurvivorPhase1HydrateAndPhase2Reap)
    /\ WF_vars(SurvivorPhase3RebindAndPhase4HotResume)

Spec == Init /\ [][Next]_vars /\ Fairness

\* ---------------------------------------------------------------------------
\* Type Invariant, Safety Invariants, Inductive Invariant & Liveness
\* ---------------------------------------------------------------------------

TypeOK ==
    /\ pod1Liveness \in LivenessStates
    /\ failureMode \in FailureModes
    /\ pod1LocalEpoch \in 1..MaxEpoch
    /\ carrierPodEpoch \in 1..MaxEpoch
    /\ pod1LocalStep \in 0..MaxSteps
    /\ pod1DiskWiped \in BOOLEAN
    /\ pod1ThawedZombie \in BOOLEAN
    /\ zombieWriteOutcome \in ZombieOutcomes
    /\ maxVerifiedFlushedStep \in 0..MaxSteps
    /\ carrierCheckpointStep \in 0..MaxSteps
    /\ evictionBeaconSigned \in BOOLEAN
    /\ orphanLeaseActive \in BOOLEAN
    /\ epicMounts \in SUBSET Pods
    /\ recoverPhase \in RecoverPhases
    /\ survivorHydratedStep \in 0..MaxSteps
    /\ resumedOnSurvivor \in BOOLEAN

InvZombiePodNeverCorruptsCarrier ==
    /\ zombieWriteOutcome # "CORRUPTED"
    /\ (pod1ThawedZombie => pod1LocalEpoch < carrierPodEpoch)

InvZeroVerifiedCheckpointLoss ==
    /\ carrierCheckpointStep >= maxVerifiedFlushedStep
    /\ (resumedOnSurvivor => survivorHydratedStep >= maxVerifiedFlushedStep)

InvSingleAuthoritativePodEpoch ==
    /\ Cardinality(epicMounts) = 1
    /\ pod1LocalEpoch <= carrierPodEpoch
    /\ ("pod2" \in epicMounts =>
          /\ carrierPodEpoch > pod1LocalEpoch
          /\ ~orphanLeaseActive
          /\ pod1Liveness = "RECOVERED")

Safety ==
    /\ InvZombiePodNeverCorruptsCarrier
    /\ InvZeroVerifiedCheckpointLoss
    /\ InvSingleAuthoritativePodEpoch

IndInv ==
    /\ TypeOK
    /\ Safety
    /\ pod1LocalEpoch = 1
    /\ carrierCheckpointStep = maxVerifiedFlushedStep
    /\ ((failureMode = "NONE") <=> (pod1Liveness = "HEALTHY"))
    /\ ((pod1Liveness = "EVICTING") => (failureMode = "SIGTERM" /\ evictionBeaconSigned = TRUE))
    /\ ((evictionBeaconSigned = TRUE) <=> (failureMode = "SIGTERM"))
    /\ ((pod1DiskWiped = TRUE) <=> (failureMode = "DISK_WIPE"))
    /\ ((pod1DiskWiped = TRUE) => (pod1LocalStep = 0))
    /\ ((failureMode = "NONE") => (pod1LocalStep >= maxVerifiedFlushedStep))
    /\ ((pod1Liveness \in {"HEALTHY", "EVICTING", "SUSPECT"}) <=> (carrierPodEpoch = 1))
    /\ ((pod1Liveness \in {"DEAD_FENCED", "RECOVERED"}) <=> (carrierPodEpoch = MaxEpoch))
    /\ ((pod1ThawedZombie = TRUE) => (failureMode = "FREEZE" /\ pod1Liveness \in {"DEAD_FENCED", "RECOVERED"}))
    /\ (zombieWriteOutcome \in {"NONE", "REJECTED"})
    /\ ((zombieWriteOutcome = "REJECTED") => (pod1ThawedZombie = TRUE))
    /\ ((recoverPhase = "IDLE") =>
          /\ pod1Liveness # "RECOVERED"
          /\ orphanLeaseActive = TRUE
          /\ epicMounts = {"pod1"}
          /\ resumedOnSurvivor = FALSE
          /\ survivorHydratedStep = 0)
    /\ ((recoverPhase = "HYDRATED_REAPED") =>
          /\ pod1Liveness = "DEAD_FENCED"
          /\ orphanLeaseActive = FALSE
          /\ epicMounts = {"pod1"}
          /\ resumedOnSurvivor = FALSE
          /\ survivorHydratedStep = maxVerifiedFlushedStep)
    /\ ((recoverPhase = "COMPLETED") <=> (pod1Liveness = "RECOVERED"))
    /\ ((recoverPhase = "COMPLETED") =>
          /\ orphanLeaseActive = FALSE
          /\ epicMounts = {"pod2"}
          /\ resumedOnSurvivor = TRUE
          /\ survivorHydratedStep = maxVerifiedFlushedStep)

IndSpec == IndInv /\ [][Next]_vars

IsEpicOrphaned ==
    /\ "pod1" \in epicMounts
    /\ pod1Liveness # "HEALTHY"

AllOrphanEpicsRecoveredAndResumed ==
    /\ ~IsEpicOrphaned
    /\ (failureMode # "NONE" =>
          /\ pod1Liveness = "RECOVERED"
          /\ recoverPhase = "COMPLETED"
          /\ epicMounts = {"pod2"}
          /\ ~orphanLeaseActive
          /\ survivorHydratedStep = maxVerifiedFlushedStep
          /\ resumedOnSurvivor = TRUE)

LivenessAllOrphanEpicsRecoveredAndResumed ==
    []<>(AllOrphanEpicsRecoveredAndResumed)

====
