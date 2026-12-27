# `068_001_VER` — Blind Review Isolation, Declarative Action Policy Gate, Single-Use Approvals & Credential-Isolated Gateway

## 1. Reasoning-Stripped Blind Review (`--blind-review`) & Round-Trip Verification

### 1.1 Why
When an auditor reads a worker's card `History`, commit message prose, or chain-of-thought narrative, anchoring bias increases false-positive approvals.

### 1.2 Contract (`framework/cns_blind_review.py` + `cns review-packet`)
- `cns review-packet <CARD_ID> --epic <EPIC> --blind [--json]`:
  - Emits a strictly sanitized review bundle containing **only**:
    1. Card `id`, `owns_paths`, `## Acceptance`, and linked spec contract sections.
    2. Exact `git diff <base>..<head>` scoped to verified changes (with `outside_conflict` annotations if merge-resolved).
    3. Tamper-evident `Owned Files SHA-256` verification receipt + raw test command exit code/output + Blind Holdout results.
  - **Strips:** worker narrative comments, `History` notes, self-assessment claims, commit body rationales, and model/agent identity.
- Integrates with `cns release --skeptic-by <auditor> --blind-review` (opt-in repo policy `review.blind_mode: true`) and records `blind_review: true` + `packet_sha256` inside the PR Proof Packet.
- **Blind Cross-Vendor Round-Trip (`✓`):** Opt-in helper (`cns verify-roundtrip`) for formal/spec artifacts where Model Family A translates formal artifact → natural-language statement, Model Family B (blind to the formal source) translates natural language → formal statement, and the deterministic verifier checks equivalence.

## 2. Declarative Action Policy Gate (`cns/action_policy.yaml`) & Single-Use Approval Tokens

### 2.1 Practical Use Case
When an autonomous agent wants to perform a sensitive external or irreversible action — e.g., sending an outbound email (`cns email`), invoking a mutating external API (`cns openapi call --execute`), publishing a release tag, merging to `main`, or deleting a branch — a human operator should never have to choose between *"give the agent permanent admin access"* and *"disable automation entirely."*

Instead:
1. Every tool/action declares an `effect_class` (`read` | `write` | `destructive` | `external_outbound`).
2. `cns/action_policy.yaml` defines deterministic, **LLM-external, default-deny** rules (Cedar-inspired `permit` / `forbid` / `ask` over `actor`, `profile`, `tool`, `effect_class`, `target_resource`, and `scope_id`). `forbid` always dominates `permit`, and `HUMAN_ONLY_ESCAPE_TOOLS` remain unconditionally forbidden.
3. When a rule evaluates to `ask`, the action halts cleanly with `outcome_state: "needs_human"` and creates a pending approval request bound to exact parameters:
   - `approval_hash = SHA-256(canonical_json({repo_id, agent, tool, args_canonical, effect_class, nonce}))`
4. The human reviews the exact action + arguments in CLI (`cns approve-action <REQ_ID>`) or Dashboard (**Pending Action Approvals**) and mints a **single-use, short-TTL (default 10m) approval token** stored in `0o600` `.cns-local/approvals.sqlite` (or atomic JSON ledger).
5. On retry, the gate verifies: token exists, matches `approval_hash` byte-for-byte (cannot be reused for modified arguments!), is unexpired, and atomically marks it `consumed` under `flock` before executing **once** — preventing replay attacks and prompt-injection argument tampering.

### 2.2 Formal Verification
- **`ActionPolicyGateMatrix.lean` (`#102`):** Finite-domain proof that `forbid` dominates `permit`, unknown actions fail closed to `deny`, `HUMAN_ONLY_ESCAPE_TOOLS` are never permitted, and policy cannot weaken Layer 0.5 Constitution or `PRIV-06`.
- **`SingleUseApprovalGateMatrix.lean` (`#103`):** Proof that execution requires exact `args_sha256` match, unexpired TTL, non-consumed status, and human-origin signature.
- **`CnsSingleUseApproval.tla` (`#19`):** Concurrent multi-agent TLC model proving zero double-consume races (exactly-once execution under concurrent retries) and zero replay after expiry/revocation.

## 3. Loopback Credential-Isolated Tool & OpenAPI Gateway (`framework/cns_cred_gateway.py`)

- Upgrades `cns openapi` and optional local HTTP MCP bridges so worker sandboxes (`--network=none` or stripped env vars) **never possess raw API tokens, OAuth secrets, or bearer keys**.
- A loopback-only (`127.0.0.1`) credential-injecting broker runs outside the worker sandbox, reads secrets from `0o600` `.cns-local/vault/` or OS keychain, evaluates `cns/action_policy.yaml` + single-use approval tokens + frozen SSRF host allowlist, injects credentials only onto the outbound request, and scrubs response headers/echoed tokens before returning sanitized output to the worker.
- Verified by **`CredentialGatewayGateMatrix.lean` (`#104`)** proving fail-closed SSRF allowlist, zero credential forwarding to unapproved hosts, and mandatory policy evaluation before injection.

## 4. Volunteer Subscription Caps & `cns lane-check` Isolation (SwarmCNS Hub)

- For contributors joining public swarms via `cns join` / `hub.swarmcns.ai`:
  - Declarative local quota config (`~/.cns/volunteer_limits.yaml`): `--share <pct>` (default `20%`), weekly/5h reserve ceilings, `ac_power_only: true`, `idle_only: true`, `min_free_disk_gb`, and `max_ram_pct`.
  - `cns lane-check`: Runs a deterministic dry-run probe proving that a volunteer swarm lane has zero access to personal `~/.ssh`, `~/.aws`, personal memory/CLAUDE.md/AGENTS.md, API key env vars, or private sibling repos, and screens outbound posts for local paths, emails, and usernames before submission.

## 5. Acceptance Criteria

- All 3 Lean 4 modules (`#102`–`#104`) compile with `0 sorry` / `0 axiom`; `CnsSingleUseApproval.tla` (`#19`) passes Fixed + Buggy TLC runs.
- Zero-mock tests prove: (a) blind review strips all worker notes/history, (b) modifying a single byte of tool arguments rejects a single-use approval token, (c) concurrent replay hits exactly-once enforcement, (d) credential gateway never leaks raw tokens to worker stdout/env, and (e) `cns lane-check` catches injected personal-path/key leaks.
- 14-locale RTL Dashboard **Pending Action Approvals** UI passes real-browser QA and `tests/test_i18n_v110.py`.
