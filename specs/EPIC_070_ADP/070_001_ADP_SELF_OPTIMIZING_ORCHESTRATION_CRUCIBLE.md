# `070_001_ADP` — Self-Optimizing Orchestration, Closed-Loop Learning & Unhobbled Hyperscale Convergence

## 1. Architectural Thesis — Two Composable Layers Over a Zero-Tax Baseline

Swarm orchestration faces three qualitatively different operating regimes that must not pollute one another:

1. **Tier-0 Deterministic Baseline (`1–2` swarms, serial pre-specified epics):** Small teams working through ordered epics need deterministic file-backed execution (`~45ms` startup, zero SQLite imports, zero background daemons, zero extra YAML or prompt overhead).
2. **Regime B — Hyperscale Specified Execution (`50–10,000+` agents, with or without Autopilot):** A large, pre-designed build or migration distributed across swarms and pods needs automatic storage/pod scaling, critical-path surge scheduling, fast Git convergence without quadratic merge collisions, and bounded emergent filing of newly discovered bugs or spec gaps—*without* mutating the top-level objective.
3. **Regime A — Open-Ended Goal-Directed Discovery (Autopilot research, conjectures, theorem proving):** When the solution path is unknown and unspec'd, the system needs metacognitive feedback: inventing and mutating strategy trees, racing competing proof or design approaches, backtracking via cross-branch falsification percolation, and proving or reporting when a goal must be reframed.

**Crucible Decision:** Regime A and Regime B are implemented as **two distinct, composable control layers (`L_meta ∘ L_exec`)** sharing one lazy telemetry substrate—never a single fused loop. Fusing them would either burden specified builds with cognitive-panel ceremony and goal-drift risk (workers rewriting acceptance criteria when tests fail) or starve open-ended research of hyperscale execution machinery.

```mermaid
flowchart TD
  Goal["Open Mission Goal or Conjecture (Regime A Only)"] --> LMeta
  subgraph LMeta["Outer Layer: L_meta (Metacognitive Goal & Strategy Controller)"]
    Bandit["Empirical-Bayes Thompson Bandit & Strategy Synthesis"]
    Percolate["Root Falsification & Plateau Detector"]
    Dossier["Impossibility & Goal-Reframing Dossier (Mandate-Gated)"]
    Bandit --> Percolate --> Dossier
  end

  Specs["Specified Epics & Checkpoints (Regime B Direct Entry)"] --> LExec
  LMeta -->|"Synthesizes / Splits / Prunes Checkpoint Epics & Races"| LExec

  subgraph LExec["Inner Layer: L_exec (Adaptive Scale Execution & Convergence Engine)"]
    AutoScale["Zero-Config Tier 0 -> 1 -> 2 Overlay (.cns-local/scale_runtime.json)"]
    Router["Priority Score S(c) + Capability-Calibrated Ceremony (C0 / C1 / C2)"]
    SubTree["Hybrid Task Tree: Depth 0-1 Cards + Depth 2-12 Cortex Subtasks"]
    Converge["Contract-First Shadow Refs + Query/Scoped Notify + O(log B) Merge Train"]
    AutoScale --> Router --> SubTree --> Converge
  end

  subgraph Kernel["Non-Bypassable Layer-1 Mechanical Floor (0 Prose Tokens)"]
    Guards["PRIV-06 ScopeLattice | ActionPolicy #102-#103 | PathRadixTrie | Kernel/Receipt Verify"]
  end

  LExec --> Kernel
  Kernel -->|"Verified Receipts, Cortex Facts, Gap Ledger, Rewind Negative Memory"| LExec
  Kernel -->|"Roll-Up Milestone Outcomes & Falsified Premises"| LMeta
```

| Operating Mode | Active Layers | Goal / Acceptance Mutability | Emergent Work Policy |
| :--- | :--- | :--- | :--- |
| **Small Serial Repo** | Tier-0 Baseline only | Human-authored | Manual or 1-call `cns bug` / `cns card` |
| **Hyperscale Build (No Autopilot)** | `L_exec` + Layer-1 Floor | Immutable (`acceptance_sha256` pinned) | Bounded bug/gap follow-on cards (`<= cap/wave`) |
| **Specified Autopilot Campaign** | `L_exec` + Autopilot Supervisor | Immutable top-level acceptance | Auto-promoted prerequisite/bug sub-cards within `owns_paths` |
| **Open-Ended Discovery / Proof** | `L_meta` composed over `L_exec` | Locked root constitution; sibling sub-epics/conjectures mutable under mandate | Full recursive `depth <= 12` trees, `race:<K>`, strategy pivots, and reframing dossiers |

---

## 2. Zero-Config User Journey (`Solo -> 100 -> 10,000+ Agents`)

Today, `framework/cns_scale.py:79-118` only prints a passive `HINT:` when thresholds are crossed, and `framework/cns_pods.py:1110-1133` mutates tracked `cns/cns_repo_config.yaml` during `bootstrap_pods`. Automatic scaling must never dirty tracked Git files mid-run.

**Ephemeral Runtime Scale Overlay (`.cns-local/scale_runtime.json`):** When `storage.mode` is unpinned (default), SwarmCNS persists live auto-tier promotions and pod-mirror bindings inside gitignored `.cns-local/scale_runtime.json` (`0o600`), leaving tracked repository config untouched unless an operator explicitly runs `cns pod bootstrap --persist`.

```mermaid
stateDiagram-v2
  [*] --> Tier0: Default cns init (~45ms, git_plain, 0 SQLite)
  Tier0 --> Tier1: Auto-promote (agents > 12 for 2 ticks OR worktrees > 16 OR cards > 250 OR p95 lock > 250ms)
  Tier1 --> Tier0: Auto-demote (< 0.4x threshold for 15m + 0 active leases -> export-plain)
  Tier1 --> Tier2: Auto-promote (agents > 120 OR sqlite_busy > 8% OR CAS retries > 15/min OR train > 64)
  Tier2 --> Tier1: Auto-demote (< 0.4x threshold for 15m + 0 non-default pod leases -> drain_pod)
```

