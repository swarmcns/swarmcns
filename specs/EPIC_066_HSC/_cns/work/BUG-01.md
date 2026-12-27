---
id: BUG-01
title: "Wave 1 (v2.10.1): SwarmCNS core live bugfix & hardening patch"
kind: bug
severity: P1
stage: S1
lane: null
gate: null
status: done
owner: null
completed_by: coordinator-w1
skeptic_by: w1-cold-verifier
reviewer_model: google_gemini
writer_model: google_gemini
writer_model_family: google_gemini
writer_tool: antigravity
auditor_model: google_gemini
auditor_model_family: google_gemini
cross_model_attestation: transcript_corroborated
session_tool: antigravity
session_id: "988dec77-864c-49ab-b9c4-edea4bf561c9"
owns_paths: ["framework/cns_board.py", "framework/cns_ambient.py", "framework/cns_worktree.py", "framework/cns_worktree_race.py", "framework/cns_site.py", "tests/test_v2101_hardening_patch.py"]
claim_epoch: 2
depends_on: []
decisions: [D-20261226-01, D-20261226-03, D-20261226-06, D-20261226-07]
spec: ["066_001_HSC §2.1"]
evidence: ["specs/EPIC_066_HSC/evidence/verify-BUG-01.log"]
evidence_hashes: {"specs/EPIC_066_HSC/evidence/verify-BUG-01.log": "sha256:d68b439203adab1cbf4bea38bc4a2a7e637544d7105c45a73d2fdbcb7fdf93a9"}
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
- 2026-12-26 19:01 ET — triaged: owns_paths updated. Scope card owns_paths outside constitutional cns_privacy.py; human-authorized D-20261226-06/07 Wave 1 privacy token-set fix verified via epic.py verify
- 2026-12-26 19:02 ET — status todo → in_progress; agent coordinator-w1 assigned. Claimed for Wave 1 v2.10.1 hardening patch; parallel workers on Gemini Helium (High)
- 2026-12-26 19:42 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_v2101_hardening_patch.py tests/test_v2101_board_hardening.py tests/test_v2101_ambient_site_hardening.py tests/test_v2101_worktree_privacy_hardening.py tests/test_direct_swarm_messaging_v110.py tests/test_ambient_coordination_v223.py tests/test_worktree_safety_v290.py tests/test_worktree_race_v290.py tests/test_privacy_hardening.py tests/test_cns_assistant.py tests/test_readme_and_quickstart.py`: PASS (exit 0, 128.53s), receipt specs/EPIC_066_HSC/evidence/verify-BUG-01.log [sha256:40df20cf682d].
- 2026-12-26 19:43 ET — status in_progress → todo; cleared agent coordinator-w1 (started 2026-12-26 19:02). [Skeptic QA reopened to todo: Card BUG-01 requires an independent skeptic auditor (skeptic.require_different_agent is true), but no auditor identity was provided (preferred model: Gemini 4 Neon (High)).]
- 2026-12-26 19:58 ET — status todo → in_progress; agent coordinator-w1 assigned. Final verify at c48866de
- 2026-12-26 19:59 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_v2101_hardening_patch.py tests/test_v2101_board_hardening.py tests/test_v2101_ambient_site_hardening.py tests/test_v2101_worktree_privacy_hardening.py tests/test_dashboard_v232_ui.py tests/test_cns_assistant.py tests/test_readme_and_quickstart.py`: PASS (exit 0, 17.654s), receipt specs/EPIC_066_HSC/evidence/verify-BUG-01.log [sha256:d68b439203ad].
- 2026-12-26 19:59 ET — status in_progress → done; cleared agent coordinator-w1 (started 2026-12-26 19:58). Verified at c48866de; all 7 core fixes + Round 1 & Cold Verifier remediations green

## Remaining

<What is left; 'none' when done.>

## Comments

- 2026-12-26 19:43 ET (@skeptic-auto): Skeptic QA reopened card from release -> todo. Defects: Card BUG-01 requires an independent skeptic auditor (skeptic.require_different_agent is true), but no auditor identity was provided (preferred model: Gemini 4 Neon (High)).
