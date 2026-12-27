# Blind Review, Action Policy Gate & Credential Gateway Handbook

A practical guide to keeping autonomous AI reviews unbiased, gating sensitive tool calls behind single-use human approvals, isolating API credentials outside agent sandboxes, and verifying volunteer swarm lanes before joining public projects. Written for both **developers adopting SwarmCNS safeguards for the first time** and **security engineers configuring strict enforcement policies**.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

Autonomous coding agents work fast, which introduces four distinct trust boundaries: **auditor bias**, **over-broad tool permissions**, **raw secret exposure**, and **accidental personal-file leaks on volunteer machines**. SwarmCNS solves all four with small, deterministic, zero-network primitives that live outside the language model.

- **Blind Review (`cns review-packet --blind`):** Strips worker comments, self-assessments, history logs, and model identity from a review bundle so auditors evaluate only the acceptance criteria, scoped diff, and test receipts.
- **Cross-Vendor Round-Trip (`cns verify-roundtrip`):** Verifies formal or spec statements by having one model family translate source to natural language, a second blind model family translate back, and a deterministic checker confirm equivalence.
- **Action Policy Gate & Single-Use Approvals (`cns/action_policy.yaml` + `cns approve-action`):** Evaluates every tool call with default-deny rules (`permit`, `forbid`, or `ask`). When a rule asks for sign-off, the human approves the exact parameter hash once and mints a short-TTL single-use token (CLI or Dashboard).
- **Credential-Isolated Loopback Gateway (`cns openapi proxy`):** Keeps API keys and bearer tokens out of worker sandboxes. A loopback-only proxy injects credentials from local vault storage only after passing host allowlist checks and action policy evaluation, then scrubs echoed tokens from responses.
- **Volunteer Lane Isolation (`cns lane-check` + `~/.cns/volunteer_limits.yaml`):** Dry-run checks that a volunteer workspace cannot access personal SSH keys, cloud credentials, or sibling repos, enforces subscription quota caps and hardware guards, and screens outbound text before submission.

All five controls are **non-destructive and opt-in**: existing workflows stay quiet until you pass `--blind`, create `cns/action_policy.yaml`, start `cns openapi proxy`, or join a volunteer swarm.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Role / Team | Trigger | Safeguard Used | Practical Outcome |
| :--- | :--- | :--- | :--- |
| **Security & PR Reviewers** | Auditor rubber-stamps a change after reading persuasive agent narrative | `cns review-packet --blind` | Auditor sees only requirements, exact diff, SHA-256 receipts, and raw test output |
| **Formal Methods & Spec Teams** | Checking whether a Lean 4 theorem actually matches its plain-English intent | `cns verify-roundtrip` | Catches silent spec drift via two blind model families and a deterministic verifier |
| **Platform & Release Engineers** | Agents need to call mutating APIs or delete resources without permanent admin keys | `cns/action_policy.yaml` + `cns approve-action` | Action halts for human sign-off bound to exact arguments; token works once and expires in 5 minutes |
| **Sandboxed Worker Operators** | Running `--network=none` or untrusted workers that call external OpenAPI services | `cns openapi proxy` | Workers never see raw tokens in env vars, stdout, or response headers |
| **Open-Source Volunteers** | Contributing idle subscription capacity to public SwarmCNS Hub projects | `cns lane-check` + `~/.cns/volunteer_limits.yaml` | Blocks personal path/key leaks and stops automatically when quota or battery limits hit |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Suppose a team runs an autonomous release helper that proposes a mutating OpenAPI call to notify a staging tracker after a card finishes.

