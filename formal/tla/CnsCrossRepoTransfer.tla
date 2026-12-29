---- MODULE CnsCrossRepoTransfer ----
\* Models: framework/cns_storage_relocate.py
\*
\* Bounded TLA+ model of two-repository cross-CNS transfer crash-recovery,
\* parity barrier, source-shred irreversibility, rollback, and concurrent
\* claimers:
\*   1. Source artifacts are NEVER mutated, tombstoned, or shredded until
\*      100% SHA-256 destination readback parity is verified (`PARITY_VERIFIED`).
\*   2. Active claims on source or destination block transfer cutover (`InvNoSplitBrainActiveOwner`).
\*   3. Any crash prior to `SRC_SHREDDED` rolls back cleanly to pre-action state
\*      or resumes idempotently without losing source data (`InvNoSourceLossOnPartialFailure`).
\*   4. Under `shredSource = TRUE`, leaving a plaintext/source tombstone pointing
\*      to the destination is forbidden (`InvNoDanglingOrLeakyTombstoneAfterShred`).
\*
\* Buggy mode (`AllowBuggyRace = TRUE`) allows mutating/shredding source before
\* parity verification or leaving a tombstone alongside source shredding.

EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    AllowBuggyRace   \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

Phases == {
    "PREFLIGHT",
    "BACKUP_VERIFIED",
    "QUIESCED",
    "DST_WRITTEN",
    "PARITY_VERIFIED",
    "LINKS_UPDATED",
    "SRC_CLEANED",
    "SRC_SHREDDED",
    "FINALIZED",
    "ROLLED_BACK"
}

VARIABLES
    phase,
    shredSource,
    srcAlive,
    dstVerified,
    srcTombstoneWritten,
    srcClaimActive,
    dstClaimActive,
    crashed,
    backupReady,
    sourceLostViolation,
    splitBrainViolation,
    leakyTombstoneViolation

vars == <<
    phase, shredSource, srcAlive, dstVerified, srcTombstoneWritten,
    srcClaimActive, dstClaimActive, crashed, backupReady,
    sourceLostViolation, splitBrainViolation, leakyTombstoneViolation
>>

Init ==
    /\ phase = "PREFLIGHT"
    /\ shredSource \in {FALSE, TRUE}
    /\ srcAlive = TRUE
    /\ dstVerified = FALSE
    /\ srcTombstoneWritten = FALSE
    /\ srcClaimActive \in {FALSE, TRUE}
    /\ dstClaimActive \in {FALSE, TRUE}
    /\ crashed = FALSE
    /\ backupReady = FALSE
    /\ sourceLostViolation = FALSE
    /\ splitBrainViolation = FALSE
    /\ leakyTombstoneViolation = FALSE

\* External claim toggles only before quiesce or after terminal state.
ReleaseClaims ==
    /\ phase = "PREFLIGHT"
    /\ (srcClaimActive \/ dstClaimActive)
    /\ srcClaimActive' = FALSE
    /\ dstClaimActive' = FALSE
    /\ UNCHANGED <<phase, shredSource, srcAlive, dstVerified, srcTombstoneWritten,
                   crashed, backupReady, sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

StepBackup ==
    /\ phase = "PREFLIGHT"
    /\ ~crashed
    /\ ~srcClaimActive /\ ~dstClaimActive
    /\ phase' = "BACKUP_VERIFIED"
    /\ backupReady' = TRUE
    /\ UNCHANGED <<shredSource, srcAlive, dstVerified, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, crashed,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

StepQuiesce ==
    /\ phase = "BACKUP_VERIFIED"
    /\ ~crashed
    /\ ~srcClaimActive /\ ~dstClaimActive
    /\ phase' = "QUIESCED"
    /\ UNCHANGED <<shredSource, srcAlive, dstVerified, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, crashed, backupReady,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

StepWriteDst ==
    /\ phase = "QUIESCED"
    /\ ~crashed
    /\ phase' = "DST_WRITTEN"
    /\ UNCHANGED <<shredSource, srcAlive, dstVerified, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, crashed, backupReady,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

StepVerifyParity ==
    /\ phase = "DST_WRITTEN"
    /\ ~crashed
    /\ phase' = "PARITY_VERIFIED"
    /\ dstVerified' = TRUE
    /\ UNCHANGED <<shredSource, srcAlive, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, crashed, backupReady,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

StepUpdateLinks ==
    /\ phase = "PARITY_VERIFIED"
    /\ ~crashed
    /\ phase' = "LINKS_UPDATED"
    /\ srcTombstoneWritten' = IF shredSource THEN FALSE ELSE TRUE
    /\ UNCHANGED <<shredSource, srcAlive, dstVerified,
                   srcClaimActive, dstClaimActive, crashed, backupReady,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

StepCleanSource ==
    /\ phase = "LINKS_UPDATED"
    /\ ~crashed
    /\ dstVerified = TRUE
    /\ phase' = "SRC_CLEANED"
    /\ UNCHANGED <<shredSource, srcAlive, dstVerified, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, crashed, backupReady,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

