# S3-03 Evidence — Pinned Reusable `swarmcns/hub-evaluator` & Season 0 Launch Pack

**Card:** `S3-03` (`EPIC_065_HUB`)  
**Scope:** Local Apache-2.0 deliverables prepared in `hub-evaluator` (zero remote GitHub repos created, zero pushes).  
**Decisions applied:** `D-20261226-11`, `D-20261226-12`, `D-20261226-13`.

## Deliverables in `hub-evaluator`

1. **Pre-Baked GHCR Lean 4 + Mathlib `.olean` Image & Workflows**
   - `docker/lean-mathlib/Dockerfile`: builds `ghcr.io/swarmcns/hub-eval-lean` once via `lake exe cache get` + `lean4checker`, seals `/opt/lean-cache` read-only (`0444` files / `0555` dirs & bins), and runs as `65534:65534`.
   - `.github/workflows/build-lean-image.yml`: trusted-`main` image publisher emitting immutable `@sha256:...` digest + `actions/attest-build-provenance`, 40-char SHA-pinned actions, `persist-credentials: false`, `retention-days: 1`.
   - `.github/workflows/evaluate-pr.yml`: SHA-pinned reusable workflow (Stage 1 `--network=none` + Stage 2 `actions/cns-hub-report` handoff, `github-hosted` runner lock, `timeout-minutes <= 10`, `retention-days: 1`, `persist-credentials: false`, `approved_base_monotonic`, `:ro` cache mount / digest-pinned image, plus configurable `hub_url` and `allowed_private_orgs` inputs for Wave 3.5 Private Sim Lab).
2. **Oracle & Holdout Runners (Pure Python 3.9+ stdlib, zero external deps)**
   - `runners/lean_oracle/run_lean_oracle.py`: SHA-256 locked base files (`ChallengeStatement.lean`, `NonVacuityWitness.lean`, `lakefile.toml`/`lakefile.lean`, `lake-manifest.json`, `lean-toolchain`), rejects PR `.olean`/`.ilean`/`.c`/`.so`/`.lake/`/symlinks, strict metaprogramming & soundness bans synced with `modules/lean/lean_audit.py`, `VerifyHarness.lean` defeq & `NonVacuityWitness.witness` linkage, `lean4checker --fresh` + programmatic `Lean.CollectAxioms.collect <= {propext, Classical.choice, Quot.sound}`, digest-pinned `:ro` Docker argv builder, and `cns-hub-eval.json` emitter.
   - `runners/blind_holdout/run_blind_holdout.py`: pure `100644` tarball extraction (`<=256 KiB`), `HMAC-SHA256` blind CI re-seeding (`K >= 3`), LCB floor, label-shuffle canary, `--network=none --read-only --user 65534:65534` Docker argv builder, suppressed raw stdout, and `cns-hub-eval.json` emitter.
3. **26 Pre-Committed Deterministic Epoch Seed Packs**
   - `epoch_seeds/E01.json`..`E26.json` + `epoch_seeds/manifest.json` (immutable Tier-2 Hero Fallback Ladder packs, zero GitHub write tokens required).
4. **Season 0 Flagship Challenge Pack (`#0–#7`, targeting Wave 4 `swarmcns-arena`)**
   - `#0 swarm-wars-ctf` (added `cns/cns_repo_config.yaml` with `privacy.repo_posture: public`)
   - `#1 polyglot-json-repair` (`duel`, `deterministic_sandbox`, Par Bot + fixture + evaluator)
   - `#2 cross-seam-rescue-s0` (`duel`, `deterministic_sandbox`, 10 seeded bugs + Par Bot + evaluator)
   - `#3 synapse-runner-jam` (`game_jam`, `pairwise_jury`, 2,070-byte HTML5 Par Bot + automated grader)
   - `#4 cns-ecosystem-foundry` (`open_build`, `oss_catalyst`, `EPIC_001_ECO` — **25** disjoint Ready cards)
   - `#5 oss-hardening-commons` (`bug_hunt`, `deterministic_sandbox`, `EPIC_001_HRD` — **20** disjoint Ready cards)
   - `#6 lean4-swarm-primitives` (`research`, `lean4_kernel`, locked `ChallengeStatement.lean` SHA-256 `368f1dbc55f67eec85c3abb1ce7de71b9161bc8e8217311847e92257a4393dbb` + `NonVacuityWitness.lean` + `VerifyHarness.lean` + `Submission.lean`, `EPIC_001_L4P` — **20** disjoint Ready cards)
   - `#7 catalyst-mcp-security-scanner` (`catalyst`, `oss_catalyst`, spec + conformance stub, `EPIC_001_MCP` — **15** disjoint Ready cards)
5. **Offline Test Suite**
   - `tests/test_hub_evaluator.py`: covers epoch seeds, Lean oracle cheats/locks/binaries/symlinks/harness/axioms/Docker, blind holdout tarball/HMAC/LCB/canary/stdout/Docker, workflow & Dockerfile lint, all 8 `cns_hub` manifests, all 4 `epic.py validate --strict` checks, and Par Bot evaluators.

## Untested Limits / Wave 4 Gates
- Offline sandbox run: Docker image build, GHCR push, GitHub Actions OIDC live execution, and live `lean4checker`/`lake` compilation were not executed in sandbox.
- Creating public GitHub repos under `swarmcns-arena` and publishing Par Bot OIDC baseline runs require explicit Project Owner approval at Wave 4.