1. **Blind audit first:** Before releasing the code card, the reviewer generates a reasoning-stripped packet with `cns review-packet`. All worker commentary, history notes, and model names vanish; only the acceptance checklist, scoped Git diff, `Owned Files SHA-256` receipt, and raw test logs remain.
2. **Action hits `ask` rule:** The agent attempts the mutating API call. `cns/action_policy.yaml` matches `effect_class: write` for that endpoint and returns `needs_human` with a pending request ID (`apr-...`), exact argument preview, and SHA-256 digest.
3. **Human reviews once:** On the writable Dashboard (**Audit & Rules → Pending Action Approvals**, or the topbar **Approvals** badge when items are waiting) or via CLI, the operator inspects the exact tool name, resource, rules, and JSON arguments preview.
4. **Single-use execution:** Clicking **Approve** (or running `cns approve-action <request_id>`) mints a one-time `cnsapr_...` token valid for 300 seconds by default. The Dashboard shows it once in a dismissible panel and never writes it to browser storage. When the agent retries with the exact same arguments, the gate consumes the token atomically once; modifying even one byte of arguments or replaying the token fails closed.
5. **Credential injection stays isolated:** The worker sends its request to the loopback gateway (`127.0.0.1`). The gateway verifies the frozen host allowlist, evaluates the action policy and token, injects the vault credential on the outbound request, and scrubs any echoed secret from the returned payload.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Run a Blind Review Packet

Generate a sanitized review bundle for any card on an active epic. Pass `--json` when feeding an automated reviewer script.

```bash
# Emit a human-readable blind review packet
cns review-packet S1-01 --epic specs/EPIC_001_EXAMPLE --blind

# Emit JSON scoped to an explicit commit range with holdout summary
cns review-packet S1-01 --epic specs/EPIC_001_EXAMPLE --blind --base HEAD~1 --head HEAD --json
```

### Step 2: Verify a Blind Cross-Vendor Round-Trip

Run a round-trip check between two distinct model families (translator and checker must belong to different vendor families, and the checker must stay blind to the original source).

```bash
# Verify a new blind cross-vendor round-trip and emit a receipt
cns verify-roundtrip --subject-id lean:Main.theorem --source-file theorem.lean --intermediate-file summary.txt --backtranslated-file back.lean --translator-model family-a-model --checker-model family-b-model --output roundtrip.json --json

# Validate an existing round-trip receipt file
cns verify-roundtrip --receipt roundtrip.json --json
```

### Step 3: Add `cns/action_policy.yaml` and Approve Pending Requests

Create `cns/action_policy.yaml` in your repository to define deterministic `permit`, `forbid`, and `ask` rules. Remember: `forbid` always dominates `permit`, and unmatched requests fail closed to deny.

```yaml
schema_version: "1"
default_effect: deny
rules:
  - id: allow-read-ops
    effect: permit
    effect_class: read
    tools: ["openapi:*"]
  - id: ask-write-ops
    effect: ask
    effect_class: write
    tools: ["openapi:*"]
  - id: forbid-destructive-ops
    effect: forbid
    effect_class: destructive
    tools: ["*"]
```

Inspect, approve, or deny pending requests from the CLI (or use **Audit & Rules → Pending Action Approvals** on the writable local Dashboard):

```bash
# List currently pending requests
cns approve-action --list

# Include approved, consumed, and denied history
cns approve-action --list --all --json

# Approve a pending request and mint a single-use token (default TTL 300s)
cns approve-action REQ_ID --ttl 300 --approver owner

# Deny a pending request or revoke an unused approved token
cns approve-action REQ_ID --deny --reason "Arguments did not match ticket"
```

### Step 4: Start the Credential-Isolated Loopback Gateway

Keep API credentials outside worker sandboxes by validating your gateway configuration first, then binding strictly to loopback (`127.0.0.1` or `::1`).

```bash
# Validate bind address and frozen host allowlist without opening a socket
cns openapi proxy --bind 127.0.0.1 --port 8787 --allow-host api.example.com --check-only

# Run the loopback credential-injecting gateway for a repository
cns openapi proxy --bind 127.0.0.1 --port 8787 --allow-host api.example.com --repo .
```

### Step 5: Verify Volunteer Isolation & Subscription Caps

