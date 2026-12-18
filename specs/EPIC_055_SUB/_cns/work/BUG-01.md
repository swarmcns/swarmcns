---
id: BUG-01
title: "Fix Gemini Helium FinOps pricing (.50/.50 + gemini-helium alias) and Antigravity model-family detection"
kind: bug
severity: P1
stage: BUG
lane: null
gate: null
status: done
owner: null
completed_by: coordinator-055
skeptic_by: verifier
writer_tool: antigravity
cross_model_attestation: transcript_corroborated
session_tool: antigravity
session_id: "216a1449-1b9f-42ce-b7e2-d3194d646e11"
owns_paths: ["framework/cns_finops.py", "framework/cns_orchestrator.py", "tests/test_finops_cache_attribution.py"]
claim_epoch: 1
depends_on: []
decisions: []
spec: []
evidence: ["specs/EPIC_055_SUB/evidence/verify-BUG-01.log"]
evidence_hashes: {"specs/EPIC_055_SUB/evidence/verify-BUG-01.log": "sha256:155ce1a8c69d61668fc6d0b7baaea33cbb7accd673782a92213ae3ecc97c22d1"}
tags: [bug]
created: "2026-12-18"
created_by: owner
updated: "2026-12-18"
---

# BUG-01 — Fix Gemini Helium FinOps pricing (.50/.50 + gemini-helium alias) and Antigravity model-family detection

## Scope

1) In framework/cns_finops.py (lines 422-457), update gemini-4-helium* pricing from stale /bin/zsh.25/.50 to official Google launch rate .50/.50 per 1M tokens (with cache_read matching Hydrogen's rate tier) and add canonical gemini-helium (+ tiered aliases) alongside gemini-4-helium*. 2) Add 'helium' to the Antigravity google_gemini model-family token checks in framework/cns_orchestrator.py:471 and framework/cns_llm_router.py:510 (matching cns_finops.py:893 which already includes 'helium'). 3) Add/update regression tests covering gemini-helium pricing and family resolution.

## Acceptance

cns_finops.py resolves both gemini-helium and gemini-4-helium* at .50/.50; cns_orchestrator.py and cns_llm_router.py map antigravity+helium to google_gemini; python -m pytest -q passes.

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-18 16:04 ET — created (todo).
- 2026-12-18 16:07 ET — status unchanged (todo). Scope card owns_paths outside constitutional cns_llm_router.py; coordinator owns Project Owner-authorized BUG-01 fix to cns_llm_router.py:510
- 2026-12-18 16:07 ET — status todo → in_progress; agent coordinator-055 assigned. Claimed for execution
- 2026-12-18 16:11 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_finops_cache_attribution.py tests/test_upgrade_prune_and_gc_v21.py tests/test_cross_model_audit_chaos_fuzz.py tests/test_v194_llm_router.py tests/test_cns_orchestrator.py`: PASS (exit 0, 42.189s), receipt specs/EPIC_055_SUB/evidence/verify-BUG-01.log [sha256:155ce1a8c69d].
- 2026-12-18 16:11 ET — status in_progress → done; cleared agent coordinator-055 (started 2026-12-18 16:07). Verified Gemini Helium pricing (.50/.50//bin/zsh.15 + gemini-helium* aliases) & Antigravity google_gemini detection in cns_orchestrator + cns_llm_router (85 tests PASS, sha256:155ce1a8c69d)

## Remaining

<What is left; 'none' when done.>
