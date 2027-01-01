# SwarmCNS™ Handbooks & Operational Runbooks

Step-by-step, copy-pasteable operational playbooks for **SwarmCNS™** — the Git-native control plane for AI coding agents and swarms — covering solo workflows, local multi-IDE Metaswarms, distributed team governance, Chief of Staff MCP setups, cloud worker sandboxes, formal verification, crash recovery, and domain factories. Designed for both **builders new to multi-agent Git workflows** and **deeply technical engineers** looking for exact CLI commands and reference specs.

> **Start here:** Browse capabilities by goal in the **[Capabilities Directory](../CAPABILITIES.md)**, deploy to custom clouds/runtimes via the **[Pluggable DeployTarget SPI](../DEPLOY_TARGET_SPI.md)**, or jump straight to **[Quick Start](../../QUICKSTART.md)**. SwarmCNS™ is backed by **132 Lean 4 proof modules**, **30 TLA+ concurrency models**, **35 `$0` Sim-Lab scenarios**, **97 MCP tools** (`core=20`), **3,947 UI keys × 14 locales**, **Plugin SPI `1.5`**, and **19 skills** ([Verification](../VERIFICATION.md)).
>
> Every handbook below follows SwarmCNS's **Standard 5-Part Architecture**: **1. Executive Summary** → **2. Real-World Use Cases** → **3. Concrete High-Level Worked Example** → **4. Step-by-Step Setup & Implementation Guide** → **5. Full Technical Specification & Reference Details** (100% technical depth preserved).

## Table of Contents

