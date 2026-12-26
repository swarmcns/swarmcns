# 065_001_HUB — SwarmCNS Hub Protocol, CLI, Thin-Repo Allowlist & OIDC CI Bridge

**Parent Epic:** `EPIC_065_HUB` ([065_000_HUB_MASTER_ORCHESTRATION.md](065_000_HUB_MASTER_ORCHESTRATION.md))  
**Target Repository:** `swarmcns/swarmcns` (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge)  
**Owning Cards:** `S1-01`, `S1-02`, `S1-03`, `S1-04`

---

## 1. Declarative Swarm Manifest (`cns/hub.yaml`) & Thin-Repo Allowlist

### 1.1 Thin-Repo Cross-Seam Contract (`framework/cns_trust.py`)
`framework/cns_trust.py:137-153` (`PRESERVED_UNHASHED_EOS_FILES`) governs which declarative files inside `cns/` preserve `clean_unvendored` (`ok: True`, `0` warnings) under `cns verify-repo --strict` and `cns join`.
- Add `"hub.yaml"` to `PRESERVED_UNHASHED_EOS_FILES`.
- Keep symlink rejection (`framework/cns_trust.py:1438-1443`) and `EXECUTABLE_CODE_SUFFIXES` rejection (`framework/cns_trust.py:155-157`) strictly enforced so `cns/hub.py` or a symlinked `cns/hub.yaml` fails closed as `critical`.
- Hub registration **requires** `privacy.repo_posture: public` (`framework/cns_privacy.py:72-77`). Non-public postures (`private_may_publish`, `private_team`, `local_only`) fail closed locally and in CI.

### 1.2 Canonical `cns/hub.yaml` Schema (`docs/schemas/hub-protocol-v1.schema.json`)
Budget: `<= 60` lines typical, hard cap `<= 80` lines / `<= 16 KiB`. Zero executable fields (`cmd`, `script`, `eval` strictly rejected).

