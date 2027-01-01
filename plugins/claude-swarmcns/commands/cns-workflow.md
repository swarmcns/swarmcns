---
description: Execute the SwarmCNS workflow protocol for atomic card claims, verification receipts, and live board sync
---

Follow the SwarmCNS workflow protocol (`cns/CNS_AGENT_RULES.md`) for this repository or task: $ARGUMENTS

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

1. Rehydrate from `specs/CNS_HOME.md` and the owning epic's `_cns/STATE.md` and `_cns/DECISIONS.md` rather than relying on chat memory.
2. Claim cards atomically (`cns claim <CARD_ID> --agent <agent> --worktree <path>`) and stay strictly within `owns_paths`.
3. Verify changes with `cns verify <CARD_ID> -- <test_cmd>` before marking any card `done` or releasing a claim.
4. Keep live coordination on `.cns-board/` (`cns board post` / `cns board read`) and run the single-call strict pre-push gate:

```bash
cns ship-check --strict --json
```
