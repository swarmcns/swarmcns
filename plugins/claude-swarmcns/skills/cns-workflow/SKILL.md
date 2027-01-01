---
name: cns-workflow
description: Execute SwarmCNS epics, pre-dispatch card claims, command verification receipts, Direct-to-Live-Swarm Messaging, Program Orchestrator coordination, and strict pre-push gates without bloating always-on context.
license: Apache-2.0
---

# SwarmCNS Workflow (On-Demand Guide)

Use inside SwarmCNS-managed repos (`specs/CNS_HOME.md`, `<EPIC>/_cns/`, `cns/epic.py`, or `framework/epic.py`). External/multi-user repos use `~/.cns/bin/cns --repo <path>` after `~/.cns/bin/cns verify-repo --strict --repo <path>`.

**CLI resolution order (thin-repo & non-interactive shells):**
1. Configured repo `tool_path` wrapper in `cns/cns_repo_config.yaml` (if present).
2. Explicit `~/.cns/bin/cns` (never falsely prompt to install when this exists).
3. Vendored `python3 cns/epic.py`.
4. Legacy `python3 eos/epic.py` (with automatic `_eos/` dual-read).

## 1. Rehydrate First
- **Wrong-Repo Stop Guard:** Verify `git rev-parse --show-toplevel` and `specs/CNS_HOME.md` match the target repo/epic before any edit or command.
- Read pause state, handoff, epic `_cns/STATE.md`, append-only `_cns/DECISIONS.md` (`D-YYYYMMDD-NN`), and target card:
  ```sh
  python3 cns/epic.py board status
  python3 cns/epic.py brief <CARD_ID> --epic <EPIC_DIR>
  ```

## 2. Claim, Verify, Release & Checkpoint
Claim on primary checkout before editing or fanning out workers; verify via SHA-256 receipts; merge & test before `done`; then checkpoint:
```sh
python3 cns/epic.py claim <CARD_ID> --agent <agent-id> --epic <EPIC_DIR> --owns-paths <paths...>
python3 cns/epic.py verify <CARD_ID> --epic <EPIC_DIR> -- pytest -q
python3 cns/epic.py release <CARD_ID> --agent <agent-id> --status done --note "Verified" --epic <EPIC_DIR>
python3 cns/epic.py checkpoint --epic <EPIC_DIR>
```
Helpers: `promote`, `diff`, `cns guard check-cmd|freeze`, `cns skills context-bill --audit-bloat`, `cns preflight`, `cns rewind`. Never hand-write `_cns/work/*.md` — use `epic.py new`.

## 3. Conversation Forking Discipline
On **Fork in Current Folder** or **Fork in New Git Worktree**:
1. Run `board presence`, `worktree list`, `git status`, and `git worktree list` before editing.
2. Never release or edit parent-claimed cards (`ForkedSessionError`, exit `2`, unless `reclaim` recovers a dead session).
3. Pick a fresh `--agent`; never start a duplicate `/swarm` when a coordinator is live in `.cns-board/presence.json`.
4. Keep `_cns/` checkpoints on primary checkout, merge before `done`, and check `DOC-08`.

## 4. Direct-to-Live-Swarm Messaging & Reactive Watch
Intra-swarm workers use their native IDE board; coordinators use `.cns-board/`. Steer directly rather than asking humans to copy-paste:
```sh
python3 cns/epic.py board presence
python3 cns/epic.py board post --to-epic <EPIC_ID> --priority high --kind directive --message "<update>"
```
`PreInvocation` checks `.cns-board/` each turn; on waiting, Sentinel-chained, long, or non-hook chats, run background OS-event (`kqueue`/`inotify` + `presence.json` heartbeat) watch and ack race-free:
```sh
python3 cns/epic.py board read --for coordinator --unread
python3 cns/epic.py board watch --agent coordinator --epic <EPIC_ID> --wake-on-message
python3 cns/epic.py board ack --agent coordinator --up-to <MSG-ID>
```
Offer `--role program-lead` only for 2+ concurrent or Sentinel-chained swarms; first turn posts `--from program-lead --role program-lead --to @all --priority high --kind directive`.

## 5. Pre-Push Gate & Unread-HOLD Barrier (Exit `12`)
Run all 7 strict gates (`check-pr`, `stale --strict`, `gc --shipped`, `check-privacy`, `validate --strict`, `check-rules`, Unread-HOLD Barrier) in one call:
```sh
python3 cns/epic.py ship-check --strict --json
```
Exits **`12`** when paused or any unread `HOLD` / high `directive` is waiting (override is interactive-CLI-only; never when paused or non-interactive). Re-run affected gates after post-verify edits; run `audit-public --strict` before public flip and `doctor --no-global --strict` for isolated diagnostics.

## 6. Finish What You Started, Sandbox-Safe `/swarm` & Summaries
1. **Finish What You Started:** Complete small/medium polish and sibling fixes before shipping — zero trailing optional polish deferrals (do now, card with `depends_on:`, or decline).
2. Pre-install shared deps once on main (`node_modules` RO); keep `share` workers sandbox-only (E2E on merge).
3. Arm a 5m watchdog (`TimerCondition: "any"`) while workers run; post `--kind handoff --priority high` before setting a Sentinel `READY`.
4. Pair epic/spec/release IDs with a 1-sentence summary, key bullets, link (`http://127.0.0.1:8765/#epic=<EPIC_ID>`), and `cns status --epic specs/<EPIC_ID>`.

For `pod`, `cortex`, `merge-train`, `frontier`, `hub`, `a2a`, `models`, `recall`, see `cns --help` and `docs/handbooks/`.
