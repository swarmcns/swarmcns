---
description: Rewind a stuck or failed claimed SwarmCNS card cleanly via epic.py rewind, archiving patches and writing secret-safe Negative Memory.
---

# /cns-rewind — Archive-Before-Reset Card Rollback

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Target card / reason: `$ARGUMENTS`

1. **Inspect current state:**
   ```sh
   cns worktree list
   cns diff <CARD_ID> --epic <EPIC_DIR>
   ```
2. **Rewind cleanly** (archives bounded patches/diffs/verify tails to `.cns-local/attempts/<EPIC>/<CARD>/epoch_<N>.{json,patch}`, resets to `refs/eos/pre-claim/...`, clears stale `evidence_hashes`, logs `rework_rewind`, and appends secret-redacted `## Prior Attempt Summary (Do Not Repeat)` Negative Memory — never uses `git clean -fd`):
   ```sh
   cns rewind <CARD_ID> --epic <EPIC_DIR> --reason "<concise failure summary>" --failure-category <test_failure|timeout|manual_rewind>
   ```
3. Report the archived epoch path, reset status (`todo`), and key Negative Memory guardrails.