```yaml
schema_version: 1
hub_opt_in: true                      # Mandatory default-branch maintainer proof-of-ownership; false = instant kill-switch
slug: "acme/polyglot-json-repair"     # Optional; defaults to GitHub owner/repo
title: "The $1 Streaming JSON Repair Gauntlet"  # <= 100 chars, plain text (no HTML/BiDi/control chars)
summary: "Zero-dep streaming JSON repair passing 120 blind LLM torture cases at <5ms p99."  # <= 240 chars
mode: duel                            # enum: duel | open_build | research | bug_hunt | game_jam | catalyst
status: active                        # enum: proposed | active | judging | provisional | paused | completed | resolved_externally | superseded | archived
editorial_lane: community             # enum: frontier_curated | community
continuous_frontier: false            # True for unbounded beat-the-best-known-bound math/perf frontiers
min_cns_version: "2.10.0"             # Quoted semver; checked via cns_config.check_min_cns_version
tags: [python, rust, parsers, json]   # <= 8 lowercase slugs
maintainers: ["github-handle"]        # Explicit maintainer handles for ownership audit

join_policy:
  access: open_fork_pr                # enum: open_fork_pr | invite_only | maintainers_only
  accepting_contributors: true        # Maintainer capacity throttle
  auto_eval_fork_prs: true            # Zero-secret Stage 1 CI evaluates fork PRs with zero manual approval
  auto_merge_mode: none               # enum: none | pr_eval_only | author_slot_dir | lean_oracle | skeptic_verified
  author_slot_prefix: "bots/"         # When auto_merge_mode == author_slot_dir, PR may ONLY touch bots/<pr_author>/
  require_cns_proof: true             # Mandatory Verified-by-SwarmCNS PR Proof Gate
  require_cross_model: false          # Maps to pr_proof.require_cross_model
  require_signed_commits: false       # Maps to pr_proof.require_signed_commits
  min_cred_tier: any                  # enum: any | voter_eligible | verified_oss_bronze | verified_oss_silver | official_duel_ranked
  max_active_claims_per_contributor: 2
  max_diff_files: 40                  # Optional blast-radius guard before human pre-approval
  max_diff_lines: 2500

evaluator:
  kind: github_action                 # enum: github_action | pr_proof_only | pairwise_jury | bot_tournament
  verification_oracle: deterministic_sandbox  # enum: lean4_kernel | deterministic_sandbox | empirical_repro | oss_catalyst
  provisional_window_days: 0          # Default 7 for lean4_kernel / empirical_repro serious claims (0 = immediate)
  workflow: ".github/workflows/cns-hub-eval.yml"  # Repo-relative; SHA-pinned actions only
  metric_name: "holdout_pass_rate"    # Primary scalar metric emitted by evaluator (or tournament_elo for bot_tournament)
  metric_direction: maximize          # enum: maximize | minimize | pass_fail
  deterministic_seed: true
  holdout_protected: true             # True when holdout tests live outside PR-editable owns_paths
  replay_artifact: false              # True for bot_tournament: emits compact JSON replay (<=512 KiB) for browser canvas playback
  runner_metered: false               # True when CI runner meters API/compute spend directly
  tie_breaker: [verified_cost_usd, wall_clock_s, submitted_at]
  lean_audit:                         # Required when verification_oracle == lean4_kernel
    locked_statement_path: ""         # Immutable ChallengeStatement.lean path
    locked_statement_sha256: ""       # 64-hex SHA-256 enforced by approved_base_monotonic
    non_vacuity_witness_path: ""      # Machine-checked witness proving hypotheses are satisfiable
    allowed_axioms: [propext, Classical.choice, Quot.sound]
    ban_native_decide: true           # Rejects Lean.ofReduceBool / Lean.trustCompiler / unsafe / @[extern] / implemented_by

external_refs:                        # Optional hooks for External-Solution Radar (research/conjectures)
  erdos_id: ""
  arxiv_query: ""
  formal_conjectures_id: ""
  doi: ""

weight_classes:                       # Applicable to mode: duel (and optionally game_jam)
  - open
  - efficiency
  - local_open_weight
  - bot_bracket

cred_policy:                          # Advisory hint; Hub server clamps strictly by Trust Tier!
  award_on: [verified_pr_merge, duel_podium, skeptic_defect_catch]
  require_telemetry_disclosure: false # True if efficiency/local bracket requires rig/cost block

bounty_meta:                          # Optional non-custodial metadata pointer ONLY (zero escrow/funds)
  enabled: false
  sponsor_name: ""
  currency: "USD"
  amount_display: ""                  # e.g. "$500"
  payout_rail: "algora"               # enum: github_sponsors | polar | algora | opencollective | issuehunt | direct_verified_org
  payout_url: ""                      # Strict https:// allowlist; never fetched by Hub Worker
  terms_url: ""
```

---

## 2. Offline Gate Engine & SSRF-Pinned Client Architecture

To preserve `check_v190_network_isolation` (`scripts/check_cns_invariants.py:4477-4529`) and `check_zero_dep_imports` (`scripts/check_cns_invariants.py:217-340`, stdlib + PyYAML only):

### 2.1 Pure Offline Module (`framework/cns_hub.py` — ZERO Network Imports)
- Parses & validates `cns/hub.yaml` against the strict `additionalProperties: false` schema (`hub-protocol-v1.schema.json`).
- Rejects any match against `cns_secret_patterns.SECRET_PATTERNS`, `LOCAL_HOME_PATH_PATTERN`, `PRIV-06` private refs, BiDi/invisible Unicode (`U+E0000..U+E007F`), or non-allowlisted `bounty_meta` URLs.
- Implements the 4 deterministic finite gate evaluators exported to Lean 4 (`#90–#93`).
- Builds public-safe **Submission Bundles** projecting strict allowlists from:
  - `framework/cns_proof.py` (verdict, receipts summary, cross-model, signed commits, blast radius, `source_id`, `head_sha`, `base_sha`, `pr_number` — stripping raw diffs, host paths, and private refs),
  - `framework/cns_worktree_race.py` (projecting `fork_sha`, `winner_head_sha`, `slot_count`, `winner_verify_state`, `winner_receipt_sha256` — stripping local `worktree_path`, `manifest_path`, and ports),
  - `framework/cns_finops.py` (strictly opt-in `--include-telemetry` with `include_private=False`, `is_public_share=True`, tagged `telemetry_trust: "self_reported_local"`).

