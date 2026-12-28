---
name: cns-workflow
description: Execute SwarmCNS epics, pre-dispatch card claims, command verification receipts, Direct-to-Live-Swarm Messaging, Program Orchestrator coordination, and strict pre-push gates without bloating always-on context.
license: Apache-2.0
---

# SwarmCNS Workflow (On-Demand Guide)

Use inside SwarmCNS-managed repos (`specs/CNS_HOME.md`, `<EPIC>/_cns/`, `cns/epic.py`, or `framework/epic.py`). External/multi-user repos use `~/.cns/bin/cns --repo <path>` after `~/.cns/bin/cns verify-repo --strict --repo <path>`.

## 1. Rehydrate First
- **Wrong-Repo Stop Guard:** Verify `git rev-parse --show-toplevel` and `specs/CNS_HOME.md` match the target repo/epic before any edit or command.
- Read pause state, handoff, epic `_cns/STATE.md`, append-only `_cns/DECISIONS.md` (`D-YYYYMMDD-NN`, `supersedes:`), and the target card:
  ```sh
  python3 cns/epic.py board status
  python3 cns/epic.py brief <CARD_ID> --epic <EPIC_DIR>
  ```

## 2. Claim, Verify, Release & Checkpoint
Claim on the primary checkout before editing or fanning out workers; verify via SHA-256 receipts; merge & test before `done`; then checkpoint:
```sh
python3 cns/epic.py claim <CARD_ID> --agent <agent-id> --epic <EPIC_DIR> --owns-paths <paths...>
python3 cns/epic.py verify <CARD_ID> --epic <EPIC_DIR> -- pytest -q
python3 cns/epic.py release <CARD_ID> --agent <agent-id> --status done --note "Verified" --epic <EPIC_DIR>
python3 cns/epic.py checkpoint --epic <EPIC_DIR>
```
Helpers: `epic.py promote <SRC> --from-epic <IDE> --to-epic <DEST>`, `epic.py diff <CARD_ID>`, `cns guard check-cmd`, `cns guard freeze <path>`, `cns skills context-bill --audit-bloat`, `cns preflight` (multi-card launches), `cns rewind` (safe rollback). Never hand-write `_cns/work/*.md` — use `epic.py new`.

## 3. Conversation Forking Discipline
On **Fork in Current Folder** or **Fork in New Git Worktree**:
1. Run `epic.py board presence`, `epic.py worktree list`, `git status`, and `git worktree list` before editing.
2. Never release or edit parent-claimed cards (`ForkedSessionError`, exit `2`, unless `epic.py reclaim` recovers a dead session).
3. Pick a fresh `--agent` handle; do not start a duplicate `/swarm` when a coordinator is live in `.cns-board/presence.json`.
4. Keep `_cns/` checkpoints on the primary checkout, merge and confirm ancestry before `done`, and check `DOC-08`.

## 4. Direct-to-Live-Swarm Messaging
Intra-swarm workers use their native IDE board; coordinators use `.cns-board/`. Check live sessions and steer directly rather than asking humans to copy-paste:
```sh
python3 cns/epic.py board presence
python3 cns/epic.py board post --to-epic <EPIC_ID> --priority high --kind directive --message "<update>"
```
Antigravity's `PreInvocation` hook surfaces unread messages each turn; `claim`/`release`/`verify`/`checkpoint` also check. For non-hook IDEs or long runs, watch and ack race-free:
```sh
python3 cns/epic.py board read --for coordinator --unread
python3 cns/epic.py board watch --agent coordinator --epic <EPIC_ID> --wake-on-message
python3 cns/epic.py board ack --agent coordinator --up-to <MSG-ID>
```
Offer optional `--role program-lead` only for 2+ concurrent or Sentinel-chained swarms without one active; first turn posts `--from program-lead --role program-lead --to @all --priority high --kind directive`.

## 5. Pre-Push Gate (1 Call)
Run all 7 strict gates (`check-pr`, `stale --strict`, `gc --shipped`, `check-privacy`, `validate --strict`, `check-rules`, unread `board` directives) in one command:
```sh
python3 cns/epic.py ship-check --strict --json
```
Re-run affected gates after post-verify edits; run `epic.py audit-public --strict` before flipping a private repo public and `epic.py doctor --no-global --strict` for isolated diagnostics. Keep escape flags strictly CLI/human.

## 6. Sandbox-Safe `/swarm` Protocol & Summaries
1. Pre-install shared deps once on main (`node_modules` symlinked RO).
2. Keep `share` workers sandbox-only; run network/TCP/E2E tests after merge.
3. Arm a 5m watchdog (`TimerCondition: "any"`) when workers are active.
4. Post a `--kind handoff --priority high` board message before setting a chained Sentinel `READY`.
5. Pair epic/spec/release IDs with a 1-sentence plain-English summary, key bullets, clickable link (`http://127.0.0.1:8765/#epic=<EPIC_ID>`), and `cns status --epic specs/<EPIC_ID>`.

For specialized commands (`pod`, `cortex`, `merge-train`, `frontier`, `hub`, `a2a`, `models`, `recall`), see `cns --help` and `docs/handbooks/`.
