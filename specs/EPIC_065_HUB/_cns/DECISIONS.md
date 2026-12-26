# SwarmCNS Hub & Swarm Duels Community Registry — Decisions

Append-only. One entry per ruling, newest last: `## D-YYYYMMDD-NN — title`, then the seven fields below. Record a decision here before or with the chat reply that announces it. Never edit or remove an entry; to change one, append a new entry with `Supersedes: D-...` (`epic.py validate` checks this against git). The title names the decision (a date alone is not a title), and `decision` states it.

```markdown
## D-YYYYMMDD-NN — Short title that names the decision

- **date/time (ET):** YYYY-MM-DD HH:MM
- **by:** Project Owner | Orchestrator | <agent id>
- **decision:** What was decided, in full.
- **verbatim:** Project Owner's exact words, or `none recorded`.
- **rationale:** Why.
- **supersedes:** [] or D-YYYYMMDD-NN
- **amends:** [] or D-YYYYMMDD-NN (a partial correction; the earlier entry stays)
- **standing:** true when this is a freeze, an approved architecture, or a spending line that belongs under STANDING RULINGS OF PROJECT OWNER in STATE.md
- **reviewed_by_owner:** yes when Project Owner has explicitly accepted a delegated ruling that amends or supersedes a standing one
- **source:** Where it came from (chat time, spec section, evidence file).
```

Optional fields, written the same way: `amends`, `standing: true` (a freeze, an approved architecture, or a spending line) and `reviewed_by_owner: yes` (Project Owner has accepted a delegated change to a standing ruling). Before appending by hand, read the real last lines of the file and add after the final line; searching for the last `## D-` heading and inserting after its last matched field splits the previous entry and reads as an edit of a committed decision.

Open questions for a person are not entries here: put them on the card they block (`awaiting: owner` and a `question` line), where `STATE.md` shows them.

## D-20261226-01 — SwarmCNS Hub scope: open free community commons + Swarm Duels arena + non-custodial bounties

- **date/time (ET):** 2026-12-26 09:35
- **by:** Project Owner
- **decision:** Build SwarmCNS Hub (`https://hub.swarmcns.ai`) hosted on Cloudflare as an open, free, zero-friction community registry of live joinable SwarmCNS swarms (`duel`, `open_build`, `research`, `bug_hunt`, `game_jam`) with Swarm Duels as its competitive arena and optional non-custodial sponsored bounties.
- **verbatim:** "I think SwarmCNS Hub is actually a good idea for this. The duels could be the competitive arena. It should definitely be open, free, community commons, zero friction. Sure, there could be sponsored challenges and bounties in there. We could support that."
- **rationale:** Combines competitive Duel energy and viral shareability with lasting open-source/research swarm utility while keeping the platform zero-friction and avoiding custodial escrow/money-transmission liability.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 09:35 ET; `specs/EPIC_065_HUB/065_000_HUB_MASTER_ORCHESTRATION.md`.

## D-20261226-02 — Core/Edge vs Companion Repo split (`swarmcns/swarmcns` + `swarmcns/swarmcns-hub` + `swarmcns/hub-evaluator`)

