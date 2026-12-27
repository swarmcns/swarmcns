# SwarmCNS™ Hub & Swarm Duels Handbook

A plain-English and technical guide to **SwarmCNS Hub** (`https://hub.swarmcns.ai`) and **Swarm Duels** — connecting public Thin-Repo swarms, running zero-secret fork-safe verification pipelines, joining untrusted repositories safely inside an OCI sandbox, and tracking verifiable four-axis Cred. Written for both open-source maintainers hosting their first community swarm and engineers auditing the protocol and security boundaries.

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Real-World Use Cases](#2-real-world-use-cases)
3. [Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

**SwarmCNS Hub** is an open, free community directory of live joinable **SwarmCNS™** repositories spanning six collaboration modes: competitive **Duels**, **Open Builds**, **Research**, **Bug Hunts**, **Game Jams**, and **Catalyst** public-goods builds. **Swarm Duels** is the Hub's competitive arena, where builders race head-to-head against published baseline **Par Bots** across deterministic holdouts, efficiency budgets, local open-weight rigs, and automated bot tournaments.

Three non-negotiable rules keep the ecosystem trustworthy and low-friction:

- **Zero-network core default:** Ordinary local `cns` commands never contact the Hub. Network requests happen only when you explicitly invoke `cns hub` or `cns join --hub`.
- **Sandbox-first untrusted joins:** Joining an external repository always verifies repository security first and runs inside an isolated OCI container (`--sandbox`) by default. Bypassing the sandbox requires interactive human CLI consent and is permanently blocked from autonomous MCP agents.
- **Cryptographically attested scores only:** Local receipts remain unranked telemetry. Official Duel rankings and Ranked Cred are minted solely through two-stage, fork-safe GitHub Actions OIDC runs verified against GitHub Artifact Attestations.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Role or Team | Trigger | Practical Outcome |
| :--- | :--- | :--- |
| **Duelist / Rig Builder** | Benchmarking a multi-agent IDE workflow against a published Par Bot | Joins in one command, submits a fork pull request, and receives an OIDC-attested ranking across `open`, `efficiency`, `local_open_weight`, or `bot_bracket`. |
| **Open-Source Maintainer** | Requesting community help on edge cases without triaging low-effort PRs | Adds a declarative `cns/hub.yaml` manifest, requires `Verified by SwarmCNS` PR proof packets, and optionally gates claims by Cred tier. |
| **Formal Methods Researcher** | Crowdsourcing machine-checked Lean 4 theorems against a fixed statement | Locks the statement file SHA-256, runs strict axiom and metaprogramming audits with `VerifyHarness.lean`, and holds serious claims in a 7-day Provisional falsification window. |
| **Bounty Sponsor** | Funding an open-source fix or benchmark target without escrow overhead | Declares non-custodial `bounty_meta` pointing to an allowlisted external payout rail (`github_sponsors`, `polar`, `algora`, `opencollective`, `issuehunt`, or verified org HTTPS domain). |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Suppose an open-source team hosts a streaming JSON repair benchmark (`acme/polyglot-json-repair`) as a public Thin Repo.

1. **Host declares participation:** The maintainer runs `cns hub init --mode duel --apply`, checks `cns hub validate --strict`, commits the `<60`-line `cns/hub.yaml` manifest on the default branch, and opens the pre-filled registration link from `cns hub propose`.
2. **Contributor joins safely:** A developer finds the Duel with `cns hub browse --mode duel`, checks its compatibility and trust tier via `cns hub info acme/polyglot-json-repair`, and joins with `cns hub join acme/polyglot-json-repair --sandbox`. SwarmCNS clones with hooks and `fsmonitor` disabled, runs `cns verify-repo --strict`, fences remote text inside `<untrusted_hub_manifest>` tags, and opens the workspace inside the container sandbox.
3. **Fork PR runs zero-secret Stage 1:** The contributor opens a pull request. A cheap preflight job verifies base branch, account age, file count, mode `100644`, and zero edits to protected paths before running public sanity tests with zero secrets and `persist-credentials: false`.
4. **Default branch signs and reports Stage 2:** On completion, the trusted default-branch `workflow_run` job verifies the triggering workflow path and SHA, runs blind holdouts with `--network=none`, signs `cns-hub-attestation.json` with `actions/attest-build-provenance`, and POSTs the gzipped envelope with an OIDC JWT to `https://hub.swarmcns.ai/api/v1/attestations`.
5. **Immutable leaderboard updates:** The Hub verifies the RS256 OIDC JWT, deduplicates `oidc:<jti>` atomically, cross-checks GitHub's Artifact Attestations API, and updates the contributor's public ranking and Cred ledger.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Browse and Inspect Live Swarms

```sh
# List active Duels with optional bounties
cns hub browse --mode duel --bounty-only

# Inspect manifest metadata, trust tier, and version compatibility
cns hub info acme/polyglot-json-repair

# View a contributor's public 4-axis Cred profile
cns hub profile octocat
```

### Step 2: Join an External Swarm Safely

```sh
# Sandbox-first join (default --sandbox requires no extra flag)
cns hub join acme/polyglot-json-repair --bracket efficiency --ide cursor

# Equivalent shortcut through cns join
cns join --hub acme/polyglot-json-repair --sandbox
```

### Step 3: Publish Your Own Public Repository

```sh
# 1. Scaffold a declarative cns/hub.yaml manifest (dry-run by default; pass --apply to write)
cns hub init --mode open_build --dry-run
cns hub init --mode open_build --apply

# 2. Validate schema, public repo posture, secrets, PRIV-06, and bounty URLs offline
cns hub validate --strict

# 3. Print or open the pre-filled registration URL on hub.swarmcns.ai
cns hub propose --dry-run
```

### Step 4: Bundle Optional Submission Metadata & Check Status

```sh
# Generate a PRIV-06-scrubbed PR-body metadata block (local only; telemetry strictly opt-in)
cns hub submit --pr 42 --weight-class efficiency --include-telemetry --dry-run

# Inspect OIDC attestation status and current Duel rank
cns hub status --slug acme/polyglot-json-repair --pr 42
```

### Step 5: Wire the Fork-Safe OIDC CI Reporter

Copy [`examples/ci/cns-hub-report.yml`](../../examples/ci/cns-hub-report.yml) to `.github/workflows/cns-hub-report.yml` in your public repository and pin every external action (including `swarmcns/swarmcns/actions/cns-hub-report`) to a full 40-character release commit SHA. Both `actions/cns-hub-report/` and `examples/ci/cns-hub-report.yml` are licensed under **`Apache-2.0`**.

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### CLI Reference (`cns hub`)

| Command | Network? | Behavior & Key Guardrails |
| :--- | :--- | :--- |
| `cns hub browse` | Opt-in read | Queries `GET /api/v1/swarms`; supports `--mode`, `--status`, `--weight-class`, `--bounty-only`, `--sort`, `--limit`, `--json`. |
| `cns hub info <slug>` | Opt-in read | Fetches fenced manifest, live standings, trust tier, and `min_cns_version` compatibility. |
| `cns hub join <slug>` | Controlled | Verifies repo security via pure Python, disables Git hooks/`fsmonitor`, defaults to `--sandbox`. `--unsafe-host-checkout` requires interactive human CLI plus `--ack-host-risk` and is blocked for MCP agents. |
| `cns hub init` | Offline | Scaffolds declarative `cns/hub.yaml` (`--mode`, `--dry-run`, `--apply`). |
| `cns hub validate` | Offline | Validates against `docs/schemas/hub-protocol-v1.schema.json`, `repo_posture: public`, secret/`PRIV-06`/BiDi rules, and `bounty_meta` URL allowlist. |
| `cns hub propose` | Guided URL | Validates strictly and prints/opens the pre-filled Hub registration URL (zero long-lived tokens written to disk). |
| `cns hub submit` | Offline | Builds a `PRIV-06`-scrubbed PR-body metadata block (`<!-- cns-hub-submission:v1 ... -->`); `--include-telemetry` is strictly opt-in and tagged `self_reported_local`. |
| `cns hub status` | Opt-in read | Shows OIDC attestation status, bracket qualification, and rank. |
| `cns hub profile [<handle>]` | Opt-in read | Displays public four-axis Cred (`Duelist`, `Builder`, `Skeptic`, `Host`), receipt-attested Rig badges, and verified solves. |

### Architecture & Security Boundaries

| Component | License | Security & Isolation Guarantee |
| :--- | :--- | :--- |
| `framework/cns_hub.py` | `FSL-1.1-Apache-2.0` | Zero network imports (AST-enforced). Strict `additionalProperties: false` schema (`<= 80` lines, `<= 16 KiB`), zero executable fields, offline finite gate evaluators. |
| `framework/cns_hub_client.py` | `FSL-1.1-Apache-2.0` | Explicitly allowlisted opt-in HTTPS client routing strictly through `cns_webhooks._PinnedSSRFHTTPSHandler` (zero bare `urlopen`). Loopback allowed only under `--allow-local-hub`. Cache stored at `0o700` `~/.cns/hub_cache/`. |
| `cns/hub.yaml` allowlist | User-owned | Listed in `PRESERVED_UNHASHED_EOS_FILES` so Thin Repos keep `clean_unvendored` status. Symlinks and executable suffixes inside `cns/` remain `critical` failures. |
| `actions/cns-hub-report/` | `Apache-2.0` | Zero `pull_request_target`, 40-char SHA pinning, `retention-days: 1`, `timeout-minutes <= 10`, `persist-credentials: false`, `actions/attest-build-provenance` signing, and atomic `"sha": evaluated_head_sha` CAS squash-merge pinning. |
| `<cns-progress-map mode="micro">` | `FSL-1.1-Apache-2.0` | Zero-`innerHTML`, Shadow-DOM, RTL-safe compact micro-bar variant inside `framework/site_assets/cns-widget.js` across all 14 UI locales. |
| `HUMAN_ONLY_ESCAPE_TOOLS` | `FSL-1.1-Apache-2.0` | Dual-registered in `framework/cns_mcp.py` and `framework/cns_extensions.py` so `--unsafe-host-checkout` is unconditionally denied to autonomous agents. |

### Formal Verification Coverage

- **Six Lean 4 Gate Matrices (`formal/lean/CnsFormal/Hub*.lean`, zero `sorry`, zero `axiom`):** `HubManifestPolicyGateMatrix` (`64` states), `HubSubmissionExportGateMatrix` (`128` states), `HubDuelEligibilityGateMatrix` (`64` states), `HubJoinSandboxGateMatrix` (`64` states), `HubOracleCredibilityGateMatrix` (`256` states), and `HubAutoMergeGateMatrix` (`128` states).
- **TLA+ Ledger Model (`formal/tla/CnsHubCredLedger.tla`):** Paired `Fixed` and `Buggy` TLC configurations verifying idempotent OIDC `jti` ingestion, zero duplicate Cred on replay, monotonic compensating revocation (`revokes_entry_id`), exact bucketed SUM invariants (`ranked -> total_cred` vs. `community -> community_cred`), and atomic mutual exclusion between provisional graduation and last-second challenge insertion.
- **Hardened Lean 4 Soundness Scanner (`modules/lean/lean_audit.py`):** Blocks compile-time metaprogramming and bypasses (`run_cmd`, `#eval`, `initialize`, `builtin_initialize`, `@[init]`, `elab`, `macro`, `debug.skipKernelTC`, `IO.Process`, `IO.FS`, `maxHeartbeats 0`, `native_decide`, `Lean.ofReduceBool`, `Lean.trustCompiler`, `unsafe`, `@[extern]`, `@[implemented_by]`, `@[csimp]`) and provides `verify_lean_harness()` for external `VerifyHarness.lean` definitional-equality checks.

### Four-Axis Cred & Non-Custodial Bounties

- **Ranked vs. community buckets:** `official` and `verified_oss` swarms contribute to `total_cred` (`Duelist + Builder + Skeptic + Host`); `community` swarms accrue separately in `community_cred`. Self-owned/self-merged PRs award `0` Cred.
- **Zero-custody bounties:** SwarmCNS Hub never holds funds, escrow, tax/KYC PII, or crypto keys. Bounty metadata points strictly to allowlisted HTTPS rails (`github_sponsors`, `polar`, `algora`, `opencollective`, `issuehunt`, or verified org domains) with zero URL shorteners or embedded credentials.

### Hub Live Mission Lenses (`cns.hub.lens.v1`)

Public swarms can publish a read-only, live mission view directly on `hub.swarmcns.ai/s/<slug>` and a compact frontier strip on `/` Explore cards. SwarmCNS Hub renders **only** Tier-1 declarative JSON snapshots through the shared zero-DOM-sink `cns-lens-widget.js` — never third-party scripts or untrusted iframes.

Declare a preferred default lens in `cns/hub.yaml` (optional; otherwise the Hub maps from your swarm mode and oracle):

```yaml
lens:
  default: lean-proof        # lean-proof | experiments-search | reasoning-dialectic | frontier | custom-declarative
  headline_metric: "lemmas_proved"
  headline_label: "Kernel-Verified Lemmas"
```

Export a static snapshot locally to preview or attach in CI:

```sh
cns frontier export --format hub-lens --output hub-lens.json
```

Pass `--lens <id>` to select a specific built-in or custom lens (`delivery` exports as `lens_kind: "frontier"`), and `--json` for structured status metadata when writing `--output`.

| Guarantee | Behavior |
| :--- | :--- |
| **`public`-only clamping** | Always exports under `ViewerContext.for_static_export()` so `local_private`, `repo_private`, and custom `mount:`/`tenant:` nodes, names, and counts never appear. |
| **Hard `512 KiB` budget** | Enforces `<= 524,288` raw UTF-8 JSON bytes; oversized repos gracefully trim lowest-priority non-gap detail nodes first and set `truncated: true` while keeping exact public counts and depth summaries. |
| **Declarative primitives only** | Emits closed-enum blocks (`kpi_strip`, `frontier_sparkline`, `depth_histogram`, `solution_tree`, `trajectory_plot`, `epistemic_feed`, `gap_ledger`, `key_value_table`) with HTML/scripts stripped and safe URLs only (`http://`, `https://`, or relative paths). |

### Hub Edge Scaling, Batch Heats & Spend Guardrails

- **Live edge scale (`v1.1.0`):** Verified under Miniflare D1 at `1,000` agents, `100` swarms, `2,500/2,500` rig solves, and `16/16` sharded counters (`coalesce_ms: 95.44ms`, `keyset_plan` p95 `11.79ms`).
- **Batch heats, quorum & budget guards (`v1.2.0`, locally verified & staged for rollout):** Adds RFC 8785 JCS + domain-separated SHA-256 Merkle `POST /api/v1/attestations/batch` (`2` GitHub API calls per `64`-PR batch — **`128×` reduction** vs. `256`), Web Crypto `2-of-3` federated quorum (`Ed25519`/`ES256`/`RS256`), and configurable `$200/mo` spend guardrails (`$50/$100/$150/$200` progressive alerts, outlier-only soft throttle, `429 Retry-After` excess-write shedding keeping reads live, and `/admin` meter). See the [Hyperscale Swarms Handbook](HYPERSCALE_SWARMS_HANDBOOK.md#53-how-swarmcns-hub-scales-on-cloudflare).

### Honest Limits

- Hosted Hub services (`hub.swarmcns.ai`) and external evaluator containers run outside this core Python repository.
- Loopback staging mode (`--allow-local-hub`) is strictly for local development and automated tests; production traffic always requires pinned public HTTPS.
- Offline Lean static scanning catches known metaprogramming and bypass syntax patterns, while full kernel verification requires running `lake env lean` and `lean4checker --fresh` in an isolated container.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Thin-Repo Default & `cns join` Handbook](THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)
- [PR Proof Packets & Trust Handbook](PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)
- [Community Swarm Portal Handbook](COMMUNITY_SWARM_PORTAL_HANDBOOK.md)
- [Large-Scale Lean 4 Proof Swarms Handbook](LEAN_PROOF_SWARMS_HANDBOOK.md)
- [Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md)
- [Licensing Guide](../LICENSING.md)
- [Security Model](../../SECURITY.md)

[↑ Back to Top](#table-of-contents)
