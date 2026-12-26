---
id: BUG-01
title: "Wave 1 (v2.10.1): SwarmCNS core live bugfix & hardening patch"
kind: bug
severity: P1
stage: S1
lane: null
gate: null
status: todo
owner: null
owns_paths: ["framework/cns_board.py", "framework/cns_ambient.py", "framework/cns_worktree.py", "framework/cns_privacy.py", "framework/cns_site.py", "tests/test_v2101_hardening_patch.py"]
depends_on: []
decisions: [D-20261226-01, D-20261226-03, D-20261226-06, D-20261226-07]
spec: ["066_001_HSC §2.1"]
evidence: []
tags: [bug]
created: "2026-12-26"
created_by: owner
updated: "2026-12-26"
---

# BUG-01 — Wave 1 (v2.10.1): SwarmCNS core live bugfix & hardening patch

## Scope

Fix all live SwarmCNS bugs uncovered by EPIC_066 Crucible with zero Tier-0 overhead: priority-preserving rollover in _save_messages_unlocked and _merge_messages (archiving overflow instead of silent drops, protecting unacked critical/directive/escalation), _resolve_epic_recipients_unlocked epic:<ID> routing (stop silent @all broadcasts), O(M+S) id->idx cursor dict, stat-gated _watch_board_wake_on_message, TTL archive pruning for resolved conflicts in ambient.json, fix /api/board/archive private-filter limit=100_000 bug, lazy opt-in worktree port allocation (lifting 6,143-slot ceiling), and O(tokens) frozenset replacement for giant exact_private_ids regex in cns_privacy.py.

## Acceptance

All 7 live bugfixes ship with unit + regression tests, zero breaking Tier-0 layout changes, zero sqlite3 imports on git_plain, and full pytest green.

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-26 18:57 ET — created (todo).

## Remaining

<What is left; 'none' when done.>
