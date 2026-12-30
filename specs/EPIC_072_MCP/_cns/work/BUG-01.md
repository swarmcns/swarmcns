---
id: BUG-01
title: "Fix PRIV-05 false positive on board MSG-* reply_to IDs in messages.jsonl"
kind: bug
severity: P1
stage: BUG
lane: null
gate: null
status: done
fast_filed: true
owner: null
skeptic_by: verifier
session_id: "51f2f8e8-0890-41d3-bb53-2aac88c0ba2d"
owns_paths: ["framework/cns_privacy.py", "tests/test_v2161_mcp_perf_and_batch.py"]
depends_on: []
decisions: []
spec: []
evidence: ["specs/EPIC_072_MCP/evidence/verify-BUG-01.log"]
evidence_hashes: {"specs/EPIC_072_MCP/evidence/verify-BUG-01.log": "sha256:30846c14ab9ff59694f2412c3242d58c77afba9c6cedae45bfce8d0cd8b8a60d"}
tags: [bug]
created: "2026-12-29"
created_by: owner
updated: "2026-12-29"
---

# BUG-01 — Fix PRIV-05 false positive on board MSG-* reply_to IDs in messages.jsonl

## Scope

Fix PRIV-05 carrier JSONL check in framework/cns_privacy.py so SwarmCNS board schema reply_to values matching MSG-* message IDs do not false-positive as email PII, while continuing to flag actual email addresses or non-MSG reply_to PII.

## Acceptance

- `_priv05_mapping_hits()` and `_priv05_lexical_hits()` exempt strict board `MSG-YYYYMMDD-HHMMSS-<hex>` `reply_to` IDs while continuing to flag email addresses, arbitrary strings, and `MSG-*`-prefixed email smuggling payloads.
- Verified by `tests/test_v2161_mcp_perf_and_batch.py::test_priv05_ignores_board_msg_id_reply_to_but_catches_email_pii`.

## Key facts

- Strict regex in `framework/cns_privacy.py` (`_PRIV05_BOARD_MSG_ID_RE` + bounded `_PRIV05_LEXICAL_MARKERS` lookahead).

## History

- 2026-12-29 17:33 ET — created (todo).
- 2026-12-29 18:31 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_v2161_mcp_perf_and_batch.py -k test_priv05_ignores_board_msg_id_reply_to_but_catches_email_pii`: PASS (exit 0, 0.371s), receipt specs/EPIC_072_MCP/evidence/verify-BUG-01.log [sha256:30846c14ab9f].
- 2026-12-29 18:31 ET — status todo → done. Cold Cross-Model Verifier Round-3 PASS (0 P0, 0 P1, 0 P2)

## Remaining

none
