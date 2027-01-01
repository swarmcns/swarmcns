---
name: cns-ship
description: Run the 1-call SwarmCNS pre-push gate (ship-check --strict --json) and verify clean git and worktree state.
license: Apache-2.0
---

# /cns-ship — Pre-Push Verification Gate

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Run all 7 strict SwarmCNS pre-push gates in a single deterministic CLI call:

```sh
cns ship-check --strict --json
```
*(Substitute `framework/epic.py` inside the SwarmCNS source repo, or `~/.cns/bin/cns --repo <path>` for external or `multi_user` repos. Add `--audit-bloat --include-shipped` when auditing shipped instruction hygiene.)*

Gates verified: `check-pr`, `stale --check-backlog`, `gc --shipped --dry-run`, `check-privacy`, `validate` (active epics), `check-rules`, and unread coordinator `board` directives. If shipped epics or cards remain open, close them cleanly via `cns gc --shipped --apply` (never deletes files).

## Verify Clean Git & Worktree Hygiene

```sh
git status
cns worktree list
```

Confirm zero untracked secrets or `.cns-local/` files, zero unmerged worktrees, and zero unhandled directives. Output a concise PASS/FAIL summary table and stop if any gate fails.