StepShredOrFinalize ==
    /\ phase = "SRC_CLEANED"
    /\ ~crashed
    /\ dstVerified = TRUE
    /\ IF shredSource THEN
           /\ phase' = "SRC_SHREDDED"
           /\ srcAlive' = FALSE
           /\ leakyTombstoneViolation' = srcTombstoneWritten
       ELSE
           /\ phase' = "FINALIZED"
           /\ srcAlive' = TRUE
           /\ leakyTombstoneViolation' = leakyTombstoneViolation
    /\ UNCHANGED <<shredSource, dstVerified, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, crashed, backupReady,
                   sourceLostViolation, splitBrainViolation>>

StepFinalizeAfterShred ==
    /\ phase = "SRC_SHREDDED"
    /\ ~crashed
    /\ phase' = "FINALIZED"
    /\ UNCHANGED <<shredSource, srcAlive, dstVerified, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, crashed, backupReady,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

InjectCrash ==
    /\ phase \in {"BACKUP_VERIFIED", "QUIESCED", "DST_WRITTEN", "PARITY_VERIFIED", "LINKS_UPDATED", "SRC_CLEANED", "SRC_SHREDDED"}
    /\ ~crashed
    /\ crashed' = TRUE
    /\ UNCHANGED <<phase, shredSource, srcAlive, dstVerified, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, backupReady,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

ResumeAfterCrash ==
    /\ crashed = TRUE
    /\ phase \in {"BACKUP_VERIFIED", "QUIESCED", "DST_WRITTEN", "PARITY_VERIFIED", "LINKS_UPDATED", "SRC_CLEANED", "SRC_SHREDDED"}
    /\ crashed' = FALSE
    /\ UNCHANGED <<phase, shredSource, srcAlive, dstVerified, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, backupReady,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

RollbackPreShred ==
    /\ crashed = TRUE
    /\ backupReady = TRUE
    /\ phase \in {"BACKUP_VERIFIED", "QUIESCED", "DST_WRITTEN", "PARITY_VERIFIED", "LINKS_UPDATED", "SRC_CLEANED"}
    /\ phase' = "ROLLED_BACK"
    /\ srcAlive' = TRUE
    /\ dstVerified' = FALSE
    /\ srcTombstoneWritten' = FALSE
    /\ crashed' = FALSE
    /\ UNCHANGED <<shredSource, srcClaimActive, dstClaimActive, backupReady,
                   sourceLostViolation, splitBrainViolation, leakyTombstoneViolation>>

\* Buggy transitions: shred source before parity is verified, or leave tombstone on shred.
BuggyPrematureShred ==
    /\ AllowBuggyRace = TRUE
    /\ phase = "DST_WRITTEN"
    /\ ~dstVerified
    /\ phase' = "SRC_SHREDDED"
    /\ srcAlive' = FALSE
    /\ sourceLostViolation' = TRUE
    /\ UNCHANGED <<shredSource, dstVerified, srcTombstoneWritten,
                   srcClaimActive, dstClaimActive, crashed, backupReady,
                   splitBrainViolation, leakyTombstoneViolation>>

BuggyLeakyTombstone ==
    /\ AllowBuggyRace = TRUE
    /\ phase = "SRC_CLEANED"
    /\ shredSource = TRUE
    /\ phase' = "SRC_SHREDDED"
    /\ srcAlive' = FALSE
    /\ srcTombstoneWritten' = TRUE
    /\ leakyTombstoneViolation' = TRUE
    /\ UNCHANGED <<shredSource, dstVerified, srcClaimActive, dstClaimActive,
                   crashed, backupReady, sourceLostViolation, splitBrainViolation>>

StutterDone ==
    /\ phase \in {"FINALIZED", "ROLLED_BACK"}
    /\ UNCHANGED vars

Next ==
    \/ ReleaseClaims
    \/ StepBackup
    \/ StepQuiesce
    \/ StepWriteDst
    \/ StepVerifyParity
    \/ StepUpdateLinks
    \/ StepCleanSource
    \/ StepShredOrFinalize
    \/ StepFinalizeAfterShred
    \/ InjectCrash
    \/ ResumeAfterCrash
    \/ RollbackPreShred
    \/ BuggyPrematureShred
    \/ BuggyLeakyTombstone
    \/ StutterDone

Spec == Init /\ [][Next]_vars

\* --- Safety Invariants ---

InvNoSourceLossOnPartialFailure ==
    /\ ~sourceLostViolation
    /\ (~srcAlive => dstVerified)

InvNoSplitBrainActiveOwner ==
    /\ ~splitBrainViolation
    /\ (phase \notin {"PREFLIGHT", "ROLLED_BACK"} => (~srcClaimActive /\ ~dstClaimActive))

InvNoDanglingOrLeakyTombstoneAfterShred ==
    /\ ~leakyTombstoneViolation
    /\ (phase = "SRC_SHREDDED" => ~srcTombstoneWritten)

InvIdempotentResume ==
    (phase = "ROLLED_BACK" => (srcAlive /\ ~dstVerified /\ ~srcTombstoneWritten))

====
