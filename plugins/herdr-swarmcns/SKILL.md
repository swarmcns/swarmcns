---
name: swarmcns-herdr
description: Coordinate parallel coding agents inside herdr-core (hc) and herdr-app worktrees using SwarmCNS (cns) — owns_paths collision locks, disjoint localhost port ranges, read-only verifier worktrees, Best-of-N worktree racing, offline merge-audit, and SHA-256 verification receipts.
---

# SwarmCNS for Herdr (`herdr-core` `hc` & `herdr-app`)

Use this skill when running parallel coding agents across `herdr-core` (`hc`) terminals or `herdr-app` desktop workspaces on a Git repository managed by [SwarmCNS™](https://github.com/swarmcns/swarmcns).

## Core Workflow

1. **Inspect active state before editing:**
   ```sh
   cns status
   cns worktree list
   cns board tail --limit 10
   ```

2. **Claim a card with explicit `owns_paths` and spawn an isolated worktree (with disjoint localhost ports):**
   ```sh
   cns claim <CARD_ID> --epic <EPIC_ID> --agent <AGENT_HANDLE>
   cns worktree spawn --card <CARD_ID> --epic <EPIC_ID> --agent <AGENT_HANDLE>
   ```
   Each spawned worktree receives a deterministic disjoint localhost port range (base `4100`, span `10`) exported via `CNS_PORT_BASE` and `CNS_PORT_END`.

3. **Run Best-of-N worktree races for high-uncertainty tasks:**
   ```sh
   cns worktree race --card <CARD_ID> --epic <EPIC_ID> --slots 2 --labels fast,safe
   cns worktree compare <RACE_ID>
   cns worktree land <RACE_ID> --winner <SLOT_LABEL>
   ```
   All slots anchor to one immutable `fork_sha`; `cns worktree land` uses atomic detached CAS landing while preserving loser branches and writing verified `refs/cns-backups/*` snapshots before dirty worktree removal.

4. **Spawn a read-only verifier worktree & audit merges offline:**
   ```sh
   cns worktree spawn --card <CARD_ID> --epic <EPIC_ID> --agent verifier --read-only
   cns merge-audit --rev <MERGE_SHA>
   cns check-pr --strict --audit-merges
   ```

5. **Record SHA-256 verification receipts, release, and export `herdr-dagr` DAG JSON:**
   ```sh
   cns verify <CARD_ID> --epic <EPIC_ID> -- pytest -q
   cns release <CARD_ID> --epic <EPIC_ID> --status done --skeptic-by verifier
   cns export --format herdr-dagr --epic <EPIC_ID>
   ```

## Launching Views inside `herdr-core` (`hc`)

```sh
hc run --keep -- sh scripts/cns-top.sh
hc run --bg -- sh scripts/cns-board-tail.sh
hc run -- sh scripts/cns-race-compare.sh
hc run --bg -- sh scripts/cns-dashboard.sh --no-open
```
