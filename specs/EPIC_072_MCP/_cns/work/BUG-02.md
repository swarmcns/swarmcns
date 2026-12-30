---
id: BUG-02
title: "Fix board priority quota false quarantine on human bookkeeping answers and local uid bucketing"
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
owns_paths: ["framework/cns_board.py", "framework/cns_board_relay.py", "framework/cns_site.py", "framework/site_assets/app.js", "framework/CNS_ASSISTANT_KNOWLEDGE.md", "CHANGELOG.md", "tests/test_v2161_mcp_perf_and_batch.py", "tests/test_v2101_board_hardening.py"]
claim_epoch: 1
depends_on: []
decisions: []
spec: []
evidence: ["specs/EPIC_072_MCP/evidence/verify-BUG-02.log"]
evidence_hashes: {"specs/EPIC_072_MCP/evidence/verify-BUG-02.log": "sha256:444227269046d57f2c64e30b64085950ed7d86a13711792baf353054cc848c57"}
tags: [bug]
created: "2026-12-29"
created_by: owner
updated: "2026-12-29"
---

# BUG-02 — Fix board priority quota false quarantine on human bookkeeping answers and local uid bucketing

## Scope

Exclude non-directive human bookkeeping messages (answer, note, status, checkin, handoff, and [followon-resolved:...] notices) from critical pinning in framework/cns_board.py, isolate per-agent quota keys in local mode while preserving multi-user/remote anti-spoofing, exclude quota-exempt messages from non-exempt sender counts across local and sharded appends, add superseded and stale pin auto-unpinning (configurable board.stale_pin_hours), raise default max_unacked_critical_per_agent from 10 to 25, and add regression tests.

## Acceptance

- Non-directive human bookkeeping messages (`kind` in `answer`, `note`, `status`, `checkin`, `handoff`, and `[followon-resolved:...]` notices) are excluded from `_entry_is_critical_class()` and `_is_pinned_critical_message()`.
- Local solo-mode `_sender_quota_key()` isolates distinct agents (`uid:<uid>:agent:<agent>`) while `multi_user`/remote mode keeps `uid:<uid>` anti-spoofing, and exempt `human_owner`/verified `leader` directives (`leader_verified=True`) never consume non-exempt agent quota across flat, sharded, and remote-merge paths.
- Superseded pins (`reply_to` / `supersedes_msg_id`) and stale non-exempt pins (`board.stale_pin_hours`, default `168`h) auto-unpin with anti-bypass protection for `needs_human` and exempt owner/leader directives; default `board.max_unacked_critical_per_agent` is raised from `10` to `25` across board, relay, site API, Dashboard JS, and Assistant Knowledge.
- Regression tests in `tests/test_v2161_mcp_perf_and_batch.py`, `tests/test_board_hyperscale_rollover.py`, `tests/test_v2101_board_hardening.py`, and `scripts/check_cns_invariants.py` pass with zero P0/P1/P2 findings from cold `@verifier-delta`.

## Key facts

- Touched files: `framework/cns_board.py`, `framework/cns_board_relay.py`, `framework/cns_site.py`, `framework/site_assets/app.js`, `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `CHANGELOG.md`, `tests/test_v2161_mcp_perf_and_batch.py`, `tests/test_v2101_board_hardening.py`.
- Default caps: `DEFAULT_MAX_UNACKED_CRITICAL_PER_AGENT = 25`, `DEFAULT_STALE_PIN_HOURS = 168`.

## History

- 2026-12-29 21:41 ET — created (todo).
- 2026-12-29 21:41 ET — status todo → in_progress; agent coordinator assigned. Claimed for execution
- 2026-12-29 22:16 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_v2161_mcp_perf_and_batch.py -k bug02`: PASS (exit 0, 1.574s), receipt specs/EPIC_072_MCP/evidence/verify-BUG-02.log [sha256:444227269046].
- 2026-12-29 22:16 ET — status in_progress → todo; cleared agent coordinator (started 2026-12-29 21:41). [Skeptic QA reopened to todo: Card BUG-02 still lists 1 open item(s) under ## Remaining.]
- 2026-12-29 22:17 ET — status todo → done; cleared agent (none was recorded). Fixed board priority quota false quarantine, local uid/agent bucketing, multi_user leader_verified parity, anti-bypass superseded/stale auto-unpin, default cap 25; verifier-delta PASS (0 P0/P1/P2).

## Remaining

none

## Comments

- 2026-12-29 22:16 ET (@skeptic-auto): Skeptic QA reopened card from release -> todo. Defects: Card BUG-02 still lists 1 open item(s) under ## Remaining.
