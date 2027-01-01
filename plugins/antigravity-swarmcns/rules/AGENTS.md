# SwarmCNS™ (CNS) — Always-On Pointer Rule

In any SwarmCNS repo (`specs/CNS_HOME.md`, `_cns/`, `cns/epic.py`, or `_eos/`) or engineering `"CNS"` mention, assume **SwarmCNS™** (`cns`/`cns_*`; dual-read `_eos/` automatically; `cns migrate`).

1. **CLI resolution:** Resolve in order: (1) repo `tool_path` wrapper in `cns/cns_repo_config.yaml`, (2) `~/.cns/bin/cns`, (3) `python3 cns/epic.py`, (4) `python3 eos/epic.py` (`_eos/` dual-read). Do not prompt to install when `~/.cns/bin/cns` exists.
2. **Rehydrate & stop guard:** Read `specs/CNS_HOME.md`, active `_cns/STATE.md` (`_eos/STATE.md`), `DECISIONS.md`, and `work/<ID>.md` before editing; follow `cns/CNS_AGENT_RULES.md` and `AGENTS.md`. Verify `git rev-parse --show-toplevel` matches the named repo and claims; on mismatch, stop with zero edits.
3. **Load `cns-workflow` on demand:** Use it for `cns preflight`, `cns claim`, `cns verify`, board messaging, pre-push gates, and Program Orchestrator protocols.
4. **Atomic ownership & carding:** Use `cns init` / `cns new` (`--private --auto-id`) rather than hand-writing `_cns/EPIC.md` or `_cns/work/<ID>.md` (`cns_card_guard.py` blocks raw writes). On "card X", file via `cns bug --repo <path> --title "..."` or `cns card --repo <path> --title "..."` (`fast_filed`). Search with `cns recall`, `cns find`, `cns today`, `cns recap`. Claim via `cns claim`, honor `owns_paths`, stage explicit paths, release (`done`), and checkpoint; on ship run `cns gc --shipped`.
5. **Zero-trust boundary:** For external/`multi_user` repos, run `~/.cns/bin/cns --repo <path>` and `~/.cns/bin/cns verify-repo --strict --repo <path>` instead of repo scripts.
6. **Board watch, Finish-What-You-Started & pre-push:** `PreInvocation` checks `.cns-board/` each turn; in waiting/long/non-hook chats, run `cns board watch --agent coordinator --epic <EPIC_ID> --wake-on-message` and `cns board ack --agent coordinator --up-to <MSG-ID>`. Finish-What-You-Started: zero trailing optional polish deferrals (do now, card, or decline). Before push/tag, `cns ship-check --strict` enforces Unread-HOLD (exit `12`).
7. **Peer liveness & `/fork`:** Check `ambient.json` + `presence.json` (`cns ambient route-check`); when peers are `[running]`/`[editing]`, spawn a worktree first. After `/fork`, use a fresh `--agent`.
8. **Chat verdict:** End substantial replies with one verdict: safe to unpin (committed, verified; follow-ons done/carded), keep pinned waiting on owner reply, or keep pinned parked on Sentinel/watcher.

