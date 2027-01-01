---
description: Run full SwarmCNS pre-push verification gate via single-call cns ship-check --strict --json plus clean git status.
---

# /cns-ship — Pre-Push Verification Gate

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Optional target epic/branch: `$ARGUMENTS`

Run the consolidated SwarmCNS pre-push gate (must exit `0`) before pushing or tagging:

```sh
cns ship-check --strict --json
```

If targeting a specific epic, pass `--epic <EPIC_DIR>`. The single `ship-check --strict --json` command aggregates `check-pr`, `stale --check-backlog`, `gc --shipped --dry-run`, `check-privacy`, `validate`, `check-rules`, and unread coordinator board directives.

Verify clean Git & worktree hygiene:
```sh
git status
git ls-files
cns worktree list
```
Report PASS/FAIL for each gate and confirm zero untracked secrets, zero private-card leaks, zero unmerged worktrees, zero unclosed shipped cards (`cns gc --shipped --apply` if needed), and zero unhandled directives.
