---
description: Read-only SwarmCNS pulse — active epics X/Y done, remaining tasks, live worktrees, Owner Inbox/decisions, unread board directives, and blockers.
---

# /cns-status — Read-Only SwarmCNS Pulse

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Optional filter/scope: `$ARGUMENTS`

Strictly read-only — do not modify files or claim cards.

1. Read `specs/CNS_HOME.md` and each active epic's `_cns/STATE.md`.
2. Run:
   ```sh
   cns board status
   cns ready --epic <EPIC_DIR>
   cns inbox list --epic <EPIC_DIR>
   cns worktree list
   cns board presence
   cns board read --for coordinator --unread
   cns stale --check-backlog
   ```
3. Summarize concisely:
   - Active epics (`X/Y` done, gate, remaining tasks)
   - Live worktrees and `.cns-board/presence.json` fleet
   - Pending `OWNER_INBOX.md` items and open decisions
   - Unread `.cns-board/` directives, pause state, and `blocked` cards
