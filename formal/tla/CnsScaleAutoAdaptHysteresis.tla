---- MODULE CnsScaleAutoAdaptHysteresis ----
\* Models: framework/cns_scale_advisor.py (autonomous runtime scale adaptation)
\*
\* Bounded TLA+ model of anti-flapping hysteresis + safety preemption for
\* ephemeral runtime scale adaptation enforcing:
\*   1. Kill-switch suppression (overlay immediately inactive while killSwitch=TRUE).
\*   2. Explicit user config non-override (overlay inactive when explicitConfig=TRUE).
\*   3. Zero unapproved paid spend (never activates with unapprovedSpend=TRUE).
\*   4. 2-tick hysteresis anti-flapping (never activates on a single above-threshold tick).
\*
\* In _Fixed.cfg (AllowBuggy = FALSE):
\*   EvaluateTick enforces all safety gates and hysteresis_enter_ticks = 2.
\*
\* In _Buggy.cfg (AllowBuggy = TRUE):
\*   EvaluateTick skips safety/hysteresis guards and activates immediately,
\*   violating the safety invariants for TLC counterexample verification.

EXTENDS Naturals, TLC

CONSTANTS
    EnterTicksReq, \* 2 (default hysteresis_enter_ticks)
    ExitTicksReq,  \* 2 (default hysteresis_exit_ticks)
    MaxSteps,      \* Bounded step counter to keep TLC state space small (e.g. 4)
    AllowBuggy     \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

VARIABLES
    overlayActive,         \* BOOLEAN: ephemeral topology/pool overlay active
    enterTicks,            \* 0..EnterTicksReq
    exitTicks,             \* 0..ExitTicksReq
    killSwitch,            \* BOOLEAN: repo kill-switch state
    explicitConfig,        \* BOOLEAN: explicit user topology/pool config present
    unapprovedSpend,       \* BOOLEAN: action would incur unapproved paid spend
    badKillSwitchActive,   \* BOOLEAN: TRUE if overlay stayed active under killSwitch=TRUE
    badExplicitOverride,   \* BOOLEAN: TRUE if overlay stayed active with explicitConfig=TRUE
    badUnapprovedSpend,    \* BOOLEAN: TRUE if overlay activated with unapprovedSpend=TRUE
    badSingleTickActivate, \* BOOLEAN: TRUE if overlay activated before EnterTicksReq ticks
    stepCount              \* 0..MaxSteps

vars == <<
    overlayActive, enterTicks, exitTicks,
    killSwitch, explicitConfig, unapprovedSpend,
    badKillSwitchActive, badExplicitOverride, badUnapprovedSpend,
    badSingleTickActivate, stepCount
>>

Min(a, b) == IF a <= b THEN a ELSE b

Init ==
    /\ overlayActive = FALSE
    /\ enterTicks = 0
    /\ exitTicks = 0
    /\ killSwitch = FALSE
    /\ explicitConfig = FALSE
    /\ unapprovedSpend = FALSE
    /\ badKillSwitchActive = FALSE
    /\ badExplicitOverride = FALSE
    /\ badUnapprovedSpend = FALSE
    /\ badSingleTickActivate = FALSE
    /\ stepCount = 0

\* Signal: "high" (>= enter threshold), "band" (deadband), "low" (<= exit watermark)
EvaluateTick(sig, ks, expCfg, unappSpend) ==
    /\ stepCount < MaxSteps
    /\ LET nextEnter ==
            IF (~AllowBuggy /\ (ks \/ expCfg \/ unappSpend)) THEN 0
            ELSE IF sig = "high" THEN Min(enterTicks + 1, EnterTicksReq)
            ELSE 0
           nextExit ==
            IF (~AllowBuggy /\ (ks \/ expCfg \/ unappSpend)) THEN 0
            ELSE IF (overlayActive /\ sig = "low") THEN Min(exitTicks + 1, ExitTicksReq)
            ELSE 0
           nextActive ==
            IF AllowBuggy THEN
                (sig = "high" \/ (overlayActive /\ sig # "low"))
            ELSE IF (ks \/ expCfg \/ unappSpend) THEN FALSE
            ELSE IF sig = "high" THEN (overlayActive \/ nextEnter >= EnterTicksReq)
            ELSE IF overlayActive THEN
                (IF sig = "low" THEN (nextExit < ExitTicksReq) ELSE TRUE)
            ELSE FALSE
       IN
       /\ overlayActive' = nextActive
       /\ enterTicks' = (IF nextActive /\ sig = "high" THEN nextEnter ELSE IF ~nextActive THEN nextEnter ELSE 0)
       /\ exitTicks' = (IF nextActive /\ sig = "low" THEN nextExit ELSE 0)
       /\ killSwitch' = ks
       /\ explicitConfig' = expCfg
       /\ unapprovedSpend' = unappSpend
       /\ badKillSwitchActive' = (badKillSwitchActive \/ (ks /\ nextActive))
       /\ badExplicitOverride' = (badExplicitOverride \/ (expCfg /\ nextActive))
       /\ badUnapprovedSpend' = (badUnapprovedSpend \/ (unappSpend /\ nextActive))
       /\ badSingleTickActivate' = (
            badSingleTickActivate \/
            (~overlayActive /\ nextActive /\ sig = "high" /\ enterTicks + 1 < EnterTicksReq)
          )
       /\ stepCount' = stepCount + 1

Done ==
    /\ stepCount = MaxSteps
    /\ UNCHANGED vars

Next ==
    \/ (\E sig \in {"high", "band", "low"},
           ks \in BOOLEAN,
           expCfg \in BOOLEAN,
           unappSpend \in BOOLEAN :
           EvaluateTick(sig, ks, expCfg, unappSpend))
    \/ Done

Spec == Init /\ [][Next]_vars

\* ---------------------------------------------------------------------------
\* Safety Invariants
\* ---------------------------------------------------------------------------

InvTypeOK ==
    /\ overlayActive \in BOOLEAN
    /\ enterTicks \in 0..EnterTicksReq
    /\ exitTicks \in 0..ExitTicksReq
    /\ killSwitch \in BOOLEAN
    /\ explicitConfig \in BOOLEAN
    /\ unapprovedSpend \in BOOLEAN
    /\ stepCount \in 0..MaxSteps

InvKillSwitchSuppresses ==
    ~badKillSwitchActive

InvNoExplicitOverride ==
    ~badExplicitOverride

InvNoUnapprovedSpend ==
    ~badUnapprovedSpend

InvHysteresisAntiFlap ==
    ~badSingleTickActivate

====
