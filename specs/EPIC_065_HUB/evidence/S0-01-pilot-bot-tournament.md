# S1-05 / S0-01 Evidence — `swarm-wars-ctf` Code-a-Bot Tournament Pilot

**Card:** `S1-05` (`EPIC_065_HUB`)  
**Scope:** Local `hub-evaluator` implementation (`Apache-2.0`) — **no remote GitHub repos created and nothing pushed**.

## Delivered Artifacts (`hub-evaluator`)

- `LICENSE` (Apache-2.0)
- `runners/__init__.py`, `runners/bot_tournament/{__init__.py,engine.py,sandbox.py,slot_validator.py,bracket.py}`
  - Deterministic seeded `13x9` symmetric grid Packet Capture-the-Flag (`swarm-wars-ctf`) referee engine with pure-integer JSON I/O and strictly numeric, bot-string-free replay emitter (`<= 512 KiB` raw, `<= 256 KiB` gzipped).
  - 3-way container isolation (`--network=none --read-only --cap-drop=ALL --security-opt=no-new-privileges --pids-limit=32 --memory=128m --memory-swap=128m --cpus=1 --user 65534:65534`, `docker pause`/`unpause` cgroup freezer) plus offline restricted-subprocess runner (`SIGSTOP`/`SIGCONT`, scrubbed env, POSIX rlimits, CPU chess clock, `500ms` wall-clock deadlock watchdog).
  - Immutable `bots/u<github_user_id>/` slot validator (`100644` mode, lowercase ASCII, `<= 15` files, `<= 256 KiB`, zero dotfiles/`..`/symlinks/submodules, `par_bots/` and control paths protected).
  - Bounded Swiss/Anchor placement bracket runner (3 fixed Par Bots + up to 12 rating-stratified ladder bots, pairwise K-factor decay, D1-compatible `tournament_matches` JSON).
- `challenges/swarm-wars-ctf/`:
  - `cns/hub.yaml` — passes `framework/cns_hub.py` v1 validation (`evaluator.kind: bot_tournament`, `auto_merge_mode: author_slot_dir`, `author_slot_prefix: "bots/u"`).
  - `README.md` — game rules & wire protocol v1.
  - `par_bots/{greedy,defensive,minimax}/bot.py` — 3 tiered baseline Par Bots.
  - `bots/u10001/bot.py` — reference challenger bot.
  - `fixtures/sample_replay.json` — deterministic replay fixture (`seed=505`, `par_minimax` vs `u10001`, Team B wins `18-13` in `102` turns, `reason=0` score limit).
  - `viewer/{index.html,styles.css,replay.js}` — standalone zero-inline-script HTML5 `<canvas>` 20s animated Replay Viewer (`#0F1B2D` Navy / `#E2553F` Coral, Light/Dark theme, play/pause/restart/scrub/speed controls, `?beat=@handle` deep link, zero `innerHTML`).
- `tests/test_bot_tournament.py` — 25 unit & integration tests.

## Sample Replay Metrics

| Metric | Value | Cap |
| :--- | :--- | :--- |
| Fixture | `challenges/swarm-wars-ctf/fixtures/sample_replay.json` | — |
| Match | `seed=505`, `par_minimax` (`-3`) vs `u10001` (`10001`) → `13-18` (102 turns, 4 captures, 11 packets) | 120 turns |
| Raw JSON size | `6,723` bytes (`6.6 KiB`) | `524,288` bytes (`512 KiB`) |
| Gzip size (`level=6, mtime=0`) | `1,332` bytes (`1.3 KiB`) | `262,144` bytes (`256 KiB`) |
| SHA-256 | `b8ae0c134a6ab081adf1a98892684d270036cafa43006610624bec9982f37aa3` | — |
| Bot strings / non-int leaves | `0` | `0` |

## Par Bot Elo Standings (6 seeds × mirrored legs, `initial=1000`, `K=32`)

**Par-Only Calibration (36 matches):**

| Rank | Bot | Elo |
| :--- | :--- | ---: |
| 1 | `par_minimax` (`-3`) | `1161` |
| 2 | `par_defensive` (`-2`) | `998` |
| 3 | `par_greedy` (`-1`) | `841` |

**All-4 Calibration Including Reference Challenger (72 matches, 4 draws):**

| Rank | Bot | Elo |
| :--- | :--- | ---: |
| 1 | `sub_u10001` (`10001`) | `1212` |
| 2 | `par_minimax` (`-3`) | `1094` |
| 3 | `par_defensive` (`-2`) | `906` |
| 4 | `par_greedy` (`-1`) | `788` |

## Verified Test Output

Command (in `hub-evaluator` worktree):

```bash
/usr/bin/python3 -m pytest -q tests/test_bot_tournament.py
```

Result:

```text
.........................                                                [100%]
25 passed in 1.44s
```

Additional check:

- `node --check challenges/swarm-wars-ctf/viewer/replay.js` — exited `0` (zero syntax errors).

## Known Limits & Next Steps

- Docker daemon was not running inside the sandboxed environment; Docker flag construction (`--network=none`, `--read-only`, `--cap-drop=ALL`, `--pids-limit=32`, `--memory=128m`, `--cpus=1`, `--user 65534:65534`, `/bot:ro`) and `parse_cgroup_cpu_stat_usec` are unit-tested, while live container execution will run on GitHub-hosted CI runners.
- On macOS sandboxes where `/proc` and `/bin/ps` are blocked, `LocalSubprocessBotTransport` falls back cleanly to active `SIGCONT -> SIGSTOP` turn duration for CPU chess-clock enforcement.
- Creating the public `swarmcns/swarm-wars-ctf` repository and publishing the Phase 0 landing page remain gated on explicit Project Owner approval (per `S1-05` acceptance criteria).
