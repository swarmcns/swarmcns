# SwarmCNS `$0` Real-Process Sim-Lab

A zero-token (`$0.00`), sub-15-second Digital-Twin Software Factory simulation
for verifying SwarmCNS coordination, recovery, budget guards, PR proof gates,
hybrid recall, `wake_on:` triggers, and role-stack bake-offs using real Git
repositories, real `cns_worktree` worktrees, real OS subprocesses, and real
POSIX `flock` locks.

*(Nothing under `examples/` is ever copied into your own repository by `scripts/install.py`; run the command below to emit this template into your consuming project.)*

```sh
cns sim-lab --emit-template .cns-local/sim-lab-ci
```

## Quick Run

Run the default `core` suite (7 scenarios):

```sh
python3 run_sim.py
```

Machine-readable JSON output (ideal for CI):

```sh
python3 run_sim.py --json
```

Run the extended suite (13 scenarios) or the standalone 4-silo isolation scenario (1 scenario):

```sh
python3 run_sim.py --suite extended --json
```

```sh
python3 run_sim.py --suite multi_silo --json
```

If you installed SwarmCNS via `pip` or `uvx`, you can also run directly:

```sh
cns sim-lab --json
```

```sh
cns sim-lab --suite extended --json
```

```sh
cns sim-lab --suite multi_silo --json
```

## Covered Scenarios

Default `--suite core` runs 7 real-process scenarios:

1. **`claim_contention`** — Two concurrent OS processes race to claim one card (`flock` + `claim_epoch` enforcement).
2. **`rewind_negative_memory`** — Retry-loop stall in a linked worktree -> `cns rewind` `0o600` archive-before-reset & Negative Memory injection.
3. **`board_pause_and_budget`** — `.cns-board/` emergency pause claim blocking + `cns_device.evaluate_card_budget()` warning/halt bands.
4. **`pr_proof_scope_creep`** — `cns_proof.run_pr_proof_check()` catches out-of-scope / protected-path edits and passes once scoped & verified.
5. **`recall_triggers_and_bakeoff`** — `cns_recall` FTS5 anchor+bridge zero-leak query, `cns_triggers` read-only `wake_on:` firing, and `cns_bakeoff` `1200x630` SVG scorecard generation.
6. **`autopilot_safety_cycle`** — Capability/protected-path clamping, `green->amber->orange->red` budget pacing, `$0` reflex triage + hop-limit storm halt, Layer-1 skill rejection + SHA-256 admission, and real-process `<= 5s` kill-switch termination.
7. **`multi_silo_substrate_isolation`** — 4-silo isolation inside one repo (`public` + `local_private` on `git_plain`, `mount:finance` on `companion_git`, `mount:legal` on `sqlite_local` with 0 `git` subprocesses, deferred `force_private_tags`, and a `scope_conflict` trap) across StoreRegistry/SPI, Recall Shards, Snapshot, Dashboard HTTP, and MCP for all 6 viewers.

Pass `--suite extended` (or `--suite all`) to run all 13 scenarios (adding `worktree_collision_12_agents`, `fork_and_decision_rollback_saga`, `inbox_quarantine_and_triage`, `control_loop_five_topologies`, `human_wait_and_preflight`, and `archive_trash_and_email_cos`), or `--suite multi_silo` to run only the standalone `multi_silo_substrate_isolation` scenario (1/1).
