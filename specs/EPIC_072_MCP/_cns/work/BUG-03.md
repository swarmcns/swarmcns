---
id: BUG-03
title: "Narrow cns_followon_resolve HumanOnlyEscapeDenied for verified done-card unblocking follow-ons"
kind: bug
severity: P1
stage: BUG
stream: S1
lane: null
gate: null
status: done
fast_filed: true
owner: null
completed_by: coordinator
skeptic_by: verifier-delta
writer_tool: antigravity
cross_model_attestation: transcript_corroborated
session_tool: antigravity
session_id: "51f2f8e8-0890-41d3-bb53-2aac88c0ba2d"
owns_paths: ["framework/cns_mcp.py", "framework/CNS_ASSISTANT_KNOWLEDGE.md", "CHANGELOG.md", "tests/test_v2161_mcp_perf_and_batch.py"]
claim_epoch: 1
depends_on: []
decisions: []
spec: []
evidence: ["specs/EPIC_072_MCP/evidence/verify-BUG-03.log"]
evidence_hashes: {"specs/EPIC_072_MCP/evidence/verify-BUG-03.log": "sha256:4cd06f2e6ac8db1458c0d457dff360a793323f04c4bd92e0d21879e2dfc90d53"}
tags: [bug]
created: "2026-12-29"
created_by: owner
updated: "2026-12-29"
---

# BUG-03 — Narrow cns_followon_resolve HumanOnlyEscapeDenied for verified done-card unblocking follow-ons

## Scope

Narrow framework/cns_mcp.py _tool_followon_resolve so kind==decision and action!=done (answer/defer/drop) on unblocks_chain/unblocks_stream remain unconditionally HumanOnlyEscapeDenied, while action==done on non-decision unblocking follow-ons is permitted only when backed by a viewer-visible done card with an intact SHA-256 verify receipt checked via cns_proof.check_receipt_integrity, with comprehensive regression tests.

## Acceptance

- `cns_followon_resolve` unconditionally raises `HumanOnlyEscapeDenied` for `kind == "decision"` and for `action != "done"` (`answer`, `defer`, `drop`) on `unblocks_chain` / `unblocks_stream` follow-ons.
- `action == "done"` on non-decision `unblocks_chain` / `unblocks_stream` follow-ons succeeds over MCP only when backed by a viewer-visible `done` card (`promoted_card_ref` or `(source_epic, source_card)` — never caller-substituted `args["epic"]`) passing `cns_proof.check_receipt_integrity(..., strict=True, require_hashes=True, check_mirror=True, enforce_v2_fields=True)`.
- Enforces `server.bind_epic` / `server.bind_card` token bindings and canonical `_epic_scope_info` / `_derive_effective_card_scope` non-public redaction on `verified_card_ref` with zero existence oracles.
- Regression tests in `tests/test_v2161_mcp_perf_and_batch.py` and `tests/test_v230_cli_and_mcp.py` pass with zero P0/P1/P2 findings from cold `@verifier-delta`.

## Key facts

- Touched files: `framework/cns_mcp.py`, `CHANGELOG.md`, `tests/test_v2161_mcp_perf_and_batch.py`.
- Helpers: `_enforce_followon_token_binding`, `_verify_followon_done_card_receipt`, `_tool_followon_resolve`.

## History

- 2026-12-29 21:41 ET — created (todo).
- 2026-12-29 21:41 ET — status todo → in_progress; agent coordinator assigned. Claimed for execution
- 2026-12-29 22:16 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_v2161_mcp_perf_and_batch.py -k bug03`: PASS (exit 0, 2.674s), receipt specs/EPIC_072_MCP/evidence/verify-BUG-03.log [sha256:4cd06f2e6ac8].
- 2026-12-29 22:17 ET — status in_progress → done; cleared agent coordinator (started 2026-12-29 21:41). Narrowed cns_followon_resolve guard for verified done cards with intact SHA-256 receipts, token bind_epic/bind_card enforcement, zero existence oracle, and canonical scope redaction; verifier-delta PASS (0 P0/P1/P2).

## Remaining

none