- **Privacy-Preserving Promotion:** Auto-promotion forwards `_projection_policy_from_cfg` (`framework/cns_scale.py:151-165`) into `SqliteLocalStore` so mounts configured with `allow_plaintext_disk_index: false` bind `:memory:` or index strictly non-content allowlisted metadata (`DEFAULT_ALLOWED_NON_CONTENT_METADATA_FIELDS`).
- **Dynamic Bottleneck Surge Reallocation (`<1%` ETA — Split-Before-Surge):**
  - `L_exec` tracks critical-path slack and live on-time completion probability $P(\text{on\_time}\mid v) = \Phi((T_{\text{rem}} - \hat{\mu}_{\text{rem}}(v))/\hat{\sigma}_{\text{rem}}(v))$ from rolling velocity, rewind counts, remaining subgoals, and structured worker `ETA_CONFIDENCE` facts.
  - When a zero-slack critical node drops to $P(\text{on\_time}\mid v^*) < 0.01$ across **3 consecutive ticks (`>= 120s` dwell hysteresis)**, `L_exec` shifts up to **75% of fleet capacity** (`25%/tick` max ramp, keeping a **20% non-surge starvation reserve**) from high-slack queues onto $v^*$.
  - **Split-Before-Surge:** If surging workers $W_{\text{surge}}$ exceed `max_agents_per_pod` (`150–200`), `L_exec` shards the sub-tree across $\lceil W_{\text{surge}} / 150 \rceil$ virtual `reftable` sub-pods with per-squad Cortex refs (`<= 16` writers/ref) and a 1-writer `250ms` pod micro-batch coalescer, preventing the 5-retry CAS collapse in `GitRefCortexSync._write_ref_records_cas` (`framework/cns_cortex_sync.py:364-439`).

---

## 3. Closed-Loop Self-Learning, Calibrated Ceremony & Metacognitive Goal Steering

SwarmCNS already collects `ResultsLedger`, Hebbian edge weights, consolidated Observational Memory, Rewind Negative Memory, Admitted Skills, and the Frontier `Gap Ledger`, but `modules/autopilot/autopilot.py` currently runs static FIFO selection (`select_ready_cards` at `autopilot.py:972-1042`) and chronological 6-row context injection (`StartupContextMiddleware` at `framework/cns_autopilot_kernel.py:3179`).

### 3.1 Live Priority Re-Ranking & Targeted Startup Memory (`L_exec`)
1. **Closed-Loop Readiness Score $S(c)$:**
   $$S(c) = w_{\text{crit}} \cdot \text{CP}(c) + w_{\text{gap}} \cdot \mathbb{I}[c \in \text{GapLedger}] \cdot \log(1 + f_c) + w_{\text{heb}} \cdot \overline{B}_{\text{heb}}(c) \cdot M_{\text{sal}}(c) - w_{\text{stall}} \cdot \hat{\rho}_{\text{fail}}(c, m)$$
   where $\text{CP}(c) \in [0,1]$ is normalized transitive downstream critical-path weight, $f_c$ is `GapLedger` failure count (`framework/cns_frontier.py:2461`), $\overline{B}_{\text{heb}}(c) \in [1.0, 2.0]$ is 90-day-decayed Hebbian boost (`framework/cns_recall.py:2728`), and $M_{\text{sal}}(c) \in [0.15, 1.50]$ is receipt-verified `ResultsLedger` salience (`cns_recall.py:6893`).
2. **Path & Symbol-Matched Startup Packet (`<= 1,200` tokens, `<untrusted_*>`-fenced):** Replaces chronological `list_entries(limit=6)` with scope-filtered retrieval keyed by `(owns_paths, target_symbols, last_failure_signature)`: relevant Cortex `DEAD_END` traps + `PROVED` neighbors, SHA-256-verified `admitted_skills` matching `owns_paths`, and consolidated Observational Memory.

### 3.2 Model-Agnostic, Empirically Calibrated Ceremony ($\mathcal{C}_0 \leftrightarrow \mathcal{C}_2$)
Large-scale multi-agent Lean formalization benchmarks demonstrated that stripping harness scaffolding let top frontier models finish **~9x faster at 1/3rd token cost**, while another contemporaneous model stalled at **26%** under the exact same minimal setup. Because model lineups and version numbers evolve constantly across providers, **SwarmCNS must never hardcode ceremony levels, thinking budgets, or routing rules to specific model names or version regexes**:

- **Zero Hardcoded Model Versions (Standing Invariant):** All model capability traits (`supports_effort`, `supports_thinking_budget`, `default_ceremony_hint`, pricing, context limits) live in central declarative configuration (`cns/cns_repo_config.yaml` + Dashboard **Settings → A2A & Model Composition**) backed by dynamic catalog/capability discovery, using `*_FALLBACK` defaults with a `WARNING` log only when offline.
- **Empirical "Probe-and-Adapt" Self-Calibration (Works on Unseen Future Models Automatically):** Even when an operator plugs in a brand-new, unrecognized model string tomorrow, SwarmCNS learns its effective capability empirically from receipt-verified outcomes on the active repository:
  - **$\mathcal{C}_0$ (`frontier_primitives` — optimistic low-ceremony start under `ceremony_level: auto`):** Zero upfront cognitive-panel or procedural checklist prose; exposes clean Git + Cortex/SQL subtask primitives + deterministic `verify_cmd` oracle + factual wall-clock envelope.
  - **$\mathcal{C}_1$ (`guided_dag`):** Injects explicit subgoal checkpoints, bounded Negative Memory traps, and path-matched admitted skills.
  - **$\mathcal{C}_2$ (`structured_scaffold`):** Enforces statement/contract-first decomposition, tighter file-scope caps, and `race:<K>` parallel attempts.
- **Per-Subtree Empirical Stall Upshift & Recovery Downshift:** Out-of-band watchdog + `wave_history.json` (`framework/cns_autopilot_kernel.py:6272`) monitors rolling window $W=8$ per `(model_id, domain, subtree)`. If *one* subtree or model hits 0 receipt-verified progress over 3 waves, $\ge 50\%$ churn (`repeat_signature` / `inverse_patch_detected`), or `negative_memory_count >= 2`, **only that subtree/arm** upshifts $\mathcal{C}_0 \to \mathcal{C}_1 \to \mathcal{C}_2$; sustained verified velocity ($\ge 60\%$ across $2W$ waves) downshifts back toward $\mathcal{C}_0$.
- **Strictly Asymmetric Safety Floor:** Ceremony calibration modulates *prompt and decomposition scaffolding only*; it **never** weakens Layer-1 `MiddlewareChain` bookends, `PRIV-06`, `ActionPolicy`, `scan_vacuity`, or roll-up verification receipts.

