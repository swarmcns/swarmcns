# Project instructions using SwarmCNS™

On-demand docs (repo `AGENTS.md` and global rules take precedence): `framework/CNS_AGENT_RULES.md`, `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `framework/EPIC_DEVELOPMENT_DISCIPLINE.md`.

## Start, Claim & Verify
Check `python framework/epic.py board status`, read `specs/CNS_HOME.md` + epic `_cns/STATE.md`, `_cns/DECISIONS.md` (append-only), and the card. Thin Repos: run consent-first `cns join --read-only` (no silent installs).
```sh
python framework/epic.py brief S1-01 --epic specs/EPIC_001_DEM
python framework/epic.py claim S1-01 --agent <id> --epic specs/EPIC_001_DEM --owns-paths <files>
python framework/epic.py verify S1-01 --epic specs/EPIC_001_DEM -- pytest -q
python framework/epic.py release S1-01 --agent <id> --status done --note "Verified" --epic specs/EPIC_001_DEM
python framework/epic.py checkpoint --epic specs/EPIC_001_DEM
```
Pre-push (includes Unread-HOLD Barrier, exit `12` on unread `HOLD`/high directive): `python framework/epic.py ship-check --strict --json`. Finish-What-You-Started: zero trailing optional polish deferrals before shipping (do now, card durably, or decline). UI: `python framework/epic.py site serve --port 8765`. One `_cns/` writer/epic; create cards via `epic.py new`; respect `push_policy`/`PRIV-06`; re-verify affected gates after post-verify edits.

## Coordination
- **Message Live Swarms & Reactive Watcher:** Run `board presence` (mid-run routing ladder), steer via `board post --to-epic <EPIC_ID>` (or offer direct board delivery instead of copy-pasting); watch `OWNER PRIORITY DIRECTIVES` and run background `board watch --agent coordinator --epic <EPIC_ID> --wake-on-message` (`kqueue`/`inotify` heartbeat) on waiting, Sentinel-chained, or long-running chats.
- **Uncommitted-Work Handoff & Dangling-Files Sweep:** Post `ready-to-commit`/`draft` handoffs to `@program-lead` or `.cns-board/`; sweep handoffs and `git status` post-push, escalating mystery edits under `## Decisions for you`.
- **Proactive Multi-Swarm Program Orchestrator Offer (`--role program-lead`):** Optional; skip for 1 standalone swarm; offer when `>= 2` swarms lack it in `.cns-board/presence.json` (`15–20 min` pulses, `ready-to-paste` prompt, or skip). **Announce-on-Join:** `board post --from program-lead --role program-lead --to @all --priority high --kind directive`.
- **Conversation Forking Discipline:** On **Fork in Current Folder** or **Fork in New Git Worktree**, check `board presence` and `git worktree list`, use a fresh `--agent`, never touch parent cards (`ForkedSessionError`), avoid duplicate `/swarm` coordinators, check `DOC-08` before `done`.