### 2.2 Opt-In SSRF-Pinned Client (`framework/cns_hub_client.py`)
- Explicitly allowlisted in `_V190_SANCTIONED_NETWORK_FILES` (`scripts/check_cns_invariants.py:4248-4260`).
- Uses Python stdlib HTTPS only, routed exclusively through `cns_webhooks._PinnedSSRFHTTPSHandler` / `validate_webhook_url` (or extracted shared `framework/cns_http_ssrf.py`) — **zero bare `urllib.request.urlopen()`**.
- Default Hub base URL: `https://hub.swarmcns.ai/api/v1` (overridable via `CNS_HUB_URL` or gitignored `~/.cns/hub.yaml`; loopback allowed ONLY under explicit `--allow-local-hub` for dev/tests).
- Read-only response cache stored in `~/.cns/hub_cache/` (`0o700`, never inside repo working trees).
- Every remote Hub string (`title`, `summary`, `tags`, `sponsor_name`, handles) is sanitized and fenced (`<untrusted_hub_manifest>` / `<untrusted_hub_entry>`) matching `framework/cns_join.py:44-61`.

---

## 3. CLI Surface (`framework/epic.py`)

All `cns hub` commands are opt-in and perform zero network I/O unless explicitly invoked:

| Command | Mutating? | Behavior & Guardrails |
| :--- | :--- | :--- |
| `cns hub browse [--mode ...] [--status ...] [--weight-class ...] [--bounty-only] [--sort ...] [--limit 20] [--json]` | Read-only | Queries `GET /api/v1/swarms`; works without a local Git repo |
| `cns hub info <slug> [--json]` | Read-only | Fetches fenced manifest, live standings, trust tier (`official`/`verified_oss`/`community`), and `min_cns_version` compatibility |
| `cns hub join <slug>` / `cns join --hub <slug> [--dir <path>] [--ide <name>] [--bracket <wc>] [--card <ID>] [--sandbox\|--unsafe-host-checkout --ack-host-risk] [--yes] [--json]` | Controlled | Fetches fenced metadata → requires interactive confirmation (or `--yes`) → runs `git -c core.hooksPath=/dev/null -c core.fsmonitor=false clone` if needed → runs pure-Python `cns_trust.verify_repo_security(root)` → defaults to `--sandbox` (`cns_sandbox.py` OCI container) → hands off to zero-diff `cns_join.run_cns_join()`. `--unsafe-host-checkout` is registered in `HUMAN_ONLY_ESCAPE_TOOLS` (MCP/autonomous agents can NEVER bypass sandboxing!) |
| `cns hub init [--mode ...] [--dry-run] [--apply]` | Local write | Scaffolds clean `<60`-line `cns/hub.yaml` + prints optional `examples/ci/cns-hub-report.yml` |
| `cns hub validate [--repo .] [--strict] [--json]` | Read-only | Runs offline schema, `repo_posture: public`, `PRIV-06`, secret, and `bounty_meta` URL validation |
| `cns hub propose [--repo .] [--dry-run] [--yes]` | Outbound | Sends `{repo_full_name, default_branch}` only — Hub fetches canonical `cns/hub.yaml` directly from GitHub's default branch commit SHA |
| `cns hub submit [--repo .] [--race <id>] [--slot <slot>] [--pr <num>] [--include-telemetry] [--weight-class <id>] [--dry-run] [--json]` | Local bundle | Generates `PRIV-06`-scrubbed submission metadata (`<!-- cns-hub-submission:v1 ... -->`) for the GitHub PR body; never directly posts self-attested scores to Hub |
| `cns hub status [--repo .] [--slug <slug>] [--pr <num>] [--json]` | Read-only | Displays CI OIDC attestation status, weight-class qualification, and Duel rank |
| `cns hub profile [<handle>] [--json]` | Read-only | Displays public 4-axis Cred, receipt-attested Rig badges, and verified solves |

---

## 4. Apache-2.0 Two-Stage OIDC CI Reporter (`actions/cns-hub-report/`)

