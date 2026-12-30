---
name: swarmcns-herdr
description: Coordinate parallel coding agents natively inside Herdr v2 (herdr-core hc and herdr-app GPUI-Kit cockpit) using SwarmCNS — owns_paths locks, HC_TERMINAL_ID parent callbacks, OSC 7501/7577 protocols, agent templates, disjoint localhost ports, Best-of-N worktree racing, and merge audits.
---

# SwarmCNS for Herdr v2 (`herdr-core` `hc` & `herdr-app`)

Use this skill when orchestrating parallel coding agents across `herdr-core` (`hc`) terminals and `herdr-app` desktop workspaces on a Git repository managed by [SwarmCNS™](https://github.com/swarmcns/swarmcns).

## 1. Orient Yourself in Herdr Core & SwarmCNS

Check `hc`'s built-in command skill and current workspace state before spawning workers or editing files:

```sh
hc --skill
```

```sh
cns status
```

```sh
cns worktree list
```

```sh
cns board tail --limit 10
```

If running inside a `herdr-core` terminal, `$HC_TERMINAL_ID` identifies your current terminal so child workers and race slots can tag `cns.parent=$HC_TERMINAL_ID` and report results back via `hc send`.

## 2. Install & Validate the Native `herdr-app` Mod

Install `mods/swarmcns/`, `layouts/swarmcns.json`, and `templates/cns-{worker,verifier}.md`:

```sh
sh scripts/install-herdr-v2.sh
```

```sh
herdr-app check mods/swarmcns
```

The mod parses `_cns/` (or legacy `_eos/`), `.cns-board/messages.jsonl`, and `.cns-local/worktree_races/*.json` standalone with fail-closed `PRIV-06` filtering, watches workspace folders cleanly, and intercepts `cns+repo://`, card Markdown paths, and `.cns-board/*.jsonl` links inside terminal panes.

## 3. Spawn Labeled Persistent Workers (`hc run --bg --keep --label`)

Claim a card with explicit `owns_paths`, create an isolated worktree (with optional disjoint localhost ports starting at `4100`, span `10`), and spawn a persistent background `hc` terminal using the SwarmCNS bridge or `hc` directly:

```sh
cns claim <CARD_ID> --epic <EPIC_ID> --agent <AGENT_HANDLE>
```

```sh
cns worktree spawn --card <CARD_ID> --epic <EPIC_ID> --agent <AGENT_HANDLE>
```

```sh
sh scripts/cns-hc-spawn.sh --epic <EPIC_ID> --card <CARD_ID> --cwd <WORKTREE_PATH> --port-base 4100 -- sh
```

Or launch directly with `hc` using the bundled worker or read-only verifier templates (`templates/cns-worker.md`, `templates/cns-verifier.md`):

```sh
hc run --bg --keep --label cns.epic=<EPIC_ID> --label cns.card=<CARD_ID> --label cns.parent="$HC_TERMINAL_ID" --cwd <WORKTREE_PATH> -- sh
```

Wait for all child workers to complete before merging or comparing results:

```sh
hc wait --children all
```

## 4. Relay Board Messages & Sync Labels

Deliver concise, `PRIV-06`-filtered `.cns-board/messages.jsonl` notices to labeled terminals via `hc send` (skipping terminals reporting `blocked` unless `--force` is passed):

```sh
sh scripts/cns-hc-relay.sh --since <LAST_SEQ>
```

```sh
python3 scripts/hc-cns-bridge.py sync-labels --repo .
```

```sh
python3 scripts/hc-cns-bridge.py snapshot --repo .
```

To message a single terminal directly (for example, a worker reporting completion to its parent coordinator):

```sh
hc send "$HC_TERMINAL_ID" "[done] <CARD_ID> commit=<SHA> checks=<SUMMARY>"
```

## 5. Emit `OSC 7501` Status & `OSC 7577` Authenticated Resume

Signal progress natively to `herdr-app` and Herdr mobile clients using `OSC 7501`:

```sh
python3 scripts/hc-cns-bridge.py osc7501-status --state working --app swarmcns --id <CARD_ID>
```

```sh
python3 scripts/hc-cns-bridge.py osc7501-status --state blocked --kind question --app swarmcns --msg "<QUESTION>"
```

```sh
python3 scripts/hc-cns-bridge.py osc7501-status --state done --app swarmcns --progress 100
```

Wrap long-lived interactive tools with SHA-256 authenticated `OSC 7577` resume frames (no-op unless `OSC7577_TOKEN` is set, or pass `--strict` to require it):

```sh
sh scripts/cns-osc7577.sh emit --cwd "$(pwd)" -- cns top
```

```sh
sh scripts/cns-osc7577.sh clear
```

`scripts/cns-top.sh` emits an `OSC 7577` resume frame automatically whenever `OSC7577_TOKEN` is set in the environment.

## 6. Run Best-of-N Worktree Races & Audit Merges

Fork competing slots from one immutable `fork_sha`, spawn labeled `hc` terminals per slot with disjoint `CNS_WORKTREE_PORT_BASE` / `CNS_WORKTREE_PORT_END`, compare deterministically, and land the verified winner:

```sh
cns worktree race --card <CARD_ID> --epic <EPIC_ID> --slots 2 --labels fast,safe
```

```sh
python3 scripts/hc-cns-bridge.py launch-race --repo . --race-id <RACE_ID> -- sh
```

```sh
cns worktree compare <RACE_ID>
```

```sh
cns worktree land <RACE_ID> --winner <SLOT_LABEL>
```

Use a read-only verifier worktree and audit merge commits offline before sign-off:

```sh
cns worktree spawn --card <CARD_ID> --epic <EPIC_ID> --agent verifier --read-only
```

```sh
cns merge-audit --rev <MERGE_SHA>
```

```sh
cns check-pr --strict --audit-merges
```

## 7. Verify, Release & Export `herdr-dagr` JSON

```sh
cns verify <CARD_ID> --epic <EPIC_ID> -- pytest -q
```

```sh
cns release <CARD_ID> --epic <EPIC_ID> --status done --skeptic-by verifier
```

```sh
cns export --format herdr-dagr --epic <EPIC_ID>
```
