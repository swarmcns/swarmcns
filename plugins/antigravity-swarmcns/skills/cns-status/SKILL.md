---
name: cns-status
description: Read-only SwarmCNS pulse — active epics X/Y done, remaining tasks, live worktrees, Owner Inbox/decisions, unread board directives, and blockers.
license: Apache-2.0
---

# /cns-status — Read-Only SwarmCNS Pulse

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Inspect live SwarmCNS repository status without modifying any files or claiming cards.

## 1. Read Live State

1. Read `specs/CNS_HOME.md` and each active epic's `_cns/STATE.md`.
2. Run read-only SwarmCNS status commands:
   ```sh
   cns board status
   cns ready --epic <EPIC_DIR>
   cns inbox list --epic <EPIC_DIR>
   cns worktree list
   cns board presence
   cns board read --for coordinator --unread
   cns stale --check-backlog
   ```
   *(Use `~/.cns/bin/cns --repo <path> ...` for external/`multi_user` repos, or `framework/epic.py` inside the SwarmCNS source repo.)*

## 2. Report Concise Pulse

Summarize clearly in chat:
- **Active Epics:** `X/Y` done, current gate, and remaining ready/open tasks.
- **Live Worktrees & Fleet:** active sessions in `.cns-board/presence.json` and clean/dirty worktrees.
- **Inbox & Decisions:** pending `OWNER_INBOX.md` items or open `## Decisions for you`.
- **Board Directives & Blockers:** unread `.cns-board/` directives, pause state, and `blocked` cards.
