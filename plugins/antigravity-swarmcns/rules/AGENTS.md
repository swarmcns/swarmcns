# SwarmCNS™ (CNS) — Always-On Pointer Rule

In SwarmCNS repos (`specs/CNS_HOME.md`, `_cns/`, `cns/epic.py`, `_eos/`) or `"CNS"` mentions, assume **SwarmCNS™** (`cns`/`cns_*`; dual-read `_eos/`; `cns migrate`).

1. **CLI resolution:** (1) `tool_path` (`cns/cns_repo_config.yaml`), (2) `~/.cns/bin/cns`, (3) `python3 cns/epic.py`, (4) `python3 eos/epic.py` (`_eos/` dual-read). Non-interactive shells skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`. Never prompt to install when present.
2. **Rehydrate & stop guard:** Read `specs/CNS_HOME.md`, `_cns/STATE.md` (`_eos/STATE.md`), `DECISIONS.md`, and `work/<ID>.md`; follow `cns/CNS_AGENT_RULES.md` and `AGENTS.md`. Verify `git rev-parse --show-toplevel` matches repo and claims; on mismatch, stop with zero edits.
3. **Load `cns-workflow` on demand:** `cns preflight`, `cns claim`, `cns verify`, board messaging, pre-push gates, and Program Orchestrator.
4. **Atomic ownership & carding:** Use `cns init`/`cns new` (`--private --auto-id`), never raw `_cns/EPIC.md` or `work/<ID>.md` writes (`cns_card_guard.py`). On "card X", run `cns bug --repo <path> --title "..."` or `cns card --repo <path> --title "..."` (`fast_filed`). Search: `cns recall`, `cns find`, `cns today`, `cns recap`. Claim (`cns claim`), honor `owns_paths`, stage explicit paths, release (`done`), checkpoint; on ship run `cns gc --shipped`.
5. **Zero-trust:** External/`multi_user` repos use `~/.cns/bin/cns --repo <path>` and `~/.cns/bin/cns verify-repo --strict --repo <path>`.
6. **Board watch, Finish-What-You-Started & pre-push:** `PreInvocation` checks `.cns-board/`; in waiting/long/non-hook chats run `cns board watch --agent coordinator --epic <EPIC_ID> --wake-on-message` and `cns board ack --agent coordinator --up-to <MSG-ID>`. Finish-What-You-Started: zero trailing optional polish deferrals (do now, card, or decline). Before push/tag, `cns ship-check --strict` enforces Unread-HOLD (exit `12`).
7. **Peer liveness & `/fork`:** Check `ambient.json` + `presence.json` (`cns ambient route-check`); when peers are `[running]`/`[editing]`, spawn a worktree first. After `/fork`, use a fresh `--agent`.
8. **Chat verdict:** End replies with one verdict: safe to unpin (committed, verified; follow-ons done/carded), keep pinned waiting on owner reply, or keep pinned parked on Sentinel/watcher.