### 3.3 Anti-Gaming Strategy Bandits & Impossibility / Goal-Reframing Dossier (`L_meta`)
- **Receipt-Attested, Roll-Up-Conserving Thompson Bandit:** Context $x = (\text{domain}, \text{depth\_band}, \text{failure\_category}, \text{egress\_policy})$ selects arm $a = (\text{strategy}, \text{model\_profile}, \mathcal{C}_k)$ after hard `resolve_scope_egress_policy` filtering (`local_only`/`zdr_only`, cross-lab `blind_verify`). Posteriors ($\gamma = 0.95$ discounted Beta with hierarchical empirical-Bayes cold-start $\kappa = 4$ from parent domain priors) update **strictly on receipt-verified depth-1 roll-up completions** normalized by total subtree cost against the parent reservation pool ($\epsilon \ge 0.10$ exploration floor). Splitting one task into 50 trivial sub-lemmas yields **zero** extra reward and lowers cost-normalized return.
- **Runaway Decomposition Circuit Breaker (`spawn_stall_breaker`):** Caps dynamic trees at `max_task_tree_depth=10` (hard ceiling `12`), `max_children_per_node=16`, `max_emergent_cards_per_goal=2500`, and freezes further splitting if `>32` nodes spawn across 2 waves with `0` verified completions.
- **Impossibility & Goal-Reframing Dossier Protocol:** Fires when root goal $G$ is `kernel`-falsified (`rank=3`) or every admissible arm falls below $\Pr[\theta_{G,a} > 0.05] < 0.05$ across $\ge 2$ model families and $\ge 1$ creative/dialectical escalation:
  - **`hold_for_human` / `draft_only` Mandate ("bother me when stuck"):** Pauses cleanly (`paused_awaiting_human`), opens a 3-choice `DEC-*`, and writes a structured **Impossibility & Goal-Reframing Dossier** summarizing the kernel counterexample / unsat `DEAD_END` core, all strategies/models/costs attempted, and 3 concrete reframing options (*Relax Premise*, *Restrict Domain*, *Pivot Objective*).
  - **Autonomous Breakthrough Mandate (`allow` + `L3_spec` + `allow_autonomous_reframing: true`):** Preserves immutable `L0` constitution goals and locked `*Stmt.lean` files, marks $G$ honestly as `backtracked` (`falsified_as_stated`) with the signed dossier attached, and spawns a linked (`retried_as`) sibling conjecture/epic $G'$ (bounded by `max_reframe_generations <= 2` and green budget band).

---

## 4. Native Hyperscale Git + Cortex Convergence (Killing the $\binom{N}{2}$ Worktree Wall)

SwarmCNS solves the three multi-agent Git scaling walls—prose board tax (`1,000 × 100 = 100k` tokens), stale fork snapshots creating $\binom{N}{2}$ pairwise merge conflicts, and multi-GB build-cache duplication—**100% natively on Git + Shared Cortex with zero external filesystem dependencies**:

1. **Hybrid Two-Tier Task Trees (Zero 2,400-File Markdown Churn):**
   - **Depth `0..1` Tracked Checkpoint Cards (`_cns/work/<ID>.md`):** Authoritative unit of single-mount binding (`PodLifecycleGateMatrix.lean` `#107`), `scope_id`, `owns_paths`, `acceptance_sha256`, and budget reservation (`~10–100` checkpoints per epic).
   - **Depth `2..12` Ephemeral Subgoals (`board.sqlite::cortex_subtasks` / `subgoal:*`):** Decoupled from static YAML `HARD_MAX_WORKFLOW_DEPTH=6` / `HARD_MAX_WORKFLOW_CARDS=40` (`framework/cns_blueprints.py:54-55`). Every child row inherits a **non-widening 6-tuple envelope** `(scope_id, owns_paths_trie_prefix, parent_budget_pool_id, parent_acceptance_sha256, parent_claim_epoch, CNS_RUN_TOKEN)`.
2. **Contract-First Commits & `PathRadixTrie` Symbol+Path Partitioning:**
   - Lead tasks publish frozen interface stubs (type/function signatures or `*Stmt.lean` theorem statements) to area micro-trunks *before* leaf body fan-out, and `autopilot.py:1022` upgrades from $O(N \cdot P)$ file loops to $O(\text{depth}+k)$ `PathRadixTrie` (`path:*` + `symbol:*`) claims so concurrent edits commute by construction.
3. **Opaque Live Shadow Refs & Pre-Bisect `STALE_CONTRACT` Merge-Train Short-Circuit:**
   - Workers publish zero-checkout step snapshots via `git write-tree` / `commit-tree` to `refs/cns/live/<scope_hash>/<pod_id>/<hmac_slot_16>` (gated by `evaluate_ref_sync_privacy_gate` `push_shadow`, zero private IDs/symbols in ref names).
   - Before `run_merge_train` (`framework/cns_merge_train.py:1098-1159`) runs `git merge-tree` or $O(\log B)$ bisection, an $O(B \cdot |I|)$ preflight intersects each branch's `imported_contract_shas` against landed `CONTRACT_CHANGED` / `FALSIFIED(rank=3)` facts, immediately requeuing stale-contract branches without wasting bisect verification runs, and scaling `MAX_BATCH_CAP` (`32 -> 64..128`) when `PathRadixTrie` proves batch paths disjoint.
4. **Zero-Back-Edge `Query + Scoped Notify` Context Awareness Layer (`<= 240B`, Zero Prose):**
   - Routine Cortex facts default to `post_board_message=False` (`framework/cns_cortex.py:725`).
   - **Zero-Back-Edge `PRIV-06` Rule:** A `local_private` branch importing a `public` symbol/lemma records that dependency **only** in its own `trie[local_private]`—never in `trie[public]`. Emitters append `<= 240B` structured deltas (`{ev, key, old_sha8, new_sha8, rank, epoch, ts}`) strictly to their own scope log (with per-scope `next_seq`); cleared pods pull visible `ScopeLattice.leq` logs and notify local matching holders (`500ms` debounce). Public viewers see zero private subscriber counts or hot-spots.
