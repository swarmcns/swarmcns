# SwarmCNS™ Platform Architecture & Capabilities Map

A complete, numbered hierarchical guide to **SwarmCNS `v2.19.1`** — **the agentic nervous system**, a breakthrough cross-platform coordination layer for AI agents and swarms — organizing every subsystem, guardrail, integration, workflow methodology, optional module, and operational handbook into one scannable tree. Lightweight core by default (Thin-Repo `runtime: cli` `<80`-line declarative footprint via `cns init` + `epic.py new -> claim -> verify -> release -> checkpoint`, zero vendored Python, full parity across all 8 modules, zero daemons, zero DBs, pure stdlib + `PyYAML`), with every advanced layer below **100% opt-in** (including progressive Tier-1 `git_indexed` and Tier-2 `federated_refs` multi-pod scaling, reversible `cns init --profile full` / `cns upgrade-profile`, or vendored air-gapped via `cns init --vendor`). Use the Table of Contents below to jump straight to any layer of the platform.

> Looking for low-level storage semantics and concurrency limits? See [docs/ARCHITECTURE.md](ARCHITECTURE.md). Looking for how SwarmCNS compares with hosted software factories, agent harnesses, and orchestration frameworks? See [docs/COMPARISON_MATRIX.md](COMPARISON_MATRIX.md).

## Table of Contents

