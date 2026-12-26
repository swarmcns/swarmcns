# 065_001_HUB — SwarmCNS Hub Protocol, CLI, Thin-Repo Allowlist & OIDC CI Bridge

**Parent Epic:** `EPIC_065_HUB` ([065_000_HUB_MASTER_ORCHESTRATION.md](065_000_HUB_MASTER_ORCHESTRATION.md))  
**Target Repository:** `swarmcns/swarmcns` (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge)  
**Owning Cards:** `S1-01`, `S1-02`, `S1-03`, `S1-04`

---

## 1. Declarative Swarm Manifest (`cns/hub.yaml`) & Thin-Repo Allowlist

### 1.1 Thin-Repo Cross-Seam Contract (`framework/cns_trust.py`)
`framework/cns_trust.py:134-152` (`PRESERVED_UNHASHED_EOS_FILES`) governs which declarative files inside `cns/` preserve `clean_unvendored` (`ok: True`, `0` warnings) under `cns verify-repo --strict` and `cns join`.
- Add `"hub.yaml"` to `PRESERVED_UNHASHED_EOS_FILES`.
- Keep symlink rejection (`framework/cns_trust.py:1438-1443`) and `EXECUTABLE_CODE_SUFFIXES` rejection (`framework/cns_trust.py:154-156`) strictly enforced so `cns/hub.py` or a symlinked `cns/hub.yaml` fails closed as `critical`.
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
  author_slot_prefix: "bots/u"        # Immutable bots/u<github_user_id>/ (par_bots/ separate & protected); 100644 mode only
  trusted_skeptic_source: ""          # Required when auto_merge_mode == skeptic_verified (CI Skeptic App check-run or CODEOWNERS/silver+ review)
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
  compute_profile: cpu_micro          # enum: cpu_micro (<=10m) | cpu_standard (<=30m) | external_artifact_eval (<=500MiB weights)
  lean_audit:                         # Required when verification_oracle == lean4_kernel
    locked_statement_path: ""         # Immutable ChallengeStatement.lean (zero-sorry def target_prop : Prop)
    locked_statement_sha256: ""       # 64-hex SHA-256 enforced by approved_base_monotonic
    non_vacuity_witness_path: ""      # Machine-checked witness bound to ChallengeStatement.spec.Hyp in VerifyHarness.lean
    non_vacuity_mode: hyp_witness     # enum: hyp_witness | existential_no_hyp
    allowed_axioms: [propext, Classical.choice, Quot.sound]
    ban_native_decide: true           # Rejects Lean.ofReduceBool/trustCompiler/unsafe/@[extern]/implemented_by/csimp/run_cmd/#eval/debug.skipKernelTC/maxHeartbeats 0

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
- Implements the 6 deterministic finite gate evaluators exported to Lean 4 (`#90–#95`).
- Splits offline vs. server `bounty_meta` URL validation: offline `cns_hub.py` / Lean `#90` enforces HTTPS + non-IP/loopback + no URL-shorteners/credentials/crypto addresses + strict allowlist for the 5 named rails; `direct_verified_org` passes offline syntax checks with `verified_org_pending: true` and awaits server-side org-domain verification (`S2-03`).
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
| `cns hub propose [--repo .] [--dry-run] [--yes]` | Guided web / OIDC | Runs `cns hub validate --strict`, verifies default-branch push state, and prints/opens the pre-filled 1-click browser URL `https://hub.swarmcns.ai/propose?repo=<owner>/<repo>&branch=<default_branch>` (avoiding CLI Turnstile friction & long-lived Hub tokens on disk); default-branch `actions/cns-hub-report` OIDC runs also auto-sync `hub_opt_in: true` manifests |
| `cns hub submit [--repo .] [--race <id>] [--slot <slot>] [--pr <num>] [--include-telemetry] [--weight-class <id>] [--dry-run] [--json]` | Local bundle | Generates optional `PRIV-06`-scrubbed PR-body metadata (`<!-- cns-hub-submission:v1 ... -->`); Stage 2 `report.py` fetches PR body via GitHub JSON API (zero shell interpolation) and falls back cleanly to defaults if a player opens a PR directly in GitHub UI without running `cns hub submit` |
| `cns hub status [--repo .] [--slug <slug>] [--pr <num>] [--json]` | Read-only | Displays CI OIDC attestation status, weight-class qualification, and Duel rank |
| `cns hub profile [<handle>] [--json]` | Read-only | Displays public 4-axis Cred, receipt-attested Rig badges, and verified solves |

