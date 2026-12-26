# SwarmCNS Hub & Swarm Duels Community Registry: live state

Last checkpoint: **2026-12-26 14:19 ET** (`_cns/` created). `epic.py checkpoint` rewrites this stamp with the current ET time after render and `validate --strict` succeed; history is in `LOG/`.

## Read in this order

1. This file.
2. `generated/DAG.md` (ready-now list and critical paths).
3. The cards for the work at hand (`work/<ID>.md`).
4. The decisions they cite (`DECISIONS.md`).
5. When scope or sequencing is in question: `EPIC.md` (charter, standing rules) and `PLAN.md` (stages, gates, fixed times).

## STANDING RULINGS OF PROJECT OWNER

- **D-20261226-01**: Build SwarmCNS Hub (`https://hub.swarmcns.ai`) on Cloudflare as an open, free, zero-friction community registry (`duel`, `open_build`, `research`, `bug_hunt`, `game_jam`) with Swarm Duels as the competitive arena and optional non-custodial sponsored bounties.
- **D-20261226-02**: Keep `swarmcns/swarmcns` 100% pure Python zero-dep (Core protocol/gates/CLI + Apache-2.0 `actions/cns-hub-report/`); host the Cloudflare Workers/D1/R2 web app in companion repo `swarmcns/swarmcns-hub` (dogfooding Thin-Repo `cns init` as Swarm #1) and the SHA-pinned reusable evaluator in `swarmcns/hub-evaluator`.
- **D-20261226-03**: Mint official Duel scores and Ranked Cred exclusively via two-stage fork-safe GitHub Actions OIDC (`RS256`, pinned `job_workflow_sha`, `github-hosted` runner), server-side cross-checked via GitHub API, with atomic D1 `webhook_deliveries` `jti` replay defense (local `cns verify` receipts are strictly `unranked_local`).
- **D-20261226-04**: `cns hub join <slug>` runs pure-Python `verify-repo --strict` and defaults to `--sandbox` (`--unsafe-host-checkout` restricted to `HUMAN_ONLY_ESCAPE_TOOLS`); Cred uses 4 axes (`Duelist`, `Builder`, `Skeptic` `9×` catch bonus, `Host`) across 4 Trust Tiers in an append-only D1 ledger with `revokes_entry_id` clawbacks, zero self-dealing, and `cns:slop` circuit-breaking.
- **D-20261226-05**: Project Owner approved `D-20261226-02`..`04`, selected `Apache-2.0` for companion repo `swarmcns/swarmcns-hub`, and deferred committing `EPIC_065_HUB` until concurrent dot releases finish.
- **D-20261226-06**: Added Code-a-Bot Tournament (`bot_tournament`) with animated HTML5 replays, zero-throwaway Stage 0 Pilot (`S1-05`, `swarmcns/swarm-wars-ctf` absorbed in-place by full Hub), and Autonomous Distribution & Zero-Babysitting Community Ops (`S3-04`: `broadcast_queue`, Grokbot/`@swarmcns`/`updates.swarmcns.ai` syndication, biweekly auto-rotation, quarantined escalations); Owner approved local git commit after `v2.9.1`.
- **D-20261226-07**: Full-System Launch Strategy — build the complete v1 `hub.swarmcns.ai` end-to-end (`S1` → `S2` → `S3` → `S4`) before public promotion so viral *Swarm Wars* launch traffic lands on a retention-ready platform with permanent `/@handle` profiles, multi-swarm discovery, badges, and proposal submission from Day 1.
- **D-20261226-08**: Zero-Human-Approval Autonomous PR Pipeline — zero-secret Duel repos auto-run `--network=none` fork PR CI (`pr_eval_only` scores without merging), Code-a-Bot ladders mechanically enforce `bots/<pr_author>/`-only paths + auto-squash-merge via trusted `workflow_run`, and `lean_oracle`/`skeptic_verified` cards auto-merge cleanly with human escalation only on exceptions. Full end-to-end build green-lit by Project Owner.
- **D-20261226-09**: 4-Oracle Judging (`lean4_kernel` 3-axiom/lock/non-vacuity, `deterministic_sandbox`, `empirical_repro`, `oss_catalyst`, Lean `#94`), 7-day `Provisional → Verified` Falsification Window (`+75` Skeptic Cred), External-Solution Radar (`resolved_externally`, `+20` Scout Cred, weekly Horizon Watcher, 1-click Lean 4 Formalization auto-fork), `catalyst` + `continuous_frontier` modes, and Two-Lane Editorial Desk (`S2-05`).
- **D-20261226-10**: Dedicated private ops control plane (`swarmcns/hub-ops`, `repo_posture: private_team`) running SwarmCNS internally across 8 ops streams + Watchlist (`launch`, `promotions`, `crm`, `editorial`, `horizon`, `moderation`, `community`, `sre`, `watchlist` + paired `*_intake` queues) with strict one-way `PRIV-06` flow to public `swarmcns/swarmcns-hub`.
- **D-20261226-11**: Pre-Build Hardening Crucible rulings — atomic `"sha"` auto-merge + `bots/u<github_user_id>/` + Stage 2 `run_id`/`pr.user.id` + `VerifyHarness.lean` + metaprogramming ban + blind `empirical_repro` re-seeding + anti-griefing Provisional Class A/B + GitHub Artifact Attestations API + `@cf-wasm/resvg` Queue OG PNG + `HTMLRewriter` + `shadow_unclaimed` users + zero-LLM deterministic broadcasts (30d approval default) + pull-based Admin/Steward Control Plane (`S2-06`) + `system_flags` kill-switches + 4-Tier Hero Fallback Ladder + Lean 4 `#90–#95` (approved in `D-20261226-13`).
- **D-20261226-12**: Upstream Lean 4 metaprogramming bans + optional `VerifyHarness.lean` mode into `modules/lean/lean_audit.py` (`S1-04`), and use SHA-256 digest-pinned GHCR pre-baked Mathlib `.olean` images + read-only `lake exe cache get` mounts in `swarmcns/hub-evaluator` (`S3-03`) — never rebuild Mathlib from source on PR runs.
- **D-20261226-13**: Project Owner approved `D-20261226-11` and Wave 4 sandbox GitHub org isolation (`swarmcns-arena`, `$0` Actions spend cap) for zero-approval public challenge repos (`swarm-wars-ctf` + Season 0 Duels).

## Rulings made under delegation, for your review

- **D-20261226-11** (Pre-Build Hardening Crucible rulings — explicitly reviewed and approved by Project Owner in `D-20261226-13`).

## Orchestrator notes

Bootstrapped `EPIC_065_HUB` on 2026-12-26 after two 4-specialist Adversarial Crucibles (Initial Design + Pre-Build Hardening). Authored Master Orchestration (`065_000_HUB`) + 3 child specs (`065_001_HUB`..`065_003_HUB`) and 16 DAG-wired cards (`S1-01`..`S4-01`, incl. `S1-05`, `S2-05`, `S2-06`, `S3-04`). Ready to launch sequential 4-wave `/swarm` build once `v2.9.1` CI + tag on `0ceb4847` finishes.

## Running agents

none

## PROD

`swarmcns.ai` Cloudflare zone (`2105c3625e087223473f38753e784f2d`) verified live. Companion GitHub repos created (`private` during build): `https://github.com/swarmcns/hub-ops` (stays private), `https://github.com/swarmcns/swarmcns-hub` (flips public `Apache-2.0` at Wave 4 after audit), `https://github.com/swarmcns/hub-evaluator` (flips public `Apache-2.0` at Wave 4 after audit). No `hub.swarmcns.ai` Cloudflare resources provisioned yet (gated on `S4-01` and explicit Project Owner approval).

## Generated from the cards (`epic.py state`)

<!-- eos:auto:start -->
_Generated by `cns state` (the orchestrator's `render` runs it). Do not edit between the markers; change the cards or PLAN.md._

### Cards by status

todo **1** · in progress **2** · blocked **0** · done **19** · deferred **0** · dropped **0** · total **22**

### In progress (2)

| Card | Title | Owner | Agent | Worktree · branch | Started |
|---|---|---|---|---|---|
| S3-08 | Wave 3.5 Private Sim Lab & Zero-Placeholder Cleanup | coordinator | coordinator | — | 2026-12-26 14:12 |
| S4-01 | Zero-mock E2E, Cold Cross-Model @verifier, Approval-Gated Cloudflare… | — | coordinator | — | 2026-12-26 13:03 |

### Blocked (0)

_None._

### Awaiting Project Owner (0)

_None._

### Ready now: 0 cards (todo, every dependency done)

_None._

### Next fixed times (from PLAN.md 'Fixed times')

_No dated fixed time on or after today._
<!-- eos:auto:end -->

## Open questions for Project Owner

<!-- Questions that block a card are on the card (`awaiting: owner` plus a `question` line) and listed under "Awaiting Project Owner" above. List here only the rest (a decision with no card yet, a heads-up), each by D-id or card id. Write "none" when there are none. -->

## Next dispatches and deploys

<!-- What to dispatch next (the ready-now list is in the generated section; name the cards on the critical path and anything that can start in parallel, within the epic's WIP limit) and the next deploys, with their windows from PLAN.md. Pointers by card id. -->