Before joining a public swarm with `cns join`, configure `~/.cns/volunteer_limits.yaml` and run `cns lane-check` to confirm your workspace stays isolated from personal files and credentials.

```yaml
schema: cns.volunteer_limits.v1
enabled: true
share_pct: 20
reserve_5h_pct: 20
reserve_weekly_pct: 20
ac_power_only: true
idle_only: true
min_idle_seconds: 300
min_free_disk_gb: 10
max_ram_pct: 85
```

```bash
# Run full volunteer lane isolation and quota checks
cns lane-check --repo . --json

# Override share cap temporarily and screen outbound text before posting
cns lane-check --repo . --share 15 --scrub-file draft_comment.md

# Run the lane check automatically during cns join
cns join --check-lane
```

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Blind Review & Round-Trip CLI Options

| Command | Flag | Behavior |
| :--- | :--- | :--- |
| `cns review-packet <CARD>` | `--blind` | Required flag to emit a reasoning-stripped packet (strips comments, `History`, self-assessments, and agent/model IDs) |
| `cns review-packet <CARD>` | `--base <ref>` / `--head <ref>` | Optional Git commit range for the scoped diff |
| `cns review-packet <CARD>` | `--outside-conflict <path>` | Annotate merge-resolved conflict path outside `owns_paths` (repeatable) |
| `cns review-packet <CARD>` | `--holdout-output <text>` | Attach sanitized holdout test output summary (repeatable) |
| `cns review-packet <CARD>` | `--public-only` | Evaluate packet access using a `public`-only viewer context |
| `cns review-packet <CARD>` | `--viewer-scopes <list>` | Comma-separated viewer scopes (defaults to local CLI core tiers) |
| `cns review-packet <CARD>` | `--output <path>` | Write packet to file (refused on RAM-only mounts with `allow_plaintext_disk_index=False`) |
| `cns verify-roundtrip` | `--receipt <path>` | Validate an existing `cns.epistemic.roundtrip.v1` receipt JSON file |
| `cns verify-roundtrip` | `--source-file` / `--intermediate-file` / `--backtranslated-file` | Input files for source, Model Family A output, and blind Model Family B back-translation |
| `cns verify-roundtrip` | `--translator-model` / `--checker-model` | Identifiers for the two distinct vendor model families |
| `cns verify-roundtrip` | `--no-blind` | Explicitly marks checker as non-blind (causes round-trip verification failure) |
| `cns verify-roundtrip` | `--direction` | Translation direction (default `formal_to_natural_to_formal`) |
| `cns verify-roundtrip` | `--deterministic-verifier` | Identifier of the deterministic equivalence verifier |

### 5.2 Action Policy Gate & Single-Use Token Guarantees

- **Policy file:** `cns/action_policy.yaml` (schema version `"1"`). Empty or malformed YAML fails closed with an error.
- **Effect classes:** `read`, `write`, and `destructive` (aliases such as `send`, `spend`, `mutate`, and `external_outbound` normalize to `write`; `delete`, `purge`, and `irreversible` normalize to `destructive`).
- **Precedence invariant:** Root human escape tools and Constitution violations are unconditionally denied. Explicit `forbid` always dominates `permit`, and unmatched actions fail closed to deny.
- **Ledger storage:** `0o600` `.cns-local/action_approvals.json`, protected by an exclusive `flock` lock file (`.cns-local/.action_approvals.lock`) and compare-and-swap writes. Only the SHA-256 digest of each minted token is stored on disk; the raw `cnsapr_...` token is returned once upon approval.
- **TTL defaults & bounds:** Default minted token TTL is `300` seconds (5 minutes), bounded between `10` seconds and `1800` seconds (30 minutes). Pending unapproved requests remain eligible for `3600` seconds (1 hour).
- **Dashboard API & security:**
  - `GET /api/action-approvals?all=1` requires `local_private` owner clearance (returns HTTP `403` otherwise) and returns `ok`, `writable`, `policy_exists`, `count`, `pending_count`, and sanitized `requests` (never exposes token hashes).
  - `POST /api/action-approvals/approve` and `POST /api/action-approvals/deny` require `--writable` mode, a valid `X-SwarmCNS-CSRF` header, and `local_private` owner clearance.
  - The Dashboard UI uses zero DOM HTML sinks, never persists one-time tokens in `localStorage` or `sessionStorage`, supports all 14 locales including Arabic and Hebrew RTL layout, and shows the CLI command (`cns approve-action <request_id>`) when running read-only.

