---
name: cns-top
description: Capture live SwarmCNS fleet snapshot (cns top --once) and FinOps leaderboard (cns usage leaderboard) and summarize in chat.
license: Apache-2.0
---

# /cns-top — Live Fleet & FinOps Control Room

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Inspect live multi-agent fleet telemetry and empirical FinOps cost-per-verified-card rankings.

## 1. Capture Snapshot & FinOps Leaderboard

Run the pure-stdlib terminal cockpit snapshot and leaderboard:
```sh
cns top --once --plain
cns usage leaderboard
```
*(Or `cns top --once --plain` and `cns usage leaderboard` if `eos` is on `PATH`; pass `--json` when structured parsing is helpful, or `--share-card` for a public-safe summary.)*

## 2. Summarize in Chat

Present a concise summary:
- **Live Fleet:** active epics, claimed cards, worktrees, and any unread `.cns-board/` alerts or pauses.
- **FinOps Leaderboard:** total **Verified Done** vs. **Rework** vs. **Unattributed** cost, and per-model/tool `cost_per_verified_card_usd` + first-pass verify rate.
