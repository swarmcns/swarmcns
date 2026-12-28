import Subgoals.BaseStmt

namespace Subgoals

/-- Kernel-verified proof of commutativity of natural number addition. -/
theorem lemma_alpha : BaseStmt.add_comm_stmt := by
  intro a b
  exact Nat.add_comm a b

end Subgoals

namespace Submission

/-- Submitted proof matching `ChallengeStatement.target_prop` definitionally. -/
theorem target_proof : ChallengeStatement.target_prop :=
  Subgoals.lemma_alpha

end Submission
