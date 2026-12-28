import Lake
open Lake DSL

package lean_autopilot_lab where
  leanOptions := #[
    ⟨`pp.unicode.fun, true⟩,
    ⟨`autoImplicit, false⟩
  ]

@[default_target]
lean_lib ConjectureRoot where
  roots := #[`ConjectureRoot]

lean_lib Subgoals where
  roots := #[
    `Subgoals.BaseStmt,
    `Subgoals.LemmaAlpha,
    `Subgoals.LemmaBeta,
    `Subgoals.LemmaGamma,
    `Subgoals.FalsePremise
  ]

@[default_target]
lean_lib VerifyHarness where
  roots := #[`VerifyHarness]
