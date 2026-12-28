# Adaptive Orchestration, Metacognition & Cloud Pod Resilience Handbook

A practical, plain-English guide to **SwarmCNS™ `v2.14.0`** adaptive orchestration — covering model-agnostic effort routing, the minimal 7-tool `primitives` MCP profile, 1-command IDE MCP setup, prompt-bloat linters, safe multi-mount epic splitting, zero-config runtime scaling, hybrid subtasks, cloud pod failover, encrypted off-host replicas, Zero-Back-Edge Cortex queries, epistemic falsification percolation, closed-loop priority and ceremony calibration, Thompson bandits, Impossibility Dossiers, parallel Lean 4 verification, and `$0.00` adaptive simulations. Built for both **teams running their first multi-agent repository** and **operators scaling open-ended swarms to 10,000+ agents**.

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Real-World Use Cases](#2-real-world-use-cases)
3. [Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#6-related-documentation)

---

## 1. Executive Summary

Earlier versions of SwarmCNS gave teams reliable building blocks for locking, memory, scaling, and verification, but left many orchestration choices static. Queues ran FIFO, startup context read chronological history instead of path-matched dead ends and skills, prompt scaffolding did not adjust when a model tier stalled, and scaling across machines or surviving preempted cloud VMs still required manual intervention.

**Adaptive Orchestration closes that feedback loop across every scale without adding overhead to small repositories:**

- **Zero-tax Tier-0 default:** Single-user and small serial repositories stay on plain Git files (`git_plain`) with zero databases, zero daemons, and zero extra prompt ceremony.
- **Inner execution engine (adaptive scaling & convergence):** Automatically shifts between storage tiers via a gitignored runtime overlay, prioritizes critical-path bottlenecks, splits oversized epics safely across mounts, tracks deep ephemeral subtasks without bloating Markdown, evicts stale contracts before merge-train bisection, and fences crashed or preempted cloud pods with monotonic epochs.
- **Outer metacognitive loop (open-ended discovery & proving):** Calibrates scaffolding per subtree (`C0` to `C2`) from empirical progress, explores competing strategies with anti-gaming bandits, propagates refutations across branches and pods with epistemic damping, and emits a structured **Impossibility & Goal-Reframing Dossier** instead of spinning forever on unsolvable goals.
- **Model-agnostic & bloat-free tooling:** Replaces hardcoded model-version checks with declarative `effort` and generous output headroom (`65536` default), ships a minimal 7-tool `primitives` MCP profile for frontier coding agents, wires installed IDEs safely in one command, and enforces `RL-12` bloat limits across rules and skills.

All mutating operations stay **dry-run by default**, respect the **`PRIV-06` privacy boundary** (never leaking private data into public scopes), and preserve every Layer-1 human-only safety floor.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Team / Role | Trigger | Practical Outcome |
| :--- | :--- | :--- |
| **Solo builder connecting multiple IDEs** | Installing SwarmCNS across Antigravity, Claude Code, Codex, and Cursor | One `cns mcp setup --apply` command detects installed tools and writes least-privilege MCP configs with `0o600` `.bak` backups. |
| **Frontier model operator** | High-capability agent slowed down by 90+ MCP tools or truncated JSON | Switching to `--profile primitives` exposes 7 core coordination tools, while declarative `effort` and the `65536` output headroom floor prevent silent truncation. |
| **Platform engineer keeping rules lean** | Context window filling up with urgent boilerplate and oversized skills | `cns check-rules --audit-bloat` and `cns skills context-bill --audit-bloat` catch `RL-12` bloat, mirrored drift, and oversized skill bodies before every release via `cns ship-check --strict`. |
| **Growing monorepo team** | One epic grows too large for a single pod or mount | `cns epic split` partitions cards into disjoint single-mount child epics behind a crash-safe journal while the runtime overlay auto-scales smoothly across Tiers 0, 1, and 2. |
| **Cloud GPU / preemptible VM operator** | Spot instance receives `SIGTERM` or loses local disk mid-campaign | `cns pod checkpoint --evict` flushes scoped state to the shared carrier, and `cns pod recover` fences the old `pod_epoch`, reaps orphan leases, and resumes on a survivor pod with zero lost checkpoints. |
| **Security-conscious maintainer** | Needs encrypted off-host disaster recovery backups | `cns replica sync` encrypts portable Git bundles (plus optional filtered local checkpoints) client-side with zero-dep AEAD or `age` before uploading to S3/R2 or local archives. |
| **Formal math / AutoResearch swarm** | Competing proof branches chase a false premise | Epistemic AND-OR percolation absorbs kernel refutations, holds weaker round-trip signals in `SUSPECT_HOLD`, updates anti-gaming Thompson bandits, and pauses with an Impossibility Dossier when viable strategies are exhausted. |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Imagine a research team running a parallel Lean 4 formalization campaign across two cloud worker pods (`pod-1` and `pod-2`) backed by an encrypted R2 bucket:

1. **Setup & minimal MCP surface:** The operator runs `cns mcp setup --ide all --profile primitives --apply` so each frontier coding agent receives only the 7 coordination primitives. Rules stay lean and pass `cns ship-check --strict --audit-bloat`.
2. **Adaptive decomposition & priority routing:** The campaign starts at `C0` (`frontier_primitives`). Rather than generating thousands of Markdown cards, workers decompose lemmas into depth-6 ephemeral `cortex_subtasks`. Ready cards rank by closed-loop priority `S(c)`, and each worker receives a `<= 1200`-token `<untrusted_*>`-fenced startup packet containing path-matched dead ends, verified skills, and observational memory.
3. **False-premise refutation & stall upshift:** When a lemma's premise is refuted by the Lean kernel, the worker publishes a rank-3 falsification via `cns cortex invalidate` / `cns cortex publish`. Dependent branches abort cleanly, unrelated branches keep working, and a competing branch whose contract changed is evicted pre-bisect from the merge train as `STALE_CONTRACT`. Meanwhile, one stubborn subtree stalls for three waves, so the ceremony controller automatically upshifts just that subtree from `C0` to `C1` without burdening healthy subtrees.
4. **Cloud preemption & encrypted backup:** `pod-1` receives a spot-eviction signal and runs `cns pod checkpoint pod-1 --evict` while scheduled `cns replica sync` jobs push encrypted snapshots to R2. The operator runs `cns pod recover pod-1 --to-pod pod-2 --apply`, bumping `pod_epoch` atomically to fence any late zombie writes and resuming work cleanly on `pod-2`.
5. **Goal exhaustion or verified finish:** If every viable approach falls below the bandit threshold across two model families, SwarmCNS writes a structured **Impossibility & Goal-Reframing Dossier** and pauses with a 3-choice owner decision rather than burning budget indefinitely. Otherwise, independent Lean modules verify in parallel across import-DAG antichain levels.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Wire Installed IDEs Safely (`cns mcp setup`)

Preview detected IDE MCP configurations first (dry-run is the default), then apply with automatic `0o600` timestamped backups. Use `--profile primitives` for minimal 7-tool frontier agent setups or `--profile core` for the standard 20-tool workflow.

```sh
# 1. Auto-detect installed IDEs and preview MCP config diffs (no writes)
cns mcp setup --ide all --profile primitives --dry-run

# 2. Apply changes atomically with timestamped 0o600 .bak backups
cns mcp setup --ide all --profile primitives --apply
```

### Step 2: Audit Prompt Bloat & Run the Unified Pre-Ship Gate

Check rules for `RL-12` bloat, check skills for frontmatter and active body budgets, and run the combined release gate before pushing.

```sh
# Audit repository and shipped rules for RL-12 prompt bloat
cns check-rules --audit-bloat --include-shipped --strict

# Audit skill frontmatter, active body bytes (default 8192), and mirror drift
cns skills context-bill --audit-bloat --strict

# Run the unified pre-ship verification gate
cns ship-check --strict --audit-bloat
```

### Step 3: Split an Oversized Epic Safely Across Mounts

Preview the disjoint partition, rewritten dependencies, and lock order first. Apply only once the dry-run passes all 1,024-state gate checks.

```sh
# Dry-run split into 2 balanced single-mount child epics
cns epic split EPIC_001_APP --into 2 --target-mounts pod-1 pod-2 --dry-run

# Execute crash-safe split with journal, tombstones, and config CAS cutover
cns epic split EPIC_001_APP --into 2 --target-mounts pod-1 pod-2 --apply
```

### Step 4: Checkpoint & Recover Preempted or Failed Cloud Pods

Enable scheduled checkpoints (and wire `--evict` into your VM's `SIGTERM` shutdown hook). If a pod freezes, loses disk, or is evicted, recover atomically onto a survivor pod.

```sh
# Stream a scoped checkpoint (add --evict on SIGTERM preemption)
cns pod checkpoint pod-1 --carrier /path/to/carrier.git --scope public

# Preview and execute 4-phase zero-loss failover to a healthy pod
cns pod recover pod-1 --to-pod pod-2 --carrier /path/to/carrier.git --dry-run
cns pod recover pod-1 --to-pod pod-2 --carrier /path/to/carrier.git --apply
```

### Step 5: Configure Encrypted Off-Host Replica Sync (`cns replica`)

Store credentials and passphrases exclusively in environment variables (never in tracked YAML), then preview, sync, and test non-destructive restoration.

```sh
# Check redacted replica configuration and privacy posture readiness
cns replica status --json

# Dry-run an encrypted bundle to a local path or S3/R2 target
cns replica sync --bundle-out ./backup.cnsrep --cipher stdlib-aead --dry-run

# Sync encrypted repo + PRIV-06 filtered local checkpoints to S3/R2
cns replica sync --target s3://my-bucket/cns-backups --endpoint https://account.r2.cloudflarestorage.com --cipher stdlib-aead --include-local-checkpoints

# Verify SHA-256 + MAC and restore non-destructively (never deletes existing files)
cns replica restore --from ./backup.cnsrep --target-dir ./restored-repo --restore-local-checkpoints
```

### Step 6: Query the Shared Cortex & Validate with `$0.00` Simulations

Pull targeted Cortex deltas without subscribing to noisy broadcast streams, and validate adaptive orchestration locally at zero token cost.

```sh
# Zero-Back-Edge pull queries
cns cortex query changed-since --since-seq 0 --scope public --json
cns cortex query who-owns --target symbol:solve_main --scope public --json
cns cortex query cold-scopes --idle-seconds 300 --scope public --json

# Overturn a DEAD_END fact with epistemic rank and receipt parity
cns cortex invalidate DEAD-001 --actor verifier-1 --overturn-rank 3 --reason "Counter-proof verified" --receipt-sha sha256:...

# Run the 6-scenario adaptive Sim-Lab and 10,000-agent adaptive scale simulation ($0.00)
cns sim-lab --suite adaptive --json
cns sim-scale --tier c --adaptive --chaos --json
```

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Model-Agnostic Declarative `effort` & Headroom Floor (`framework/cns_llm_router.py`)

SwarmCNS eliminates hardcoded model-version regexes and small fixed thinking caps in favor of central config and Settings-driven capability traits:

| Parameter / Constant | Default / Allowed Values | Purpose |
| :--- | :--- | :--- |
| `effort` (`EFFORT_LEVELS`) | `low`, `medium`, `high`, `max` (fallback: `medium`) | Declarative reasoning effort mapped cleanly per provider wire format |
| `effort_wire_format` | `none`, `gemini_thinking`, `gemini_thinking_level`, `anthropic_thinking`, `anthropic_adaptive`, `openai_reasoning_effort`, `openrouter_reasoning` | Provider-specific request encoding selected from declarative traits |
| `DEFAULT_MAX_TOKENS_PER_CALL` / `DEFAULT_MAX_OUTPUT_TOKENS_FALLBACK` | `65536` | Generous output headroom preventing silent reasoning or JSON truncation |
| `SURFACE_MIN_RESPONSE_TOKENS_FALLBACK` | `headless_worker: 8192`, `dashboard_chat: 4096`, `cross_model_verifier: 4096`, `summarizer_and_digest: 4096`, `email_cos: 2048`, `autopilot_reflex: 1536`, `inbox_triage: 1024` | Per-surface minimum visible-response headroom floors |
| `EFFORT_THINKING_BUDGET_RATIO_FALLBACK` | `low: 0.125`, `medium: 0.30`, `high: 0.50`, `max: 0.75` | Share of budget allocated when a provider expects numeric thinking budgets |
| `default_ceremony_hint` | `C0`, `C1`, `C2` (unrecognized defaults to `C1` fallback; runtime adaptive starts optimistic at `C0`) | Optional starting hint when explicitly declared in model traits |

Whenever central config or the dynamic catalog has no entry for a model, SwarmCNS applies explicit `*_FALLBACK` defaults and logs a `WARNING` rather than guessing from model name strings.

### 5.2 Minimal `primitives` (7-Tool) MCP Profile & `cns mcp setup` (`framework/cns_mcp.py`)

`primitives` is the 8th MCP profile alongside `readonly` (`48`), `owner_readonly` (`48`), `inbox_only` (`2`), `cloud_worker` (`14`), `core` (`20`, default), `cos` (`89`), and `full` (`91`) — written **`48/48/2/7/14/20/89/91`**:

| Tool in `primitives` | Role |
| :--- | :--- |
| `cns_claim` | Atomically claim a card with declared file ownership |
| `cns_release` | Release a card with status and optional verification/follow-on metadata |
| `cns_frontier_status` | Read live Solution Frontier progress and Gap Ledger status |
| `cns_recall_related` | Retrieve scoped memory and past decisions relevant to current work |
| `cns_check_pr_proof` | Inspect `Verified by SwarmCNS` PR proof integrity |
| `cns_request_human_permission` | Pause safely for explicit human approval on gated actions |
| `cns_usage_record` | Record empirical token/cost telemetry |

`HUMAN_ONLY_ESCAPE_TOOLS` remain blocked across all 8 profiles. `cns mcp setup` flags:

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--ide` | `all` | Target `antigravity`, `claude`, `codex`, `cursor`, `opencode`, `windsurf`, or `all` |
| `--profile` | `core` | Least-privilege profile (`readonly`, `owner_readonly`, `inbox_only`, `primitives`, `cloud_worker`, `core`, `cos`, `full`) |
| `--scope` | `user` | Write user-level IDE config or repo-local config (`user` \| `repo`) |
| `--transport` / `--url` | `stdio` / `http://127.0.0.1:8766/mcp` | `stdio` or loopback/HTTPS Streamable HTTP transport |
| `--agent` | `cos-agent` | Default agent handle stamped into configured MCP servers |
| `--dry-run` / `--apply` / `--yes` | `--dry-run` | Preview diffs by default; `--apply` writes atomically with `0o600` `.bak` backups |

### 5.3 Prompt-Bloat Linters (`RL-12`) & Unified `cns ship-check`

Enabling `--audit-bloat` activates `RL-12` hygiene checks in `framework/cns_rules_lint.py` and body-budget checks in `framework/cns_skills.py`:

| Check Code | Target | What It Flags |
| :--- | :--- | :--- |
| `RL-12a` | Urgency boosters | Excessive ALL-CAPS / shouting / urgent booster density in rule prose |
| `RL-12b` | Review & thinking rituals | Redundant hardcoded step-by-step thinking rituals duplicating modern model reasoning |
| `RL-12c` | Token countdowns | Artificial token-counting rules or rigid word-cap micromanagement |
| `cns skills context-bill --audit-bloat` | Skill catalogs | Passive frontmatter (`--max-skill-bytes 1024`, `--max-total-bytes 16384`), active body size (`--max-body-bytes 8192`), SHA-256 mirror drift, and bloat scores |

`cns ship-check` chains repository validation, rule checks (`--audit-bloat`, `--include-shipped`, `--include-global`), PR proof checks (`--base`, `--head`, `--cards`), and unread board directive checks (`--agent coordinator`) into one pass/fail command (`--strict` fails on warnings and drift).

### 5.4 Safe Multi-Mount `cns epic split` & Tier `0 <-> 1 <-> 2` Auto-Scaling

- **`framework/cns_epic_split.py`:** Implements the 1,024-state finite gate `evaluate_epic_split_gate()` (`EpicSplitGateMatrix.lean` `#108`, `CnsEpicSplitAndSurge.tla` `#21`) using pure Storage SPI IO with zero raw file IO and zero autonomous deletions.
- **Safety guarantees:** Verifies human privacy pin and `scope(src) <= scope(dst)`, honors `allow_plaintext_disk_index: false`, enforces disjoint card partitions and 1:1 epic-to-mount bindings, acquires mount+epic mutexes in strict lexicographic order, refuses active leases or uncommitted `.splitting_to.json` journals, checks DAG/wake acyclicity and `split_children` barriers, applies `private-ref:<sha8>` redaction on upward scope narrowing, verifies 100% SHA-256 receipt and `## Acceptance` parity, and commits tombstones before config CAS cutover.
- **CLI options:** `cns epic split <source_epic> --into <K>=2 [--target-mounts ...] [--child-epics ...] [--repo <path>] [--dry-run | --apply] [--json]`.
- **Zero-config runtime scaling (`framework/cns_scale.py`):** Evaluates Tier `0 <-> 1 <-> 2` hysteresis ticks into gitignored `0o600` `.cns-local/scale_runtime.json` without mutating tracked YAML files. When absent, SwarmCNS reads zero bytes and stays on zero-overhead `git_plain`.

### 5.5 Hybrid `depth 2..12` `cortex_subtasks` & Split-Before-Surge

Instead of creating thousands of tracked Markdown cards for recursive decomposition, high-fan-out campaigns spawn ephemeral `cortex_subtasks` inside Shared Cortex up to `HARD_MAX_SUBTREE_DEPTH = 12` (configurable `stall_breaker.max_depth`, default `10`; `max_children_per_node = 16`; `max_emergent_cards_per_goal = 2500`). When remaining ETA falls inside the Split-Before-Surge threshold and the budget band is `green`, `plan_split_before_surge_shards()` / `evaluate_split_before_surge_tick()` (`framework/cns_multipod.py`) partition remaining work across shard workers under `DynamicSurgeCeremonyGateMatrix.lean` (`#111`, `576` states), refusing surges on non-green budgets or depths above `12`.

### 5.6 Cloud Pod Checkpointing, `pod_epoch` Fencing & Failover (`framework/cns_pods.py`)

`cns pod checkpoint` and `cns pod recover` enforce `PodCheckpointFailoverGateMatrix.lean` (`#112`, `512` states) and `CnsPodFailoverFencing.tla` (`#22`):

- **Incremental checkpoint & `--evict` flush:** Streams `PRIV-06`-gated state to a shared bare Git carrier (or optional encrypted `--bundle-out` archive using `--cipher stdlib-aead|age|none`). Passing `--evict` on `SIGTERM` performs an immediate preemption flush and writes a `SIGTERM_EVICTED` beacon.
- **Monotonic `pod_epoch` write fencing:** `evaluate_pod_epoch_write_fence(writer_epoch, current_epoch)` returns `allow_current_pod_epoch` only when epochs match and `deny_stale_pod_epoch` for late writes from a frozen or zombie pod.
- **4-phase `cns pod recover <pod_id> --to-pod <survivor>`:** (0) Atomically bumps `pod_epoch` (`E -> E + 1`) via CAS on the shared carrier; (1) hydrates the latest verified checkpoint (or `--from-bundle`); (2) reaps orphan leases from superseded epochs; (3) rebinds epics 1:1 onto the healthy survivor and prepares fenced `<untrusted_cloud_worker>` hot-resume context.

### 5.7 Client-Side Encrypted S3/R2 Replica Sync (`framework/cns_replica.py`)

Configure the non-secret `replica:` block in `cns/cns_repo_config.yaml` (raw secrets, keys, and passphrases are mechanically rejected in tracked YAML; use `*_env` references only):

| Config / Option | Default | Security & Behavior |
| :--- | :--- | :--- |
| `cipher` | `stdlib-aead` | `stdlib-aead` (PBKDF2-HMAC-SHA256 `210,000` iters + HMAC-SHA256 CTR + Encrypt-then-MAC `CNSREP1\n`, zero deps), `age` (optional CLI, public-key recipients), or `none` (requires `--allow-unencrypted` and blocks local checkpoints) |
| `include_local_checkpoints` | `false` | Bundles `.cns-local/` checkpoints strictly after secret/credential exclusion and **requires encryption** (`PRIV-06` fail-closed) |
| `endpoint` / `bucket` / `prefix` / `region` | `auto` region, `cns-replicas` prefix | S3/R2 AWS SigV4 HTTPS requests pinned via `_PinnedSSRFHTTPSHandler` (zero bare `urlopen`); loopback HTTP allowed only with `--allow-local-endpoint` |
| `max_bundle_bytes` | `256 MiB` | Hard upper bound on archive creation/restore (separate from 16 MiB Markdown cap) |
| `passphrase_env` / `access_key_env` / `secret_key_env` | `CNS_REPLICA_PASSPHRASE` / `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | Environment-variable secret lookup only |
| `restore` safety | Non-destructive | Verifies SHA-256, constant-time MAC, and member path traversal guards before writing; refuses symlinks; never deletes existing files; `--overwrite` needed to replace existing `.cns-local/` files |

### 5.8 Zero-Back-Edge Cortex Queries, Pre-Bisect `STALE_CONTRACT` & Epistemic Percolation

- **Zero-Back-Edge pull queries (`cns cortex query`):** Replaces broadcast polling with scoped pulls — `changed-since` (sequence/notify cursor), `who-owns` (target symbol/subgoal key), and `cold-scopes` (idle threshold) — paired with compact Scoped Notify beacons (`<= 240B`) and opaque `refs/cns/live/*` shadow refs respecting `RefSyncPrivacyGateMatrix.lean` (`288` extended states).
- **Pre-bisect `STALE_CONTRACT` eviction (`framework/cns_merge_train.py`):** Before running `O(log B)` speculative merge-train bisection, branches whose upstream contract key changed are evicted immediately with `eviction_code: "STALE_CONTRACT"`, avoiding wasted CI/test runs.
- **AND-OR epistemic percolation (`FalsificationPercolationGateMatrix.lean` `#109`, `CnsFalsificationPercolation.tla` `#20`):** Refutations carry epistemic rank (`0..3`: `claim`, `agreement`, `roundtrip`, `kernel`). Higher-ranked refutations overturn weaker assertions via `cns cortex invalidate` (requiring `--overturn-rank` and receipt parity). Weaker round-trip signals enter `SUSPECT_HOLD` damping instead of tearing down healthy branches, kernel refutations OR-absorb dependent conjunctions, and cross-scope propagation enforces strict `PRIV-06` clean-room isolation.

### 5.9 Closed-Loop `L_exec` & `L_meta` Engine (`framework/cns_adaptive.py`)

Declarative `adaptive:` configuration in `cns/cns_repo_config.yaml` (fallback: `DEFAULT_ADAPTIVE_CONFIG_FALLBACK` with `WARNING` log) governs six pure-stdlib components with hard non-negotiable safety clamps:

| Component | Hard Clamps & Defaults | Behavior |
| :--- | :--- | :--- |
| **Priority Score `S(c)`** | `w_crit=1.0`, `w_gap=0.8`, `w_heb=0.5`, `w_stall=0.6` | Re-ranks ready cards by critical path + Gap Ledger + Hebbian boost − stall penalty with deterministic FIFO tie-breaking |
| **Startup Packet** | `max_tokens <= 1200`, `chars_per_token=4`, max `4` dead-ends/proved/skills/obs | Path/symbol-matched `<untrusted_*>`-fenced packet combining Cortex facts, SHA-256-verified admitted skills, and observational memory under `PRIV-06` isolation |
| **Empirical Ceremony (`C0..C2`)** | `level: auto`, `window_waves=8`, `stall_waves_threshold=3`, `downshift_velocity_threshold=0.60` | Unrecognized models start optimistic at `C0`; stalled subtrees auto-upshift `C0 -> C1 -> C2` without taxing healthy subtrees; Layer-1 safety floors remain intact (`weakens_gates: false`) |
| **Anti-Gaming Bandits** | `0o600` `.cns-local/bandit_posteriors.json`, `epsilon_floor >= 0.10`, `discount_gamma=0.95`, `prior_kappa=4.0` | Scope-partitioned, receipt-attested, roll-up-conserving empirical-Bayes Thompson/UCB selection using exact pure-stdlib regularized incomplete Beta CDF |
| **Stall Breaker** | `max_spawns=32`, `min_waves=2`, `max_depth <= 12` | Halts runaway fan-out (`>32` spawns with `0` verified wins) before burning quota |
| **Impossibility & Goal-Reframing Dossier** | `theta_threshold=0.05`, `prob_threshold=0.05`, `min_families=2`, `min_escalations=1`, `max_reframe_generations <= 2` | Writes dossier to `0o600` `.cns-local/dossiers/` and pauses with a 3-choice `DEC-*` under `hold_for_human`, or spawns bounded `retried_as` sibling conjectures only under an explicit green-budget breakthrough mandate |

### 5.10 Parallel Lean 4 DAG Verification & `$0.00` Adaptive Simulations

- **Import-DAG antichain verification (`modules/lean/lean_dag.py`):** Groups independent Lean modules into topological antichain levels (`compute_antichain_levels()`), verifying independent leaves in parallel before downstream dependents.
- **Adaptive Sim-Lab (`cns sim-lab --suite adaptive`):** Runs 6 deterministic `$0.00` scenarios (adding `--live-llm` opts into live models): (1) Autopilot Lean 4 Proof Campaign (`examples/lean-autopilot-lab/` real `lake` kernel check when installed, covering vacuity, `race:3` tie-break, OR-absorb, antichains, and dossier), (2) pod eviction/freeze/disk-wipe chaos failover, (3) 75% Split-Before-Surge across 2,400 depth-10 `cortex_subtasks` with zero Markdown churn, (4) 4-tier epistemic percolation, `SUSPECT_HOLD`, clean-room isolation, and pre-bisect `STALE_CONTRACT`, (5) empirical ceremony calibration and anti-gaming bandits, and (6) `epic split` claim-race and `SIGKILL` recovery chaos.
- **Adaptive 10,000-agent scale sim (`cns sim-scale --tier c --adaptive --chaos`):** Exercises Split-Before-Surge, depth-10 subtasks, epic splitting, and pod failover across 10,000 virtual agents at `$0.00` with sub-linear CPU/memory scaling slopes and zero `PRIV-06` leaks.

### 5.11 Formal Verification Backing (`v2.14.0`)

- **Lean 4 (`formal/lean/CnsFormal/`):** **112 modules** (`977` public / `204` private / `1,181` total theorems, `0 sorry`, `0 axiom`, zero Mathlib), adding `EpicSplitGateMatrix.lean` (`#108`, `1,024` states), `FalsificationPercolationGateMatrix.lean` (`#109`, `1,024` states), `RaceRollUpCommitGateMatrix.lean` (`#110`, `256` states), `DynamicSurgeCeremonyGateMatrix.lean` (`#111`, `576` states), `PodCheckpointFailoverGateMatrix.lean` (`#112`, `512` states), plus extended `McpProfileMatrix.lean` (`40` states incl. `primitives=7`) and `RefSyncPrivacyGateMatrix.lean` (`288` extended states).
- **TLA+ / TLC (`formal/tla/`):** **22 models** (`49` runner-verified configs: `22` Fixed + `22` Buggy + `5` `*_IndInv.cfg`), adding `CnsFalsificationPercolation.tla` (`#20`), `CnsEpicSplitAndSurge.tla` (`#21`), and `CnsPodFailoverFencing.tla` (`#22`).

[↑ Back to Top](#table-of-contents)

---

## 6. Related Documentation

- [All 56 Handbooks](README.md)
- [Hyperscale Swarms Handbook](HYPERSCALE_SWARMS_HANDBOOK.md)
- [Storage-Agnostic Substrate SPI Handbook](STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- [Mission Lenses, Solution Frontier & View Plugins Handbook](MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- [Blind Review, Action Policy & Credential Gateway Handbook](BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- [A2A Protocol Bridge & Universal Agent Interop Handbook](A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md)
- [Chief of Staff MCP Handbook](CHIEF_OF_STAFF_MCP_HANDBOOK.md)
- [Large-Scale Lean 4 Proof Swarms Handbook](LEAN_PROOF_SWARMS_HANDBOOK.md)
- [Rules Deep Dive & Conflict Linter Handbook](RULES_AND_CONFLICT_LINTER_HANDBOOK.md)
- [Architecture & Operating Limits](../ARCHITECTURE.md)
- [CLI Reference](../CLI_REFERENCE.md)
- [Verification Matrix](../VERIFICATION.md)

[↑ Back to Top](#table-of-contents)
