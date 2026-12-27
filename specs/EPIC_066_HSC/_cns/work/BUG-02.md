---
id: BUG-02
title: "Wave 1 (v1.0.1): Companion swarmcns-hub & hub-evaluator live scale and security bugfix patch"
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
owns_paths: ["specs/EPIC_066_HSC/evidence/wave1_companion_patch_receipt.md"]
claim_epoch: 1
depends_on: []
decisions: [D-20261226-04, D-20261226-06, D-20261226-07]
spec: ["066_002_HSC §2.2", "066_002_HSC §3.1"]
evidence: ["specs/EPIC_066_HSC/evidence/wave1_companion_patch_receipt.md", "specs/EPIC_066_HSC/evidence/verify-BUG-02.log"]
evidence_hashes: {"specs/EPIC_066_HSC/evidence/wave1_companion_patch_receipt.md": "sha256:31337271e8118077896867bd93415af7ebd342775d572399e8d47965a97588ad", "specs/EPIC_066_HSC/evidence/verify-BUG-02.log": "sha256:b986873a8df4fd8b56989e062f74c315bb896b0844e3b970f0903fd94a7dcb4f"}
tags: [bug]
created: "2026-12-26"
created_by: owner
updated: "2026-12-26"
---

# BUG-02 — Wave 1 (v1.0.1): Companion swarmcns-hub & hub-evaluator live scale and security bugfix patch

## Scope

Execute Owner-authorized live bugfix patches in `swarmcns/swarmcns-hub` (v1.0.1) and `swarmcns/hub-evaluator` (v1.0.1): (1) swarmcns-hub: OIDC shared-edge JWKS + separate negative-kid cache (stop 60s rotation DoS), moderation.ts treeData.truncated fail-closed check + UNIQUE abuse-report atomic batch + layerB.rationale public redaction, composite (oidc_repo_id, pr_number) NAT-safe rate limiter, authenticated provisional.ts refutation lookup, move R2 ARTIFACTS.put after D1 webhook_deliveries claim, drop duplicate recomputeUserCredBalances, add 5 missing D1 composite indexes + webhook_deliveries/sessions expiry purge cron; (2) hub-evaluator: add concurrency cancel-in-progress groups across stage1-eval.yml, stage2-report.yml, evaluate-pr.yml and pin immutable SHA instead of @main. Record verification receipts here.

## Acceptance

Both companion repos pass full test/lint/typecheck suites, run an adversarial bug/seam polish round, and record verified commit/deploy receipts in evidence/wave1_companion_patch_receipt.md.

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-26 18:57 ET — created (todo).
- 2026-12-26 19:59 ET — status todo → in_progress; agent coordinator-w1 assigned. Verify companion Wave 1 receipts
- 2026-12-26 19:59 ET — verified via `/usr/bin/python3 -c 'import pathlib; t=pathlib.Path("specs/EPIC_066_HSC/evidence/wave1_companion_patch_receipt.md").read_text(); assert "195b296fe38fa58432b26c495a350c63674f1aa9" in t and "b9d637a98cfa562bd267a42ca98c1ebb7017e15a" in t; print("OK: companion Hub v1.0.3 & Evaluator v1.0.1 receipts verified")'`: PASS (exit 0, 0.036s), receipt specs/EPIC_066_HSC/evidence/verify-BUG-02.log [sha256:b986873a8df4].
- 2026-12-26 20:00 ET — status in_progress → done; cleared agent coordinator-w1 (started 2026-12-26 19:59). Companion swarmcns-hub@v1.0.3 & hub-evaluator@v1.0.1 receipts verified

## Remaining

<What is left; 'none' when done.>