---

## 4. Apache-2.0 Two-Stage OIDC CI Reporter (`actions/cns-hub-report/`)

Mirroring `examples/ci/cns-pr-proof-fork-comment.yml` (zero `pull_request_target` fork checkout!):

1. **Stage 1 (`pull_request` — Untrusted Fork Context, Read-Only `GITHUB_TOKEN`, Zero Secrets, `persist-credentials: false`):**
   - Runs 2-minute cheap `preflight-gate` (base branch == default branch, non-draft, `pr.user.type == "User"`, account age `>=7d`, file/blob/mode `100644` caps, zero `.github/**`/`cns/**`/protected-path diffs) before pulling heavy containers.
   - Runs `actions/cns-proof-check` (**patched in `S1-03` to read `runtime: cli` & `min_cns_version` strictly from `git show <base_sha>:cns/cns_repo_config.yaml`** so PRs can never downgrade to vendored `cns/epic.py`) and public sanity/smoke checks inside `--network=none --read-only --user 65534:65534`.
   - Uploads size-capped artifacts (`retention-days: 1`, `<= 2 MiB` total): `cns-proof-packet` (dual-reading `cns-proof-packet.json` / legacy `eos-proof-packet.json`), `cns-hub-eval`, and (for split blind holdouts) a pure `100644` source tarball (`<= 256 KiB`).
2. **Stage 2 (`workflow_run` — Trusted Default Branch Context, `permissions: { actions: read, id-token: write, attestations: write }`):**
   - Verifies `triggering_run.path == expected_stage1_workflow_path` (defeating decoy workflow `name:` spoofing), `triggering_run.event == "pull_request"`, `live_pr.base.ref == default_branch`, exact Stage 1 workflow blob SHA on `default_branch`, full paginated `/pulls/{n}/files` with zero protected-path diffs, and anchors contributor identity strictly to live `pr.user.id` (never `workflow_run.actor_id`).
   - For blind holdouts, decrypts holdout outside Docker, scrubs secrets from env, runs untrusted source inside `--network=none --read-only --user 65534:65534` (never echoing raw container stdout to public logs), and emits canonical `cns-hub-attestation.json` (incl. `triggering_run_id` and `rig_json: {ide, models, harness_source}`).
   - Signs `cns-hub-attestation.json` via **`actions/attest-build-provenance`** (SHA-pinned) so the Hub Worker cross-checks `GET /repos/{owner}/{repo}/attestations/sha256:{digest}` **100% on `api.github.com`** with zero Azure Blob 302 redirects and zero ZIP parsing.
   - POSTs gzipped envelope (`Content-Encoding: gzip`, `<= 256 KiB` compressed / `<= 768 KiB` decompressed) with OIDC JWT (`aud=https://hub.swarmcns.ai`) to `POST https://hub.swarmcns.ai/api/v1/attestations`.
   - When `auto_merge_mode != none` and `GET /api/v1/runtime-status` confirms `auto_merge_paused == false` (and `vars.CNS_AUTO_MERGE_PAUSED != 'true'`), merges strictly with atomic `"sha": evaluated_head_sha` (`concurrency: { group: "cns-hub-automerge-main", cancel-in-progress: false }`).

---

## 5. Formal Verification & CI Invariant Ratchets

