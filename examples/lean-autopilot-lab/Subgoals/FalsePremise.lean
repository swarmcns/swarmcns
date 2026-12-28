namespace Subgoals

/-- Example false conjecture used to demonstrate kernel refutation and
    Impossibility Dossier emission. -/
def false_conjecture_stmt : Prop := ∀ n : Nat, n + 1 = n

/-- Kernel-checked counterexample witness `n = 0` refuting `false_conjecture_stmt`. -/
theorem false_premise_refuted : ¬ false_conjecture_stmt := by
  intro h
  have h0 : (0 : Nat) + 1 = 0 := h 0
  exact Nat.succ_ne_zero 0 h0

end Subgoals