1. [Core Git-Native State & Coordination Engine](#1-core-git-native-state--coordination-engine)
   - [1.1 Plain-File Repo State (`_cns/`, Cards, Epics, Streams & Decisions)](#11-plain-file-repo-state-_cns-cards-epics-streams--decisions)
   - [1.2 Atomic Claims, File-Scope Locks & Protected Paths](#12-atomic-claims-file-scope-locks--protected-paths)
   - [1.3 Native Linked Git Worktrees & IDE Auto-Discovery](#13-native-linked-git-worktrees--ide-auto-discovery)
   - [1.4 Time-Travel Recovery (`cns rewind`) & Negative Memory](#14-time-travel-recovery-cns-rewind--negative-memory)
   - [1.5 Onboarding (`cns init`) & Doctor Health Diagnostics (`DOC-01`..`DOC-25`)](#15-onboarding-cns-init--doctor-health-diagnostics-doc-01doc-25)
   - [1.6 Reversible Card Archive, Trash Bin & `wait-human` Gates](#16-reversible-card-archive-trash-bin--wait-human-gates)
   - [1.7 `$0` Backlog Hygiene, Dry-Run Bulk Ops, Self-Housekeeping, Weekly Digest & Dependency Checker](#17-0-backlog-hygiene-dry-run-bulk-ops-self-housekeeping-weekly-digest--dependency-checker)
2. [Multi-Agent Swarms, Metaswarms & Cross-Session Coordination](#2-multi-agent-swarms-metaswarms--cross-session-coordination)
   - [2.1 Local Metaswarms, Cross-Session Board, Ambient Discovery & `#epic` Factory Rooms](#21-local-metaswarms-cross-session-board-ambient-discovery--epic-factory-rooms)
   - [2.2 Conversation `/fork` Safety & Retry-Loop Stall Detection](#22-conversation-fork-safety--retry-loop-stall-detection)
   - [2.3 Background Swarm Chains (`cns chain`), Follow-On Ledger (`cns followon`), Sentinels & Program Orchestrator](#23-background-swarm-chains-cns-chain-follow-on-ledger-cns-followon-sentinels--program-orchestrator)
   - [2.4 Master Orchestrator & Monotonic Policy Ceilings](#24-master-orchestrator--monotonic-policy-ceilings)
   - [2.5 Multi-User Metaswarms, Hidden Git Sibling Refs & Community Portal](#25-multi-user-metaswarms-hidden-git-sibling-refs--community-portal)
   - [2.6 SwarmCNS Hub Protocol, Opt-In Client & Two-Stage OIDC CI Reporter](#26-swarmcns-hub-protocol-opt-in-client--two-stage-oidc-ci-reporter)
   - [2.7 Optional Remote Git CAS Leases (`epic.py lease`) & `$0` Wake-on-Release (`wait-card`)](#27-optional-remote-git-cas-leases-epicpy-lease--0-wake-on-release-wait-card)
   - [2.8 Progressive Hyperscale Engine, Tier-2 Multi-Pod, Shared Cortex & Merge Trains](#28-progressive-hyperscale-engine-tier-2-multi-pod-shared-cortex--merge-trains)
3. [Persistent Memory, Hybrid Recall & Reactive Triggers](#3-persistent-memory-hybrid-recall--reactive-triggers)
   - [3.1 Session Handoff (`CNS_HOME.md`, `STATE.md`, `DECISIONS.md` & `cns brief`)](#31-session-handoff-cns_homemd-statemd-decisionsmd--cns-brief)
   - [3.2 Hybrid Local Recall (`cns recall` `O(N)` GraphRAG Schema v2)](#32-hybrid-local-recall-cns-recall-on-graphrag-schema-v2)
   - [3.3 Declarative `wake_on:` Conditional Triggers & Cross-Repo Links](#33-declarative-wake_on-conditional-triggers--cross-repo-links)
   - [3.4 Git-Native Knowledge Factory (`KFL`/`DEC`) & Drift Detection](#34-git-native-knowledge-factory-kfldec--drift-detection)
4. [Verification, PR Proof Gates & Formal Assurance](#4-verification-pr-proof-gates--formal-assurance)
   - [4.1 Tamper-Evident Verify Receipts (`Owned Files SHA-256`) & Holdout Scenarios](#41-tamper-evident-verify-receipts-owned-files-sha-256--holdout-scenarios)
   - [4.2 `Verified by SwarmCNS` PR Proof Packets, Merge Confidence & Direct-Push Badges](#42-verified-by-swarmcns-pr-proof-packets-merge-confidence--direct-push-badges)
   - [4.3 Skeptic QA, Typed Personas & Cross-Model Verification (`Writer != Auditor`)](#43-skeptic-qa-typed-personas--cross-model-verification-writer--auditor)
   - [4.4 4-Layer Formal Verification Pyramid (Lean 4, TLA+, Chaos Fuzzing & AST Ratchets)](#44-4-layer-formal-verification-pyramid-lean-4-tla-chaos-fuzzing--ast-ratchets)
   - [4.5 Role-Stack Bake-Offs (`cns bakeoff`) & `$0` Digital-Twin Sim-Lab (`cns sim-lab`)](#45-role-stack-bake-offs-cns-bakeoff--0-digital-twin-sim-lab-cns-sim-lab)
   - [4.6 Opt-In Symmetric Plan/QA Gates (`cns_plan_gate.py`) & Reviewer Sandbox](#46-opt-in-symmetric-planqa-gates-cns_plan_gatepy--reviewer-sandbox)
5. [Quarantined Intake, Triage Inbox & Email Bridges](#5-quarantined-intake-triage-inbox--email-bridges)
   - [5.1 First-Class Stream #1 `Inbox` & Blind Write-Only `inbox_only` MCP](#51-first-class-stream-1-inbox--blind-write-only-inbox_only-mcp)
   - [5.2 Two-Tier Community & Support Control Plane (`support@swarmcns.ai` & Email Bridges)](#52-two-tier-community--support-control-plane-supportswarmcnsai--email-bridges)
   - [5.3 Outbound Reply Gate, Owner Email-to-CoS, Cross-Platform `cns service` & `--watch-inbox`](#53-outbound-reply-gate-owner-email-to-cos-cross-platform-cns-service----watch-inbox)
6. [Opt-In Autopilot v2, Policy Studio, AI Constitution & Causal Rollback](#6-opt-in-autopilot-v2-policy-studio-ai-constitution--causal-rollback)
   - [6.1 Default SwarmCNS AI Constitution (`Layer 0.5`), Policy Studio & `L0..L4` Envelope](#61-default-swarmcns-ai-constitution-layer-05-policy-studio--l0l4-envelope)
   - [6.2 Autopilot v2 (`3A–3D`), 4-Phase Journal, Periodic Status Digests & `<= 5s` Global Kill-Switch](#62-autopilot-v2-3a3d-4-phase-journal-periodic-status-digests---5s-global-kill-switch)
   - [6.3 Blocking `DEC-*` Decisions, Causal Rollback & Closed-Loop Authority](#63-blocking-dec--decisions-causal-rollback--closed-loop-authority)
   - [6.4 `$0` Reactive Reflexes, Admitted Skills, Sandboxed Methodologies & `cns_factory.yaml`](#64-0-reactive-reflexes-admitted-skills-sandboxed-methodologies--cns_factoryyaml)
7. [Dashboard, Terminal Control Room & Empirical FinOps](#7-dashboard-terminal-control-room--empirical-finops)
   - [7.1 Zero-CDN 14-Language RTL Dashboard & Multi-Repo Portfolio Mode](#71-zero-cdn-14-language-rtl-dashboard--multi-repo-portfolio-mode)
   - [7.2 Rolling Phased Chat & 4-Tier Hybrid Dashboard Chat](#72-rolling-phased-chat--4-tier-hybrid-dashboard-chat)
   - [7.3 Terminal Control Room (`cns top`) & Build Replays (`cns replay`)](#73-terminal-control-room-cns-top--build-replays-cns-replay)
   - [7.4 Empirical FinOps Ledger, OTLP Receiver & Cost-Per-Card Leaderboards](#74-empirical-finops-ledger-otlp-receiver--cost-per-card-leaderboards)
8. [IDE, Protocol, Tracker & Automation Integrations](#8-ide-protocol-tracker--automation-integrations)
   - [8.1 Native MCP Server (`97` Tools, `8` Profiles, Loopback HTTP MCP, `cns mcp setup` & `16` Presets)](#81-native-mcp-server-97-tools-8-profiles-loopback-http-mcp-cns-mcp-setup--16-presets)
   - [8.2 Native Agent Client Protocol (`cns acp serve`)](#82-native-agent-client-protocol-cns-acp-serve)
   - [8.3 Official IDE Plugins & `17` Native `/cns*` Slash Commands (`/cns-autopilot`, `/cns-flow`, `/cns-panel`, `/cns-govern`)](#83-official-ide-plugins--17-native-cns-slash-commands-cns-autopilot-cns-flow-cns-panel-cns-govern)
   - [8.4 GitHub Bridge, Selective Trackers, Governed OpenAPI 3.x Bridge, Upstream Drift Radar, Observability & Signed Webhooks](#84-github-bridge-selective-trackers-governed-openapi-3x-bridge-upstream-drift-radar-observability--signed-webhooks)
9. [Composable Optional Modules (`modules/`)](#9-composable-optional-modules-modules)
   - [9.1 Software Delivery (`autopilot`, `releases`, `github_bridge`, `trackers`)](#91-software-delivery-autopilot-releases-github_bridge-trackers)
   - [9.2 Research, Formal Math & AutoResearch (`theory`, `lean`, `experiments`)](#92-research-formal-math--autoresearch-theory-lean-experiments)
   - [9.3 Non-Code Operations & Custom Modules (`ops` & Authoring API)](#93-non-code-operations--custom-modules-ops--authoring-api)
10. [Full-Lifecycle Methodologies, Templates & Loop Blueprints](#10-full-lifecycle-methodologies-templates--loop-blueprints)
    - [10.1 Rigorous Design Methodology (`/cns-design`) & Adversarial Crucibles](#101-rigorous-design-methodology-cns-design--adversarial-crucibles)
    - [10.2 Hot-Path Profiling & Language-Agnostic Speedup Methodology](#102-hot-path-profiling--language-agnostic-speedup-methodology)
    - [10.3 Customizable Release Playbooks, Formal QA & SRE Incident Ops](#103-customizable-release-playbooks-formal-qa--sre-incident-ops)
    - [10.4 `28` Card Templates, `9` Mandate Templates, `24` Blueprints & UI Highlight Decks](#104-28-card-templates-9-mandate-templates-24-blueprints--ui-highlight-decks)
    - [10.5 4-Layer Opt-In Stack: `13` Personas, `5` Named Teams, Hybrid Panels & Composable Workflows](#105-4-layer-opt-in-stack-13-personas-5-named-teams-hybrid-panels--composable-workflows)
11. [Security, Zero-Trust Sandboxing, Privacy & Governance](#11-security-zero-trust-sandboxing-privacy--governance)
    - [11.1 Out-of-Repo Trusted Runtime (`~/.cns/trusted/`) & Supply-Chain Verification](#111-out-of-repo-trusted-runtime-cnstrusted--supply-chain-verification)
    - [11.2 Asymmetric OCI Sandboxes, Cloud Workers & 24h Quotas](#112-asymmetric-oci-sandboxes-cloud-workers--24h-quotas)
    - [11.3 Posture-Aware Privacy, Confidential-Split (`PRIV-06`), 5-Plane `audit-public` & 4-Layer Rule Linter](#113-posture-aware-privacy-confidential-split-priv-06-5-plane-audit-public--4-layer-rule-linter)
    - [11.4 Worktree Race Mode, Merge Audit & Herdr Ecosystem](#114-worktree-race-mode-merge-audit--herdr-ecosystem)

---

## 1. Core Git-Native State & Coordination Engine

SwarmCNS stores all authoritative project state in plain Git-versioned Markdown and YAML files — requiring zero databases, zero background daemons, and zero cloud accounts.

### 1.1 Plain-File Repo State (`_cns/`, Cards, Epics, Streams & Decisions)

Every epic lives in its own directory (`specs/EPIC_<EEE>_<XXX>/_cns/`) containing authoritative work cards (`work/<ID>.md`), append-only architecture decisions (`DECISIONS.md`), charter (`EPIC.md`), plan (`PLAN.md`), owner directives (`OWNER_INBOX.md`), and mechanically regenerated views (`STATE.md`, `generated/LEDGER.md`, `generated/DAG.md`). Multi-epic work organizes cleanly into named **Streams** configured under `streams:` in `cns/cns_repo_config.yaml` (and gitignored `.cns-local/cns_local_streams.yaml`), with atomic single-file writes (`framework/_atomic.py`: `mkstemp` + `fsync` + `os.replace`), cross-IDE `PreToolUse` mechanical card-creation protection (`plugins/antigravity-swarmcns/hooks/cns_card_guard.py`), policy-driven idempotent stream enrichment (`stream_settings.<stream>.enrichment`), `$0` `epic.py new --auto-link`, and optional Gherkin (`Given/When/Then`) acceptance criteria (`epic.py new --ac-format gherkin`).

Substrate storage interfaces live in `framework/cns_storage.py` (pure stdlib, zero import-time DB or plugin overhead), defining canonical `ObjRef` URIs (`cns://<backend>/<mount>/<logical_key>`), fail-closed `ScopeId` normalization and `ScopeLattice`, tamper-evident `ViewerContext`, typed 3-state `ReadResult` (`Readable | Redacted | Locked`), `ArtifactStoreProvider`, `validate_single_authoritative_mount_per_epic()`, and `StoreRegistry` with `_cns`/`_eos` dual-read path mapping, backed by the default zero-overhead `git_plain` reference adapter (`framework/cns_storage_git.py`, `GitPlainStore`), the external-repo `companion_git` reference adapter (`framework/cns_storage_companion_git.py`, `CompanionGitStore`, stripped-env Git runner, mount-boundary/symlink containment, and companion Lease/Snapshot/ChangeSet providers), and the zero-dependency non-Git `sqlite_local` reference adapter (`framework/cns_storage_sqlite.py`, `SqliteLocalStore`, 3-DB WAL split `state.sqlite`/`leases.sqlite`/`board.sqlite` with `0o600` + `O_NOFOLLOW` hardening, server-clock TTL leases via `CAST(strftime('%s', 'now') AS INTEGER)`, immutable `pre_claim_snapshots`, and monotonic `rev-<n>` revision ledger). Lease, snapshot, change-set, and workspace capability contracts live in `framework/cns_storage_leases.py` (`LeaseProvider`, `SnapshotProvider`, `ChangeSetProvider`, `LockKind` dispatch, `WorkspaceCapabilities`, mount-scoped `owns_refs` overlap helpers, `acquire_multi_mount_mutexes()`, the 256-state `evaluate_multi_mount_lease_gate()`, and Git/remote/store-backed adapters). Per-scope isolated SQLite FTS5 recall shards live in `framework/cns_recall_shards.py` (`OpaqueShardStore`, `StoreBackedOpaqueShardStore`, `RecallShardProvider`, `SqliteRecallShardProvider`, scope-invariant RRF fusion, visible-only `epic_index` aggregation, and dual Python 3.11+ binary / Python 3.10 `gzip_bundle` lazy-FTS5 persistence). Backend-agnostic exported `source_id` freshness resolution lives in `framework/cns_source_resolve.py` (`ParsedSourceId`, `parse_source_id()`, `resolve_source_id()`, `cns resolve`, MCP `cns_resolve_source_id`), returning fail-closed oracle-resistant verdicts (`current | stale | superseded | locked | unknown`) across `git_plain`, `companion_git`, and `sqlite_local` (`rev-<n>`) mounts with count-only visible-ref deltas and zero hidden-scope leakage. Full Storage SPI parity across core hubs and all workflow, hygiene, and outer-loop modules (`intake`, `routing`, `bulk`, `review`, `human_wait`, `triggers`, `blueprints`, `hygiene`, `gc`, `housekeep`, `digest`, `rollback`, `chain`, `bakeoff`, `autopilot_kernel`, `reflex`, `cross_repo`, `init`, `publish_audit`) keeps `_LEGACY_RAW_IO_DEBT = 0` and `_LEGACY_ATOMIC_DEBT = 0` in `scripts/check_cns_invariants.py`, with graceful `non_git_mount` fail-closed handling and zero `git` subprocess calls on `sqlite_local`. Storage Substrate SPI v1.2 adds safe 4-phase authoritative mount relocation (`framework/cns_storage_relocate.py`, `cns storage relocate --to-mount`, `MountRelocationGateMatrix.lean` `#106`) and read-only `ProjectionSinkProvider` (`register_projection_sinks`). Monotonic governance, tri-state validation, and touched-scope decidability live in `framework/cns_storage_governance.py` (`PrivacyGateProvider`, `CorePrivacyGateProvider`, `compose_privacy_gate_providers()`, `ValidateProvider`, `CoreValidateProvider`, `compose_validate_providers()`, `Coverage` with default `locked_skipped_artifacts=None`, `BoundaryClosureResult`, `compute_boundary_closure()`, and the 256-state `evaluate_tristate_validation_gate()` enforcing strict `2 (ERROR) > 1 (FAIL) > 3 (INCOMPLETE) > 0 (PASS)` precedence across `validate`, `check-pr`, and `preflight`).

- **Learn more:** [Vocabulary](VOCABULARY.md) · [User Guide](USER_GUIDE.md) · [Architecture](ARCHITECTURE.md)

### 1.2 Atomic Claims, File-Scope Locks & Protected Paths

Before any agent edits code, it claims a card via `epic.py claim` under advisory POSIX `flock`. SwarmCNS enforces strict monotonic `claim_epoch` counters, TTL claim leases, overlapping `owns_paths` rejection (preventing silent file clobbering across parallel agents, with optional `shared_additive_paths` warnings + safe pluggable merge-driver hooks for append-only hub files), optional `reads_paths` contract-dependency hashing (`Reads Files SHA-256`) + human-only opt-in `cns stale --rerun` (`StaleRerunGateMatrix.lean` `#76`), Two-Tier Batch & Cross-Epic Preflight Coherence (`framework/cns_preflight.py`, `cns preflight`, MCP `cns_preflight_check`, `< 200 ms` Tier 1 Light default ON, `PreflightCoherenceGateMatrix.lean` `#74`), and non-bypassable `security.protected_paths` (requiring explicit human approval).

- **Learn more:** [Local Metaswarm Handbook](handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Architecture §2](ARCHITECTURE.md#2-atomic-persistence-concurrency--filesystem-boundaries)

### 1.3 Native Linked Git Worktrees & IDE Auto-Discovery

`epic.py claim --worktree` and `epic.py worktree` manage isolated sibling Git worktrees while routing `_cns/` and `.cns-board/` cleanly back to the primary checkout via `git rev-parse --git-common-dir`, with opt-in Copy-on-Write (`worktree.clone_mode: cow` + `seed_from`, `WorktreeCowSeedGateMatrix.lean` `#75`) worktree seeding on APFS/XFS/btrfs. Auto-discovery recognizes worktrees created natively by Antigravity, Claude Code, Cursor, and Devin; `worktree gc` defaults safely to `--dry-run`; dirty reclaim snapshots record structured `v2` provenance (`previous_owner`, `reclaimed_by`, `liveness_status`, `last_verify_passed`, `head_sha`) with Keep/Discard triage (`cns diff --triage`, `POST /api/card/dirty-diff/triage`).

- **Learn more:** [Native Git Worktrees, IDE Interop & `cns rewind` Handbook](handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)

### 1.4 Time-Travel Recovery (`cns rewind`) & Negative Memory

Before claiming a card, SwarmCNS pins a lightweight Git snapshot (`refs/eos/pre-claim/...`). If an agent wanders down a dead end, `epic.py rewind` archives the full failed patch into gitignored `.cns-local/attempts/` (`0600`), resets cleanly without blind `git clean -fd`, and records secret-safe **Negative Memory** on the card so the next agent never repeats the failed approach.

- **Learn more:** [Worktree & `cns rewind` Handbook](handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [Incident & Recovery Runbook](handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md)

### 1.5 Onboarding (`cns init`) & Doctor Health Diagnostics (`DOC-01`..`DOC-25`)

New repositories onboard in under 60 seconds with the **Thin-Repo default** (`runtime: cli`, `<80` lines across 4 Apache-2.0 / user-owned files, zero vendored Python, zero `CNS_MANIFEST.json`, full capability parity across all 8 modules via `swarmcns_pkg/_modules/`, quoted `min_cns_version: "2.8.0"` skew guard, context-local `bind_repo_root()`, ancestor-walking launcher isolation, opt-in `--with-starter` and `--vendor` air-gapped mode), read-only X-Ray analysis (`uvx swarmcns init --dry-run`), **consent-first zero-diff `cns join`** (`framework/cns_join.py`, `JoinConsentGateMatrix.lean` `#87`, pure-Python trust check before any Git subprocess, unignored fallback to `~/.cns/repos/<sha>/`, live fenced peer/lock/ready summary), **Light vs. Full adoption profiles** (`cns init --profile light|full`, reversible `cns upgrade-profile full|light --dry-run|--apply`), quiet dismissible anti-nagging JIT discovery hints (`cns hints list|dismiss|reset`, coordinated with 1-line cross-model `Writer != Auditor` discoverability in `cns init` & `cns doctor`), multi-language profiler hints, **Purpose Setup Wizard** (`cns init --purpose coding,lean,research,ops|all`, `cns init --wizard`, `--scaffold-action-policy`, reconfigurable via Settings → General → Repo Purpose), strict `[y/N]` opt-in background service consent (`cns service`), and optional starter-epic installation via `scripts/install.py --with-starter`, plus `< 3s` 1-call fast-path card creation (`epic.py new --private --auto-id` / `--batch-json`) backed by pure-stdlib YAML fallback (`framework/cns_yaml_fallback.py`). `epic.py doctor` runs **25 automated health checks** (`DOC-01`..`DOC-25`), including `repo_posture`/pin/fallback health (`DOC-11`), `PRIV-05` deduplicated cleanly to `DOC-19`, stale backlog reconciliation, plugin drift checks, TOCTOU-hardened stale Git lockfile remediation (`DOC-18`, `--fix-stale-locks`), silent-when-unconfigured governance hygiene (`DOC-19`), legacy EOS path migration (`DOC-20`, `--fix-legacy-paths`), non-destructive shipped-card closeout drift (`DOC-21`, `cns gc --shipped`), unmerged local Git branch pre-push audits (`DOC-22`), unexpanded `~/` IDE MCP path detection (`DOC-23`), cloud/MCP config raw-secret & `cns_mcp_*` token hygiene across 18 repo and user-home paths (`DOC-24`, zero false positives on env-var placeholders), and info-only **Scale & Workload Advisor** (`DOC-25`, surfacing threshold advisories plus pinned `runtime_python` & sanitized `extension_diagnostics`), plus opt-in `cns doctor --fix` safe auto-fixes (legacy v1.x framework pruning, managed `<!-- cns:start/end -->` rule block refresh, and FinOps model repricing).

- **Learn more:** [Quick Start](../QUICKSTART.md) · [Installation Guide](INSTALLATION.md) · [Adopting an Existing Repo Handbook](handbooks/ADOPTING_EXISTING_REPO_HANDBOOK.md)

### 1.6 Reversible Card Archive, Trash Bin & `wait-human` Gates

`framework/cns_card_lifecycle.py` supports reversible `cns archive` / `unarchive` (`_cns/archive/`) and `cns trash` / `restore` (`_cns/trash/`) with 10-second Dashboard Trash/Archive Toast **Undo**, while reserving `cns purge --confirm-purge` strictly for local human CLI and protecting `done`/verified/`BUG`/audit cards (`CardArchiveTrashGateMatrix.lean`). `framework/cns_human_wait.py` (`cns wait-human` / `resume-human`) pauses wall-minute budget clocks and exempts human-gated cards from stall reclaim (`HumanWaitGateMatrix.lean`), and `IDE-33` budget reclaim auto-resolves deduplicated `[Budget Escalation]` Owner Inbox entries on clean reclaim.

- **Learn more:** [Autonomous Project Lifecycle Handbook](handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)

### 1.7 `$0` Backlog Hygiene, Dry-Run Bulk Ops, Self-Housekeeping, Weekly Digest & Dependency Checker

- **Offline Backlog Hygiene (`framework/cns_hygiene.py`, `epic.py backlog hygiene --strict`):** Scans for duplicates, staleness, placeholders, broken DAGs, Gherkin AC checks, and readiness scores at `$0` token cost with strict `PRIV-06` disjoint partitioning (`private_findings`).
- **Safe Dry-Run-By-Default Bulk Ops (`framework/cns_bulk.py`, `epic.py bulk`):** Previews matched filters and card diffs by default (`--apply` required to write), skips actively claimed cards, preserves `## History` and `evidence_hashes`, and refuses `done`/`moved` status bypasses.
- **`$0` Weekly & Local-Only Strategy Digest (`framework/cns_digest.py`, `epic.py digest`):** Generates `PRIV-06`-safe weekly maintainer digests, merged-PR/rewind negative-memory lessons (`--weekly`, `--lessons`, optional `--summarize`), and pull-based bounded-token Strategy Briefs (`--strategy [--write]` strictly local-only at `0o600` `.cns-local/STRATEGY_BRIEF.md`, mechanically blocked from tracked paths on `public` / `private_may_publish` repos).
- **Offline-First Dependency & OSV Security Checker (`framework/cns_deps.py`, `epic.py deps check`):** Audits imports, lockfiles, pins, deprecated SDKs, `blocked_versions`, and opt-in OSV advisories (`--check-advisories` via `cns_remote_transport.py`).
- **Non-Destructive Shipped-Card Closeout & GC (`framework/cns_gc.py`, `cns gc --shipped`, `DOC-21`):** Detects and cleanly closes unclosed shipped epics, open release-gate cards on shipped tags, and open linked shipped/`public_ref` cards (`--dry-run` default, `--apply` transitions statuses and checkpoints epics with **zero file deletions**).
- **Opt-In `$0` Self-Housekeeping (`framework/cns_housekeep.py`, `cns housekeep`, `HousekeepActionGateMatrix.lean` `#65`):** Off by default (`housekeeping.enabled: false`, clamped by `master_policy.yaml`), enforcing a **`576`-state** Lean 4–verified 3-Tier action gate (Tier 1 `auto_do`: `close_shipped` + `prune_stale_board` + `warm_indexes`; Tier 2 `auto_card`: deduped `fast_filed` intake cards via `housekeep_fingerprint`; Tier 3 `escalate`: owner-only doctor/policy findings) with anti-thrash cooldown/signature skipping, `PRIV-06` exclusion, `.cns-local/housekeep.lock`, opt-in boundary hooks (`post_checkpoint`, `post_gc`, `post_wave`, `periodic`), and **zero deletions**.

- **Learn more:** [Workflows, Teams, Personas & Panels Handbook](handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Quality Gates, Remote Leases & Fork Mode Handbook](handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## 2. Multi-Agent Swarms, Metaswarms & Cross-Session Coordination

SwarmCNS coordinates heterogeneous agents across separate IDE tabs, CLI terminals, background swarms, and teammates' machines without requiring them to share one vendor runtime.

### 2.1 Local Metaswarms, Cross-Session Board, Ambient Discovery & `#epic` Factory Rooms

Multiple tools (Antigravity `/swarm`, Claude Code, Codex, Cursor, Gemini CLI, OpenClaw) coordinate simultaneously through the local gitignored Cross-Session Board (`.cns-board/`), supporting `@mentions`, direct-to-human escalation badges with explicit read/unread acknowledgment, and live per-epic **`#epic` Factory Rooms** in the Dashboard. Alongside explicit board posts, **`framework/cns_ambient.py`** (`cns ambient`) and the pure-stdlib `cns_edit_guard.py` `PreToolUse` hook provide **Ambient Cross-Chat Discovery & Single-Spokesperson Conflict Arbitration** (`AmbientConflictGateMatrix.lean` `#66` `128` states, `CnsAmbientConflictArbiter.tla`): zero-noise when solo, automatic peer-overlap negotiation on shared paths, deterministic single-spokesperson escalation so only one chat asks the user, and Answer-Anywhere resolution (`cns ambient answer`, MCP `cns_ambient_conflict_resolve`, or Dashboard `POST /api/ambient/resolve`) that unblocks all peers simultaneously.

- **Learn more:** [Local Metaswarm Handbook](handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Power Workflows Handbook](handbooks/POWER_WORKFLOWS_HANDBOOK.md)

### 2.2 Conversation `/fork` Safety & Retry-Loop Stall Detection

When a developer forks an active chat or IDE session, SwarmCNS tracks live agent presence and throws `ForkedSessionError` if a forked session attempts to hijack a parent-claimed card. Transcript retry-loop stall detection automatically surfaces agents caught repeating failing commands.

- **Learn more:** [Local Metaswarm Handbook](handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Incident & Recovery Runbook](handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md)

### 2.3 Background Swarm Chains (`cns chain`), Follow-On Ledger (`cns followon`), Sentinels & Program Orchestrator

- **Single-Orchestrator Background Swarm Chains (`framework/cns_chain.py`, `cns chain`):** Run multi-stream / multi-wave DAG chains from **one Orchestrator chat** (`cns chain plan|approve|tick|start|watch|status|cancel|setup`). Dry-run by default (`--save`), SHA-256 TOCTOU approved (`0o600` `.cns-local/chains/<id>.approved.json`), dispatched via a pure-stdlib Python trampoline (`_run-stream`) with exclusive `fcntl.flock` `.pidlock` in isolated `cns_worktree` checkouts and `$0` OS sidecar (`cns_service.py` `AbandonProcessGroup: True` / `KillMode=process`), across 3-tier IDE adapters (`claude`, `codex`, `gemini`, `cursor-agent`, `opencode`, `print_only`; opt-in Antigravity `mode: chats`; honest `notify_only`), with `<= 5s` PGID cancel/kill-switch (`ChainLaunchGateMatrix.lean` `#68`, `CnsChainFollowOnLifecycle.tla` `#13`).
- **Durable Structured Follow-On Ledger (`framework/cns_followon.py`, `cns followon`):** Captures `explicit | implied | bug | decision` items in `0o600` `.cns-board/followons.json` (with FIFO `.cns-local/followons_archive.jsonl`, SHA-256 dedup, untrusted harvester allowlisting, and monotonic `PRIV-06` visibility) shared across Single Orchestrator Chat (`cns_overview`), the 14-locale Dashboard Chains & Follow-Ons cockpit + Attention badge, Autopilot v2 (`modules/autopilot/`), and MCP (`FollowOnTriageGateMatrix.lean` `#69`).
- **Unified Next-Batch Triage Audit & Working-Note Review Provenance (`framework/cns_backlog.py`, `framework/cns_review.py`, `cns next`, `cns review`):** `$0` offline `cns next` (`cns backlog next`, MCP `cns_next_batch`) aggregates quarantined intake, fast-filed cards, open follow-ons, closeouts, drafts/blockers, and ready work into fail-closed Tier-1/2/3 Autopilot policy tiers (`NextBatchPolicyGateMatrix.lean` `#72`), while `framework/cns_review.py` adds explicit `draft | reviewed` provenance (`cns new --draft`, `cns review` self-review guard + post-edit drift demotion, `cns recall --reviewed-only`, `ReviewStatusGateMatrix.lean` `#71`).
- **Swarm Chaining Sentinels & Program Orchestrator (`--role program-lead`):** Crash-safe **Swarm Chaining Sentinels** (`.cns-board/sentinels/`) let multi-wave overnight runs wait cleanly until upstream commits pass CI before launching downstream waves. An optional read-only `--role program-lead` Program Orchestrator supervises `>= 2` concurrent swarms using zero-token `board watch --wake-on-message` and `--to-epic` steering.

- **Learn more:** [Local Metaswarm Handbook](handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Background Services Handbook](handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md) · [Program Orchestrator Handbook](handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)

### 2.4 Master Orchestrator & Monotonic Policy Ceilings

`framework/cns_orchestrator.py` provides a pure-stdlib outer-loop Watchdog, deterministic conflict adjudicator, and Skeptic QA auditor. Policy inheritance is strictly monotonic (**Master `~/.cns/master_policy.yaml` -> Parent -> Project**): no repo config can weaken a global safety lock, and Root Human Escapes remain unconditionally non-delegable.

- **Learn more:** [Metaswarm Master Orchestrator Handbook](handbooks/METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md)

### 2.5 Multi-User Metaswarms, Hidden Git Sibling Refs & Community Portal

Distributed teams synchronize board state over hidden Git sibling refs (`refs/eos/board`, `refs/eos/users/<handle>`, and `refs/eos/control`) with optional SSH signature verification, 10-minute expiring invites (`team invite` / `team join`), role moderation, and zero-PII public progress exports (`site export-public --with-embed`) plus zero-CDN `<cns-progress-map>` web components.

- **Learn more:** [Multi-User Metaswarm Admin Handbook](handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [Community Swarm Portal Handbook](handbooks/COMMUNITY_SWARM_PORTAL_HANDBOOK.md) · [SwarmCNS Hub & Swarm Duels Handbook](handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)

### 2.6 SwarmCNS Hub Protocol, Opt-In Client & Two-Stage OIDC CI Reporter

`framework/cns_hub.py` provides zero-network offline validation for declarative `cns/hub.yaml` manifests (`docs/schemas/hub-protocol-v1.schema.json`), `PRIV-06`-scrubbed public submission bundles, and six finite gate evaluators exported to Lean 4 (`HubManifestPolicyGateMatrix`, `HubSubmissionExportGateMatrix`, `HubDuelEligibilityGateMatrix`, `HubJoinSandboxGateMatrix`, `HubOracleCredibilityGateMatrix`, `HubAutoMergeGateMatrix`). `framework/cns_hub_client.py` provides the opt-in SSRF-pinned HTTPS client used strictly by explicit `cns hub` and `cns join --hub` commands (routing through `_PinnedSSRFHTTPSHandler`, fencing remote strings in `<untrusted_hub_*>` tags, and defaulting untrusted joins to `--sandbox`). The Apache-2.0 `actions/cns-hub-report/` Action and `examples/ci/cns-hub-report.yml` workflow provide fork-safe two-stage OIDC attestation reporting with `actions/attest-build-provenance` and atomic CAS squash-merge pinning.

### 2.7 Optional Remote Git CAS Leases (`epic.py lease`) & `$0` Wake-on-Release (`wait-card`)

- **Remote Git CAS Leases & Auto `refs/cns/*` Sync (`framework/cns_remote_leases.py`):** Thin-Repo `cns init` writes `sync.auto_refs: true` (omitted default remains `false` for legacy/offline repos) over canonical `refs/cns/*` with explicit `refs/eos/*` dual-read, batched `O(1)` `list_remote_leases_batched()` fetching into `refs/cns/_cache/leases/*`, cross-card `owns_paths` collision refusal, 60s clock-skew grace (`InvNoPrematureSkewSteal` in `CnsRemoteCasLease.tla`), zero-retry fork read-only fallback (`0o600` `.cns-board/sync_state.json`), and queued failed releases (`.cns-board/pending_lease_ops.jsonl`). Explicit `epic.py lease acquire|renew|release|revoke|status|verify` publishes atomic compare-and-swap JSON leases via `git push --force-with-lease` with strictly monotonic positive `fencing_token` checks and human-only `revoke` (`RemoteCasLeaseGateMatrix.lean` `#61`, `CnsRemoteCasLease.tla`).
- **`$0` Wake-on-Release (`epic.py wait-card`, `board watch --wake-on-release`):** `release`, `reclaim`, and unblocking `done` transitions append compact metadata-only `card_freed` / `card_unblocked` events to `.cns-board/events.jsonl` so parked agents wake via `$0` `os.stat()` polling (`exit 14`) without LLM polling loops, holding automatically while an active rebase, merge, or cherry-pick is in progress in the caller's worktree (`--ignore-git-op` to override).

- **Learn more:** [Quality Gates, Remote Leases & Fork Mode Handbook](handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md) · [Local Metaswarm Handbook](handbooks/LOCAL_METASWARM_HANDBOOK.md)

### 2.8 Progressive Hyperscale Engine, Tier-2 Multi-Pod, Shared Cortex & Merge Trains

Eleven pure-stdlib modules keep Tier 0 (`git_plain`, 1–20 agents) zero-SQLite and zero-daemon by default while unlocking opt-in Tier 1 (`git_indexed`, 20–1,000 agents) and Tier 2 Multi-Pod (`federated_refs`, 1,000–10,000+ agents) with **zero artificial agent-count caps**: `framework/cns_scale.py` (`cns scale`, `cns index rebuild`, 3-DB WAL + `O_APPEND` card event shards), `framework/cns_path_trie.py` (Segment Radix Trie & static-prefix glob bucket across `path`, `symbol`, `subgoal`, and `approach`), `framework/cns_board_digest.py` (`$0` `PRIV-06`-partitioned `cns board digest` across `worker`/`squad`/`area`/`domain`/`program` budgets), `framework/cns_cortex.py` & `framework/cns_cortex_sync.py` (`cns cortex` Shared Cortex Blackboard, semantic exclusive/`race:<K>` leases, `<10ms` Hebbian recall, cross-pod `refs/cns/cortex/*` & SSRF-allowlisted HTTP delta sync with `card_superseded` cancellation), `framework/cns_merge_train.py` (`cns merge-train` speculative `git merge-tree --write-tree` batches with `O(log B)` bisection and atomic CAS), `framework/cns_multipod.py` (Git-native `reftable`/`commit-graph`/`multi-pack-index` bare mirrors, tiered `Squad -> Area -> main` merge trains, 5-tier `depth=4` topology, `cns_pods.py`: `cns pod plan|bootstrap|doctor|drain|rebalance`, `PodLifecycleGateMatrix.lean` `#107`, Settings → General → Scaling & Pods, and `/api/fleet/pods` + `/api/fleet/control`), `framework/cns_remote_lease_provider.py` (`GitRefLeaseProvider`, `HttpLeaseProvider`), `framework/cns_board_relay.py` (`GitRefBoardTransport`, `HttpBoardRelayTransport`), `framework/cns_hyperscale_gates.py` (pure finite decision gates matching Lean 4 `#96`–`#100`), and `framework/cns_sim_scale.py` (`$0.00` 3-tier `cns sim-scale` with `--chaos`). Open Tier-2 protocols **`LeaseProviderSPI`**, **`BoardTransportSPI`**, and **`CortexSyncSPI`** enable pluggable remote backends without modifying core code.

- **Learn more:** [Hyperscale Swarms & Self-Hosting Scaling Handbook](handbooks/HYPERSCALE_SWARMS_HANDBOOK.md) · [Architecture](ARCHITECTURE.md)

[↑ Back to Top](#table-of-contents)

---

## 3. Persistent Memory, Hybrid Recall & Reactive Triggers

SwarmCNS eliminates agent amnesia and context rot by anchoring institutional memory in Git alongside fast local full-text and graph retrieval.

### 3.1 Session Handoff (`CNS_HOME.md`, `STATE.md`, `DECISIONS.md` & `cns brief`)

Every new session rehydrates deterministically from `specs/CNS_HOME.md`, `_cns/STATE.md`, append-only `_cns/DECISIONS.md`, and `epic.py brief <CARD>` — delivering exact acceptance criteria, cited decisions, and prior Negative Memory in seconds without re-reading stale chat transcripts.

- **Learn more:** [SwarmCNS Best Practices Handbook](handbooks/CNS_BEST_PRACTICES_HANDBOOK.md) · [User Guide](USER_GUIDE.md)

### 3.2 Hybrid Local Recall (`cns recall` `O(N)` GraphRAG Schema v2)

`epic.py recall` searches shipped cards, standing decisions, Negative Memory, and specs using a local-only `.cns-local/recall_index.sqlite` (`SCHEMA_VERSION = 2`, `0600`, `O_NOFOLLOW`) with `O(N)` inverted path-bucket edge indexing, strictly partitioned `fts_public`/`doc_chunks` vs. `fts_private`/`doc_chunks_private` tables, pre-redirection `is_private = 0` stripping, weighted bounded PPR, `ResultsLedger` tombstone salience, `--graph-weight`, 45-day recency decay, opt-in loopback-only embeddings, and opt-in `PRIV-06` / `ScopeLattice` observational memory consolidation (`cns recall --consolidate`, opaque-shard routing on `allow_plaintext_disk_index=False` mounts).

- **Learn more:** [Knowledge Factory Handbook](handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Hybrid Recall, `wake_on:` Triggers, Bake-Offs & Sim-Lab Handbook](handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)

### 3.3 Declarative `wake_on:` Conditional Triggers & Cross-Repo Links

Deferred or parked cards can declare read-only `wake_on:` conditions (`date`, `epic_complete`, `card_done`, `git_tag`, `sentinel_ready`) evaluated passively at `$0` LLM cost (`DOC-16`, `Wake to Todo` / `Snooze 7d`). Multi-repo teams can also declare `<repo-slug>:<CARD_ID>` links and slug-validated `related_repos` catalogs (`cns_repo_config.yaml` and `.cns-local/related_repos.yaml`, `epic.py deps list`) via `framework/cns_cross_repo.py` (`~/.cns/repos.yaml`, cycle/depth validation, and `CrossRepoLinkGateMatrix.lean` privacy redaction).

- **Learn more:** [Knowledge Factory Handbook](handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Hybrid Recall, `wake_on:` Triggers, Bake-Offs & Sim-Lab Handbook](handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)

### 3.4 Git-Native Knowledge Factory (`KFL`/`DEC`) & Drift Detection

Curate *Skills* (Layer-1 immutable), *Domain Knowledge*, and *Data Access* (`visibility: private` fail-closed) under stage `KFL` using `knowledge-card` / `knowledge-flag` templates and the `knowledge-curator-loop` blueprint (`cns knowledge check|flag|impact`). `framework/knowledge.py`, `audit_state.py`, and `epic.py snapshot` build sharded lexical inventories across local repositories and flag stale claims (`NEEDS_REVIEW`).

- **Learn more:** [Knowledge Factory Handbook](handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Architecture §1](ARCHITECTURE.md#1-system-overview--record-ownership) · [Knowledge Base & Non-Code Handbook](handbooks/KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## 4. Verification, PR Proof Gates & Formal Assurance

In SwarmCNS, "done" is a cryptographically pinned receipt — never an agent's self-reported assertion.

### 4.1 Tamper-Evident Verify Receipts (`Owned Files SHA-256`) & Holdout Scenarios

`epic.py verify` executes the verification command, records exit code, command argv, Git `HEAD`, and deterministic `Owned Files SHA-256` into a SHA-256-pinned receipt (`evidence/verify-<ID>.log`). Author-blind verification (`framework/cns_blind_review.py`: `cns review-packet --blind`, `cns verify-roundtrip`, `cns release --blind-review`) strips anchoring narrative and keeps packets strictly in RAM on `allow_plaintext_disk_index=False` mounts. Optional **Holdout Scenarios** (`holdout.paths`, `verify --holdout`) keep independent acceptance tests hidden from coding agents and verify they were not tampered with before execution.

- **Learn more:** [PR Proof Packets & Trust Handbook](handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Hybrid Recall, `wake_on:` Triggers, Bake-Offs & Sim-Lab Handbook](handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)

### 4.2 `Verified by SwarmCNS` PR Proof Packets, Merge Confidence & Direct-Push Badges

`epic.py check-pr --strict` and the 5-line `swarmcns/swarmcns/actions/cns-proof-check@v2` GitHub Action verify that every PR diff file is owned by verified cards, detect post-verification `HEAD` drift, enforce `protected_paths` and **Approved-Base Monotonic PR Proof Policy** (`approved_base_commit` via `merge-base`), emit a 1-line **Merge Confidence** (`HIGH` / `MEDIUM` / `LOW`) blast-radius summary, and publish `Verified by SwarmCNS` badges across PRs, direct pushes (`GITHUB_STEP_SUMMARY`), Releases, and `README.md`. Outside-Contributor Fork Mode (`--fork`, `examples/ci/cns-fork-coordinator.yml`, `ForkContributorClaimGateMatrix.lean` `#62`) enforces claim caps and zero untrusted fork checkout under `pull_request_target`, and PyPI releases emit SLSA signed build provenance (`actions/attest-build-provenance`).

- **Learn more:** [PR Proof Packets & Trust Handbook](handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Quality Gates, Remote Leases & Fork Mode Handbook](handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)

### 4.3 Skeptic QA, Typed Personas & Cross-Model Verification (`Writer != Auditor`)

Cards support **13 opt-in Specialist Personas** (`framework/cns_templates/personas/*.yaml`, `epic.py personas`, with read-only containment via `is_safe_non_code_path` + `SEC-01..05` across `claim`/`release`/PR Proof/Autopilot), stream-scoped Skeptic QA gates (`skeptic.scope: delivery_epics` default, `skip_non_code` for non-code streams, and 3-tier pre-mutation `--override-skeptic`), and opt-in mechanical **Cross-Model Verification** enforcing `Writer Model Family != Auditor Model Family` with transcript corroboration and monotonic `master_policy.yaml` locks.

- **Learn more:** [Cross-Model Verification & Skeptic Handbook](handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)

### 4.4 4-Layer Formal Verification Pyramid (Lean 4, TLA+, Chaos Fuzzing & AST Ratchets)

SwarmCNS's core security and concurrency invariants are verified across four stacked layers:

| Layer | Technology | Current Verified Coverage (`v2.19.0`) |
| :--- | :--- | :--- |
| **1. Static CI Ratchets** | `scripts/check_cns_invariants.py` | Zero `shell=True`, zero `framework -> modules`, `0` raw-IO/atomic AST debt across all SPI-routed modules, `cns_scale_advisor.py` zero-network/zero-write, `cns_extensions.py` hard-locked POST CSRF, `cns_board.py` `shell=False` hook, Nav Registry ↔ JS ↔ DOM `data-cns-section` parity, front-door external-hygiene ratchet, i18n parity, privacy (`PRIV-05`/`PRIV-06`), context-budget ceilings, guard/except-pass, zero GC deletions, extension escape-wall, ambient & chain/followon POST guards, never-tracked & lock-order ratchets, constitution & anchor ratchets |
| **2. Seeded Chaos Fuzzing & Eval Gates** | Pure Python stdlib property/chaos + `5,400+` tests (`481+` test files) | Multi-process claim races, 3-clone bare-remote Thin-Repo/join/fork E2E, corruption recovery, symlink/traversal, chain TOCTOU/harvester/PGID fuzzing, mandate/rollback/privacy-posture fuzzing, `$0` Advanced Test Lab, **`$0.00` 3-tier `cns sim-scale`** (`100` OS procs / `1,000` virtual pool / `10,000` discrete-event slope sweep + `--chaos`), `$0` `cns sim-lab` (**`30` scenarios**: `core=7`, `extended=13`, `cloud=2`, `adaptive=6`, `micro_swarm=6`, `all=30`), SwarmCNS Hub Miniflare D1 edge benchmarks (`1,000` agents + `64`-PR batched heats & `2-of-3` quorum), and deterministic Eval Regression Gates |
| **3. Finite Decision Proofs** | **Lean 4** (`formal/lean/`, zero `sorry` / zero `axiom`) | **127 modules** (`1,091` public / `204` private / `1,295` total theorems; `127/127` live-exported from Python under `python3 -O` + `table_matches_model` AST ratchets; incl. `#120`–`#123`, and **`#124`–`#127` `SelfOrgCoordinatorGateMatrix`, `PreActionRouteVerdictMatrix`, `DeclarativeHookGateMatrix`, `ChatNavActionGateMatrix`**) |
| **4. Concurrency Model Checking** | **TLA+ TLC** (`formal/tla/`) | **28 models / 61 runner-verified configs** (`28` `Fixed` PASS + `28` `Buggy` FAIL counterexamples + `5` `IndInv` inductive-step configs, incl. **`#27`–`#28` `CnsSharedRuntimeLock.tla`, `CnsDeclarativeHookGate.tla`**, `#26` `CnsAutopilotMicroSwarmDispatch.tla`, and `#23`–`#25` `CnsCrossRepoTransfer.tla`, `CnsMicroSwarmBackpressure.tla`, `CnsTopologyBudgetEnforcement.tla`) |

- **Learn more:** [Formal Verification Handbook](handbooks/FORMAL_VERIFICATION_HANDBOOK.md) · [Verification Record](VERIFICATION.md)

### 4.5 Role-Stack Bake-Offs (`cns bakeoff`) & `$0` Digital-Twin Sim-Lab (`cns sim-lab`)

`epic.py bakeoff` benchmarks two agent/model stacks head-to-head in isolated worktrees with scrubbed environments and renders privacy-scrubbed `1200x630` SVG scorecards. `epic.py sim-lab` runs a wheel-packaged `$0` offline simulation (`7` core scenarios; `13` scenarios with `--suite extended`; `1` standalone `multi_silo_substrate_isolation` scenario with `--suite multi_silo`) testing claims, collisions, rewinds, PR Proof, worktrees, human-waits, archive/trash, multi-loop topologies, Autopilot safety cycles, and 4-silo substrate isolation in seconds.

- **Learn more:** [Hybrid Recall, `wake_on:` Triggers, Bake-Offs & Sim-Lab Handbook](handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [Demo Project & Collision Lab Handbook](handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md)

### 4.6 Opt-In Symmetric Plan/QA Gates (`cns_plan_gate.py`) & Reviewer Sandbox

- **Symmetric `plan_gate` & `qa_gate` (`framework/cns_plan_gate.py`):** 100% OFF globally by default while allowing monotonic selective opt-in per spec or card (`epic.py plan-gate status|check|approve|record`, `epic.py qa-gate status|check|record`). Binds receipts to `spec_sha256`, `playbook_sha256`, `git HEAD`, and surface tree digests; supports custom QA playbooks, named harnesses, and pluggable methodologies (`perf_speedup`, `lean_proof_audit`, `safety_eval`, `compliance_eval`, `reuse_and_integration`, `docs_sync`); keeps `human_review` strictly human-only by default; and standardizes exit codes `3` (`EXIT_AWAITING_HUMAN`), `4` (`EXIT_AWAITING_APPROVAL`), and `5` (`EXIT_GOVERNANCE_BLOCKED`) (`PlanAndQaGateMatrix.lean` `#63`).
- **Read-Only Reviewer Sandbox (`framework/cns_sandbox.py`, `epic.py sandbox reviewer`):** Runs or previews isolated, read-only, network-denied reviewer sandboxes (`auto` / `oci` / `macos` seatbelt) with scrubbed minimal allowlist env vars.

- **Learn more:** [Quality Gates, Remote Leases & Fork Mode Handbook](handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## 5. Quarantined Intake, Triage Inbox & Email Bridges

External ideas, bug reports, emails, and automated bot discoveries flow into SwarmCNS without ever risking prompt injection or unauthorized code execution.

### 5.1 First-Class Stream #1 `Inbox` & Blind Write-Only `inbox_only` MCP

Stream #1 **`Inbox`** (`kind: triage_inbox`, `auto_dispatch: false`) quarantines external `INB-*` cards (`trust_tier: untrusted_external`) behind `<untrusted_external>` fencing so neither `ready_cards`, `claim_card`, nor Autopilot can execute them until a human triages and promotes them via `cns intake triage` or the 1-click Dashboard Triage Drawer. External bots connect via the blind write-only **`inbox_only`** MCP profile (`cns_intake_add` only — zero read, claim, or owner-inbox access).

- **Learn more:** [Inbox Triage, Push-on-Intake & Dual Email Bridge Handbook](handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)

### 5.2 Two-Tier Community & Support Control Plane (`support@swarmcns.ai` & Email Bridges)

Pair SwarmCNS's **Public GitHub Front Door** (`cns gh sync-community`, `cns intake sync-github` with conditional `ETag` polling via `cns_remote_transport.py`) with a **Private `support@swarmcns.ai` Back Office** (`support_public_quarantined` Cloudflare Email Worker HMAC + local `.eml`/`.mbox` sync + Cloudflare Turnstile Web Contact Form under `examples/integrations/cloudflare-turnstile-contact-form/`, `PRIV-05` tracked PII/policy guards, and Ship-to-Notify zero-PII `promoted_from` linkage), plus **Declarative Multi-Address & Multi-Stream Intake Routing** (`framework/cns_routing.py`: `cns/cns_routing.yaml` / `.cns-local/cns_routing.yaml`, `cns intake routes`, `$0` Reflex + opt-in LLM Router `surface="inbox_triage"`, `cns intake render-worker` multi-address Cloudflare Worker generator, and 96-state `IntakeRoutingGateMatrix.lean` `#64`).

- **Learn more:** [Community & Support Control Plane Handbook](handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md) · [Inbox Triage, Push-on-Intake & Dual Email Bridge Handbook](handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)

### 5.3 Outbound Reply Gate, Owner Email-to-CoS, Cross-Platform `cns service` & `--watch-inbox`

Every new quarantined `INB-*` drop emits a metadata-only Push-on-Intake notice onto `.cns-board/` backed by `$0` 60-second `board watch --watch-inbox` polling. Outbound replies use `$0` `cns recall` draft generation (`cns intake reply-draft`) gated by human TOCTOU `--toctou-hash` checks (`OutboundReplyGateMatrix.lean`) and physical rate fuses, while `framework/cns_email_cos.py` adds authenticated Owner Email-to-CoS and `framework/cns_service.py` adds opt-in non-root background services across macOS (`launchd`), Linux (`systemd --user`), and Windows Task Scheduler (`cns service render|install|status|uninstall`).

- **Learn more:** [Community & Support Control Plane Handbook](handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md) · [Background Services & Auto-Start Handbook](handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md) · [Inbox Triage, Push-on-Intake & Dual Email Bridge Handbook](handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## 6. Opt-In Autopilot v2, Policy Studio, AI Constitution & Causal Rollback

SwarmCNS enforces a strict **Non-Autopilot Zero-Tax default** (`is_governance_configured()` is `False` on unconfigured repos, keeping `DOC-19` silent and standard swarms zero-friction). When opted in via `/cns-govern`, `cns/mandates.yaml`, or `--with-module autopilot`, SwarmCNS provides bounded governance, formal safety walls, and autonomous execution.

### 6.1 Default SwarmCNS AI Constitution (`Layer 0.5`), Policy Studio & `L0..L4` Envelope

`framework/cns_mandates.py` enforces the agent-immutable **`Layer 0.5` Default SwarmCNS AI Constitution** (Articles I–V + Legal & Ethical Fair-Competition Clause; additive human `cns/constitution.yaml` preserved on `--upgrade`), the **3-Choice Policy Studio** (`9` governance mandate templates, pure declarative predicate AST without `eval()` or user regexes, `8` monotonic dials, Shadow Mode simulation, `mandate_epoch` + `50`-epoch snapshot ring, TTL steering), and the **`L0..L4` Self-Improvement Envelope** (`PolicyAmendmentGateMatrix.lean`).

- **Learn more:** [Autonomous Project Lifecycle Handbook](handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)

### 6.2 Autopilot v2 (`3A–3D`), 4-Phase Journal, Periodic Status Digests & `<= 5s` Global Kill-Switch

`framework/cns_autopilot_kernel.py` and optional `modules/autopilot/` enforce Layer-1 `allow:`/`deny:` lattices (`basic`/`engineer` clamped by `master_policy.yaml`), Green/Amber/Orange/Red budget pacing + atomic `budget_reservations.json` slots, the **4-Phase Journal** (exit `0` cannot mark `done` directly without diff-size checks, fresh `HEAD` receipt, and Cross-Model audit), `3A` self-heal oscillation/monotonic/churn breakers, `3B–3C` Canary/Cooloff/watchdog (`idle_stdout_stall` / `repetitive_output_loop` cross-checked against worktree mtime), persistent poison-card quarantine (`card_quarantine.json` + `cns autopilot unquarantine`) + consecutive epic failure fuse (`max_consecutive_failures=3`), session-scoped `--max-cost-usd`/`--max-cards`/`--max-wall-minutes` caps + real runner cost parsing, Option-1 epic-scoped multi-Autopilot (`autopilot_<epic_slug>.lock` + `--allow-shared-epic`), multi-user Remote Git CAS Leases + wave-boundary `sync_board()`, opt-in parent-process loopback `--llm-proxy` (`127.0.0.1` + `CNS_RUN_TOKEN`), `3D` guarded Draft Auto-PR via `cns_remote_transport.py`, persona/model routing (`resolve_headless_worker_model_route()` + `CNS_MODEL_*` env wiring), `autopilot.cognitive_methodologies`, fail-closed `awaiting:` human-gate shielding, bounded `--kind consult`, durable `$0` periodic status digests (`cns autopilot report`, `cns_autopilot_report`, `autopilot_status_digest` webhook, 4-tier escalation matrix, and Dashboard **Modules → Autopilot** Status Digest + 4-part Stop-and-Ask banner + `$0` Dry-Run Preview), opt-in **Antigravity `/swarm` Wave Supervisor Bridge** (`antigravity-swarm`, `1,600`-state `ControlLoopAuthorityGateMatrix.lean`, `CnsSwarmAutopilotBridge.tla`), **Autonomy Levels 0–5** (`examples/advanced-test-lab/` safe `$0` lab), and the `<= 5s` `os.killpg` global kill-switch (`CnsAutopilotKillSwitch.tla`, `CnsAutopilotSelfHealLoop.tla`).

- **Learn more:** [Autonomous Project Lifecycle Handbook](handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Autopilot Safety Kernel, Reflexes, Skills & ACP Handbook](handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)

### 6.3 Blocking `DEC-*` Decisions, Causal Rollback & Closed-Loop Authority

Pending `DEC-*` decisions unconditionally block affected cards from `claim` and `dispatch` (`DecisionBlockGateMatrix.lean`, `CnsPolicyEpochDecisionBlock.tla`). `cns decide rollback` computes a `--dry-run` causal lineage + TOCTOU `--confirm-sha`, halts on human-authored commits (`human_commit_conflicts`), preserves diamond dependencies (`diamond_conflicts`), and reverts `main` non-destructively while quarantining open Autopilot PRs. `framework/cns_control_loops.py` enforces single-owner control authority to prevent dual-supervisor tug-of-war.

- **Learn more:** [Autonomous Project Lifecycle Handbook](handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)

### 6.4 `$0` Reactive Reflexes, Admitted Skills, Sandboxed Methodologies & `cns_factory.yaml`

`cns reflex` evaluates deterministic `$0` local reactive rules (`addressed`/`failed`/`approval`) with hop-limit and slot-cap guards, `cns skills` manages SHA-256-pinned Admitted Skills + opt-in SHA-pinned external skill catalogs (`skills.trusted_catalogs`, `allow_mandated_agent_constrained: false`, OSI license gate, companion-file scan, `ExternalSkillAdmissionGateMatrix.lean` `#60`) + passive `context-bill` audits, `framework/cns_methodologies.py` wraps external skills (`garrytan/gstack` MIT interop + local IDEs) in `L0..L4` policy sandboxes alongside `$0` `cns methodology list|recommend`, and `framework/cns_guard.py` provides the pure-Python destructive-command guard (`cns guard check-cmd`, `DestructiveGuardGateMatrix.lean`) + temporary directory `/freeze` (`cns guard freeze`). `cns_factory.py` compiles declarative `cns_factory.yaml` into `cns/cns_repo_config.yaml`, and `cns ready --score` scores candidate card readiness `0–100`.

- **Learn more:** [Autonomous Project Lifecycle Handbook](handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Autopilot Safety Kernel, Reflexes, Skills & ACP Handbook](handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md) · [Templates, Blueprints & Decks Handbook](handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## 7. Dashboard, Terminal Control Room & Empirical FinOps

Supervise single repos or multi-repo portfolios visually in the browser or headless in your terminal — with zero external CDN requests.

### 7.1 Zero-CDN 14-Language RTL Dashboard & Multi-Repo Portfolio Mode

`epic.py site serve` launches a strict loopback-only (`127.0.0.1` / `localhost` / `::1`) Dashboard (with optional opt-in always-on `cns site service install|uninstall|status|restart` via `launchd`/`systemd --user` and graceful auto-restart on `~/.cns` upgrade) with refreshed Live Progress Map (Subway / Grid / Gantt with dual-wave pulsing, single-click Open Epics & click-to-focus zoom), Exception-First Triage Strip, Collective Frontier & Merge-Train Live Strip, **Multi-Pod Fleet Heatmap** (Tier-2 `federated_refs` only), Virtualized Kanban with Stream #1 `Inbox` 1-Click Triage Drawer + Archive/Trash Bin + `wait-human` Attention badges, Epics & Specs, Knowledge Graph (incl. HiDPI Canvas Hebbian Memory Graph), Audit & Rules, Chronology, Board & Swarms (`#epic` Factory Rooms + Chains & Follow-Ons cockpit + `Attention` escalation inbox + zero-noise **Ambient Peer Conflicts** resolver when escalated), FinOps (with Prompt Cache Hit % KPI/table column & strictly opt-in default-OFF **Auto-Import IDE Costs** toggle), Autopilot Kill-Switch, Settings → General → Runtime & Scale (`storage_mode` / `fsync_mode`), Settings Privacy Posture, Stream Settings (`card_id_prefix`, `skeptic_policy`), Settings & Overview **Upstream Drift Radar** cards, Model Router & Human Exceptions panels, optional Policy Studio / Governance view, **Mission Lenses & Solution Frontier** (`cns frontier`, built-in `lean-proof`/`experiments-search`/`reasoning-dialectic` + custom `.cns-board/frontier/*.jsonl` streams, 4-tier epistemic marks, Tier-1 declarative & local-only Tier-2 `sandboxed_iframe` View Plugins via `LensPluginGateMatrix.lean` `#101`), **Audit & Rules → Pending Action Approvals**, **Settings → General → Repo Purpose** & **Scaling & Pods**, **Settings → Models & AI → A2A Bridge & Multi-Lab Model Composition**, and **14-language RTL UI** (`3,820` keys/locale including Arabic & Hebrew). Multi-repo `--repos` Portfolio mode enforces per-repo CSRF tokens, domain-separated `portfolio_csrf_token` for `scope="portfolio"` extension tabs & `/api/portfolio/ext/<plugin>/*`, sanitized `extension_diagnostics`, and independent per-repo `verify_local_trust_anchor()` tile quarantine.

- **Learn more:** [User Guide](USER_GUIDE.md) · [Architecture §3](ARCHITECTURE.md#3-dashboard-multi-repo-portfolio--public-export-boundaries)

### 7.2 Rolling Phased Chat & 4-Tier Hybrid Dashboard Chat

The Dashboard includes an embedded **4-Tier Hybrid Dashboard Chat** (`$0` local grounded mode via `CNS_ASSISTANT_KNOWLEDGE.md` + local Ollama/LM Studio detection + BYO-LLM `local` + OpenRouter + `11` provider presets = `12` total including DeepSeek, xAI/Grok, Groq, Mistral, Gemini, OpenAI, Anthropic, and Custom via env vars only, powered by the optional `framework/cns_llm_router.py` `cns models` per-task router across `7` active task surfaces with `5`-hop fallback, anti-escalation & FinOps hard caps, `ModelRoutingBudgetGateMatrix.lean` `#59` + automatic context-rollover search across `.cns-chat/`), delivering zero-API-key local answers, cross-phase memory, and `[Approve & Apply]` proposals with server-side claimed-card mutation stripping.

- **Learn more:** [Model Routing & API Keys Handbook](handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md) · [User Guide](USER_GUIDE.md) · [FAQ](FAQ.md)

### 7.3 Terminal Control Room (`cns top`) & Build Replays (`cns replay`)

`epic.py top` provides a pure-stdlib `curses`/VT100/`--once --json`/`--portfolio` fleet monitor with ANSI/OSC-52 terminal sanitization and interactive pause/resume/reclaim controls. `epic.py replay` exports zero-CDN strict-CSP interactive HTML/SVG build timelines showing how an epic was constructed card by card.

- **Learn more:** [Terminal Control Room & FinOps Handbook](handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Power Workflows Handbook](handbooks/POWER_WORKFLOWS_HANDBOOK.md)

### 7.4 Empirical FinOps Ledger, OTLP Receiver & Cost-Per-Card Leaderboards

`epic.py usage` tracks empirical token spend, vendor-accurate Prompt Cache Hit % ratios (Antigravity, Claude Code, Codex without double-counting), rework waste, automatic IDE session-ID & unambiguous single-card claim-window attribution, tiered Gemini 4 starter pricing (`gemini-4-hydrogen-tiered-high` & siblings), and cost per verified card inside `.cns-local/usage_ledger.json` (`0600`) — ingesting Claude Code, Codex, Antigravity, OpenCode (read-only SQLite), Cognition Devin (`--acus`), and opt-in loopback OTLP JSONL/HTTP streams (`OtlpReceiverGateMatrix.lean`, `DOC-15`).

- **Learn more:** [Terminal Control Room & FinOps Handbook](handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## 8. IDE, Protocol, Tracker & Automation Integrations

SwarmCNS plugs directly into the coding agents, editors, issue trackers, and automation pipelines you already run.

### 8.1 Native MCP Server (`97` Tools, `8` Profiles, Loopback HTTP MCP, `cns mcp setup` & `16` Presets)

`epic.py mcp serve` (and `cns-mcp`) runs a pure-stdlib local `stdio` JSON-RPC 2.0 MCP server (plus optional hardened loopback Streamable-HTTP via `cns mcp serve --transport http` with `0o600` hashed bearer tokens, `cns mcp token create|list|revoke`, monotonic profile ceiling clamping `primitives <= core <= cos <= full`, per-token `allowed_scopes` intersection defaulting to `["public"]`, `Mcp-Session-Id` + `2025-06-18` negotiation, SSE `GET /mcp`, and `60 req/min` rate limits — tightened to `30 req/min` and `256 KB` body on `cloud_worker`) with **8 least-privilege profiles** — defaulting to compact **`core`** (`20` tools via `CORE_PROFILE_TOOLS`: `8` read + `2` intake + `8` CoS write [`cns_card_status`, `cns_card_archive`] + `2` claim/release), alongside **`primitives`** (`7` tools via `PRIMITIVES_PROFILE_TOOLS`: `cns_claim`, `cns_release`, `cns_frontier_status`, `cns_recall_related`, `cns_check_pr_proof`, `cns_request_human_permission`, `cns_usage_record`), `cloud_worker` (`14` tools via `CLOUD_WORKER_PROFILE_TOOLS`: `10` read incl. `cns_cloud_brief` + `4` gitignored coordination/telemetry writes; zero host worktree mutations, mandatory TTL `60s..24h`, `local_private` unconditionally denied, `--bind-epic`/`--bind-card` auto-revocation), `readonly` (`52` tools, incl. `cns_recap`, `cns_attention_summary`, `cns_topology_status`, and `cns_micro_swarm_status`), `owner_readonly` (`52` tools with owner private-stream access), `inbox_only` (`2` tools: `cns_intake_add` + creator-scoped `cns_intake_resolve`), `cos` (`94` tools, incl. bounded `cns_new_cards_batch`), and `full` (`97` tools, incl. `ActionPolicy`-gated `cns_micro_swarm_run`) (`McpProfileMatrix.lean` `40` states, `CloudWorkerTokenGateMatrix.lean`), `allowed_profiles` guidance on `ProfileDeniedError`, `HUMAN_ONLY_ESCAPE_TOOLS` unconditionally denied across all `8` profiles, complete MCP `2025-06-18` `ToolAnnotations` (`openWorldHint: false` on `91` offline tools / `true` on `6` outbound tools) + `structuredContent`, typed `effect_class` / 5-state `outcome_state` metadata, **8 privacy-filtered `cns://` resources**, **1-command non-destructive `cns mcp setup`** (auto-detects Antigravity, Claude, Codex, Cursor, OpenCode, and Windsurf with `0o600` `.bak` backups), and **16 `--client` presets** (adding `codex`). Paired with the loopback-first **A2A Protocol Bridge** (`cns a2a serve|card|token`, `A2aProfileGateMatrix.lean` `#105`), **default-deny Action Policy & single-use approvals** (`cns/action_policy.yaml`, `cns approve-action`, `CnsSingleUseApproval.tla` `#19`), **loopback credential-isolated OpenAPI gateway** (`cns openapi proxy`, `CredentialGatewayGateMatrix.lean` `#104`), and **4-step cross-lab model composition** (`cns models --compose`, `cns models preset`).

- **Learn more:** [Chief of Staff MCP Handbook](handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [Community & Support Control Plane Handbook](handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md) · [Agent Terminal Permissions](AGENT_PERMISSIONS.md)

### 8.2 Native Agent Client Protocol (`cns acp serve`)

`epic.py acp serve` exposes SwarmCNS over standard Agent Client Protocol (`stdio` JSON-RPC 2.0), delegating all capability clamps and safety gates directly to `cns_mcp` with zero extra dependencies.

- **Learn more:** [Autopilot Safety Kernel, Reflexes, Skills & ACP Handbook](handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)

### 8.3 Official IDE Plugins & `17` Native `/cns*` Slash Commands (`/cns-autopilot`, `/cns-flow`, `/cns-panel`, `/cns-govern`)

`scripts/install_plugin.py` packages and installs native SwarmCNS bundles for Antigravity, Claude Code, Cursor, Codex, OpenCode, Cline, Roo Code, Zed, Goose, and Amp — shipping **17 native `/cns*` slash commands** (`/cns`, `/cns-status`, `/cns-next`, `/cns-card`, `/cns-bug`, `/cns-plan`, `/cns-design`, `/cns-flow`, `/cns-panel`, `/cns-govern`, `/cns-autopilot`, `/cns-crucible`, `/cns-audit`, `/cns-harden`, `/cns-rewind`, `/cns-ship`, `/cns-top`) and `19` `Apache-2.0` skills (incl. `cns-workflow` & `cns-recap` / `/recap`), plus cross-IDE `PreToolUse` mechanical card guard (`plugins/antigravity-swarmcns/hooks/cns_card_guard.py`).

- **Learn more:** [IDE Plugins & GitHub Bridge Handbook](handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md)

### 8.4 GitHub Bridge, Selective Trackers, Governed OpenAPI 3.x Bridge, Upstream Drift Radar, Observability & Signed Webhooks

- **GitHub Bridge (`--with-module github_bridge`):** Syncs labeled GitHub Issues into thin SwarmCNS cards idempotently, turns issues directly into claimed cards/worktrees/Draft PR Proof Packets (`epic.py gh work-issue <N>`), and posts SHA-256 PR verification summaries.
- **Selective Trackers & Observability (`--with-module trackers`):** Pulls filtered working sets from Jira (ADF), Linear, Trello, Notion, Salesforce/HubSpot CRM, Generic JSON, and offline `sentry`/`datadog`/`ci-log` bug exports with `<= 4 KB` fenced thin cards and hard PII blocking.
- **Governed OpenAPI 3.x / Swagger 2.0 Tool Bridge (`framework/cns_openapi.py`, `cns openapi`):** Registers local OpenAPI 3.0/3.1 & Swagger 2.0 specs in `cns_openapi.yaml`, enforcing `OpenApiCallGateMatrix.lean` (`#67`, `640` states): dry-run preview by default (`--execute` required), SSRF host/IP allowlisting, env-var-only auth (`auth_env`), read-only default (`allow_mutations` + `--human-approved`), `spec_sha256` TOCTOU integrity & `<untrusted_openapi_response>` response fencing, and `.cns-local/openapi_audit.jsonl` receipts.
- **Opt-In Upstream Ecosystem Drift Radar (`framework/cns_upstream.py`, `cns upstream`, `cns_upstream_status`):** Strictly opt-in (`upstream_watch.enabled: false` default, monotonic OFF clamp), `$0` zero-noise monitor for external CLIs, protocols, APIs, and zero-dep adapters — featuring pinned-IP HTTPS SSRF + Expat-only XML parsing, `unverified_peer` note fencing, fail-closed `is_swarmcns_source_repo()` & `validate_owned_adapters()` core-boundary guards (`UpstreamDriftGateMatrix.lean` `#78`, `256` states / `9` decisions), deduplicated `#1 Inbox` carding + `cns next` surfacing, graduated remediation (`report_only` / `approve_pr` / `autopilot_patch`), `$0` sidecar (`examples/integrations/upstream-radar-sidecar.sh`), weekly isolated Live-SDK Canary CI (`examples/ci/upstream-canary.yml`), and 14-locale Dashboard Settings & Overview Radar views.
- **Signed Outbound Webhooks (`epic.py notify`):** Local-only (`0600`) SSRF-verified HMAC-SHA256 webhooks (`WebhookSsrfMatrix.lean`) for Slack, Discord, PagerDuty, Zapier, Make, n8n, and Mobile Approval Relays.
- **Ecosystem Recipes (`examples/integrations/`):** Ready-to-copy zero-core-dependency adapters for **9 agent frameworks** — LangGraph, CrewAI, Google ADK, OpenAI Agents SDK, Agno, Mastra, AWS Strands, Microsoft Agent Framework, and Swarms & Dify (`examples/integrations/agent-frameworks/`), **Local Docker/Colima Devcontainer QA Sandbox Harness** (`examples/integrations/devcontainer-qa/`, `cns qa-gate devcontainer|preview|rollback`, `DevcontainerQaGateMatrix.lean` `#77`), SuperPlane, Factory.ai, Jules, Repomix, DeepWiki, Alook, `the-harness`, Devin, OpenHands, OpenCode, Cline/Roo Code, Google Workspace Gemini, and Cloudflare Email Worker.

- **Learn more:** [Upstream Drift Radar Handbook](handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md) · [Tracker & CRM Bridge Handbook](handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [Webhooks & Automation Bridges Handbook](handbooks/WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) · [IDE Plugins & GitHub Bridge Handbook](handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## 9. Composable Optional Modules (`modules/`)

Core SwarmCNS runs with zero optional modules enabled. Eight official SHA-256-verified, zero-dependency modules snap in cleanly via `scripts/install.py --with-module <name>` with AST-enforced isolation (zero `framework/ -> modules/` or cross-module imports).

### 9.1 Software Delivery (`autopilot`, `releases`, `github_bridge`, `trackers`)

| Module | Purpose | Handbook |
| :--- | :--- | :--- |
| **`autopilot`** | Bounded local `cns dispatch` loop over ready cards in isolated worktrees with `<= 5s` watchdog | [Autopilot & ACP Handbook](handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md) |
| **`releases`** | Release playbooks (`rel init-playbook`), `HEAD`-pinned formal QA (`rel gate-check`), release trains & postmortems | [Releases & Postmortems Handbook](handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) |
| **`github_bridge`** | Idempotent GitHub Issue sync and SHA-256 PR verification summary comments | [IDE Plugins & GitHub Bridge Handbook](handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **`trackers`** | Filtered Jira, Linear, Trello, Notion, CRM, and offline Sentry/Datadog/CI-log intake | [Tracker & CRM Bridge Handbook](handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) |

### 9.2 Research, Formal Math & AutoResearch (`theory`, `lean`, `experiments`)

| Module | Purpose | Handbook |
| :--- | :--- | :--- |
| **`theory`** | Hypotheses, typed reasoning edges (`depends_on`, `refutes`, `supersedes`), `stale_premise` / `undermined` checks | [Research & Theory Handbook](handbooks/RESEARCH_AND_THEORY_HANDBOOK.md) |
| **`lean`** | 5–100+ agent Lean 4 proof swarms with frozen statements, leaf DAGs, `#print axioms` & Lakefile RCE checks | [Lean 4 Proof Swarms Handbook](handbooks/LEAN_PROOF_SWARMS_HANDBOOK.md) |
| **`experiments`** | Karpathy-style AutoResearch mechanical-oracle optimization loops (`greedy` / `beam`) + append-only leaderboards | [Experiments & AutoResearch Handbook](handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md) |

### 9.3 Non-Code Operations & Custom Modules (`ops` & Authoring API)

| Module | Purpose | Handbook |
| :--- | :--- | :--- |
| **`ops`** | Structured CRM pipelines, partner/investor outreach, and business operations with hard PII-commit guards (distinct from SRE/DevOps) | [CRM & Business Operations Handbook](handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Autonomous Bot Fleet Handbook](handbooks/AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) |
| **Custom Modules** | Author, type-check (`CARD_SCHEMA`), project into snapshots, and SHA-256 package your own domain modules | [Custom Modules Development Handbook](handbooks/CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) · [OpenResearch Handbook](handbooks/OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md) |
| **Core Extension Hook SPI (`cns_extensions.py`, `cns_inbound_hooks.py`)** | Package external extensions (`pip install` entry points `"swarmcns.plugins"` canonical / `"cns_extensions"` legacy, `EXTENSION_API_VERSION = "1.5"`, Python `>=3.10` pinned `~/.cns/runtime.json`) for CLI, MCP, Dashboard (`register_dashboard_tabs(context)`, `endpoint_class="read_post"`, hard-locked POST CSRF, `scope="portfolio"` tabs & `/api/portfolio/ext/<plugin>/*` domain-separated `portfolio_csrf_token`, sanitized `extension_diagnostics`), intake, governance, 5 Substrate SPI hooks, `register_projection_sinks`, `register_action_policy_hooks`, `register_credential_custody_hooks`, `register_dashboard_lenses`, and DMZ `register_inbound_webhook_handlers` (`cns_inbound_hooks.py`: HMAC-SHA256, replay dedup, `<untrusted_external>` fencing, batched CAS transitions, `InboundWebhookGateMatrix.lean`) with O(1) zero-overhead fast path and non-bypassable `HUMAN_ONLY_ESCAPE_TOOLS` walls | [Plugin SPI & External Extensions Handbook](handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [Architecture §6](ARCHITECTURE.md#core-extension-hook-spi-frameworkcns_extensionspy) · [Storage Substrate SPI Handbook](handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) |

[↑ Back to Top](#table-of-contents)

---

## 10. Full-Lifecycle Methodologies, Templates & Loop Blueprints

SwarmCNS encodes proven engineering methodologies directly into reusable slash commands, templates, and atomic multi-card blueprints.

### 10.1 Rigorous Design Methodology (`/cns-design`) & Adversarial Crucibles

`/cns-design` classifies tasks across four modes (`visual_ui`, `product_workflow`, `system_api_data`, `redesign_audit`), applies anti-bloat `<30 LOC` triage, optionally integrates host design skills, runs `>= 2` role-matched cold critics (e.g., specialist designer + naive first-time user), and loops through live Visual QA. `/cns-crucible` orchestrates multi-lens read-only parallel architecture/security/UX reviews with Round-2 cross-examination.

- **Learn more:** [Rigorous Design Methodology Handbook](handbooks/RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md) · [SwarmCNS Best Practices Handbook](handbooks/CNS_BEST_PRACTICES_HANDBOOK.md)

### 10.2 Hot-Path Profiling & Language-Agnostic Speedup Methodology

Measure-first Tier 0/1/2 performance optimization loops across Python (`cProfile` / JIT / Cython / Rust FFI), Rust (`cargo-flamegraph`), Go (`pprof`), TypeScript/Node (`--cpu-prof`), JVM, and C++ (`perf`) — pairing quantitative benchmarks with `perf-rust-jit-eval` acceptance gates so rewrites happen only when profiles justify them.

- **Learn more:** [Hot-Path Profiling & Language-Agnostic Speedup Handbook](handbooks/HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md)

### 10.3 Customizable Release Playbooks, Formal QA & SRE Incident Ops

- **Release Playbooks (`minimal` / `standard` / `high_assurance`):** `rel init-playbook` and `rel gate-check` codify repeatable pre-release gates, strict post-verify `HEAD` drift invalidation, and optional Formal QA without forcing heavy process on small repos.
- **SRE & Incident Ops:** Read-only multi-plane health sweeps (`sre-ops-round`) quarantine net-new anomalies into `INC-*`/`BUG-*` cards and drive blameless postmortems (`incident-postmortem-loop`).

- **Learn more:** [Releases & Postmortems Handbook](handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) · [SRE & Incident Operations Handbook](handbooks/SRE_AND_INCIDENT_OPS_HANDBOOK.md)

### 10.4 `28` Card Templates, `9` Mandate Templates, `24` Blueprints & UI Highlight Decks

Instantiate **28 pure-YAML card templates** (`epic.py template list` + `epic.py new --template <name>`, incl. `breakthrough-spike` and `dialectical-panel`), **9 governance mandate templates** (`epic.py mandate templates`), **24 atomic multi-card loop blueprints** (`19` engineering incl. `product-onramp`, `breakthrough-discovery`, `dialectical-panel`, and `evaluator-optimizer`, plus `5` non-engineering vertical starter blueprints: `solo-founder`, `research-desk`, `agency-multi-client`, `operations-triage`, and `growth-and-content` via `epic.py blueprint list --category vertical` and `epic.py blueprint apply <name> --apply-streams --enable-personas`), and zero-CDN UI Highlight Decks (`cns_showcase.py`).

- **Learn more:** [Templates, Blueprints & UI Highlight Decks Handbook](handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md) · [Breakthrough Discovery Handbook](handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)

### 10.5 4-Layer Opt-In Stack: `13` Personas, `5` Named Teams, Hybrid Panels & Composable Workflows

All four cognitive and orchestration layers in `framework/cns_blueprints.py` are **100% opt-in** above SwarmCNS's lightweight core:

1. **Layer 1 — `13` Specialist Personas (`framework/cns_templates/personas/*.yaml`, `epic.py personas catalog|show|enable|disable`):** `backlog_curator`, `backlog_decomposer`, `breakthrough_strategist`, `codebase_mapper`, `domain_expert`, `product_designer`, `program_manager`, `requirements_analyst`, composable `researcher` (`research_access`), `scientist`, `security_auditor`, `solutions_architect`, and `technical_writer` — with read-only containment via `is_safe_non_code_path` + `SEC-01..05` across `claim`, `release`, PR Proof, and Autopilot, plus `product-onramp` (`has_existing_code`, `include_security_precheck`) and bounded `docs/REPO_MAP.md` briefs.
2. **Layer 2 — `5` Named Agent Teams (`framework/cns_templates/teams/*.yaml`, `epic.py teams list|show|enable`):** `core_delivery`, `research_lab`, `product_discovery`, `program_governance`, and `design_studio` — supporting first-class **human participant seats** (`human` / `human:<handle>` as `member` or `lead`).
3. **Layer 3 — Hybrid Dialectical Panels & Breakthrough Discovery (`epic.py panel formats|plan|apply`, `/cns-panel`):** `>= 3` members (default `5`), Moderator chair, `3–10` consecutively numbered rounds across 3 seat sources (Catalog Personas, Ad-Hoc Seats, and **Live Human Participant** with `human_role: observer|member|moderator` and `turn_mode: interactive|autonomous`), paired with `breakthrough-discovery` (incl. `arXiv:2612.11008` Adversarial Critic-Synthesizer synthesis), `$0` `epic.py methodology list|recommend`, Autopilot `cognitive_methodologies`, and `awaiting:` human-gate shields.
4. **Layer 4 — Composable & Bounded-Recursive Workflows (`epic.py workflow list|show|plan|apply`, `/cns-flow`):** `4` starter workflows (`research-to-spec`, `full-sdlc-delivery`, `iterative-refinement-loop`, `design-to-delivery`) with `include_workflow:` automatic DAG entry/exit wiring, `max_depth <= 6`, `<= 40` cards, `200`-step expansion cap, structured `loop_contract` + deterministic `epic.py loop evaluate <CARD> --passed|--stalled` (bounded DAG-acyclic iteration expansion & guarded `on_stall`), and fail-closed `PRIV-06`/anti-shadowing/repo-local template scans.

- **Learn more:** [Workflows, Teams, Personas & Panels Handbook](handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Breakthrough Discovery Handbook](handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## 11. Security, Zero-Trust Sandboxing, Privacy & Governance

Security boundaries in SwarmCNS are mechanical and fail-closed rather than prompt-only.

### 11.1 Out-of-Repo Trusted Runtime (`~/.cns/trusted/`) & Supply-Chain Verification

For external or multi-user repositories, `~/.cns/bin/cns` executes strictly from a `0444` out-of-repo trusted copy (`CNS_TRUSTED_RUNTIME=1`), verifying every vendored script and module against SHA-256 manifests (`verify-repo --strict`) and scanning for Lakefile/Makefile/YAML supply-chain traps before any repo code runs.

- **Learn more:** [Security Model](../SECURITY.md) · [Agent Terminal Permissions](AGENT_PERMISSIONS.md)

### 11.2 Asymmetric OCI Sandboxes, Cloud Workers & 24h Quotas

Non-leader joiners and untrusted workloads execute inside hardened OCI containers (`cns sandbox run`: dropped capabilities, read-only rootfs, no-new-privileges, CFS CPU throttling, optional offline networking) with rolling 24h quotas. Turnkey **Universal Cloud & Remote Agents** support lives in `framework/cns_cloud.py`, `framework/cns_cloud_brief.py`, and `framework/cns_templates/cloud/cloud_setup.sh` (`cns cloud init|status|verify`, `cns brief --cloud`, `DOC-24`, `CLOUD_DISPATCHED` Autopilot presets, and `cns sim-lab --suite cloud`), covering **7 cloud coding platforms** (Google Antigravity Remote Agents, Anthropic Claude Code Cloud, OpenAI Codex Cloud, Cursor Cloud Agents, GitHub Copilot Coding Agent, Cognition Devin, and OpenHands Cloud) with air-gapped Mode A (`PyYAML`-free fallback + Card-Only PRs + 3-tier multi-machine Git-sync claim safety + Squash/Rebase `Owned Files SHA-256` receipt equivalence) and scoped Mode B HTTP MCP (`cloud_worker` profile, `CloudDispatchGateMatrix.lean`).

- **Learn more:** [Cloud Workers & Sandbox Handbook](handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [Security Model](../SECURITY.md)

### 11.3 Posture-Aware Privacy, Confidential-Split (`PRIV-06`), 5-Plane `audit-public` & 4-Layer Rule Linter

SwarmCNS enforces **4 repository postures** (`public`, `private_may_publish`, `private_team`, `local_only`) × **4 storage tiers** (`public_tracked`, `repo_private_tracked`, `local_private_gitignored`, `hard_never_commit`) with out-of-band human pins (`~/.cns/repo_privacy_ledger.json`), TOCTOU-bound human exceptions (`VisibilityExceptionGateMatrix.lean`, `384` states), `PRIV-06` strict one-way `Private -> Public` references and carrier-ref sync filtering (`RefSyncPrivacyGateMatrix.lean`, `288` states), canonical `cns_secret_patterns.py` scanning, offline 5-plane `epic.py audit-public` (`framework/cns_publish_audit.py`), end-to-end `exclude_private` parity across Dashboard/static/Recall/MCP (`PublicExportFilterMatrix.lean` proving `repo_private_streams_always_stripped`), 3-tier `push_policy` (`no_push` default, `push_on_release`, narrowed `push_on_complete`), and 4-layer rule-conflict linting (`RL-01..RL-12`, incl. `RL-11` silent-install/auto-exec ban and `RL-12` bloat checks) via `epic.py check-rules --strict`.

- **Learn more:** [Rules Deep Dive & Conflict Linter Handbook](handbooks/RULES_AND_CONFLICT_LINTER_HANDBOOK.md) · [Security Model](../SECURITY.md)

### 11.4 Worktree Race Mode, Merge Audit & Herdr Ecosystem

`framework/cns_worktree_race.py`, `framework/cns_merge_audit.py`, and `framework/cns_dagr_export.py` provide best-of-N parallel candidate worktrees from an immutable `fork_sha` with disjoint localhost port allocation, OS read-only verifier permissions, `refs/cns-backups/*` pre-discard safety snapshots (`WorktreeSafetyGateMatrix.lean`, `#88`), deterministic receipt-bound ranking, and atomic detached CAS landing (`WorktreeRaceLandGateMatrix.lean`, `#89`). Offline `outside_conflict` merge-resolution auditing (`cns merge-audit`, `cns check-pr --audit-merges`, MCP `cns_merge_audit`, Git `>= 2.38`), `PRIV-06`-safe `herdr-dagr` JSON exports (`cns export --format herdr-dagr`), thin `Apache-2.0` Herdr plugin (`plugins/herdr-swarmcns/`), viewer-isolated `GET /api/worktrees/races` + localized 14-locale Worktree Races & Ports UI, and Handbook `#50`.

- **Learn more:** [Worktree Race & Herdr Handbook](handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)

### 11.5 Adaptive Orchestration, Safe Epic Split, Cloud Pod Failover & Encrypted Off-Host Replica (`v2.14.0`)

- **Closed-Loop Adaptive Engine (`framework/cns_adaptive.py`):** Declarative `adaptive:` configuration (with `DEFAULT_ADAPTIVE_CONFIG_FALLBACK` warnings), priority score `S(c)`, `<= 1200`-token `<untrusted_*>`-fenced startup packet, empirical per-subtree `C0 <-> C2` ceremony calibration (`DynamicSurgeCeremonyGateMatrix.lean` `#111`), anti-gaming scope-partitioned Thompson/UCB bandits (`0o600` `.cns-local/bandit_posteriors.json`, `epsilon_floor >= 0.10`), `spawn_stall_breaker` (`>32` spawns / `0` wins), and mandate-gated **Impossibility & Goal-Reframing Dossier** (`max_reframe_generations <= 2`).
- **Safe Multi-Mount Epic Split (`framework/cns_epic_split.py`):** Dry-run-by-default `cns epic split` (zero raw file IO, `.splitting_to.json` journal, tombstones before config CAS, `private-ref:<sha8>` narrowing redaction, `EpicSplitGateMatrix.lean` `#108`, `CnsEpicSplitAndSurge.tla` `#21`) paired with `.cns-local/scale_runtime.json` Tier `0 <-> 1 <-> 2` runtime scaling (`cns_scale.py`) and hybrid `depth 2..12` `cortex_subtasks` with `<1%`-ETA Split-Before-Surge.
- **Cloud Pod Checkpointing, `pod_epoch` Fencing & Encrypted Replica (`framework/cns_pods.py`, `framework/cns_replica.py`):** `cns pod checkpoint --evict` and 4-phase `cns pod recover --to-pod` (`PodCheckpointFailoverGateMatrix.lean` `#112`, `CnsPodFailoverFencing.tla` `#22`); client-side encrypted S3/R2 off-host replica sync (`cns replica status|sync|restore`, zero-dep `stdlib-aead` + optional `age`, `PRIV-06` fail-closed checkpoint filtering, AWS SigV4 HTTPS via `_PinnedSSRFHTTPSHandler`).
- **Declarative `effort`, Bloat Linters, Cortex Pull Queries & `$0.00` Adaptive Sims:** Model-agnostic `effort` (`low|medium|high|max`) and `65536` output headroom floor (`cns_llm_router.py`); `RL-12` bloat linters (`cns check-rules --audit-bloat`, `cns skills context-bill --audit-bloat`, `cns ship-check --strict`); Zero-Back-Edge `cns cortex query` / `invalidate`, pre-bisect `STALE_CONTRACT` merge-train eviction, and AND-OR epistemic falsification percolation with `SUSPECT_HOLD` (`FalsificationPercolationGateMatrix.lean` `#109`, `CnsFalsificationPercolation.tla` `#20`); parallel Lean 4 import-DAG antichain verification; and `$0.00` `cns sim-lab --suite adaptive` (`6` scenarios) / `cns sim-scale --tier c --adaptive --chaos` (`10,000` agents).

- **Learn more:** [Adaptive Orchestration & Metacognition Handbook](handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md)

---

### 11.6 Micro-Swarms, Declarative Topologies & Replica Cache Affinity

- **High-Concurrency Micro-Swarms (`framework/cns_micro_swarm.py`):** Offline, zero-direct-network, zero-raw-IO bulk inference engine (`cns micro-swarm status|run`, MCP `cns_micro_swarm_status` and `full`-only `cns_micro_swarm_run`) with `$0` dry-run default, `6` strict JSON-schema primitives (`triage`, `screen`, `rubric_judge`, `ensemble`, `red_team`, `duel_par`), `ActionPolicy` spend gating, atomic pre-flight USD reservations, `PRIV-06` remote clamping + secret/enclave-URI stripping, unconditional `<untrusted_micro_swarm>` solo quarantine, `MicroSwarmDispatchGateMatrix.lean` (`#117`, `256` states), and `CnsMicroSwarmBackpressure.tla` (`#24`).
- **Declarative Communication Topologies (`framework/cns_topology.py`):** Pure-YAML `cns/topology.yaml` (`cns topology check|status|plan`, `cns panel plan|apply --topology`, MCP `cns_topology_status`) enforcing presets (`peer_to_peer_groups` chord bridges, `hierarchical`, `debate`, `relay`, `custom`), host-bound sender identity, non-nested `board_lock` loading, send/char/model caps, pod `PRIV-06` monotonicity, human-owner override, sanitized denial audits, `TopologyAccessGateMatrix.lean` (`#118`, `192` states), and `CnsTopologyBudgetEnforcement.tla` (`#25`).
- **Replica Prefix-Cache Affinity (`framework/cns_replica_router.py`):** Deterministic Jump Consistent Hash KV prefix-cache routing (`cns models pool status|check`, separate from `cns_replica.py` off-host backups) across `<= 64` self-hosted `vLLM`/`SGLang`/`llama.cpp`/`Ollama` replicas with DNS-rebinding IP pinning, blocked redirects, bypassed ambient proxies, local-only `0o600` `.cns-local/models.json` private-LAN opt-in, FinOps cache-hit/stickiness telemetry, and `ReplicaAffinityRouteGateMatrix.lean` (`#119`, `128` states). Total formal assurance: **`119` Lean 4 modules**, **`25` TLA+ models**, **`95` MCP tools** (`core=20` frozen).

### 11.7 Zero-Cost Scale Advisor, Opt-In Autopilot Micro-Swarm, SPI v1.4, Hub v1.3 Mirror & Reactive Board Subloop (`v2.18.0`)

- **Scale & Workload Advisor (`framework/cns_scale_advisor.py`):** Offline, zero-network, zero-raw-IO threshold advisor (`DOC-25`, `cns hints`, `cns next`, `GET /api/hints`, hidden-when-empty Overview banner `#scaleAdvisorBanner`) surfacing `scale_advisor_topology`, `scale_advisor_micro_swarm`, and `scale_advisor_replica_pool` strictly above thresholds with `0o600` dismissal (`ScaleAdvisorGateMatrix.lean` `#120`, `32` states).
- **Opt-In Autopilot `micro_swarm` Step Routing (`framework/cns_autopilot_kernel.py`, `modules/autopilot/autopilot.py`):** Opt-in default `False`, `$0` dry-run default, kill-switch preemption (pre- and mid-run output discard), ActionPolicy single-use approval, atomic spend reservation, `PRIV-06` remote clamping, `S5` `<untrusted_micro_swarm>` quarantine, and zero mutation/claim authority (`AutopilotMicroSwarmGateMatrix.lean` `#121`, `256` states; `CnsAutopilotMicroSwarmDispatch.tla` `#26`).
- **Neutral Core Plugin SPI v1.4 & Hub v1.3 Mirror (`scripts/install_global.py`, `framework/cns_service.py`, `framework/cns_extensions.py`, `framework/cns_site.py`, `framework/cns_hub.py`, `framework/cns_join.py`):** Non-symlink Python `>=3.10` runtime pinning (`~/.cns/runtime.json`), `register_dashboard_tabs(context)` (v1.3 zero-arg compat), `endpoint_class="read_post"` on read-only repos, hard-locked POST CSRF, `scope="portfolio"` tabs + `/api/portfolio/ext/<plugin>/*` domain-separated `portfolio_csrf_token`, per-repo trust-anchor tile quarantine, sanitized `extension_diagnostics` (`PortfolioExtensionRouteGateMatrix.lean` `#123`, `768` states), and Hub v1.3 `topology_preset` / advisory-only `micro_swarm_rubric` mirroring with zero Cred effect and `<untrusted_hub_rubric_criterion>` fencing in `cns join --hub`.
- **Native Reactive Board Subloop & Unread-HOLD Barrier (`framework/cns_board.py`):** Sub-second `select.kqueue` / Linux `inotify` (stat-poll fallback) `board watch --wake-on-message` with PID-isolated presence heartbeats and dead-PID pruning, `shell=False` `--on-message` hook refusing untrusted drops by default, and `cns ship-check` Unread-HOLD barrier (exit `12`, non-overridable when paused or non-interactive, `ShipCheckUnreadHoldGateMatrix.lean` `#122`, `32` states). Total formal assurance: **`123` Lean 4 modules (`1,058` public / `204` private / `1,262` total theorems, `0 sorry`, `0 axiom`)**, **`26` TLA+ models (`57` configs)**, **`27` `$0` Sim-Lab scenarios**, **`3,771` UI keys × `14` locales**, **`95` MCP tools** (`core=20` frozen), and **`DOC-01`..`DOC-25`**.

### 11.8 Multi-Repo Self-Org, Session Title, Modular Rules/Hooks & Unified Owner Attention (`v2.19.0`)

- **Neutral Multi-Repo Self-Org & Pre-Action Routing (`framework/cns_selforg.py`, `framework/cns_ambient.py`, `framework/cns_top.py`, `scripts/install_global.py`):** 4-mode zero-overhead protocol: Mode 0 Solo (`<= 1` repo, no coordinator), Mode 1 Cooperative Peer (`0o600` `~/.cns/portfolio.yaml`, `PRIV-06`-safe `cns portfolio presence`, `fcntl.flock` `SharedRuntimeLock` protecting shared upgrades with `ERR_SHARED_RUNTIME_BUSY`), Mode 2 Pluggable Disjoint Fleet Coordinator (`0o600` `~/.cns/fleet_owners.json`), and Mode 3 Fail-Closed Conflict (`ERR_DUPLICATE_COORDINATOR_CONFLICT`), plus `cns ambient route-check` (`EXECUTE_HERE`, `PROPOSE_BUNDLE_TO_ACTIVE`, `CHAIN_SENTINEL_BEHIND`, `ROUTE_CROSS_REPO`). Verified by Lean `#124`–`#125` and `CnsSharedRuntimeLock.tla` (`#27`).
- **Universal Session Title Adapter (`framework/cns_session.py`, `framework/cns_clients.py`):** `cns session title` updates live titles across 13 IDE/CLI clients with strict loopback-only URL validation (`127.0.0.1` / `::1` / `localhost`, `<= 2.0s`, zero proxies/redirects), control-char sanitization, `hc label` (`shell=False`) + `OSC 7501` for Herdr, `OSC 0/2` for terminal CLIs, graceful no-op on unsupported editors, and `.cns-board/presence.json` `session_title` sync.
- **Modular Upgrade-Safe Rules & Declarative Hooks (`framework/cns_hooks.py`, `framework/cns_rules_lint.py`, `scripts/install.py`, `framework/cns_doctor.py`):** Lexical symlink-contained `.cns/rules/**/*.md` (`RL-09`, preserved intact across `--upgrade` and `doctor --fix`) plus declarative 6-event `cns/cns_hooks.yaml` (`local_script`, `reflex`, `webhook`) behind fail-closed `evaluate_declarative_hook_gate()` (Lean `#126`, `CnsDeclarativeHookGate.tla` `#28`).
- **Unified Owner Attention Hub & Nav Registry (`framework/cns_attention.py`, `framework/cns_nav_registry.py`, `framework/cns_control.py`, `framework/cns_site.py`, `framework/cns_mcp.py`):** Consolidates all 5 live owner-needed categories (`owner_inbox`, `direct_mentions`, `decisions`, `action_approvals`, `awaiting_owner`) via `cns attention`, read-only `cns_attention_summary` MCP (`96` tools: `51/51/2/7/14/20/93/96`, `core=20` frozen), `PreInvocation` lines, `GET /api/attention`, `POST /api/attention/resolve` (CSRF + writable), and the Unified Attention Drawer; instant `<30ms` lazy-loaded searchable Settings modal with 23 canonical `data-cns-section` anchors, 4-segment `[[CNS_NAV:...]]` chat deep-links, inline Config Proposal Cards (`POST /api/chat/apply-setting`, Lean `#127`), compact stream filter, active-only sentinels, promoted module tabs, and merged Orchestration header. Total formal assurance: **`127` Lean 4 modules (`1,091` public / `204` private / `1,295` total theorems, `0 sorry`, `0 axiom`)**, **`28` TLA+ models (`61` configs)**, **`30` `$0` Sim-Lab scenarios**, **`3,820` UI keys × `14` locales**, **`59` handbooks**, **`128` FAQs**, and **`DOC-01`..`DOC-25`**.

### 11.9 Portable Single-Namespace Kubernetes Deployment & Board Directive Visibility

- **Offline Deploy Engine (`framework/cns_deploy.py`):** Pure-stdlib, zero-network Kubernetes installer (`cns deploy k8s|init-secrets|validate`) routed through `cns_storage` + `acquire_pidlock`. Implements the 256-state fail-closed `evaluate_k8s_deploy_gate()` (namespace RFC-1123 validity, single-namespace confinement, `Role`/`RoleBinding` only, read-only secret mounts, zero in-app DNS management, TLS-required external Postgres, hardened non-root containers, zero cloud lock-in), standalone YAML / Helm `values.yaml` rendering, multi-document static auditing, and locked atomic out-of-band secret bootstrapping (`k8s-secret` strictly outside tracked Git dirs or secret-free `external-secrets` templates) with monotonic `bootstrap_epoch`.
- **Universal Human `/recap` & Active Workstreams Engine (`framework/cns_recap.py`):** Offline pure-stdlib human context-reloading engine (`cns recap`, MCP `cns_recap`, `/recap` IDE skill, `GET /api/recap`, `GET /api/workstreams`, Dashboard `#recapDrawer`) emitting `<=20`-line 5-section recaps with strict `PRIV-06`/`ViewerContext` non-oracle isolation, 128-state `evaluate_recap_and_brief_gate()` (`RecapAndBriefGateMatrix.lean` `#130`), and 5–10-item active workstreams aggregation paired with `framework/cns_attention.py` Anti-YOLO blast-radius briefs and `framework/cns_recall.py` privacy-partitioned FTS5 session search (`cns find-session`).
- **Cloud-Agnostic Helm Chart, Hardened OCI Image & Private Registry Workflow:** `deploy/charts/swarmcns/` deploys `cns-mcp`, `campaigns-steward`, `enclaves-custodian`, and conditional `postgres` (`bundled` StatefulSet + default `StorageClass` PVC, or `external` TLS-enforced DB) inside one namespace with `NetworkPolicy` isolation and zero `ClusterRole`/DNS/secret-write RBAC. `deploy/docker/cns-mcp/` stages read-only secrets into an in-memory `emptyDir` (`0o600`) and wraps the unmodified loopback `framework/cns_mcp_http.py` engine behind the `Host`-allowlisted `k8s_pod_proxy.py` (`:8766 -> 127.0.0.1:18766`). `.github/workflows/publish-cns-mcp-oci.yml` publishes multi-arch GHCR images + OCI Helm charts, and `deploy/scripts/build-and-push-acr.sh` mirrors privately to Azure ACR, AWS ECR, GCP Artifact Registry, or Harbor (`--dry-run` default).
- **Board Snapshot Clearance Default & Broadcast Directive Protection (`framework/cns_mcp.py`, `framework/cns_board.py`, `framework/streams.py`):** Aligns `cns_board_snapshot` HTTP defaults to viewer clearance (`default_from_clearance=True` for scoped non-public bearer tokens when `multi_user=False` and `exclude_private` is omitted; public-only/`None`/`readonly`/`inbox_only`/`multi_user` remain fail-closed) and preserves unscoped broadcast `[ATC -> ...]` / `[CONTROL -> ...]` directives (`is_broadcast_control_directive()`) under `exclude_private` with incidental private-token scrubbing to `[redacted]`.
- **Calibrated Decisions SPI & Monotonic Gate (`framework/cns_decisions.py`, SPI v1.5 `register_decision_providers` / `route_recap_action`):** Pure-stdlib zero-network SPI providing finite `evaluate_decision_gate()` (`3,072` states, `DecisionGateMatrix.lean` `#131`), typed `NoulQuestion`/`ChoiceQuestion`/`ScoreQuestion` primitives (`trust_tier="unverified_decision"`, `mutation_authority="none"`, `output_tokens=0`), 3-stage `scrub_with_placeholders()` with `zdr_only` clamping for external free text, `$0` offline `DeterministicFallbackEngine`, `0o600` numeric-only shadow provenance JSONL, and remote calls routed strictly through `cns_llm_router.call_decision_api()`.
- **Hyperscale Pruned Tree Index & Request Memo (`framework/cns_tree_index.py`):** Top-down `os.scandir` walker sharing canonical `COMMON_SCAN_SKIP_DIRS`/`OPERATIONAL_PRUNE_SUBTREES`, brownfield epic anchoring on `_cns/EPIC.md` or `_eos/EPIC.md`, O(1) `resolve_epic_dir_o1()`, per-request `request_tree_memo()`, zero-write `read_only` mode, and `0o600` `.cns-local/tree_index.sqlite` (WAL + `FTS5`) partitioned into `fts_public`/`fts_private` with immediate `privacy_acl_sig` invalidation.
- **Total Formal Assurance & Docs:** **`132` Lean 4 modules (`1,131` public / `204` private / `1,335` total theorems, `0 sorry`, `0 axiom`; `#129 K8sDeployGateMatrix.lean`, `9` theorems; `#130 RecapAndBriefGateMatrix.lean`, `9` theorems; `#131 DecisionGateMatrix.lean`, `8` theorems; `#132 DeployTargetGateMatrix.lean`, `7` theorems)**, **`30` TLA+ models (`65` configs; `#30 CnsK8sSecretBootstrapLock.tla`: Fixed `42` states PASS, Buggy `6` states FAIL)**, **`35` `$0` Sim-Lab scenarios (`#32 k8s_portable_deploy_and_security_gates`, `--suite k8s`; `#33 recap_anti_yolo_and_session_finder`, `--suite recap`; `#34 --suite decisions`; `#35 deploy_target_spi_and_gates`, `--suite deploy_spi`)**, **`97` MCP tools (`52/52/2/7/14/20/94/97`, `core=20` frozen, `91` offline / `6` outbound)**, **`3,947` UI keys × `14` locales**, **`62` handbooks**, **`129` FAQs**, and **`DOC-01`..`DOC-25`**.

- **Learn more:** [Human /recap & Anti-YOLO Briefs Handbook](handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md) · [Portable Single-Namespace Kubernetes Deployment Handbook](handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md) · [Multi-Repo Self-Org, Modular Rules, Hooks & Unified Attention Handbook](handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [Micro-Swarms, Communication Topologies & Replica Cache Affinity Handbook](handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [Plugin SPI & External Extensions Handbook](handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [Formal Verification Handbook](handbooks/FORMAL_VERIFICATION_HANDBOOK.md)

---

*See also: [README](../README.md) · [Quick Start](../QUICKSTART.md) · [Comparison Matrix](COMPARISON_MATRIX.md) · [All 62 Handbooks](handbooks/README.md) · [Calibrated Decisions SPI Handbook](handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [Human /recap & Anti-YOLO Briefs Handbook](handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md) · [Portable Kubernetes Deployment Handbook](handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md) · [Multi-Repo Self-Org, Modular Rules, Hooks & Unified Attention Handbook](handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [Micro-Swarms, Communication Topologies & Replica Cache Affinity Handbook](handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [Plugin SPI & External Extensions Handbook](handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [Adaptive Orchestration Handbook](handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [Mission Lenses & View Plugins Handbook](handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md) · [Blind Review & Action Policy Handbook](handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) · [A2A & Universal Agent Interop Handbook](handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [Hyperscale Swarms Handbook](handbooks/HYPERSCALE_SWARMS_HANDBOOK.md) · [SwarmCNS Hub & Duels Handbook](handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) · [Worktree Race & Herdr Handbook](handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [Thin-Repo & `cns join` Handbook](handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [Storage Substrate SPI Handbook](handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) · [Architecture & Limits](ARCHITECTURE.md) · [FAQ](FAQ.md) · [Verification](VERIFICATION.md)*

[↑ Back to Top](#table-of-contents)
