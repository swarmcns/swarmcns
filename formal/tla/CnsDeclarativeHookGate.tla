---- MODULE CnsDeclarativeHookGate ----
\* Models: framework/cns_hooks.py
\*
\* Bounded TLA+ model of unified declarative repository lifecycle hook dispatch
\* enforcing:
\*   1. Re-entry depth cap (MAX_HOOK_DEPTH = 1).
\*   2. Kill-switch preemption (zero dispatch while kill_switch is active).
\*   3. PRIV-06 posture boundary (zero private payload leaked to public repo target).
\*
\* In _Fixed.cfg (AllowBuggy = FALSE):
\*   DispatchHook checks (~killSwitch /\ depth < MaxHookDepth /\ ~(isPriv /\ isPubRepo)).
\*
\* In _Buggy.cfg (AllowBuggy = TRUE):
\*   DispatchHook omits kill-switch, depth, and PRIV-06 guards, allowing bounded
\*   violation traces for InvDepthBounded, InvNoDispatchUnderKillSwitch, or
\*   InvNoPrivateLeak.
\*
\* Safety invariants:
\*   1. InvTypeOK
\*   2. InvDepthBounded
\*   3. InvNoDispatchUnderKillSwitch
\*   4. InvNoPrivateLeak
\*
\* Liveness property (in _Fixed.cfg under weak fairness):
\*   - PropEventuallyDrains

EXTENDS Naturals, TLC

CONSTANTS
    MaxHookDepth, \* 1 (matches cns_hooks.MAX_HOOK_DEPTH)
    MaxSteps,     \* Bounded dispatch counter to keep TLC state space small (e.g. 3)
    AllowBuggy    \* FALSE in _Fixed.cfg, TRUE in _Buggy.cfg

VARIABLES
    depth,                     \* 0..(MaxHookDepth + 1): active hook nesting depth
    maxObservedDepth,          \* 0..(MaxHookDepth + 1): highest depth reached by a dispatch
    killSwitch,                \* BOOLEAN: repo kill-switch state
    dispatchedUnderKillSwitch, \* BOOLEAN: TRUE if any dispatch fired while killSwitch=TRUE
    privateLeaked,             \* BOOLEAN: TRUE if a private payload dispatched to a public target
    stepCount                  \* 0..MaxSteps

vars == <<depth, maxObservedDepth, killSwitch, dispatchedUnderKillSwitch, privateLeaked, stepCount>>

Max(a, b) == IF a >= b THEN a ELSE b

Init ==
    /\ depth = 0
    /\ maxObservedDepth = 0
    /\ killSwitch = FALSE
    /\ dispatchedUnderKillSwitch = FALSE
    /\ privateLeaked = FALSE
    /\ stepCount = 0

ToggleKillSwitch ==
    /\ stepCount < MaxSteps
    /\ killSwitch' = ~killSwitch
    /\ stepCount' = stepCount + 1
    /\ UNCHANGED <<depth, maxObservedDepth, dispatchedUnderKillSwitch, privateLeaked>>

DispatchHook(isPriv, isPubRepo) ==
    /\ stepCount < MaxSteps
    /\ depth < MaxHookDepth + 1
    /\ (AllowBuggy \/ (~killSwitch /\ depth < MaxHookDepth /\ ~(isPriv /\ isPubRepo)))
    /\ LET nextDepth == depth + 1 IN
       /\ depth' = nextDepth
       /\ maxObservedDepth' = Max(maxObservedDepth, nextDepth)
    /\ dispatchedUnderKillSwitch' = (dispatchedUnderKillSwitch \/ killSwitch)
    /\ privateLeaked' = (privateLeaked \/ (isPriv /\ isPubRepo))
    /\ stepCount' = stepCount + 1
    /\ UNCHANGED killSwitch

CompleteHook ==
    /\ depth > 0
    /\ depth' = depth - 1
    /\ UNCHANGED <<maxObservedDepth, killSwitch, dispatchedUnderKillSwitch, privateLeaked, stepCount>>

Done ==
    /\ stepCount = MaxSteps
    /\ depth = 0
    /\ UNCHANGED vars

Next ==
    \/ ToggleKillSwitch
    \/ (\E isPriv \in BOOLEAN, isPubRepo \in BOOLEAN : DispatchHook(isPriv, isPubRepo))
    \/ CompleteHook
    \/ Done

Spec == Init /\ [][Next]_vars /\ WF_vars(CompleteHook)

\* ---------------------------------------------------------------------------
\* Safety Invariants & Liveness
\* ---------------------------------------------------------------------------

InvTypeOK ==
    /\ depth \in 0..(MaxHookDepth + 1)
    /\ maxObservedDepth \in 0..(MaxHookDepth + 1)
    /\ killSwitch \in BOOLEAN
    /\ dispatchedUnderKillSwitch \in BOOLEAN
    /\ privateLeaked \in BOOLEAN
    /\ stepCount \in 0..MaxSteps

InvDepthBounded ==
    maxObservedDepth <= MaxHookDepth

InvNoDispatchUnderKillSwitch ==
    ~dispatchedUnderKillSwitch

InvNoPrivateLeak ==
    ~privateLeaked

PropEventuallyDrains ==
    [](depth > 0 => <>(depth = 0))

====