### 5.3 Loopback Credential Gateway (`cns openapi proxy`)

- **Bind restriction:** Accepts loopback addresses only (`127.0.0.1` or `::1`). Non-loopback bind addresses fail closed.
- **Frozen host allowlist:** Repeat `--allow-host <host>` at startup. Outbound targets outside the allowlist are rejected before credential lookup or injection.
- **Local dev HTTP flag:** `--allow-loopback-http` permits plain `http://` targets strictly for loopback development tests.
- **Offline validation:** Use `--no-dns` to skip DNS pre-resolution in air-gapped environments, and `--check-only` to validate configuration without binding a TCP socket.
- **Secret isolation:** Reads secrets outside the worker sandbox (from `0o600` `.cns-local/vault/` or OS keychain), evaluates `cns/action_policy.yaml` before injecting auth headers, and scrubs echoed secrets from returned responses.

### 5.4 Volunteer Limits & `cns lane-check` Defaults

| Key (`~/.cns/volunteer_limits.yaml`) | Default | Purpose |
| :--- | :--- | :--- |
| `schema` | `cns.volunteer_limits.v1` | Configuration schema identifier |
| `enabled` | `true` | Toggle volunteer guard evaluation |
| `share_pct` | `20.0` | Maximum share of subscription quota allocated to volunteer lanes (`0..100`) |
| `reserve_5h_pct` | `20.0` | Minimum 5-hour quota percentage kept reserved for personal use |
| `reserve_weekly_pct` | `20.0` | Minimum weekly quota percentage kept reserved for personal use |
| `ac_power_only` | `true` | Require AC power before executing volunteer tasks |
| `idle_only` | `true` | Require the machine to be idle before executing volunteer tasks |
| `min_idle_seconds` | `300` | Minimum idle duration in seconds (5 minutes) |
| `min_free_disk_gb` | `10.0` | Minimum free disk space required in gigabytes |
| `max_ram_pct` | `85.0` | Maximum allowable RAM usage percentage |

`cns lane-check` exits `0` on pass and `2` on failure. Add `--strict-telemetry` to fail closed whenever host power, idle, disk, or RAM telemetry cannot be read, or `--skip-quota` to run only filesystem and symlink isolation probes.

### 5.5 Formal Verification Coverage & Honest Limits

- **Formal gates:** Decision matrices and concurrency invariants cover action policy precedence (`ActionPolicyGateMatrix.lean`), single-use token validity (`SingleUseApprovalGateMatrix.lean`), loopback credential gateway SSRF/policy ordering (`CredentialGatewayGateMatrix.lean`), and concurrent exactly-once consumption (`CnsSingleUseApproval.tla`).
- **Limits:** `cns review-packet --blind` strips SwarmCNS card narrative and metadata, but cannot prevent information embedded directly inside code comments or identifiers in the diff itself. Similarly, `cns lane-check` probes standard personal credential paths and symlink escapes, and should be paired with OS-level container sandboxing for untrusted code execution.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Handbooks Index](README.md)
- [Cross-Model Verification & Skeptic Handbook](CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- [Cloud Workers & Sandbox Handbook](CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md)
- [Thin-Repo & `cns join` Handbook](THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)
- [SwarmCNS Hub & Duels Handbook](SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- [Mission Lenses & View Plugins Handbook](MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- [Security Model](../../SECURITY.md)

[↑ Back to Top](#table-of-contents)
