---
name: cns-rewind
description: Rewind a stuck or failed claimed SwarmCNS card cleanly via epic.py rewind, archiving patches and writing secret-safe Negative Memory.
license: Apache-2.0
---

# /cns-rewind — Archive-Before-Reset Card Rollback

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Safely roll back a stuck or failed claimed card while preserving attempt artifacts and secret-redacted Negative Memory.

## 1. Inspect Current Card & Worktree State

```sh
cns worktree list
cns diff <CARD_ID> --epic <EPIC_DIR>
```

## 2. Rewind Cleanly (Never Use Blind `git clean`)

```sh
cns rewind <CARD_ID> --epic <EPIC_DIR> --reason "<concise failure summary>" --failure-category <test_failure|timeout|manual_rewind>
```
What `epic.py rewind` guarantees:
- Archives bounded patches, diffs, verify log tails, and count-only diffstats to `.cns-local/attempts/<EPIC>/<CARD>/epoch_<N>.{json,patch}` (`0600`) **before** resetting.
- Resets only to `refs/eos/pre-claim/...` and cleans only post-claim non-symlink files (never blind `git clean -fd`).
- Clears stale `evidence_hashes`, records `rework_rewind` in the FinOps ledger, and appends secret-redacted `## Prior Attempt Summary (Do Not Repeat)` Negative Memory (local-only for `visibility: private` cards).

## 3. Report Next Step

Report the archived epoch path, reset card status (`todo`), and key Negative Memory guardrails before re-claiming.
