/-
  Locked statement contract for the Lean 4 Autopilot Lab.
  SwarmCNS pins the SHA-256 of this file during NEEDED_LEMMA admission
  and race:k roll-up selection so competing proof branches cannot mutate the spec.
-/

namespace ChallengeStatement

/-- Target proposition proved by `Submission.target_proof`. -/
def target_prop : Prop := ∀ a b : Nat, a + b = b + a

end ChallengeStatement

namespace BaseStmt

/-- Auxiliary commutative addition statement. -/
def add_comm_stmt : Prop := ∀ a b : Nat, a + b = b + a

/-- Auxiliary multiplicative identity statement. -/
def mul_one_stmt : Prop := ∀ n : Nat, n * 1 = n

/-- Combined arithmetic identity statement. -/
def combined_stmt : Prop := ∀ a b : Nat, (a + b) * 1 = b + a

end BaseStmt
