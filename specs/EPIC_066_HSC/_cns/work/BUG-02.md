---
id: BUG-02
title: "Wave 1 (v1.0.1): Companion swarmcns-hub & hub-evaluator live scale and security bugfix patch"
kind: bug
severity: P1
stage: S1
lane: null
gate: null
status: todo
owner: null
owns_paths: ["specs/EPIC_066_HSC/evidence/wave1_companion_patch_receipt.md"]
depends_on: []
decisions: [D-20261226-04, D-20261226-06, D-20261226-07]
spec: ["066_002_HSC §2.2", "066_002_HSC §3.1"]
evidence: []
tags: [bug]
created: "2026-12-26"
created_by: owner
updated: "2026-12-26"
---

# BUG-02 — Wave 1 (v1.0.1): Companion swarmcns-hub & hub-evaluator live scale and security bugfix patch

## Scope

Execute Owner-authorized live bugfix patches in /Users/nova/swarmcns-hub (v1.0.1) and /Users/nova/hub-evaluator (v1.0.1): (1) swarmcns-hub: OIDC shared-edge JWKS + separate negative-kid cache (stop 60s rotation DoS), moderation.ts treeData.truncated fail-closed check + UNIQUE abuse-report atomic batch + layerB.rationale public redaction, composite (oidc_repo_id, pr_number) NAT-safe rate limiter, authenticated provisional.ts refutation lookup, move R2 ARTIFACTS.put after D1 webhook_deliveries claim, drop duplicate recomputeUserCredBalances, add 5 missing D1 composite indexes + webhook_deliveries/sessions expiry purge cron; (2) hub-evaluator: add concurrency cancel-in-progress groups across stage1-eval.yml, stage2-report.yml, evaluate-pr.yml and pin immutable SHA instead of @main. Record verification receipts here.

## Acceptance

Both companion repos pass full test/lint/typecheck suites, run an adversarial bug/seam polish round, and record verified commit/deploy receipts in evidence/wave1_companion_patch_receipt.md.

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-26 18:57 ET — created (todo).

## Remaining

<What is left; 'none' when done.>
