import Subgoals.BaseStmt

namespace Subgoals

/-- Kernel-verified proof of right multiplicative identity on `Nat`. -/
theorem lemma_beta : BaseStmt.mul_one_stmt := by
  intro n
  exact Nat.mul_one n

end Subgoals
