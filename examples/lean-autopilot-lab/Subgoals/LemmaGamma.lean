import Subgoals.BaseStmt
import Subgoals.LemmaAlpha
import Subgoals.LemmaBeta

namespace Subgoals

/-- Combines independent antichain leaves `lemma_alpha` and `lemma_beta`. -/
theorem lemma_gamma : BaseStmt.combined_stmt := by
  intro a b
  rw [lemma_beta (a + b), lemma_alpha a b]

end Subgoals