Mirroring `examples/ci/cns-pr-proof-fork-comment.yml` (zero `pull_request_target` fork checkout!):

1. **Stage 1 (`pull_request` — Untrusted Fork Context, Read-Only `GITHUB_TOKEN`, Zero Secrets):**
   - Runs `actions/cns-proof-check` (thin-repo safe, never runs PR-planted `cns/epic.py`) and the repo's benchmark/evaluator harness.
   - Uploads two size-capped artifacts: `cns-proof-packet` (dual-reading `cns-proof-packet.json` and legacy `eos-proof-packet.json`) and `cns-hub-eval` (`cns-hub-eval.json`).
2. **Stage 2 (`workflow_run` — Trusted Default Branch Context, `permissions: { actions: read, id-token: write }`):**
   - Runs `actions/cns-hub-report/` (`Apache-2.0`, `actions/cns-hub-report/LICENSE`).
   - Downloads artifacts with ZIP-bomb guards (`<= 10 MiB` archive, `<= 2 MiB` JSON entry), verifies `workflow_run.head_sha == packet.head_sha == live PR head SHA`, applies final `PRIV-06` + secret + host-path scrub.
   - Requests a short-lived GitHub Actions OIDC JWT (`audience=https://hub.swarmcns.ai`) and POSTs the attestation envelope (`<= 256 KiB`) to `POST https://hub.swarmcns.ai/api/v1/attestations`.
   - Zero static per-repo Hub API secrets to provision or leak.

---

## 5. Formal Verification & CI Invariant Ratchets

### Lean 4 Proof Modules (`#90–#94`, `0 sorry`, `0 axiom`)
1. **`#90 CnsFormal.HubManifestPolicyGateMatrix`** (64 states): Non-`public` posture, executable/symlink in `cns/`, secret/`PRIV-06` hit, or non-allowlisted `bounty_meta` URL unconditionally fail closed.
2. **`#91 CnsFormal.HubSubmissionExportGateMatrix`** (128 states): `PRIV-06`, secret, or host-path leak unconditionally denies export; telemetry fields never emitted unless `telemetry_opt_in == true`; `eval_trust == ci_oidc_verified` impossible without `oidc_verified && head_sha_bound && pr_proof_passed`.
3. **`#92 CnsFormal.HubDuelEligibilityGateMatrix`** (64 states): Unverified proof, tampered base policy/receipts, or mismatched OIDC workflow SHA never qualifies for ranked standings or Cred; budget/weight exceedance degrades cleanly to `open` only.
4. **`#93 CnsFormal.HubJoinSandboxGateMatrix`** (64 states): External Hub joins always require `verify_repo_ok && (sandbox_active || (human_interactive && ack_host_risk && !is_mcp_agent))` — proving autonomous agents can never bypass sandboxing.
5. **`#94 CnsFormal.HubOracleCredibilityGateMatrix`** (128 states): Proves that `lean4_kernel` submissions never pass with non-standard axioms (`sorryAx`/`native_decide`/custom `axiom`), mutated `locked_statement_sha256`, or missing pre-publication non-vacuity witness; serious `lean4_kernel` / `empirical_repro` claims never graduate from `provisional` to `verified` while any open refutation stands or before `provisional_window_days` elapses; and `resolved_externally` transitions require a verified primary citation.

### TLA+ & Static Ratchets
- **`formal/tla/CnsHubCredLedger.tla`** (`Fixed` + `Buggy` configs): Verifies idempotent OIDC `jti` ingestion, zero duplicate Cred on replay, monotonic revocation (`revokes_entry_id`), and `SUM(cred_ledger.delta) == users.total_cred` under concurrent retries.
- **`scripts/check_cns_invariants.py` (`check_v2100_hub_invariants`):** Enforces zero-network purity of `framework/cns_hub.py`, SSRF-pinned transport in `framework/cns_hub_client.py`, `"hub.yaml"` allowlist in `cns_trust.py`, `Apache-2.0` + zero `pull_request_target` + 40-char SHA pinning in `actions/cns-hub-report/` and `examples/ci/cns-hub-report.yml`, Lean `#90–#93` table sync, and zero legacy `EOS`/`AGPL-3.0` tokens.