- **date/time (ET):** 2026-12-26 09:42
- **by:** Orchestrator
- **decision:** Keep `swarmcns/swarmcns` 100% pure Python zero-dep (protocol schema, offline gates, opt-in SSRF-pinned CLI client, Thin-Repo `hub.yaml` allowlist, Lean 4 `#90–#93`, TLA+ model, and Apache-2.0 `actions/cns-hub-report/`). Host the Cloudflare Workers/D1/R2 web service in a dedicated companion repo `swarmcns/swarmcns-hub` (dogfooding Thin-Repo `cns init` as Swarm #1) and the SHA-pinned reusable Duel evaluator in `swarmcns/hub-evaluator`.
- **verbatim:** none recorded
- **rationale:** Unanimous Round-2 Crucible consensus (`Lens 1` + `Lens 2`): avoids Node/Wrangler lockfiles polluting PyPI packaging or triggering the 7-job Python CI matrix, decouples Cloudflare deploy cadence from PyPI releases, and cleanly separates Core `FSL-1.1-Apache-2.0` from Edge/Hub services.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** no
- **source:** 4-Lens Adversarial Crucible Round 2; `specs/EPIC_065_HUB/065_000_HUB_MASTER_ORCHESTRATION.md` Section 2 & 3.

## D-20261226-03 — Zero-secret GitHub Actions OIDC + server-side artifact cross-check + D1 atomic replay defense

- **date/time (ET):** 2026-12-26 09:42
- **by:** Orchestrator
- **decision:** Local `cns verify` receipts are strictly unranked/self-reported telemetry (`eval_trust: unranked_local`). Official Duel scores and Ranked Cred are minted solely via two-stage fork-safe GitHub Actions OIDC (`alg: RS256`, pinned `job_workflow_sha`, `runner_environment == "github-hosted"`), server-side cross-checked against `api.github.com` run/artifact digests, with `oidc:<jti>` deduplicated atomically in D1 `webhook_deliveries` inside `DB.batch([...])` (zero KV replay race).
- **verbatim:** none recorded
- **rationale:** Closes local receipt forgery, POST-body tampering, fork-PR secret theft (`pull_request_target`), and KV eventual-consistency replay attacks (`Lens 1` + `Lens 2` + `Lens 3`).
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** no
- **source:** 4-Lens Adversarial Crucible Round 2; `specs/EPIC_065_HUB/065_002_HUB_CLOUDFLARE_EDGE_AND_SECURITY.md` Section 3.

## D-20261226-04 — Sandbox-first untrusted join (`--sandbox` default) & 4-axis Cred with 4 Trust Tiers

- **date/time (ET):** 2026-12-26 09:42
- **by:** Orchestrator
- **decision:** `cns hub join <slug>` runs pure-Python `verify-repo --strict` and defaults to `--sandbox` (`cns_sandbox.py` OCI container); `--unsafe-host-checkout` requires interactive human CLI consent and is registered in `HUMAN_ONLY_ESCAPE_TOOLS`. Cred uses 4 human-readable axes (`Duelist`, `Builder`, `Skeptic` with `9×` defect-catch bonus, `Host`) across 4 Trust Tiers (`official`, `verified_oss`, `community` separate bucket, `unranked`) in an append-only D1 ledger with `revokes_entry_id` clawbacks, zero self-dealing, and `cns:slop` circuit-breaking.
- **verbatim:** none recorded
- **rationale:** Neutralizes prompt-injection/repo-trap attacks against joiners' local agents and prevents Cred farming, self-dealing, win-trading, and AI PR slop against open-source maintainers (`Lens 3` + `Lens 4`).
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** no
- **source:** 4-Lens Adversarial Crucible Round 2; `specs/EPIC_065_HUB/065_002_HUB_CLOUDFLARE_EDGE_AND_SECURITY.md` & `065_003_HUB_UX_GAME_MECHANICS_AND_SEASON_ZERO.md`.

## D-20261226-05 — Owner sign-off on Crucible rulings & Apache-2.0 license for `swarmcns/swarmcns-hub`

- **date/time (ET):** 2026-12-26 09:55
- **by:** Project Owner
- **decision:** Approved `D-20261226-02`, `D-20261226-03`, and `D-20261226-04`; selected `Apache-2.0` as the license for companion repo `swarmcns/swarmcns-hub`; deferred scoped git commit until concurrent dot releases finish.
- **verbatim:** "Okay, everything is approved. We'll go with the Apache-2.0 license. I'm not really worried about somebody creating another competing one. We're finishing up a few dot releases, so you can wait to commit, I guess."
- **rationale:** Maximizes open community commons trust and zero-friction adoption for `hub.swarmcns.ai` while avoiding git-head contention during active dot releases.
- **supersedes:** []
- **amends:** ["D-20261226-02"]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 09:54 ET.

## D-20261226-06 — Add Code-a-Bot Tournament (`bot_tournament`), Zero-Throwaway Stage 0 Pilot (`S1-05`) & Autonomous Distribution Engine (`S3-04`)

- **date/time (ET):** 2026-12-26 10:07
- **by:** Project Owner
- **decision:** Add `bot_tournament` (Code-a-Bot deterministic round-robin bracket with watchable 20-second HTML5 Canvas replays) led by Season 0 Flagship #0 (`swarmcns/swarm-wars-ctf`) as a zero-throwaway Stage 0 Pilot (`S1-05`, seamlessly absorbed in-place when full `hub.swarmcns.ai` launches), and add `S3-04` (Autonomous Self-Promoting Distribution & Community Ops Engine: verified `broadcast_queue` with `<=1/day` highlight & `1/week` digest caps, Grokbot/`@swarmcns` & `updates.swarmcns.ai` syndication, biweekly auto-rotation, and quarantined inbox escalations).
- **verbatim:** "Actually, we should add the Codabot tournament format if we missed that... The problem, really, that I have is I would need to really automate the outreach and community management. I could do that with Grokbot, perhaps, but I can't be manually going around and trying to promote this. It has to sort of promote itself, and I have to create a system that does that... I think you could card all of this. And you could commit it."
- **rationale:** Captures the highest-virality uncheatable Duel format (watchable bot battles), guarantees zero orphaned repos/sites between Pilot #0 and full Hub, and ensures the Hub promotes and rotates itself with minimal founder babysitting.
- **supersedes:** []
- **amends:** ["D-20261226-01"]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 10:06 ET; `specs/EPIC_065_HUB/065_003_HUB_UX_GAME_MECHANICS_AND_SEASON_ZERO.md`.

## D-20261226-07 — Full-System Launch Strategy (Build Complete v1 Hub Before Public Promotion)

- **date/time (ET):** 2026-12-26 10:15
- **by:** Project Owner
- **decision:** Build the complete v1 SwarmCNS Hub end-to-end (`S1` Core/CLI/OIDC → `S2` Cloudflare Edge/D1/Security → `S3` Web UI/Highlights/Auto-Distribution + Season 0 Flagship Swarms incl. `swarm-wars-ctf` → `S4` Launch Gate) before public promotion, rather than launching a standalone dead-end static pilot. `S1-05` (`swarm-wars-ctf`) serves as the marquee Season 0 launch Duel inside the live `hub.swarmcns.ai` ecosystem from Day 1.
- **verbatim:** "Well, the thing is, if Wave Zero actually got a lot of attention, there'd be nowhere for them to go to continue. That sort of argues for actually just building the whole system and promoting it with some Wave Zero kinds of wars."
- **rationale:** Captures viral launch traffic (HN, X, Reddit) onto a retention-ready platform with permanent `/@handle` profiles, multiple live Duels & Open Swarms, embeddable GitHub badges, proposal submission, and automated distribution — avoiding burning the first big attention spike on a dead-end single-repo page.
- **supersedes:** []
- **amends:** ["D-20261226-06"]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 10:14 ET.

## D-20261226-08 — Zero-Human-Approval Autonomous PR Evaluation & Path-Locked Auto-Merge

- **date/time (ET):** 2026-12-26 10:16
- **by:** Project Owner
- **decision:** Player PRs across Hub Duels, Code-a-Bot ladders, and verifiable Open/Proof Swarms must be evaluated and merged autonomously without manual human watching or approval: (a) dedicated zero-secret Duel repos auto-run `--network=none` Stage 1 CI on fork PRs with zero manual approval; (b) benchmark/race Duels score directly from PRs (`pr_eval_only`, zero merge needed); (c) Code-a-Bot ladders (`swarm-wars-ctf`) mechanically enforce strict `bots/<pr_author>/`-only paths + static/proof gates and auto-squash-merge via trusted `workflow_run` App; (d) Lean 4 oracle (`lean_oracle`) and disjoint Cross-Model-Skeptic-verified (`skeptic_verified`) cards auto-merge automatically, escalating to a human only on protected-path or policy exceptions. Confirmed full end-to-end build of `EPIC_065_HUB` before public promotion.
- **verbatim:** "Also, those PRs get submitted by players, but I don't want to have to manually watch that and approve the PRs. We need something that can automatically do that. So, have we then decided? Let's just go build the whole thing, which I'm fine with. We can do that. I got plenty of credits. Why not just build everything and then promote it? I think that might be the better move."
- **rationale:** Eliminates human founder bottleneck on player submissions while maintaining strict zero-secret Stage 1 isolation and mechanical path/oracle/skeptic safety boundaries.
- **supersedes:** []
- **amends:** ["D-20261226-03", "D-20261226-07"]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 10:16 ET; `specs/EPIC_065_HUB/065_001_HUB_PROTOCOL_CLI_AND_OIDC_BRIDGE.md` & `065_002_HUB_CLOUDFLARE_EDGE_AND_SECURITY.md`.

## D-20261226-09 — 4-Oracle Mechanical Judging, 7-Day Provisional Falsification Window, External-Solution Radar, Catalyst Mode & Two-Lane Editorial Desk

- **date/time (ET):** 2026-12-26 10:27
- **by:** Project Owner
- **decision:** Fold rigorous scientific/mathematical verification and ecosystem-catalyst architecture into `EPIC_065_HUB`: (1) explicit 4-Oracle judging (`lean4_kernel` with SHA-256 locked statement + strict `{propext, Classical.choice, Quot.sound}` axiom audit banning `native_decide`/`sorryAx`/custom axioms + pre-publication non-vacuity witness; `deterministic_sandbox`; `empirical_repro` clean-room CI + hostile Skeptic panel; `oss_catalyst`) + Lean 4 `#94`; (2) mandatory 7-day `Provisional → Verified` public falsification window (`+75` Skeptic Cred for upheld refutations) for serious scientific/mathematical wins; (3) External-Solution Radar (`resolved_externally`, verified arXiv/DOI/GitHub citations, `+20` Scout Cred, weekly Horizon Watcher, and 1-click Auto-Fork of informal proofs into Lean 4 Formalization Swarms); (4) `catalyst` ("Fill a Gap in the World") mode + `continuous_frontier` unbounded optimization challenges; (5) Two-Lane Editorial Desk (`frontier_curated` + automated `community` with prior-art/duplicate/non-vacuity checks).
- **verbatim:** "Yeah, this is all good. Fold it in."
- **rationale:** Protects scientific credibility against AI proof smuggling, vacuous proofs, and benchmark leakage; keeps open research challenges accurate as external labs publish breakthroughs; and pairs buzzworthy daily/weekly wars with durable scientific and open-source ecosystem value.
- **supersedes:** []
- **amends:** ["D-20261226-01", "D-20261226-04"]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 10:26 ET; `specs/EPIC_065_HUB/065_000_HUB_MASTER_ORCHESTRATION.md`..`065_003_HUB_UX_GAME_MECHANICS_AND_SEASON_ZERO.md`.

## D-20261226-10 — Dedicated Private Ops Control Plane (`swarmcns/hub-ops`, `repo_posture: private_team`)

- **date/time (ET):** 2026-12-26 10:30
- **by:** Project Owner
- **decision:** Run internal SwarmCNS Hub operations and community management inside a dedicated private SwarmCNS repository (`swarmcns/hub-ops`, `repo_posture: private_team`) covering 5 internal streams (`editorial_frontier`, `moderation_escalations`, `broadcast_and_horizon`, `sponsor_bounty_crm`, `sre_cloudflare_ops`) with a strict one-way `PRIV-06` boundary into public `swarmcns/swarmcns-hub`.
- **verbatim:** "Yeah, we should definitely add the dedicated private ops repo, don't you think?"
- **rationale:** Protects anti-cheat/collusion/abuse investigations and third-party reporter/sponsor PII from public exposure, enables multi-machine/multi-agent coordination across Grokbot, Editorial AI, Horizon Watcher, Cloudflare SRE, and trusted stewards via private Git `refs/cns/*`, and dogfoods SwarmCNS's non-coding ops modules cleanly.
- **supersedes:** []
- **amends:** ["D-20261226-02"]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 10:29 ET; `specs/EPIC_065_HUB/065_000_HUB_MASTER_ORCHESTRATION.md` & `065_003_HUB_UX_GAME_MECHANICS_AND_SEASON_ZERO.md`.

## D-20261226-11 — Pre-Build Hardening Crucible Rulings (Auto-Merge TOCTOU, VerifyHarness.lean, Artifact Attestations, Shadow Users, Admin Control Plane & Zero-LLM Broadcasts)

- **date/time (ET):** 2026-12-26 10:55
- **by:** Orchestrator (Pre-Build Hardening Crucible — 4 Read-Only Specialists)
- **decision:** Fold all P0/P1/P2 Pre-Build Hardening Crucible fixes into `EPIC_065_HUB` (`065_000`..`065_003`, `S1-01`..`S4-01` + new `S2-06`) and `/Users/nova/hub-ops` before Wave 1 begins:
  1. **Zero-Human-Approval Auto-Merge & Sandbox Hardening (`Lens 1`):** Stage 2 + Hub Worker verify exact `triggering_run.path`, `event == "pull_request"`, `pr.base.ref == default_branch`, zero `.github/**`/protected-path diffs, and Stage 1 workflow blob SHA; pass atomic `"sha": evaluated_head_sha` on squash-merge; anchor contributor identity strictly to live `pr.user.id` (never `workflow_run.actor_id`); verify Stage 2 `oidc.run_id` (`in_progress`) + Stage 1 `triggering_run_id` (`completed`/`success`); use immutable `bots/u<github_user_id>/` + separate `par_bots/` + `100644`-only Git Tree mode; read `owns_paths`/`runtime: cli` strictly from `base_sha` (patching pre-existing `actions/cns-proof-check/action.yml:163-211`); require trusted CI Skeptic check-run or `APPROVED` GitHub review bound to `evaluated_head_sha` for `skeptic_verified`; run two-stage split blind holdouts (`retention-days: 1`, `timeout-minutes <= 10`, zero-network compile+exec); enforce 3-way container isolation + pause idle bot + CPU-time chess clock + bounded Swiss/Anchor placement for `bot_tournament`; add **Lean 4 `#95 CnsFormal.HubAutoMergeGateMatrix`**.
  2. **Ironclad `lean4_kernel`, `empirical_repro`, Anti-Griefing Provisional Window & External-Solution Radar (`Lens 2`):** Enforce external `VerifyHarness.lean` definitional-equality (`@Submission.target_proof`) + `NonVacuityWitness.lean` bound to `ChallengeStatement.spec.Hyp` + `lean4checker --fresh` + programmatic `Lean.CollectAxioms.collect` + locking `lakefile.toml`/`lake-manifest.json`/`NonVacuityWitness.lean` + compile-time metaprogramming ban (`run_cmd`/`#eval`/`initialize`/`@[init]`/`debug.skipKernelTC`/`IO.Process`/`IO.FS`/`maxHeartbeats 0`) in two-phase `--network=none` read-only Mathlib cache containers; `empirical_repro` blind CI re-seeding (`HMAC-SHA256`), LCB floor, `3/user/24h` cap, `compute_profile`, and label-shuffle canary; `submissions.status` expanded with `provisional`/`refuted`, Class A (`machine_verifiable` instant `422` reject on non-repro) vs Class B (`steward_triaged`, `>=25` Cred, max 2 open, `-15` frivolous penalty, hard `+7d` max extension cap `max_total_provisional_days = 14`), atomic 15m graduation Cron; query `teorth/erdosproblems` via `api.github.com` (Tier-1 corroboration, never close on raw crank arXiv preprints, preserve prior partial Cred, honor `external_published_at` cutoff, GitHub template-generator for user Lean auto-fork).
  3. **Cloudflare Edge, Artifact Attestations, OG PNG & Shadow Users (`Lens 4`):** Replace Worker ZIP downloads with **GitHub Artifact Attestations API (`GET /repos/{owner}/{repo}/attestations/sha256:{digest}`)** via `actions/attest-build-provenance` (100% `api.github.com`, zero Azure Blob 302 redirects) + `Content-Encoding: gzip` (`<=256 KiB` compressed / `<=768 KiB` raw); pre-render 1200×630 OG PNGs asynchronously in `HUB_SYNC_QUEUE` via pure TS SVG + `@cf-wasm/resvg` + ~25 KiB subsetted fonts → immutable R2; add `"/h/*"`, `"/s/*"`, `"/@*"` to `assets.run_worker_first` with streaming `HTMLRewriter` + static zero-inline-script CSP + `$5/mo` Workers Paid baseline; auto-upsert `shadow_unclaimed` `users` row on first OIDC PR; make `cns hub propose` open pre-filled web URL + OIDC auto-sync; dual-register `HUMAN_ONLY_ESCAPE_TOOLS` in `cns_mcp.py` + `cns_extensions.py`; fix bucketed `cred_ledger` SUM invariant (`ranked` vs `community`); lock Canonical HTTP API & Auth Matrix; standardize all specs/cards to **8 Season 0 Flagship Swarms (`#0–#7`) + `swarmcns-hub`**, **19 D1 tables**, and **Lean 4 `#90–#95`**.
  4. **Zero-LLM Broadcasts, Admin/Steward Control Plane (`S2-06`), 4-Tier Hero Ladder & `hub-ops` Routing (`Lens 3`):** Pure TS deterministic broadcast templates (`gh/<handle>`, no `@mentions`/external URLs, `official`/`frontier_curated` + `verified` only), 30-day `awaiting_approval` default + `POST /api/v1/broadcasts/lease` + `/ack`, disable Grokbot LLM X auto-replies; add `S2-06` (`/api/v1/admin/*`, pull-based `GET /api/v1/admin/escalations`, `GET /api/v1/admin/pulse`, `system_flags` kill-switches + `GET /api/v1/runtime-status`, `admin_audit_log`, `steward_roles`, `rotation_schedule`, `moderation_log.visibility` fixing `PRIV-06` leak); add `needs_host` status + 7-check Hero Readiness + 4-tier Hero Fallback Ladder with 26 pre-committed epoch seed packs (`E01..E26`); fix `/Users/nova/hub-ops` `markdown_dir` intake streams & collision-free `cns_routing.yaml` rules.
- **verbatim:** "Actually, before I run the big four-face swarm and do everything, I think you should run a crucible on it again... Let's really hit it hard and make sure that, before we build it, we've really thought everything through."
- **rationale:** Eliminates 18 P0 production/security/runtime/DAG defects caught across 4 independent specialist audits prior to Wave 1 kickoff.
- **supersedes:** []
- **amends:** ["D-20261226-03", "D-20261226-04", "D-20261226-06", "D-20261226-08", "D-20261226-09", "D-20261226-10"]
- **standing:** true
- **reviewed_by_owner:** no
- **source:** 4-Specialist Pre-Build Hardening Crucible 2026-12-26 10:50 ET.

## D-20261226-12 — Upstream `modules/lean/lean_audit.py` Hardening (`S1-04`) & Pre-Baked GHCR Mathlib `.olean` Images (`S3-03`)

- **date/time (ET):** 2026-12-26 11:01
- **by:** Project Owner
- **decision:** Fold two engineering upgrades directly into `EPIC_065_HUB` before build kickoff: (1) upstream the Lean 4 compile-time metaprogramming bans (`run_cmd`, `#eval`, `initialize`, `@[init]`, `elab`, `macro`, `debug.skipKernelTC`, `IO.Process`, `IO.FS`, `maxHeartbeats 0`, `native_decide`, `@[csimp]`) and optional `VerifyHarness.lean` definitional-equality mode directly into `/Users/nova/swarmcns/modules/lean/lean_audit.py` in `S1-04`; (2) **never rebuild Mathlib from source on PR runs** — `swarmcns/hub-evaluator` (`S3-03`) uses SHA-256 digest-pinned GHCR Lean/Mathlib `.olean` container images pre-baked via `lake exe cache get` (or trusted-host `lake exe cache get` mounted read-only `:ro` into `--network=none`, never writing back from untrusted PR runs to shared Actions cache).
- **verbatim:** "For the optional upstream follow-on, you should add that into the swarm. One other thing: when we're using Lean, we shouldn't rebuild Mathlib from scratch every time. There are Git images that we can use, and it saves a lot of time when you're compiling that. Should we add that into the spec?"
- **rationale:** Shares one audited Lean anti-gaming scanner across all SwarmCNS Lean repos and cuts Lean PR evaluation from ~60 min to ~15–30s with zero cache-poisoning risk.
- **supersedes:** []
- **amends:** ["D-20261226-11"]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 10:58 ET; `specs/EPIC_065_HUB/065_001_HUB_PROTOCOL_CLI_AND_OIDC_BRIDGE.md`..`065_003_HUB_UX_GAME_MECHANICS_AND_SEASON_ZERO.md`.

## D-20261226-13 — Owner Sign-Off on `D-20261226-11` & Dedicated `swarmcns-arena` Sandbox GitHub Org for Zero-Approval Challenge Repos

- **date/time (ET):** 2026-12-26 11:02
- **by:** Project Owner
- **decision:** Approved all Pre-Build Hardening Crucible rulings (`D-20261226-11`, incl. `$5/mo` Cloudflare Workers Paid plan baseline and 30-day `awaiting_approval` default on `@swarmcns` broadcasts) and approved hosting zero-approval public challenge repos (`swarm-wars-ctf` and Season 0 Duels) inside a dedicated sandbox GitHub org (`swarmcns-arena`, `$0` Actions spend cap) at Wave 4 so fork-PR floods can never starve `swarmcns` core CI concurrency or the 500 MB org artifact quota.
- **verbatim:** "And yes, Wave 4 isolation is approved, and yes, I'm happy with the pre-build hardening." (dictated as "Wayfair isolation")
- **rationale:** Completely isolates zero-approval external fork-PR compute and artifact quotas from `swarmcns` core engineering releases.
- **supersedes:** []
- **amends:** ["D-20261226-11"]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 11:00 ET.
