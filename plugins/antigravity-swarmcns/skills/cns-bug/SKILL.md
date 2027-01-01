---
name: cns-bug
description: File a BUG-* card, claim it, fix root cause + sweep sibling surfaces + add regression test, record epic.py verify receipt, and release.
license: Apache-2.0
---

# /cns-bug — File, Fix & Verify Bug Card

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

File a first-class `BUG-*` card, claim it, fix the root cause, sweep sibling surfaces, add a regression test, verify, and close.

## 1. File & Claim `BUG-*` Card

Fast-file in 1 `< 1s` call (auto `BUG-NN`, auto-render, auto-validate). `--epic` is optional: it auto-routes to an active epic (never a `status: complete` one) or the default private/triage stream. From any repo, file straight into another repo with one line:

```sh
cns bug --repo <path> --title "..." --severity P0 --scope "..."
cns card --repo <path> --title "..."
```

Quick drops without `--acceptance`/`--spec` are stamped `fast_filed: true` (plus `source_repo:` when cross-repo) = **Fast-filed · Needs Triage**; finish with `epic.py triage <BUG_ID> --epic <EPIC_DIR> --acceptance "..."` (or `--mark-triaged`). Also supports `--private`, `--batch-json`, `--acceptance`, `--json`.

```sh
cns bug --epic <EPIC_DIR> --title "<bug summary>" --severity <P0|P1|P2|P3> --owns-paths <paths...> --scope "<repro, expected vs actual>"
cns claim <BUG_ID> --agent <agent-id> --epic <EPIC_DIR> --owns-paths <paths...>
```

## 2. Fix Root Cause, Sweep Siblings & Add Regression Test

1. Diagnose the root cause (never mask errors or add silent fallbacks).
2. Fix the defect cleanly and sweep all sibling modules/surfaces for the same defect class.
3. Add a focused regression test covering the failure mode and edge cases.

## 3. Verify Receipt, Release & Checkpoint

```sh
cns verify <BUG_ID> --epic <EPIC_DIR> -- <regression-test-command>
cns release <BUG_ID> --agent <agent-id> --status done --note "Root cause fixed + regression test verified" --epic <EPIC_DIR>
cns checkpoint --epic <EPIC_DIR>
```
