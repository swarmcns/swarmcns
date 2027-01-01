---
description: Capture live SwarmCNS fleet snapshot (cns top --once) and FinOps leaderboard (cns usage leaderboard) and summarize in chat.
---

# /cns-top — Live Fleet & FinOps Control Room

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Optional filter/flag: `$ARGUMENTS`

1. Run the pure-stdlib terminal cockpit snapshot and FinOps leaderboard:
   ```sh
   cns top --once --plain
   cns usage leaderboard
   ```
   *(Or `cns top --once --plain` and `cns usage leaderboard` if `eos` is on `PATH`; pass `--json` for structured parsing or `--share-card` for a public-safe summary.)*
2. Summarize concisely in chat:
   - Live active epics, claimed cards/worktrees, and unread `.cns-board/` alerts or pauses
   - FinOps Verified Done vs. Rework vs. Unattributed cost and per-model/tool `cost_per_verified_card_usd` rankings