5. **1000x Faster Single-Shot CoW Warm Build & `.lake` Caches:**
   - Replaces per-file `subprocess.run(["cp", "-c", ...])` inside `framework/cns_worktree.py:2716-2739` with single-shot directory-level recursive CoW cloning (`cp -cR` APFS `clonefile` on macOS / `cp -a --reflink=auto` on Linux) from symlink/secret-scrubbed `.cns-local/warm-cache/<toolchain_sha>/`, cloning 10 GB `.lake/build` or `node_modules` trees in milliseconds.
6. **Cloud & Global Multi-Pod Continuous Checkpointing, Zombie `pod_epoch` Fencing & Zero-Loss Auto-Failover (`cns pod recover`):**
   - Today (`v2.13.0`), individual leases expire via TTL (`cns_remote_lease_provider.py`), but a remote/cloud pod VM getting preempted (Spot/K8s eviction), freezing across a network partition, or losing its local `.cns-local/pods/<pod_id>` disk loses uncommitted in-flight `cortex_subtasks`/worktree steps **and** blocks `cns_pods.drain_pod` because `PodLifecycleGateMatrix.lean` (`#107`) requires `no_active_leases == True`.
   - **Continuous Carrier Checkpointing (`RPO <= 15–30s`, `RPO = 0` on `SIGTERM`):** Every `15–30s` (on verified subgoal completions) and immediately upon `SIGTERM` preemption warning, each pod streams an incremental, `PRIV-06`-gated (`evaluate_ref_sync_privacy_gate` `push_checkpoint`) checkpoint bundle to the shared upstream Git `reftable` carrier / HTTP relay (`refs/cns/checkpoints/<scope_hash>/<pod_id>`): (a) zero-checkout `git write-tree` / `commit-tree` working-tree OIDs (`refs/cns/live/*`), (b) append-only `cortex_subtasks` (`depth 2..12`) + Cortex/bandit delta JSONL, and (c) active card `_cns/` + `verify-*.log` blobs.
   - **Liveness State Machine & Monotonic `pod_epoch` Zombie Fencing:** When a pod misses heartbeats past `pod_heartbeat_ttl_s + DEFAULT_SKEW_GRACE_SECONDS (60s)` (or sends a signed `SIGTERM_EVICTED` beacon), fleet control atomically increments `pod_epoch (E -> E + 1)` via CAS on the shared carrier, marking `pod_id@epoch_E` **`dead_fenced`**. Every shared ref, lease, merge-train, and HTTP relay write validates `writer.pod_epoch == current_pod_epoch(pod_id)`—so a frozen VM unfreezing 10 minutes later is mechanically rejected (`StalePodEpochError`) with zero split-brain corruption.
   - **4-Phase Hot Resume on Survivor / Replacement Pods:** Once `epoch_E` is `dead_fenced`, `cns pod recover` (and Autopilot's self-heal watchdog) (1) hydrates the latest checkpoint bundle + `cortex_subtasks` from the upstream carrier even if the dead VM's disk was wiped, (2) reaps `epoch_E`-bound orphan leases, (3) atomically rebinds orphaned epics `1:1` onto healthy survivor or newly provisioned pods, and (4) **resumes workers from the last checkpointed step OID (`step-k`)** (logging any half-finished step to Negative Memory rather than restarting 50-step tasks from zero). Untrusted external participant pods remain quarantined under `<untrusted_cloud_worker>` + `allowed_scopes` (`local_private` never leaves owner storage) and promote to merge trains strictly upon deterministic kernel/test verification.

---

## 5. Domain Coverage & Epistemic AND-OR Falsification Percolation

```mermaid
flowchart LR
  Refute["New Refutation or Contract Delta on Node u"] --> ScopeCheck{"ScopeLattice.leq(scope_u, scope_v)?"}
  ScopeCheck -->|"No (e.g. local_private -> public)"| CleanRoom["Spawn Clean-Room Public Reproducer Probe or Queue Human DEC-*"]
  ScopeCheck -->|"Yes"| RankGate{"Epistemic Rank of Refuter?"}

  RankGate -->|"Rank 0-1 (claim / agreement)"| Contested["Mark CONTESTED in Query Only (0 Lease Cancels)"]
  RankGate -->|"Rank 2 (roundtrip >=2 labs) or High Fan-Out"| Hold["Enter SUSPECT_HOLD (Dwell 60s * 2^(flips-1), Pause New Spawns, Keep Worktrees)"]
  Hold -->|"Flip >2 in 30m"| Quarantine["Trip premise_oscillation_quarantine"]
  Hold -->|"Kernel Receipt Confirmed"| NodeKind
  RankGate -->|"Rank 3 (kernel receipt / landed SHA)"| NodeKind{"Target v Kind in AND-OR Graph?"}

  NodeKind -->|"OR-Node (race:K / alt strategies) with Viable Sibling"| Absorb["OR-Absorption: Halt Upward Percolation & Retarget Freed Workers"]
  NodeKind -->|"AND-Node or Exhausted OR-Node"| Percolate["Mark FALSIFIED / STALE_CONTRACT, Bump Epoch & Push <=240B Scoped Notify"]
```

| Workload Domain | Key Closed-Loop & Scaling Mechanisms |
| :--- | :--- |
| **1. Massive Coding Codebases** | Contract-first stubs on area trunks; `symbol:*` + `path:*` `PathRadixTrie` claims; `CONTRACT_CHANGED` `<=240B` `Scoped Notify`; pre-bisect `STALE_CONTRACT` merge-train eviction; single-shot CoW warm build caches. |
| **2. Large Lean 4 Proof Development** | Depth `0..1` checkpoint cards + depth `2..12` `subgoal:*` trees; `NEEDED_LEMMA` admission runs `lean_audit.scan_vacuity` + header typecheck + `*Stmt.lean` SHA pin; parallel `race:<K>` merges via `RollUpDecisionNode` with compression tie-break $\arg\min(\text{axioms}, \text{tokens}, \text{check\_ms}, \text{id})$ while retaining proved helper lemmas from superseded branches. |
| **3. Large Lean 4 Proof Verification** | Topological level decomposition over `LeanProjectDAG.module_imports`; parallel `lake build` across each import-DAG antichain wave over CoW `.lake/build` caches; incremental forward-cone $\text{Reach}^+(G_{\text{mod}}, \Delta F)$ re-verification + batched `#print axioms` & `lean4checker --fresh` at roll-up roots. |
| **4. Theoretical Research & Long Chains** | Unified AND-OR dependency graph (`E_and` premises vs. `E_or` competing hypotheses); 4-tier `EPISTEMIC_RANK` percolation (`claim/agreement -> CONTESTED`, `roundtrip -> SUSPECT_HOLD`, `kernel -> FALSIFIED` with OR-absorption); Clean-Room Public Reproducer gate preserving `PRIV-06`. |
| **5. Mixed / Operational Autopilot** | Unified scheduling across pod-mounted epics and non-pod streams; `L_exec` runs standalone without cognitive-panel overhead; bounded emergent bug/gap promotion (`max_auto_promoted_per_wave`) under single-owner `ControlLoopAuthorityGateMatrix`. |

---

## 6. Safe `cns epic split`, DAG-Wavefront `cns pod plan` & Formal Verification Plan

### 6.1 Safe `cns epic split` & DAG-Wavefront `cns pod plan`
- **Preserving `PodLifecycleGateMatrix.lean` (`#107`):** One `epic_id` never spans two mounts (`epicPartitionUnique = true`). Instead, `cns epic split <E_src> --into <K>` mints distinct child epics (`E_dst_1..K`, each bound `1:1` to a single authoritative mount), leaves read-only `status: moved` stubs on `E_src` (`private-ref:<sha8>`-redacted when splitting upward into a stricter privacy scope), copies referenced `verify-*.log` and `evidence` blobs unmodified (validated via lineage-aware `parse_verify_receipt` + `split_lineage_receipt.json`), rewrites cross-cut `depends_on` and `wake_on.card_done` edges, and places a `split_children` barrier on `E_src` so `wake_on.epic_complete: <E_src>` never fires prematurely.
- **DAG-Wavefront `cns pod plan` (`framework/cns_pods.py:590-704`):** Replaces $O(E^2 P^2)$ path-only scoring with `PathRadixTrie` (`path:*` + `symbol:*`) overlap scoring that **co-locates** zero-slack sequential producer-to-consumer chains while **anti-colocating** independent same-wavefront parallel siblings across distinct pods, and emits `recommended_splits` when a single epic exceeds `1.5 * max_agents_per_pod` or `500` cards.

### 6.2 Formal Verification Suite (Lean 4 `#108`–`#112` + TLA+ `#20`–`#22`)
1. **`EpicSplitGateMatrix.lean` (`#108`, 10-Bool, $2^{10} = 1,024$ states -> 11 outcomes, `decide`):**
   - Inputs: `(privacyPinAndScopeLeq, plaintextIndexPolicyHonored, partitionDisjointAndSingleMount, mutexOrderMonotonic, noActiveLeasesOrJournalOnMoving, dagAndWakeBarriersValid, lineageLinksPriv06Safe, receiptsAndAcceptancePreserved, cutoverTombstonesBeforeConfigCas, noDestructiveCleanup : Bool)`.
   - Key Theorems: `multi_mount_epic_always_denied` (`#107` parity), `priv06_unredacted_narrowing_denied`, `plaintext_index_leak_denied`, `active_lease_blocks_split`, `allow_epic_split_iff_all_10_hold`.
2. **`FalsificationPercolationGateMatrix.lean` (`#109`, $4 \times 4 \times 2 \times 2^5 = 1,024$ states -> 8 outcomes):**
   - Inputs: `(refuterRank targetRank : EpistemicRank) (nodeKind : AndOrKind) (scopeFlowLeq hasViableOrSibling dwellElapsed flipFuseTripped haltActive : Bool)`.
   - Key Theorems: `reverse_scope_never_percolates`, `claim_or_agreement_never_cancels_lease`, `viable_or_sibling_absorbs_percolation`, `oscillation_fuse_quarantines`.
3. **`RaceRollUpCommitGateMatrix.lean` (`#110`, $2^8 = 256$ states -> 8 outcomes):**
   - Proves `unverified_fact_never_supersedes_siblings`, `statement_sha_drift_rejected`, and `loser_branch_deletion_denied`.
4. **`DynamicSurgeCeremonyGateMatrix.lean` (`#111`, $3 \times 3 \times 2^6 = 576$ states -> 8 outcomes):**
   - Proves `asymmetric_ceremony_never_lowers_mechanical_gates`, `depth_above_12_blocked`, `hold_for_human_emits_dossier_without_auto_reframe`, and `non_green_budget_blocks_surge`.
5. **`PodCheckpointFailoverGateMatrix.lean` (`#112`, $2^9 = 512$ states -> 10 outcomes):**
   - Inputs: `(privacyPinValid, ttlAndSkewGraceElapsedOrEvicted, podEpochFencedCas, carrierCheckpointVerified, scopeAndClearanceValid, targetPodHealthy, singleMountRebindUnique, orphanLeasesReapedAtFencedEpoch, noDestructiveCleanup : Bool)`.
   - Proves `unexpired_pod_never_hijacked`, `unfenced_epoch_blocks_failover`, `zombie_old_epoch_always_rejected`, `priv06_scope_preserved_on_failover`, and `allow_pod_failover_iff_all_9_hold`.
6. **TLA+ Concurrency & Liveness Models (`formal/tla/`):**
   - **`CnsFalsificationPercolation.tla` (`#20`, `Fixed` + `Buggy` + `IndInv`):** Multi-pod out-of-order Cortex delta sync across `{"public", "local_private"}`; proves `InvPriv06ZeroLeakage`, `InvNoUnverifiedLeaseCancel`, `InvMonotonicInvalidationEpoch`, and weak-fairness termination `[]<>(percolationQueue = <<>>)`.
   - **`CnsEpicSplitAndSurge.tla` (`#21`, `Fixed` + `Buggy` + `IndInv`):** 2-phase `epic split` racing concurrent worker claims and Split-Before-Surge reallocation; proves `InvSingleAuthoritativeMountPerEpic`, `InvNoSplitBrainClaimAcrossMovedTombstone`, and `[]<>(splitPhase \in {"COMMITTED", "ROLLED_BACK"})`.
   - **`CnsPodFailoverFencing.tla` (`#22`, `Fixed` + `Buggy` + `IndInv`):** Models cloud pod disk wipe, `SIGTERM` checkpoint flush, network freeze/thaw zombie writes, and survivor pod takeover; proves `InvZombiePodNeverCorruptsCarrier`, `InvZeroVerifiedCheckpointLoss`, `InvSingleAuthoritativePodEpoch`, and `[]<>(AllOrphanEpicsRecoveredAndResumed)`.

---

## 7. Frontier Harness & Prompt-Efficiency Audit ("Keep vs. Cut" + `RL-12`)

Measured repository baselines: `instructions/` totals **174.3 KB** (`CNS_AGENT_RULES.md` = `71.6 KB`, `AGENTS.example.md` = `27.9 KB` vs. `12,000`-char `RL-08` budget), and `cns-workflow/SKILL.md` carries `16.3 KB` across 4 plugin mirrors.

| Anti-Pattern Family | Surface (`path:line`) | Action | Mechanical Guardrail KEPT vs. Ceremony CUT |
| :--- | :--- | :--- | :--- |
| **1. Per-Step LLM Review (`+89%` tax)** | `modules/autopilot/autopilot.py:3742-4035` | **SCOPE TO ROLL-UP** | **KEEP** `$0` `VERIFYING_LOCAL` diff/scope/kernel gate (`3489-3740`) & milestone blind review. **CUT** per-leaf LLM review when deterministic test/Lean kernel oracles pass. |
| **1. Multi-Turn Ship Ritual (`7` calls)** | `plugins/antigravity-swarmcns/skills/cns-ship/SKILL.md:13-21` | **COLLAPSE TO 1 CLI** | **KEEP** all 7 strict gates (`check-pr`, `stale`, `gc`, `check-privacy`, `validate`, `check-rules`, `board`). **CUT** 6/7 LLM tool turns via 1-call `cns ship-check --strict --json`. |
| **1. Triplicated Re-Audit Prose (`+23%` tax)** | `instructions/CNS_AGENT_RULES.md:161-162`, `AGENTS.example.md:65-72` | **CUT PROSE** | **KEEP** SHA-256 `Receipt Schema: v2` drift detection in `stale --strict`. **CUT** repeated 250-word manual re-audit lectures. |
| **2. Bloated Always-On Template (`2.3x` `RL-08`)** | `instructions/AGENTS.example.md:1-166` (`27.9 KB`) | **CUT 90%** | **KEEP** `<2.5 KB` pointer contract matching `cns_init.py:756-773` (`615 B`); move deep workflows to on-demand skills/handbooks. |
| **2. Skill Body Flag Wall (`5.4 KB` in 1 bullet)** | `plugins/*/skills/cns-workflow/SKILL.md:56-57`, `GET_STARTED_PROMPT.md:56` | **CUT 75%** | **KEEP** core claim/verify/release lifecycle (`<3.8 KB`). **CUT** version-history CLI flag dump across all 4 mirrors. |
| **2. Corporate Org-Chart Sub-Agents (`+55%` tax)** | `framework/cns_autopilot_kernel.py:3450-3507`, `cns_templates/teams/*.yaml` | **GATE OFF IN `L_exec`** | **KEEP** `can_edit_code` & `allowed_write_paths` enforcement. **CUT** default 5-role SDLC / panel triggers unless `L_meta` plateau telemetry trips. |
| **2. Static Workflow Caps on Dynamic Trees** | `framework/cns_blueprints.py:54-55` (`depth=6`, `cards=40`) | **DECOUPLE** | **KEEP** `6 / 40` caps on static YAML expansion. **CUT** caps on runtime SQLite `cortex_subtasks` (`depth <= 12`, `<= 2,500` tasks). |
| **2. Micro-Tool Schema Tax (`90` tools)** | `framework/cns_mcp.py:246-308` | **ADD `primitives=7`** | **KEEP** `core=20` & `cloud_worker=14`. **ADD** opt-in 7-tool `primitives` profile for `C0` frontier leads. |
| **2. Zero-Token Hooks & Guards** | `plugins/antigravity-swarmcns/hooks/*.py` | **KEEP AS-IS** | Exemplary `$0` stdlib mechanical enforcement (`0` tokens when quiet, `<450` chars on live overlap). |
| **3. Hardcoded Model Regex & Thinking Cap** | `framework/cns_llm_router.py:2244-2245` (`_GEMINI_THINKING_MODEL_RE` + `2048`) | **DE-HARDCODE ROUTER** | **KEEP** fail-loud `truncated_max_tokens`. **REPLACE** hardcoded model-version regexes and `2048` cap with declarative config/Settings capability traits + provider-agnostic `effort: low\|medium\|high\|max` (`cns_models.py` + `cns_llm_router.py`, `*_FALLBACK` + `WARNING` only when unconfigured). |
| **3. Hidden Wall-Clock Signals** | `modules/autopilot/runners.py:216-306`, `cns_autopilot_kernel.py:3212` | **EXPOSE CLOCKS** | **ADD** `CNS_ATTEMPT_TIMEOUT_SECONDS`, `CNS_CAMPAIGN_ELAPSED_SECONDS`, and scope-clamped `spend_band` (**never** visible per-turn token countdowns). |
| **3. All-Caps Urgency Boosters (`+11%` tax)** | `framework/cns_cloud_brief.py:663-678`, `CNS_AGENT_RULES.md`, `skills/*` | **CALM PROSE** | Rewrite uppercase `IMPORTANT`/`CRITICAL`/`MANDATORY`/`FORBIDDEN` shouting as concise declarative invariants; drive rigor via API `effort`. |

**Automated Linter Ratchets (`v2.14.0`):**
- **`RL-12` in `cns check-rules [--audit-bloat] [--include-shipped]` (`framework/cns_rules_lint.py`):** Detects `RL-12a` urgency-booster density (`>= 5` or `> 3/1000` words), `RL-12b` redundant review/thinking-tag rituals, and `RL-12c` panic-inducing token countdown instructions, with `--include-shipped` ratcheting `instructions/*.md` in SwarmCNS CI.
- **`cns skills context-bill [--audit-bloat] [--max-body-bytes 8192]` (`framework/cns_skills.py:3871`):** Adds active `body_bytes` budget checks, SHA-256 mirror deduplication + drift detection across `.agents/` and `plugins/*/skills/`, and per-skill bloat scoring.

---

## 8. Verified Pre-Existing `v2.13.0` Bugs, Startup Latency & Drift Items Folded Into `v2.14.0`

Every item below was verified directly against `v2.13.0` (`a7944756`) and is folded into Stage `S1`/`S2` of `v2.14.0` so the adaptive engine builds on a rock-solid, zero-drift substrate:

1. **Unverified `PROVED` Cancels `race:<K>` Siblings (`framework/cns_cortex.py:808-817`, `cns_cortex_sync.py:1254-1269`):** `publish_fact` supersedes competing `race:<K>` semantic leases even when `verify_receipt_sha == ""`.
2. **Unverified Rank Overturn & Local Skill Admission (`framework/cns_cortex.py:926-988`, `framework/cns_skills.py:1521-1586`):** `invalidate_dead_end` lacks `rank(overturn) >= rank(original)` verification, and `admit_skill(..., local_only=True)` trusts caller booleans without checking on-disk receipt hashes.
3. **Tier-1 & Cortex SQLite Ignore `allow_plaintext_disk_index: false` (`framework/cns_scale.py:209-227, 553`, `framework/cns_cortex.py:276-288`):** Instantiates `SqliteLocalStore` with default plaintext disk indexing instead of forwarding `_projection_policy_from_cfg`.
4. **Global Cortex `next_seq` Cross-Scope Count Side-Channel (`framework/cns_cortex.py:364, 781`):** Uses one shared `meta.json` counter across all scopes, revealing `local_private` fact volume to `public` readers.
5. **Pod Heartbeat Scope Widening & 1-Bit Split Warning Leak (`framework/cns_pods.py:1203-1212, 1265-1266`):** Hardcodes `scope_id="public"` on pod heartbeats regardless of `scope_hint`, and emits `"Split epic binding(s) detected..."` via `elif split_epics_all:` to uncleared viewers.
6. **`ready_cards` Missing Default `moved_follow` Wedge (`framework/epic.py:3918, 4865`, `modules/autopilot/autopilot.py:970, 4869, 6092`, `framework/cns_site.py:6919`):** Cards depending on `status: moved` stubs wedge unless `follow` is manually passed, and `dep_done` lacks qualified `<EPIC>/<CARD>` lookup.
7. **Receipt Epic-Name vs. SHA-256 Trap on Split/Moved Evidence (`framework/cns_proof.py:988-1007`):** `parse_verify_receipt` requires `parsed_epic == expected_epic_name` without checking verified `promoted_from` lineage.
8. **Per-File `cp -c` Subprocess Storm in Worktree CoW Seeding (`framework/cns_worktree.py:2716-2739`):** Spawns one `cp` subprocess per regular file instead of single-shot directory CoW (`cp -cR` / `cp -a --reflink=auto`).
9. **Hardcoded Model Regex & `thinkingBudget: 2048` (`framework/cns_llm_router.py:2244-2245`):** Matches hardcoded `_GEMINI_THINKING_MODEL_RE` prefixes and caps thinking tokens at `2048` instead of reading declarative capability/effort settings from central config and Dashboard Settings.
10. **Legacy CLI String in Startup Cognitive Trigger (`framework/cns_autopilot_kernel.py:3488`):** Emits legacy path string in generated `blueprint apply` hint instead of canonical `cns blueprint apply`.
11. **Eager Heavy Top-Level Imports in `framework/epic.py` (`~100ms` CLI Subprocess Tax):** Deferring top-level imports of `cns_factory` (`~48ms`), `cns_reflex` (`~31ms`), `cns_autopilot_kernel` (`~15ms`), `cns_intake` (`~11ms`), and `cns_service` (`~6ms`) until invoked cuts every CLI subprocess invocation by `~100ms` across Tier 0–2 and restores `<50s` local Advanced Test Lab wall-clock runtime.
12. **Descriptive MCP Profile Count String Drift (`plugins/*/README.md`, `plugins/agent-plugin/plugin.json`, `framework/cns_control.py`, tests):** Fold descriptive MCP profile count synchronization directly into the `primitives=7` MCP profile addition in Stage `S2` so all documentation, plugin manifests, `$0` Chat Assistant answers, and test assertions update atomically once.

---

## 9. Unified `v2.14.0` Execution Plan, `$0.00` Sim-Lab Proofs & Cross-Seam Bug Hunt

Building the complete `L_meta ∘ L_exec` architecture cohesively as **`SwarmCNS v2.14.0`** eliminates throwaway patch shims and ensures every cross-layer invariant is formally proved, empirically simulated at `$0.00` LLM cost, and cross-seam audited before release.

### 9.1 Five Execution Stages (`v2.14.0`)
- **Stage `S1` (Fast CLI Startup + 10 Soundness, Privacy & Cross-Epic Seam Fixes):** Lazy-load heavy imports in `epic.py` (`~100ms` speedup); fix all 10 verified seam/privacy/CoW defects (§8 items `1–11`), backed by `RaceRollUpCommitGateMatrix.lean` (`#110`); set `post_board_message=False` default on routine Cortex facts; wire `PathRadixTrie` overlap in `autopilot.py:1022`.
- **Stage `S2` (Model-Agnostic Unhobbling, Declarative `effort`, `primitives=7` MCP & Bloat Linters):** De-hardcode model regexes/thinking caps in `cns_llm_router.py` + `cns_models.py`; expose worker-local wall-clock env vars + scope-clamped `spend_band`; add `primitives=7` MCP profile and atomically sync all descriptive MCP profile counts (§8 item `12`); slim `AGENTS.example.md`, `cns-workflow/SKILL.md` (4 mirrors), `CNS_AGENT_RULES.md`, and `cns_cloud_brief.py`; ship `RL-12` (`cns check-rules --audit-bloat --include-shipped`), `cns skills context-bill --audit-bloat`, and 1-call `cns ship-check --strict`.
- **Stage `S3` (Inner `L_exec` Engine — Safe `cns epic split`, Zero-Config Scaling, Hybrid Sub-Trees & Parallel Lean DAGs):** Multi-mount `cns epic split` + 10-boolean `EpicSplitGateMatrix.lean` (`#108`) + `CnsEpicSplitAndSurge.tla` (`#21`); `.cns-local/scale_runtime.json` Tier `0 <-> 1 <-> 2` hysteresis; DAG-wavefront `cns pod plan`; Hybrid `depth 2..12` ephemeral `cortex_subtasks` (`subgoal:*`) with 6-tuple monotonic clamping; `<1%`-ETA Split-Before-Surge virtual sub-pods + per-squad Cortex ref sharding (`DynamicSurgeCeremonyGateMatrix.lean` `#111`); parallel Lean 4 import-DAG antichain verification + `NEEDED_LEMMA` `scan_vacuity`.
- **Stage `S4` (Zero-Back-Edge `Query + Scoped Notify`, Epistemic Percolation & Outer `L_meta` Metacognition):** Per-scope subscription tries (`<= 240B` zero-prose JSON); opaque `refs/cns/live/<scope_hash>/<pod_id>/<hmac_slot_16>` shadow refs; pre-bisect `STALE_CONTRACT` merge-train eviction; cross-pod AND-OR Epistemic Falsification Percolation + `SUSPECT_HOLD` dwell + Clean-Room Public Reproducer gate (`FalsificationPercolationGateMatrix.lean` `#109`, `CnsFalsificationPercolation.tla` `#20`); empirical per-subtree ceremony calibration ($\mathcal{C}_0 \leftrightarrow \mathcal{C}_2$); live priority score $S(c)$ + targeted `StartupContextMiddleware`; roll-up-conserving empirical-Bayes Thompson/UCB bandits (`.cns-local/bandit_posteriors.json`); `spawn_stall_breaker`; and the **Impossibility & Goal-Reframing Dossier Protocol**.
- **Stage `S5` (`$0.00` Adaptive Sim-Lab / `sim-scale` Proofs, Cross-Seam Bug Hunt, 14-Locale UI/Docs & Release Gates):**
  - **Two Complementary Proof Planes (Mathematical + Empirical Digital Twin):**
    1. *Mathematical Proofs (`Lean 4 #108–#111` + `TLA+ #20–#21` with `Fixed`/`Buggy`/`IndInv`):* Exhaustively prove decision-matrix soundness, `PRIV-06` non-interference, single-mount ownership, and liveness/termination across all reachable interleavings.
    2. *`$0.00` Real-Process & 10,000-Agent Sim-Lab Proofs (`cns sim-lab --suite adaptive` + `cns sim-scale --adaptive --chaos`):* Exercise the actual Python, SQLite WAL, Git `reftable`, Lean 4 toolchain, and OS CoW implementation under deterministic seeded workloads and `SIGKILL` chaos:
       - `autopilot_lean4_proof_campaign` (**End-to-End Autopilot on a Real Lean 4 Project**, `$0.00` deterministic runner + real `lake`/`lean` kernel verification & `VerifyHarness.lean` defeq check when `lake` is installed, plus opt-in `--live-llm` mode in `examples/lean-autopilot-lab/`): Scaffolds a multi-module Lean 4 project (`ConjectureRoot.lean` + `Subgoals/` import DAG) and drives `modules/autopilot/autopilot.py` end-to-end through: (i) `NEEDED_LEMMA` `scan_vacuity` admission + locked `*Stmt.lean` SHA-256 pinning, (ii) parallel `race:3` tactic branches where an unverified `sorry` claim is blocked by `RaceRollUpCommitGateMatrix` while `RollUpDecisionNode` commits the shorter kernel-verified proof and folds the Merkle receipt, (iii) a false-premise counterexample (`¬P`) triggering AND-OR Epistemic Falsification Percolation with OR-sibling absorption and live `lean-proof` Mission Lens `⛓ kernel` / `backtracked` updates, (iv) parallel import-DAG antichain `lake build` over CoW `.lake/build`, and (v) an unprovable root conjecture (`∀ n : Nat, n + 1 = n`) emitting a verified **Impossibility & Goal-Reframing Dossier** with counterexample `n = 0`.
       - `surge_and_12_level_subtree_1000`: 1,000 virtual agents hit a `<1%`-ETA critical bottleneck -> Split-Before-Surge shifts 75% capacity across virtual sub-pods (`0` CAS failures, `0` `_cns/work/*.md` churn across 2,400 depth-10 subgoals) and commits a Merkle-folded `RollUpDecisionNode` receipt.
       - `epistemic_percolation_and_stale_contract`: Exercises `claim` (`0` cancels), oscillating `roundtrip` (`SUSPECT_HOLD` + quarantine fuse), `kernel` AND-OR percolation (OR-sibling absorption + Zero-Back-Edge `0`-bit `public`/`local_private` non-interference), and pre-bisect `STALE_CONTRACT` merge-train eviction.
       - `empirical_ceremony_and_anti_gaming_bandit`: Simulates an unknown stalling model arm (verifying 3-wave per-subtree $\mathcal{C}_0 \to \mathcal{C}_2$ upshift), a 50-way trivial sub-lemma splitter (verifying roll-up reward conservation penalizes splitting), and an unsat root goal (verifying deterministic Impossibility Dossier emission).
       - `epic_split_claim_race_and_sigkill_chaos`: Races `cns epic split` against concurrent worker `claim` subprocesses and mid-cutover `SIGKILL`, proving 100% SHA-256 receipt parity, `moved_follow` continuity, and zero split-brain claims.
       - `pod_eviction_freeze_and_disk_wipe_chaos`: Runs 3 pods against a shared upstream carrier, `SIGKILL`s and wipes Pod Beta's entire local mount/SQLite directory mid-subtree while `SIGSTOP`-freezing Pod Gamma past `TTL + 60s` skew grace and `SIGCONT`-thawing it as a zombie; verifies Pod Alpha fences both stale `pod_epoch`s (`StalePodEpochError`), recovers Pod Beta's checkpointed step tree + `cortex_subtasks` with zero lost verified progress, and finishes the campaign 100% green.
  - **Heavy-Duty Multi-Epic Cross-Seam Bug Hunt:** Run 4 parallel read-only specialist seam auditors across (1) Storage SPI / Relocate / Split / Worktree CoW seams (`EPIC_055`–`064`), (2) `PRIV-06` / Ref-Sync / Hub / Blind-Review / Action-Policy seams (`EPIC_054`, `062`, `065`, `068`), (3) Autopilot / Router / Model Composition / A2A / Control-Loop seams (`EPIC_045`, `059`, `069`), and (4) Frontier / Cortex / Merge-Train / Dashboard 14-locale RTL seams (`EPIC_063`, `066`, `067`) — fixing every `P0/P1/P2` finding with regression tests before Cold Cross-Model `@verifier` and Release Playbook Gates 0–6.