### Lean 4 Proof Modules (`#90–#95`, `0 sorry`, `0 axiom`)
1. **`#90 CnsFormal.HubManifestPolicyGateMatrix`** (64 states): Non-`public` posture, executable/symlink in `cns/`, secret/`PRIV-06` hit, or non-allowlisted `bounty_meta` URL unconditionally fail closed.
2. **`#91 CnsFormal.HubSubmissionExportGateMatrix`** (128 states): `PRIV-06`, secret, or host-path leak unconditionally denies export; telemetry fields never emitted unless `telemetry_opt_in == true`; `eval_trust == ci_oidc_verified` impossible without `oidc_verified && head_sha_bound && pr_proof_passed`.
3. **`#92 CnsFormal.HubDuelEligibilityGateMatrix`** (64 states): Unverified proof, tampered base policy/receipts, or mismatched OIDC workflow SHA never qualifies for ranked standings or Cred; budget/weight exceedance degrades cleanly to `open` only.
4. **`#93 CnsFormal.HubJoinSandboxGateMatrix`** (64 states): External Hub joins always require `verify_repo_ok && (sandbox_active || (human_interactive && ack_host_risk && !is_mcp_agent))` — proving autonomous agents can never bypass sandboxing (dual-registered in `framework/cns_mcp.py` AND `framework/cns_extensions.py`).
5. **`#94 CnsFormal.HubOracleCredibilityGateMatrix`** (256 states): Proves `lean4_kernel` never passes without `verify_harness_defeq_ok && lean4checker_ok && metaprog_clean && non_vacuity_linked && standard_axioms_only`; serious claims never graduate from `provisional` to `verified` while any open refutation stands or before `provisional_window_days` elapses; and `resolved_externally` requires Tier-1 corroboration while preserving prior partial Cred.
6. **`#95 CnsFormal.HubAutoMergeGateMatrix`** (128 states): Proves `auto_merge_mode` (`author_slot_dir | lean_oracle | skeptic_verified`) is unreachable if ANY of: `head_sha_mismatch`, `base_branch_not_default`, `workflow_path_or_sha_tampered`, `protected_or_non_100644_touched`, `slot_user_id_mismatch`, `provisional_window_unelapsed`, `auto_merge_paused`, or `skeptic_self_declared_or_overridden`.

### TLA+ & Static Ratchets
- **`formal/tla/CnsHubCredLedger.tla`** (`Fixed` + `Buggy` configs): Verifies idempotent OIDC `jti` ingestion, zero duplicate Cred on replay, monotonic revocation (`revokes_entry_id`), bucketed SUM invariants (`SUM(delta WHERE bucket='ranked' AND settlement_state='settled') == users.total_cred`, `SUM(delta WHERE bucket='community' AND settlement_state='settled') == users.community_cred`), and atomic mutual exclusion between `Provisional -> Graduated` Cron and last-second `provisional_challenges` insertion.
- **`scripts/check_cns_invariants.py` (`check_v2100_hub_invariants`):** Enforces zero-network purity of `framework/cns_hub.py`, SSRF-pinned transport in `framework/cns_hub_client.py`, `"hub.yaml"` allowlist in `cns_trust.py`, dual `HUMAN_ONLY_ESCAPE_TOOLS` sync, `Apache-2.0` + zero `pull_request_target` + 40-char SHA pinning + `retention-days: 1` + `timeout-minutes <= 10` + `persist-credentials: false` + CAS `sha:` merge pinning in `actions/cns-hub-report/` & `examples/ci/cns-hub-report.yml`, Lean `#90–#95` table sync, and zero legacy brand or copyleft license tokens.
- **Upstream `modules/lean/lean_audit.py` Hardening (`S1-04`):** Upstream the new Lean 4 compile-time metaprogramming & bypass bans (`run_cmd`, `#eval`, `initialize`, `@[init]`, `elab`, `macro`, `debug.skipKernelTC`, `IO.Process`, `IO.FS`, `maxHeartbeats 0`, `native_decide`/`Lean.ofReduceBool`/`Lean.trustCompiler`, `@[csimp]`) plus optional `VerifyHarness.lean` definitional-equality checking directly into `modules/lean/lean_audit.py` (with unit tests in `tests/test_lean_audit_v210.py`) so every SwarmCNS Lean project and `swarmcns/hub-evaluator` share one audited scanner.
