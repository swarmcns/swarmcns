# `068_000_VER` — Blind Review Isolation, Declarative Action Policy Gate, Single-Use Approvals & Zero-Secret Gateway (`v2.14.0`)

## 1. Executive Summary

As autonomous swarms move from local code editing to running external APIs, publishing releases, interacting with business tools, and joining public volunteer compute pools, prompt-level safety instructions are not enough:
1. **Reviewer Anchoring:** Even with `Writer != Auditor`, a reviewer reading the worker's persuasive rationale or notes can rubber-stamp subtle bugs.
2. **All-or-Nothing Permissions:** Giving an agent blanket write/deploy/email access is dangerous, while blocking everything forces humans to do work manually.
3. **Prompt-Injection Secret Exfiltration:** Any API token present in a worker's environment can be exfiltrated if the worker processes untrusted external content.
4. **Volunteer Compute Safety:** Contributors joining public SwarmCNS Hub swarms need hard local subscription caps and proof that zero personal files/keys/memory reach the swarm lane.

**`EPIC_068_VER`** delivers four formally verified, zero-dependency security and verification primitives (Lean 4 `#102`–`#104` + TLA+ `#19`) while preserving zero overhead on default local workflows.

## 2. Child Specification

- **`068_001_VER`** — [068_001_VER_BLIND_REVIEW_ACTION_POLICY_AND_CREDENTIAL_GATEWAY.md](068_001_VER_BLIND_REVIEW_ACTION_POLICY_AND_CREDENTIAL_GATEWAY.md):
  1. Reasoning-Stripped Blind Review (`--blind-review` / `cns review-packet <CARD> --blind`) + Blind Cross-Vendor Round-Trip check (`✓`).
  2. Declarative Default-Deny Action Policy Gate (`cns/action_policy.yaml`) + Per-Action `Read / Write / Destructive` Single-Use Approval Tokens (`cns approve-action`), verified by `ActionPolicyGateMatrix.lean` (`#102`), `SingleUseApprovalGateMatrix.lean` (`#103`), and `CnsSingleUseApproval.tla` (`#19`).
  3. Loopback Credential-Isolated Tool & OpenAPI Gateway (`cns openapi proxy` / local secret-injecting MCP bridge), verified by `CredentialGatewayGateMatrix.lean` (`#104`).
  4. Volunteer Subscription Caps (`--share`, 5h/weekly reserve, AC/idle guards) & `cns lane-check` isolation verifier for SwarmCNS Hub swarms.

## 3. Sequencing & Execution Gates

- **Stage `S1` (Blind Review & Declarative Policy Core):** `S1-01` (`--blind-review` reasoning-stripped packet + blind round-trip check), `S1-02` (`cns/action_policy.yaml` evaluator + `cns approve-action` single-use tokens + Lean 4 `#102`/`#103` + TLA+ `#19`).
- **Stage `S2` (Zero-Secret Gateway, Volunteer Lane-Check & Dashboard UX):** `S2-01` (Loopback credential-isolated OpenAPI/MCP gateway + Lean 4 `#104`), `S2-02` (Volunteer subscription caps + `cns lane-check` isolation verifier), `S2-03` (14-locale Dashboard **Pending Action Approvals** panel with 1-click single-use Approve/Deny + Handbook #54 + docs/i18n sync).
- **Stage `S3` (Release Gates):** `S3-01` (Cross-seam security audit, chaos fuzzing, cold cross-model `@verifier` `0 P0/P1/P2`, Release Playbook Gates 1–5).

_Live execution state lives exclusively in `_cns/STATE.md` and `_cns/work/*.md`._