1. [7 Copy-Ready Quick-Start Runbooks](#7-copy-ready-quick-start-runbooks)
2. [All 62 Handbooks by Domain](#all-62-handbooks-by-domain)
3. [Quick Reference Map](#quick-reference-map)

---

## 7 Copy-Ready Quick-Start Runbooks

Each runbook below gives you a minimal, Thin-Repo-first (`cns ...`) end-to-end command sequence for a common SwarmCNS workflow. Read the linked handbook underneath each block for architectural background, options tables, and edge cases. *(Need air-gapped vendored mode? See [Installation](../INSTALLATION.md) for `cns init --vendor`.)*

### 1. Solo Coding (Single Repo, Zero Overhead)

Start here when working alone with one AI coding agent on one repository. SwarmCNS initializes a minimal Thin-Repo footprint (plus an optional 4-card starter epic), enforces atomic card claims and file ownership, and serves a local loopback Dashboard.

```sh
# 1. Install SwarmCNS once and initialize your repository with the starter epic
pip install swarmcns
cns init --repo . --with-starter

# 2. Check ready work, recall related history, and claim a card with declared file ownership
cns ready --epic specs/EPIC_000_CNS
cns recall "auth" --limit 8
cns claim S1-01 --agent solo-dev --epic specs/EPIC_000_CNS --owns-paths src/app.py

# 3. Verify PR Proof Gate, release after tests pass, checkpoint state, and open the local Dashboard
cns check-pr --strict
cns release S1-01 --agent solo-dev --status done --note "Tests green" --epic specs/EPIC_000_CNS
cns checkpoint --epic specs/EPIC_000_CNS
cns ui
```

- **Full guides:** [Thin-Repo & `cns join` Handbook](THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [Adopting an Existing Repo Handbook](ADOPTING_EXISTING_REPO_HANDBOOK.md) · [SwarmCNS Best Practices Handbook](CNS_BEST_PRACTICES_HANDBOOK.md) · [User Guide](../USER_GUIDE.md)

### 2. Local Multi-IDE Swarm & Metaswarm (1 Machine, Zero Invites)

Use this workflow when running multiple chats or coding tools (for example, Antigravity `/swarm` plus Claude Code, Codex, or Cursor) concurrently on one machine. Coordinators claim cards on the primary checkout before spawning parallel worktrees, coordinate via the Cross-Session Board, and hand off overnight waves via Sentinels.

```sh
# 1. Coordinator claims cards BEFORE dispatching worker branches/worktrees
cns claim S1-01 --agent ag-coord --epic specs/EPIC_001_APP --owns-paths src/auth/ --worktree ../wt-s1-01 --branch feat/s1-01
cns claim S1-02 --agent claude-1 --epic specs/EPIC_001_APP --owns-paths src/billing/ --worktree ../wt-s1-02 --branch feat/s1-02

# 2. Coordinate across sessions, release, checkpoint on main, and signal downstream waves
cns board post --from ag-coord --to @claude-1 --kind note --card S1-01 --message "Auth token schema locked"
cns release S1-01 --agent ag-coord --status done --clear-worktree --epic specs/EPIC_001_APP
cns checkpoint --epic specs/EPIC_001_APP
cns sentinel set wave-1 --status READY --ci-green --broadcast
```

- **Dashboard:** Open **Overview** (for the 3-mode Live Visual Progress Map) and **Board & Swarms**, and enable **`🔔 Alerts`** in the header for desktop notifications.
- **Full guides:** [Local Metaswarm Handbook](LOCAL_METASWARM_HANDBOOK.md) · [Worktree & `cns rewind` Handbook](WORKTREE_AND_REWIND_HANDBOOK.md) · [Program Orchestrator Handbook](PROGRAM_ORCHESTRATOR_HANDBOOK.md) · [Agent Terminal Permissions](../AGENT_PERMISSIONS.md)

### 3. Distributed / Community Team Swarm + Embeddable Portal

Use this workflow when collaborating across multiple machines or onboarding external contributors safely. The Team Leader issues 10-minute expiring invites over hidden Git sibling refs, joiners verify and run inside hardened OCI sandboxes via the installed `cns` CLI (or out-of-repo `~/.cns/bin/cns`), and maintainers publish a zero-PII static portal.

```sh
# Leader: issue a 10-minute invite and push hidden control refs
cns team invite --github bob-dev --role member --handle bob
cns board sync --push-only

# Joiner: verify strictly first, then join & run inside a hardened OCI sandbox
cns verify-repo --strict --repo target-repo
cns board sync --pull-only --repo target-repo
cns team join "cns-invite://v1/..." --ssh-pub ~/.ssh/id_ed25519.pub --repo target-repo
cns sandbox run --repo target-repo -- python3 -m pytest -q

# Maintainer: export zero-PII static portal + <cns-progress-map> embed bundle
cns site export-public --out ./public-site --with-embed --json
```

- **Full guides:** [Multi-User Metaswarm Admin Handbook](MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [Cloud Workers & Sandbox Handbook](CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [Community Swarm Portal Handbook](COMMUNITY_SWARM_PORTAL_HANDBOOK.md)

### 4. Lean 4 Proof Swarm (`--purpose lean`)

Coordinate 5–100+ parallel agents proving Lean 4 theorems against locked definitions and statement files. SwarmCNS decomposes subgoals into a disjoint leaf DAG, prunes dead branches, and audits `#print axioms` and anti-vacuity before checkpointing.

```sh
# 1. Enable the Lean purpose preset (activates the lean module) and verify repository integrity
cns init --repo . --purpose lean
cns verify-repo --strict

# 2. Sync theorem goals, inspect ready leaves, prune dead branches, and run strict Lean audit
cns lean sync --epic specs/EPIC_001_LEN --goals MainTheorem
cns ready --epic specs/EPIC_001_LEN
cns lean prune --epic specs/EPIC_001_LEN --goals MainTheorem
cns lean audit --epic specs/EPIC_001_LEN --goals MainTheorem --lake --strict
cns checkpoint --epic specs/EPIC_001_LEN
```

- **Full guide:** [Large-Scale Lean 4 Proof Swarms Handbook](LEAN_PROOF_SWARMS_HANDBOOK.md)

### 5. Generalized AutoResearch / Eval Ratchet (`--purpose research`)

Run autonomous Karpathy-style optimization loops across ML training, Lean `sorry` burn-down, or symbolic benchmarks. SwarmCNS instantiates a multi-card loop blueprint, evaluates waves under a mechanical oracle with `greedy` or `beam` frontiers, restores discarded edits automatically, and logs an append-only leaderboard.

```sh
# 1. Enable the research purpose preset (theory + experiments modules) and apply the blueprint
cns init --repo . --purpose research
cns blueprint apply autoresearch --epic specs/EPIC_001_EXP --var metric_name=val_loss --var metric_direction=min

# 2. Evaluate a wave with beam width 3 (auto-restoring regressions) and inspect the leaderboard
cns exp evaluate --wave 1 --epic specs/EPIC_001_EXP --strategy beam --beam-width 3 --restore-discard
cns exp leaderboard --epic specs/EPIC_001_EXP --json
```

- **Full guide:** [Experiments & AutoResearch Handbook](EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)

### 6. Metaswarm Master Orchestrator / Chief of Staff

Connect an executive assistant (such as OpenClaw, Claude Desktop, Antigravity, Cursor, or VS Code) over SwarmCNS's native MCP server (`97` tools across `8` profiles), and run the outer-loop Master Orchestrator to supervise multi-worktree teams. Personal safety ceilings always monotonically cap repository configs, and Root Human Escapes stay strictly blocked from agents.

```sh
# 1. Print Chief of Staff MCP config (readonly | owner_readonly | inbox_only | primitives | cloud_worker | core | cos | full)
cns mcp config --repo /path/to/repo --profile cos --client claude

# 2. Inspect monotonic Master -> Parent -> Project policy & run outer-loop watchdog / QA
cns orchestrator policy --json
cns orchestrator tick --json
cns orchestrator adjudicate --json
cns orchestrator skeptic --json
```

- **Full guides:** [Chief of Staff MCP Handbook](CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [Metaswarm Master Orchestrator Handbook](METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) · [Terminal Control Room & FinOps Handbook](TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md)

### 7. Demo + Collision Lab (5-Minute Verification)

Explore SwarmCNS visually before adopting it on a live repo, or stress-test parallel coordination mechanics locally. Launch the bundled 16-epic Demo Project Dashboard or spin up a disposable Collision Lab to run real multi-process claim races, the 50-epic scale benchmark, and the `35`-scenario `$0` Sim-Lab suite.

```sh
# Launch the 16-epic, 152-card, 4-stream Demo Dashboard (loopback 127.0.0.1:8766)
cns site serve --repo examples/showcase-demo --port 8766

# Spin up a disposable Collision Lab & run multi-process claim races + 50-epic scale benchmark
python3 examples/collision-lab/create_lab.py --output /tmp/cns-collision-lab
python3 /tmp/cns-collision-lab/scripts/stress_race.py
python3 examples/collision-lab/metaswarm_sim.py --coordinators 6 --rounds 30 --json
python3 examples/collision-lab/metaswarm_sim.py --scale-bench --json

# Run all 35 $0 Digital-Twin Sim-Lab scenarios offline
cns sim-lab --json
```

- **Full guide:** [Demo Project & Collision Lab Handbook](DEMO_AND_COLLISION_LAB_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## All 62 Handbooks by Domain

Grouped into **9 evergreen domains** matching the **[Capabilities Directory](../CAPABILITIES.md)**. No chronological release waves — jump straight to the capability you need.

### 1. Getting Started & Daily Context

1. **[Thin-Repo Default, Auto `refs/cns/*` Sync & Consent-First `cns join` Handbook](THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)** — Initialize repos with a clean `<80`-line declarative footprint (zero vendored Python, Apache-2.0 / user-owned, full capability parity across all 8 modules), automatically coordinate locks and fenced messages over hidden `refs/cns/*` refs with cross-card `owns_paths` collision refusal and fork read-only fallback, join safely with zero-diff `cns join`, guard version skew via `min_cns_version`, and keep `--vendor` available for air-gapped environments.
2. **[Adopting an Existing Repo Handbook](ADOPTING_EXISTING_REPO_HANDBOOK.md)** — Onboard an active codebase with existing PRDs, RFCs, ADRs, and roadmaps into SwarmCNS without renaming files, plus posture-aware `.gitignore` privacy (`repo_posture`, `cns audit-public`) and safe framework upgrades.
3. **[SwarmCNS Best Practices Handbook](CNS_BEST_PRACTICES_HANDBOOK.md)** — Scope epics and specs cleanly, run Adversarial Crucible rounds, execute cross-model audits, Zero-Mock Stranger E2E verification, fast-path `cns new --private --auto-id` / `--batch-json` carding, and human review gates, and hand off phases cleanly.
4. **[Human `/recap`, Anti-YOLO Decision Briefs & Cross-Session Finder Handbook](HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)** — Reload context in `<15s` with strict `<= 20`-line 5-section `/recap` (`cns recap`, `cns_recap` MCP, `#recapDrawer`), review high-stakes decisions with deterministic Anti-YOLO blast-radius flags and custom 3rd-option replies, jump across Active Workstreams, search past chats in `<50ms` via privacy-partitioned FTS5 (`cns find-session`, `cns recall --sessions`), and try SwarmCNS in 60 seconds with zero risk.
5. **[Power Workflows Handbook](POWER_WORKFLOWS_HANDBOOK.md)** — End-to-end recipes combining fast `cns init`, parallel worktrees & Antigravity `/fork`, `cns rewind` Negative Memory, 5-line `Verified by SwarmCNS` GitHub PR gates, `cns top` + FinOps Leaderboard, and zero-CDN `cns replay` build movies. *(Includes a quick pointer banner to the newer focused guides above.)*

### 2. Multi-Agent Swarms, Worktrees & Team Sync

6. **[Local Metaswarm Handbook](LOCAL_METASWARM_HANDBOOK.md)** — Run multiple chats and AI coding tools (Antigravity, Claude Code, Codex, Cursor) concurrently on one device with zero invites, file-scope locks, worktrees, Conversation Forking Safety, Transcript Retry-Loop Stall Detection, and Sentinel chaining.
7. **[Native Git Worktrees, IDE Interop & `cns rewind` Handbook](WORKTREE_AND_REWIND_HANDBOOK.md)** — Run `claim --worktree` and `cns worktree`, auto-discover Antigravity/Claude Code/Cursor/Devin worktrees, route `_cns/` cleanly via `--git-common-dir`, run squash-merge release gates and safe `worktree gc`, roll back failed attempts with `cns rewind` Negative Memory, and enable opt-in signed commits.
8. **[Worktree Race Mode, Merge Safety & Herdr Ecosystem Handbook](WORKTREE_RACE_AND_HERDR_HANDBOOK.md)** — Run best-of-N parallel candidate worktrees from an immutable `fork_sha` with disjoint localhost port allocation, OS read-only verifier mode, pre-discard `refs/cns-backups/*` safety snapshots, deterministic ranking and atomic CAS landing, `outside_conflict` merge-resolution auditing (`git merge-tree --write-tree`), thin `Apache-2.0` Herdr plugin actions, and `PRIV-06`-safe `herdr-dagr` JSON exports.
9. **[Multi-User Metaswarm Admin Handbook](MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)** — Sync your own second device via hidden Git sibling refs, administer teams (invites, joins, kicks), moderate peer traffic, enforce Pause/Resume, and recover stalled claims.
10. **[Community Swarm Portal Handbook](COMMUNITY_SWARM_PORTAL_HANDBOOK.md)** — Accept outside contributors with SSH proof-of-possession, export allowlist-only zero-PII public progress JSON, and embed zero-CDN widgets (`cns-widget.js` and `embed.html`).
11. **[Program Orchestrator Handbook](PROGRAM_ORCHESTRATOR_HANDBOOK.md)** — Run an optional interactive `--role program-lead` supervisory session across `>= 2` concurrent or Sentinel-chained swarms with strict non-collision, `--to-epic` steering, zero-token `board watch --wake-on-message`, and bidirectional Chat <-> Dashboard mirroring.
12. **[Metaswarm Master Orchestrator Handbook](METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md)** — Configure the tool-agnostic outer-loop control plane, monotonic policy ceilings, recursive escalation trees terminating at the Root Human, worktree conflict adjudication, and Skeptic QA (including opt-in Cross-Model `Writer != Auditor` verification).
13. **[Multi-Repo Self-Organization, Modular Rules, Hooks & Unified Attention Handbook](SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)** — Coordinate multi-repo fleets with 4-mode zero-overhead self-organization (`~/.cns/portfolio.yaml`, `SharedRuntimeLock`, disjoint fleet coordinators, `cns ambient route-check`), universal `cns session title` across 13 IDE/CLI clients, upgrade-safe `.cns/rules/*.md` and declarative `cns/cns_hooks.yaml`, and the Unified Owner Attention Hub (`cns attention`, `cns_attention_summary`, Attention Drawer) paired with instant searchable Settings and 4-segment `[[CNS_NAV:...]]` deep-links.

### 3. Shared Memory, Knowledge & Problem Discovery

14. **[Git-Native Knowledge Factory Handbook](KNOWLEDGE_FACTORY_HANDBOOK.md)** — Turn scattered team know-how into Git-versioned `KFL`/`DEC` knowledge cards (*Skills*, *Domain Knowledge*, *Data Access*) linked to the code and decisions they govern, with non-destructive doc-rot review reminders (`valid_until`/`ttl_days` — SwarmCNS never deletes knowledge), `governs` / `impact()` checks, `O(N)` GraphRAG `cns recall`, and cycle/privacy-checked Cross-Repo Dependency Links (`cns_cross_repo.py`).
15. **[Knowledge Base & Non-Code Collaboration Handbook](KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)** — Run SwarmCNS on zero-code repositories for Deferred Ideas promotion, reading lists, watchlists, Knowledge Graph exploration, and Rolling Phased Chat.
16. **[Hybrid Recall, `wake_on:` Triggers, Role-Stack Bake-Offs & Sim-Lab Handbook](RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)** — Search past shipped work & standing decisions with dual-table FTS5 `cns recall`, wire read-only `wake_on:` triggers, benchmark role stacks with `cns bakeoff` (`1200x630` SVG Scorecards), enforce Holdout Scenarios & Typed Personas (`can_edit_code: false`), collaborate in live `#epic` Factory Rooms, run `cns top --portfolio` + OTLP/OpenCode/Devin FinOps, and verify workflows with all `35` `$0` `cns sim-lab` scenarios.
17. **[Breakthrough Discovery & Roadblock-Breaking Handbook](BREAKTHROUGH_DISCOVERY_HANDBOOK.md)** — Break stalled engineering roadblocks, gnarly Heisenbugs, Lean 4 proof walls, and open research questions using 8 complementary strategies (First-Principles Discovery Cycle, Blind Parallel Divergent Generation, Inversion/TRIZ, Morphological Matrix & Cross-Domain Transfer, Anomaly-First Counterexamples, Scientific Differential Debugging, Genuine Innovation/Novelty via deeper unification & higher abstraction, and Hybrid Multi-Round Dialectical Panels with live human participant seats), with automatic `$0` stuck-card/rewind recommendations (`cns methodology recommend`).
18. **[Rigorous Design Methodology (`/cns-design`) Handbook](RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md)** — Run `/cns-design` (anti-bloat `<30 LOC` triage, 4-mode classification, optional host design skills, `>=2` role-matched cold critics, live Visual QA, and `rigorous-design-loop` / `system-redesign-audit` blueprints).

### 4. Orchestration, Autonomy & Governance

19. **[Composable Workflows, Named Teams, Specialist Personas & Hybrid Panels Handbook](WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)** — Opt into four progressive orchestration layers without adding overhead to SwarmCNS's lightweight core: `13` read-only/doc-scoped specialist personas (`is_safe_non_code_path()` containment, `product-onramp`, bounded `docs/REPO_MAP.md`), `5` named agent teams with first-class `human` / `human:<handle>` seats (`awaiting: human` Autopilot shield), Hybrid Dialectical Panels (`6` archetypes, `8` `panel_format` modes, `3` seat sources including live human Moderator/Member turns, `/cns-panel`), and pure-YAML composable workflows (`include_workflow:`, `max_depth <= 6`, `<= 40` cards, `research-to-spec` / `full-sdlc-delivery` / `iterative-refinement-loop` / `design-to-delivery`, `cns loop evaluate`, `cns methodology recommend`, `/cns-flow`).
20. **[Templates, Blueprints & UI Highlight Decks Handbook](TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)** — Instantiate `28` pure-YAML card templates (including `breakthrough-spike` and `dialectical-panel`), `9` governance mandate templates, `19` atomic nested-loop blueprints (including `product-onramp`, `breakthrough-discovery`, `dialectical-panel`, `evaluator-optimizer`, Knowledge Curator Loop, Hot-Path Speedup, Rigorous Design, Eval Regression Gate, Expand-Contract Migrations, SRE Ops/Postmortem, and Hygiene/Docs Sweep), `4` composable & bounded-recursive starter workflows, `5` named agent teams, `13` optional specialist personas, and optional zero-CDN UI Highlight Decks.
21. **[Autonomous Project Lifecycle Handbook](AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)** — Run opt-in Constitutional Autopilot v2 (self-healing multi-wave runs, 4-phase journal, guarded Draft Auto-PR), 3-Choice Policy Studio (`cns/mandates.yaml`, `9` mandate templates, `8` dials, Shadow mode, `50`-epoch ring, TTL steering), Default SwarmCNS AI Constitution (`Layer 0.5`, Articles I–V), Causal Decision Rollback (`DEC-*`, Human-Commit Guard, diamond preservation), `L0..L4` self-improvement envelope, closed-loop authority (`cns_control_loops.py`), policy-sandboxed methodologies (`cns_methodologies.py`), `wait-human`/`resume-human`, and reversible `archive`/`trash`/`restore` (Non-Autopilot Zero-Tax default).
22. **[Autopilot Safety Kernel, Reactive Reflexes, Admitted Skills & ACP Handbook](AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)** — Configure Layer-1 monotonic capability profiles (`basic`/`engineer`), Green/Amber/Orange/Red budget pacing, symmetric Positive+Negative `ResultsLedger`, out-of-process stdio JSON-RPC SPI plugins, `$0` reactive reflexes (`cns reflex`), SHA-256-pinned admitted skills (`cns skills`), native ACP (`cns acp serve`), opt-in `modules/autopilot/` (`cns dispatch`), and the `<= 5s` Global Kill-Switch (`cns kill-switch`).
23. **[Adaptive Orchestration, Metacognition & Cloud Pod Resilience Handbook](ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md)** — Model-agnostic declarative `effort` and `65536` output headroom floor, minimal 7-tool `primitives` MCP profile, 1-command `cns mcp setup`, bloat linters and `cns ship-check`, safe multi-mount `cns epic split`, zero-config Tier `0 <-> 1 <-> 2` runtime scaling, hybrid `depth 2..12` `cortex_subtasks` and Split-Before-Surge, cloud pod checkpointing/`pod_epoch` zombie fencing/`cns pod recover`, encrypted off-host S3/R2 `cns replica` sync, Zero-Back-Edge `cns cortex query`, pre-bisect `STALE_CONTRACT` eviction, AND-OR epistemic percolation with `SUSPECT_HOLD`, closed-loop priority `S(c)`, empirical `C0..C2` ceremony calibration, anti-gaming Thompson bandits, Impossibility & Goal-Reframing Dossiers, parallel Lean 4 antichain verification, and `$0.00` `cns sim-lab --suite adaptive` / `cns sim-scale --adaptive --chaos`.
24. **[Micro-Swarms, Communication Topologies & Replica Cache Affinity Handbook](MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)** — Opt-in high-concurrency small-model micro-swarm bursts (`triage`, `screen`, `rubric_judge`, `ensemble`, `red_team`, `duel_par`) with `$0` dry-run default, unconditional `<untrusted_micro_swarm>` quarantine, and `PRIV-06` remote clamping; declarative YAML communication topologies (`peer_to_peer_groups` chord bridges, `hierarchical`, `debate`, `relay`) with host-bound sender identity and hard send/char/model budgets; and deterministic KV prefix-cache affinity routing (`cns models pool`) across self-hosted `vLLM`/`SGLang`/`llama.cpp` replicas with DNS-rebinding IP pinning and local-only private-LAN opt-in.
25. **[Calibrated Decisions SPI & Monotonic Semantic Sweeps Handbook](CALIBRATED_DECISIONS_SPI_HANDBOOK.md)** — Separate deterministic governance from optional zero-output-token semantic classification (`cns_decisions.py`, Plugin SPI `1.5` `register_decision_providers` / `route_recap_action`), run shadow-first `$0` offline sweeps across backlog overlap, follow-on dedup, recall drift, plan review, and quarantined intake with `PRIV-06` clamping and zero mutation authority.
26. **[Rules Deep Dive & Conflict Linter Handbook](RULES_AND_CONFLICT_LINTER_HANDBOOK.md)** — Master the 4-Layer Precedence System, protect multi-user Metaswarms against conflicting personal rules, coexist with external agentic memory, and run the heuristic conflict linter (`cns check-rules`).

### 5. Verification, Trust, Security & Privacy

27. **[PR Proof Packets & Trust Handbook](PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)** — Beginner-friendly walkthrough for `Verified by SwarmCNS` PR Proof Packets, `Owned Files SHA-256` integrity, the 1-commit workflow (no false `HEAD` drift), 5-line `@v1` GitHub Action, optional signed commits, safe two-stage `workflow_run` fork-PR comments, and build-time Lean 4 proofs (with zero Lean install required by users).
28. **[Cross-Model Verification & Skeptic Handbook](CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)** — Beginner-friendly guide to mechanical `Writer != Auditor` verification across model families, zero-friction solo defaults vs. 1-line team opt-in and `~/.cns/master_policy.yaml` `locked_true` enforcement, allowlists & pairings, PR Proof Packet integration, and pairing with `/cns-crucible`, `/cns-audit`, `/cns-harden`, and Zero-Mock Stranger E2E verification.
29. **[Blind Review, Action Policy Gate & Credential Gateway Handbook](BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)** — Strip anchoring narrative with `cns review-packet --blind`, run blind cross-vendor `cns verify-roundtrip` checks, gate sensitive actions with default-deny `cns/action_policy.yaml` and single-use `cns approve-action` tokens (CLI + `14`-locale RTL Dashboard), isolate secrets behind the loopback `cns openapi proxy` gateway, and verify volunteer workspace isolation and subscription caps with `cns lane-check` and `~/.cns/volunteer_limits.yaml`.
30. **[Quality Gates, Remote Leases, Fork Mode & Hygiene Handbook](QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)** — Opt into symmetric `plan_gate` & `qa_gate` (globally OFF by default, monotonic per-spec/surface/card escalation, SHA-256-bound QA playbooks, pluggable methodologies, Gherkin AC, human-only `human_review`, exit codes `3/4/5`), read-only network-denied `cns sandbox reviewer`, `approved_base_commit` monotonic PR proofs + SLSA provenance, cross-machine Remote Git CAS Leases (`cns lease`), turnkey `cns gh work-issue` + `cns-fork-coordinator.yml`, `PreToolUse` Card Guard + stream enrichment/`--auto-link`, `$0` `backlog hygiene`, dry-run `bulk`, `$0` `digest`, and `related_repos` + offline-first `deps check`.
31. **[Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md)** — Understand and apply SwarmCNS's 4-layer Verification Pyramid: static AST CI ratchets, stateful chaos fuzzing, **132 zero-`sorry` Lean 4 proof modules** (`1,131` public / `1,335` total theorems), and **30 TLA+ concurrency models** (`65` configs). See live inventory in [Verification](../VERIFICATION.md).

### 6. Visibility, FinOps & Human Supervision

32. **[Mission Lenses, Solution Frontier & View Plugins Handbook](MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)** — Track live problem-solving progress across Lean 4 proof trees, AutoResearch metric climbs, dialectical argument graphs, and custom `.cns-board/frontier/*.jsonl` streams (with `delivery` fallback mode on pure software repos), 4-tier Epistemic Verification Marks (`kernel`, `roundtrip`, `agreement`, `claim`), automatic Gap Ledger promotion, Tier-1 Declarative JSON vs. local-only Tier-2 Sandboxed Iframe View Plugins, and SwarmCNS Hub Live Mission Views (`cns frontier export --format hub-lens`). Also see [Dashboard Tour](../DASHBOARD_TOUR.md) (`3,947` UI keys × `14` locales).
33. **[Terminal Control Room (`cns top`) & Empirical FinOps Handbook](TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md)** — Supervise live fleets in the pure-stdlib `cns top` TUI (`--once --json`, `--status-line`, `[p]`/`[r]`/`[d]`/`[m]`/`[l]`, `--portfolio`), ingest Claude Code / Codex / OpenCode / OTLP telemetry (`cns usage ingest`, `otlp-listen`), record Devin `--acus`, override pricing, and compare models on cost per verified card.
34. **[Optional Per-Task Model Routing, OpenRouter & API Keys Handbook](MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)** — Configure optional per-task LLM profiles (`12` provider presets including `$0` local, Ollama, LM Studio, OpenRouter, OpenAI, Anthropic, Gemini, DeepSeek, xAI, Groq, Mistral, and custom OpenAI-compatible) in `0o600` `.cns-local/models.json` (env-var refs only), ordered fallback chains, anti-escalation cost guards, OpenRouter-aware cross-model verification, hard daily/per-card USD caps with automatic `$0` fallback, and SSRF protection.
35. **[Demo Project & Collision Lab Handbook](DEMO_AND_COLLISION_LAB_HANDBOOK.md)** — Tour the bundled 16-epic Demo Project, test read-only MCP safely, and run the 4-process / 6-coordinator Collision Lab, the `$0` 8-suite Advanced Test Lab (`examples/advanced-test-lab/`), and the verified 20–50 local OS-process chaos scale harness (for 100→10,000+ scaling & `$0.00` `cns sim-scale`, see [Hyperscale Swarms Handbook](HYPERSCALE_SWARMS_HANDBOOK.md)).

### 7. Scale, Storage, Deployment & Extensibility

36. **[Hyperscale Swarms & Self-Hosting Scaling Handbook](HYPERSCALE_SWARMS_HANDBOOK.md)** — Scale progressively from Tier 0 (`git_plain`) to Tier 1 (`git_indexed` 3-DB WAL, Segment Radix Trie leases, `$0` `cns board digest`, Shared Cortex, speculative `cns merge-train`) and Tier 2 open SPIs (`LeaseProviderSPI`, `BoardTransportSPI`, `CortexSyncSPI` with zero artificial agent-count caps), understand Cloudflare Hub scaling, and run `$0.00` 3-tier `cns sim-scale`.
37. **[Storage-Agnostic Substrate SPI Handbook](STORAGE_SUBSTRATE_SPI_HANDBOOK.md)** — Keep zero-overhead plain Git (`git_plain`) by default, or connect mounted external Git repos (`companion_git`), local SQLite (`sqlite_local`), and trusted `swarmcns.plugins` storage backends across every coordination workflow — with strict per-scope visibility isolation across CLI, Dashboard, recall shards, validation, and MCP, plus `cns resolve` freshness verification.
38. **[Cloud Workers & Sandbox Handbook](CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md)** — Run Cognition Devin (`devin-cloud`), OpenHands (`openhands-cloud`), Cursor Cloud, Codex Cloud, GitHub Codespaces, and elastic Docker/GPU worker nodes inside hardened OCI sandboxes with kernel CFS throttling and SETI@home quotas.
39. **[Background Services & Auto-Start Handbook](BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md)** — Opt-in cross-platform non-root background services (`cns service render|install|status|uninstall`) for macOS `launchd`, Linux `systemd --user`, and Windows Task Scheduler, sleep/wake catch-up matrix, log inspection, and strict `[y/N]` consent in `cns init`.
40. **[Portable Single-Namespace Kubernetes Deployment Handbook](KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)** — Deploy `cns-mcp`, `campaigns-steward`, `enclaves-custodian`, and bundled or TLS-enforced external Postgres into any Kubernetes cluster inside one namespace via the offline `cns deploy` engine, cloud-agnostic Helm chart, read-only secret staging, GHCR workflow, and private-registry mirror script. Also see the **[Pluggable DeployTarget SPI](../DEPLOY_TARGET_SPI.md)** guide to add custom runtimes via `swarmcns.deploy_targets`.
41. **[Plugin SPI & External Extensions Handbook](PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md)** — Author and package out-of-tree `swarmcns.plugins` (`EXTENSION_API_VERSION = "1.5"`) extensions with CLI subcommands, opt-in `cos_write` MCP tools pinned to `server.repo_root`, federated recall shard and transfer hooks, editable installs, and LaunchAgent reload patterns without modifying SwarmCNS core.
42. **[Custom Modules Development Handbook](CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md)** — Author, type, stage, project into snapshots, and SHA-256 package your own optional SwarmCNS modules.

### 8. Integrations, Ecosystem & Operations

43. **[Chief of Staff MCP Handbook](CHIEF_OF_STAFF_MCP_HANDBOOK.md)** — Connect OpenClaw, Claude Desktop/Cowork, Antigravity, Cognition Devin (`--client devin`), Gemini CLI (`--client gemini-cli`), Codex (`--client codex`), OpenCode, Cline, Roo Code, Zed, Goose, Amp (`16` `--client` presets), VS Code/Copilot, Cursor, or custom MCP agents to one or many SwarmCNS repos using least-privilege profiles (`52`/`52`/`2`/`7`/`14`/`20`/`94`/`97` tools across `readonly`/`owner_readonly`/`inbox_only`/`primitives`/`cloud_worker`/`core`/`cos`/`full`, MCP `2025-06-18` `ToolAnnotations` + `structuredContent`, multi-MCP `filesystem`/`git` guardrails), loopback Streamable-HTTP MCP (`cns mcp serve --transport http` with per-token `allowed_scopes`), and `8` privacy-filtered `cns://` resources.
44. **[A2A Protocol Bridge, Multi-Lab Model Composition & Universal Agent Interop Handbook](A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md)** — Expose SwarmCNS over the loopback-first A2A JSON-RPC bridge (`cns a2a serve|card|token`), configure 4-step cross-lab model composition presets (`cns models --compose`, `cns models preset apply`, `cns usage leaderboard --by-step-class`, `14`-locale RTL Dashboard Settings), run opt-in `PRIV-06`-partitioned memory consolidation (`cns recall --consolidate`), and connect 9 external agent frameworks (`examples/integrations/agent-frameworks/`).
45. **[IDE Plugins & GitHub Bridge Handbook](IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md)** — Install the official SwarmCNS Antigravity plugin and Claude Code / Cursor / Codex / OpenCode / Cline / Roo Code / Zed / Goose / Amp bundles (`scripts/install_plugin.py`, including `17` native `/cns*` slash commands with `/cns-autopilot`, `/cns-panel`, `/cns-flow`, `/cns-design`, & `/cns-govern` across `19` skills incl. `/recap`), enforce 5-line `Verified by SwarmCNS` GitHub PR Proof checks (`cns check-pr` / `gh check-pr` + `Merge Confidence`), and sync GitHub Issues & PR summaries (`--with-module github_bridge`).
46. **[SwarmCNS Hub & Swarm Duels Handbook](SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)** — Connect public Thin-Repo swarms to SwarmCNS Hub (`cns hub`), race against baseline Par Bots in Swarm Duels, join external repositories safely inside `--sandbox`, wire the `Apache-2.0` fork-safe two-stage OIDC CI reporter (`actions/cns-hub-report/`), embed the compact `<cns-progress-map mode="micro">` bar, and understand four-axis Cred and non-custodial bounties.
47. **[Selective Tracker & CRM Bridge Handbook](TRACKER_AND_CRM_BRIDGE_HANDBOOK.md)** — Sync filtered working sets from Jira (including ADF), Linear, Trello, Notion, Salesforce/HubSpot CRM, Generic JSON, and zero-network `sentry`/`datadog`/`ci-log` observability exports via `cns sync` (`--with-module trackers`) with `--limit 25`/`100` caps, `<= 4 KB` thin cards, `<untrusted_external>` fencing, secret scrubbing, fail-closed PII blocking, and SHA-256 verification receipts.
48. **[Webhooks & Automation Bridges Handbook](WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md)** — Connect SwarmCNS to Zapier, IFTTT, n8n, Make, Slack, Discord, PagerDuty, Linear, Jira, and Two-Way Mobile Approval Relays via local-only SSRF-hardened signed webhooks (`cns notify`) and zero-port GitHub `repository_dispatch` intake.
49. **[Inbox Triage, Push-on-Intake & Dual Email Bridge Handbook](INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)** — Route emails (`<mailbox>+cns-inbox[-<repo>]@<domain>` + Cloudflare Email Worker), Workspace Gemini flows, and blind write-only `inbox_only` MCP bots into quarantined Stream #1 `Inbox` (`INB-*`) with metadata-only Push-on-Intake `.cns-board/` notices, `$0` 60s `--watch-inbox` fallback polling, and the **Inbox-to-Stream Promotion Enrichment Rule**.
50. **[Upstream Drift Radar & Graduated Auto-Maintenance Handbook](UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)** — Opt into zero-noise `$0` monitoring (`cns upstream init|check|ack|status|sweep`, read-only MCP `cns_upstream_status`) for external CLIs, MCP/ACP/OpenAPI protocols, and zero-dep SDK adapters (complementing Dependabot/Renovate) with hard consuming-repo core-boundary protection, deduplicated `#1 Inbox` carding, graduated remediation (`report_only` / `approve_pr` / `autopilot_patch`), a `$0` sidecar, weekly isolated Live-SDK Canary CI (`upstream-canary.yml`), and `14`-locale Dashboard Settings & Overview Radar controls.
51. **[Releases & Postmortems Handbook](RELEASES_AND_POSTMORTEMS_HANDBOOK.md)** — Use `--with-module releases` for customizable release playbooks (`rel init-playbook`), `HEAD`-pinned formal QA (`rel gate-check`), release train cards, auto-changelogs, and blameless postmortems. See also **[SwarmCNS Release Playbook (Gates 0–6)](../RELEASE_PLAYBOOK.md)**.
52. **[SRE & Incident Operations Handbook](SRE_AND_INCIDENT_OPS_HANDBOOK.md)** — Run strictly read-only multi-plane SRE health rounds (`sre-ops-round`), quarantine net-new anomalies into `INC-*`/`BUG-*` cards, and close blameless postmortem loops (`incident-postmortem-loop`).
53. **[Incident & Recovery Runbook](INCIDENT_AND_RECOVERY_RUNBOOK.md)** — Fast symptom-to-fix playbook for crashed agents or sleeping laptops (`reclaim`), queue precedence, tampered repos, sandbox gates, quota limits, emergency Pause/Resume, and stale evidence.
54. **[Hot-Path Profiling & Language-Agnostic Speedup Handbook](HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md)** — Run measure-first Tier 0/1/2 optimization loops using `cns init` multi-language profiler hints (`cProfile`, `cargo-flamegraph`, `pprof`, `--cpu-prof`, `perf`) and quantitative `perf-rust-jit-eval` native criteria.
55. **[Community & Support Control Plane Handbook](COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md)** — Operate the Two-Tier Community & Support Control Plane (Public GitHub Front Door via `github_bridge` + Private `support@swarmcns.ai` Back Office via `support_public_quarantined`), `PRIV-05` privacy guards, Ship-to-Notify zero-PII `promoted_from` linkage, `$0` recall draft replies, physical rate fuses, Owner Email-to-CoS, macOS `launchd` watchers (`service install-launchd`), and hardened loopback HTTP MCP (`owner_readonly`).
56. **[CRM & Business Operations Handbook](CRM_OUTREACH_AND_OPS_HANDBOOK.md)** — Run CRM pipelines, partner/investor outreach, watchlists, and non-engineering business operations (`--with-module ops`) using custom streams, `"card it"` workflows, `private_team` (`repo_private`) vs. gitignored `local_private` streams, `PRIV-06` one-way splits, and hard PII-commit guards (distinct from [SRE & Incident Operations](SRE_AND_INCIDENT_OPS_HANDBOOK.md)).
57. **[Autonomous Bot Fleet & Company Ops Handbook](AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md)** — Run a company or multi-bot autonomous fleet (Grok Bot, OpenClaw, Claude Cowork/Code, Codex, Dot, Duet) across code and non-code departments on a `private_team` Git-backed SwarmCNS repo with `repo_private` + `local_private` layering, `cns audit-public`, external DB/SaaS integration patterns, and lightweight CI.
58. **[External Bots & Automated Streams Handbook](EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md)** — Connect external AI assistants and bots (Grok, Dot, Duet, OpenClaw, Slack/Discord bots, custom scripts) to SwarmCNS via `inbox_only` / `owner_readonly` / `core` MCP and multi-stream routing (`cns_routing.yaml`) to monitor X/social posts, bookmarks, email, support, sales/CRM inbounds, and industry intel—and close their own replied items cleanly with `cns_intake_resolve` / `cns intake resolve`.

### 9. Scientific Research, AutoResearch & Lean 4 Proof Swarms

59. **[Research & Theory Handbook](RESEARCH_AND_THEORY_HANDBOOK.md)** — Use `--with-module theory` to track hypotheses, typed reasoning relations, `undermined` or `stale_premise` review signals, and SHA-256 bound proofs and simulations.
60. **[OpenResearch & Scientific Swarms Handbook](OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md)** — Pair `alphaXiv/OpenResearch` (`orx`) and arXiv/Zenodo literature pipelines with SwarmCNS via MCP (`cos`/`readonly`), `cns snapshot` pinning for automated stale-claim detection, and `experiments`/`lean`/`theory` modules.
61. **[Experiments & AutoResearch Handbook](EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)** — Use `--with-module experiments` for Karpathy-style mechanical-oracle AutoResearch ratchets across ML, Lean, math, and physics with `greedy` and top-$k$ `beam` frontiers.
62. **[Large-Scale Lean 4 Proof Swarms Handbook](LEAN_PROOF_SWARMS_HANDBOOK.md)** — Use `--with-module lean` for 5–100+ agent Lean 4 formalization campaigns with frozen interface files, disjoint leaf DAGs, `#print axioms` auditing, dead-branch pruning, and Lakefile RCE scanning.

[↑ Back to Top](#table-of-contents)

---

## Quick Reference Map

| If you want to... | Start here |
| :--- | :--- |
| Browse every capability by goal in plain English | [CAPABILITIES.md](../CAPABILITIES.md) |
| Initialize a Thin Repo (`<80` lines, zero vendored Python), auto-sync `refs/cns/*` locks, or run zero-diff `cns join` | [THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md](THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) |
| Migrate an existing codebase into SwarmCNS without breaking docs | [ADOPTING_EXISTING_REPO_HANDBOOK.md](ADOPTING_EXISTING_REPO_HANDBOOK.md) |
| Run Crucibles, human review gates, and end-to-end delivery waves | [CNS_BEST_PRACTICES_HANDBOOK.md](CNS_BEST_PRACTICES_HANDBOOK.md) |
| Reload context in `<15s` with `/recap`, review Anti-YOLO decision briefs, or search past chats | [HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md](HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md) |
| Follow end-to-end recipes (`cns init`, worktrees, `cns rewind`, PR proof, `cns top`, build replays) | [POWER_WORKFLOWS_HANDBOOK.md](POWER_WORKFLOWS_HANDBOOK.md) |
| Run multiple parallel agent chats (e.g., Antigravity `/swarm` + Claude Code / Codex / Cursor) on one laptop | [LOCAL_METASWARM_HANDBOOK.md](LOCAL_METASWARM_HANDBOOK.md) |
| Run native linked Git worktrees across IDEs or roll back failed attempts with `cns rewind` | [WORKTREE_AND_REWIND_HANDBOOK.md](WORKTREE_AND_REWIND_HANDBOOK.md) |
| Run best-of-N Worktree Races, audit `outside_conflict` merges, export `herdr-dagr` JSON, or use the Herdr plugin | [WORKTREE_RACE_AND_HERDR_HANDBOOK.md](WORKTREE_RACE_AND_HERDR_HANDBOOK.md) |
| Sync two of your own devices or onboard teammates securely | [MULTI_USER_METASWARM_ADMIN_HANDBOOK.md](MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) |
| Accept community swarm applications or embed a public live progress map | [COMMUNITY_SWARM_PORTAL_HANDBOOK.md](COMMUNITY_SWARM_PORTAL_HANDBOOK.md) |
| Supervise 2+ concurrent or Sentinel-chained swarms interactively (`--role program-lead`) | [PROGRAM_ORCHESTRATOR_HANDBOOK.md](PROGRAM_ORCHESTRATOR_HANDBOOK.md) |
| Run a Master Orchestrator watchdog, policy engine, or recursive swarm tree | [METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md](METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) |
| Coordinate multiple repos without collisions, set live session titles, keep `.cns/rules/*.md` across upgrades, bind `cns_hooks.yaml`, or triage Unified Owner Attention | [SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md](SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) |
| Build a Git-native Knowledge Factory (`KFL`/`DEC`), `O(N)` GraphRAG `cns recall`, or Cross-Repo Dependency Links | [KNOWLEDGE_FACTORY_HANDBOOK.md](KNOWLEDGE_FACTORY_HANDBOOK.md) |
| Maintain a Git-native knowledge base, notes, or Deferred Ideas library | [KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md](KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md) |
| Run `cns recall`, `wake_on:` triggers, `cns bakeoff` scorecards, Holdouts, Typed Personas, `#epic` Rooms, or `$0` `sim-lab` | [RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md](RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| Break hard roadblocks, stalled rewinds, or invent genuinely new designs (`breakthrough-discovery`, `breakthrough-spike`) | [BREAKTHROUGH_DISCOVERY_HANDBOOK.md](BREAKTHROUGH_DISCOVERY_HANDBOOK.md) |
| Run `/cns-design` multi-critic reviews for UI, workflow, API, or redesign tasks | [RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md](RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md) |
| Opt into `13` specialist personas, `5` named teams with human seats, Hybrid Dialectical Panels (`/cns-panel`), or composable workflows (`/cns-flow`) | [WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md](WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) |
| Instantiate card templates, nested-loop blueprints, or UI Highlight Decks | [TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md](TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md) |
| Configure Autopilot v2, Policy Studio, Layer `0.5` AI Constitution, Causal Decision Rollback, `wait-human`, or reversible archive/trash | [AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md](AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) |
| Run opt-in `cns dispatch`, budget pacing, `<= 5s` kill-switch, `$0` reflexes, `cns skills`, or `cns acp serve` | [AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md](AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md) |
| Configure adaptive orchestration, declarative `effort`, 7-tool `primitives` MCP, `cns mcp setup`, `cns epic split`, pod failover, encrypted `cns replica` sync, or epistemic percolation | [ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md](ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) |
| Run opt-in micro-swarm bursts, enforce declarative per-role communication topologies, or route sticky KV prefix-cache affinity across self-hosted LLM replicas | [MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md](MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) |
| Run shadow-first, zero-output-token calibrated semantic sweeps alongside deterministic hard gates (Plugin SPI `1.5`) | [CALIBRATED_DECISIONS_SPI_HANDBOOK.md](CALIBRATED_DECISIONS_SPI_HANDBOOK.md) |
| Audit repo or personal rules for SwarmCNS conflicts (`cns check-rules`) | [RULES_AND_CONFLICT_LINTER_HANDBOOK.md](RULES_AND_CONFLICT_LINTER_HANDBOOK.md) |
| Set up `Verified by SwarmCNS` PR Proof Packets, `Owned Files SHA-256`, signed commits, or safe fork-PR CI | [PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md](PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) |
| Enforce `Writer != Auditor` cross-model verification, pairings, or `~/.cns/master_policy.yaml` locks | [CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md](CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md) |
| Run blind reviews, cross-vendor round-trips, default-deny action approvals, loopback credential isolation, or volunteer lane checks | [BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md](BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) |
| Opt into `plan_gate`/`qa_gate`, `sandbox reviewer`, Remote CAS Leases, Fork Mode (`gh work-issue`), `$0` `backlog hygiene`/`digest`, `bulk`, or `deps check` | [QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md](QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md) |
| Add TLA+ (`30` models), Lean 4 (`132` modules), fuzzing, and AST ratchets to your epics | [FORMAL_VERIFICATION_HANDBOOK.md](FORMAL_VERIFICATION_HANDBOOK.md) |
| Visualize Lean proof trees, AutoResearch metric climbs, dialectical reasoning graphs, custom frontier streams, or Tier-1/Tier-2 View Plugins | [MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md](MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md) |
| Supervise fleets from `cns top` or compare model cost per verified card & rework waste | [TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md](TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) |
| Route optional per-task LLM calls (OpenRouter, Ollama, Anthropic, OpenAI, Gemini) with fallback chains & USD caps | [MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md](MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md) |
| Tour the 16-epic Demo Project, run the Advanced Test Lab, or stress-test verified 20–50 local OS-process scale & collision harnesses | [DEMO_AND_COLLISION_LAB_HANDBOOK.md](DEMO_AND_COLLISION_LAB_HANDBOOK.md) |
| Scale from 1–20 agents to 1,000+ local agents, build custom backends on open SPIs, self-host SwarmCNS Hub on Cloudflare, or run `$0.00` `cns sim-scale` | [HYPERSCALE_SWARMS_HANDBOOK.md](HYPERSCALE_SWARMS_HANDBOOK.md) |
| Mount companion Git repos, use zero-dependency `sqlite_local`, build `swarmcns.plugins` storage backends, resolve `source_id` stamps, or enforce multi-scope recall/validation isolation | [STORAGE_SUBSTRATE_SPI_HANDBOOK.md](STORAGE_SUBSTRATE_SPI_HANDBOOK.md) |
| Run Cloud Agents (Cognition Devin, Cursor Cloud, Codex Cloud) or elastic Docker/GPU worker nodes | [CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md](CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) |
| Install opt-in background services (`cns service`) on macOS `launchd`, Linux `systemd`, or Windows Task Scheduler | [BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md](BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md) |
| Deploy SwarmCNS into any Kubernetes cluster (single namespace, zero `ClusterRole`, read-only secrets, bundled/external TLS Postgres, ACR/ECR/GAR/Harbor mirror) | [KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md](KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md) |
| Build a custom `DeployTarget` adapter for Docker, Railway, Fly.io, Modal, E2B, or Cloudflare | [DEPLOY_TARGET_SPI.md](../DEPLOY_TARGET_SPI.md) |
| Build out-of-tree `swarmcns.plugins` extensions (SPI `1.5`) with CLI commands, scoped MCP tools, or federated recall hooks | [PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md](PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) |
| Build or package a custom optional SwarmCNS module (`modules/<name>/`) | [CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md](CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) |
| Connect an OpenClaw, Claude Desktop, Cognition Devin, or Antigravity Chief of Staff agent (`97` MCP tools) | [CHIEF_OF_STAFF_MCP_HANDBOOK.md](CHIEF_OF_STAFF_MCP_HANDBOOK.md) |
| Serve SwarmCNS over loopback A2A, compose 4-step multi-lab model presets, consolidate aged memory, or connect 9 agent frameworks | [A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md](A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) |
| Install the official SwarmCNS Antigravity plugin or Claude/Cursor/Codex bundles (`19` skills), or sync GitHub Issues & PRs | [IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md](IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| Publish or join public SwarmCNS Hub swarms, run Swarm Duels, wire fork-safe OIDC CI attestations, or embed `<cns-progress-map mode="micro">` | [SWARMCNS_HUB_AND_DUELS_HANDBOOK.md](SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) |
| Sync filtered working sets from Jira, Linear, Trello, Notion, Salesforce/HubSpot CRM, or custom JSON (`--with-module trackers`) | [TRACKER_AND_CRM_BRIDGE_HANDBOOK.md](TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) |
| Connect Zapier, IFTTT, n8n, Make, Slack, Discord, PagerDuty, Linear, Jira, or a Mobile Approval Relay | [WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md](WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) |
| Triage external drops, wire Gmail/Cloudflare Email Bridge, or connect `inbox_only` / Workspace Gemini bots | [INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md](INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md) |
| Opt into `$0` Upstream Drift Radar (`cns upstream`), graduated Draft PR maintenance, or weekly Live-SDK Canary CI | [UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md](UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md) |
| Manage releases, auto-changelogs, pre-release gates, and postmortems | [RELEASES_AND_POSTMORTEMS_HANDBOOK.md](RELEASES_AND_POSTMORTEMS_HANDBOOK.md) |
| Run read-only multi-plane SRE health rounds, quarantine incidents, and write blameless postmortems | [SRE_AND_INCIDENT_OPS_HANDBOOK.md](SRE_AND_INCIDENT_OPS_HANDBOOK.md) |
| Fix a stalled card, collision error, or security verification failure | [INCIDENT_AND_RECOVERY_RUNBOOK.md](INCIDENT_AND_RECOVERY_RUNBOOK.md) |
| Profile CPU/latency hot paths across Python/Rust/Go/TS/JVM/C++ with `profile-guided-speedup` | [HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md](HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md) |
| Run the Two-Tier GitHub + `support@swarmcns.ai` Support Control Plane, Owner Email-to-CoS, `launchd`, or loopback HTTP MCP (`owner_readonly`) | [COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md](COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md) |
| Track CRM pipelines, partner/investor outreach, and business operations in Git (distinct from DevOps/SRE) | [CRM_OUTREACH_AND_OPS_HANDBOOK.md](CRM_OUTREACH_AND_OPS_HANDBOOK.md) |
| Run a company or multi-bot autonomous fleet (Grok Bot, OpenClaw, Cowork, Dot, Duet) on a private SwarmCNS repo | [AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md](AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) |
| Connect external bots (Grok, Dot, Duet, OpenClaw, social/bookmark/email watchers) to automated coding & non-coding streams (`cns_intake_add`/`cns_intake_resolve`) | [EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md](EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) |
| Run a math, physics, or theoretical research programme | [RESEARCH_AND_THEORY_HANDBOOK.md](RESEARCH_AND_THEORY_HANDBOOK.md) |
| Pair `alphaXiv/OpenResearch` (`orx`) and arXiv/Zenodo literature pipelines with SwarmCNS evidence pinning | [OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md](OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md) |
| Run Karpathy-style AutoResearch mechanical-oracle optimization swarms | [EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md](EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md) |
| Run a 5–100+ agent Lean 4 formalization swarm with soundness auditing | [LEAN_PROOF_SWARMS_HANDBOOK.md](LEAN_PROOF_SWARMS_HANDBOOK.md) |

---

*See also: [README](../../README.md) · [Capabilities Directory](../CAPABILITIES.md) · [DeployTarget SPI](../DEPLOY_TARGET_SPI.md) · [Quick Start](../../QUICKSTART.md) · [CLI Reference](../CLI_REFERENCE.md) · [Dashboard Tour](../DASHBOARD_TOUR.md) · [Installation](../INSTALLATION.md) · [llms.txt](../../llms.txt) · [Release Playbook](../RELEASE_PLAYBOOK.md) · [Platform Architecture Map](../PLATFORM_ARCHITECTURE_MAP.md) · [Comparison Matrix](../COMPARISON_MATRIX.md) · [FAQ](../FAQ.md) · [Vocabulary](../VOCABULARY.md) · [User Guide](../USER_GUIDE.md) · [Architecture](../ARCHITECTURE.md) · [Security Model](../../SECURITY.md) · [Verification](../VERIFICATION.md)*

[↑ Back to Top](#table-of-contents)
