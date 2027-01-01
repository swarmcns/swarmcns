---
description: Pick top ready SwarmCNS card, claim with owns_paths, implement cleanly, run epic.py verify receipt, release, and checkpoint.
---

# /cns-next — Execute Next Ready Card

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Optional target card/epic: `$ARGUMENTS`

1. **Select & inspect:**
   ```sh
   cns ready --epic <EPIC_DIR>
   cns brief <CARD_ID> --epic <EPIC_DIR>
   ```
2. **Claim atomically before editing** (add `--worktree auto` when isolating in a linked worktree):
   ```sh
   cns claim <CARD_ID> --agent <agent-id> --epic <EPIC_DIR> --owns-paths <paths...>
   ```
3. **Implement & verify:** Edit only files within `owns_paths`, respect append-only `_cns/DECISIONS.md`, and run real verification:
   ```sh
   cns verify <CARD_ID> --epic <EPIC_DIR> -- <test-command>
   ```
4. **Release & checkpoint:** If in a linked worktree, merge and verify ancestry first; then release, checkpoint, and stage only explicit paths (`git add <file1> <file2>`):
   ```sh
   cns release <CARD_ID> --agent <agent-id> --status done --note "Verified" --epic <EPIC_DIR>
   cns checkpoint --epic <EPIC_DIR>
   ```
