# Lean 4 Autopilot Lab

A self-contained, core-Lean 4 (`leanprover/lean4:v4.14.0`, zero Mathlib dependency)
project used by SwarmCNS's `$0.00` `autopilot_lean4_proof_campaign` Digital-Twin
scenario.

## Layout

| File | Purpose |
| :--- | :--- |
| `Subgoals/BaseStmt.lean` | Locked statement contract pinned by SHA-256 during admission and roll-up. |
| `Subgoals/LemmaAlpha.lean` | Commutativity leaf (`a + b = b + a`) and `Submission.target_proof`. |
| `Subgoals/LemmaBeta.lean` | Multiplicative identity leaf (`n * 1 = n`), independent antichain sibling. |
| `Subgoals/LemmaGamma.lean` | Joins `lemma_alpha` and `lemma_beta` into `(a + b) * 1 = b + a`. |
| `Subgoals/FalsePremise.lean` | Counterexample (`n = 0`) refuting `∀ n : Nat, n + 1 = n`. |
| `ConjectureRoot.lean` | Root theorem composing the verified subgoal DAG. |
| `VerifyHarness.lean` | Definitional-equality witness and `#print axioms` checks. |

## Run with Lean 4 (when `lake` is installed)

```bash
cd examples/lean-autopilot-lab
lake build
```

## Run the `$0.00` Digital-Twin Campaign

```bash
python3 framework/cns_sim.py --suite adaptive --json
```

When `lake` and `lean` are installed in `PATH` or `~/.elan/bin`, the campaign
verifies every winning proof directly through the Lean 4 kernel (`0 sorry`,
`0 axiom`). When `lake` is absent in a minimal sandbox, it falls back cleanly
to static soundness, vacuity, and statement-hash verification.

Pass `--live-llm` to `cns_sim.py --suite adaptive` only when explicitly opting
into an interactive model-backed proof exploration run (default is `$0.00`
deterministic mode with zero external API calls).
